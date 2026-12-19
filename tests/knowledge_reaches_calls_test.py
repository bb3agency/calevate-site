"""What the owner changes reaches the next call, and what they take away stops being said (D-1142)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import company_training
from apps.api.agents.service import _load_agent, _to_config
from apps.api.copilot import consent
from apps.api.crm.caller_lookup import caller_variables
from apps.api.db.session import tenant_session
from apps.api.engine.own_stack import call_variables
from apps.api.engine.pipecat import PipecatEngine
from apps.api.kb import service as kb_service
from apps.api.kb.withdrawn import scripts_holding, words_of
from apps.api.teach import facts as fact_store
from apps.workers import company_training_draft, kb_embeddings, kb_gloss, kb_index
from apps.workers.company_training_draft import draft_company_training
from sqlalchemy import text
from whyb_shared.call_script import CallScript
from whyb_shared.engine import (
    CALL_BACK_LINE,
    CALL_BACK_VARIABLE,
    AgentConfig,
    CallContext,
    compose_engine_prompt,
)

from tests.conftest import turn_pip_on_for_tests
from tests.kb_gloss_test import TELUGU_BODY, _RecordingProvider
from tests.lead_columns_test import _tenant


async def _publish(tenant_id: UUID, name: str, body: str, *, facts: bool = False) -> UUID:
    async with tenant_session(tenant_id) as session:
        filed = await kb_service.submit_source(
            session,
            tenant_id=tenant_id,
            name=name,
            body=body,
            auto_approve=True,
            facts_source=facts,
        )
        source_id = UUID(str(filed["id"]))
        await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)
    return source_id


async def _queued(tenant_id: UUID, job: str) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM outbox_messages WHERE job = :j "
                        "AND payload->>'tenant_id' = :t"
                    ),
                    {"j": job, "t": str(tenant_id)},
                )
            ).scalar_one()
        )


# --- found across languages at once -------------------------------------------------------


async def test_a_publish_has_its_passages_translated_without_waiting_for_the_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t = await _tenant()
    await turn_pip_on_for_tests(t.tenant_id)
    await _publish(t.tenant_id, "Notes", f"{TELUGU_BODY} {uuid.uuid4().int % 10**9}")
    assert await _queued(t.tenant_id, kb_service.INDEX_KNOWLEDGE_JOB) >= 1

    monkeypatch.setattr(kb_gloss.chat, "complete", _RecordingProvider())
    monkeypatch.setattr(kb_index, "azure_credentials", lambda: ("res", "key", "deployment-abc"))
    asked: list[UUID] = []

    async def embed(tenant_id: UUID, **_: Any) -> int:
        asked.append(tenant_id)
        return 1

    async def leg() -> str | object:
        return object()

    monkeypatch.setattr(kb_embeddings, "ready_leg", leg)
    monkeypatch.setattr(kb_embeddings, "embed_tenant", embed)
    done = await kb_index.index_knowledge({}, {"tenant_id": str(t.tenant_id)})
    assert done == "translated=1 embedded=1" and asked == [t.tenant_id]
    async with tenant_session(t.tenant_id) as session:
        found = (
            await session.execute(
                text(
                    "SELECT count(*) FROM kb_chunks WHERE tsv @@ plainto_tsquery('english', "
                    "'clinic sunday')"
                )
            )
        ).scalar()
    assert found == 1


async def test_turning_pip_on_queues_what_was_waiting_for_it() -> None:
    t = await _tenant()
    await _publish(t.tenant_id, "Notes", "We open at nine.")
    before = await _queued(t.tenant_id, kb_service.INDEX_KNOWLEDGE_JOB)
    async with tenant_session(t.tenant_id) as session:
        user = (await session.execute(text("SELECT user_id FROM memberships LIMIT 1"))).scalar()
        await consent.record_consent(
            session,
            tenant_id=t.tenant_id,
            user_id=user or uuid.uuid4(),
            version=consent.DISCLOSURE_VERSION,
            text_sha256=consent.DISCLOSURE_TEXT_SHA256,
            ip=None,
        )
    assert await _queued(t.tenant_id, kb_service.INDEX_KNOWLEDGE_JOB) == before + 1


async def test_each_translation_is_committed_before_the_next_is_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One transaction over them all held the platform's one spend row across every model call
    after the first, and a caller's search waited behind it."""
    t = await _tenant()
    await turn_pip_on_for_tests(t.tenant_id)
    for n in range(2):
        await _publish(t.tenant_id, f"Notes {n}", f"{TELUGU_BODY} {uuid.uuid4().int % 10**9}")
    settled: list[int] = []
    reply = _RecordingProvider()

    async def asked(*args: Any, **kwargs: Any) -> Any:
        async with tenant_session(t.tenant_id) as other:
            settled.append(
                int(
                    (
                        await other.execute(
                            text("SELECT count(*) FROM kb_documents WHERE gloss_state = 'ready'")
                        )
                    ).scalar_one()
                )
            )
        return await reply(*args, **kwargs)

    monkeypatch.setattr(kb_gloss.chat, "complete", asked)
    chosen = kb_gloss.background_leg(("res", "key", "deployment-abc"), call="kb_gloss")
    assert chosen is not None
    done = await kb_gloss.gloss_tenant(t.tenant_id, chosen=chosen, limit=5, set_aside_chunks=())
    assert done.translated == 2 and settled == [0, 1]


