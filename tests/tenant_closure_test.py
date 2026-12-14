"""Closing a client business, and taking it back (D-538).

The founder's delete button, built as *close now, erase after a grace period, undo during
it*. What is asserted here, in the order it matters:

1. **The seam is finished, end to end.** A real admin token, over HTTP, with the header the
   route demands, closes the account, sets the deadline, queues the client's notice and
   writes the audit row — all in one transaction, so none of them can exist without the
   others.
2. **The window is real and the undo works inside it.** The sweep does nothing before the
   date, files exactly one erasure after it, and a restore in between cancels the deadline
   and makes the sweep a no-op — asserted by RUNNING the sweep, not by reading a column.
3. **The undo's one refusal is a fact about the data, not a clock.** A deadline that has
   passed while the sweep was behind is still reversible; an account that has actually been
   erased is not.
4. **The database holds the nesting.** `deleted_at` refines `closed_at` refines `churned`,
   and the CHECKs refuse every combination that would let the nine readers of those columns
   disagree about whether a business exists.
5. **What the close switches off** — the dial gate, membership resolution, the invitation
   gate — through the real predicates rather than by re-reading `status`.
6. **The resend rotates rather than mints.** The previous link stops working in the same
   statement, one account never holds two live keys, the rate limit is the database's own
   clock, and a corrected address is recorded as an OPERATOR ATTESTATION.

CONCURRENCY: every case mints its own tenant and asserts only on rows it created, so this
file runs beside the other suites on the shared Postgres.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.actions.credentials import create_credential
from apps.api.admin import service as admin_service
from apps.api.admin.closure_routes import close_account_confirmation
from apps.api.admin.routes import (
    notice_address_confirmation,
    readdress_invitation_confirmation,
)
from apps.api.billing.plans import IST
from apps.api.billing.trials import end_trial, start_trial
from apps.api.compliance import tenant_erasure
from apps.api.compliance.service import account_stopped_blocker
from apps.api.core.errors import ProblemError
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.main import app
from apps.api.tenancy import closure
from apps.api.tenancy.lifecycle import assert_account_open
from apps.workers import account_closure
from apps.workers.account_closure import NOTICE_JOB, sweep_due_erasures
from apps.workers.fleet_walk import WalkCursor
from apps.workers.retention import clear_erased_account, execute_tenant_erasure
from apps.workers.trials import _file_erasure_if_due
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.conftest import create_org_with_receptionist

BASE = "/v1/admin/tenants/{tenant_id}/closure"
INVITES = "/v1/admin/tenants/{tenant_id}/invitations"


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _admin(role: str = "superadmin") -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', :role, now(), now())"
            ),
            {"id": admin_id, "role": role},
        )
    return f"dev:admin:{admin_id}"


async def _tenant() -> UUID:
    created = await create_org_with_receptionist(
        name="Closing Clinic",
        slug=f"close-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="owner@clinic.example",
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"]))


def _code(response: Any) -> str:
    """The problem's code. RFC-9457 carries it as the tail of `type`, not as a field."""
    return str(response.json()["type"]).rsplit("/", 1)[-1]


async def _close(
    token: str,
    tenant_id: UUID,
    *,
    confirm: str | None = None,
    reason: str = "Client asked us to stop",
    grace_days: int | None = None,
) -> Any:
    headers = {"Authorization": f"Bearer {token}"}
    if confirm is not None:
        headers["X-Confirm-Action"] = confirm
    body: dict[str, Any] = {"reason": reason}
    if grace_days is not None:
        body["grace_days"] = grace_days
    async with _client() as http:
        return await http.post(BASE.format(tenant_id=tenant_id), json=body, headers=headers)


async def _outbox_jobs(tenant_id: UUID) -> list[dict[str, Any]]:
    """Every closure notice queued for this tenant, oldest first.

    Read from `outbox_messages`, which is not tenant-policied, so the filter is on the
    payload rather than on RLS.
    """
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = :job "
                    "AND payload->>'tenant_id' = :tid ORDER BY created_at, id"
                ),
                {"job": NOTICE_JOB, "tid": str(tenant_id)},
            )
        ).all()
    return [row[0] for row in rows]


async def _audit_actions(tenant_id: UUID) -> list[str]:
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text("SELECT action FROM audit_log WHERE tenant_id = :tid ORDER BY created_at, id"),
                {"tid": tenant_id},
            )
        ).all()
    return [str(row[0]) for row in rows]


# --- the close ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_closing_stops_the_account_sets_the_deadline_and_tells_the_client() -> None:
    """One request; four things that must all be true or none of them.

    The route, the deadline, the queued notice and the audit row share one transaction, so
    this asserts them together rather than in four cases — the failure this guards is
    exactly a closure committing with one of them missing.
    """
    token, tenant_id = await _admin(), await _tenant()

    response = await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "churned"
    assert body["closed_at"] is not None
    assert body["erase_after"] is not None
    assert body["restorable"] is True
    assert body["erased_at"] is None
    # 30 days out, computed from the DATABASE's clock — one day of slack rather than an
    # equality, because the countdown floors and the test does not own the clock.
    assert body["days_remaining"] in (29, 30)

    queued = await _outbox_jobs(tenant_id)
    assert [job["event"] for job in queued] == ["closed"]
    # The client is told the DATE, not a timestamp: it is a deadline a person acts on. The
    # IST day (D-709): `erase_after` is a UTC instant, a day behind after 18:30 UTC.
    erase_after = datetime.fromisoformat(body["erase_after"])
    assert queued[0]["erase_on"] == erase_after.astimezone(IST).date().isoformat()
    assert queued[0]["reason"] == "Client asked us to stop"

    assert "tenant.closed" in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_a_closed_account_stops_dialling_and_stops_letting_anyone_in() -> None:
    """What "close" switches off, through the real predicates rather than the column.

    Re-reading `status` would assert that this test knows what closing writes; asking the
    two gates asserts what the rest of the system does about it, which is the property the
    founder actually bought.
    """
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with tenant_session(tenant_id) as session:
        assert await account_stopped_blocker(session, tenant_id=tenant_id) == (
            "account_closed",
            "This account is closed.",
        )
        with pytest.raises(ProblemError) as invite_refusal:
            await assert_account_open(session, tenant_id=tenant_id)
    assert invite_refusal.value.code == "account_closed"


@pytest.mark.asyncio
async def test_closing_twice_returns_the_first_closure_and_does_not_restart_the_clock() -> None:
    """A refreshed screen must not silently give a client thirty more days."""
    token, tenant_id = await _admin(), await _tenant()
    confirm = close_account_confirmation(tenant_id)

    first = (await _close(token, tenant_id, confirm=confirm)).json()
    second = (await _close(token, tenant_id, confirm=confirm, reason="Different words")).json()

    assert second["erase_after"] == first["erase_after"]
    assert second["closed_at"] == first["closed_at"]
    assert second["reason"] == first["reason"] == "Client asked us to stop"
    # One transition, one notice, one audit row: the second call changed nothing, so it
    # must not have told the client anything either.
    assert len(await _outbox_jobs(tenant_id)) == 1
    assert (await _audit_actions(tenant_id)).count("tenant.closed") == 1


