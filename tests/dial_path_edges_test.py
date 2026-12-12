"""The dial path's edges: which model a call answers on, which number a dial presents, where a
paying account's test call rings from, and the hold-off a throttled engine account starts."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import own_model, trial_calls
from apps.api.agents import service as agents_service
from apps.api.agents.own_model import own_model_choice_id
from apps.api.agents.service import LineDial, TrialDial
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import dial_lines
from apps.api.engine.fake import FakeEngine
from apps.api.engine.vendor_http import EngineRateLimitedError
from apps.api.inbound import lines
from apps.workers.agent_test_conversations import agent_in_call_model
from calevate_shared.engine import CallContext
from sqlalchemy import text
from tests.campaign_engine_agents_test import _campaign
from tests.conftest import create_org_with_receptionist
from tests.paid_test_call_fixtures import SCRIPT, own_number, paid_account
from tests.publish_fixtures import bolna_fake
from tests.trial_call_placement_test import Line, line  # noqa: F401
from tests.trial_test_calls_test import _end_trial_calls_of, _trial_tenant, open_hours  # noqa: F401


async def _tenant() -> tuple[UUID, UUID]:
    created = await create_org_with_receptionist(
        name="Edge Stores",
        slug=f"edge-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"])), UUID(str(created["agent_id"]))


async def _e164(tenant_id: UUID, number_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        value = await session.scalar(
            text("SELECT e164 FROM phone_numbers WHERE id = :id"), {"id": number_id}
        )
    return str(value)


# --- the model a call answers on ------------------------------------------------------------


async def test_the_test_loop_judges_against_the_model_the_agent_answers_calls_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The agent's own offerable choice; with none, the console default; on the fake, which
    runs no call on our model, none at all."""
    chosen = "gemini-edge-chosen"
    monkeypatch.setattr(
        own_model, "offerable_own_models", lambda: (chosen, get_settings().in_call_model_default)
    )
    tenant_id, agent_id = await _tenant()
    bolna = bolna_fake()

    assert await agent_in_call_model(tenant_id, agent_id, bolna) == (
        get_settings().in_call_model_default
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_model_id = :m WHERE id = :a"),
            {"m": own_model_choice_id(chosen), "a": agent_id},
        )
    assert await agent_in_call_model(tenant_id, agent_id, bolna) == chosen
    assert await agent_in_call_model(tenant_id, agent_id, FakeEngine()) is None


# --- the number a dial presents -------------------------------------------------------------


async def test_a_dial_through_a_line_presents_the_number_the_engine_routes_to_it() -> None:
    """Of the client's numbers, the one already routed to the line's engine agent, not the
    client's oldest; with none routed, the oldest."""
    tenant_id, agent_id = await _tenant()
    oldest = await own_number(tenant_id)
    routed = await own_number(tenant_id)
    through = LineDial(ref="ag_line", line_id=uuid.uuid4(), routed_number_ids=frozenset({routed}))

    async with tenant_session(tenant_id) as session:
        presented = await agents_service.presented_caller_ids(
            session, agent_id=agent_id, through_line=through
        )
        unrouted = await agents_service.presented_caller_ids(
            session,
            agent_id=agent_id,
            through_line=LineDial(ref="ag_line", line_id=through.line_id),
        )

    assert presented == [await _e164(tenant_id, routed)]
    assert unrouted == [await _e164(tenant_id, oldest)]


async def test_a_chosen_number_this_account_cannot_see_is_refused_not_stood_in_for() -> None:
    """Another account's number is never treated as one that stayed behind: the client's own
    number does not quietly stand in for it."""
    other_tenant, _other_agent = await _tenant()
    foreign = await own_number(other_tenant)
    tenant_id, agent_id = await _tenant()
    await own_number(tenant_id)

    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as refused:
            await agents_service.choose_caller_line(session, agent_id=agent_id, number_id=foreign)

    assert refused.value.code == agents_service.CAMPAIGN_NUMBER_UNAVAILABLE_CODE


# --- where a paying account's test call rings from ------------------------------------------


async def _record_dials(monkeypatch: pytest.MonkeyPatch) -> list[CallContext]:
    sent: list[CallContext] = []
    real = FakeEngine.start_outbound_call

    async def recording(self: FakeEngine, ref: str, to: str, ctx: CallContext) -> Any:
        sent.append(ctx)
        return await real(self, ref, to, ctx)

    monkeypatch.setattr(FakeEngine, "start_outbound_call", recording)
    return sent