# --- told to search only when there is something to find ----------------------------------


async def test_the_search_is_named_only_while_there_is_something_to_find() -> None:
    t = await _tenant()

    async def prompt() -> str:
        async with tenant_session(t.tenant_id) as session:
            row = await _load_agent(session, t.tenant_id, t.agent_id)
        row["prompt"] = "[IDENTITY]\nYou are Asha."
        return compose_engine_prompt(_to_config(t.tenant_id, row, engine=PipecatEngine()))

    assert "search_knowledge" not in await prompt()
    source = await _publish(t.tenant_id, "Delivery", "We deliver within two days.")
    told = await prompt()
    assert "search_knowledge" in told and "We deliver within two days." in told
    async with tenant_session(t.tenant_id) as session:
        await kb_service.withdraw_source(session, tenant_id=t.tenant_id, source_id=source)
    bare = await prompt()
    assert "search_knowledge" not in bare and "two days" not in bare


async def test_a_list_of_facts_with_none_left_is_nothing_to_search() -> None:
    t = await _tenant()
    await _publish(t.tenant_id, fact_store.FACTS_SOURCE_NAME, fact_store.NO_FACTS_BODY, facts=True)
    async with tenant_session(t.tenant_id) as session:
        assert not await kb_service.has_searchable_knowledge(session)


# --- a removed fact -----------------------------------------------------------------------

PIPS = "We sell homes in Kukatpally. The Emerald villa costs 8750000 rupees. Be polite."
OWNERS = "Always mention the Emerald villa at 8750000 rupees first."


async def _trained(tenant_id: UUID, *, live: str, pips: str | None) -> None:
    async with tenant_session(tenant_id) as session:
        await company_training.read_training(session, tenant_id)
        await session.execute(
            text("UPDATE company_trainings SET training = :l, pip_training = :p, version = 1"),
            {"l": live, "p": pips},
        )


