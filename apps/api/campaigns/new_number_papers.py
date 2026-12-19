"""Filing a client's documents where its new number is rented, and reading the answer (D-1117).

One application per account (`number_applications`), filed by itself (`papers_by_itself`, D-1134)
or on an operator's press, and read back until it is decided (`workers/new_numbers`). What the
answer makes the client's to do is told to it once, in the transaction that records the answer
(`_say_what_is_next`). The certificates are read from the encrypted store and
opened in memory for that one request; nothing about them is logged.

A filing is two steps apart from the account's answer: `sending` is committed first, and the
account is asked for an application of ours before one is filed, so a press whose answer was lost
finishes that filing and never makes a second.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import EngineName

from apps.api.campaigns.carrier_accounts import (
    ensure_carrier_account,
    on_plivo,
    read_carrier_account,
)
from apps.api.campaigns.new_numbers import (
    Application,
    FiledBy,
    Journey,
    certificates,
    read_application,
    read_journey,
    start,
    tell_client,
)
from apps.api.compliance.kyc import KycRecord, read_kyc
from apps.api.compliance.kyc_documents import open_document
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import acting_on
from apps.api.engine.carrier_refusals import ACCOUNT_MISSING, PAPERS_OTHER_ACCOUNT
from apps.api.engine.number_papers import (
    ACCOUNT_NAMES,
    TAKES_PAPERS,
    BusinessPapers,
    CertificateKind,
    Paper,
    PapersAccount,
    PapersState,
    PapersStatus,
    application_not_accepted,
    number_papers,
    papers_account,
)
from apps.api.engine.number_shapes import renting_carrier
from apps.api.tenancy.lifecycle import assert_account_open

log = get_logger(__name__)

#: States a new filing is what moves on. A suspension is lifted at the phone company
#: (`own-loop-findings/2026-12-03/plivo/numbers_rent-india-numbers.md`, "Application Status"),
#: never by filing again.
SENDABLE: Final = frozenset({"none", "rejected", "expired"})


#: Refusals that prove nothing was filed, so the client is put back where it was.
NOTHING_FILED: Final = frozenset(
    {"number_papers_refused", "carrier_not_configured", PAPERS_OTHER_ACCOUNT, ACCOUNT_MISSING}
)

#: A filing's files go up in this long. Until then one that is not found there is on its way.
FILING_WITHIN: Final = timedelta(minutes=2)


def _marker(tenant_id: UUID, attempt: int) -> str:
    """What an application is filed under, so one of ours is found again by it. Our own id, and
    nothing about the business. It keeps the earlier product name: Plivo holds it for good, and
    an application not found by it would be filed a second time (D-1127)."""
    return f"calevate-{tenant_id}-{attempt}"


_MARKER: Final = re.compile(
    r"^calevate-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})-\d+$"
)


def marked_tenant(marker: str) -> UUID | None:
    """The client an application filed under `marker` is for, or None for one not of ours."""
    found = _MARKER.match(marker)
    return UUID(found.group(1)) if found else None


async def _papers(tenant_id: UUID) -> BusinessPapers:
    from apps.workers.storage import read_kb_object

    async with tenant_session(tenant_id) as session:
        kyc = await read_kyc(session, tenant_id=tenant_id)
        rows = await certificates(session, tenant_id=tenant_id)
    if not rows or not kyc.is_verified or not kyc.legal_business_name:
        raise ProblemError.business_rule(
            "number_papers_missing",
            "This business is not verified, or we hold no certificate for it.",
            remediation="Ask the client for what is missing, then send.",
        )
    papers: list[Paper] = []
    for row in rows:
        ciphertext = await read_kb_object(row.object_key)
        if ciphertext is None:
            raise ProblemError.business_rule(
                "business_document_unavailable",
                "A certificate on file could not be read.",
                remediation="Ask the client to send it again.",
            )
        papers.append(
            Paper(
                kind=row.kind,
                filename=row.filename,
                content_type=row.content_type,
                data=open_document(
                    tenant_id=tenant_id, document_id=row.id, envelope=row.envelope(ciphertext)
                ),
            )
        )
    return BusinessPapers(
        legal_name=kyc.legal_business_name,
        owner_name=owner_name(kyc),
        gstin=kyc.gstin if kyc.gst_registered else None,
        papers=tuple(papers),
    )


def owner_name(kyc: KycRecord) -> str:
    return kyc.signatory_name or kyc.verified_name or ""


async def _store(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    account: PapersAccount,
    state: PapersState,
    filed_by: FiledBy,
    attempt: int,
    sent: bool,
    account_ref: str | None = None,
) -> None:
    """Record what the account said. `sent`: this is a new filing, so its date moves.
    `account_ref`: the client's sub-account it was filed for; None keeps the one recorded."""
    await session.execute(
        text(
            "INSERT INTO number_applications (id, tenant_id, account, status, vendor_ref, "
            "filed_by, attempt, note, sent_at, checked_at, carrier_account_ref) VALUES (:id, "
            ":tid, :account, :status, :ref, :by, :attempt, :note, now(), now(), :acct) "
            "ON CONFLICT (tenant_id, account) DO UPDATE SET status = EXCLUDED.status, "
            # Another attempt is another application: the last one's id is not its id.
            "vendor_ref = COALESCE(EXCLUDED.vendor_ref, CASE WHEN number_applications.attempt = "
            "EXCLUDED.attempt THEN number_applications.vendor_ref END), "
            "filed_by = EXCLUDED.filed_by, attempt = EXCLUDED.attempt, note = EXCLUDED.note, "
            "sent_at = CASE WHEN :sent THEN now() ELSE number_applications.sent_at END, "
            "checked_at = now(), updated_at = now(), carrier_account_ref = "
            "COALESCE(EXCLUDED.carrier_account_ref, number_applications.carrier_account_ref)"
        ),
        {
            "id": uuid7(),
            "acct": account_ref,
            "tid": tenant_id,
            "account": account,
            "status": state.status,
            "ref": state.ref,
            "by": filed_by,
            "attempt": attempt,
            "note": state.note,
            "sent": sent,
        },
    )


