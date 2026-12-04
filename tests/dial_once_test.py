"""One person, one call at a time, and nothing counted against them that never rang.

* a person the account is on a call with is not rung by a second door until it ends;
* a campaign contact or a call-back whose dispatch tick died before dialling goes back to
  waiting with its try, instead of spending it on a call nobody made;
* the missed-call message after a campaign's last try is not stopped by the cap on calls;
* a dial that fails before the engine is asked leaves no call reading as still on;
* a paying client is held to its calls at once where the engine does not hold it.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.agents import service as agents_service
from apps.api.callbacks import service as callbacks
from apps.api.compliance.service import (
    PERSON_CONTACT_PACING_RULE,
    PERSON_ON_A_CALL_RULE,
    check_dispatch,
)
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine
from apps.api.ingest.service import WINDOW_REFUSALS, next_allowed_dial, normalize_phone
from apps.api.tenancy import call_lines
from apps.api.worker.in_call_tools import (
    CALLED_OFF_BY_CALLER,
    ToolCall,
    cancel_callback_for,
)
from apps.workers import callbacks as callback_worker
from apps.workers import campaign_dispatch
from apps.workers.after_call_callbacks import Booked, book_requested_callback
from apps.workers.callbacks import dispatch_due_callbacks
from calevate_shared.engine import CallContext
from calevate_shared.extraction import ExtractionOutput
from calevate_shared.worker_api import CallbackCancelIn
from sqlalchemy import text
from tests.callback_dispatch_test import _book, _dialable_tenant, _row
from tests.campaign_dispatch_audit_test import _contacts, _launched, _tick_one_campaign
from tests.outbound_consent_policy_test import _fresh_phone, _gate
from tests.outbound_consent_policy_test import _tenant as _gate_tenant
from tests.person_contact_pacing_test import _call

pytestmark = pytest.mark.anyio

ABANDONED = campaign_dispatch._CLAIM_ABANDONED_AFTER + timedelta(minutes=1)


@pytest.fixture(autouse=True)
def _daytime(monkeypatch: pytest.MonkeyPatch) -> None:
    """11:00 IST, so a refusal here is never the clock's."""
    fixed = datetime(2026, 8, 11, 5, 30, tzinfo=UTC) + timedelta(hours=5, minutes=30)
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: fixed)


# --- one call at a time --------------------------------------------------------------


@pytest.mark.parametrize("status", ["queued", "ringing", "in_progress"])
async def test_a_person_on_a_call_with_the_account_is_not_rung_again(status: str) -> None:
    tenant_id, agent_id = await _gate_tenant("on-a-call")
    phone = _fresh_phone()
    live = await _call(tenant_id, agent_id, phone, ago=timedelta(minutes=2), status=status)

    refused = await _gate(tenant_id, agent_id, phone)
    assert refused.rule == PERSON_ON_A_CALL_RULE
    assert refused.reason

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET status = 'completed' WHERE id = :id"), {"id": live}
        )
    assert (await _gate(tenant_id, agent_id, phone)).allowed is True


async def test_a_caller_on_the_line_now_is_not_rung() -> None:
    tenant_id, agent_id = await _gate_tenant("rang-in")
    phone = _fresh_phone()
    call_id = await _call(
        tenant_id,
        agent_id,
        "+919000000001",
        ago=timedelta(minutes=2),
        direction="inbound",
        status="in_progress",
    )
    assert (await _gate(tenant_id, agent_id, phone)).allowed is True
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET from_e164 = :p WHERE id = :id"), {"p": phone, "id": call_id}
        )
    assert (await _gate(tenant_id, agent_id, phone)).rule == PERSON_ON_A_CALL_RULE


async def test_another_accounts_call_and_one_whose_end_was_lost_hold_nobody() -> None:
    first, first_agent = await _gate_tenant("live-a")
    second, second_agent = await _gate_tenant("live-b")
    phone = _fresh_phone()
    await _call(first, first_agent, phone, ago=timedelta(minutes=2), status="in_progress")
    await _call(second, second_agent, phone, ago=timedelta(hours=3), status="queued")
    assert (await _gate(second, second_agent, phone)).allowed is True


