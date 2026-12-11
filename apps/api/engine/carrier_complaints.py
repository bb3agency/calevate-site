"""Complaints the phone company forwards about calls from our numbers (TRAI's UCC process).

Under TRAI's TCCCPR a person who gets a commercial call they did not agree to can complain to
their own telecom provider; the complaint reaches the carrier that rents the calling number,
and the carrier forwards it to us. This module is the only place that knows the carrier's shape
of one: everything else reads `CarrierComplaint`.

VERIFIED-VENDOR-DOCS, read 11 Dec 2026: plivo.com/docs/numbers/ucc.md (the API, the callback
and its parameters) and plivo.com/docs/voice/concepts/ucc-management.md (the five-business-day
proof window, the escalation, "remove the complainant immediately").
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final, Literal
from urllib.parse import quote

from apps.api.core.errors import ProblemError
from apps.api.reliability.call_claims import plus

#: Our words for where a complaint stands. `open`: no proof is with the carrier; `rejected`:
#: the proof sent was turned down and another may be sent inside the same window.
ComplaintStatus = Literal["open", "proof_submitted", "accepted", "rejected"]
COMPLAINT_STATUSES: Final[tuple[ComplaintStatus, ...]] = (
    "open",
    "proof_submitted",
    "accepted",
    "rejected",
)
#: Where proof is still owed.
AWAITING_PROOF: Final[frozenset[ComplaintStatus]] = frozenset({"open", "rejected"})

#: The callback's `Status` and the object's `status`, each to ours (ucc.md, "Callbacks" and
#: "The UCC Complaint Object").
_CALLBACK_STATUS: Final[dict[str, ComplaintStatus]] = {
    "created": "open",
    "proof_submitted": "proof_submitted",
    "rejected": "rejected",
    "accepted": "accepted",
}
_OBJECT_STATUS: Final[dict[str, ComplaintStatus]] = {
    "pending": "open",
    "in_review": "proof_submitted",
    "rejected": "rejected",
    "accepted": "accepted",
}

#: The proof file Plivo takes: "PDF, PNG, and JPEG, validated by content type. Maximum size:
#: 10 MB" (ucc.md, "Submit Opt-In Proof", read 11 Dec 2026).
PROOF_TYPES: Final[frozenset[str]] = frozenset({"application/pdf", "image/png", "image/jpeg"})
PROOF_MAX_BYTES: Final = 10 * 1024 * 1024
#: "Number of results per page, from 1 to 20" (ucc.md, "List UCC Complaints").
_PAGE: Final = 20
_TEXT_MAX: Final = 500


@dataclass(frozen=True, slots=True)
class CarrierComplaint:
    reference_id: str
    status: ComplaintStatus
    #: Our number that made the call, and the complainant's.
    from_e164: str
    to_e164: str
    #: The day of the call the complaint is about.
    call_date: date | None
    category: str | None
    carrier_call_id: str | None
    rejection_reason: str | None
    #: When the carrier registered the complaint: the proof window counts from it.
    registered_at: datetime | None
    #: When this state was reached; deliveries are unordered, so a later one wins.
    changed_at: datetime | None


def _text(value: object) -> str | None:
    stated = str(value or "").strip()
    return stated[:_TEXT_MAX] if stated else None


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return None


def _instant(value: object) -> datetime | None:
    """The callback writes `2026-07-15 14:03:27.320 +0000 UTC`, the object ISO 8601 UTC."""
    stated = str(value or "").strip().removesuffix(" UTC")
    if not stated:
        return None
    for shape in ("%Y-%m-%d %H:%M:%S.%f %z", "%Y-%m-%d %H:%M:%S %z"):
        try:
            return datetime.strptime(stated, shape).astimezone(UTC)
        except ValueError:
            continue
    try:
        found = datetime.fromisoformat(stated)
    except ValueError:
        return None
    return (found if found.tzinfo else found.replace(tzinfo=UTC)).astimezone(UTC)


def _complaint(
    *,
    ref: object,
    status: ComplaintStatus | None,
    from_number: object,
    to_number: object,
    call_date: object,
    category: object,
    call_id: object,
    rejection: object,
    registered: object,
    changed: object,
) -> CarrierComplaint | None:
    reference_id = _text(ref)
    from_e164, to_e164 = plus(from_number), plus(to_number)
    if not reference_id or status is None or not from_e164 or not to_e164:
        return None
    return CarrierComplaint(
        reference_id=reference_id,
        status=status,
        from_e164=from_e164,
        to_e164=to_e164,
        call_date=_day(call_date),
        category=_text(category),
        carrier_call_id=_text(call_id),
        rejection_reason=_text(rejection) if status == "rejected" else None,
        registered_at=_instant(registered),
        changed_at=_instant(changed),
    )


def read_complaint_callback(fields: Mapping[str, Any]) -> CarrierComplaint | None:
    """A UCC callback's form fields, or None for one that is not a usable complaint."""
    if str(fields.get("Endpoint") or "").strip().lower() != "ucc":
        return None
    return _complaint(
        ref=fields.get("UCCReferenceID"),
        status=_CALLBACK_STATUS.get(str(fields.get("Status") or "").strip().lower()),
        from_number=fields.get("FromNumber"),
        to_number=fields.get("ToNumber"),
        call_date=fields.get("InitiationDate"),
        category=fields.get("ComplaintCategory"),
        call_id=fields.get("CallUUID"),
        rejection=fields.get("RejectionReason"),
        registered=fields.get("ResourceCreationTime"),
        changed=fields.get("ResourceUpdatedTime"),
    )