def _sendable(journey: Journey) -> tuple[EngineName, PapersAccount]:
    if journey.account is None or journey.engine is None:
        raise ProblemError.business_rule(
            "number_account_not_reachable",
            "No phone-number account is set up yet.",
            remediation="Finish the next engine's set-up page first.",
        )
    before = journey.application
    if not journey.kyc.is_verified or (before is not None and before.status not in SENDABLE):
        raise ProblemError.conflict(
            "number_papers_not_sendable",
            "The documents cannot be sent now: the business is not verified, or they are already "
            "with the phone company.",
            remediation="Read where this client stands again.",
        )
    return journey.engine, journey.account


#: Writes the audit row in the session that records the account's answer.
Audit = Callable[[AsyncSession, PapersAccount], Awaitable[None]]


async def send_papers(
    tenant_id: UUID, *, engine: EngineName | None, audit: Audit, by_itself: bool = False
) -> Journey:
    """File this business's documents with the account its number is rented from, for the
    business's own sub-account there (D-1126), made first if it has none. `by_itself`: nobody
    pressed (`papers_by_itself`)."""
    async with tenant_session(tenant_id) as session:
        await assert_account_open(session, tenant_id=tenant_id)
    business = await _papers(tenant_id)
    own_account = await _own_account(tenant_id, engine=engine)
    async with tenant_session(tenant_id) as session:
        # Held until `sending` is committed, which refuses a second press.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"number-papers:{tenant_id}"},
        )
        await start(session, tenant_id=tenant_id, engine=engine)
        journey = await read_journey(session, tenant_id=tenant_id)
        on, account = _sendable(journey)
        desk = number_papers(account)
        if desk is None:
            raise ProblemError.business_rule(
                "number_papers_by_hand",
                f"{ACCOUNT_NAMES[account]} takes no documents from here.",
                remediation="File them there yourself, then record the result.",
            )
        before = journey.application
        correcting = before.ref if before is not None and before.status == "rejected" else None
        attempt = 1 if before is None else before.attempt + (0 if correcting else 1)
        # A correction stays where it was filed: Plivo refuses to change an application's
        # sub-account.
        filed_for = before.account_ref if correcting and before is not None else own_account
        if account == "plivo" and own_account is None:
            raise ProblemError.conflict(
                "number_papers_not_sendable",
                "Where this client's documents go changed while they were being sent.",
                remediation="Read where this client stands again.",
            )
        await _store(
            session,
            tenant_id=tenant_id,
            account=account,
            state=PapersState(status="sending", ref=correcting),
            filed_by="itself" if by_itself else "request",
            attempt=attempt,
            sent=True,
            account_ref=filed_for,
        )
    marker = _marker(tenant_id, attempt)
    try:
        with acting_on(on):
            there = (
                None
                if correcting
                else await desk.find(business, marker=marker, account_ref=filed_for)
            )
            if there is not None and there.status == "rejected":
                correcting, there = there.ref, None
            state = there or await desk.send(
                business, marker=marker, rejected_ref=correcting, account_ref=filed_for
            )
    except ProblemError as exc:
        if exc.code in NOTHING_FILED:
            # Nothing was filed, so this client is back where it was.
            await _put_back(tenant_id, account=account, before=before)
        raise
    async with tenant_session(tenant_id) as session:
        await _store(
            session,
            tenant_id=tenant_id,
            account=account,
            state=state,
            filed_by="itself" if by_itself else "request",
            attempt=attempt,
            sent=False,
            account_ref=filed_for,
        )
        await audit(session, account)
        await _say_what_is_next(session, tenant_id=tenant_id, account=account, status=state.status)
        after = await read_journey(session, tenant_id=tenant_id)
    log.info(
        "number_papers_sent",
        extra={"tenant_id": str(tenant_id), "account": account, "status": state.status},
    )
    return after


