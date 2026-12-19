"""A client's business documents at the company a phone number is rented from (D-1117).

An Indian number is rented in the name of the business that uses it, and the company renting it
out checks that business first. Each account of ours takes the documents its own way:

* **Plivo**: one request files the application with its files, and its state is read back
  (`own-loop-findings/2026-12-03/plivo/numbers_compliance.md`, "Create a Compliance Application").
  Which files it wants is asked each time (`Requirements`), because its pages disagree: the API
  page lists a registration certificate AND a GST certificate, the guide for our kind of account
  (`https://www.plivo.com/docs/numbers/india-kyc-platform-partners.md`, read 19 Dec 2026) "any
  one" of a GST certificate, a Certificate of Incorporation or a Udyam certificate. So what we
  hold of the list is sent, and Plivo decides.
* **Bolna**'s own numbers: the same by request, always both certificates as PDFs, with the GST
  number and the owner's first and last name (`bolna-findings/snapshots/2026-12-02/pages/docs/
  api-reference/compliance/create.md`). The answer names no application, so it is found in the
  account's list (`BolnaEngine.number_applications`) by the business's GST number alone: that
  "must exactly match" the certificate, while the name is cut to 50 characters and spelt as
  typed. The same match finds one an operator filed in Bolna's console, so a business whose
  application was made there is never asked to file twice.
* **Exotel**, and a phone company behind our own trunk: no request does it. Exotel checks the
  ACCOUNT's own company and keeps its numbers in its own name (`own-loop-findings/2026-12-03/
  exotel/kyc-verification.md`, `ownership-of-landline-exophones.md`). A person does what is
  needed there and records the outcome.

Vendor shapes stay here. Files are read from our encrypted store by the caller, live in memory for
the one request, and are never logged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol
from urllib.parse import quote

from whyb_shared.config import EngineName
from whyb_shared.engine import NumberApplication

from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine.carrier_refusals import plivo_papers_refusal
from apps.api.engine.plivo_subaccounts import subaccount_of
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.reliability.call_claims import callback_address

if TYPE_CHECKING:
    from apps.api.engine.bolna import BolnaEngine

#: Whose desk a client's documents go to. `other` is the phone company behind our own trunk.
PapersAccount = Literal["plivo", "bolna", "exotel", "other"]
#: `none`: never sent. `sending`: handed over, and the answer has not been read yet.
PapersStatus = Literal[
    "none", "sending", "submitted", "accepted", "rejected", "suspended", "expired", "unknown"
]
#: The two certificates a business can prove itself with, and the documents that are each.
CertificateKind = Literal["registration", "gst"]
CERTIFICATES: Final[dict[CertificateKind, frozenset[str]]] = {
    "registration": frozenset({"incorporation", "udyam"}),
    "gst": frozenset({"gst"}),
}

ACCOUNT_NAMES: Final[dict[PapersAccount, str]] = {
    "plivo": "Plivo",
    "bolna": "Bolna",
    "exotel": "Exotel",
    "other": "the phone company behind our trunk",
}

#: The accounts that take documents by request; a person files them with the others.
TAKES_PAPERS: Final[frozenset[PapersAccount]] = frozenset({"plivo", "bolna"})

#: Landline numbers (022, 080, ...): the ones for a business's own service and transactional
#: calls. 140 is for promotional calls and 160 for banks (`numbers_rent-india-numbers.md`,
#: "Rent Numbers After Approval").
PLIVO_NUMBER_TYPE: Final = "local"
#: `company_name`, "Maximum 50 characters" (`compliance/create.md`).
BOLNA_NAME_MAX: Final = 50

_STATUSES: Final[dict[str, PapersStatus]] = {
    "submitted": "submitted",
    "accepted": "accepted",
    "rejected": "rejected",
    "suspended": "suspended",
    "expired": "expired",
}
_NOTE_MAX: Final = 1000


def papers_account(engine: EngineName) -> PapersAccount:
    """Where the documents go for a number on this engine's account, as it is set up now.

    On Bolna it is Bolna itself for every phone company Bolna sells numbers of: its buy names an
    application whichever company the number comes from (`BolnaEngine.provision_number`)."""
    cfg = get_settings()
    if engine == "pipecat":
        return cfg.carrier
    sold_by = cfg.bolna_telephony_provider
    if sold_by == "exotel":
        return "exotel"
    return "other" if sold_by == "trunk" else "bolna"


@dataclass(frozen=True, slots=True)
class Paper:
    """One certificate of the business, decrypted for this request only."""

    #: `gst`, `incorporation` or `udyam`.
    kind: str
    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class BusinessPapers:
    legal_name: str
    owner_name: str
    gstin: str | None
    papers: tuple[Paper, ...]


@dataclass(frozen=True, slots=True)
class WantedPaper:
    """One certificate the account asks for."""

    name: str
    certificate: CertificateKind
    #: Sending without it is refused here; otherwise the account decides.
    must: bool
    #: The documents of ours that are it: `CERTIFICATES[certificate]`, or fewer where the account
    #: asks for one of them by name.
    kinds: frozenset[str]


@dataclass(frozen=True, slots=True)
class PapersState:
    """Where an application stands, in our words."""

    status: PapersStatus
    #: The account's own id for it, which renting a number quotes.
    ref: str | None = None
    #: Why it was turned down, in the account's words. For operators only: it names vendors.
    note: str | None = None


class NumberPapers(Protocol):
    account: PapersAccount
    #: `find` matches the business itself rather than our filing's marker, so it also finds an
    #: application somebody filed at the account by hand.
    matches_business: bool

    async def wanted(self) -> Sequence[WantedPaper]: ...

    # `account_ref` on each: the business's own sub-account at the account (D-1126), which its
    # application is filed for and read from; None for the account itself. An account without
    # sub-accounts ignores it.

    async def find(
        self, business: BusinessPapers, *, marker: str, account_ref: str | None = None
    ) -> PapersState | None:
        """An application of this business already there, so a lost answer is never sent twice."""
        ...

    async def send(
        self,
        business: BusinessPapers,
        *,
        marker: str,
        rejected_ref: str | None,
        account_ref: str | None = None,
    ) -> PapersState:
        """File it, or file it again over one that was rejected."""
        ...

    async def read(self, ref: str, *, account_ref: str | None = None) -> PapersState | None:
        """None when the account holds no such application any more."""
        ...

    async def link(self, e164: str, ref: str, *, account_ref: str | None = None) -> None:
        """Put a number the account already holds under this business's application, moving it
        into the business's sub-account first where it is elsewhere."""
        ...


