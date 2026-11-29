"""Offline retrieval eval: recall@1, recall@5 and MRR over a labelled multilingual set.

THE SET (`tests/fixtures/kb_retrieval_multilingual.json`): three neutral businesses (a
tailoring shop, a two-wheeler service centre, a yoga studio), each with English knowledge and
one passage in an Indian script, asked the way callers ask: English, romanised Telugu,
romanised Hindi, Telugu script and Devanagari. Every question names a substring only the
answering passage holds, so a hit is checkable without a judge model: an LLM judge brings
position and verbosity bias and its own drift, and a substring label has neither.

THE PATH is the shipped one, `retrieval.service.look_up` (routing, T0, T3 and their fusion),
with the dense arm off so it runs in CI with no network and never calls a model. A gloss is
written into the fixture as the English the gloss worker would store and saved through
`kb.gloss.gloss_key`, like the worker's.

THE METRICS: recall@k is the share of questions whose answering passage is in the top k;
MRR is the mean of 1/rank of the first answering passage (0 when it is not in the top 5), so
it moves when the right passage drops from first to third even while recall@5 stands still.
Floors are measured here and only go up; a question lost shows as a number.

THE DEGRADATION TEST is the point of a regression eval: switch query expansion off and the
romanised and native-script cells must fall, or the expansion is not what the floors credit.
"""

from __future__ import annotations

import json
import pathlib
import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import pytest
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine
from apps.api.kb import service as kb_service
from apps.api.kb.gloss import GLOSS_READY, gloss_key
from apps.api.retrieval import query_terms
from apps.api.retrieval import service as retrieval_service
from apps.api.retrieval.pgvector import PgVectorRetriever
from apps.api.retrieval.shadow import SHADOW_OFF
from apps.workers.kb_gloss import MAX_GLOSS_CHARS
from calevate_shared.retrieval import RetrievalRequest
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.kb_workflow_test import give_agent_a_script

_SET: dict[str, Any] = json.loads(
    (pathlib.Path(__file__).parent / "fixtures" / "kb_retrieval_multilingual.json").read_text(
        encoding="utf-8"
    )
)["businesses"]

K = 5

#: Per business: (recall@1, recall@5, MRR). Raise, never lower. Measured 29 Nov 2026:
#:
#:   business      r@1    r@5    MRR    | query expansion off: r@1   r@5    MRR
#:   tailor        0.875  1.000  0.938  |                      0.812 0.875  0.844
#:   bike_service  0.867  1.000  0.933  |                      0.667 0.733  0.700
#:   yoga_studio   0.824  1.000  0.902  |                      0.647 0.765  0.691
#:
#: recall@1 and MRR sit one question below the measurement: passages that tie on score are
#: ordered by publish order, which can swap two equal answers between runs.
FLOORS: dict[str, tuple[float, float, float]] = {
    "tailor": (0.81, 1.0, 0.90),
    "bike_service": (0.80, 1.0, 0.90),
    "yoga_studio": (0.76, 1.0, 0.87),
}

#: recall@5 per question form, all businesses together. Measured 1.000 for every form; with
#: query expansion off: en 1.000, te_roman 1.000, hi_roman 0.833, te 0.333, hi 0.333.
FORM_FLOORS: dict[str, float] = {
    "en": 1.0,
    "te_roman": 1.0,
    "hi_roman": 1.0,
    "te": 1.0,
    "hi": 1.0,
}


@dataclass(frozen=True, slots=True)
class Scored:
    business: str
    form: str
    question: str
    rank: int | None


async def _no_question_vector(_self: Any, _request: RetrievalRequest) -> None:
    return None


@pytest.fixture
def keyword_arm_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dense arm off, and the test engine's knowledge base text-only like the production
    engine's (`kb_text_only`), so a Devanagari passage publishes as it does there."""
    engine = get_engine()
    text_only = engine.capabilities.model_copy(update={"kb_text_only": True})
    monkeypatch.setattr(engine, "capabilities", text_only)
    monkeypatch.setattr(PgVectorRetriever, "_question_vector", _no_question_vector)
    monkeypatch.setattr(get_settings(), "retrieval_provider", "pgvector")
    monkeypatch.setattr(get_settings(), "retrieval_shadow_arm", SHADOW_OFF)


async def _tenant(vertical: str) -> uuid.UUID:
    created = await create_org_with_receptionist(
        name="Eval Business",
        slug=f"ev-{uuid.uuid4().hex[:8]}",
        vertical_template=vertical,
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = uuid.UUID(str(created["id"])), uuid.UUID(str(created["agent_id"]))
    await accept_agreements(tenant_id)
    ref = f"fakeagent_ev_{uuid.uuid4().hex[:8]}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = :r, status = 'live' WHERE id = :a"),
            {"r": ref, "a": agent_id},
        )
    await give_agent_a_script(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('fake', :r, :t, :a, true, now(), now())"
            ),
            {"r": ref, "t": tenant_id, "a": agent_id},
        )
    return tenant_id