async def _own_account(tenant_id: UUID, *, engine: EngineName | None) -> str | None:
    """The client's sub-account its papers are filed for: made now, before its first filing,
    where its numbers are rented on Plivo; None elsewhere. Read before the filing's own session,
    which this must not be nested in (`ensure_carrier_account` holds its own)."""
    async with tenant_session(tenant_id) as session:
        journey = await read_journey(session, tenant_id=tenant_id, prefer=engine)
    if journey.account != "plivo":
        return None
    return await ensure_carrier_account(tenant_id)


async def _put_back(tenant_id: UUID, *, account: PapersAccount, before: Application | None) -> None:
    async with tenant_session(tenant_id) as session:
        if before is None:
            await session.execute(
                text("DELETE FROM number_applications WHERE tenant_id = :tid AND account = :acc"),
                {"tid": tenant_id, "acc": account},
            )
            return
        await _store(
            session,
            tenant_id=tenant_id,
            account=account,
            state=PapersState(status=before.status, ref=before.ref, note=before.note),
            filed_by=before.filed_by,
            attempt=before.attempt,
            sent=False,
        )


#: To a client whose certificate the phone company turned down, in our words: its own reason names
#: it, and reaches operators only (D-679).
FRESH_CERTIFICATE_NOTE: Final = (
    "The certificate we sent was not accepted. Download a new copy from the government website "
    "and send that. Check that it shows your business's name and is still active."
)


async def _say_what_is_next(
    session: AsyncSession, *, tenant_id: UUID, account: PapersAccount, status: PapersStatus
) -> None:
    """Tell the client, in the transaction that records the account's new answer, when that answer
    makes the next step its own: accepted, where it buys its own number, and turned down, where a
    fresh certificate files itself. Anything else is an operator's, who is alarmed
    (`workers/new_numbers`)."""
    if status not in ("accepted", "rejected"):
        return
    journey = await read_journey(session, tenant_id=tenant_id)
    if journey.account != account:
        return
    told = journey.task.told_step if journey.task is not None else None
    if journey.step == "number" and journey.buys_for_itself and told != "number":
        await tell_client(session, tenant_id=tenant_id)
    elif journey.step == "fix" and status == "rejected" and files_itself(account):
        rows = await certificates(session, tenant_id=tenant_id)
        kind: CertificateKind = "gst" if rows and rows[0].kind == "gst" else "registration"
        await tell_client(
            session, tenant_id=tenant_id, certificate=kind, note=FRESH_CERTIFICATE_NOTE
        )


