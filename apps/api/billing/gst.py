"""Indian GST: the statutory facts a tax invoice needs, and nothing else (SLICE AL).

This module holds the parts of GST law that are FIXED — the state-code table, which
Union Territories levy UTGST rather than SGST, the shape of a GSTIN, and the rule that
turns "where is the recipient" into "CGST+SGST or IGST". None of it is a WHYB Voice
decision. What IS a WHYB Voice decision — our legal entity, its GSTIN, its registered
address, the SAC our supply is classified under — is CONFIG, resolved here from
`Settings` and never hardcoded. The legal person is settled — a sole proprietor trading
as WHYB Voice (`docs/legal/LEGAL-OPS-PLAYBOOK.md:16`, `:80-96`) — and it is NOT registered
for GST because its turnover is below the registration threshold (D-659), so there is no
GSTIN to print, and a placeholder GSTIN on a document an accountant files is worse than no
document. Absent `GST_SUPPLIER_*` settings are therefore the NORMAL state, not a fault:
the client is told `GST_STATUS_SENTENCE` and nothing else, and only the operator's copy
of the statement names the settings a registration would need.

## The sources this module is built on

Read first-hand at taxinformation.cbic.gov.in (CBIC's consolidated CGST Act and Rules, with
amendment footnotes) on 18 Dec 2026:

- **s.31 CGST Act** — a REGISTERED person issues a tax invoice (s.31(1)-(2)); a registered
  person supplying exempt goods/services or paying composition tax under s.10 issues a
  BILL OF SUPPLY instead (s.31(3)(c)). Nothing in s.31 prescribes a document for a person
  who is not registered.
  (`.../acts/2017_CGST_act/active/chapter7/section31_v1.00.html`)
- **s.32 CGST Act** — "A person who is not a registered person shall not collect" any
  amount by way of tax. (`.../chapter7/section32_v1.00.html`)
- **Rule 46, CGST Rules 2017** — the particulars of a tax invoice: supplier name, address
  and GSTIN (a); the serial number (b); date of issue (c); recipient name, address and
  GSTIN if registered (d); recipient name and address for an unregistered recipient when the
  taxable value is fifty thousand rupees or more (e); HSN/SAC (g); description (h); taxable
  value (k); rate and amount of tax as central, State, integrated or Union territory tax
  (l)-(m); place of supply with the name of the State on an inter-State supply (n);
  reverse charge (p); signature (q), which a proviso (Notification 74/2018-CT) waives for
  an electronic invoice. (`.../rules/cgst_rules/active/chapter6/rule46_v1.00.html`)
- **Rule 49** — the bill of supply "referred to in clause (c) of sub-section (3) of section
  31", i.e. the registered exempt/composition supplier's document. It is NOT a document for
  an unregistered supplier, which is why an unregistered WHYB Voice issues a plain invoice
  that charges no tax (`invoice.py`). (`.../chapter6/rule49_v1.00.html`)
- **Rule 46(b) and Rule 49(b)** — "a consecutive serial number not exceeding sixteen
  characters", letters, digits, '-' and '/', "unique for a financial year"
  (`invoice_series.py`).

Read secondarily and NOT re-verified here: the IGST Act s.12(2) place-of-supply rule, the
UTGST Act's list of Union Territories without a legislature, and Notification 78/2020-CT's
HSN/SAC digit rule. They decide the tax heads on a tax invoice, which no deployment issues
while no GSTIN is set; they must be re-read before one does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from whyb_shared.config import Settings

from .service import to_paise

#: What a CLIENT is told about GST, everywhere they are told anything: the statement's tax
#: note, the payment receipt, and — as the identical TypeScript constant
#: `apps/web/src/lib/gstStatus.ts::GST_STATUS_SENTENCE` — the console and the marketing
#: pages. `tests/gst_status_test.py` fails when the two copies differ.
#:
#: The basis is the founder's statement of 1 Oct 2026 (D-659): an MSME sole proprietorship
#: below the ₹20 lakh aggregate-turnover threshold for services (₹10 lakh in
#: special-category States), which secondary sources agree on (cleartax.in/s/gst-registration,
#: batchwise.ai/gst/gst-registration-thresholds). REPORTED, not read from CBIC or CGST Act
#: s.22/s.24 — which is why the sentence names no figure.
GST_STATUS_SENTENCE = (
    "WHYB Voice is a sole proprietorship below the GST registration threshold, so it is not "
    "registered for GST, charges no GST and does not issue tax invoices."
)

# GST state codes — the first two digits of every GSTIN, and the vocabulary Rule 46(n)'s
# "name of the State" is drawn from. 25 (old Daman & Diu) and 28 (undivided Andhra
# Pradesh) are RETIRED: they are absent here on purpose, so a GSTIN carrying one is
# refused rather than printed with a state that no longer issues numbers.
GST_STATE_NAMES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    # Reporting-only codes. A supply cannot be made to "Centre Jurisdiction", and 97 is
    # for supplies outside any State — neither is a place a WHYB Voice client sits, so
    # they are deliberately NOT here: an invoice quoting one is a data error, and a
    # lookup that silently succeeded would print it as a place of supply.
}

# Union Territories with no legislature: an intra-UT supply there is CGST + UTGST, not
# CGST + SGST (UTGST Act 2017 §1(2), §7). Delhi (07), Puducherry (34) and Jammu &
# Kashmir (01) HAVE legislatures and are treated as States — they are absent by design,
# and adding one here would put a client's credit under the wrong head.
UT_WITHOUT_LEGISLATURE: frozenset[str] = frozenset({"04", "26", "31", "35", "38"})

# 2-digit state code · 10-char PAN (5 letters, 4 digits, 1 letter) · entity number ·
# 'Z' · check character. The published structural shape of a GSTIN.
#
# THE MOD-36 CHECK DIGIT IS DELIBERATELY NOT VERIFIED HERE, and the reason is the
# direction of the failure. This predicate decides whether the document may call itself
# a tax invoice; a checksum implementation transcribed from memory that rejects a VALID
# GSTIN would stop a correctly configured deployment issuing any invoice at all — a much
# worse outcome than missing a typo, which the operator meets immediately when the printed
# number does not match their registration certificate. The structural check already
# catches wrong length, lower case, a missing 'Z' and a retired or invented state code,
# which is nearly every realistic typo.
_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")

# 4 or 6 digits (Notification 78/2020-CT — 4 up to ₹5 crore aggregate turnover, 6 above
# it). Which of the two is right is a fact about OUR turnover; both are accepted and
# neither is invented.
_SAC_RE = re.compile(r"^[0-9]{4}([0-9]{2})?$")


@dataclass(frozen=True, slots=True)
class Gstin:
    """A GSTIN that has passed the structural check, with its State resolved.

    Constructed only through `parse_gstin`, so anything holding one of these is holding
    a number whose state code exists — which is what lets the place-of-supply rule below
    be total rather than defensive.
    """

    value: str
    state_code: str
    state_name: str


def parse_gstin(value: str | None) -> Gstin | None:
    """A GSTIN, or None if there isn't a usable one. Never raises.

    None means "this document has no GSTIN for this party", which is a legitimate state
    on both sides: we have no registration yet, and a client may be below the
    registration threshold (a B2C supply is still a tax invoice). A MALFORMED value
    returns None too, and that is the point — printing an unparseable GSTIN is the
    failure this whole slice exists to stop.
    """
    if value is None:
        return None
    candidate = value.strip().upper()
    if not _GSTIN_RE.match(candidate):
        return None
    state_name = GST_STATE_NAMES.get(candidate[:2])
    if state_name is None:
        return None
    return Gstin(value=candidate, state_code=candidate[:2], state_name=state_name)


@dataclass(frozen=True, slots=True)
class SupplierIdentity:
    """Who WHYB Voice is, on paper. Every field is a FOUNDER DECISION held in config.

    Two questions, deliberately kept apart:

    - `is_registered` — has the operator declared a GST registration (entered a GSTIN)?
      That decides what the law makes us issue: a registered person must issue a tax
      invoice and charge tax (CGST s.31), an unregistered one must not collect tax (s.32).
      A half-filled identity is therefore NOT treated as unregistered: that would issue
      tax-free documents for a business that has told us it is registered.
    - `tax_invoice_blockers` — which Rule 46(a)/(g) particulars a registered deployment
      still lacks. While any is missing no tax invoice is issued (`invoice_series.py`
      refuses and alarms) rather than one printed without, say, the supplier's address.
    """

    legal_name: str | None
    address: str | None
    gstin: Gstin | None
    sac: str | None
    #: The GSTIN setting holds SOMETHING, valid or not. A malformed value still declares a
    #: registration; `gstin` is None for it and `missing` names it.
    gstin_entered: bool = False

    @property
    def missing(self) -> tuple[str, ...]:
        """Which environment variables a registration would need set, named as typed.

        OPERATOR-ONLY. The admin invoice route publishes it (`AdminInvoiceOut`) so an
        operator configuring a future registration sees which value is absent or
        malformed; the client's statement never carries it, because unset is the normal
        state and a settings name is an internal (D-659).
        """
        absent: list[str] = []
        if not self.legal_name:
            absent.append("GST_SUPPLIER_LEGAL_NAME")
        if not self.address:
            absent.append("GST_SUPPLIER_ADDRESS")
        if self.gstin is None:
            absent.append("GST_SUPPLIER_GSTIN")
        if not self.sac:
            absent.append("GST_SUPPLY_SAC")
        return tuple(absent)

    @property
    def is_registered(self) -> bool:
        """Has a GST registration been declared? It decides the document: a tax invoice
        charging tax when true, an invoice charging none when false (CGST s.31, s.32)."""
        return self.gstin_entered

    @property
    def tax_invoice_blockers(self) -> tuple[str, ...]:
        """The settings a registered deployment must still fill before a tax invoice may be
        issued. Empty when unregistered: no tax invoice is due then."""
        return self.missing if self.is_registered else ()


def supplier_identity(settings: Settings) -> SupplierIdentity:
    """WHYB Voice's own invoicing identity, from config only.

    A malformed GSTIN or SAC is never printed: the alternative is a number that fails
    validation on the recipient's side, where it becomes their problem months later. A
    malformed GSTIN still counts as a declared registration (`gstin_entered`), so it blocks
    issuance instead of quietly producing a tax-free document. `SupplierIdentity.missing`
    then names the variable on the operator's copy, so they re-read what they typed rather
    than wondering which of four values is wrong.
    """
    sac = (settings.gst_supply_sac or "").strip()
    return SupplierIdentity(
        legal_name=(settings.gst_supplier_legal_name or "").strip() or None,
        address=(settings.gst_supplier_address or "").strip() or None,
        gstin=parse_gstin(settings.gst_supplier_gstin),
        sac=sac if _SAC_RE.match(sac) else None,
        gstin_entered=bool((settings.gst_supplier_gstin or "").strip()),
    )


# Not an enum: this value crosses the API boundary as a string and is read by a browser,
# and `Literal` is what mypy checks the three call sites against without adding a type
# the generated TS client would have to mirror.
SupplyType = Literal["intrastate", "interstate", "undetermined"]


@dataclass(frozen=True, slots=True)
class PlaceOfSupply:
    """Where the supply is made, and how it was decided.

    `basis` is on the record because place of supply is the field most likely to be
    challenged, and the challenge is always "why". Storing the reasoning next to the
    answer means the document can print it and a support call is a five-second read
    rather than a re-derivation from the IGST Act.
    """

    state_code: str | None
    state_name: str | None
    supply_type: SupplyType
    basis: str


def resolve_place_of_supply(
    supplier: SupplierIdentity, recipient_gstin: Gstin | None
) -> PlaceOfSupply:
    """IGST Act §12(2), applied to the only two cases this product can produce.

    We supply a service, both parties are in India, and no special rule in §12(3)-(14)
    reaches us: this is not immovable property, training, admission, transport, banking
    or telecom-to-a-fixed-line. So §12(2) governs:

    - **registered recipient** → place of supply is the recipient's location, which their
      GSTIN states (§12(2)(a));
    - **unregistered recipient** → the address on record, and the SUPPLIER's location
      where there is none (§12(2)(b)). We hold no billing address for a client today, so
      this resolves to our own State, which makes it an intra-State supply. That is the
      correct reading of the proviso and NOT a convenient default: the alternative — a
      guess at where the client sits — would decide the tax heads on data we do not have.

    Without our own registration there is no supplier location in the GST sense, so the
    answer is `undetermined` rather than a fabricated intra-State supply. That state is
    reachable today, on every deployment, and is exactly why the document refuses the
    tax-invoice framing.
    """
    if supplier.gstin is None:
        return PlaceOfSupply(
            state_code=None,
            state_name=None,
            supply_type="undetermined",
            basis="No GST registration is configured for WHYB Voice.",
        )
    if recipient_gstin is not None:
        return PlaceOfSupply(
            state_code=recipient_gstin.state_code,
            state_name=recipient_gstin.state_name,
            supply_type=(
                "intrastate"
                if recipient_gstin.state_code == supplier.gstin.state_code
                else "interstate"
            ),
            basis="Location of the recipient, a registered person (IGST Act s.12(2)(a)).",
        )
    return PlaceOfSupply(
        state_code=supplier.gstin.state_code,
        state_name=supplier.gstin.state_name,
        supply_type="intrastate",
        basis=(
            "Location of the supplier — the recipient is not a registered person and no "
            "address is on record (IGST Act s.12(2)(b))."
        ),
    )


@dataclass(frozen=True, slots=True)
class TaxComponent:
    """One head of tax, as Rule 46(l)-(m) requires it to appear: named, with its own
    rate and its own amount."""

    label: str
    rate_pct: Decimal
    amount_inr: Decimal


def split_tax(
    *, subtotal_inr: Decimal, rate_pct: Decimal, place: PlaceOfSupply
) -> list[TaxComponent]:
    """The one rate, split across the heads the place of supply puts it under.

    The TOTAL never changes — 18% is 18% whether it arrives as IGST or as CGST+SGST —
    and the caller's `gst_inr` stays the authority. What changes is which ledger the
    recipient credits it to, and an invoice that does not say cannot support a claim.

    The second component absorbs the rounding remainder, for the same reason the last
    overage line does in `invoice.py`: half of an odd number of paise has to land
    somewhere, and the two halves summing to the printed GST total is the property a
    hand-checker actually tests. On 18% that is only reachable when the subtotal is an
    odd number of paise, but it is reachable, and "rare" is not a reason to be wrong.

    An `undetermined` supply (no valid supplier GSTIN, so no supplier State) gets ONE
    unclassified component: splitting the rate would invent a classification. Such a
    document is never issued — the missing GSTIN blocks it (`tax_invoice_blockers`).
    """
    total = to_paise(subtotal_inr * rate_pct / Decimal("100"))
    if place.supply_type == "undetermined":
        return [TaxComponent(label="GST", rate_pct=rate_pct, amount_inr=total)]
    if place.supply_type == "interstate":
        return [TaxComponent(label="IGST", rate_pct=rate_pct, amount_inr=total)]
    half_rate = rate_pct / Decimal("2")
    first = to_paise(subtotal_inr * half_rate / Decimal("100"))
    state_label = "UTGST" if place.state_code in UT_WITHOUT_LEGISLATURE else "SGST"
    return [
        TaxComponent(label="CGST", rate_pct=half_rate, amount_inr=first),
        TaxComponent(label=state_label, rate_pct=half_rate, amount_inr=to_paise(total - first)),
    ]


__all__ = [
    "GST_STATE_NAMES",
    "GST_STATUS_SENTENCE",
    "UT_WITHOUT_LEGISLATURE",
    "Gstin",
    "PlaceOfSupply",
    "SupplierIdentity",
    "SupplyType",
    "TaxComponent",
    "parse_gstin",
    "resolve_place_of_supply",
    "split_tax",
    "supplier_identity",
]
