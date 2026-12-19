"""The search an agent makes in the middle of a call (D-1142): by meaning whatever the dashboard's
store says, in the caller's own words, and never waiting on our own books."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import pytest
from apps.api.billing.ai_quota import bump_platform_ai_spend
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import get_sessionmaker, tenant_session
from apps.api.kb import service as kb_service
from apps.api.retrieval import embedding
from apps.api.retrieval.embedding import EMBEDDING_DIMS, EMBEDDING_MODEL, QuestionVector
from apps.api.worker import in_call_knowledge
from apps.workers.chat import ChatLeg
from sqlalchemy import text
from tests.conftest import turn_pip_on_for_tests
from tests.lead_columns_test import _tenant
from tests.retrieval_pgvector_test import attested_embedding_price  # noqa: F401
from whyb_shared import call_words

_LEG = ChatLeg(url="https://g.test", api_key="k", wire_model=EMBEDDING_MODEL, dialect="google")


def _axis(at: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMS
    vector[at] = 1.0
    return vector


async def _teach(tenant_id: uuid.UUID, name: str, body: str, *, axis: int | None = None) -> None:
    """One published source, with its vector when `axis` is given."""
    async with tenant_session(tenant_id) as session:
        filed = await kb_service.submit_source(
            session, tenant_id=tenant_id, name=name, body=body, auto_approve=True
        )
        source_id = uuid.UUID(str(filed["id"]))
        await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)
        if axis is not None:
            await session.execute(
                text(
                    "UPDATE kb_chunks SET embedding = CAST(:v AS vector), embed_model = :m, "
                    "embed_dim = :d, embed_state = 'ready' WHERE source_id = :s"
                ),
                {
                    "v": embedding.vector_literal(_axis(axis)),
                    "m": EMBEDDING_MODEL,
                    "d": EMBEDDING_DIMS,
                    "s": source_id,
                },
            )


@pytest.fixture
def meaning(
    monkeypatch: pytest.MonkeyPatch,
    attested_embedding_price: Any,  # noqa: F811
) -> list[str]:
    """Google answers every question with the first axis; what it was asked is returned."""
    asked: list[str] = []

    async def buy(_leg: object, question: str, **_: object) -> QuestionVector:
        asked.append(question)
        return QuestionVector(vector=_axis(0), tokens=12)

    monkeypatch.setattr(embedding, "embedding_leg", lambda: _LEG)
    monkeypatch.setattr(in_call_knowledge, "buy_question_vector", buy)
    return asked


async def _settled() -> None:
    loop = asyncio.get_running_loop()
    while ours := [t for t in in_call_knowledge._finishing if t.get_loop() is loop]:
        await asyncio.gather(*ours, return_exceptions=True)
        await asyncio.sleep(0)


async def test_a_call_searches_by_meaning_whatever_the_dashboards_store_is(
    meaning: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "retrieval_provider", "compiled-facts")
    t = await _tenant()
    await turn_pip_on_for_tests(t.tenant_id)
    await _teach(t.tenant_id, "Visits", "Leave your car behind the temple.", axis=0)
    found = await in_call_knowledge.search_knowledge(
        tenant_id=t.tenant_id, question="Is there parking?"
    )
    assert found["status"] == "found" and "behind the temple" in found["facts"]
    # Said with the name its owner gave it.
    assert found["facts"].startswith("Visits: ")
    await _settled()


async def test_nothing_is_sent_for_an_account_whose_owner_has_pip_off(meaning: list[str]) -> None:
    t = await _tenant()
    await _teach(t.tenant_id, "Visits", "Leave your car behind the temple.", axis=0)
    answer = await in_call_knowledge.search_knowledge(
        tenant_id=t.tenant_id, question="Where do I leave my car?"
    )
    assert answer["status"] == "found" and meaning == []
    await _settled()


async def test_the_callers_own_words_find_a_passage_with_no_english_line() -> None:
    """Pip is off, so the Telugu passage is never translated: the question alone shares no word
    with it."""
    t = await _tenant()
    telugu = next(
        w
        for concept in call_words.table("query_terms.EXPANSIONS")["te"].values()
        for w in concept
        if not w.isascii() and " " not in w and len(w) > 3
    )
    await _teach(t.tenant_id, "Notes", f"{telugu} 4321.")
    alone = await in_call_knowledge.search_knowledge(
        tenant_id=t.tenant_id, question="zebrawood varnish"
    )
    both = await in_call_knowledge.search_knowledge(
        tenant_id=t.tenant_id, question="zebrawood varnish", caller_words=telugu
    )
    assert alone["status"] == "nothing_found"
    assert both["status"] == "found" and "4321" in both["facts"]
    await _settled()


async def test_a_caller_never_waits_for_whoever_holds_the_months_spend(
    meaning: list[str],
) -> None:
    t = await _tenant()
    await turn_pip_on_for_tests(t.tenant_id)
    await _teach(t.tenant_id, "Visits", "Leave your car behind the temple.", axis=0)
    async with get_sessionmaker()() as holder:
        month = (
            await holder.execute(
                text("SELECT to_char(now() AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM')")
            )
        ).scalar_one()
        await bump_platform_ai_spend(holder, month=month, amount=Decimal("0"), requests=0)
        result = await asyncio.wait_for(
            in_call_knowledge._full(t.tenant_id, "Is there parking?", ""), timeout=3
        )
        assert result is not None and "temple" in result.passages[0].text
        async with tenant_session(t.tenant_id) as session:
            billed = await session.execute(text("SELECT count(*) FROM usage_events"))
        assert billed.scalar() == 0
        await holder.rollback()
    await _settled()
    async with tenant_session(t.tenant_id) as session:
        billed = await session.execute(
            text("SELECT count(*) FROM usage_events WHERE meta->>'feature' = 'kb_search_embedding'")
        )
    assert (billed.scalar() or 0) >= 1


async def test_a_question_asked_twice_is_bought_once_and_one_with_a_number_is_not_kept(
    meaning: list[str],
) -> None:
    t = await _tenant()
    await turn_pip_on_for_tests(t.tenant_id)
    await _teach(t.tenant_id, "Visits", "Leave your car behind the temple.", axis=0)
    for _ in range(2):
        await in_call_knowledge.search_knowledge(tenant_id=t.tenant_id, question="Any parking?")
        await _settled()
    assert meaning == ["Any parking?"]
    private = "Is 9876543210 my booking?"
    for _ in range(2):
        await in_call_knowledge.search_knowledge(tenant_id=t.tenant_id, question=private)
        await _settled()
    assert meaning.count(private) == 2


async def test_meaning_that_keeps_coming_to_nothing_is_told_to_an_operator(
    meaning: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(in_call_knowledge, "alert", lambda _stage, code, **_: raised.append(code))
    await get_redis().delete(in_call_knowledge._MISSES_KEY)
    t = await _tenant()
    await turn_pip_on_for_tests(t.tenant_id)
    await _teach(t.tenant_id, "Visits", "Leave your car behind the temple.", axis=0)

    async def refused(*_: object, **__: object) -> QuestionVector:
        return QuestionVector(vector=None, failed=True)

    with monkeypatch.context() as broken:
        broken.setattr(in_call_knowledge, "buy_question_vector", refused)
        for n in range(in_call_knowledge.MISSES_BEFORE_ALARM + 1):
            answer = await in_call_knowledge.search_knowledge(
                tenant_id=t.tenant_id, question=f"Where do I leave my car {n}?"
            )
            assert answer["status"] == "found"  # the words still answer
            await _settled()
    assert raised == ["in_call_meaning_search_failing"]
    await in_call_knowledge.search_knowledge(tenant_id=t.tenant_id, question="Any parking?")
    await _settled()
    assert await get_redis().get(in_call_knowledge._MISSES_KEY) is None


async def test_an_answer_ranked_without_its_meaning_is_not_kept() -> None:
    from apps.api.retrieval import cache
    from whyb_shared.retrieval import Passage, Provenance, RetrievalRequest, RetrievalResult

    t = await _tenant()
    request = RetrievalRequest(tenant_id=t.tenant_id, question="hours", k=3, tier="t3")
    result = RetrievalResult(
        passages=(Passage(text="x", provenance=Provenance(label="y", tier="t3")),),
        requested_tier="t3",
        served_tier="t3",
        provider="pgvector",
    )
    partial: Any = result.model_copy(update={"partial": True})
    assert not await cache.put(request, epoch="1", result=partial)
    assert await cache.put(request, epoch="1", result=result)
