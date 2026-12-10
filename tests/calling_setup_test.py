"""Calling setup (D-716, 10 Oct 2026).

1. **The lead plan's clock.** Wait, hours, days, holidays and the four after-hours answers,
   pure arithmetic in IST.
2. **The plan as data.** Refusals in words; RLS (hard rule 1); a hold and its release.
3. **Retries.** Keys, booking only up to the plan's count, and standing down once answered.
4. **The caller lookup.** The variables (never a number), one answer per call, and an
   answer inside the engine's wait whatever the stores do.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from time import perf_counter
from typing import Any

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.crm import caller_lookup
from apps.api.db.session import tenant_session
from apps.api.ingest import lead_policy
from apps.api.ingest.lead_policy import DEFAULT_PLAN, LeadCallPlan, when_to_call
from apps.api.main import app as api_app
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from apps.api.worker import engine_lookups as lookup_route
from calevate_shared.engine_scope import vendor_id
from sqlalchemy import text
from tests.conftest import ACCEPT_CALLER_MEMORY_STATEMENT
from tests.smoke_pipeline_test import _seed_tenant

pytestmark = [pytest.mark.rls]


def ist(day: int, hour: int, minute: int = 0) -> datetime:
    """An IST wall-clock moment in October 2026 as a UTC instant (10 Oct is a Saturday)."""
    return datetime(2026, 10, day, hour, minute, tzinfo=UTC) - timedelta(hours=5, minutes=30)


# --- 1. the clock -------------------------------------------------------------------------


def test_the_default_plan_calls_at_once_inside_the_platform_window() -> None:
    assert when_to_call(DEFAULT_PLAN, ist(10, 11)).kind == "now"
    late = when_to_call(DEFAULT_PLAN, ist(10, 22))
    assert late.kind == "later" and late.at == ist(11, 9)


def test_a_wait_books_the_call_for_later_inside_hours() -> None:
    plan = LeadCallPlan(wait_seconds=120)
    timing = when_to_call(plan, ist(10, 11))
    assert timing.kind == "later" and timing.reason == "wait"
    assert timing.at == ist(10, 11, 2)


def test_after_hours_answers() -> None:
    base = LeadCallPlan(hours_start=time(10), hours_end=time(18))
    arrived = ist(10, 20)  # Saturday evening
    assert when_to_call(base, arrived).at == ist(11, 10)
    plus = when_to_call(
        LeadCallPlan(hours_start=time(10), hours_end=time(18), after_hours="open_plus_3h"), arrived
    )
    assert plus.at == ist(11, 13)
    early = ist(11, 7)  # Sunday before opening: "next day" skips today's opening
    nxt = when_to_call(
        LeadCallPlan(hours_start=time(10), hours_end=time(18), after_hours="next_day"), early
    )
    assert nxt.at == ist(12, 10)
    assert when_to_call(base, early).at == ist(11, 10)
    held = when_to_call(
        LeadCallPlan(hours_start=time(10), hours_end=time(18), after_hours="hold"), arrived
    )
    assert held.kind == "hold"


def test_closed_days_and_holidays_are_skipped() -> None:
    plan = LeadCallPlan(days=("mon", "tue", "wed", "thu", "fri"), holidays=(date(2026, 10, 12),))
    timing = when_to_call(plan, ist(10, 11))  # Saturday
    assert timing.kind == "later" and timing.at == ist(13, 9)  # Mon 12 is a holiday


def test_three_hours_after_a_short_day_moves_to_the_next_opening() -> None:
    plan = LeadCallPlan(hours_start=time(9), hours_end=time(11), after_hours="open_plus_3h")
    assert when_to_call(plan, ist(10, 20)).at == ist(12, 9)


def test_refusals_name_the_field() -> None:
    for bad, field in (
        (LeadCallPlan(hours_start=time(8)), "hours_start"),
        (LeadCallPlan(hours_start=time(12), hours_end=time(11)), "hours_start"),
        (LeadCallPlan(days=()), "days"),
        (LeadCallPlan(retry_attempts=4), "retry_attempts"),
        (LeadCallPlan(retry_interval_minutes=5), "retry_interval_minutes"),
    ):
        with pytest.raises(ProblemError) as caught:
            lead_policy.validated(bad)
        assert caught.value.fields and caught.value.fields[0]["field"] == field
    assert lead_policy.validated(LeadCallPlan(days=("sun", "mon"))).days == ("mon", "sun")


# --- 2/3. the plan as data, holds and retries -----------------------------------------------


async def _tenant() -> tuple[uuid.UUID, uuid.UUID]:
    tenant_id, agent_id = await _seed_tenant(f"plan_{uuid.uuid4().hex[:10]}")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = 'outbound' WHERE id = :a"), {"a": agent_id}
        )
    return tenant_id, agent_id


async def _lead(tenant_id: uuid.UUID, agent_id: uuid.UUID, **data: Any) -> uuid.UUID:
    lead_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
                "data, created_at, updated_at) VALUES (:id, :t, :a, :p, :n, 'webhook', 'new', "
                "CAST(:d AS jsonb), now(), now())"
            ),
            {
                "id": lead_id,
                "t": tenant_id,
                "a": agent_id,
                "p": data.pop("phone", "+919876543210"),
                "n": data.pop("name", None),
                "d": json.dumps(data),
            },
        )
    return lead_id


async def test_a_saved_plan_is_the_tenants_own() -> None:
    tenant_id, agent_id = await _tenant()
    other, _ = await _tenant()
    async with tenant_session(tenant_id) as session:
        stored, changed = await lead_policy.save_plan(
            session,
            tenant_id=tenant_id,
            plan=LeadCallPlan(
                calling_agent_id=agent_id,
                hours_start=time(10),
                detect_machines=True,
                retry_attempts=2,
            ),
            user_id=None,
        )
    assert changed and stored.hours_start == time(10)
    # The agent, wait and retries are "Call new leads"' (D-940) and no longer written here.
    assert stored.retry_attempts == 0 and stored.calling_agent_id is None
    async with tenant_session(tenant_id) as session:
        assert await lead_policy.machine_detection_on(session)
    async with tenant_session(other) as session:
        assert await lead_policy.load_plan(session) == DEFAULT_PLAN
        assert (
            await session.execute(text("SELECT count(*) FROM lead_call_policies"))
        ).scalar() == 0


async def test_an_answer_only_agent_cannot_call_new_leads() -> None:
    tenant_id, agent_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = 'inbound' WHERE id = :a"), {"a": agent_id}
        )
        # The calling agent is "Call new leads"' call step now (D-940); publishing it with an
        # agent that only answers is refused there.
        from apps.api.follow_ups import definition, service

        problems = await service.problems_of(
            session,
            definition.NewLeadTrigger(kind="new_lead"),
            definition.load_steps([{"id": "s1", "kind": "call", "agent_id": str(agent_id)}]),
            definition.Settings(),
        )
    assert [p.code for p in problems] == ["agent_cannot_call"]


async def test_a_held_lead_is_held_once_and_released_as_a_call_back() -> None:
    tenant_id, agent_id = await _tenant()
    other, _ = await _tenant()
    lead_id = await _lead(tenant_id, agent_id, name="Asha")
    async with tenant_session(tenant_id) as session:
        hold = await lead_policy.hold_lead(
            session, tenant_id=tenant_id, lead_id=lead_id, agent_id=agent_id, source="website_form"
        )
        again = await lead_policy.hold_lead(
            session, tenant_id=tenant_id, lead_id=lead_id, agent_id=agent_id, source="website_form"
        )
    assert hold is not None and again is None
    async with tenant_session(other) as session:
        assert await lead_policy.list_held(session) == []
    async with tenant_session(tenant_id) as session:
        held = await lead_policy.list_held(session)
        assert [h.lead_name for h in held] == ["Asha"]
        callback_id, _due = await lead_policy.release_held(
            session, tenant_id=tenant_id, hold_id=hold, user_id=None
        )
        key = (
            await session.execute(
                text("SELECT source_execution_id FROM scheduled_callbacks WHERE id = :c"),
                {"c": callback_id},
            )
        ).scalar()
        assert key == f"lead-release:{hold}"
        assert await lead_policy.count_held(session) == 0
        with pytest.raises(ProblemError) as settled:
            await lead_policy.drop_held(session, hold_id=hold, user_id=None)
        assert settled.value.detail == (
            "Someone on your team already had it released, and its call is booked."
        )
        second = await lead_policy.hold_lead(
            session, tenant_id=tenant_id, lead_id=lead_id, agent_id=agent_id, source="website_form"
        )
        assert second is not None
        me = uuid.uuid4()
        await lead_policy.drop_held(session, hold_id=second, user_id=me)
        with pytest.raises(ProblemError) as mine:
            await lead_policy.release_held(session, tenant_id=tenant_id, hold_id=second, user_id=me)
        assert mine.value.detail == "You already had it taken off the list."


async def _holds(tenant_id: uuid.UUID) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (await session.execute(text("SELECT count(*) FROM lead_call_holds"))).scalar() or 0
        )


async def test_both_erasures_take_a_held_lead_off_the_queue() -> None:
    """A hold left behind could be released into a call-back after the certificate."""
    from apps.api.compliance import tenant_erasure
    from apps.workers.retention import execute_deletion_request, execute_tenant_erasure

    tenant_id, agent_id = await _tenant()
    phone = "+919876500231"
    lead_id = await _lead(tenant_id, agent_id, phone=phone)
    kept = await _lead(tenant_id, agent_id, phone="+919876500232")
    request_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        for lead in (lead_id, kept):
            await lead_policy.hold_lead(
                session, tenant_id=tenant_id, lead_id=lead, agent_id=agent_id, source="webhook"
            )
        await session.execute(
            text(
                "INSERT INTO deletion_requests (id, tenant_id, phone_e164, scope, requested_at, "
                "created_at) VALUES (:i, :t, :p, 'all', now(), now())"
            ),
            {"i": request_id, "t": tenant_id, "p": phone},
        )
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(request_id)})
    assert await _holds(tenant_id) == 1

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET status = :s WHERE id = :t"),
            {"s": tenant_erasure.REQUIRED_STATUS, "t": tenant_id},
        )
    async with tenant_session(tenant_id) as session:
        record = await tenant_erasure.request_tenant_erasure(
            session, tenant_id=tenant_id, reason="engagement ended"
        )
    await execute_tenant_erasure({}, {"tenant_id": str(tenant_id), "request_id": str(record.id)})
    assert await _holds(tenant_id) == 0


def test_retry_keys_parse_back() -> None:
    assert lead_policy.new_lead_attempt("lead-ingest:abc:2026") == (0, "abc:2026")
    assert lead_policy.new_lead_attempt("lead-release:h1") == (0, "h1")
    assert lead_policy.new_lead_attempt(lead_policy.retry_key(2, "r")) == (2, "r")
    assert lead_policy.new_lead_attempt("exec_123") is None
    assert lead_policy.new_lead_attempt(None) is None


async def test_retries_are_booked_up_to_the_plan_and_stand_down_once_answered() -> None:
    tenant_id, agent_id = await _tenant()
    lead_id = await _lead(tenant_id, agent_id)
    plan = LeadCallPlan(retry_attempts=1, retry_interval_minutes=30)
    now = ist(10, 11)
    async with tenant_session(tenant_id) as session:
        first = await lead_policy.book_retry(
            session,
            tenant_id=tenant_id,
            plan=plan,
            lead_id=lead_id,
            agent_id=agent_id,
            phone_e164="+919876543210",
            attempt=0,
            root="r1",
            now=now,
        )
        assert first == ist(10, 11, 30)
        none = await lead_policy.book_retry(
            session,
            tenant_id=tenant_id,
            plan=plan,
            lead_id=lead_id,
            agent_id=agent_id,
            phone_e164="+919876543210",
            attempt=1,
            root="r1",
            now=now,
        )
        assert none is None
        verdict = await lead_policy.retry_still_wanted(
            session, lead_id=lead_id, phone_e164="+919876543210", booked_at=datetime.now(UTC)
        )
        assert verdict == "dial"
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, lead_id, engine_call_id, direction, "
                "to_e164, status, created_at, updated_at) VALUES (:id, :t, :a, :l, :e, "
                "'outbound', '+919876543210', 'completed', now(), now())"
            ),
            {
                "id": uuid.uuid4(),
                "t": tenant_id,
                "a": agent_id,
                "l": lead_id,
                "e": f"c_{uuid.uuid4()}",
            },
        )
        answered = await lead_policy.retry_still_wanted(
            session,
            lead_id=lead_id,
            phone_e164="+919876543210",
            booked_at=datetime.now(UTC) - timedelta(minutes=5),
        )
    assert answered == "answered"


# --- 4. the caller lookup -------------------------------------------------------------------


def test_cleaning_keeps_letters_and_drops_numbers_and_emails() -> None:
    assert caller_lookup.clean_name("Asha  Menon 98765") == "Asha Menon"
    assert caller_lookup.clean_name("రాఘవ") == "రాఘవ"
    assert caller_lookup.clean_name("12345") is None
    many = {f"k{i}": "x" * 200 for i in range(30)}
    bounded = caller_lookup.bounded(many)
    assert len(bounded) == caller_lookup.MAX_VALUES
    assert all(len(v) == caller_lookup.MAX_VALUE_CHARS for v in bounded.values())


async def test_variables_are_the_callers_name_and_nothing_else_of_the_lead() -> None:
    """Only values a `{{key}}` can use are sent: the platform fills nothing else."""
    tenant_id, agent_id = await _tenant()
    phone = "+919811122233"
    await _lead(
        tenant_id,
        agent_id,
        phone=phone,
        name="Ravi Kumar",
        need="Red chilli 5 kg",
        language="Telugu",
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET caller_memory_enabled = true WHERE id = :a"), {"a": agent_id}
        )
        await session.execute(ACCEPT_CALLER_MEMORY_STATEMENT, {"tid": tenant_id})
        values = await caller_lookup.caller_variables(session, agent_id=agent_id, phone_e164=phone)
    assert values == {"name": "Ravi Kumar", "lead_name": "Ravi Kumar", "first_name": "Ravi"}
    assert phone not in json.dumps(values) and "9811122233" not in json.dumps(values)


async def test_an_unknown_caller_gets_nothing() -> None:
    tenant_id, agent_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        values = await caller_lookup.caller_variables(
            session, agent_id=agent_id, phone_e164="+919000000001"
        )
    assert values == {}


@pytest.fixture
def on_bolna(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    yield


async def _route(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    ref = f"bolna:{uuid.uuid4()}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('bolna', :ref, :tid, :aid, true, "
                "now(), now())"
            ),
            {"ref": ref, "tid": tenant_id, "aid": agent_id},
        )
    return ref


async def _timed_lookup(
    ref: str, phone: str, execution_id: str | None = None
) -> tuple[httpx.Response, float]:
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        started = perf_counter()
        answer = await raw.get(
            "/v1/worker/engine-lookups/bolna",
            params={
                "contact_number": phone,
                "agent_id": vendor_id(ref),
                "execution_id": execution_id or str(uuid.uuid4()),
            },
            headers={"Authorization": f"Bearer {engine_callback_secret('bolna')}"},
        )
    return answer, perf_counter() - started


async def test_a_repeat_for_the_same_call_gets_the_same_answer_without_a_second_lookup(
    on_bolna: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A phone provider that repeats its request makes the engine ask again for one call."""
    tenant_id, agent_id = await _tenant()
    ref = await _route(tenant_id, agent_id)
    phone = "+919822233355"
    await _lead(tenant_id, agent_id, phone=phone, name="Ravi")
    looked: list[str] = []
    real = lookup_route.caller_variables

    async def counted(session: Any, **kwargs: Any) -> dict[str, str]:
        looked.append(kwargs["phone_e164"])
        return await real(session, **kwargs)

    monkeypatch.setattr(lookup_route, "caller_variables", counted)
    execution = str(uuid.uuid4())
    answers = [(await _timed_lookup(ref, phone, execution))[0] for _ in range(2)]
    assert [a.status_code for a in answers] == [200, 200]
    assert answers[0].json()["lead_name"] == answers[1].json()["lead_name"] == "Ravi"
    assert looked == [phone]


