"""A call-back a campaign promised is placed after the campaign has ended (D-1019 step e).

A campaign holds its engine agent only while it runs or is paused, so a call-back it promised
that falls due after it completed had nothing to ring through: it was retried for two hours
and shown "Ran out of time" with "This agent is not working anywhere". Now:

1. A call-back from a completed campaign, booked before or after it ended, rings through an
   engine agent the campaign is given for that call, from the campaign's number.
2. That engine agent is kept while the call is on it and given back once it is over, by the
   call-back tick and by the hourly sweep.
3. A campaign archived or stopped is never held again, and a call-back called off never dials.
4. No free setup, or nothing at all to ring through, ends the call-back at its time with the
   real reason and what to do, never two hours later.
5. A follow-up gives a lead's call to the agent whose ended campaign produced the lead.

SHARED DATABASE DISCIPLINE: every organisation is minted here; the engine is the fake.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import service as agents_service
from apps.api.agents.dial_through import (
    dial_through,
    hold_for_dial,
    lead_campaign_resolves_sql,
)
from apps.api.agents.workspace_slots import (
    DIRECT_CALL_LEAD,
    ENGINE_AGENT_ALLOWANCE_FULL_RULE,
    EngineAgentAllowanceFull,
    SlotHolder,
)
from apps.api.callbacks import service as callbacks
from apps.api.campaigns import engine_agent
from apps.api.compliance.service import NO_ASSIGNMENT_RULE
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine, reset_engine_cache
from apps.api.engine.fake import FakeEngine
from apps.api.follow_ups import runner
from apps.workers import callbacks as callback_worker
from apps.workers.callbacks import CALL_BACK_NOW_STEP, dispatch_due_callbacks
from apps.workers.campaign_engine_agents import _retire_unneeded
from calevate_shared.calling_window import IST
from sqlalchemy import text
from tests.callback_campaign_hold_test import _book, _row
from tests.callback_dispatch_test import _dialable_tenant
from tests.campaign_engine_agents_test import _campaign

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _daytime(monkeypatch: pytest.MonkeyPatch) -> None:
    """11:00 IST for the dial gate, as `callback_dispatch_test` pins it."""
    fixed = datetime(2026, 8, 11, 11, 0, tzinfo=IST)
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: fixed)
    reset_engine_cache()


def _phone() -> str:
    return f"+9198123{uuid.uuid4().int % 10**5:05d}"


def _engine() -> FakeEngine:
    engine = get_engine()
    assert isinstance(engine, FakeEngine)
    return engine


async def _employee() -> tuple[UUID, UUID]:
    """A lawful tenant whose agent holds no engine agent of its own (D-1019) and has no live
    inbound line: only its campaigns can place a call."""
    tenant_id, agent_id = await _dialable_tenant()
    await _exec(tenant_id, "UPDATE agents SET engine_agent_ref = NULL WHERE id = :a", a=agent_id)
    return tenant_id, agent_id


async def _exec(tenant_id: UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


async def _scalar(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).scalar_one_or_none()


async def _held_ref(tenant_id: UUID, campaign_id: UUID) -> str | None:
    ref = await _scalar(
        tenant_id, "SELECT engine_agent_ref FROM campaigns WHERE id = :c", c=campaign_id
    )
    return str(ref) if ref else None


async def _placed(tenant_id: UUID, callback_id: UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT c.id, c.engine_agent_ref, c.engine_call_id FROM calls c "
                    "JOIN scheduled_callbacks s ON s.last_call_id = c.id WHERE s.id = :cb"
                ),
                {"cb": callback_id},
            )
        ).one()


async def _due(tenant_id: UUID, agent_id: UUID, campaign_id: UUID) -> UUID:
    return await _book(
        tenant_id,
        agent_id,
        campaign_id=campaign_id,
        phone=_phone(),
        requested_at=datetime.now(UTC) - timedelta(minutes=1),
    )


# --- 1. placed through the campaign, held for the call ------------------------------------


async def test_a_call_back_booked_while_the_campaign_ran_is_placed_after_it_completed() -> None:
    """Booked while the campaign was running on its own engine agent; the campaign then
    completed and gave it back. At its time the call-back rings through an engine agent the
    campaign is given again, not refused for having nothing to ring through."""
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="running")
    assert await engine_agent.put_campaign_live(tenant_id=tenant_id, campaign_id=campaign_id)
    callback_id = await _due(tenant_id, agent_id, campaign_id)
    await _exec(tenant_id, "UPDATE campaigns SET status = 'completed' WHERE id = :c", c=campaign_id)
    async with tenant_session(tenant_id) as session:
        assert await engine_agent.end_campaign_agent(session, campaign_id=campaign_id)
    assert await _held_ref(tenant_id, campaign_id) is None

    outcome = await dispatch_due_callbacks(tenant_id, slots=5)

    assert outcome["dialled"] == 1, (outcome, await _row(tenant_id, callback_id))
    held = await _held_ref(tenant_id, campaign_id)
    placed = await _placed(tenant_id, callback_id)
    assert held is not None and placed.engine_agent_ref == held
    assert _engine()._calls[placed.engine_call_id]["agent_ref"] == held
    status = await _scalar(tenant_id, "SELECT status FROM campaigns WHERE id = :c", c=campaign_id)
    assert status == "completed", "the campaign was reopened"


async def test_a_call_back_on_a_campaign_that_had_already_completed_is_placed() -> None:
    """The founder's 1 Dec call-back: promised on a campaign that has since completed and
    holds no engine agent. It needs nothing done to it to go through."""
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    callback_id = await _due(tenant_id, agent_id, campaign_id)

    outcome = await dispatch_due_callbacks(tenant_id, slots=5)

    assert outcome["dialled"] == 1, (outcome, await _row(tenant_id, callback_id))
    row = await _row(tenant_id, callback_id)
    assert row["status"] == "dialing" and row["last_refusal_rule"] is None
    assert (await _placed(tenant_id, callback_id)).engine_agent_ref == await _held_ref(
        tenant_id, campaign_id
    )


async def test_the_resolver_offers_an_ended_campaign_and_the_dial_holds_it_first() -> None:
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    number_id = await _scalar(
        tenant_id, "SELECT id FROM phone_numbers WHERE agent_id = :a LIMIT 1", a=agent_id
    )
    await _exec(
        tenant_id, "UPDATE campaigns SET number_id = :n WHERE id = :c", n=number_id, c=campaign_id
    )
    async with tenant_session(tenant_id) as session:
        through = await dial_through(session, agent_id=agent_id, campaign_id=campaign_id)

    assert not through.unassigned and through.lapsed is not None
    assert (through.campaign_id, through.number_id) == (campaign_id, number_id)
    with pytest.raises(RuntimeError):
        _ = through.campaign
    held = await hold_for_dial(through, tenant_id=tenant_id)
    assert held.campaign is not None and held.campaign.number_id == number_id
    assert held.campaign.ref == await _held_ref(tenant_id, campaign_id)


# --- 2. given back once the call is over -----------------------------------------------------


async def test_the_engine_agent_held_for_a_call_back_is_kept_for_its_call_then_given_back() -> None:
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    callback_id = await _due(tenant_id, agent_id, campaign_id)
    assert (await dispatch_due_callbacks(tenant_id, slots=5))["dialled"] == 1
    ref = await _held_ref(tenant_id, campaign_id)
    assert ref is not None
    # Long enough after the hold that only the call on it keeps it.
    await _exec(
        tenant_id,
        "UPDATE campaigns SET engine_agent_at = now() - interval '10 minutes' WHERE id = :c",
        c=campaign_id,
    )

    async with tenant_session(tenant_id) as session:
        assert await _retire_unneeded(session, tenant_id=tenant_id) == 0
    await dispatch_due_callbacks(tenant_id, slots=5)
    assert await _held_ref(tenant_id, campaign_id) == ref, "retired while its call was on it"

    placed = await _placed(tenant_id, callback_id)
    await _exec(
        tenant_id,
        "UPDATE calls SET status = 'completed', ended_at = now() WHERE id = :c",
        c=placed.id,
    )
    await dispatch_due_callbacks(tenant_id, slots=5)

    assert await _held_ref(tenant_id, campaign_id) is None
    assert (await _row(tenant_id, callback_id))["status"] == "completed"
    owed = await _scalar(
        tenant_id,
        "SELECT count(*) FROM outbox_messages WHERE job = 'retire_moved_engine_agent' "
        "AND payload->>'old_ref' = :r",
        r=ref,
    )
    assert owed == 1


# --- 3. never reopened, never against the owner's word ------------------------------------


async def test_an_archived_campaigns_call_back_is_never_held_and_ends_at_its_time() -> None:
    engine = _engine()
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    callback_id = await _due(tenant_id, agent_id, campaign_id)
    await _exec(tenant_id, "UPDATE campaigns SET archived_at = now() WHERE id = :c", c=campaign_id)
    made = len(engine._agents)

    outcome = await dispatch_due_callbacks(tenant_id, slots=5)

    assert outcome["dialled"] == 0
    assert len(engine._agents) == made and await _held_ref(tenant_id, campaign_id) is None
    row = await _row(tenant_id, callback_id)
    # Settled at its time, not left waiting to run out of time two hours later.
    assert row["status"] == "refused" and row["last_refusal_rule"] == NO_ASSIGNMENT_RULE
    assert "inbound line live" in str(row["last_refusal_reason"])


async def test_a_called_off_call_back_and_a_stopped_campaigns_never_dial() -> None:
    engine = _engine()
    tenant_id, agent_id = await _employee()
    ended = await _campaign(tenant_id, agent_id, status="completed")
    stopped = await _campaign(tenant_id, agent_id, status="cancelled")
    called_off = await _due(tenant_id, agent_id, ended)
    of_stopped = await _due(tenant_id, agent_id, stopped)
    async with tenant_session(tenant_id) as session:
        assert await callbacks.cancel_one(session, called_off, reason="Called off by the owner.")
        through = await dial_through(session, agent_id=agent_id, campaign_id=stopped)
    assert through.unassigned, "a stopped campaign was offered to ring through"
    made = len(engine._agents)

    outcome = await dispatch_due_callbacks(tenant_id, slots=5)

    assert outcome["dialled"] == 0 and len(engine._agents) == made
    assert (await _row(tenant_id, called_off))["status"] == "cancelled"
    stopped_row = await _row(tenant_id, of_stopped)
    assert stopped_row["status"] == "cancelled"
    assert stopped_row["last_refusal_rule"] == callbacks.CAMPAIGN_STOPPED_RULE
    assert await _held_ref(tenant_id, ended) is None
    assert await _held_ref(tenant_id, stopped) is None


# --- 4. a full workspace is said at the call-back's time ----------------------------------


async def test_no_free_setup_ends_the_call_back_at_its_time_naming_what_to_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    callback_id = await _due(tenant_id, agent_id, campaign_id)
    holders = [
        SlotHolder(kind="campaign", id=uuid7(), name="Other", removing=False),
        SlotHolder(kind="inbound_line", id=uuid7(), name="Front desk", removing=False),
    ]

    async def _full(*_a: Any, **_k: Any) -> None:
        raise ProblemError.business_rule(
            ENGINE_AGENT_ALLOWANCE_FULL_RULE,
            "Starting needs a free calling setup.",
            extensions=EngineAgentAllowanceFull(context="start", limit=2, holders=holders),
        )

    monkeypatch.setattr(agents_service, "_refuse_if_allowance_full", _full)

    outcome = await dispatch_due_callbacks(tenant_id, slots=5)

    assert outcome["dialled"] == 0
    row = await _row(tenant_id, callback_id)
    assert row["status"] == "refused", "a full workspace was left to run out of time"
    assert row["last_refusal_rule"] == ENGINE_AGENT_ALLOWANCE_FULL_RULE
    reason = str(row["last_refusal_reason"])
    assert reason.startswith(f"{DIRECT_CALL_LEAD} Your account can have 2, and both are in use")
    assert "stop a campaign" in reason.lower() and reason.endswith(CALL_BACK_NOW_STEP)
    assert await _held_ref(tenant_id, campaign_id) is None


@pytest.mark.parametrize("refusal", ["full", "nothing_to_ring_through"])
async def test_a_follow_ups_call_back_that_can_never_go_ends_its_follow_up(
    monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    """The run hears the reason now, rather than waiting on a call nobody will place."""
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    callback_id = await _due(tenant_id, agent_id, campaign_id)
    run_id = uuid7()
    await _exec(
        tenant_id,
        "UPDATE scheduled_callbacks SET source_execution_id = :k WHERE id = :c",
        k=runner.callback_key(run_id, "s1", 0),
        c=callback_id,
    )
    if refusal == "full":

        async def _full(*_a: Any, **_k: Any) -> None:
            raise ProblemError.business_rule(
                ENGINE_AGENT_ALLOWANCE_FULL_RULE,
                "Starting needs a free calling setup.",
                extensions=EngineAgentAllowanceFull(context="start", limit=2, holders=[]),
            )

        monkeypatch.setattr(agents_service, "_refuse_if_allowance_full", _full)
        rule = ENGINE_AGENT_ALLOWANCE_FULL_RULE
    else:
        await _exec(
            tenant_id, "UPDATE campaigns SET archived_at = now() WHERE id = :c", c=campaign_id
        )
        rule = NO_ASSIGNMENT_RULE
    ended: list[tuple[UUID, str]] = []

    async def _refused(_session: Any, ref: runner.CallbackRef, *, rule: str) -> None:
        ended.append((ref.run_id, rule))

    async def _waiting(*_a: Any) -> str:
        return "wanted"

    # The run itself is `follow_ups_runs_test`'s; here only what it is told matters.
    monkeypatch.setattr(runner, "callback_still_wanted", _waiting)
    monkeypatch.setattr(runner, "call_refused", _refused)
    assert (await dispatch_due_callbacks(tenant_id, slots=5))["dialled"] == 0
    assert (await _row(tenant_id, callback_id))["status"] == "refused"
    assert ended == [(run_id, rule)]


async def test_a_call_back_whose_setup_could_not_be_made_this_time_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status="completed")
    callback_id = await _due(tenant_id, agent_id, campaign_id)

    async def _down(*_a: Any, **_k: Any) -> None:
        raise ProblemError(kind="dependency", code="engine_unreachable", title="x", detail="x")

    async def _give_back_fails(*_a: Any, **_k: Any) -> int:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(callback_worker, "hold_for_dial", _down)
    # Nor does failing to tidy up after the calls undo what the visit settled.
    monkeypatch.setattr(callback_worker, "give_back_unneeded", _give_back_fails)
    outcome = await dispatch_due_callbacks(tenant_id, slots=5)
    assert (outcome["dialled"], outcome["blocked"]) == (0, 1)
    row = await _row(tenant_id, callback_id)
    assert row["status"] == "scheduled"
    assert row["last_refusal_rule"] == "engine_unreachable"


# --- 5. a follow-up's call ---------------------------------------------------------------


@pytest.mark.parametrize(("status", "callable_"), [("completed", True), ("cancelled", False)])
async def test_a_follow_up_gives_the_lead_to_the_agent_whose_ended_campaign_produced_it(
    status: str, callable_: bool
) -> None:
    tenant_id, agent_id = await _employee()
    campaign_id = await _campaign(tenant_id, agent_id, status=status)
    lead_id = uuid7()
    await _exec(
        tenant_id,
        "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, created_at, "
        "updated_at) VALUES (:id, :t, :a, :p, 'manual', 'new', now(), now())",
        id=lead_id,
        t=tenant_id,
        a=agent_id,
        p=_phone(),
    )
    await _exec(
        tenant_id,
        "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
        "campaign_id, lead_id, created_at, updated_at) VALUES (:id, :t, :a, :e, 'outbound', "
        "'completed', :c, :l, now(), now())",
        id=uuid7(),
        t=tenant_id,
        a=agent_id,
        e=f"exec_{uuid.uuid4().hex}",
        c=campaign_id,
        l=lead_id,
    )

    found = await _scalar(
        tenant_id,
        f"SELECT {lead_campaign_resolves_sql('agents')} FROM agents WHERE id = :aid",
        aid=agent_id,
        lid=lead_id,
    )

    assert found is callable_
