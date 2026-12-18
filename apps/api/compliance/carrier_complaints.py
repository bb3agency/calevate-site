"""Complaints a phone company forwards about calls from a client's number (TRAI's UCC process).

Under TRAI's TCCCPR a person who received a commercial call they did not agree to complains to
their own telecom provider; it reaches the carrier renting the calling number, which forwards it
to us (`engine/carrier_complaints`). The carrier's rules (plivo.com/docs/voice/concepts/
ucc-management.md, read 18 Dec 2026; until at least August 2026 the same page said five business
days and a 15-day block):

* proof the person opted in (the business's logo, the opt-in date, the complainant's number) is
  due by the end of the SEVENTH CALENDAR DAY after Plivo records the complaint;
* the complainant is taken off calling IMMEDIATELY, whatever becomes of the proof;
* one complaint with no accepted proof by then suspends the business's compliance ID on day 8,
  stopping outbound calls from every number under it; one still overdue 15 days after that gets
  it REVOKED on day 24 and reported to TRAI, for good: the business cannot pass KYC again.

So what this module does with a complaint, every time it is told of one: find the business whose
number made the call, keep the complaint on that business's account, put the complainant on its
do-not-call list in the same transaction (hard rule 5: the gate reads the list live on every
dial), and say who must hear of it. The proof itself is a document only a person can make from
what the business holds; we hand the operator the consent we recorded and send the file they
upload, and never write one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.calling_window import IST

from apps.api.compliance import dnc
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import (
    dialled_number_session,
    tenant_session,
    untenanted_session,
    voice_call_session,
)
from apps.api.engine.carrier_complaints import (
    AWAITING_PROOF,
    PROOF_MAX_BYTES,
    PROOF_TYPES,
    CarrierComplaint,
    carrier_complaints,
)
from apps.api.notifications.preferences import post_bell

log = get_logger(__name__)

CARRIER: Final = "plivo"
#: "Submit opt-in proof within 7 days", calendar days from the day Plivo records the complaint
#: (ucc-management.md, "UCC Complaint Timeline", read 18 Dec 2026).
PROOF_DAYS: Final = 7
#: Different complainants in a rolling ten days: TRAI regulation 25(4)(f)(i) as Plivo's page
#: quoted it until at least July 2026 (five suspend at once). The 18 Dec 2026 page no longer
#: states it and the regulation itself is not read here, so it is REPORTED and only pages.
COMPLAINANT_WINDOW_DAYS: Final = 10
#: "Consent acquired more than 6 months before the complaint date will not be accepted": Plivo's
#: page until at least July 2026. The 18 Dec 2026 pages ask only for the opt-in date, so a grant
#: inside it is marked as the safer proof, not as the only one Plivo takes.
OPT_IN_VALID_DAYS: Final = 183
#: Why the complainant is on the do-not-call list: an instruction from the telecom side naming
#: the number, which the business cannot lift (`dnc.SOURCES`, `dnc.GLOBAL_SOURCES`).
DNC_SOURCE: Final = "regulator"
#: The bell kind the business owner hears it on (`notifications/preferences.KINDS`).
BELL_KIND: Final = "complaints"
#: Where the business sees its complaints: the do-not-call screen, which already lists the number.
CLIENT_HREF: Final = "/do-not-call"
MAX_LIST: Final = 500
#: Consent statements shown for one complainant, newest first.
CONSENT_SHOWN: Final = 100


def proof_due_at(registered_at: datetime) -> datetime:
    """When the proof window closes, counted conservatively.

    Plivo's day 0 is the day it records the complaint and proof must be accepted by the end of
    day 7. The page names no clock, so the window is taken to close as day 7 BEGINS in IST, which
    starts before UTC's: a day early on any reading of it, and a day for the review to land.
    """
    day = registered_at.astimezone(IST).date() + timedelta(days=PROOF_DAYS)
    return datetime.combine(day, time(0, 0), IST).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Owner:
    tenant_id: UUID
    #: Our call, when the carrier named one our own loop placed.
    call_id: UUID | None


async def owner_of(complaint: CarrierComplaint) -> Owner | None:
    """The business whose call it was: the one the complaint is already filed under, else the
    call itself when the carrier matched one of our loop's, else whoever holds the number now.
    A number given back since has no owner we can name, and the caller of this says so to the
    operator.

    The complaint's own row first, because the carrier tells us of one again for a month (each
    change, and the daily sweep) and the number may have been given back or rented to another
    business meanwhile."""
    async with untenanted_session() as session:
        filed = (
            await session.execute(
                text(
                    "SELECT tenant_id, call_id FROM carrier_complaints "
                    "WHERE carrier = :carrier AND reference_id = :ref"
                ),
                {"carrier": CARRIER, "ref": complaint.reference_id},
            )
        ).first()
    if filed is not None:
        return Owner(
            tenant_id=UUID(str(filed[0])),
            call_id=None if filed[1] is None else UUID(str(filed[1])),
        )
    if complaint.carrier_call_id:
        async with voice_call_session(complaint.carrier_call_id) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT tenant_id, id FROM voice_calls "
                        "WHERE carrier_call_id = :key AND carrier = :carrier"
                    ),
                    {"key": complaint.carrier_call_id, "carrier": CARRIER},
                )
            ).first()
        if row is not None:
            return Owner(tenant_id=UUID(str(row[0])), call_id=UUID(str(row[1])))
    async with dialled_number_session(complaint.from_e164) as session:
        tenant = await session.scalar(
            text("SELECT tenant_id FROM phone_numbers WHERE e164 = :e AND released_at IS NULL"),
            {"e": complaint.from_e164},
        )
    return None if tenant is None else Owner(tenant_id=UUID(str(tenant)), call_id=None)


@dataclass(frozen=True, slots=True)
class Recorded:
    complaint_id: UUID
    tenant_id: UUID
    status: str
    #: The first we heard of it.
    fresh: bool
    #: Its state moved (a fresh one counts).
    changed: bool


_UPSERT: Final = text(
    "INSERT INTO carrier_complaints (id, tenant_id, carrier, reference_id, status, from_e164, "
    "to_e164, call_id, carrier_call_id, call_date, category, rejection_reason, registered_at, "
    "changed_at, proof_due_at, created_at, updated_at) VALUES (:id, :tid, :carrier, :ref, "
    ":status, :from_e164, :to_e164, :call_id, :carrier_call_id, :call_date, :category, "
    ":rejection, :registered, :changed, :due, now(), now()) "
    "ON CONFLICT (carrier, reference_id) DO UPDATE SET status = EXCLUDED.status, "
    "rejection_reason = EXCLUDED.rejection_reason, changed_at = EXCLUDED.changed_at, "
    "call_id = coalesce(carrier_complaints.call_id, EXCLUDED.call_id), updated_at = now() "
    # Deliveries are unordered: only a later state replaces the one held.
    "WHERE EXCLUDED.changed_at IS NOT NULL AND (carrier_complaints.changed_at IS NULL "
    "OR EXCLUDED.changed_at > carrier_complaints.changed_at) "
    "RETURNING id, status, (xmax = 0) AS inserted"
)


async def record_complaint(complaint: CarrierComplaint) -> Recorded | None:
    """Keep the complaint and stop calls to the complainant. None when no business of ours
    holds the number: the complainant is then suppressed for every business and the operator
    is paged, since nobody else will answer it."""
    owner = await owner_of(complaint)
    if owner is None:
        async with untenanted_session() as session:
            await dnc.add_global_numbers(
                session, raw_numbers=[complaint.to_e164], source=DNC_SOURCE
            )
        alert(
            "CORE_LOGIC",
            "ucc_complaint_unowned",
            detail=f"complaint {complaint.reference_id} is about a number no business of ours "
            "holds; the person is now on the platform-wide do-not-call list",
            episode=f"ucc_complaint_unowned:{complaint.reference_id}",
        )
        return None
    registered = complaint.registered_at or complaint.changed_at or datetime.now(UTC)
    async with tenant_session(owner.tenant_id) as session:
        row = (
            await session.execute(
                _UPSERT,
                {
                    "id": uuid7(),
                    "tid": owner.tenant_id,
                    "carrier": CARRIER,
                    "ref": complaint.reference_id,
                    "status": complaint.status,
                    "from_e164": complaint.from_e164,
                    "to_e164": complaint.to_e164,
                    "call_id": owner.call_id,
                    "carrier_call_id": complaint.carrier_call_id,
                    "call_date": complaint.call_date,
                    "category": complaint.category,
                    "rejection": complaint.rejection_reason,
                    "registered": registered,
                    "changed": complaint.changed_at,
                    "due": proof_due_at(registered),
                },
            )
        ).first()
        # Every time, whatever the state: a repeat is a no-op, and a suppression the business
        # lifted by mistake is put back.
        await dnc.add_numbers(
            session, tenant_id=owner.tenant_id, raw_numbers=[complaint.to_e164], source=DNC_SOURCE
        )
        if row is None:
            held = await session.execute(
                text(
                    "SELECT id, status FROM carrier_complaints "
                    "WHERE carrier = :carrier AND reference_id = :ref"
                ),
                {"carrier": CARRIER, "ref": complaint.reference_id},
            )
            found = held.one()
            recorded = Recorded(
                complaint_id=UUID(str(found[0])),
                tenant_id=owner.tenant_id,
                status=str(found[1]),
                fresh=False,
                changed=False,
            )
        else:
            recorded = Recorded(
                complaint_id=UUID(str(row[0])),
                tenant_id=owner.tenant_id,
                status=str(row[1]),
                fresh=bool(row[2]),
                changed=True,
            )
        if recorded.changed:
            await _tell_the_bell(session, recorded, complaint.reference_id)
        if recorded.fresh:
            await _count_complainants(session, owner.tenant_id)
    log.info(
        "carrier_complaint_recorded",
        extra={
            "tenant_id": str(owner.tenant_id),
            "complaint_id": str(recorded.complaint_id),
            "status": recorded.status,
            "fresh": recorded.fresh,
        },
    )
    _page(recorded, complaint.reference_id)
    return recorded


def _page(recorded: Recorded, reference_id: str) -> None:
    if recorded.fresh and recorded.status in AWAITING_PROOF:
        alert(
            "CORE_LOGIC",
            "ucc_complaint_received",
            detail=f"complaint {reference_id}: proof of the person's opt-in is due within seven "
            "days; the person is on the business's do-not-call list",
            episode=f"ucc_complaint_received:{reference_id}",
            tenant_id=str(recorded.tenant_id),
        )
    elif recorded.changed and recorded.status == "rejected":
        alert(
            "CORE_LOGIC",
            "ucc_proof_rejected",
            detail=f"complaint {reference_id}: the proof sent was turned down; send another "
            "inside the same window",
            episode=f"ucc_proof_rejected:{reference_id}",
            tenant_id=str(recorded.tenant_id),
        )


#: What the owner reads, per state. No provider is named (D-679).
_BELL: Final[dict[str, tuple[str, str]]] = {
    "open": (
        "Someone complained about a call",
        "We stopped calling them. Our team will ask you for proof they agreed.",
    ),
    "rejected": (
        "Your proof for a complaint was not accepted",
        "Our team will ask you for a better record.",
    ),
    "accepted": ("A complaint was closed", "Your proof was accepted."),
}


async def _tell_the_bell(session: AsyncSession, recorded: Recorded, reference_id: str) -> None:
    said = _BELL.get(recorded.status)
    if said is None:
        return
    await post_bell(
        session,
        tenant_id=recorded.tenant_id,
        kind=BELL_KIND,
        dedupe_key=f"complaint:{reference_id}:{recorded.status}",
        title=said[0],
        detail=said[1],
        href=CLIENT_HREF,
    )


async def _count_complainants(session: AsyncSession, tenant_id: UUID) -> None:
    people = int(
        await session.scalar(
            text(
                "SELECT count(DISTINCT to_e164) FROM carrier_complaints "
                "WHERE registered_at > now() - make_interval(days => :days)"
            ),
            {"days": COMPLAINANT_WINDOW_DAYS},
        )
        or 0
    )
    if people >= get_settings().ucc_complainants_alarm:
        alert(
            "CORE_LOGIC",
            "ucc_complaints_piling_up",
            detail=f"{people} different people complained about one business in "
            f"{COMPLAINANT_WINDOW_DAYS} days; under TRAI's rules many complaints can suspend "
            "its calling",
            episode=f"ucc_complaints_piling_up:{tenant_id}",
            tenant_id=str(tenant_id),
        )


# --- what the screens read ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ComplaintView:
    id: UUID
    tenant_id: UUID
    reference_id: str
    status: str
    from_e164: str
    to_e164: str
    call_id: UUID | None
    call_date: date | None
    category: str | None
    rejection_reason: str | None
    registered_at: datetime
    proof_due_at: datetime
    proof_sent_at: datetime | None


_COLUMNS: Final = (
    "id, tenant_id, reference_id, status, from_e164, to_e164, call_id, call_date, category, "
    "rejection_reason, registered_at, proof_due_at, proof_sent_at"
)
#: Proof still owed first, soonest deadline first; then the rest, newest first.
_ORDER: Final = (
    "ORDER BY (status IN ('open', 'rejected')) DESC, "
    "CASE WHEN status IN ('open', 'rejected') THEN proof_due_at END, registered_at DESC"
)


def _view(r: Row[Any]) -> ComplaintView:
    return ComplaintView(
        id=UUID(str(r[0])),
        tenant_id=UUID(str(r[1])),
        reference_id=str(r[2]),
        status=str(r[3]),
        from_e164=str(r[4]),
        to_e164=str(r[5]),
        call_id=None if r[6] is None else UUID(str(r[6])),
        call_date=r[7],
        category=r[8],
        rejection_reason=r[9],
        registered_at=r[10],
        proof_due_at=r[11],
        proof_sent_at=r[12],
    )


async def every_complaint(*, limit: int = MAX_LIST) -> list[ComplaintView]:
    """Every client's complaints, for the operator. Untenanted, through the ops-read policy."""
    async with untenanted_session() as session:
        rows = await session.execute(
            text(f"SELECT {_COLUMNS} FROM carrier_complaints {_ORDER} LIMIT :lim"),
            {"lim": limit},
        )
        return [_view(r) for r in rows]