def application_not_accepted() -> ProblemError:
    """No number is rented in India before the business it is for has been accepted."""
    return ProblemError.business_rule(
        "number_application_not_accepted",
        "The phone company has not accepted this business's documents yet, so a number cannot "
        "be rented for it.",
        remediation="Open New numbers, send its documents and wait until they are accepted.",
    )


def _refused(detail: str, remediation: str) -> ProblemError:
    return ProblemError.business_rule("number_papers_refused", detail, remediation=remediation)


def _not_taken(exc: EngineRejectedError, account: PapersAccount) -> ProblemError:
    """A filing the account turned down at once. Its own sentence is in the log and not here
    (`EngineRejectedError`)."""
    if not exc.request_refused:
        raise exc
    return _refused(
        f"{ACCOUNT_NAMES[account]} did not take the application. Nothing was filed.",
        "Check that the business name is exactly the one on the certificates and that each file "
        "is clear and complete, then send again.",
    )


def _unusable(what: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_bad_response",
        title="The phone company returned an unusable answer",
        detail=what,
        failure_stage="CORE_LOGIC",
    )


def _state(row: dict[str, Any], id_key: str) -> PapersState:
    ref, note = row.get(id_key), row.get("rejection_reason")
    return PapersState(
        status=_STATUSES.get(str(row.get("status") or "").lower(), "unknown"),
        ref=str(ref) if ref else None,
        note=str(note)[:_NOTE_MAX] if note else None,
    )


Request = Callable[..., Awaitable[dict[str, Any]]]
#: Moves a number the main account holds into a sub-account (`PlivoCarrier.move_into`).
Move = Callable[[str, str], Awaitable[None]]


def _plivo_callback(marker: str) -> dict[str, str]:
    """Where Plivo says an application's status changed: "HTTPS only", signed with V3, and with
    no field naming whose it is (plivo.com/docs/numbers/compliance, read 11 Dec 2026), so the
    address names it, by the alias it is filed under. Only on the first filing: a correction
    keeps the application, and the page does not say a PATCH takes the field. Without an HTTPS
    address of ours, or our key, none is given and the quarter-hourly reading alone decides."""
    base = get_settings().webhook_base_url
    if not base.startswith("https://"):
        return {}
    try:
        url = callback_address(base, "plivo", "papers", application=marker)
    except ProblemError:
        return {}
    return {"callback_url": url, "callback_method": "POST"}


def _filed_for(account_ref: str | None) -> dict[str, str]:
    """Get and List take `subaccount`: an Auth ID reads only what was filed for it. Left out for
    one filed on the main account, where an empty value would hide one filed before D-1126."""
    return {"subaccount": account_ref} if account_ref else {}