@pytest.mark.asyncio
async def test_a_legacy_churned_account_is_refused_rather_than_told_it_was_closed() -> None:
    """`churned` with no `closed_at` (the pre-D-546 status switch wrote these) is outside
    `CLOSEABLE_FROM`, so the CAS matches nothing. The close must refuse — not answer 200,
    mail the client "your account is closed" and audit a closure that never happened."""
    token, tenant_id = await _admin(), await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET status = 'churned' WHERE id = :t"), {"t": tenant_id}
        )

    response = await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    assert response.status_code == 409, response.text
    assert _code(response) == "tenant_not_closeable"
    assert await _outbox_jobs(tenant_id) == []
    assert "tenant.closed" not in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_the_close_needs_the_header_and_the_header_is_bound_to_this_client() -> None:
    """A confirm dialog in the browser is not a guard; it is absent from curl.

    And a confirmation captured while closing one client must not be replayable against
    another — which is what binding the string to the tenant id buys.
    """
    token, tenant_id, neighbour = await _admin(), await _tenant(), await _tenant()

    bare = await _close(token, tenant_id)
    assert bare.status_code == 403
    assert _code(bare) == "step_up_required"

    borrowed = await _close(token, tenant_id, confirm=close_account_confirmation(neighbour))
    assert borrowed.status_code == 403

    # Neither refusal may have moved anything.
    async with tenant_session(tenant_id) as session:
        assert (await closure.read_closure(session, tenant_id=tenant_id)).is_closed is False


# ⚠ A TEST WAS REMOVED HERE AND THE PROPERTY IT GUARDED IS STRONGER NOW, NOT WEAKER.
#
# `test_the_status_route_s_confirmation_does_not_open_this_door` asserted that the status
# route's confirmation and this route's were different strings — because there were TWO
# ways to end a relationship, and a token captured for the quiet one must not authorise
# the destructive one.
#
# D-546 removed the first door (the founder's decision: one way to close a client, and it
# always tells them). `admin/routes.close_account_confirmation` went with it, so the old
# test could not even import — there is no second confirmation left to confuse this one
# with, because there is no second close.
#
# The replacement lives in `tenant_lifecycle_test.py`, which owns that surface: it asserts
# the status route refuses `churned` with a 422 NAMING the two settable states, that
# nothing is half-applied, and that the refusal reads as "not a value" rather than "not
# from this state". It is not duplicated here, because one property asserted in two files
# is the drift this repo's "one way per problem" rule exists to stop — and the file that
# owns the refusal is the one that owns the route.


# --- the undo ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_undo_reopens_the_account_cancels_the_deadline_and_says_so() -> None:
    token, tenant_id = await _admin(), await _tenant()
    await _set_status(token, tenant_id, "active")
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with _client() as http:
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "active"
    assert body["closed_at"] is None
    assert body["erase_after"] is None
    assert body["days_remaining"] is None

    # The account really is open again — asked of the gate, not of the column.
    async with tenant_session(tenant_id) as session:
        assert await account_stopped_blocker(session, tenant_id=tenant_id) is None

    assert [job["event"] for job in await _outbox_jobs(tenant_id)] == ["closed", "restored"]
    assert "tenant.closure_reversed" in await _audit_actions(tenant_id)


async def _set_status(token: str, tenant_id: UUID, status: str) -> None:
    async with _client() as http:
        response = await http.post(
            f"/v1/admin/tenants/{tenant_id}/status",
            json={"status": status, "reason": "Unpaid invoice"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_undoing_the_close_of_a_suspended_account_leaves_it_suspended() -> None:
    """Close-then-undo must not lift a suspension nobody decided to lift."""
    token, tenant_id = await _admin(), await _tenant()
    await _set_status(token, tenant_id, "suspended")
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with _client() as http:
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "suspended"
    async with tenant_session(tenant_id) as session:
        blocker = await account_stopped_blocker(session, tenant_id=tenant_id)
    assert blocker is not None and blocker[0] == "account_suspended"


@pytest.mark.asyncio
async def test_undoing_the_close_of_a_reactivated_account_reopens_it_active() -> None:
    token, tenant_id = await _admin(), await _tenant()
    await _set_status(token, tenant_id, "suspended")
    await _set_status(token, tenant_id, "active")
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with _client() as http:
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "active"


@pytest.mark.asyncio
async def test_undoing_the_close_of_an_account_still_onboarding_puts_it_back_on_the_list() -> None:
    """Closed before its onboarding finished, it reopens `onboarding`, so it is back on the
    operator's onboarding list rather than reading as a working account (D-695)."""
    from apps.api.admin.onboarding import unfinished_onboardings

    token, tenant_id = await _admin(), await _tenant()
    async with tenant_session(tenant_id) as session:
        status = (
            await session.execute(
                text("SELECT status FROM organizations WHERE id = :tid"), {"tid": tenant_id}
            )
        ).scalar_one()
    assert status == "onboarding"
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with _client() as http:
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "onboarding"
    async with admin_session() as directory:
        listed = {row.tenant_id for row in await unfinished_onboardings(directory)}
    assert tenant_id in listed


@pytest.mark.asyncio
async def test_the_undo_carries_no_step_up_because_it_is_the_recovery_path() -> None:
    """Deliberate asymmetry: the operator who closed the wrong client at a coffee shop has
    to be able to fix it from the same coffee shop."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with _client() as http:
        # No `X-Confirm-Action` at all.
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_reopening_an_account_that_is_not_closed_changes_nothing_and_tells_nobody() -> None:
    """A satisfied intent is a success, not a 409 — and it must not mail the client about
    a reversal that did not happen."""
    token, tenant_id = await _admin(), await _tenant()

    async with _client() as http:
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert response.status_code == 200
    assert response.json()["closed_at"] is None
    assert await _outbox_jobs(tenant_id) == []


@pytest.mark.asyncio
async def test_the_undo_is_refused_once_the_erasure_has_actually_run() -> None:
    """The ONE refusal, and it reads `deleted_at` rather than a clock."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    async with tenant_session(tenant_id) as session:
        # What the erasure worker writes when it completes.
        await session.execute(
            text("UPDATE organizations SET erase_after = NULL, deleted_at = now() WHERE id = :t"),
            {"t": tenant_id},
        )

    async with _client() as http:
        response = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert response.status_code == 409
    assert _code(response) == "tenant_already_erased"


@pytest.mark.asyncio
async def test_a_deadline_that_has_passed_is_still_reversible_while_nothing_is_erased() -> None:
    """The sweep can be an hour behind or stopped. Telling an operator "too late" about
    data that still exists would cost a client their account for a cron's tardiness."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET erase_after = now() - interval '2 days' WHERE id = :t"),
            {"t": tenant_id},
        )
        record = await closure.restore_account(session, tenant_id=tenant_id)

    assert record.is_closed is False
    assert record.erase_after is None


# --- the deadline the database holds -------------------------------------------------


@pytest.mark.asyncio
async def test_the_database_refuses_a_deadline_on_an_account_nobody_closed() -> None:
    """`ck_organizations_erase_after_implies_closed`. A timer that erases a LIVE client's
    data is the state this CHECK exists to make unrepresentable."""
    tenant_id = await _tenant()
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE organizations SET erase_after = now() WHERE id = :t"),
                {"t": tenant_id},
            )


@pytest.mark.asyncio
async def test_the_database_refuses_a_closure_on_an_account_that_is_not_churned() -> None:
    """`ck_organizations_closed_implies_churned` — the nesting the nine readers rely on."""
    tenant_id = await _tenant()
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE organizations SET closed_at = now() WHERE id = :t"),
                {"t": tenant_id},
            )


@pytest.mark.asyncio
async def test_the_database_refuses_a_pending_deadline_on_an_erased_account() -> None:
    """`ck_organizations_deleted_implies_no_deadline`. Otherwise the sweep would file a
    second erasure against an account whose subject is already gone — a 409 raised from a
    cron, hourly, for ever."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE organizations SET deleted_at = now() WHERE id = :t"),
                {"t": tenant_id},
            )