def files_itself(account: PapersAccount) -> bool:
    """Are a client's documents sent to this account with nobody pressing? Only to the Plivo
    account its numbers are rented on now, and while an operator has not switched it off."""
    return account == "plivo" and on_plivo() and get_settings().number_papers_auto_send


async def record_by_hand(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    engine: EngineName | None,
    state: PapersState,
) -> Journey:
    """What a person did at an account and what it answered, in the caller's session."""
    await start(session, tenant_id=tenant_id, engine=engine)
    journey = await read_journey(session, tenant_id=tenant_id)
    if journey.account is None or not journey.kyc.is_verified:
        raise ProblemError.business_rule(
            "number_papers_not_sendable",
            "The business is not verified, or no phone-number account is set up.",
            remediation="Read where this client stands again.",
        )
    if state.status == "accepted" and not state.ref and journey.account in TAKES_PAPERS:
        raise ProblemError.business_rule(
            "number_papers_reference_needed",
            f"A number is rented on {ACCOUNT_NAMES[journey.account]} under the application's id.",
            remediation="Copy the application's id from its console and record it here.",
        )
    before = journey.application
    if state.ref is None and before is not None:
        state = replace(state, ref=before.ref)
    # One filed by hand is filed for the client's sub-account (runbook: carriers), so its numbers
    # are bought there; one filed elsewhere is refused by name when a number is bought under it.
    own = (
        await read_carrier_account(session, tenant_id=tenant_id)
        if journey.account == "plivo"
        else None
    )
    filed_for = own.vendor_ref if own is not None and own.status == "active" else None
    if filed_for is None and before is not None:
        filed_for = before.account_ref
    await _link_held(session, account=journey.account, state=state, account_ref=filed_for)
    await _store(
        session,
        tenant_id=tenant_id,
        account=journey.account,
        state=state,
        filed_by="hand",
        attempt=before.attempt if before is not None else 1,
        sent=before is None or before.status in SENDABLE,
        account_ref=filed_for,
    )
    if before is None or before.status != state.status:
        await _say_what_is_next(
            session, tenant_id=tenant_id, account=journey.account, status=state.status
        )
    return await read_journey(session, tenant_id=tenant_id)


