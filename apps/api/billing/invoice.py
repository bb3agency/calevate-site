"""Invoice generation (ROADMAP M2).

An invoice here is a STRUCTURED STATEMENT derived from the usage ledger — the JSON a
future PDF/UI renders, not the PDF itself. It is built on top of `usage_summary`
(never a parallel query set), so the invoice can never disagree with the usage panel
the client already saw: one computation, two presentations.

Money is NUMERIC/Decimal INR end to end (hard rule 7); every money field is rounded by
``service.to_paise`` — one function, one explicit mode (half-up) — because two decimals
is what a rupee amount means to the person reading the invoice, and which way ₹18.045
goes is a decision, not a default.

Two arithmetic promises the client can check by hand:

- every line multiplies out (``qty * unit_inr`` rounds to ``amount_inr``), which is why
  the overage RATE is published at its true precision rather than rounded like a rupee
  amount — see ``service.rate_to_display``;
- ``subtotal`` is the sum of the line amounts and nothing else, GST is applied at
  exactly one place, and ``total = subtotal + gst``. No ₹0.01 appears from anywhere.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.llm_tiers import client_model_labels
from apps.api.compliance.kyc import read_kyc
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings

from .ai_quota import ai_help_statement_lines
from .charges import one_time_charge_lines
from .gst import (
    GST_STATUS_SENTENCE,
    Gstin,
    parse_gstin,
    resolve_place_of_supply,
    split_tax,
    supplier_identity,
)
from .number_rental import rental_statement_lines
from .plans import parse_billing_month
from .rates import PREPAID_TIERS
from .service import (
    BASE_OVERAGE_RUNG,
    SECOND_OVERAGE_RUNG,
    current_billing_month,
    overage_rungs,
    plan_tier_of,
    prepaid_call_statement_lines,
    to_paise,
    usage_summary,
)

# 18% GST on SaaS/telecom services. A constant (greppable by name) until pricing config
# ships. WHICH HEADS it lands under is no longer "an invoicing detail the accountant
# owns", which is what this comment used to say and what left the document invalid:
# Rule 46(l)-(m) requires the tax to appear separately as central / State / integrated /
# Union territory tax, and a recipient credits those to three different ledgers. The
# split is derived in `billing/gst.py` from the place of supply; only the total rate
# lives here.
#
# **THE RATE, RE-VERIFIED Aug 2026 — REPORTED, NOT READ** (`billing/payments.py`'s three-
# rung evidence ladder). cbic-gst.gov.in is not reachable from this network, so this is
# not a first-party read. Four independent secondaries agree that a cloud-delivered
# software service supplied in India is taxed at **18%**, classified under **SAC 998315**
# (hosting / IT infrastructure provisioning) — the same 18% that covers B2B telecom and
# most business support services. That single figure is what makes the CGST/SGST split
# 9+9 in `gst.split_tax`. It is spelled ONCE, here: no doc in this repo states a GST
# percentage as a value-claim, so there is no second home for it to drift from — and if
# one is ever written, it belongs in `scripts/check_docs_drift.py` beside §4b's rate-card
# diff rather than in prose.
#
# NOT a config key, deliberately. A statutory rate is not a deployment's choice, and an
# operator able to type one into the ops console is an operator able to under-collect tax
# on every invoice the platform issues (CGST s.32 runs the other way, but the exposure is
# the same shape). It moves when the Council moves it, in a diff with a citation.
GST_RATE_PCT = Decimal("18")

# What an UNREGISTERED supplier's invoice says about tax, on its face. CGST s.32: "A person
# who is not a registered person shall not collect" tax; no section or rule prescribes a
# document for such a person (s.31 and Rules 46-55, read at taxinformation.cbic.gov.in on
# 18 Dec 2026), so the document is a plain invoice. It is NOT a "bill of supply": Rule 49's
# bill of supply is the one "referred to in clause (c) of sub-section (3) of section 31", a
# REGISTERED person's document for exempt or composition supplies. "No tax line" is an
# absence, so the note says it in words; the middle sentence is the one GST statement every
# client surface uses (`gst.GST_STATUS_SENTENCE`, D-659).
UNREGISTERED_TAX_NOTE = (
    f"{GST_STATUS_SENTENCE} No input tax credit can be claimed against this invoice."
)

# THE TAX ON THIS DOCUMENT IS STATED IN PAISE, AND CGST s.170 SAYS IT IS ROUNDED TO THE
# NEAREST RUPEE. That is an OPEN finding (D-256), recorded here beside the rate rather
# than acted on.
#
# **REPORTED, NOT READ** (`billing/payments.py`'s three-rung evidence ladder;
# cbic-gst.gov.in is not reachable from this network). Several independent secondaries
# quote s.170 identically — *"the amount of tax, interest, penalty, fine or any other sum
# payable, and the amount of refund or any other sum due ... shall be rounded off to the
# nearest rupee"*, fifty paise or more rounding up — and they agree it is applied per
# INVOICE and per HEAD (CGST, SGST/UTGST, IGST each), not on a consolidated total.
#
# What that would change here, on the worked example in `docs/evidence/deepdive-money2.md`:
#
#     stated today   gst_inr 3614.52   CGST 1807.26 + SGST 1807.26
#     under s.170    gst_inr 3614.00   CGST 1807.00 + SGST 1807.00, and a ROUND OFF line
#                                      of -0.52 so `subtotal + tax + round_off = total`
#                                      still adds up in a client's hand
#
# **WHY IT IS NOT IMPLEMENTED.** It moves money on every invoice the platform would ever
# issue, and no secondary settles first-party whether s.170 binds the DOCUMENT or the
# RETURN, nor whether the taxable value rounds along with the tax. Guessing a compliance
# rule is not recoverable (CLAUDE.md), and nothing is out of compliance today:
# `supplier.is_registered` is false in every deployment and no tax is charged.
# **WHAT CLOSES IT:** the GST registration (ROADMAP M0) plus a first-party read or an
# accountant's confirmation of the per-invoice, per-head reading.

#: The first IST month whose invoice is numbered from the consecutive series when it is
#: issued (`billing/invoice_series.py`, D-1131). Earlier months keep the number they were
#: shown with, from `legacy_invoice_number`.
SERIES_START_MONTH: Final = "2027-01"

#: Base-36 characters of digest in a pre-series number's tenant suffix (~46.6 bits).
_TENANT_SUFFIX_B36 = 9

#: Fixed alphabet so the encoding is stable across Python builds.
_B36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


def _base36(value: int, *, width: int) -> str:
    """`value` (mod 36**width) as exactly `width` lower-case base-36 characters."""
    digits: list[str] = []
    for _ in range(width):
        value, remainder = divmod(value, 36)
        digits.append(_B36_ALPHABET[remainder])
    return "".join(reversed(digits))


def legacy_invoice_number(tenant_id: UUID, month: str) -> str:
    """The number a month before `SERIES_START_MONTH` was shown with, and keeps.

    `WHV{YYMM}` plus a base-36 digest of the whole tenant id: sixteen characters, letters and
    digits only, deterministic per client-month. It is not a consecutive series, which is
    why months from `SERIES_START_MONTH` are numbered by issuing instead. It must never
    change for a month already shown: the digest is over the full id (a uuid7 prefix
    repeats for clients created in the same minute) and keyed by nothing.
    """
    digest = hashlib.blake2s(tenant_id.bytes, digest_size=8).digest()
    suffix = _base36(int.from_bytes(digest, "big"), width=_TENANT_SUFFIX_B36)
    return f"WHV{month[2:4]}{month[5:7]}{suffix}"


async def read_issued(
    session: AsyncSession, *, tenant_id: UUID, month: str
) -> dict[str, Any] | None:
    """The document as issued for this client-month, or None if none was issued."""
    row = (
        await session.execute(
            text("SELECT document FROM issued_invoices WHERE tenant_id = :tid AND month = :month"),
            {"tid": tenant_id, "month": month},
        )
    ).first()
    if row is None:
        return None
    document = row[0]
    return dict(document) if isinstance(document, dict) else dict(json.loads(document))


#: How each overage rung is described on a client's statement. The wording lives HERE and
#: not in `billing/service.py` because it is a phrase on a legal document; the rung's
#: identity and its money come from `overage_rungs`, which has no business choosing
#: words.
#:
#: **IT SAID "premium voice" / "value voice" UNTIL 9 Sep 2026, AND BOTH HALVES WERE WRONG
#: ON A DOCUMENT A CLIENT KEEPS.**
#:
#: 1. It claimed a VOICE. These rungs are the plan's two overage-rate slots —
#:    `plans.overage_rate` and `plans.overage_rate_second` — which `OverageRung`'s own
#:    docstring calls "a founder pricing lever independent of the single voice quality",
#:    and which `pipeline._meter` stamps without consulting any voice at all (the voice is
#:    a different fact on a different key, `meta.voice_tier`). Nothing about the voice
#:    that spoke was ever involved in choosing that word.
#:    ⚠ WHAT SAVED US, and it is luck rather than design: this map is read ONLY on the
#:    two-rung branch below, and the plan's second rate is NULL on every plan, so
#:    every statement built to date took the `value_rate is None` branch — whose
#:    description carries no rung word at all. No client document has printed either
#:    phrase. The words were one founder decision (setting a second rate) away from
#:    appearing on every invoice that quoted one.
#: 2. It used rung vocabulary this product does not use: `standard`/`premium` are the
#:    competitor's own rung names and are excluded by name, and "value" is a marketing
#:    rung we never adopted either.
#:
#: What replaces it says what the line IS — which of the agreed rates these minutes were
#: charged at — and the line beside it prints that rate, so the description and the
#: arithmetic name the same thing.
#:
#: **THE KEYS ARE FROZEN LEDGER TOKENS AND ARE NOT WORDS (D-558).** They are what
#: `pipeline._meter` stamped on `usage_events.meta`, a table hard rule 4 makes
#: INSERT-only, so they can never be rewritten and no reader may re-spell them. They are
#: written here as the constants that name them rather than as literals, so this map
#: cannot key on a rung `overage_rungs` does not produce.
_RUNG_WORDING: dict[str, str] = {
    BASE_OVERAGE_RUNG: "base rate",
    SECOND_OVERAGE_RUNG: "second rate",
}


async def build_invoice(
    session: AsyncSession, *, tenant_id: UUID, month: str | None = None
) -> dict[str, Any]:
    """Build one tenant's invoice statement for an IST billing month.

    **An ISSUED month is returned exactly as issued** (`issued_invoices`, D-1131): its
    number, date, type and figures never change afterwards. Any other month is DERIVED
    from the ledgers here, and its number is:

    - before `SERIES_START_MONTH`, the number it was always shown with
      (`legacy_invoice_number`);
    - from then on, none (``invoice_number`` and ``issued_at`` are None) until
      `invoice_series.issue_invoice` issues it after the month closes.

    Line items: the plan fee whenever the tenant has a plan (with a fee), the tenant's
    one-time charges for this month (the onboarding setup fee — `billing/charges.py`), the
    phone number rental debited from the wallet this month (`billing/number_rental.py`),
    on a prepaid account the calling the wallet was debited for, by voice and lot rate
    (`service.prepaid_call_statement_lines`), an overage line only when overage actually
    cost something, and — since D-455 — an AI MODEL UPGRADE line only when the client's own
    model choice was surcharged. A ₹0.00 line on an invoice invites a dispute about
    nothing, so zero-amount overage (under the included minutes, or a zero/absent rate), a
    zero or absent setup fee, and a plan that quotes no model surcharge simply do not
    appear.

    **This function WRITES NOTHING.** Building a statement is a read of the ledgers, start
    to finish. Since D-707 no new setup fee or retainer is raised; the lines above still
    print for the months they were billed in, from the rows and plan terms of that month.

    GST, when WHYB Voice is REGISTERED: ``GST_RATE_PCT`` (18%) on the subtotal, quantized to
    paise, then SPLIT across the heads the place of supply puts it under (`billing/gst.py`),
    so the document says whether it is IGST or CGST+SGST — a recipient credits those to
    different ledgers and cannot claim tax charged under the wrong one (Rule 46(l)-(m)).

    **When WHYB Voice is NOT registered — the normal state (D-659) — the document is an
    INVOICE that charges no tax**: ``document_type = "invoice"``, ``gst_inr`` ₹0.00, no
    ``tax_components``, ``total_inr`` equal to the subtotal, and ``tax_note`` saying so in
    words (CGST s.32; see `UNREGISTERED_TAX_NOTE` for why it is not a "bill of supply").
    Registered is decided by a GSTIN being entered, not by every particular being present:
    a half-configured registration still charges tax, and `invoice_series.issue_blockers`
    refuses to ISSUE it until the particulars are complete.

    Must run under a tenant-scoped session — `usage_summary` and `read_kyc` read RLS'd
    tables.
    """
    if month is not None:
        parse_billing_month(month)
        if month > current_billing_month():
            # A statement for a month that has not begun would carry the plan fee and the
            # very invoice number the real month will be issued under.
            raise ProblemError(
                kind="validation",
                code="billing_month_in_future",
                title="That month has not started yet",
                detail=f"There is no statement for {month} yet.",
                remediation="Choose this month or an earlier one.",
            )
    issued = await read_issued(session, tenant_id=tenant_id, month=month or current_billing_month())
    if issued is not None:
        return issued
    usage = await usage_summary(session, tenant_id=tenant_id, month=month)
    period = str(usage["month"])

    org = (
        await session.execute(
            # What is on the statement's face, and nothing more. `created_at` used to be
            # read here too — it decides the tenant's ONBOARDING month, and this function
            # used to be what billed the setup fee into it. Issuing that charge is
            # `apps/workers/billing.py`'s job now, so the invoice no longer needs to know
            # when the client was onboarded; it reads what was billed.
            text("SELECT id, name, billing_email FROM organizations WHERE id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    if org is None:
        raise ProblemError.not_found("Business")

    line_items: list[dict[str, Any]] = []
    monthly_fee = usage["monthly_fee_inr"]  # already paise-rounded, None without a plan fee
    if monthly_fee is not None:
        line_items.append(
            {
                "description": "Monthly plan fee",
                # Decimal, not int: every quantity on this document sits beside money
                # and is serialized the same way, so a consumer never gets a bare JSON
                # number on one line and a string on the next.
                "qty": Decimal("1"),
                "unit_inr": monthly_fee,
                "amount_inr": monthly_fee,
            }
        )

    # ONE-TIME CHARGES — today the onboarding setup fee, and only on the tenant's
    # onboarding month. Read from `one_time_charges` rather than computed here: the
    # ledger is what makes "billed once" survive regeneration, a plan change and two
    # concurrent generations (see `billing/charges.py` for the whole argument). A tenant
    # with no such charge gets NO line, which is the same rule the overage follows.
    line_items.extend(await one_time_charge_lines(session, tenant_id=tenant_id, month=period))
    # PHONE NUMBER RENTAL (D-665), read from the wallet debits dated in this month, so it
    # lands on the statement of the month it was charged rather than the month it covers.
    line_items.extend(await rental_statement_lines(session, tenant_id=tenant_id, month=period))

    # PREPAID CALLING, out of the wallet debits: each call was charged at the rates of the
    # lots it drew from, so the statement reconciles to those debits rather than re-pricing
    # minutes. `calling_revenue_inr` takes the same figure for the same motion. A managed
    # account's calls take no debit, so the plan-priced lines below are its calling.
    prepaid = await plan_tier_of(session, tenant_id) in PREPAID_TIERS
    if prepaid:
        line_items.extend(
            await prepaid_call_statement_lines(session, tenant_id=tenant_id, month=period)
        )
    # THE EXTRA AI HELP BLOCK the wallet paid for this month (prepaid only, one per month).
    line_items.extend(await ai_help_statement_lines(session, tenant_id=tenant_id, month=period))

    # While a trial runs, the open month is counted over the trial's own free minutes
    # (`service.counting_window`), so the plan-priced overage and model upgrade
    # `usage_summary` computes from them are what the trial absorbs, not what is owed
    # (`absorbed_calling_inr`). They are left off the statement, as `month_charges_inr`
    # leaves them out of the panel's total.
    trial_view = bool(usage["trial"]["active"])
    overage_minutes: Decimal = usage["overage_minutes"]
    overage_cost: Decimal = usage["overage_cost_inr"]
    if not trial_view and overage_minutes > 0 and overage_cost > 0:
        # The rates come from `usage_summary`, which is the computation that PRICED the
        # overage. Re-reading `plans` here was a second query with its own
        # `ORDER BY created_at DESC LIMIT 1` — two plan rows sharing a created_at and
        # the invoice could quote a rate it did not bill at. One source, one rate.
        rate: Decimal = usage["overage_rate_inr"]
        value_rate: Decimal | None = usage["overage_rate_second_inr"]
        # THE SAME FUNCTION THAT PRICED THE PANEL, re-run on the PUBLISHED figures.
        # `usage_summary` summed exactly these rungs into `overage_cost_inr`, so the
        # lines below sum to it with nothing to reconcile — where the previous shape
        # priced the whole overage in one quantization, quantized each line separately,
        # and bent the last line to close the gap. That bend was visible: a real invoice
        # printed "5.00 min at ₹3.75/min" beside ₹18.69, six paise off the multiplication
        # a client does by hand.
        rungs = overage_rungs(
            premium_min=usage["overage_minutes_base_rung"],
            value_min=usage["overage_minutes_second_rung"],
            rate=rate,
            rate_value=value_rate,
        )
        if value_rate is None:
            # ONE rate, ONE line — the shape every invoice had before plans could quote
            # a value rate, and the shape every plan that does not quote one still has.
            (only,) = rungs
            line_items.append(
                {
                    "description": (
                        f"Extra calling minutes ({only.minutes} min at ₹{only.rate_inr}/min)"
                    ),
                    "qty": only.minutes,
                    "unit_inr": only.rate_inr,
                    "amount_inr": only.amount_inr,
                }
            )
        else:
            # TWO rungs, TWO lines. A single line quoting one rate could not multiply
            # out — `qty * unit_inr` would miss the total by the difference between the
            # rates — and "every line multiplies out" is the arithmetic promise a client
            # actually checks. A rung with no minutes gets no line, for the same reason a
            # ₹0.00 overage gets none: a zero line invites a dispute about nothing.
            line_items.extend(
                {
                    "description": (
                        f"Extra calling minutes, {_RUNG_WORDING[rung.label]} "
                        f"({rung.minutes} min at ₹{rung.rate_inr}/min)"
                    ),
                    "qty": rung.minutes,
                    "unit_inr": rung.rate_inr,
                    "amount_inr": rung.amount_inr,
                }
                for rung in rungs
                if rung.minutes > 0
            )

    # THE LANGUAGE-MODEL SURCHARGE (D-455), as its own line — never folded into the
    # overage above.
    #
    # **WHY A SEPARATE LINE AND NOT A HIGHER RATE ON THE MINUTES.** Rule 46(f)-(h) wants
    # the description, quantity and taxable value of each supply, and the two things being
    # supplied here are different: minutes of the voice service, and an upgrade the client
    # chose on a settings screen. A blended rate would also break the one arithmetic a
    # client actually does — the overage line's own `qty x unit` — and would leave a
    # client who has just seen a bigger number with nothing on the document naming the
    # decision that caused it. It is the same supply for SAC purposes (one code is applied
    # to every line below), so this changes the presentation and not the classification.
    #
    # PRINTED FROM THE PUBLISHED FIGURES, exactly as the overage rungs above are re-priced
    # from theirs: the minutes, the rate and the amount all come from `usage_summary`,
    # which is the computation that priced them, so this line IS its `llm_surcharge_inr`
    # with nothing to reconcile — and `priced_llm_surcharge` quantized `minutes x rate`
    # once, so the line multiplies out in a client's hand.
    surcharge_minutes: Decimal = usage["llm_surcharge_minutes"]
    surcharge_rate: Decimal | None = usage["llm_surcharge_rate_inr"]
    surcharge_amount: Decimal = usage["llm_surcharge_inr"]
    if (
        not trial_view
        # A prepaid account's upgrade was debited per call at the plan's surcharge and is
        # already the "AI model upgrade on calls" line above (`calling_revenue_inr` takes
        # only the ledger for it); pricing the plan's rate over the month again would bill
        # it twice.
        and not prepaid
        and surcharge_rate is not None
        and surcharge_minutes > 0
        and surcharge_amount > 0
    ):
        # The TIERS are named because they are what the client chose, on the screen they
        # chose them on — never the model ids behind them, which are ours (D-679, D-680).
        chosen = ", ".join(client_model_labels(usage["llm_surcharge_models"]))
        line_items.append(
            {
                "description": (
                    f"AI model upgrade, {chosen} ({surcharge_minutes} min at ₹{surcharge_rate}/min)"
                ),
                "qty": surcharge_minutes,
                "unit_inr": surcharge_rate,
                "amount_inr": surcharge_amount,
            }
        )

    supplier = supplier_identity(get_settings())
    recipient_gstin = await _recipient_gstin(session, tenant_id=tenant_id)
    place = resolve_place_of_supply(supplier, recipient_gstin)

    # Rule 46(g): every line carries the SAC of the supply. One code for the whole
    # document because every line is the same supply — a plan fee, an onboarding fee and
    # extra minutes are all consideration for the one voice-agent service — so a second
    # config key per line kind would be four ways to state one classification.
    for item in line_items:
        item["sac"] = supplier.sac

    subtotal = to_paise(sum((item["amount_inr"] for item in line_items), start=Decimal("0")))

    # WHETHER THIS DOCUMENT MAY CHARGE TAX AT ALL is the register/no-register fork, and it
    # is a LEGAL fork, not a cosmetic one: a registered person issues a tax invoice showing
    # the tax (CGST s.31(2)); a person who is not registered "shall not collect" tax (s.32).
    if supplier.is_registered:
        # THE TAX IS COMPUTED ONCE, IN `gst.split_tax`, AND THE TOTAL IS THE SUM OF THE
        # HEADS IT PRINTS (Rule 46(l)-(m): the heads are stated separately, so they are the
        # authority and the total is their sum — the arithmetic a recipient does when they
        # credit CGST and SGST to two different ledgers).
        components = split_tax(subtotal_inr=subtotal, rate_pct=GST_RATE_PCT, place=place)
        gst = sum((component.amount_inr for component in components), start=Decimal("0.00"))
        total = to_paise(subtotal + gst)
        tax_components = [
            {"label": c.label, "rate_pct": c.rate_pct, "amount_inr": c.amount_inr}
            for c in components
        ]
        document_rate = GST_RATE_PCT
        tax_note: str | None = None
    else:
        # UNREGISTERED. No tax is charged, no head is printed, and the total is the
        # subtotal. `document_rate` is 0 because 18% is not applied to this document —
        # printing the statutory rate beside a zero amount would imply tax is due.
        gst = Decimal("0.00")
        total = subtotal
        tax_components = []
        document_rate = Decimal("0")
        tax_note = UNREGISTERED_TAX_NOTE

    serial = legacy_invoice_number(tenant_id, period) if period < SERIES_START_MONTH else None

    return {
        "invoice_number": serial,
        "month": period,
        "generated_at": datetime.now(UTC).isoformat(),
        # Set only on an issued document (`invoice_series.issue_invoice`): its date of issue.
        "issued_at": None,
        # WHAT THIS DOCUMENT IS: `tax_invoice` once a registration is declared, otherwise
        # `invoice`. The console renders the heading from THIS, never from a literal.
        "document_type": "tax_invoice" if supplier.is_registered else "invoice",
        "supplier": {
            "legal_name": supplier.legal_name,
            "address": supplier.address,
            "gstin": supplier.gstin.value if supplier.gstin else None,
            "state_name": supplier.gstin.state_name if supplier.gstin else None,
            "sac": supplier.sac,
        },
        "organization": {
            "id": str(org.id),
            "name": org.name,
            "billing_email": org.billing_email,
            # Rule 46(e)-(f): the recipient's GSTIN when they have one. Null is a real
            # and lawful answer — a client below the registration threshold is a B2C
            # supply and this is still a tax invoice — and it is the answer that tells
            # the reader why no input credit is claimable.
            "gstin": recipient_gstin.value if recipient_gstin else None,
            "state_name": recipient_gstin.state_name if recipient_gstin else None,
        },
        # Rule 46(n) wants the place of supply with the name of the State on an
        # inter-State supply; it is published unconditionally because a reader checking
        # WHY they were charged IGST needs it on the intra-State document too.
        "place_of_supply": {
            "state_code": place.state_code,
            "state_name": place.state_name,
            "supply_type": place.supply_type,
            "basis": place.basis,
        },
        "line_items": line_items,
        "subtotal_inr": subtotal,
        # The rate APPLIED to this document: 18% on a tax invoice, 0 when unregistered
        # (no tax is charged, so no rate is applied).
        "gst_rate_pct": document_rate,
        "gst_inr": gst,
        # The heads, itemised (Rule 46(l)-(m)). Empty when unregistered, which charges no
        # tax; on a tax invoice `gst_inr` is the authority and these sum to it exactly
        # (`gst.split_tax` makes the second absorb the remainder).
        "tax_components": tax_components,
        "total_inr": total,
        # On an unregistered invoice, the words saying no tax is charged and no input tax
        # credit is available (CGST s.32). None on a tax invoice.
        "tax_note": tax_note,
        "usage": {
            "minutes_used": usage["minutes_used"],
            "calls": usage["calls"],
            "included_minutes": usage["included_minutes"],
        },
    }


async def _recipient_gstin(session: AsyncSession, *, tenant_id: UUID) -> Gstin | None:
    """The client's own GSTIN — the VERIFIED one, or none at all.

    There is no `organizations.gstin` column, and adding one was the obvious move and the
    wrong one: nothing in the product would write it (the tenant record's only writer is
    the admin console), so it would ship as a column nobody fills — a defect that looks
    like progress. What DOES exist is `kyc_records`, where ops records the public
    business-registry document they verified this business against (D-47), and
    `document_kind = 'gstin'` means that document WAS the GST registration.

    That is a stronger fact than a typed-in field, and the strength is the argument: a
    recipient GSTIN on an invoice that does not match the recipient's actual registration
    is a mismatch in their return, so "a human checked this against the registry" is
    exactly the standard this field should meet. `is_verified` is required for the same
    reason — an `in_review` record is a claim, not a verification.

    A client verified against a CIN, Udyam or trade licence therefore has no GSTIN here
    even if they hold one, and the document says "not registered" rather than guessing.
    That understatement is safe (a B2C tax invoice is still valid) where a guess is not.
    Closing it is a product decision — a client-supplied, ops-confirmed billing GSTIN —
    not something this function should invent.
    """
    record = await read_kyc(session, tenant_id=tenant_id)
    if not record.is_verified or record.document_kind != "gstin":
        return None
    return parse_gstin(record.document_ref)


__all__ = [
    "GST_RATE_PCT",
    "SERIES_START_MONTH",
    "UNREGISTERED_TAX_NOTE",
    "build_invoice",
    "legacy_invoice_number",
    "read_issued",
]