@pytest.mark.asyncio
async def test_a_closed_account_erased_before_its_date_is_erased() -> None:
    """23 Oct 2026: the erasure worker set `deleted_at` and left the closure's
    `erase_after`, the CHECK above refused it, and every closed account's erasure rolled
    back. This runs the real worker, not a stand-in UPDATE."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    async with tenant_session(tenant_id) as session:
        record = await tenant_erasure.request_tenant_erasure(
            session, tenant_id=tenant_id, reason="Client asked us to stop"
        )
    await execute_tenant_erasure({}, {"tenant_id": str(tenant_id), "request_id": str(record.id)})

    async with tenant_session(tenant_id) as session:
        deleted_at, erase_after = (
            await session.execute(
                text("SELECT deleted_at, erase_after FROM organizations WHERE id = :t"),
                {"t": tenant_id},
            )
        ).one()
        completed_at = (
            await session.execute(
                text("SELECT completed_at FROM tenant_erasure_requests WHERE id = :r"),
                {"r": record.id},
            )
        ).scalar_one()
    assert deleted_at is not None
    assert erase_after is None
    assert completed_at is not None


# --- the sweep ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_sweep_ignores_a_deadline_that_has_not_arrived() -> None:
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with admin_session() as directory:
        due = await closure.due_erasures(directory)

    assert tenant_id not in {row[0] for row in due}


@pytest.mark.asyncio
async def test_the_sweep_files_exactly_one_erasure_once_the_date_has_passed() -> None:
    """It FILES; it does not erase. The row it produces is the one the console's own
    button produces, and running the sweep twice converges on it rather than minting a
    second."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id), grace_days=0)

    await sweep_due_erasures({})
    await sweep_due_erasures({})

    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text("SELECT reason FROM tenant_erasure_requests WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
        ).all()
    assert len(rows) == 1
    # The operator's own words reach the certificate rather than the word "scheduled".
    assert str(rows[0][0]) == "Client asked us to stop"


async def _leave_open(tenant_id: UUID) -> None:
    """A lead source still on, a saved sign-in, and a lead the source brought in."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref) "
                "VALUES (:id, :t, 'website_form', 'a-shared-secret')"
            ),
            {"id": uuid.uuid4(), "t": tenant_id},
        )
        await create_credential(
            session, tenant_id=tenant_id, kind="razorpay", label="Payments", secret="rzp"
        )
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
                "data) SELECT :id, :t, id, :p, 'Ravi', 'webhook', 'new', '{}' "
                "FROM agents LIMIT 1"
            ),
            {"id": uuid.uuid4(), "t": tenant_id, "p": f"+9198{uuid.uuid4().int % 10**8:08d}"},
        )


async def _still_open(tenant_id: UUID) -> tuple[int, int, int]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT (SELECT count(*) FROM inbound_webhooks WHERE active), "
                    "(SELECT count(*) FROM integration_credentials), "
                    "(SELECT count(*) FROM leads WHERE name IS NOT NULL)"
                )
            )
        ).one()
    return int(row[0]), int(row[1]), int(row[2])


async def _erased_tenant() -> UUID:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE organizations SET status = 'churned', closed_at = now(), "
                "deleted_at = now() WHERE id = :t"
            ),
            {"t": tenant_id},
        )
    return tenant_id


async def _next_tick_starts_at(tenant_id: UUID) -> None:
    """One tick covers a page of erased accounts, and other tests leave their own."""
    await WalkCursor(account_closure.ERASED_WALK).reached_key(str(UUID(int=tenant_id.int - 1)))


@pytest.mark.asyncio
async def test_the_sweep_ends_what_an_already_erased_account_still_has_open() -> None:
    """An account erased before the erasure closed its sources goes on receiving people's
    names and numbers. An open account's are its own."""
    erased, open_account = await _erased_tenant(), await _tenant()
    for tenant_id in (erased, open_account):
        await _leave_open(tenant_id)
    await _next_tick_starts_at(erased)

    await sweep_due_erasures({})

    assert await _still_open(erased) == (0, 0, 0)
    assert await _still_open(open_account) == (1, 1, 1)
    async with tenant_session(erased) as session:
        again = await clear_erased_account(session, tenant_id=erased)
    assert again == {"lead_sources": 0, "connections": 0, "leads": 0}


@pytest.mark.asyncio
async def test_one_erased_account_that_fails_does_not_hold_up_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = await _erased_tenant()
    fine = await _erased_tenant()
    await _leave_open(broken)
    await _leave_open(fine)
    await _next_tick_starts_at(broken)
    alerts: list[str] = []

    async def clear(session: Any, *, tenant_id: UUID) -> dict[str, int]:
        if tenant_id == broken:
            raise RuntimeError("locked")
        return await clear_erased_account(session, tenant_id=tenant_id)

    monkeypatch.setattr(account_closure, "clear_erased_account", clear)
    monkeypatch.setattr(account_closure, "alert", lambda _kind, name, **_: alerts.append(name))
    totals = json.loads(await sweep_due_erasures({}))

    assert totals["erased_failed"] == 1
    assert "erased_accounts_still_open" in alerts
    assert await _still_open(fine) == (0, 0, 0)
    assert await _still_open(broken) == (1, 1, 1)


@pytest.mark.asyncio
async def test_a_restore_makes_the_sweep_a_no_op_even_after_the_date() -> None:
    """The undo and the sweep race on one column, and the undo wins by clearing it."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id), grace_days=0)
    async with _client() as http:
        await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    await sweep_due_erasures({})

    async with tenant_session(tenant_id) as session:
        filed = (
            await session.execute(
                text("SELECT count(*) FROM tenant_erasure_requests WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
        ).scalar()
    assert filed == 0


async def _open_requests(tenant_id: UUID) -> list[UUID]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text("SELECT id FROM tenant_erasure_requests WHERE tenant_id = :t"), {"t": tenant_id}
        )
        return [UUID(str(row[0])) for row in rows]


@pytest.mark.asyncio
async def test_reopening_takes_back_an_erasure_already_filed() -> None:
    """Left behind, the request is read as "this account is being erased": its numbers are not
    answered, its transcripts are not kept, and the job queued for it runs."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id), grace_days=0)
    await sweep_due_erasures({})
    (request_id,) = await _open_requests(tenant_id)

    async with _client() as http:
        reopened = await http.delete(
            BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )
    assert reopened.status_code == 200, reopened.text
    assert await _open_requests(tenant_id) == []
    payload = {"tenant_id": str(tenant_id), "request_id": str(request_id)}
    assert await execute_tenant_erasure({}, payload) == "not_found"