async def own_complaints(session: AsyncSession, *, limit: int = MAX_LIST) -> list[ComplaintView]:
    """One business's complaints, read in its own session."""
    rows = await session.execute(
        text(f"SELECT {_COLUMNS} FROM carrier_complaints {_ORDER} LIMIT :lim"), {"lim": limit}
    )
    return [_view(r) for r in rows]


async def complaint_owner(complaint_id: UUID) -> UUID | None:
    async with untenanted_session() as session:
        tenant = await session.scalar(
            text("SELECT tenant_id FROM carrier_complaints WHERE id = :id"), {"id": complaint_id}
        )
    return None if tenant is None else UUID(str(tenant))


async def one_complaint(session: AsyncSession, complaint_id: UUID) -> ComplaintView:
    """One complaint whose owner the caller already resolved (`complaint_owner`)."""
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM carrier_complaints WHERE id = :id"), {"id": complaint_id}
        )
    ).one()
    return _view(row)


@dataclass(frozen=True, slots=True)
class ConsentEvidence:
    """One `consent_ledger` statement about the complainant's number at this business: what
    a person making the proof works from."""

    purpose: str
    status: str
    source: str | None
    captured_at: datetime
    expires_at: datetime | None
    call_id: UUID | None
    #: A grant made in the six months before the complaint, the only kind the carrier accepts.
    in_window: bool