#: The certificates a Plivo document type can name, each as its name spells it.
_NAMED: Final[dict[str, re.Pattern[str]]] = {
    "gst": re.compile(r"gst|goods and services", re.IGNORECASE),
    "incorporation": re.compile(r"incorporation|\bcin\b|\bcoi\b", re.IGNORECASE),
    "udyam": re.compile(r"udyam|\bmsme\b", re.IGNORECASE),
}
#: A name that says only that the business is registered is met by either of these.
_REGISTERED: Final = re.compile(r"registration|business certificate", re.IGNORECASE)


def _kinds_named(name: str) -> frozenset[str]:
    """Which certificates of ours a document type's name is, or none we collect. A name that
    spells one out ("Udyam Registration Certificate") is that one alone."""
    named = frozenset(kind for kind, spelt in _NAMED.items() if spelt.search(name))
    if not named and _REGISTERED.search(name):
        return CERTIFICATES["registration"]
    return named


class PlivoPapers:
    account: PapersAccount = "plivo"
    matches_business: bool = False

    _PATH: Final = "/PhoneNumber/Compliance/"

    def __init__(self, request: Request, move: Move | None = None) -> None:
        self._request = request
        self._move = move

    async def _types(self) -> list[tuple[dict[str, Any], frozenset[str]]]:
        """The document types it wants a file for, each with the certificates of ours it is."""
        found = await self._request(
            "GET",
            f"{self._PATH}Requirements",
            route="/PhoneNumber/Compliance/Requirements",
            params={
                "country_iso": "IN",
                "number_type": PLIVO_NUMBER_TYPE,
                "user_type": "business",
            },
        )
        types: list[tuple[dict[str, Any], frozenset[str]]] = []
        for row in found.get("document_types") or ():
            if not isinstance(row, dict) or not row.get("document_type_id"):
                continue
            name = str(row.get("name") or "")
            if kinds := _kinds_named(name):
                types.append((row, kinds))
            elif row.get("proof_required"):
                raise _refused(
                    f"Plivo now also asks for something we do not collect: {name}.",
                    "File this one in Plivo's console, then record it here.",
                )
        if not types:
            raise _unusable("Plivo did not say which documents it needs.")
        return types

    async def wanted(self) -> Sequence[WantedPaper]:
        return [
            WantedPaper(
                name=str(row["name"]),
                certificate="gst" if kinds == CERTIFICATES["gst"] else "registration",
                must=False,
                kinds=kinds,
            )
            for row, kinds in await self._types()
        ]

    def _fields(self, row: dict[str, Any], business: BusinessPapers) -> dict[str, str]:
        filled: dict[str, str] = {}
        for field in row.get("required_fields") or ():
            name = str(field.get("field_name") or "")
            if name == "business_name":
                filled[name] = business.legal_name
            elif field.get("required"):
                raise _refused(
                    "Plivo now also asks for something we do not collect: "
                    f"{field.get('friendly_name') or name}.",
                    "File this one in Plivo's console, then record it here.",
                )
        return filled

    async def send(
        self,
        business: BusinessPapers,
        *,
        marker: str,
        rejected_ref: str | None,
        account_ref: str | None = None,
    ) -> PapersState:
        documents: list[dict[str, Any]] = []
        files: dict[str, tuple[str, bytes, str]] = {}
        unsent = list(business.papers)
        # The type that takes the fewest kinds first, so one that takes either certificate does
        # not use up the only one another type can take. Each paper goes once: "Submitting the
        # same file for both document slots will be rejected" (`numbers/compliance.md`).
        for row, kinds in sorted(await self._types(), key=lambda one: len(one[1])):
            paper = next((p for p in unsent if p.kind in kinds), None)
            if paper is None:
                continue
            unsent.remove(paper)
            files[f"documents[{len(documents)}].file"] = (
                paper.filename,
                paper.data,
                paper.content_type,
            )
            documents.append(
                {
                    "document_type_id": row["document_type_id"],
                    "data_fields": self._fields(row, business),
                }
            )
        if not documents:
            raise _refused(
                "We hold none of the certificates Plivo asks for.",
                "Ask the client for one, then send again.",
            )
        end_user: dict[str, Any] = {"name": business.legal_name, "country": "IN"}
        body: dict[str, Any] = {"alias": marker, "end_user": end_user, "documents": documents}
        if rejected_ref is None:
            end_user["type"] = "business"
            body |= {
                "country_iso": "IN",
                "number_type": PLIVO_NUMBER_TYPE,
                **_plivo_callback(marker),
                # Filed for the business's own sub-account with our main credentials
                # (`https://www.plivo.com/docs/numbers/compliance.md`, Create, read 11 Dec 2026).
                **({"subaccount": account_ref} if account_ref else {}),
            }
            method, path, route = "POST", self._PATH, "/PhoneNumber/Compliance/"
        else:
            # Only a rejected one is corrected, with every file again ("Documents are fully
            # replaced"). `subaccount` "cannot be changed. Leave it out", so it is.
            method, path = "PATCH", f"{self._PATH}{quote(rejected_ref, safe='')}"
            route = "/PhoneNumber/Compliance/{id}"
        try:
            answered = await self._request(
                method,
                path,
                route=route,
                data={"data": json.dumps(body)},
                files=files,
                refusal=plivo_papers_refusal,
            )
        except EngineRejectedError as exc:
            raise _not_taken(exc, self.account) from exc
        ref = answered.get("compliance_id") or rejected_ref
        if not ref:
            raise _unusable(
                "Plivo took the application without naming it. Check it, do not resend."
            )
        return PapersState(status="submitted", ref=str(ref))

    async def find(
        self, business: BusinessPapers, *, marker: str, account_ref: str | None = None
    ) -> PapersState | None:
        found = await self._request(
            "GET",
            self._PATH,
            route="/PhoneNumber/Compliance/",
            params={"alias": marker, "limit": 20, **_filed_for(account_ref)},
        )
        for row in found.get("compliances") or ():
            if isinstance(row, dict) and row.get("alias") == marker:
                return _state(row, "compliance_id")
        return None

    async def read(self, ref: str, *, account_ref: str | None = None) -> PapersState | None:
        found = await self._request(
            "GET",
            f"{self._PATH}{quote(ref, safe='')}",
            route="/PhoneNumber/Compliance/{id}",
            params=_filed_for(account_ref),
            absent_is_success=True,
        )
        row = found.get("compliance")
        return _state(row, "compliance_id") if isinstance(row, dict) else None

    async def link(self, e164: str, ref: str, *, account_ref: str | None = None) -> None:
        """An application filed for a sub-account "can be linked only to that subaccount's
        numbers" (compliance.md, Bulk Link), so a number elsewhere is moved in first."""
        if account_ref is not None:
            number = "".join(ch for ch in e164 if ch.isdigit())
            row = await self._request(
                "GET", f"/Number/{number}/", route="/Number/{number}/", absent_is_success=True
            )
            if not row:
                raise _refused(
                    "Plivo does not hold this number, so it cannot be put in the client's name.",
                    "Rent it again or record the number Plivo holds, then try again.",
                )
            if subaccount_of(row) != account_ref:
                if self._move is None:
                    raise _refused(
                        "This number is not in the client's own account at the phone company.",
                        "Move it there in the phone company's console, then try again.",
                    )
                await self._move(e164, account_ref)
        answered = await self._request(
            "POST",
            f"{self._PATH}Link/",
            route="/PhoneNumber/Compliance/Link/",
            json={"numbers": [{"number": e164, "compliance_application_id": ref}]},
        )
        report = answered.get("report") or []
        if not report or report[0].get("status") != "success":
            raise _refused(
                "Plivo did not put this number in the client's name.",
                "Check the number and the client's application in Plivo's console, then try again.",
            )