@pytest.mark.asyncio
async def test_the_erasure_job_erases_nothing_of_an_account_found_open() -> None:
    """Files in the object store do not come back with a rollback, so the job asks first."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id), grace_days=0)
    await sweep_due_erasures({})
    (request_id,) = await _open_requests(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE organizations SET status = 'active', closed_at = NULL, "
                "erase_after = NULL, closure_reason = NULL, closed_by = NULL WHERE id = :t"
            ),
            {"t": tenant_id},
        )

    payload = {"tenant_id": str(tenant_id), "request_id": str(request_id)}
    assert await execute_tenant_erasure({}, payload) == "account_open"
    assert await _open_requests(tenant_id) == []
    async with tenant_session(tenant_id) as session:
        status, erased = (
            await session.execute(
                text("SELECT status, deleted_at FROM organizations WHERE id = :t"),
                {"t": tenant_id},
            )
        ).one()
    assert (status, erased) == ("active", None)


@pytest.mark.asyncio
async def test_a_trial_accounts_data_waits_for_the_date_its_closing_gave() -> None:
    """The closure's email names the day nothing is deleted before, and an undo until then. A
    trial whose own grace has already run out does not bring that forward."""
    token, tenant_id = await _admin(), await _tenant()
    now = datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        await start_trial(
            session,
            tenant_id=tenant_id,
            days=7,
            actor_user_id=None,
            at=now - timedelta(days=60),
        )
        await end_trial(
            session,
            tenant_id=tenant_id,
            outcome="expired",
            reason="Over.",
            at=now - timedelta(days=53),
        )
    assert await _file_erasure_if_due(tenant_id, now=now) == "blocked"
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    assert await _file_erasure_if_due(tenant_id, now=now) is None
    assert await _open_requests(tenant_id) == []


@pytest.mark.asyncio
async def test_due_erasures_sees_across_tenants_and_only_on_the_directory_session() -> None:
    """The sweep's query MUST run on `admin_session()` — the one session that may
    enumerate `organizations`. A tenant-scoped session returns at most that one tenant,
    which is a silently under-swept hour; this pins the difference rather than trusting a
    comment."""
    token = await _admin()
    first, second = await _tenant(), await _tenant()
    for tenant_id in (first, second):
        await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id), grace_days=0)

    async with admin_session() as directory:
        across = {row[0] for row in await closure.due_erasures(directory, limit=1000)}
    async with tenant_session(first) as scoped:
        scoped_only = {row[0] for row in await closure.due_erasures(scoped, limit=1000)}

    assert {first, second} <= across
    assert scoped_only == {first}


@pytest.mark.asyncio
async def test_the_erasure_date_can_only_be_brought_forward() -> None:
    """A client may ask us to erase sooner. Nobody may push the date out — a longer hold is
    retention we would have to justify under DPDP §8(7) and have no basis for."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with tenant_session(tenant_id) as session:
        original = (await closure.read_closure(session, tenant_id=tenant_id)).erase_after
        assert original is not None
        later = await closure.bring_erasure_forward(
            session, tenant_id=tenant_id, erase_after=original + timedelta(days=5)
        )
        assert later.erase_after == original

        sooner_at = datetime.now(UTC) + timedelta(days=1)
        sooner = await closure.bring_erasure_forward(
            session, tenant_id=tenant_id, erase_after=sooner_at
        )
    assert sooner.erase_after is not None
    assert sooner.erase_after < original


# --- another tenant's closure is not visible ------------------------------------------


@pytest.mark.asyncio
async def test_a_closure_read_cannot_reach_another_tenant() -> None:
    """Hard rule 1. `organizations`' policy matches on `id`, so a neighbour's row is
    invisible rather than merely filtered — and the surface that talks about a deletion
    answers 404 for it, the same answer a nonexistent id gets (D-65)."""
    neighbour = await _tenant()
    async with tenant_session(await _tenant()) as session:
        with pytest.raises(ProblemError) as refusal:
            await closure.read_closure(session, tenant_id=neighbour)
    assert refusal.value.status == 404


# --- re-sending an invitation ----------------------------------------------------------


async def _invite(token: str, tenant_id: UUID, email: str) -> UUID:
    async with _client() as http:
        response = await http.post(
            INVITES.format(tenant_id=tenant_id),
            json={"email": email, "role": "owner"},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": f"invite_member:{tenant_id}",
            },
        )
    assert response.status_code == 201, response.text
    return UUID(str(response.json()["id"]))


async def _token_hash(invitation_id: UUID, tenant_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return str(
            (
                await session.execute(
                    text("SELECT token_hash FROM invitations WHERE id = :i"), {"i": invitation_id}
                )
            ).scalar()
        )


async def _age_last_send(invitation_id: UUID, tenant_id: UUID) -> None:
    """Move this row's last send back past the rate limit, so a test can exercise the NEXT
    send without sleeping through a two-minute floor."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE invitations SET last_sent_at = now() - interval '1 hour' WHERE id = :i"),
            {"i": invitation_id},
        )


@pytest.mark.asyncio
async def test_a_resend_rotates_the_token_so_the_previous_link_is_dead() -> None:
    """The security property is structural: one row, so two live keys to one account
    cannot exist, and the old link stops working in the statement that mints the new one."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")
    before = await _token_hash(invitation_id, tenant_id)
    await _age_last_send(invitation_id, tenant_id)

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["send_count"] == 2
    # The RAW token is never handed back to the sender (D-198) — only the mailbox has it.
    assert "token" not in response.json()

    after = await _token_hash(invitation_id, tenant_id)
    assert after != before
    # One row, still. A second live key for this account was never created.
    async with tenant_session(tenant_id) as session:
        live = (
            await session.execute(
                text(
                    "SELECT count(*) FROM invitations WHERE used_at IS NULL AND expires_at > now()"
                )
            )
        ).scalar()
    assert live == 1
    assert "admin.invitation_resent" in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_a_resend_is_rate_limited_on_the_database_s_own_clock() -> None:
    """Two clicks in a second is the motion this stops — and the check and the write are
    one statement, so the second click cannot walk through the gap."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 422
    assert _code(response) == "invitation_resend_too_soon"


@pytest.mark.asyncio
async def test_a_corrected_address_is_recorded_as_an_operator_attestation() -> None:
    """The founder's actual case: a client mistyped their address at signup and can receive
    NOTHING, so every self-service recovery is unreachable. An operator may re-point the
    invitation — and what goes in the audit row is that a PERSON vouched for the address,
    distinguishable from an address anybody verified."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, "typo@clinc.example")
    await _age_last_send(invitation_id, tenant_id)
    corrected = f"owner-{uuid.uuid4().hex[:8]}@clinic.example"

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={"email": corrected, "attestation": "Confirmed by telephone with the owner"},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": readdress_invitation_confirmation(tenant_id, invitation_id),
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["email"] == corrected

    # THE ATTESTATION IS IN THE ACTION, WHICH IS THE HASH-CHAINED COLUMN. `audit_log` has
    # no `summary` column — a summary goes to the log stream — so a flag inside one would
    # not be in the record anybody later queries. `readdressed` says a person re-pointed
    # this invitation on their own word; a plain resend says nothing of the kind.
    assert "admin.invitation_readdressed" in await _audit_actions(tenant_id)
    assert "admin.invitation_resent" not in await _audit_actions(tenant_id)

    # AND IT IS NOT A VERIFICATION. Nothing about this marks the mailbox proved; that is
    # still one `email_verify` round trip the person completes themselves (D-185).
    async with untenanted_session() as session:
        verified = (
            await session.execute(
                text("SELECT count(*) FROM users WHERE lower(email) = lower(:e)"),
                {"e": corrected},
            )
        ).scalar()
    assert verified == 0


