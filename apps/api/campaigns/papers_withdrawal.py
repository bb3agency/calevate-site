"""A closed client's number papers withdrawn from our Plivo account once its numbers are gone.

A client that leaves would otherwise leave a live, accepted application holding its GST or
incorporation certificate on our carrier account for good. Plivo's delete is soft (Plivo keeps
the record), so this does not finish erasure there; that needs the data processing terms.

ONLY AFTER EVERY NUMBER IS RELEASED. Deleting an accepted application unlinks its numbers
(`engine/plivo_hygiene.withdraw_papers`), and a closed account's numbers are held, still rented,
until the hold job releases them (`workers/number_holds.py`, D-860). So this runs at the end of
that job's pass over a closed tenant and does nothing while one of its numbers is live, whatever
the provider: a reopened account must get back numbers that still call.

The row lock, the closure read and the count are taken in one transaction before Plivo is asked,
so a reopening or a new rental committing meanwhile waits for this one and is then seen by it, or
lands after the withdrawal and refiles (`expired` is a state a new filing moves on from,
`new_number_papers.SENDABLE`). The row is marked `expired` with our own note: the same state a
reading of an application the account no longer holds records.
"""

from __future__ import annotations

from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text

from apps.api.compliance.audit import write_audit
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session
from apps.api.engine.plivo_hygiene import withdraw_papers
from apps.api.tenancy.closure import read_closure

log = get_logger(__name__)

AUDIT_ACTION: Final = "number_papers.withdrawn"
WITHDRAWN_NOTE: Final = "Withdrawn when the account closed and its numbers were given back."

#: The application Plivo still holds for this client. An expired one cannot be deleted there,
#: and one still being sent is finished by its own press first.
_LIVE_PAPERS: Final = (
    "SELECT id, vendor_ref, status FROM number_applications WHERE account = 'plivo' "
    "AND vendor_ref IS NOT NULL "
    "AND status IN ('submitted', 'accepted', 'rejected', 'suspended', 'unknown') FOR UPDATE"
)
_LIVE_NUMBERS: Final = "SELECT count(*) FROM phone_numbers WHERE released_at IS NULL"
_MARK: Final = (
    "UPDATE number_applications SET status = 'expired', note = :note, checked_at = now(), "
    "updated_at = now() WHERE id = :id"
)

Withdrawal = Literal["nothing", "open", "numbers_left", "withdrawn", "failed"]


async def withdraw_closed_account_papers(tenant_id: UUID) -> Withdrawal:
    """Withdraw this tenant's Plivo application if its account is closed and it rents nothing.
    Safe to repeat: a withdrawn one is no longer selected, and one Plivo no longer holds counts
    as withdrawn. A refusal alarms and is tried again on the hold job's next pass."""
    try:
        async with tenant_session(tenant_id) as session:
            row = (await session.execute(text(_LIVE_PAPERS))).first()
            if row is None:
                return "nothing"
            closure = await read_closure(session, tenant_id=tenant_id, for_update=True)
            if not (closure.is_closed or closure.is_erased):
                return "open"
            if await session.scalar(text(_LIVE_NUMBERS)):
                return "numbers_left"
            await withdraw_papers(str(row.vendor_ref))
            await session.execute(text(_MARK), {"id": row.id, "note": WITHDRAWN_NOTE})
            await write_audit(
                session,
                action=AUDIT_ACTION,
                actor_type="system",
                tenant_id=tenant_id,
                object_type="number_application",
                object_id=str(row.id),
                summary={"account": "plivo", "status_before": str(row.status)},
            )
    except ProblemError as exc:
        alert(
            "CORE_LOGIC",
            "number_papers_withdrawal_failed",
            detail=(
                "a closed client's business papers could not be withdrawn from our phone "
                f"carrier account after its numbers were given back ({exc.code}). Its "
                "certificates stay filed there until this succeeds; the hourly held-number "
                "pass tries again."
            ),
            tenant_id=str(tenant_id),
        )
        return "failed"
    log.info("number_papers_withdrawn", extra={"tenant_id": str(tenant_id)})
    return "withdrawn"


__all__ = ["AUDIT_ACTION", "WITHDRAWN_NOTE", "Withdrawal", "withdraw_closed_account_papers"]