async def record_refusal(tenant_id: UUID, *, account: PapersAccount, note: str) -> None:
    """Keep a filing the account refused at once, or that could not be put together, as turned
    down: it shows on New numbers with why, and the same papers are not sent again by themselves.
    Only for a filing nobody pressed; an operator's press is answered on the screen."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"number-papers:{tenant_id}"},
        )
        before = await read_application(session, tenant_id=tenant_id, account=account)
        if before is not None and before.status not in SENDABLE:
            return
        await start(session, tenant_id=tenant_id, engine=_engine_of(account))
        await _store(
            session,
            tenant_id=tenant_id,
            account=account,
            state=PapersState(
                status="rejected", ref=before.ref if before is not None else None, note=note
            ),
            filed_by="itself",
            attempt=before.attempt if before is not None else 1,
            sent=True,
        )


async def _identity(tenant_id: UUID) -> BusinessPapers | None:
    """Who the business is, without its files: enough for an account that finds an application by
    the business itself. None while it is not verified or has no GST number."""
    async with tenant_session(tenant_id) as session:
        kyc = await read_kyc(session, tenant_id=tenant_id)
    gstin = kyc.gstin if kyc.gst_registered else None
    if not kyc.is_verified or not gstin:
        return None
    return BusinessPapers(
        legal_name=kyc.legal_business_name or "", owner_name=owner_name(kyc), gstin=gstin, papers=()
    )


async def _found_there(tenant_id: UUID, *, account: PapersAccount) -> PapersState | None:
    """An application of this business the account already holds though none is recorded here:
    one an operator filed in the account's own console. Recorded as filed by hand, so the
    business is never asked to file twice."""
    desk = number_papers(account)
    if desk is None or not desk.matches_business:
        return None
    business = await _identity(tenant_id)
    if business is None:
        return None
    with acting_on(_engine_of(account)):
        state = await desk.find(business, marker=_marker(tenant_id, 1))
    if state is None:
        return None
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"number-papers:{tenant_id}"},
        )
        if await read_application(session, tenant_id=tenant_id, account=account) is not None:
            # Filed or recorded while this was being read.
            return None
        await _store(
            session,
            tenant_id=tenant_id,
            account=account,
            state=state,
            filed_by="hand",
            attempt=1,
            sent=True,
        )
    log.info(
        "number_papers_found_there",
        extra={"tenant_id": str(tenant_id), "account": account, "status": state.status},
    )
    return state


def _engine_of(account: PapersAccount) -> EngineName:
    return "bolna" if account == "bolna" else "pipecat"


async def check_papers(
    tenant_id: UUID, *, account: PapersAccount, keep_suspension: bool = False
) -> PapersState | None:
    """Read this client's application where it was filed, and record it. None when nothing is
    filed there, that account answers no request, or a filing under way says more than this
    reading could.

    `keep_suspension`: a recorded suspension stays recorded whatever the account now says, and
    the reading is returned unrecorded. A suspension holds the business's outbound calls
    (`engine/carrier_refusals`), and only an operator lifts it, once the complaints behind it are
    answered; the poller asks with this set.

    An account that matches the business itself (`NumberPapers.matches_business`) is asked for
    the business's own application each time rather than the one id recorded, so one refiled in
    its console after a rejection is read as it now stands."""
    async with tenant_session(tenant_id) as session:
        application = await read_application(session, tenant_id=tenant_id, account=account)
    desk = number_papers(account)
    if desk is None:
        return None
    if application is None:
        return await _found_there(tenant_id, account=account)
    by_business = desk.matches_business and application.status != "sending"
    if application.by_hand and application.ref is None and not by_business:
        return None
    business = await _identity(tenant_id) if by_business else None
    if by_business and business is None:
        return None
    with acting_on(_engine_of(account)):
        if business is not None:
            state = await desk.find(business, marker=_marker(tenant_id, application.attempt))
        elif application.ref is not None and application.status != "sending":
            state = await desk.read(application.ref, account_ref=application.account_ref)
        else:
            state = await desk.find(
                await _papers(tenant_id),
                marker=_marker(tenant_id, application.attempt),
                account_ref=application.account_ref,
            )
    if state is None:
        if (
            application.status == "sending"
            and datetime.now(UTC) - application.sent_at < FILING_WITHIN
        ):
            return None
        # Deleted there, or it never arrived: it has to be sent again.
        state = PapersState(status="expired", note="The account holds no such application.")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "SELECT 1 FROM number_applications WHERE tenant_id = :tid AND account = :acc "
                "FOR UPDATE"
            ),
            {"tid": tenant_id, "acc": account},
        )
        now = await read_application(session, tenant_id=tenant_id, account=account)
        if now is None or (now.status, now.ref, now.attempt, now.sent_at) != (
            application.status,
            application.ref,
            application.attempt,
            application.sent_at,
        ):
            # Filed or recorded while this was being read, so this answer is the older one.
            return None
        if keep_suspension and now.status == "suspended" and state.status != "suspended":
            return state
        if application.status != "accepted":
            await _link_held(
                session, account=account, state=state, account_ref=application.account_ref
            )
        await _store(
            session,
            tenant_id=tenant_id,
            account=account,
            state=state,
            filed_by=application.filed_by,
            attempt=application.attempt,
            sent=False,
        )
        if state.status != now.status:
            await _say_what_is_next(
                session, tenant_id=tenant_id, account=account, status=state.status
            )
    return state


async def _link_held(
    session: AsyncSession,
    *,
    account: PapersAccount,
    state: PapersState,
    account_ref: str | None,
) -> None:
    """Put the numbers this client already has on that account under the application just accepted.
    Before it is recorded as accepted, so one that cannot be linked is tried again at the next
    reading instead of being called the client's own."""
    if state.status != "accepted" or state.ref is None or account not in TAKES_PAPERS:
        return
    on = _engine_of(account)
    held = (
        await session.execute(
            text(
                "SELECT e164, engine_number_ref FROM phone_numbers WHERE released_at IS NULL "
                "AND (provider = :on OR engine_number_ref LIKE :carried)"
            ),
            {"on": on, "carried": f"bolna:{account}:%"},
        )
    ).all()
    here = [str(e164) for e164, handle in held if _held_by(account, handle)]
    desk = number_papers(account) if here else None
    if desk is None:
        return
    with acting_on(on):
        for e164 in here:
            await desk.link(e164, state.ref, account_ref=account_ref)