async def test_a_paying_account_with_no_number_tests_a_draft_line_on_the_shared_line(
    line: Line,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, principal = await paid_account(line, monkeypatch)
    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session, tenant_id=tenant_id, agent_id=agent_id, name="Front desk", created_by=None
        )
        await lines.save_script(session, line_id, SCRIPT, author="owner")
    async with tenant_session(tenant_id) as session:
        placed = await trial_calls.place_trial_call(
            session,
            principal=principal,
            agent_id=agent_id,
            number="98765 43210",
            idempotency_key=str(uuid.uuid4()),
            line_id=line_id,
        )

    assert placed.status == "queued", placed
    assert len(line.shared_dials) == 1


async def test_a_campaigns_test_from_the_clients_own_number_rings_from_its_calling_number(
    line: Line,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, principal = await paid_account(line, monkeypatch)
    await own_number(tenant_id)
    calling = await own_number(tenant_id)
    campaign_id = await _campaign(tenant_id, agent_id, script=SCRIPT)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET number_id = :n WHERE id = :c"),
            {"n": calling, "c": campaign_id},
        )
    sent = await _record_dials(monkeypatch)

    async with tenant_session(tenant_id) as session:
        placed = await trial_calls.place_trial_call(
            session,
            principal=principal,
            agent_id=agent_id,
            number="98765 43210",
            idempotency_key=str(uuid.uuid4()),
            campaign_id=campaign_id,
        )

    assert placed.status == "queued", placed
    assert [ctx.from_e164 for ctx in sent] == [await _e164(tenant_id, calling)]
    assert line.shared_dials == []


# --- a throttled engine account -------------------------------------------------------------


class _ThrottledEngine(FakeEngine):
    """An engine account refusing every dial for its call ceiling."""

    def __init__(self) -> None:
        super().__init__()
        self.asked = 0

    async def start_outbound_call(self, ref: str, to: str, ctx: CallContext) -> str:
        self.asked += 1
        raise EngineRateLimitedError(retry_after_s=120)


async def _a_line_is_free(_session: Any) -> None:
    return None


async def test_a_dial_refused_for_the_engine_ceiling_holds_off_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
    open_hours: None,  # noqa: F811
) -> None:
    """The vendor's wait is honoured by every dial after it: the next is refused before it
    reaches the engine, rather than sent into the same refusal."""
    tenant_id, agent_id = await _trial_tenant()
    engine = _ThrottledEngine()
    monkeypatch.setattr(agents_service, "get_engine", lambda: engine)
    monkeypatch.setattr(agents_service, "engine_concurrency_cap", lambda: 5)
    monkeypatch.setattr(dial_lines, "engine_concurrency_cap", lambda *_a: 5)
    # The account's lines are another test's subject; here every dial finds one free.
    monkeypatch.setattr(agents_service, "_hold_engine_line", _a_line_is_free)
    await get_redis().delete(dial_lines._backoff_key())

    async def dial() -> None:
        async with tenant_session(tenant_id) as session:
            await agents_service.dispatch_call(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                lead_id=None,
                phone_e164="+919876543210",
                trial=TrialDial(from_e164="+918000000000", max_call_seconds=180),
            )

    try:
        with pytest.raises(EngineRateLimitedError):
            await dial()
        assert 60 < await dial_lines.dial_backoff_remaining_s() <= 120
        await _end_trial_calls_of(tenant_id)
        with pytest.raises(ProblemError) as held:
            await dial()
    finally:
        await get_redis().delete(dial_lines._backoff_key())
        await _end_trial_calls_of(tenant_id)

    assert held.value.code == "engine_rate_limited"
    assert engine.asked == 1


async def test_a_refusal_that_read_before_a_longer_one_wrote_never_shortens_the_hold_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two dials refused at once each read the hold-off before either wrote it. The one asking
    for the default wait must not cut short the one that asked for the vendor's longer wait."""
    monkeypatch.setattr(dial_lines, "engine_concurrency_cap", lambda *_a: 5)
    key = dial_lines._backoff_key()
    await get_redis().delete(key)

    async def read_before_the_other_wrote(_key: str) -> float:
        return 0.0

    monkeypatch.setattr(dial_lines, "_remaining_s", read_before_the_other_wrote)
    try:
        await dial_lines.start_dial_backoff(dial_lines.ENGINE_BACKOFF_MAX_S)
        await dial_lines.start_dial_backoff(None)
        assert await get_redis().pttl(key) > dial_lines.ENGINE_BACKOFF_DEFAULT_S * 1000
    finally:
        await get_redis().delete(key)