@pytest.mark.asyncio
async def test_a_corrected_address_must_say_how_it_was_established() -> None:
    """An attestation with no stated ground is a claim, not a record."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, "typo@clinc.example")
    await _age_last_send(invitation_id, tenant_id)

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={"email": "right@clinic.example"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_redeemed_invitation_cannot_be_resent_or_re_addressed() -> None:
    """The moment somebody has redeemed it, the address is a LOGIN IDENTITY and changing
    it is a different act on a different surface. This route stops being reachable."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE invitations SET used_at = now() WHERE id = :i"), {"i": invitation_id}
        )

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={"email": "attacker@example.com", "attestation": "they asked me to"},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": readdress_invitation_confirmation(tenant_id, invitation_id),
            },
        )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_re_pointing_an_invitation_needs_the_confirmation_issuing_one_does() -> None:
    """A corrected address mails a live owner key to a mailbox the operator names — the act
    `invite_member` gates — so it is refused without its own bound confirmation, and the
    header for one invitation does not open another."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, "typo@clinc.example")
    await _age_last_send(invitation_id, tenant_id)
    body = {"email": "right@clinic.example", "attestation": "Confirmed by telephone"}
    path = f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend"

    async with _client() as http:
        bare = await http.post(path, json=body, headers={"Authorization": f"Bearer {token}"})
        other = await http.post(
            path,
            json=body,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": readdress_invitation_confirmation(tenant_id, uuid.uuid4()),
            },
        )

    assert bare.status_code == other.status_code == 403, bare.text
    assert _code(bare) == _code(other) == "step_up_required"
    assert "admin.invitation_readdressed" not in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_a_resend_is_refused_for_a_closed_account() -> None:
    """A resend is a MINT, and `assert_account_open` is the predicate at both ends of an
    invitation. Re-cutting a key to an account on a retention clock is what it stops."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")
    await _age_last_send(invitation_id, tenant_id)
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 409
    assert _code(response) == "account_closed"


@pytest.mark.asyncio
async def test_the_send_count_stops_the_button_being_used_as_a_relay() -> None:
    """Ten sends is evidence about the ADDRESS, not about the link. Past it the honest
    motion is a telephone call and a fresh invitation, so this refuses rather than
    throttling for ever."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE invitations SET send_count = :n, "
                "last_sent_at = now() - interval '1 hour' WHERE id = :i"
            ),
            {"i": invitation_id, "n": admin_service.RESEND_MAX_SENDS},
        )

    async with _client() as http:
        response = await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 422
    assert _code(response) == "invitation_resend_exhausted"


@pytest.mark.asyncio
async def test_the_pending_list_says_when_the_link_was_last_sent_and_how_many_times() -> None:
    """The founder asked for both on screen. `invited_at` is the MINT and `last_sent_at`
    the SEND; after a resend they differ, and reading the wrong one tells an operator to
    wait when they need not."""
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")
    await _age_last_send(invitation_id, tenant_id)
    async with _client() as http:
        await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )
        listing = await http.get(
            INVITES.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
        )

    assert listing.status_code == 200, listing.text
    row = next(item for item in listing.json() if item["id"] == str(invitation_id))
    assert row["send_count"] == 2
    assert row["last_sent_at"] > row["invited_at"]


# --- editing the client's own details --------------------------------------------------


async def _patch(
    token: str, tenant_id: UUID, body: dict[str, Any], *, confirm: str | bool | None = True
) -> Any:
    """`confirm=True` sends the step-up header a NOTICE-ADDRESS change now requires (D-546).

    Defaulted on so every case here keeps testing the edit it was written for rather than
    the gate; the case that tests the gate itself passes `confirm=None`, and a case testing
    a BORROWED confirmation passes the string. The route demands it for `billing_email`
    alone, so sending it unconditionally would make this helper unable to observe a step-up
    arriving on one of the other fields — the trap `tenant_birth_test._set_status` recorded
    walking into with the old close.
    """
    headers = {"Authorization": f"Bearer {token}"}
    if confirm is True:
        if "billing_email" in body:
            headers["X-Confirm-Action"] = notice_address_confirmation(tenant_id)
    elif isinstance(confirm, str):
        headers["X-Confirm-Action"] = confirm
    async with _client() as http:
        return await http.patch(f"/v1/admin/tenants/{tenant_id}", json=body, headers=headers)


async def _profile(token: str, tenant_id: UUID) -> Any:
    async with _client() as http:
        return await http.get(
            f"/v1/admin/tenants/{tenant_id}/profile",
            headers={"Authorization": f"Bearer {token}"},
        )


@pytest.mark.asyncio
async def test_editing_a_client_s_name_audits_the_field_under_its_own_action() -> None:
    """One audit row PER FIELD, naming the field in the ACTION. `audit_log` has no payload
    column, so a single `organization.updated` row carrying the change inside a summary
    would put "who changed this client's details" outside the hash-chained record."""
    token, tenant_id = await _admin(), await _tenant()

    response = await _patch(token, tenant_id, {"name": "Renamed Clinic"})

    assert response.status_code == 200, response.text
    assert response.json()["changed"] == ["name"]
    assert "organization.name_changed" in await _audit_actions(tenant_id)

    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT name FROM organizations WHERE id = :t"), {"t": tenant_id}
            )
        ).scalar()
    assert stored == "Renamed Clinic"


@pytest.mark.asyncio
async def test_saving_an_unchanged_value_changes_nothing_and_writes_no_audit_row() -> None:
    """An operator opening a form and saving it must not grow the chain a row per click —
    the same rule `LifecycleOut.changed` states for the status switch."""
    token, tenant_id = await _admin(), await _tenant()

    response = await _patch(token, tenant_id, {"name": "Closing Clinic"})

    assert response.status_code == 200
    assert response.json()["changed"] == []
    assert "organization.name_changed" not in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_changing_the_notice_address_tells_the_address_being_replaced() -> None:
    """Re-pointing where an account's notices go is the shape of a channel takeover even
    though it grants nobody access — the credential is `users.email`, not this column. The
    OLD address is told and given a way to object, and the message goes THERE rather than
    to the new one, which is the only place it has no value."""
    token, tenant_id = await _admin(), await _tenant()

    response = await _patch(token, tenant_id, {"billing_email": "new-owner@clinic.example"})

    assert response.status_code == 200
    assert response.json()["changed"] == ["billing_email"]
    queued = await _outbox_jobs(tenant_id)
    assert [job["event"] for job in queued] == ["notice_address_changed"]
    # The REPLACED address, not the new one.
    assert queued[0]["to"] == "owner@clinic.example"
    assert "organization.billing_email_changed" in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_the_edit_cannot_reach_a_field_with_its_own_screen() -> None:
    """`extra="forbid"` and a THREE-field whitelist (D-546 added the vertical). A
    general-purpose PATCH over
    `organizations` would quietly become a second door to the lifecycle switch, the plan
    tier and the closure columns — each of which has its own permission and, for three of
    them, its own step-up."""
    token, tenant_id = await _admin(), await _tenant()

    for body in ({"status": "churned"}, {"plan_tier": "managed"}, {"slug": "hijacked"}):
        response = await _patch(token, tenant_id, body)
        assert response.status_code == 422, body

    async with tenant_session(tenant_id) as session:
        assert await account_stopped_blocker(session, tenant_id=tenant_id) is None


@pytest.mark.asyncio
async def test_an_empty_edit_is_refused_rather_than_silently_succeeding() -> None:
    token, tenant_id = await _admin(), await _tenant()
    assert (await _patch(token, tenant_id, {})).status_code == 422


@pytest.mark.asyncio
async def test_an_erased_client_s_details_cannot_be_edited() -> None:
    """Editing the contact details of a record that no longer describes anything — the
    certificate says the data is gone — is a change nobody can act on."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET erase_after = NULL, deleted_at = now() WHERE id = :t"),
            {"t": tenant_id},
        )

    response = await _patch(token, tenant_id, {"name": "Ghost Clinic"})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_closed_client_s_details_can_still_be_corrected() -> None:
    """Deliberately allowed: an operator on the telephone with a departing client,
    correcting the address their closure notice goes to, is exactly the case."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    response = await _patch(token, tenant_id, {"billing_email": "accounts@clinic.example"})
    assert response.status_code == 200
    assert response.json()["changed"] == ["billing_email"]


# ═══════════════════ D-546: the rest of the business record ═══════════════════
#
# The founder's *"edit covers everything except the slug"*, taken to the COLUMN LIST and
# not to a wish-list. What walking `tenancy/models.Organization` found is recorded in
# `service.EDITABLE_TENANT_FIELDS`; what these cases pin is the three consequences of
# widening it — the vertical is admitted and validated, the address takes a second factor,
# and the notices already in the queue are SAID rather than silently retargeted.


@pytest.mark.asyncio
async def test_the_vertical_can_be_corrected_and_is_audited_under_its_own_action() -> None:
    """The third editable field, and the last one on the row without a screen of its own.

    Audited as `organization.vertical_template_changed` — its own action, like the other
    two, because `audit_log` has no payload column and "who moved this client onto the
    clinic template" must be a chained row rather than a summary field.
    """
    token, tenant_id = await _admin(), await _tenant()

    response = await _patch(token, tenant_id, {"vertical_template": "real_estate"})

    assert response.status_code == 200, response.text
    assert response.json()["changed"] == ["vertical_template"]
    assert "organization.vertical_template_changed" in await _audit_actions(tenant_id)
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT vertical_template FROM organizations WHERE id = :t"), {"t": tenant_id}
            )
        ).scalar()
    assert stored == "real_estate"


@pytest.mark.asyncio
async def test_a_vertical_that_is_not_a_template_is_refused_by_name() -> None:
    """A 422 that NAMES the verticals allowed, because an operator who typed a wrong one
    needs the list rather than the word "invalid" — and because the same `Literal` the
    console's dropdown is built from is the thing being enforced."""
    token, tenant_id = await _admin(), await _tenant()

    response = await _patch(token, tenant_id, {"vertical_template": "not_a_template"})

    assert response.status_code == 422, response.text
    assert "clinic" in response.text