class BolnaPapers:
    account: PapersAccount = "bolna"
    matches_business: bool = True

    def __init__(self, engine: BolnaEngine) -> None:
        self._engine = engine
        self._request = engine.request

    async def wanted(self) -> Sequence[WantedPaper]:
        return [
            WantedPaper(
                name="Certificate of Incorporation",
                certificate="registration",
                must=True,
                kinds=CERTIFICATES["registration"],
            ),
            WantedPaper(
                name="GST certificate", certificate="gst", must=True, kinds=CERTIFICATES["gst"]
            ),
        ]

    def _checked(self, business: BusinessPapers) -> tuple[str, str, Paper, Paper]:
        first, _, last = " ".join(business.owner_name.split()).partition(" ")
        by_kind = {paper.kind: paper for paper in business.papers}
        # "CIN certificate" only: Bolna's pages name no Udyam certificate.
        company, gst = by_kind.get("incorporation"), by_kind.get("gst")
        if company is None or gst is None or not business.gstin:
            raise _refused(
                "Bolna takes a registered company only: its Certificate of Incorporation, its GST "
                "certificate and its GST number.",
                "Ask the client for what is missing, or get its number from another account.",
            )
        if any(paper.content_type != "application/pdf" for paper in (company, gst)):
            raise _refused(
                "Bolna takes PDF files only, and one of these certificates is a picture.",
                "Ask the client for it as a PDF, then send again.",
            )
        if len(business.legal_name) > BOLNA_NAME_MAX:
            raise _refused(
                f"Bolna takes a business name of at most {BOLNA_NAME_MAX} characters, and this "
                "one is longer.",
                "Ask Bolna's support how to file it, then record it here.",
            )
        if not first or not last:
            raise _refused(
                "Bolna asks for the owner's first and last name, and we hold one word.",
                "File this one in Bolna's console, then record it here.",
            )
        return first, last, company, gst

    async def find(
        self, business: BusinessPapers, *, marker: str, account_ref: str | None = None
    ) -> PapersState | None:
        """The business's own application: an accepted one, else the one in review, else a
        rejection, the newest of each."""
        gstin = _gstin(business.gstin)
        if gstin is None:
            return None
        own = sorted(
            (
                a
                for a in await self._engine.number_applications()
                if _gstin(a.gst_number) == gstin and a.status in _BOLNA_RANK
            ),
            key=lambda a: (
                _BOLNA_RANK[a.status],
                -(a.submitted_at.timestamp() if a.submitted_at else 0),
            ),
        )
        return _bolna_state(own[0]) if own else None

    async def send(
        self,
        business: BusinessPapers,
        *,
        marker: str,
        rejected_ref: str | None,
        account_ref: str | None = None,
    ) -> PapersState:
        first, last, company, gst = self._checked(business)
        if rejected_ref is not None:
            # "Application already exists. Please delete the previous application and submit
            # again." (`compliance/create.md`, 400)
            await self._request(
                "DELETE",
                f"/compliance/{quote(rejected_ref, safe='')}",
                route="/compliance/{id}",
                absent_is_success=True,
            )
        try:
            await self._request(
                "POST",
                "/compliance/create",
                route="/compliance/create",
                data={
                    "first_name": first,
                    "last_name": last,
                    "company_name": business.legal_name,
                    "gst_number": business.gstin,
                },
                files={
                    "cin_file": (company.filename, company.data, company.content_type),
                    "gst_file": (gst.filename, gst.data, gst.content_type),
                },
            )
        except EngineRejectedError as exc:
            raise _not_taken(exc, self.account) from exc
        return await self.find(business, marker=marker) or PapersState(status="submitted")

    async def read(self, ref: str, *, account_ref: str | None = None) -> PapersState | None:
        found = next((a for a in await self._engine.number_applications() if a.ref == ref), None)
        return _bolna_state(found) if found is not None else None

    async def link(self, e164: str, ref: str, *, account_ref: str | None = None) -> None:
        """Bolna documents no way to move a number it already rented to another application."""