async def _business(name: str) -> uuid.UUID:
    spec = _SET[name]
    tenant_id = await _tenant(spec["vertical"])
    for source, body in spec["sources"].items():
        async with tenant_session(tenant_id) as session:
            submitted = await kb_service.submit_source(
                session, tenant_id=tenant_id, name=source, body=body
            )
            source_id = uuid.UUID(str(submitted["id"]))
            rendered = spec["glosses"].get(source)
            if rendered:
                await session.execute(
                    text(
                        "UPDATE kb_documents SET gloss = :g, gloss_state = :s "
                        "WHERE source_id = :sid"
                    ),
                    {
                        "g": gloss_key(body, rendered, max_chars=MAX_GLOSS_CHARS),
                        "s": GLOSS_READY,
                        "sid": source_id,
                    },
                )
            await kb_service.approve_source(session, source_id=source_id, approved_by=None)
            await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)
    return tenant_id


async def _rank(tenant_id: uuid.UUID, question: str, expect: str) -> int | None:
    async with tenant_session(tenant_id) as session:
        _decision, result = await retrieval_service.look_up(
            session, tenant_id=tenant_id, question=question, k=K
        )
    for position, passage in enumerate(result.passages[:K], start=1):
        if expect in passage.text:
            return position
    return None


async def _score_all() -> list[Scored]:
    scored: list[Scored] = []
    for name in sorted(_SET):
        tenant_id = await _business(name)
        for item in _SET[name]["questions"]:
            rank = await _rank(tenant_id, item["q"], item["expect"])
            scored.append(Scored(name, item["form"], item["q"], rank))
    return scored


def recall_at(scored: list[Scored], k: int) -> float:
    return sum(1 for s in scored if s.rank is not None and s.rank <= k) / len(scored)


def mrr(scored: list[Scored]) -> float:
    return sum(1.0 / s.rank for s in scored if s.rank is not None) / len(scored)


def _by(scored: list[Scored], key: str) -> dict[str, list[Scored]]:
    groups: dict[str, list[Scored]] = defaultdict(list)
    for s in scored:
        groups[getattr(s, key)].append(s)
    return groups


def _report(scored: list[Scored]) -> str:
    lines = []
    for label, group in sorted({**_by(scored, "business"), **_by(scored, "form")}.items()):
        lines.append(
            f"{label}: r@1 {recall_at(group, 1):.3f} r@5 {recall_at(group, K):.3f} "
            f"mrr {mrr(group):.3f} (n={len(group)})"
        )
    missed = [f"{s.business}/{s.form}: {s.question!r}" for s in scored if s.rank is None]
    return "\n".join([*lines, "missed:", *missed])


def test_the_set_covers_every_question_form_and_names_answers_it_holds() -> None:
    forms = {item["form"] for spec in _SET.values() for item in spec["questions"]}
    assert forms == set(FORM_FLOORS)
    for spec in _SET.values():
        corpus = "\n".join(spec["sources"].values())
        for item in spec["questions"]:
            assert item["expect"] in corpus, item["q"]
        assert set(spec["glosses"]) <= set(spec["sources"])


@pytest.mark.usefixtures("keyword_arm_only")
async def test_retrieval_meets_its_floors_on_the_labelled_set() -> None:
    scored = await _score_all()
    report = _report(scored)
    for business, group in _by(scored, "business").items():
        r1, r5, rr = FLOORS[business]
        assert recall_at(group, 1) >= r1, report
        assert recall_at(group, K) >= r5, report
        assert mrr(group) >= rr, report
    for form, group in _by(scored, "form").items():
        assert recall_at(group, K) >= FORM_FLOORS[form], report


@pytest.mark.usefixtures("keyword_arm_only")
async def test_switching_query_expansion_off_loses_indian_language_questions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with_expansion = await _score_all()
    monkeypatch.setattr(query_terms, "concepts_in", lambda _question: frozenset())
    without = await _score_all()

    def indian(scored: list[Scored]) -> list[Scored]:
        return [s for s in scored if s.form != "en"]

    english_with = [s for s in with_expansion if s.form == "en"]
    english_without = [s for s in without if s.form == "en"]
    assert recall_at(english_with, K) >= recall_at(english_without, K)
    assert mrr(indian(with_expansion)) > mrr(indian(without)), (
        f"with:\n{_report(with_expansion)}\nwithout:\n{_report(without)}"
    )