@pytest.mark.asyncio
async def test_changing_the_notice_address_needs_a_second_factor_bound_to_the_client() -> None:
    """It grants nobody access — `users.email` is the credential — and it still takes a
    confirmation, because it moves the CHANNEL every notice this account is owed is
    addressed from at delivery time. An unattended console must not be able to redirect a
    business's mail. Bound to the tenant, so a confirmation captured for one client cannot
    be replayed against the next one in the directory."""
    token = await _admin()
    tenant_id, neighbour = await _tenant(), await _tenant()

    bare = await _patch(token, tenant_id, {"billing_email": "new@clinic.example"}, confirm=None)
    borrowed = await _patch(
        token,
        tenant_id,
        {"billing_email": "new@clinic.example"},
        confirm=notice_address_confirmation(neighbour),
    )

    assert bare.status_code == 403, bare.text
    assert f"change_notice_address:{tenant_id}" in bare.text
    assert borrowed.status_code == 403, borrowed.text
    # The address did NOT move. A refusal that still wrote the column would be worse than
    # no gate, because the console would report the refusal.
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT billing_email FROM organizations WHERE id = :t"), {"t": tenant_id}
            )
        ).scalar()
    assert stored == "owner@clinic.example"


@pytest.mark.asyncio
async def test_correcting_a_name_needs_no_second_factor() -> None:
    """The other half of the split, and the reason it is a test rather than a comment: a
    business name redirects nothing and is corrected by typing the right value again.
    Gating it too would train an operator to clear the prompt without reading it, which is
    how a prompt stops being read."""
    token, tenant_id = await _admin(), await _tenant()

    response = await _patch(token, tenant_id, {"name": "Corrected Clinic"}, confirm=None)

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_a_notice_already_queued_follows_the_address_and_the_edit_says_so() -> None:
    """THE FINDING D-546 REPORTS RATHER THAN CHANGES.

    `workers/account_closure.notify_account_closed` resolves its recipients when it RUNS —
    `_recipients` reads `billing_email` and the account's active owners at delivery — so a
    notice still sitting in `outbox_messages` when the address moves is delivered to the
    NEW one. That is KEPT: pinning recipients at enqueue would mail a closure notice, the
    one carrying a destruction date, to the mailbox an operator has just established is
    dead. What was wrong is that it happened with nobody told.

    Driven through the real close so the queued row is one the product actually produces.
    """
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    response = await _patch(token, tenant_id, {"billing_email": "new@clinic.example"})

    assert response.status_code == 200, response.text
    # ONE: the closure notice. The address-change notice this edit queues carries its own
    # explicit `to`, so it is not retargetable and is deliberately not counted.
    assert response.json()["pending_notices_retargeted"] == 1
    assert "organization.queued_notices_retargeted" in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_an_edit_that_does_not_touch_the_address_reports_no_retarget() -> None:
    """The premise of the case above: if the count were always non-zero it would be
    telling an operator about a consequence their edit did not have."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    response = await _patch(token, tenant_id, {"name": "Renamed While Closing"})

    assert response.json()["pending_notices_retargeted"] == 0
    assert "organization.queued_notices_retargeted" not in await _audit_actions(tenant_id)


@pytest.mark.asyncio
async def test_the_profile_read_answers_what_the_form_edits_and_no_more() -> None:
    """The read the console had to grow (D-546): `GET /v1/admin/tenants/{id}` is the
    DIRECTORY row and carries no `billing_email`, deliberately — a roster listing every
    client's contact address discloses one whenever anybody opens it.

    `verticals` is DERIVED from the same `Literal` the PATCH validates against, so the
    dropdown and the 422 cannot disagree about what a vertical is.
    """
    token, tenant_id = await _admin(), await _tenant()

    response = await _profile(token, tenant_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["billing_email"] == "owner@clinic.example"
    assert body["slug"] and body["name"]
    assert "clinic" in body["verticals"] and "real_estate" in body["verticals"]


@pytest.mark.asyncio
async def test_the_profile_read_refuses_an_erased_client_exactly_as_the_edit_does() -> None:
    """One predicate, two surfaces. A form that renders an erased client's details next to
    a Save button answering 404 is the disagreement `tenant_exists` was written to end."""
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET erase_after = NULL, deleted_at = now() WHERE id = :t"),
            {"t": tenant_id},
        )

    assert (await _profile(token, tenant_id)).status_code == 404
    assert (await _patch(token, tenant_id, {"name": "Ghost"})).status_code == 404


@pytest.mark.asyncio
async def test_a_refusal_other_than_a_restore_counts_as_failed_and_alarms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only `tenant_not_closed` is the undo working; any other refusal is a promised
    erasure date slipping, and an operator is told."""
    from apps.workers import account_closure as worker

    restored, stuck = uuid.uuid4(), uuid.uuid4()
    alarms: list[str] = []

    async def _due(_session: Any, **_kw: Any) -> list[tuple[uuid.UUID, str | None]]:
        return [(restored, None), (stuck, None)]

    async def _request(_session: Any, *, tenant_id: uuid.UUID, reason: str) -> Any:
        code = "tenant_not_closed" if tenant_id == restored else "tenant_already_erased"
        raise ProblemError.conflict(code, "refused")

    monkeypatch.setattr(worker, "due_erasures", _due)
    monkeypatch.setattr(worker, "request_tenant_erasure", _request)
    monkeypatch.setattr(worker, "alert", lambda _s, code, **_kw: alarms.append(code))

    totals = json.loads(await sweep_due_erasures({}))

    assert totals.items() >= {"due": 2, "filed": 0, "failed": 1}.items()
    assert alarms == ["closure_sweep_incomplete"]


