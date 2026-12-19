"""A client's certificates going to the phone company with nobody pressing (D-1134).

On our own loop with Plivo, a client's number is rented in its own name, so its papers have to be
accepted there first. They are sent as soon as the client has paid, is verified and holds a
certificate, whichever of those comes last: each door that makes one of them true promises the
job in its own transaction (`owe_papers`), and the job reads every condition again (`read_verdict`),
so a promise made too early does nothing. Two doors at once each promise one, and
`new_number_papers.send_papers` files one application however many run.

WHAT IS NEVER SENT AGAIN BY ITSELF: papers the phone company turned down, suspended or let lapse.
A certificate that came after that filing is, over the application it corrects. A filing whose
answer was lost is finished, never repeated: it is looked for there first.

`number_papers_auto_send` off leaves every filing to an operator's press, which works either way.
"""

from __future__ import annotations

from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.number_rental import today_ist
from apps.api.campaigns.new_number_papers import check_papers, files_itself, send_papers
from apps.api.campaigns.new_numbers import (
    Application,
    certificate_owed,
    certificates,
    read_journey,
)
from apps.api.compliance.audit import write_audit
from apps.api.compliance.kyc_documents import KycDocumentRow
from apps.api.compliance.trial_access import restricting_trial
from apps.api.db.session import tenant_session
from apps.api.engine.number_papers import PapersAccount
from apps.api.reliability.service import enqueue_outbox, enqueue_outbox_once
from apps.api.tenancy.closure import read_closure

#: The ARQ name of `workers/new_numbers.send_number_papers`.
SEND_JOB: Final = "send_number_papers"

#: Where the papers stand. `send` is the only one that sends; `unanswered` is a filing of ours
#: whose answer was lost; the rest name the condition that is missing.
Verdict = Literal[
    "send",
    "unanswered",
    "switched_off",
    "account_closed",
    "not_paid",
    "planned_elsewhere",
    "not_verified",
    "no_certificate",
    "certificate_asked_for",
    "already_filed",
    "same_papers",
]


async def owe_papers(session: AsyncSession, *, tenant_id: UUID) -> None:
    """Promise this client's filing in the transaction that made one of its conditions true. The
    others are not asked here: a payment and a review committing together would each see the
    other undone, and neither would promise it."""
    if files_itself("plivo"):
        await enqueue_outbox(session, job=SEND_JOB, payload={"tenant_id": str(tenant_id)})


async def owe_missed_papers(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Promise the filing of a client that could be filed and is not: verified before this
    existed, or whose job was lost. At most once a day each, so papers that cannot get through
    are not tried all day."""
    if not files_itself("plivo") or await session.scalar(text(_FILED_SQL), {"tid": tenant_id}):
        return False
    if await read_verdict(session, tenant_id=tenant_id) != "send":
        return False
    promised = await enqueue_outbox_once(
        session,
        job=SEND_JOB,
        payload={"tenant_id": str(tenant_id)},
        dedupe_key=f"number-papers:{tenant_id}:{today_ist().isoformat()}",
    )
    return promised is not None


#: Nothing to look at for this client: not verified, or its papers are with the phone company.
_FILED_SQL: Final = (
    "SELECT NOT EXISTS (SELECT 1 FROM kyc_records WHERE tenant_id = :tid AND status = 'verified') "
    "OR EXISTS (SELECT 1 FROM number_applications WHERE tenant_id = :tid AND account = 'plivo' "
    "AND status IN ('sending', 'submitted', 'accepted', 'suspended', 'unknown'))"
)
_PAID_SQL: Final = "SELECT first_paid_at IS NOT NULL FROM organizations WHERE id = :tid"


async def read_verdict(session: AsyncSession, *, tenant_id: UUID) -> Verdict:
    """May this client's papers go to the phone company now, and if not, why. Reads only our own
    records, in the client's session."""
    if not files_itself("plivo"):
        return "switched_off"
    closure = await read_closure(session, tenant_id=tenant_id)
    if closure.is_closed or closure.is_erased:
        return "account_closed"
    if (
        not await session.scalar(text(_PAID_SQL), {"tid": tenant_id})
        or await restricting_trial(session, tenant_id=tenant_id) is not None
    ):
        return "not_paid"
    journey = await read_journey(session, tenant_id=tenant_id, prefer="pipecat")
    if journey.account != "plivo":
        return "planned_elsewhere"
    if not journey.kyc.is_verified:
        return "not_verified"
    rows = await certificates(session, tenant_id=tenant_id)
    if not rows or not journey.kyc.legal_business_name:
        return "no_certificate"
    if await certificate_owed(session, tenant_id=tenant_id, task=journey.task):
        return "certificate_asked_for"
    return _of_application(journey.application, newest=rows[0])


def _of_application(application: Application | None, *, newest: KycDocumentRow) -> Verdict:
    if application is None:
        return "send"
    if application.status == "sending":
        return "unanswered"
    if application.status not in ("rejected", "expired"):
        return "already_filed"
    # Lapsed with no id of the phone company's: it never arrived there (`check_papers`).
    never_arrived = application.status == "expired" and application.ref is None
    return "send" if never_arrived or newest.created_at > application.sent_at else "same_papers"


async def file_by_itself(tenant_id: UUID) -> Verdict:
    """Send this client's papers if they may go, and say what was found: `send` means they went.
    Raises what `send_papers` raises."""
    verdict = await _verdict(tenant_id)
    if verdict == "unanswered":
        await check_papers(tenant_id, account="plivo", keep_suspension=True)
        verdict = await _verdict(tenant_id)
    if verdict != "send":
        return verdict
    async with tenant_session(tenant_id) as session:
        # Committed before anything leaves us, as an operator's press is.
        await _audit(session, tenant_id, "new_number.papers_send_requested", "plivo")

    async def sent(session: AsyncSession, account: PapersAccount) -> None:
        await _audit(session, tenant_id, "new_number.papers_sent", account)

    await send_papers(tenant_id, engine="pipecat", audit=sent, by_itself=True)
    return "send"


async def _verdict(tenant_id: UUID) -> Verdict:
    async with tenant_session(tenant_id) as session:
        return await read_verdict(session, tenant_id=tenant_id)


async def _audit(
    session: AsyncSession, tenant_id: UUID, action: str, account: PapersAccount
) -> None:
    await write_audit(
        session,
        action=action,
        actor_type="system",
        tenant_id=tenant_id,
        object_type="organization",
        object_id=str(tenant_id),
        summary={"account": account, "by_itself": "True"},
    )


__all__ = [
    "SEND_JOB",
    "Verdict",
    "file_by_itself",
    "owe_missed_papers",
    "owe_papers",
    "read_verdict",
]
