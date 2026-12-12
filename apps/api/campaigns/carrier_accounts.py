"""A client business's own sub-account at the phone company (D-1126).

Each paying client's papers are filed for, and its numbers bought into, a sub-account of our Plivo
account made for that client alone (`engine/plivo_subaccounts`). This module keeps our record of it
(`carrier_accounts`) and is the one place that makes, checks and closes one:

* **made** at the first payment (`owe_carrier_account`, queued in the payment's own transaction by
  `billing/first_payment`), and again on demand before the client's first filing
  (`ensure_carrier_account`), so a payment whose job failed still files in the right place. A
  free trial never gets one: its test calls ring from our own shared number on the main account.
* **checked** daily (`check_carrier_account`): one switched off in the phone company's console is
  switched back on and alarmed, one deleted there is marked `missing` and alarmed.
* **closed** once the client's account is closed past its grace window and every number has left
  it (`close_carrier_account`).

Concurrency: `ensure_carrier_account` holds a per-client advisory lock across the phone company's
answer. That is a lock across a vendor request, which BACKEND-PATTERNS §5 refuses as a general
shape, for the reason `number_supply.buy_number` gives for its own: the thing protected IS the
vendor-side creation, and two sub-accounts for one client have no key to reconcile on afterwards.
A crash between the phone company's answer and our write is recovered by looking the sub-account
up by its name before making one.

Nothing here logs more than ids (hard rule 6). The phone company's id for a sub-account is shown to
operators only (`admin/new_number_routes`); a client is told nothing about it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine.plivo_subaccounts import PlivoSubaccounts, Subaccount, subaccount_name
from apps.api.reliability.service import enqueue_outbox_once
from apps.api.tenancy.lifecycle import assert_account_open

log = get_logger(__name__)

#: The ARQ name of `workers/carrier_accounts.create_carrier_account`.
CREATE_JOB: Final = "create_carrier_account"

AccountStatus = Literal["active", "missing", "closed"]

_READ_SQL: Final = (
    "SELECT vendor_ref, name, status, created_at, checked_at, closed_at FROM carrier_accounts "
    "WHERE tenant_id = :tid AND carrier = 'plivo'"
)
_KEEP_SQL: Final = (
    "INSERT INTO carrier_accounts (id, tenant_id, carrier, name, vendor_ref, status, checked_at) "
    "VALUES (:id, :tid, 'plivo', :name, :ref, 'active', now()) "
    "ON CONFLICT (tenant_id, carrier) DO UPDATE SET name = EXCLUDED.name, "
    "vendor_ref = EXCLUDED.vendor_ref, status = 'active', closed_at = NULL, checked_at = now(), "
    "updated_at = now()"
)
_MARK_SQL: Final = (
    "UPDATE carrier_accounts SET status = :status, checked_at = now(), updated_at = now(), "
    "closed_at = CASE WHEN :status = 'closed' THEN now() END "
    "WHERE tenant_id = :tid AND carrier = 'plivo'"
)
_LIVE_NUMBERS_SQL: Final = (
    "SELECT count(*) FROM phone_numbers WHERE tenant_id = :tid AND released_at IS NULL"
)


@dataclass(frozen=True, slots=True)
class CarrierAccountRow:
    vendor_ref: str
    name: str
    status: AccountStatus
    created_at: datetime
    checked_at: datetime | None
    closed_at: datetime | None


def on_plivo() -> bool:
    """Are numbers rented on our Plivo account now? Only then is a sub-account any use."""
    cfg = get_settings()
    return cfg.engine == "pipecat" and cfg.carrier == "plivo"


def _plivo() -> PlivoSubaccounts:
    from apps.api.engine.carriers import PlivoCarrier, carrier

    plivo = carrier("plivo")
    if not isinstance(plivo, PlivoCarrier):
        raise TypeError("the Plivo carrier is not installed")
    return PlivoSubaccounts(plivo.request)


async def read_carrier_account(
    session: AsyncSession, *, tenant_id: UUID
) -> CarrierAccountRow | None:
    row = (await session.execute(text(_READ_SQL), {"tid": tenant_id})).first()
    if row is None:
        return None
    return CarrierAccountRow(
        vendor_ref=str(row.vendor_ref),
        name=str(row.name),
        status=row.status,
        created_at=row.created_at,
        checked_at=row.checked_at,
        closed_at=row.closed_at,
    )


async def subaccount_of(tenant_id: UUID) -> str | None:
    """The phone company's id of this client's sub-account while it is in use, else None."""
    async with tenant_session(tenant_id) as session:
        kept = await read_carrier_account(session, tenant_id=tenant_id)
    return kept.vendor_ref if kept is not None and kept.status == "active" else None


async def owe_carrier_account(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Promise this account its sub-account, in the transaction that made it paid. Once per
    account, whichever door to "paid" got there first."""
    message = await enqueue_outbox_once(
        session,
        job=CREATE_JOB,
        payload={"tenant_id": str(tenant_id)},
        dedupe_key=f"carrier-account:{tenant_id}",
    )
    return message is not None


def _on_trial() -> ProblemError:
    return ProblemError.business_rule(
        "carrier_account_on_trial",
        "A free trial gets no phone-company account of its own; it is made at the first payment.",
        remediation="Wait for the client's first payment, then try again.",
    )