async def _close_past_due(token: str, *, days_ago: int) -> UUID:
    tenant_id = await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id), grace_days=0)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE organizations SET erase_after = now() - make_interval(days => :d) "
                "WHERE id = :t"
            ),
            {"t": tenant_id, "d": days_ago},
        )
    return tenant_id


async def _filed(tenant_id: UUID) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM tenant_erasure_requests WHERE tenant_id = :t"),
                    {"t": tenant_id},
                )
            ).scalar_one()
        )


@pytest.mark.asyncio
async def test_an_account_the_sweep_keeps_failing_on_does_not_block_the_one_behind_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A batch of one: by deadline alone the failing account, whose date is older, would be
    the whole batch on every tick and the account behind it never filed."""
    from apps.workers import account_closure as worker

    token = await _admin()
    stuck = await _close_past_due(token, days_ago=2)
    behind = await _close_past_due(token, days_ago=1)
    real_due, real_request = worker.due_erasures, worker.request_tenant_erasure

    async def _due(session: Any, **_kw: Any) -> list[tuple[uuid.UUID, str]]:
        # The real query and its order, narrowed to these two so accounts other tests
        # leave due cannot take the batch.
        rows = await real_due(session, limit=100_000)
        return [row for row in rows if row[0] in (stuck, behind)][:1]

    async def _request(session: Any, *, tenant_id: uuid.UUID, reason: str) -> Any:
        if tenant_id == stuck:
            raise RuntimeError("this account fails every time")
        return await real_request(session, tenant_id=tenant_id, reason=reason)

    monkeypatch.setattr(worker, "due_erasures", _due)
    monkeypatch.setattr(worker, "request_tenant_erasure", _request)
    monkeypatch.setattr(worker, "alert", lambda *_a, **_kw: None)

    first = json.loads(await sweep_due_erasures({}))
    second = json.loads(await sweep_due_erasures({}))

    assert first.items() >= {"due": 1, "filed": 0, "failed": 1}.items()
    assert second.items() >= {"due": 1, "filed": 1, "failed": 0}.items()
    assert await _filed(behind) == 1
    assert await _filed(stuck) == 0


@pytest.mark.asyncio
async def test_an_account_failed_on_three_ticks_running_is_named_in_an_alarm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.workers import account_closure as worker

    stuck = await _close_past_due(await _admin(), days_ago=1)
    alarms: list[tuple[str, str]] = []

    async def _due(_session: Any, **_kw: Any) -> list[tuple[uuid.UUID, str]]:
        return [(stuck, "")]

    async def _request(_session: Any, **_kw: Any) -> Any:
        raise RuntimeError("this account fails every time")

    monkeypatch.setattr(worker, "due_erasures", _due)
    monkeypatch.setattr(worker, "request_tenant_erasure", _request)
    monkeypatch.setattr(
        worker, "alert", lambda _s, code, *, detail, **_kw: alarms.append((code, detail))
    )

    for _ in range(closure.ERASURE_STUCK_AFTER):
        await sweep_due_erasures({})

    stuck_alarms = [detail for code, detail in alarms if code == "closure_erasure_stuck"]
    assert len(stuck_alarms) == 1, "named on the third failed tick, not before"
    assert str(stuck) in stuck_alarms[0]


@pytest.mark.asyncio
async def test_a_filed_erasure_that_never_completes_is_named_in_an_alarm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-filing answers "already open"; that must count against the account rather than
    reset its count every hour, or an erasure job that keeps rolling back is never named."""
    from apps.workers import account_closure as worker

    waiting = await _close_past_due(await _admin(), days_ago=1)
    alarms: list[tuple[str, str]] = []

    async def _due(_session: Any, **_kw: Any) -> list[tuple[uuid.UUID, str]]:
        return [(waiting, "")]

    monkeypatch.setattr(worker, "due_erasures", _due)
    monkeypatch.setattr(
        worker, "alert", lambda _s, code, *, detail, **_kw: alarms.append((code, detail))
    )

    # The first tick files it; the job is queued and never runs here.
    for _ in range(closure.ERASURE_STUCK_AFTER + 1):
        totals = json.loads(await sweep_due_erasures({}))
        assert totals["failed"] == 0

    assert await _filed(waiting) == 1
    stuck_alarms = [detail for code, detail in alarms if code == "closure_erasure_stuck"]
    assert len(stuck_alarms) == 1
    assert str(waiting) in stuck_alarms[0]
    assert not [code for code, _ in alarms if code == "closure_sweep_incomplete"]