async def _training(tenant_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return await company_training.live_text(session)


async def test_a_removed_price_leaves_the_training_at_once_and_the_owners_words_stay() -> None:
    t = await _tenant()
    await _publish(t.tenant_id, "Area", "We sell homes in Kukatpally.")
    source = await _publish(t.tenant_id, "Prices", "The Emerald villa costs 8750000 rupees.")
    await _trained(t.tenant_id, live=f"{PIPS}\n{OWNERS}", pips=PIPS)
    async with tenant_session(t.tenant_id) as session:
        await kb_service.withdraw_source(session, tenant_id=t.tenant_id, source_id=source)
    live = await _training(t.tenant_id)
    assert "costs 8750000" not in live
    assert "We sell homes in Kukatpally." in live and "Be polite." in live
    assert OWNERS in live


async def test_a_new_version_takes_the_old_price_out_and_one_still_stated_elsewhere_stays() -> None:
    t = await _tenant()
    await _publish(t.tenant_id, "Prices", "The Emerald villa costs 8750000 rupees.")
    await _trained(t.tenant_id, live=PIPS, pips=PIPS)
    await _publish(t.tenant_id, "Prices", "The Emerald villa costs 9100000 rupees.")
    assert "8750000" not in await _training(t.tenant_id)

    await _publish(t.tenant_id, "Brochure", "Prices: Emerald villa, 9100000 rupees, costs extra.")
    again = "The Emerald villa costs 9100000 rupees."
    await _trained(t.tenant_id, live=again, pips=again)
    async with tenant_session(t.tenant_id) as session:
        held = (
            await session.execute(
                text("SELECT id FROM kb_sources WHERE name = 'Prices' AND is_active")
            )
        ).scalar_one()
        await kb_service.withdraw_source(session, tenant_id=t.tenant_id, source_id=held)
    assert await _training(t.tenant_id) == again


async def test_with_nothing_left_to_write_from_only_the_owners_words_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t = await _tenant()
    await _trained(t.tenant_id, live=f"{PIPS}\n{OWNERS}", pips=PIPS)
    async with tenant_session(t.tenant_id) as session:
        proposal = await company_training.request_rewrite(
            session, tenant_id=t.tenant_id, requested_by=None
        )

    async def nothing(*_: object) -> None:
        return None

    monkeypatch.setattr(company_training_draft, "_inputs", nothing)
    payload = {"tenant_id": str(t.tenant_id), "proposal_id": str(proposal.id)}
    assert await draft_company_training({"job_try": 1}, payload) == "no_material"
    assert await _training(t.tenant_id) == OWNERS
    async with tenant_session(t.tenant_id) as session:
        assert (await company_training.read_training(session, t.tenant_id)).proposal is None


async def test_the_owner_is_told_which_script_still_says_the_removed_price() -> None:
    t = await _tenant()
    source = await _publish(t.tenant_id, "Prices", "The Emerald villa costs 8750000 rupees.")
    script = CallScript(opening_line="Hello. The Emerald villa is 8750000 rupees.")
    other = CallScript(opening_line="Hello, how can I help?")
    async with tenant_session(t.tenant_id) as session:
        for name, said in (("Front desk", script), ("Night line", other)):
            await session.execute(
                text(
                    "INSERT INTO inbound_lines (id, tenant_id, name, agent_id, script) "
                    "VALUES (:i, :t, :n, :a, CAST(:s AS jsonb))"
                ),
                {
                    "i": uuid.uuid4(),
                    "t": t.tenant_id,
                    "n": name,
                    "a": t.agent_id,
                    "s": json.dumps(said.model_dump(mode="json")),
                },
            )
        gone = await words_of(session, [source])
        assert await scripts_holding(session, tenant_id=t.tenant_id, gone=gone) == []
        await kb_service.withdraw_source(session, tenant_id=t.tenant_id, source_id=source)
        held = await scripts_holding(session, tenant_id=t.tenant_id, gone=gone)
    assert [(h.kind, h.name) for h in held] == [("inbound_line", "Front desk")]


# --- a call back already promised ---------------------------------------------------------


async def test_a_caller_already_promised_a_call_back_is_known_to_be() -> None:
    t = await _tenant()
    phone = f"+9198{uuid.uuid4().int % 10**8:08d}"
    at = datetime(2027, 1, 9, 11, 0, tzinfo=UTC)
    async with tenant_session(t.tenant_id) as session:
        assert CALL_BACK_VARIABLE not in await caller_variables(
            session, agent_id=t.agent_id, phone_e164=phone
        )
        for when, status in ((at, "scheduled"), (at + timedelta(days=1), "scheduled")):
            await session.execute(
                text(
                    "INSERT INTO scheduled_callbacks (id, tenant_id, agent_id, "
                    "source_execution_id, phone_e164, requested_at, booked_at, status, note, "
                    "created_at, updated_at) VALUES (:i, :t, :a, :e, :p, :w, now(), :s, "
                    "'wants a loan', now(), now())"
                ),
                {
                    "i": uuid.uuid4(),
                    "t": t.tenant_id,
                    "a": t.agent_id,
                    "e": uuid.uuid4().hex,
                    "p": phone,
                    "w": when,
                    "s": status,
                },
            )
        known = await caller_variables(session, agent_id=t.agent_id, phone_e164=phone)
    # When, in Indian time, and nothing of what about: the number is only what the caller claims.
    assert known[CALL_BACK_VARIABLE] == "Sat 09 Jan, 04:30 PM"
    assert "loan" not in str(known)
    filled = call_variables("", CallContext(fields=known), opening="")
    assert filled[CALL_BACK_VARIABLE] == "Sat 09 Jan, 04:30 PM"
    assert call_variables("", CallContext(), opening="")[CALL_BACK_VARIABLE] == ""


def test_only_an_agent_that_takes_calls_reads_the_call_back_line() -> None:
    def prompt(direction: str) -> str:
        return compose_engine_prompt(
            AgentConfig.model_validate(
                {
                    "tenant_id": "t",
                    "agent_id": "a",
                    "name": "Asha",
                    "direction": direction,
                    "language_primary": "te-IN",
                    "system_prompt": "S",
                    "opening_line": "O",
                }
            )
        )

    assert CALL_BACK_LINE in prompt("inbound") and CALL_BACK_LINE in prompt("both")
    assert CALL_BACK_LINE not in prompt("outbound")