def _held_by(account: PapersAccount, handle: str | None) -> bool:
    """Is this number on the account the application was filed with? A number stays on the carrier
    that rents it whichever platform answers it and whatever the carrier setting says now, and one
    carrier cannot put another's number under an application."""
    carrier = renting_carrier(handle)
    return carrier is None or carrier == account


async def refresh_unaccepted(tenant_id: UUID, *, engine: EngineName) -> None:
    """Ask an account that knows the business itself for this client's application again while
    the one recorded is not accepted, so one accepted there since the last reading, or filed in
    its console, is what `application_for` then reads. Raises what the account's read raises.

    Run BEFORE the caller opens its own session: the read and its record hold connections of
    their own, and inside a request already holding an admin and a tenant session they would
    make three (`scripts/check_session_nesting`)."""
    account = papers_account(engine)
    desk = number_papers(account)
    if desk is None or not desk.matches_business:
        return
    async with tenant_session(tenant_id) as session:
        application = await read_application(session, tenant_id=tenant_id, account=account)
    if application is None or application.status != "accepted":
        await check_papers(tenant_id, account=account, keep_suspension=True)


async def application_for(
    session: AsyncSession, *, tenant_id: UUID, engine: EngineName
) -> str | None:
    """The accepted application a number on this platform's account is rented under, as
    recorded. None where its phone company takes none by request; refused where this client's
    is not accepted. A caller about to buy runs `refresh_unaccepted` first."""
    account = papers_account(engine)
    application = await read_application(session, tenant_id=tenant_id, account=account)
    if application is not None and application.status == "accepted" and application.ref:
        return application.ref
    if account not in TAKES_PAPERS:
        return None
    raise application_not_accepted()


async def account_for(session: AsyncSession, *, tenant_id: UUID, engine: EngineName) -> str | None:
    """The client's sub-account its accepted application was filed for, and so the one a
    number rented under it is bought into (D-1126). None for one filed on the account itself."""
    application = await read_application(
        session, tenant_id=tenant_id, account=papers_account(engine)
    )
    if application is None or application.status != "accepted":
        return None
    return application.account_ref


async def put_in_own_name(
    session: AsyncSession, *, tenant_id: UUID, engine: EngineName, e164: str, handle: str | None
) -> None:
    """Put a number our account already holds under this client's accepted application. Nothing
    while it has none, or for a number another carrier holds: the operator's list says the number
    is not in its name."""
    account = papers_account(engine)
    if not _held_by(account, handle):
        return
    application = await read_application(session, tenant_id=tenant_id, account=account)
    if application is None or application.status != "accepted" or application.ref is None:
        return
    desk = number_papers(account)
    if desk is not None:
        with acting_on(engine):
            await desk.link(e164, application.ref, account_ref=application.account_ref)


__all__ = [
    "NOTHING_FILED",
    "SENDABLE",
    "account_for",
    "application_for",
    "check_papers",
    "files_itself",
    "marked_tenant",
    "owner_name",
    "put_in_own_name",
    "record_by_hand",
    "record_refusal",
    "refresh_unaccepted",
    "send_papers",
]