async def test_two_dials_to_one_person_in_the_same_instant_are_one_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both passed the gate; only the first to write its row rings."""
    tenant_id, agent_id = await _dialable_tenant()
    phone = _fresh_phone()
    rung: list[str] = []
    engine = get_engine()
    place = engine.start_outbound_call

    async def slowly(ref: str, to: str, ctx: CallContext) -> str:
        rung.append(to)
        await asyncio.sleep(0.2)
        return await place(ref, to, ctx)

    monkeypatch.setattr(engine, "start_outbound_call", slowly)

    async def dial(to: str) -> object:
        async with tenant_session(tenant_id) as session:
            return await agents_service.dispatch_call(
                session, tenant_id=tenant_id, agent_id=agent_id, lead_id=None, phone_e164=to
            )

    other = _fresh_phone()
    answers = await asyncio.gather(
        dial(phone), dial(phone), dial(phone), dial(other), return_exceptions=True
    )
    refused = [a for a in answers if isinstance(a, ProblemError)]
    assert [r.code for r in refused] == [PERSON_ON_A_CALL_RULE] * 2
    assert all(agents_service.dial_was_not_placed(r) for r in refused)
    assert sorted(rung) == sorted([phone, other]), "one call each, and nobody else waits"


async def test_a_new_lead_who_is_on_a_call_is_booked_for_after_it() -> None:
    assert PERSON_ON_A_CALL_RULE in WINDOW_REFUSALS
    now = datetime(2026, 8, 11, 6, 30, tzinfo=UTC)
    due = await next_allowed_dial(PERSON_ON_A_CALL_RULE, now=now)
    assert now < due <= now + timedelta(minutes=10)


# --- messages are not calls ----------------------------------------------------------


async def test_the_cap_on_calls_does_not_stop_the_message_after_the_last_one() -> None:
    """Three tries in an afternoon is the standard campaign, and the cap is three calls."""
    tenant_id, agent_id = await _gate_tenant("last-try")
    phone = _fresh_phone()
    for hours in (3, 2, 1):
        await _call(tenant_id, agent_id, phone, ago=timedelta(hours=hours), status="no_answer")
    assert (await _gate(tenant_id, agent_id, phone)).rule == PERSON_CONTACT_PACING_RULE
    async with tenant_session(tenant_id) as session:
        message = await check_dispatch(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=phone, places_call=False
        )
    assert message.allowed is True, message.rule


# --- a tick that died before dialling ------------------------------------------------


async def _age_claims(tenant_id: uuid.UUID, campaign_id: uuid.UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaign_contacts SET last_attempt_at = last_attempt_at - :ago "
                "WHERE campaign_id = :c AND status = 'dialing'"
            ),
            {"c": campaign_id, "ago": ABANDONED},
        )


async def test_a_contact_the_tick_never_reached_keeps_its_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deploy lands while the first of two claimed contacts is being dialled."""
    tenant_id, _, campaign_id, _, _ = await _launched(phones=("9876870001", "9876870002"), slider=2)
    real = agents_service.dispatch_call

    async def then_cancelled(*args: object, **kwargs: object) -> str:
        await real(*args, **kwargs)  # type: ignore[arg-type]
        raise asyncio.CancelledError

    monkeypatch.setattr(campaign_dispatch, "dispatch_call", then_cancelled)
    with pytest.raises(asyncio.CancelledError):
        await _tick_one_campaign(tenant_id, campaign_id, slots=2)
    monkeypatch.setattr(campaign_dispatch, "dispatch_call", real)
    assert await _contacts(tenant_id, campaign_id) == [("dialing", 1), ("dialing", 1)]

    # The tick may still be running: nothing is taken from it yet.
    await _tick_one_campaign(tenant_id, campaign_id, slots=0)
    assert await _contacts(tenant_id, campaign_id) == [("dialing", 1), ("dialing", 1)]

    async with tenant_session(tenant_id) as session:
        # Only the one nobody dialled looks old: the dialled one's call is as old as its claim.
        await session.execute(
            text("UPDATE calls SET created_at = created_at - :ago"), {"ago": ABANDONED}
        )
    await _age_claims(tenant_id, campaign_id)
    await _tick_one_campaign(tenant_id, campaign_id, slots=0)
    assert await _contacts(tenant_id, campaign_id) == [("dialing", 1), ("pending", 0)]

    again = await _tick_one_campaign(tenant_id, campaign_id, slots=1)
    assert again["dialled"] == 1
    assert await _contacts(tenant_id, campaign_id) == [("dialing", 1), ("dialing", 1)]


async def test_a_later_try_the_tick_never_made_is_not_read_from_the_earlier_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The contact still points at its first, unanswered call. Read as this try's, it spent
    the person's second one on a phone nobody rang."""
    tenant_id, _, campaign_id, _, _ = await _launched(phones=("9876870003",), slider=1)
    await _tick_one_campaign(tenant_id, campaign_id, slots=1)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET status = 'no_answer', created_at = now() - interval '2 hours', "
                "updated_at = now() - interval '2 hours'"
            )
        )
        await session.execute(
            text(
                "UPDATE campaign_contacts SET status = 'dialing', attempts = 2, "
                "last_attempt_at = now() - :ago WHERE campaign_id = :c"
            ),
            {"c": campaign_id, "ago": ABANDONED},
        )
    await _tick_one_campaign(tenant_id, campaign_id, slots=0)
    assert await _contacts(tenant_id, campaign_id) == [("pending", 1)]


