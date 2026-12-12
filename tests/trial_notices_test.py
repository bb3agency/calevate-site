"""The two trial emails (D-685): "your trial has started" and "it ends in about a day".

Pinned: each is sent once and only once (a claim on the trial row, not a memory of having
sent it); the ending notice goes out only inside its 24-hour window; nothing is sent for a
trial that has ended or been stopped; one tenant's job cannot see or claim another's
trial; and neither email carries a rupee figure or what the trial costs us.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.billing import trial_routes
from apps.api.billing.trial_routes import router as trial_router
from apps.api.billing.trial_routes import start_trial_confirmation
from apps.api.billing.trials import end_trial, read_trial, start_trial
from apps.api.core.errors import install_error_handlers
from apps.api.core.owner_text import ist_moment
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import trial_notices
from apps.workers.trial_notices import (
    TRIAL_STARTED_NOTICE_JOB,
    notify_ending_if_due,
    notify_trial_started,
)
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist, mark_paid_for_tests

pytestmark = [pytest.mark.rls]


class Recorder:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        self.sent.append({"to": to, "subject": subject, "body": body, "html": html or ""})
        return True


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    recorder = Recorder()
    monkeypatch.setattr(trial_notices, "get_transport", lambda _purpose=None: recorder)
    return recorder


async def _tenant(
    plan_tier: str = "self_serve", email: str | None = "owner@example.test", *, paid: bool = True
) -> UUID:
    created = await create_org_with_receptionist(
        name="Raghava Organics",
        slug=f"trialmail-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=email,
        language="te-IN",
        created_by=None,
    )
    tenant_id = UUID(str(created["id"]))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET plan_tier = :tier WHERE id = :i"),
            {"tier": plan_tier, "i": tenant_id},
        )
    if paid:
        # A paid account's trial is the billing gift; an unpaid one's is test calls only.
        await mark_paid_for_tests(tenant_id)
    return tenant_id


async def _open(tenant_id: UUID, *, days: int, at: datetime | None = None) -> UUID:
    async with tenant_session(tenant_id) as session:
        state = await start_trial(
            session, tenant_id=tenant_id, days=days, actor_user_id=None, at=at
        )
    return state.id


async def _started_payloads(tenant_id: UUID) -> list[dict[str, Any]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = :job "
                    "AND payload->>'tenant_id' = :t"
                ),
                {"job": TRIAL_STARTED_NOTICE_JOB, "t": str(tenant_id)},
            )
        ).all()
    return [dict(row[0]) for row in rows]


async def _admin_token() -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'operator', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}"


async def _open_through_the_route(tenant_id: UUID, days: int = 3) -> str:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(trial_router)
    token = await _admin_token()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        posted = await http.post(
            f"/v1/admin/tenants/{tenant_id}/trial",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": start_trial_confirmation(tenant_id, days),
            },
            json={"days": days, "reason": "Founder promised three days.", "free_minutes": 30},
        )
    assert posted.status_code == 201, posted.text
    return str(posted.json()["trial_id"])


def _assert_no_money(body: str) -> None:
    lowered = body.lower()
    assert "₹" not in body and "inr" not in lowered
    assert "cost" not in lowered


# --- the start notice --------------------------------------------------------------


def test_the_api_and_the_worker_name_the_same_job() -> None:
    assert trial_routes.TRIAL_STARTED_NOTICE_JOB == TRIAL_STARTED_NOTICE_JOB


async def test_starting_a_trial_promises_one_email_and_it_is_sent_once(mailbox: Recorder) -> None:
    tenant_id = await _tenant()
    trial_id = await _open_through_the_route(tenant_id, days=3)

    payloads = await _started_payloads(tenant_id)
    assert payloads == [{"tenant_id": str(tenant_id), "trial_id": trial_id}]

    first = await notify_trial_started({"job_try": 1}, payloads[0])
    again = await notify_trial_started({"job_try": 2}, payloads[0])

    assert (first, again) == ("sent", "already_sent")
    assert len(mailbox.sent) == 1
    mail = mailbox.sent[0]
    assert mail["to"] == "owner@example.test"
    assert mail["subject"] == "Your free trial has started"
    assert "It runs for 3 days, until " in mail["body"] and " IST." in mail["body"]
    assert "calls are on us" in mail["body"]
    assert "/billing?tab=credits" in mail["body"], "a prepaid client gets a top-up link"
    _assert_no_money(mail["body"])


async def test_an_invoiced_client_is_told_their_invoice_carries_on(mailbox: Recorder) -> None:
    tenant_id = await _tenant(plan_tier="managed")
    trial_id = await _open(tenant_id, days=5)

    await notify_trial_started({}, {"tenant_id": str(tenant_id), "trial_id": str(trial_id)})

    body = mailbox.sent[0]["body"]
    assert "billed on your monthly invoice as usual" in body
    assert "calls are paid from your calling credit" not in body
    assert "/billing?tab=credits" not in body
    _assert_no_money(body)


async def test_no_start_email_for_a_trial_that_already_ended(mailbox: Recorder) -> None:
    tenant_id = await _tenant()
    trial_id = await _open(tenant_id, days=5)
    async with tenant_session(tenant_id) as session:
        await end_trial(session, tenant_id=tenant_id, outcome="stopped", reason="Opened in error.")

    outcome = await notify_trial_started(
        {}, {"tenant_id": str(tenant_id), "trial_id": str(trial_id)}
    )

    assert outcome == "trial_not_active"
    assert mailbox.sent == []


async def test_no_start_email_without_an_address_and_nothing_is_claimed(
    mailbox: Recorder,
) -> None:
    tenant_id = await _tenant(email=None)
    trial_id = await _open(tenant_id, days=5)

    outcome = await notify_trial_started(
        {}, {"tenant_id": str(tenant_id), "trial_id": str(trial_id)}
    )

    assert outcome == "no_billing_email"
    assert mailbox.sent == []


# --- the ending notice -------------------------------------------------------------


async def test_the_ending_email_goes_once_inside_the_window(mailbox: Recorder) -> None:
    tenant_id = await _tenant()
    now = datetime.now(UTC)
    # Opened two days ago for three: it ends 24 hours from now.
    await _open(tenant_id, days=3, at=now - timedelta(days=2))

    first = await notify_ending_if_due(tenant_id, now=now)
    later = await notify_ending_if_due(tenant_id, now=now + timedelta(hours=1))

    assert (first, later) == ("sent", "already_sent")
    assert len(mailbox.sent) == 1
    mail = mailbox.sent[0]
    assert mail["subject"] == "Your free trial ends in about a day"
    assert "Your free trial ends at " in mail["body"] and " IST." in mail["body"]
    assert "Add credit now so calls carry on" in mail["body"]
    assert "/billing?tab=credits" in mail["body"]
    _assert_no_money(mail["body"])


async def test_no_ending_email_before_the_window(mailbox: Recorder) -> None:
    tenant_id = await _tenant()
    now = datetime.now(UTC)
    await _open(tenant_id, days=3, at=now)

    assert await notify_ending_if_due(tenant_id, now=now) == "not_yet"
    assert await notify_ending_if_due(tenant_id, now=now + timedelta(hours=47)) == "not_yet"
    assert mailbox.sent == []


async def test_a_one_day_trial_gets_no_ending_email(mailbox: Recorder) -> None:
    """Its whole length is inside the window, and its start email already names the end."""
    tenant_id = await _tenant()
    now = datetime.now(UTC)
    await _open(tenant_id, days=1, at=now)

    assert await notify_ending_if_due(tenant_id, now=now + timedelta(hours=1)) == "too_short"
    assert mailbox.sent == []


async def test_no_ending_email_for_a_stopped_or_lapsed_trial(mailbox: Recorder) -> None:
    stopped = await _tenant()
    now = datetime.now(UTC)
    await _open(stopped, days=3, at=now - timedelta(days=2))
    async with tenant_session(stopped) as session:
        await end_trial(session, tenant_id=stopped, outcome="converted", reason="They bought.")
    assert await notify_ending_if_due(stopped, now=now) == "none"

    lapsed = await _tenant()
    await _open(lapsed, days=3, at=now - timedelta(days=4))
    # Past its end, not yet swept: still `active` in the row, over by the clock.
    assert await notify_ending_if_due(lapsed, now=now) == "none"

    assert mailbox.sent == []


async def test_the_invoiced_ending_email_asks_for_nothing(mailbox: Recorder) -> None:
    tenant_id = await _tenant(plan_tier="managed")
    now = datetime.now(UTC)
    await _open(tenant_id, days=4, at=now - timedelta(days=3, hours=1))

    assert await notify_ending_if_due(tenant_id, now=now) == "sent"
    body = mailbox.sent[0]["body"]
    assert "billed on your monthly invoice as usual" in body
    assert "Add credit" not in body
    _assert_no_money(body)


async def test_an_account_that_has_not_paid_is_told_its_trial_is_test_calls(
    mailbox: Recorder,
) -> None:
    """An unpaid account's trial answers no calls and calls no leads (D-697). Both emails
    told it an empty balance did not stop its agents "making or answering calls" and that
    after the trial they would "stop answering incoming ones", and neither named the free
    minutes that can end the trial first."""
    tenant_id = await _tenant(paid=False)
    trial_id = await _open_through_the_route(tenant_id, days=3)
    await notify_trial_started({}, {"tenant_id": str(tenant_id), "trial_id": trial_id})
    started = mailbox.sent[0]["body"]
    assert "or until you have used your 30 free minutes of test calls" in started
    assert "Place test calls from your dashboard" in started
    assert "once you add credit and verify your business" in started
    assert "answering calls" not in started and "stop answering" not in started
    _assert_no_money(started)

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE tenant_trials SET started_at = now() - interval '52 hours', "
                "ends_at = now() + interval '20 hours' WHERE id = :t"
            ),
            {"t": UUID(trial_id)},
        )
    now = datetime.now(UTC)
    assert await notify_ending_if_due(tenant_id, now=now) == "sent"
    ending = mailbox.sent[1]["body"]
    assert "or sooner if your 30 free minutes of test calls run out first" in ending
    assert "After that, test calls stop." in ending
    assert "stop answering" not in ending
    _assert_no_money(ending)


def test_an_unpaid_invoiced_account_is_not_told_to_add_credit() -> None:
    from apps.api.billing.trials import TrialState

    trial = TrialState(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        status="active",
        started_at=datetime(2026, 10, 1, tzinfo=UTC),
        ends_at=datetime(2026, 10, 4, tzinfo=UTC),
        days=3,
        ended_at=None,
        ended_reason=None,
        erase_after=None,
        erasure_filed_at=None,
        started_by=None,
        free_minutes=None,
    )
    body = trial_notices.compose_started(
        trial=trial, prepaid=False, business="Acme", slug="s", restricted=True
    ).text
    assert "once your account is set up for billing" in body
    assert "add credit" not in body.lower()
    assert "whichever comes first" not in body


# --- tenancy -----------------------------------------------------------------------


async def test_one_tenant_cannot_see_or_claim_another_tenants_trial(mailbox: Recorder) -> None:
    owner = await _tenant()
    neighbour = await _tenant()
    now = datetime.now(UTC)
    trial_id = await _open(owner, days=3, at=now - timedelta(days=2))

    # The neighbour's sweep step finds no trial at all.
    assert await notify_ending_if_due(neighbour, now=now) == "none"
    # A start payload naming the owner's trial under the neighbour's tenant sends nothing.
    assert (
        await notify_trial_started({}, {"tenant_id": str(neighbour), "trial_id": str(trial_id)})
        == "trial_not_active"
    )
    # And RLS refuses the claim itself from the neighbour's session.
    async with tenant_session(neighbour) as session:
        claimed = (
            await session.execute(
                text(
                    "UPDATE tenant_trials SET ending_notice_sent_at = now() "
                    "WHERE id = :id RETURNING id"
                ),
                {"id": trial_id},
            )
        ).first()
    assert claimed is None
    assert mailbox.sent == []

    # The owner's own notice is untouched by any of that.
    assert await notify_ending_if_due(owner, now=now) == "sent"


def test_the_end_time_is_written_in_ist() -> None:
    assert ist_moment(datetime(2026, 10, 10, 17, 28, tzinfo=UTC)) == "10 Oct 2026, 10:58 pm IST"
    assert ist_moment(datetime(2026, 10, 10, 3, 5, tzinfo=UTC)) == "10 Oct 2026, 08:35 am IST"


# --- the free minutes running out -----------------------------------------------------


def test_the_minutes_used_job_name_is_the_registered_function() -> None:
    from apps.workers import trials as trials_worker

    assert (
        trial_notices.notify_trial_minutes_used.__name__
        == trials_worker.TRIAL_MINUTES_USED_NOTICE_JOB
    )


async def _used_test_call(tenant_id: UUID, *, seconds: int) -> None:
    async with tenant_session(tenant_id) as session:
        agent_id = (
            await session.execute(text("SELECT id FROM agents ORDER BY created_at LIMIT 1"))
        ).scalar_one()
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, to_e164, "
                "status, trial_call, duration_s, created_at, updated_at) VALUES (:i, :t, :a, :e, "
                "'outbound', '+919876500002', 'completed', true, :d, now(), now())"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{uuid.uuid4().hex[:12]}",
                "d": seconds,
            },
        )


async def test_free_minutes_used_up_end_the_trial_and_send_one_email(mailbox: Recorder) -> None:
    """The test-call gate refused once the minutes were used, but nothing told the client:
    the trial was recorded ended at the next daily sweep and no email ever went out."""
    from apps.workers import trials as trials_worker

    tenant_id = await _tenant(paid=False)
    now = datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        trial = await start_trial(
            session, tenant_id=tenant_id, days=7, actor_user_id=None, at=now, free_minutes=2
        )
    await _used_test_call(tenant_id, seconds=130)

    assert await trials_worker.close_if_minutes_used(tenant_id, now=now) is True
    assert await trials_worker.close_if_minutes_used(tenant_id, now=now) is False
    async with untenanted_session() as session:
        payloads = (
            (
                await session.execute(
                    text(
                        "SELECT payload FROM outbox_messages WHERE job = :j "
                        "AND payload->>'tenant_id' = :t"
                    ),
                    {"j": trials_worker.TRIAL_MINUTES_USED_NOTICE_JOB, "t": str(tenant_id)},
                )
            )
            .scalars()
            .all()
        )
    assert [dict(p) for p in payloads] == [
        {"tenant_id": str(tenant_id), "trial_id": str(trial.id)}
    ], "promised once, in the transaction that ended the trial"
    async with tenant_session(tenant_id) as session:
        ended = await read_trial(session, tenant_id=tenant_id)
    assert ended is not None and ended.status == "expired"

    assert await trial_notices.notify_trial_minutes_used({}, dict(payloads[0])) == "sent"
    mail = mailbox.sent[0]
    assert mail["subject"] == "Your free test minutes are used"
    assert "You have used the 2 free minutes of test calls" in mail["body"]
    assert "add credit and verify your business" in mail["body"]
    assert "contact us" in mail["body"]
    _assert_no_money(mail["body"])


async def test_unused_minutes_end_nothing(mailbox: Recorder) -> None:
    from apps.workers import trials as trials_worker

    tenant_id = await _tenant(paid=False)
    now = datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        await start_trial(
            session, tenant_id=tenant_id, days=7, actor_user_id=None, at=now, free_minutes=5
        )
    await _used_test_call(tenant_id, seconds=60)
    assert await trials_worker.close_if_minutes_used(tenant_id, now=now) is False
    assert mailbox.sent == []


def test_a_paid_account_is_told_its_calls_carry_on() -> None:
    from apps.api.billing.trials import TrialState

    trial = TrialState(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        status="expired",
        started_at=datetime(2026, 10, 1, tzinfo=UTC),
        ends_at=datetime(2026, 10, 8, tzinfo=UTC),
        days=7,
        ended_at=None,
        ended_reason=None,
        erase_after=None,
        erasure_filed_at=None,
        started_by=None,
        free_minutes=30,
    )
    prepaid = trial_notices.compose_minutes_used(
        trial=trial, prepaid=True, business="Acme", slug="s", restricted=False
    ).text
    invoiced = trial_notices.compose_minutes_used(
        trial=trial, prepaid=False, business="Acme", slug="s", restricted=False
    ).text
    assert "paid from your calling credit" in prepaid
    assert "billed on your monthly invoice as usual" in invoiced