@pytest.mark.asyncio
async def test_the_repair_script_re_queues_an_erasure_that_never_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Filing again only answers "already open", so a failed erasure needs this to run."""
    from scripts import redrive_tenant_erasures

    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))
    async with tenant_session(tenant_id) as session:
        record = await tenant_erasure.request_tenant_erasure(
            session, tenant_id=tenant_id, reason="Client asked us to stop"
        )
    queued: list[dict[str, Any]] = []

    async def _enqueue(job: str, payload: dict[str, Any], **_: Any) -> str:
        assert job == "execute_tenant_erasure"
        queued.append(payload)
        return "job"

    monkeypatch.setattr(redrive_tenant_erasures, "enqueue", _enqueue)
    found = await redrive_tenant_erasures.open_erasures()
    assert redrive_tenant_erasures.OpenErasure(tenant_id, record.id) in found
    assert await redrive_tenant_erasures.run(apply=False, only_tenant=tenant_id) == 1
    assert queued == []
    assert await redrive_tenant_erasures.run(apply=True, only_tenant=tenant_id) == 1

    await execute_tenant_erasure({}, queued[0])
    assert await redrive_tenant_erasures.open_erasures(only_tenant=tenant_id) == []


async def test_a_retried_closure_notice_sends_the_whatsapp_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The email is retried until it lands; the WhatsApp beside it must not go out on
    every one of those attempts. It rides with the run that ends the job."""
    from apps.api.core.queue import WORKER_MAX_TRIES
    from apps.workers import account_closure
    from arq import Retry

    class _Refusing:
        def send(self, **_: Any) -> bool:
            return False

    whatsapps: list[int] = []

    async def _leg(*_: Any, **__: Any) -> str:
        whatsapps.append(1)
        return "sent"

    monkeypatch.setattr(account_closure, "get_transport", lambda _purpose=None: _Refusing())
    monkeypatch.setattr(account_closure, "_whatsapp_leg", _leg)
    tenant_id = await _tenant()
    payload = {"tenant_id": str(tenant_id), "event": account_closure.NOTICE_CLOSED}

    for attempt in range(1, WORKER_MAX_TRIES):
        with pytest.raises(Retry):
            await account_closure.notify_account_closed({"job_try": attempt}, payload)
    assert whatsapps == [], "a retried run sent the WhatsApp again"
    await account_closure.notify_account_closed({"job_try": WORKER_MAX_TRIES}, payload)
    assert whatsapps == [1]


# --- races: one transition, one set of side effects ------------------------------------


async def _locked_waiters() -> int:
    """Backends in this database waiting on a lock right now."""
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        )


async def _race_behind_a_row_lock(
    tenant_id: UUID, lock_sql: str, params: dict[str, Any], requests: list[Any]
) -> list[Any]:
    """Hold a row lock, let every request reach it, then release them together.

    Holding the row is what makes the race deterministic: both requests are parked on the
    same row before either may write, which is the interleaving two clicks can produce.
    """
    import asyncio

    async with tenant_session(tenant_id) as blocker:
        await blocker.execute(text(lock_sql), params)
        tasks = [asyncio.create_task(request) for request in requests]
        for _ in range(200):
            if await _locked_waiters() >= len(requests):
                break
            await asyncio.sleep(0.05)
    return list(await asyncio.gather(*tasks))


@pytest.mark.asyncio
async def test_two_concurrent_undos_reopen_once_and_tell_the_client_once() -> None:
    token, tenant_id = await _admin(), await _tenant()
    await _close(token, tenant_id, confirm=close_account_confirmation(tenant_id))

    async def _undo() -> Any:
        async with _client() as http:
            return await http.delete(
                BASE.format(tenant_id=tenant_id), headers={"Authorization": f"Bearer {token}"}
            )

    responses = await _race_behind_a_row_lock(
        tenant_id,
        "SELECT 1 FROM organizations WHERE id = :t FOR UPDATE",
        {"t": tenant_id},
        [_undo(), _undo()],
    )

    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert [job["event"] for job in await _outbox_jobs(tenant_id)] == ["closed", "restored"]
    assert (await _audit_actions(tenant_id)).count("tenant.closure_reversed") == 1


@pytest.mark.asyncio
async def test_two_concurrent_resends_rotate_the_link_once() -> None:
    token, tenant_id = await _admin(), await _tenant()
    invitation_id = await _invite(token, tenant_id, f"owner-{uuid.uuid4().hex[:8]}@clinic.example")
    await _age_last_send(invitation_id, tenant_id)

    async def _resend() -> Any:
        async with _client() as http:
            return await http.post(
                f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
                json={},
                headers={"Authorization": f"Bearer {token}"},
            )

    responses = await _race_behind_a_row_lock(
        tenant_id,
        "SELECT 1 FROM invitations WHERE id = :i FOR UPDATE",
        {"i": invitation_id},
        [_resend(), _resend()],
    )

    assert sorted(r.status_code for r in responses) == [200, 422], [r.text for r in responses]
    assert "invitation_resend_too_soon" in [_code(r) for r in responses if r.status_code == 422]
    async with tenant_session(tenant_id) as session:
        sends = (
            await session.execute(
                text("SELECT send_count FROM invitations WHERE id = :i"), {"i": invitation_id}
            )
        ).scalar_one()
    assert sends == 2


async def _readdress(token: str, tenant_id: UUID, invitation_id: UUID, email: str) -> Any:
    async with _client() as http:
        return await http.post(
            f"{INVITES.format(tenant_id=tenant_id)}/{invitation_id}/resend",
            json={"email": email, "attestation": "Confirmed by telephone with the owner"},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": readdress_invitation_confirmation(tenant_id, invitation_id),
            },
        )


@pytest.mark.asyncio
async def test_a_corrected_address_that_already_has_a_live_invitation_is_refused() -> None:
    """Re-pointing is a mint as far as the address is concerned: two live keys for one
    address is the state the mint refuses, and revoking the visible one leaves the other."""
    token, tenant_id = await _admin(), await _tenant()
    taken = f"taken-{uuid.uuid4().hex[:8]}@clinic.example"
    await _invite(token, tenant_id, taken)
    invitation_id = await _invite(token, tenant_id, "typo@clinc.example")
    await _age_last_send(invitation_id, tenant_id)

    response = await _readdress(token, tenant_id, invitation_id, taken)

    assert response.status_code == 409, response.text
    assert _code(response) == "invitation_already_pending"
    async with tenant_session(tenant_id) as session:
        live = (
            await session.execute(
                text(
                    "SELECT count(*) FROM invitations WHERE lower(email) = lower(:e) "
                    "AND used_at IS NULL AND expires_at > now()"
                ),
                {"e": taken},
            )
        ).scalar_one()
    assert live == 1


@pytest.mark.asyncio
async def test_a_corrected_address_of_someone_already_on_the_team_is_refused() -> None:
    """Redeeming an invitation as an existing member burns it and grants nothing, so an
    owner invitation re-pointed at a staff member would leave the account without one."""
    token, tenant_id = await _admin(), await _tenant()
    member = f"staff-{uuid.uuid4().hex[:8]}@clinic.example"
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :e, now(), now())"
            ),
            {"id": user_id, "e": member},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :t, :u, 'staff', now(), now())"
            ),
            {"id": uuid.uuid4(), "t": tenant_id, "u": user_id},
        )
    invitation_id = await _invite(token, tenant_id, "typo@clinc.example")
    await _age_last_send(invitation_id, tenant_id)

    response = await _readdress(token, tenant_id, invitation_id, member)

    assert response.status_code == 422, response.text
    assert _code(response) == "member_already_on_team"