async def consent_evidence(
    session: AsyncSession, complaint: ComplaintView
) -> list[ConsentEvidence]:
    rows = await session.execute(
        text(
            "SELECT purpose, status, consent_source, captured_at, expires_at, call_id "
            "FROM consent_ledger WHERE phone_e164 = :phone ORDER BY captured_at DESC LIMIT :lim"
        ),
        {"phone": complaint.to_e164, "lim": CONSENT_SHOWN},
    )
    earliest = complaint.registered_at - timedelta(days=OPT_IN_VALID_DAYS)
    return [
        ConsentEvidence(
            purpose=str(r[0]),
            status=str(r[1]),
            source=r[2],
            captured_at=r[3],
            expires_at=r[4],
            call_id=None if r[5] is None else UUID(str(r[5])),
            in_window=str(r[1]) == "granted" and earliest <= r[3] <= complaint.registered_at,
        )
        for r in rows
    ]


# --- the proof -----------------------------------------------------------------------------------

#: The first bytes of each type the carrier takes: the declared type is the browser's word only.
_MAGIC: Final[dict[str, tuple[bytes, ...]]] = {
    "application/pdf": (b"%PDF-",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
}


def check_proof_file(content: bytes, content_type: str | None) -> str:
    """The file's type when the carrier will take it, else a refusal saying what will do."""
    kind = (content_type or "").split(";")[0].strip().lower()
    if (
        kind not in PROOF_TYPES
        or len(content) > PROOF_MAX_BYTES
        or not content.startswith(_MAGIC[kind])
    ):
        raise ProblemError.business_rule(
            "complaint_proof_invalid",
            "Proof must be a PDF, PNG or JPEG of at most 10 MB.",
            remediation="Convert or shrink the file and try again.",
        )
    return kind


async def send_proof(
    complaint: ComplaintView, *, file_name: str, content: bytes, content_type: str
) -> None:
    """Send the operator's file to the carrier. No transaction is held across the upload; the
    caller notes it after (`note_proof_sent`), and the carrier's own callback says so too."""
    if complaint.status not in AWAITING_PROOF:
        raise ProblemError.business_rule(
            "complaint_proof_not_owed",
            "This complaint is not waiting for proof.",
            remediation="Proof can be sent while a complaint is open or its proof was refused.",
        )
    await carrier_complaints().send_proof(
        complaint.reference_id, file_name=file_name, content=content, content_type=content_type
    )


async def note_proof_sent(
    session: AsyncSession, complaint_id: UUID, *, sent_by: UUID | None
) -> ComplaintView:
    await session.execute(
        text(
            "UPDATE carrier_complaints SET status = 'proof_submitted', proof_sent_at = now(), "
            "proof_sent_by = :by, rejection_reason = NULL, updated_at = now() "
            # The carrier's verdict may have landed while the file was going up.
            "WHERE id = :id AND status IN ('open', 'rejected')"
        ),
        {"id": complaint_id, "by": sent_by},
    )
    return await one_complaint(session, complaint_id)


__all__ = [
    "BELL_KIND",
    "CARRIER",
    "CLIENT_HREF",
    "COMPLAINANT_WINDOW_DAYS",
    "CONSENT_SHOWN",
    "MAX_LIST",
    "ComplaintView",
    "ConsentEvidence",
    "Owner",
    "Recorded",
    "check_proof_file",
    "complaint_owner",
    "consent_evidence",
    "every_complaint",
    "note_proof_sent",
    "one_complaint",
    "own_complaints",
    "owner_of",
    "proof_due_at",
    "record_complaint",
    "send_proof",
]