#: Which of a business's applications speaks for it.
_BOLNA_RANK: Final[dict[str, int]] = {"accepted": 0, "submitted": 1, "rejected": 2}


def _gstin(value: str | None) -> str | None:
    cleaned = "".join((value or "").split()).upper()
    return cleaned or None


def _bolna_state(found: NumberApplication) -> PapersState:
    note = found.rejection_reason if found.status == "rejected" else None
    return PapersState(status=found.status, ref=found.ref, note=note[:_NOTE_MAX] if note else None)


_INSTALLED: dict[PapersAccount, NumberPapers] = {}


def number_papers(account: PapersAccount) -> NumberPapers | None:
    """The desk that takes documents by request; None where a person files them."""
    if account in _INSTALLED:
        return _INSTALLED[account]
    if account == "plivo":
        from apps.api.engine.carriers import PlivoCarrier, carrier

        plivo = carrier("plivo")
        assert isinstance(plivo, PlivoCarrier)
        return PlivoPapers(plivo.request, plivo.move_into)
    if account == "bolna":
        from apps.api.engine import engine_named
        from apps.api.engine.bolna import BolnaEngine

        bolna = engine_named("bolna")
        assert isinstance(bolna, BolnaEngine)
        return BolnaPapers(bolna)
    return None


def install_number_papers(desk: NumberPapers | None) -> None:
    """Test seam: a desk over a stand-in, or none."""
    _INSTALLED.clear()
    if desk is not None:
        _INSTALLED[desk.account] = desk


__all__ = [
    "ACCOUNT_NAMES",
    "CERTIFICATES",
    "PLIVO_NUMBER_TYPE",
    "TAKES_PAPERS",
    "BolnaPapers",
    "BusinessPapers",
    "CertificateKind",
    "NumberPapers",
    "Paper",
    "PapersAccount",
    "PapersState",
    "PapersStatus",
    "PlivoPapers",
    "WantedPaper",
    "application_not_accepted",
    "install_number_papers",
    "number_papers",
    "papers_account",
]