async def _refuse_trial(session: AsyncSession, tenant_id: UUID) -> None:
    from apps.api.compliance.trial_access import restricting_trial

    if await restricting_trial(session, tenant_id=tenant_id) is not None:
        raise _on_trial()


def _disabled_there(tenant_id: UUID) -> None:
    alert(
        "CORE_LOGIC",
        "carrier_account_disabled",
        detail=(
            "a client's sub-account at Plivo was switched off, so its numbers could not take or "
            "place calls. It was switched back on. If somebody switched it off on purpose, "
            "close the client's account here instead (runbook: carriers, Plivo)."
        ),
        tenant_id=str(tenant_id),
    )


async def ensure_carrier_account(tenant_id: UUID) -> str:
    """The id of this client's sub-account at Plivo, made now if it has none. Safe to repeat and
    to race: one client never gets two. Refused for an account still on its free trial."""
    plivo = _plivo()
    name = subaccount_name(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"carrier-account:{tenant_id}"},
        )
        kept = await read_carrier_account(session, tenant_id=tenant_id)
        if kept is not None and kept.status == "active":
            return kept.vendor_ref
        await assert_account_open(session, tenant_id=tenant_id)
        await _refuse_trial(session, tenant_id)
        # A crash after the phone company made one and before we recorded it, or one marked
        # missing that is there after all: found by its name, never made twice.
        found: Subaccount | None = await plivo.named(name)
        if found is None:
            found = await plivo.create(name)
            made = True
        else:
            made = False
            if not found.enabled:
                await plivo.enable(found)
                _disabled_there(tenant_id)
        await session.execute(
            text(_KEEP_SQL),
            {"id": uuid7(), "tid": tenant_id, "name": name, "ref": found.auth_id},
        )
    log.info("carrier_account_kept", extra={"tenant_id": str(tenant_id), "made": made})
    return found.auth_id


CheckOutcome = Literal["none", "fine", "enabled_again", "missing"]


async def check_carrier_account(tenant_id: UUID) -> CheckOutcome:
    """Is this client's sub-account still there and switched on? One switched off is switched
    back on; one gone is marked `missing` for the next filing to find or remake."""
    async with tenant_session(tenant_id) as session:
        kept = await read_carrier_account(session, tenant_id=tenant_id)
    if kept is None or kept.status != "active":
        return "none"
    plivo = _plivo()
    found = await plivo.get(kept.vendor_ref)
    outcome: CheckOutcome = "fine"
    if found is None:
        outcome = "missing"
        alert(
            "CORE_LOGIC",
            "carrier_account_missing",
            detail=(
                "a client's sub-account at Plivo is gone, though the client's account here is "
                "open. Its numbers, if any, are now on our main account or were deleted with it. "
                "The next filing makes it again; check its numbers on the client's New numbers "
                "page (runbook: carriers, Plivo)."
            ),
            tenant_id=str(tenant_id),
        )
    elif not found.enabled:
        await plivo.enable(found)
        _disabled_there(tenant_id)
        outcome = "enabled_again"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(_MARK_SQL),
            {"tid": tenant_id, "status": "missing" if outcome == "missing" else "active"},
        )
    return outcome


CloseOutcome = Literal["none", "numbers_held", "still_holds", "closed"]


async def close_carrier_account(tenant_id: UUID) -> CloseOutcome:
    """Delete the sub-account of an account that has closed, once nothing is left in it.

    Runs after the account's numbers are released (`workers/number_holds`) and after its papers
    are withdrawn where that is done elsewhere; it withdraws any papers still filed for the
    sub-account itself, so it does not depend on that having happened. A sub-account that still
    holds a number at the phone company is left as it is and alarmed: deleting it would move
    the number to our main account (`PlivoSubaccounts.delete`), still rented and in nobody's
    name."""
    async with tenant_session(tenant_id) as session:
        kept = await read_carrier_account(session, tenant_id=tenant_id)
        live = await session.scalar(text(_LIVE_NUMBERS_SQL), {"tid": tenant_id})
    if kept is None or kept.status == "closed":
        return "none"
    if live:
        return "numbers_held"
    if kept.status == "active":
        plivo = _plivo()
        if await plivo.numbers(kept.vendor_ref):
            alert(
                "CORE_LOGIC",
                "carrier_account_still_holds_numbers",
                detail=(
                    "a closed client's sub-account at Plivo still holds a number, though none is "
                    "recorded here, so it was not deleted. Release the number in Plivo's console "
                    "or record it against a client (runbook: carriers, Plivo)."
                ),
                tenant_id=str(tenant_id),
            )
            return "still_holds"
        for compliance_id, status in await plivo.papers(kept.vendor_ref):
            # "Applications with `status=expired` cannot be deleted" (compliance.md, Delete).
            if status != "expired":
                await plivo.delete_papers(compliance_id)
        for app_id in await plivo.applications(kept.vendor_ref):
            await plivo.delete_application(app_id)
        await plivo.delete(kept.vendor_ref)
    async with tenant_session(tenant_id) as session:
        await session.execute(text(_MARK_SQL), {"tid": tenant_id, "status": "closed"})
    log.info("carrier_account_closed", extra={"tenant_id": str(tenant_id)})
    return "closed"


__all__ = [
    "CREATE_JOB",
    "AccountStatus",
    "CarrierAccountRow",
    "check_carrier_account",
    "close_carrier_account",
    "ensure_carrier_account",
    "on_plivo",
    "owe_carrier_account",
    "read_carrier_account",
    "subaccount_of",
]