async def test_a_call_back_the_tick_never_reached_is_made_on_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _dialable_tenant()
    callback_id = await _book(tenant_id, agent_id)

    async def killed(*_args: object, **_kwargs: object) -> str:
        raise asyncio.CancelledError

    with monkeypatch.context() as patched:
        patched.setattr(callback_worker, "dispatch_call", killed)
        with pytest.raises(asyncio.CancelledError):
            await dispatch_due_callbacks(tenant_id, slots=5)
    assert (await _row(tenant_id, callback_id))["status"] == "dialing"

    assert (await dispatch_due_callbacks(tenant_id, slots=5))["dialled"] == 0
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE scheduled_callbacks SET updated_at = now() - :ago WHERE id = :id"),
            {"id": callback_id, "ago": ABANDONED},
        )
    assert (await dispatch_due_callbacks(tenant_id, slots=5))["dialled"] == 1
    row = await _row(tenant_id, callback_id)
    assert (row["status"], row["attempts"]) == ("dialing", 1)


def test_a_call_backs_claim_outlives_the_longest_tick() -> None:
    from apps.api.callbacks.service import CLAIM_ABANDONED_AFTER

    assert CLAIM_ABANDONED_AFTER.total_seconds() > campaign_dispatch.TICK_LEASE_TTL_S


# --- two calls, two times ------------------------------------------------------------


async def _promise(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, phone: str, *, called: timedelta
) -> tuple[uuid.UUID, uuid.UUID]:
    """A call back asked for on a call made `called` ago: `(call, call-back)`."""
    call_id = await _call(tenant_id, agent_id, phone, ago=called)
    async with tenant_session(tenant_id) as session:
        booked = await callbacks.book(
            session,
            callback_id=uuid7(),
            tenant_id=tenant_id,
            agent_id=agent_id,
            source_call_id=call_id,
            source_execution_id=f"exec_{call_id}",
            lead_id=None,
            phone_e164=phone,
            requested_at=datetime.now(UTC) + timedelta(days=1),
            booked_at=datetime.now(UTC),
            note=None,
            language=None,
        )
    assert booked is not None
    return call_id, booked[0]


async def _read_again(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    phone: str,
    call_id: uuid.UUID,
    *,
    time_named: str | None,
) -> Booked | None:
    async with tenant_session(tenant_id) as session:
        return await book_requested_callback(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            call_id=call_id,
            engine_call_id=None,
            phone_e164=phone,
            call_at=datetime.now(UTC),
            extraction=ExtractionOutput(
                callback_requested=True, requested_callback_time=time_named
            ),
            opted_out=False,
        )