class _HungRedis:
    """A Redis that accepts the connection and never answers."""

    async def set(self, *_a: Any, **_k: Any) -> bool:
        await asyncio.sleep(30)
        return True

    async def get(self, *_a: Any, **_k: Any) -> None:
        await asyncio.sleep(30)


async def test_a_hung_redis_still_answers_the_caller_inside_the_engines_wait(
    on_bolna: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis only dedupes repeats; a store that stops answering must not hold the caller's
    ringing past the engine's wait (three seconds on Bolna, `customizations/
    identify-incoming-callers.md`)."""
    tenant_id, agent_id = await _tenant()
    ref = await _route(tenant_id, agent_id)
    phone = "+919822233366"
    await _lead(tenant_id, agent_id, phone=phone, name="Lata")
    monkeypatch.setattr(lookup_route, "get_redis", _HungRedis)
    answer, took = await _timed_lookup(ref, phone)
    assert took < 2.0
    assert answer.status_code == 200
    assert answer.json()["lead_name"] == "Lata"


async def test_a_slow_route_read_answers_at_once_with_blanks(
    on_bolna: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, agent_id = await _tenant()
    ref = await _route(tenant_id, agent_id)
    phone = "+919822233377"
    await _lead(tenant_id, agent_id, phone=phone, name="Uma")

    async def stuck(*_a: Any, **_k: Any) -> Any:
        await asyncio.sleep(30)

    monkeypatch.setattr(lookup_route, "lookup_route", stuck)
    answer, took = await _timed_lookup(ref, phone)
    assert took < lookup_route.SECRET_BUDGET_S + 1.0
    assert answer.status_code == 200
    assert answer.json()["lead_name"] == ""