def _from_object(row: Mapping[str, Any]) -> CarrierComplaint | None:
    return _complaint(
        ref=row.get("reference_id"),
        status=_OBJECT_STATUS.get(str(row.get("status") or "").strip().lower()),
        from_number=row.get("from_number"),
        to_number=row.get("to_number"),
        call_date=row.get("initiation_date"),
        category=row.get("complaint_category"),
        call_id=row.get("call_uuid"),
        rejection=row.get("rejection_reason"),
        registered=row.get("created_at"),
        changed=row.get("updated_at"),
    )


Request = Callable[..., Awaitable[dict[str, Any]]]


#: Another account's sub-accounts, as ours: `PlivoCarrier.acting_as` for each switched-on one.
Accounts = Callable[[], Awaitable[list[Request]]]


class PlivoComplaints:
    """A complaint is "registered against your account" and one of "another account" answers
    404 (ucc.md). A complaint about a call from a client's number may be its sub-account's
    (D-1126), and the page says nothing of sub-accounts, so each client sub-account is read as
    itself too, a complaint is taken once, and one our account does not hold is looked for in
    each sub-account."""

    carrier: Final = "plivo"
    _PATH: Final = "/Ucc/"

    def __init__(self, request: Request, subaccounts: Accounts | None = None) -> None:
        self._request = request
        self._subaccounts = subaccounts

    async def _others(self) -> list[PlivoComplaints]:
        if self._subaccounts is None:
            return []
        return [PlivoComplaints(request) for request in await self._subaccounts()]

    async def listing(self, *, since: datetime, most: int) -> tuple[list[CarrierComplaint], bool]:
        """Every complaint registered since `since` on our account and each client sub-account,
        up to `most` from each; and whether more were left unread anywhere."""
        found, cut = await self._listing(since=since, most=most)
        by_ref = {c.reference_id: c for c in found}
        for other in await self._others():
            more, more_cut = await other._listing(since=since, most=most)
            cut = cut or more_cut
            by_ref.update({c.reference_id: c for c in more})
        return list(by_ref.values()), cut

    async def _listing(self, *, since: datetime, most: int) -> tuple[list[CarrierComplaint], bool]:
        """Every complaint registered since `since`, newest first, up to `most`; and whether
        more were left unread. A row we cannot read is skipped, not guessed at."""
        found: list[CarrierComplaint] = []
        offset = 0
        while offset < most:
            page = await self._request(
                "GET",
                self._PATH,
                route="/Ucc/",
                params={
                    # "`YYYY-MM-DD HH:MM[:ss[.uuuuuu]]` format", in UTC like every Plivo time.
                    "created_at__gte": since.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
                    "limit": _PAGE,
                    "offset": offset,
                },
            )
            rows = [r for r in page.get("objects") or () if isinstance(r, dict)]
            found.extend(c for r in rows if (c := _from_object(r)) is not None)
            offset += len(rows)
            total = (page.get("meta") or {}).get("total_count")
            if not rows or not isinstance(total, int) or offset >= total:
                return found, False
        return found, True

    async def one(self, reference_id: str) -> CarrierComplaint | None:
        for desk in (self, *await self._others()):
            row = await desk._request(
                "GET",
                f"{self._PATH}{quote(reference_id, safe='')}/",
                route="/Ucc/{reference_id}/",
                absent_is_success=True,
            )
            if (found := _from_object(row)) is not None:
                return found
        return None

    async def send_proof(
        self, reference_id: str, *, file_name: str, content: bytes, content_type: str
    ) -> None:
        """Upload the proof. The carrier checks only its type and size; the review that
        follows decides whether it is enough ("A successful upload is not an accepted
        proof", ucc.md). Sent from the account that holds the complaint."""
        holder: PlivoComplaints = self
        for desk in (self, *await self._others()):
            row = await desk._request(
                "GET",
                f"{self._PATH}{quote(reference_id, safe='')}/",
                route="/Ucc/{reference_id}/",
                absent_is_success=True,
            )
            if _from_object(row) is not None:
                holder = desk
                break
        await holder._request(
            "POST",
            f"{self._PATH}{quote(reference_id, safe='')}/",
            route="/Ucc/{reference_id}/",
            files={"file": (file_name, content, content_type)},
        )


ComplaintsDesk = PlivoComplaints
_INSTALLED: list[ComplaintsDesk | None] = []


def carrier_complaints() -> ComplaintsDesk:
    """The complaints desk of our carrier account, or a refusal when it is not set up."""
    if _INSTALLED:
        desk = _INSTALLED[0]
        if desk is None:
            raise _no_desk()
        return desk
    from apps.api.engine.carriers import PlivoCarrier, carrier

    plivo = carrier("plivo")
    assert isinstance(plivo, PlivoCarrier)
    if not plivo.ready():
        raise _no_desk()

    async def subaccounts() -> list[Request]:
        accounts, _unread = await plivo.every_account()
        return [account.request for account in accounts if account is not plivo]

    return PlivoComplaints(plivo.request, subaccounts)


def _no_desk() -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="carrier_not_configured",
        title="The phone company account is not connected",
        detail="Complaints cannot be read or answered until the carrier's keys are saved.",
        remediation="Save the carrier's account keys in the console, then try again.",
    )


def install_carrier_complaints(desk: ComplaintsDesk | None, *, installed: bool = True) -> None:
    """Test seam: a desk over a stand-in, a missing one (`None`), or back to the real one."""
    _INSTALLED.clear()
    if installed:
        _INSTALLED.append(desk)


__all__ = [
    "AWAITING_PROOF",
    "COMPLAINT_STATUSES",
    "PROOF_MAX_BYTES",
    "PROOF_TYPES",
    "CarrierComplaint",
    "ComplaintStatus",
    "ComplaintsDesk",
    "PlivoComplaints",
    "carrier_complaints",
    "install_carrier_complaints",
    "read_complaint_callback",
]