async def _says_booked(tenant_id: uuid.UUID, call_id: uuid.UUID) -> None:
    """The call as its reading stored it: it ended with this call back booked."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET outcome_tag = 'call_back_booked', next_step_by = 'business', "
                "next_step = 'Call back booked for Fri 5 Dec, 1:33 pm.', ended_at = now() "
                "WHERE id = :c"
            ),
            {"c": call_id},
        )


async def _says(tenant_id: uuid.UUID, call_id: uuid.UUID) -> tuple[str | None, str | None]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT outcome_tag, next_step FROM calls WHERE id = :c"), {"c": call_id}
            )
        ).one()
    return row[0], row[1]


async def test_a_new_time_on_a_later_call_replaces_the_one_asked_for_before() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    phone = _fresh_phone()
    first_call, first = await _promise(tenant_id, agent_id, phone, called=timedelta(hours=3))
    await _says_booked(tenant_id, first_call)
    later_call = await _call(tenant_id, agent_id, phone, ago=timedelta(hours=1))

    booked = await _read_again(tenant_id, agent_id, phone, later_call, time_named="17:00")
    assert booked is not None
    assert (await _row(tenant_id, booked.callback_id))["status"] == "scheduled"
    replaced = await _row(tenant_id, first)
    assert replaced["status"] == "cancelled"
    assert replaced["last_refusal_reason"] == callbacks.REPLACED_BY_CALLER_REASON
    assert await _says(tenant_id, first_call) == ("answered", None), "it no longer promises one"


async def test_a_later_call_that_names_no_time_keeps_the_time_they_have() -> None:
    """One call back, on the call they last asked on, so that call does not read as needing
    somebody while one is booked."""
    tenant_id, agent_id = await _dialable_tenant()
    phone = _fresh_phone()
    first_call, first = await _promise(tenant_id, agent_id, phone, called=timedelta(hours=3))
    await _says_booked(tenant_id, first_call)
    later_call = await _call(tenant_id, agent_id, phone, ago=timedelta(hours=1))

    booked = await _read_again(tenant_id, agent_id, phone, later_call, time_named=None)
    assert booked is not None
    was = await _row(tenant_id, first)
    assert (was["status"], booked.at, booked.time_from) == (
        "cancelled",
        was["requested_at"],
        "caller",
    )
    assert await _says(tenant_id, first_call) == ("answered", None)
    async with tenant_session(tenant_id) as session:
        waiting = await session.scalar(
            text(
                "SELECT count(*) FROM scheduled_callbacks "
                "WHERE phone_e164 = :p AND status = 'scheduled'"
            ),
            {"p": phone},
        )
    assert waiting == 1


async def test_an_old_call_read_again_does_not_undo_a_newer_promise() -> None:
    tenant_id, agent_id = await _dialable_tenant()
    phone = _fresh_phone()
    old_call = await _call(tenant_id, agent_id, phone, ago=timedelta(hours=5))
    _, newer = await _promise(tenant_id, agent_id, phone, called=timedelta(hours=1))
    assert await _read_again(tenant_id, agent_id, phone, old_call, time_named="17:00") is None
    assert (await _row(tenant_id, newer))["status"] == "scheduled"


async def test_dont_ring_me_back_is_not_read_as_never_call_me(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller called a call back off: the owner was told they are on do-not-call."""
    tenant_id, agent_id = await _dialable_tenant()
    phone = _fresh_phone()
    call_id, promised = await _promise(tenant_id, agent_id, phone, called=timedelta(minutes=1))
    ended: list[str] = []

    async def stop(_session: object, *, phones: object, reason: str) -> int:
        ended.append(reason)
        return 0

    async def locate(_session: object) -> ToolCall:
        return ToolCall(call_id, agent_id, "outbound", None, phone)

    monkeypatch.setattr("apps.api.follow_ups.runner.stop_for_phones", stop)
    said = await cancel_callback_for(tenant_id, CallbackCancelIn(), locate=locate)
    assert said.status == "cancelled" and ended == [CALLED_OFF_BY_CALLER]
    assert (await _row(tenant_id, promised))["status"] == "cancelled"


# --- a dial that failed before the engine was asked ----------------------------------


async def test_a_dial_that_fails_before_the_engine_is_asked_leaves_no_call_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _dialable_tenant()
    phone = _fresh_phone()

    async def broken(*_args: object, **_kwargs: object) -> str:
        raise RuntimeError("the read failed")

    monkeypatch.setattr("apps.api.campaigns.contact_details.known_name", broken)
    with pytest.raises(RuntimeError):
        async with tenant_session(tenant_id) as session:
            await agents_service.dispatch_call(
                session, tenant_id=tenant_id, agent_id=agent_id, lead_id=None, phone_e164=phone
            )
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status, not_placed_reason FROM calls WHERE to_e164 = :p"),
                {"p": phone},
            )
        ).one()
        assert tuple(row) == ("failed", "refused")
        decision = await check_dispatch(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=phone
        )
    assert decision.allowed is True, decision.rule


# --- calls at once -------------------------------------------------------------------


async def test_a_paying_client_is_held_to_its_calls_at_once_where_the_engine_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _gate_tenant("lines")
    async with tenant_session(tenant_id) as session:
        lines = (await call_lines.read_call_lines(session, tenant_id=tenant_id)).lines
    for _ in range(lines - 1):
        await _call(
            tenant_id, agent_id, _fresh_phone(), ago=timedelta(minutes=1), status="in_progress"
        )
    async with tenant_session(tenant_id) as session:
        await call_lines.hold_account_line(session, tenant_id=tenant_id)
    await _call(tenant_id, agent_id, _fresh_phone(), ago=timedelta(minutes=1), status="queued")
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as full:
            await call_lines.hold_account_line(session, tenant_id=tenant_id)
        # A client's own workspace holds it there, and answers for it.
        monkeypatch.setattr(call_lines, "engine_has_workspaces", lambda *_a: True)
        await call_lines.hold_account_line(session, tenant_id=tenant_id)
    assert full.value.code == call_lines.CALL_LINES_BUSY_RULE
    assert agents_service.dial_was_not_placed(full.value) is True


# --- numbers as people write them ----------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("+91 98765 4321", None),
        ("+91 98765 432100", None),
        ("0091 98765 43210", "+919876543210"),
        ("+91 40 2345 6789", "+914023456789"),
        ("+91 1800 123 4567", "+9118001234567"),
        ("+1 415 555 2671", "+14155552671"),
    ],
)
def test_an_indian_number_has_an_indian_numbers_length(typed: str, stored: str | None) -> None:
    assert normalize_phone(typed) == stored
