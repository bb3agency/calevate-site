"""WhatsApp message templates in a client's own account: WHYB Voice's standard ones and the
client's own (D-784).

Every in-call WhatsApp is a template, because we cannot see the client's 24-hour window
(`actions/whatsapp.py`). On connect, WHYB Voice submits up to four UTILITY templates (those the
business needs, `standard_for`) to the client's account, in each language it may use that
has the founder's wording (`standard_languages`); the client may add their own. Meta
reviews each one ("can take up to 24 hours", templates/template-review.md, read 15 Oct
2026) and reports the outcome on the `message_template_status_update` webhook, which
`apply_status_update` records.

Template rules checked here before Meta sees them, each from Meta's pages read 15 Oct 2026:
names are "lowercase alphanumeric characters and underscores" up to 512 characters
(templates/overview.md); a body is at most 1024 characters (templates/components.md); a
template "cannot start or end with a parameter" and may be rejected for "too many variable
parameters relative to the message length" (templates/template-review.md). UTILITY must be
"non-promotional" and tied to the person's order, account or transaction
(templates/template-categorization.md).

The Telugu and Hindi wording below is ours and has not been read by a native speaker
(OPERATIONS gate W-7); Meta reviews only policy, not fluency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared import spoken_lines

from apps.api.agents.languages import client_language_tags
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.reliability.service import enqueue_outbox
from apps.api.tenancy.business_copy import Capabilities, capabilities_for
from apps.api.whatsapp import graph, token_health
from apps.api.whatsapp.models import TEMPLATE_CATEGORIES

log = get_logger(__name__)

#: Who may send a template to Meta for review: the owner, on the WhatsApp screen and on
#: every path that writes one for them (a campaign's WhatsApp follow-up, Pip's tool),
#: because a template goes out in the business's name.
TEMPLATE_PERMISSION: Final = "org:manage"

#: The regional English codes Meta lists beside plain `en` (templates/supported-languages.md).
ENGLISH_VARIANTS: Final = ("en_US", "en_GB", "en_IN")


def client_template_languages(tenant_id: UUID | None = None) -> tuple[str, ...]:
    """Languages a client may write a template in: the ones its agents may speak
    (`agents/languages.client_language_tags`), as Meta codes them, plus Meta's regional
    Englishes. Meta's code for each language we sell is its base tag (`te`, `ta`, `mr`)."""
    bases = dict.fromkeys(tag.split("-")[0] for tag in client_language_tags(tenant_id))
    return (*bases, *ENGLISH_VARIANTS)


#: How many blanks one template may have. Meta states no number; ten keeps a voice agent's
#: message short and well inside "too many variable parameters relative to the length".
MAX_VARIABLES: Final = 10
MAX_TEMPLATES_PER_ACCOUNT: Final = 100
#: The job that asks Meta for a submitted template's verdict once review should be over
#: (`workers/whatsapp_meta.check_whatsapp_template`).
TEMPLATE_CHECK_JOB: Final = "check_whatsapp_template"

_NAME_RE: Final = re.compile(r"^[a-z0-9_]{1,512}$")
_BLANK_RE: Final = re.compile(r"\{\{\s*(\d+)\s*\}\}")
#: A numbered blank missing a bracket on either side, once the well-formed ones are removed.
_HALF_BLANK_RE: Final = re.compile(r"\{\s*\d+\s*\}|\{\{\s*\d+|\d+\s*\}\}")


@dataclass(frozen=True, slots=True)
class StandardTemplate:
    purpose: str
    name: str
    #: One label per blank, in order: what the client binds to it on an action.
    variables: tuple[str, ...]
    examples: tuple[str, ...]
    bodies: dict[str, str]
    #: The capabilities (`business_copy.Capabilities`) behind this message. It is submitted
    #: unless EVERY one is judged False: a booking confirmation is noise in the account of a
    #: business that takes no bookings, and Meta reviews each template we submit.
    needs: tuple[str, ...] = ()


#: The blank that holds the business's own name, in every standard template that has one.
BUSINESS_NAME_VARIABLE: Final = "Your business name"
#: The blank that holds the number a person calls the business on.
BUSINESS_PHONE_VARIABLE: Final = "Your phone number"
#: The language a standard template is always submitted in: Meta's own plain English code,
#: the safe fallback `spoken_lines` documents for a language with no line.
FALLBACK_LANGUAGE: Final = "en"


#: WHYB Voice's standard UTILITY templates, their bodies the founder's
#: (`whyb_shared/spoken_lines.json`, entries `whatsapp.<purpose>`, G4-2). Every body
#: names the business and, where it can, the business's own number to call: Meta's policy
#: asks automated messaging to offer an escalation path (whatsappbusiness.com/policy, read
#: 15 Oct 2026).
STANDARD: Final[tuple[StandardTemplate, ...]] = (
    StandardTemplate(
        purpose="booking_confirmed",
        name="whyb_booking_confirmed",
        variables=("Your business name", "Booking date and time", "Your phone number"),
        examples=("Your business", "Friday 18 October, 4 pm", "+91 98765 43210"),
        needs=("takes_bookings",),
        bodies=spoken_lines.lines("whatsapp.booking_confirmed"),
    ),
    StandardTemplate(
        purpose="details_requested",
        name="whyb_details_you_asked_for",
        variables=("Your business name", "The details", "Your phone number"),
        examples=("Your business", "the address and opening hours", "+91 98765 43210"),
        bodies=spoken_lines.lines("whatsapp.details_requested"),
    ),
    StandardTemplate(
        purpose="payment_link",
        name="whyb_payment_link",
        # The order a payment-link action fills: description, amount, link
        # (`actions/schema.PaymentMessage.body_values`).
        variables=("What the payment is for", "Amount in rupees", "Payment link"),
        examples=("your order", "1500", "https://rzp.io/l/example"),
        needs=("sells", "takes_orders"),
        bodies=spoken_lines.lines("whatsapp.payment_link"),
    ),
    StandardTemplate(
        purpose="callback_time",
        name="whyb_call_back_time",
        variables=("Your business name", "Call-back time", "Your phone number"),
        examples=("Your business", "Friday 18 October, 4 pm", "+91 98765 43210"),
        bodies=spoken_lines.lines("whatsapp.callback_time"),
    ),
)

#: Meta's template status words, folded onto ours. Anything unlisted keeps the row's status
#: and is still recorded as `meta_status`.
META_STATUS: Final[dict[str, str]] = {
    "APPROVED": "approved",
    "REINSTATED": "approved",
    "UNARCHIVED": "approved",
    "FLAGGED": "approved",
    "PENDING": "pending",
    "IN_APPEAL": "pending",
    "REJECTED": "rejected",
    "PAUSED": "paused",
    "DISABLED": "disabled",
    "LOCKED": "disabled",
    "LIMIT_EXCEEDED": "submit_failed",
    "ARCHIVED": "deleted",
    "DELETED": "deleted",
    "PENDING_DELETION": "deleted",
}


def blanks(body: str) -> list[int]:
    return [int(n) for n in _BLANK_RE.findall(body)]


def template_refusal(code: str, detail: str, remediation: str) -> ProblemError:
    return ProblemError(
        kind="validation",
        code=code,
        title="This message cannot be sent to Meta yet",
        detail=detail,
        remediation=remediation,
    )


def check_template(
    *, name: str, language: str, category: str, body: str, examples: list[str]
) -> None:
    """Meta's rules a client can fix before review, as sentences they can act on."""
    if not _NAME_RE.match(name):
        raise template_refusal(
            "whatsapp_template_name_shape",
            "A template name uses only small letters, numbers and underscores.",
            "For example: order_ready or price_list.",
        )
    if language not in client_template_languages():
        raise template_refusal(
            "whatsapp_template_language",
            "Choose one of your agents' languages.",
            "Pick a language from the list.",
        )
    if category not in TEMPLATE_CATEGORIES:
        raise template_refusal(
            "whatsapp_template_category",
            "Choose whether this message is about something the person asked for or did with "
            "you, or is marketing.",
            "Pick Utility or Marketing.",
        )
    stripped = body.strip()
    if not 1 <= len(stripped) <= 1024:
        raise template_refusal(
            "whatsapp_template_length",
            "The message must be between 1 and 1,024 characters.",
            "Shorten the message.",
        )
    # `{1}`, `{{1}` or `{1}}` is not a blank and is not counted as one, so it would pass
    # every check below and come back from Meta's review as INVALID_FORMAT ("Malformed
    # braces").
    if _HALF_BLANK_RE.search(_BLANK_RE.sub("", stripped)):
        raise template_refusal(
            "whatsapp_template_blank_shape",
            "A blank is written with two curly brackets on each side, like {{1}}.",
            "Fix the blank so it reads {{1}}, {{2}} and so on.",
        )
    numbers = blanks(stripped)
    distinct = sorted(set(numbers))
    if distinct != list(range(1, len(distinct) + 1)):
        raise template_refusal(
            "whatsapp_template_blanks_order",
            "Blanks must be numbered in order: {{1}}, then {{2}}, and so on.",
            "Renumber the blanks so none is skipped.",
        )
    if len(distinct) > MAX_VARIABLES:
        raise template_refusal(
            "whatsapp_template_too_many_blanks",
            f"A message can have at most {MAX_VARIABLES} blanks.",
            "Use fewer blanks and more fixed words.",
        )
    if _BLANK_RE.match(stripped) or re.search(r"\{\{\s*\d+\s*\}\}[\s.!?।]*$", stripped):
        raise template_refusal(
            "whatsapp_template_blank_at_edge",
            "Meta refuses a message that starts or ends with a blank.",
            "Add a word before the first blank and after the last one.",
        )
    if len(examples) != len(distinct) or any(not e.strip() for e in examples):
        raise template_refusal(
            "whatsapp_template_examples",
            "Meta needs an example for every blank.",
            "Give a realistic example for each blank.",
        )


async def refuse_duplicate(
    session: AsyncSession, *, account_id: UUID, name: str, language: str, body: str
) -> None:
    """Meta rejects "a duplicate of an existing template" with the same wording
    (templates/template-review.md, read 18 Dec 2026), so the same words in the same language
    on this account are refused here, where the owner can see which template has them. A
    row under the same name is the resubmission `insert_template` handles, not a duplicate."""
    same = (
        await session.execute(
            text(
                "SELECT 1 FROM whatsapp_templates WHERE account_id = :a AND language = :l "
                "AND name <> :n AND status NOT IN ('deleted', 'rejected', 'submit_failed') "
                "AND regexp_replace(btrim(body), '\\s+', ' ', 'g') = "
                "regexp_replace(btrim(CAST(:b AS text)), '\\s+', ' ', 'g') LIMIT 1"
            ),
            {"a": account_id, "l": language, "n": name, "b": body},
        )
    ).first()
    if same is not None:
        raise template_refusal(
            "whatsapp_template_duplicate",
            "Another of your templates already says exactly this in this language.",
            "Change the wording, or use the template you already have.",
        )


def map_meta_status(word: str | None) -> str | None:
    return META_STATUS.get((word or "").upper())


async def insert_template(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    account_id: UUID,
    name: str,
    language: str,
    category: str,
    body: str,
    variables: list[dict[str, str]],
    origin: str,
    purpose: str | None,
) -> UUID | None:
    """One draft row. None when this account already has the name in this language.

    Except a row whose submission to Meta failed: that one becomes the draft again, with
    this content, and its id is returned so the caller submits it. Meta never received it,
    so there is nothing on Meta's side to collide with; refusing the name instead left a
    `submit_failed` template that nobody could send again (the client's create was
    refused as a duplicate, the standard seeding counted it as already there)."""
    row = (
        await session.execute(
            text(
                "INSERT INTO whatsapp_templates (id, tenant_id, account_id, name, language, "
                "category, body, variables, origin, purpose, status, created_at, updated_at) "
                "VALUES (:id, :tid, :aid, :name, :lang, :cat, :body, CAST(:vars AS jsonb), "
                ":origin, :purpose, 'draft', now(), now()) "
                "ON CONFLICT (account_id, name, language) DO UPDATE SET "
                "category = EXCLUDED.category, body = EXCLUDED.body, "
                "variables = EXCLUDED.variables, status = 'draft', rejection_code = NULL, "
                "updated_at = now() WHERE whatsapp_templates.status = 'submit_failed' "
                "RETURNING id"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "aid": account_id,
                "name": name,
                "lang": language,
                "cat": category,
                "body": body,
                "vars": graph.dumps(variables),
                "origin": origin,
                "purpose": purpose,
            },
        )
    ).first()
    return UUID(str(row[0])) if row is not None else None


async def submit(session: AsyncSession, *, template_id: UUID, waba_id: str, token: str) -> str:
    """Send one stored draft to Meta and record what Meta said. Returns our status."""
    row = (
        await session.execute(
            text(
                "SELECT name, language, category, body, variables, tenant_id, account_id "
                "FROM whatsapp_templates WHERE id = :id"
            ),
            {"id": template_id},
        )
    ).one()
    variables: list[dict[str, Any]] = list(row[4] or [])
    examples = [str(v.get("example") or "") for v in variables]
    try:
        meta_id, meta_status = await graph.create_template(
            waba_id=waba_id,
            token=token,
            name=str(row[0]),
            language=str(row[1]),
            category=str(row[2]),
            body=str(row[3]),
            examples=examples,
        )
    except graph.GraphError as exc:
        if exc.token_dead:
            await token_health.mark_token_invalid(
                session, account_id=UUID(str(row[6])), cause=exc.step
            )
        await session.execute(
            text(
                "UPDATE whatsapp_templates SET status = 'submit_failed', rejection_code = :code, "
                "updated_at = now() WHERE id = :id"
            ),
            {"id": template_id, "code": f"meta_{exc.meta_code}" if exc.meta_code else exc.code},
        )
        return "submit_failed"
    status = map_meta_status(meta_status) or "pending"
    await session.execute(
        text(
            "UPDATE whatsapp_templates SET status = :status, meta_status = :meta, "
            "meta_template_id = :mid, submitted_at = now(), rejection_code = NULL, "
            "updated_at = now() WHERE id = :id"
        ),
        {"id": template_id, "status": status, "meta": meta_status, "mid": meta_id},
    )
    if status == "pending" and meta_id is not None:
        # Meta's verdict normally arrives as a webhook; this asks Meta directly once review
        # should be over, so a lost webhook cannot leave the template pending for ever.
        await enqueue_outbox(
            session,
            job=TEMPLATE_CHECK_JOB,
            payload={"tenant_id": str(row[5]), "template_id": str(template_id), "check": 0},
        )
    return status


def standard_for(caps: Capabilities) -> tuple[StandardTemplate, ...]:
    """The standard templates this business gets: each whose capabilities are not all judged
    False (None keeps it, the unknown rule)."""
    return tuple(
        template
        for template in STANDARD
        if not template.needs
        or not all(getattr(caps, need).applies is False for need in template.needs)
    )


def standard_languages(tenant_id: UUID | None = None) -> tuple[str, ...]:
    """The Meta codes this business's standard templates are submitted in: each language it
    may use (`client_template_languages`) that every standard template has wording for, and
    plain English always. A language the platform starts offering joins once its lines are in
    `spoken_lines.json`; none is listed here."""
    written = set.intersection(*(set(t.bodies) for t in STANDARD))
    offered = [code for code in client_template_languages(tenant_id) if code in written]
    return tuple(dict.fromkeys([*offered, FALLBACK_LANGUAGE]))


def _clean(value: object) -> str | None:
    return " ".join(str(value or "").split()) or None


def _examples(
    template: StandardTemplate, business_name: str | None, phone: str | None = None
) -> tuple[str, ...]:
    """The examples Meta reviews, with the business's own name and number where a blank holds
    them: a reviewer reads the real business, not another trade's."""
    own = {BUSINESS_NAME_VARIABLE: business_name, BUSINESS_PHONE_VARIABLE: phone}
    return tuple(
        own.get(label) or example
        for label, example in zip(template.variables, template.examples, strict=True)
    )


async def seed_standard(
    session: AsyncSession, *, tenant_id: UUID, account_id: UUID, waba_id: str, token: str
) -> dict[str, int]:
    """Store and submit every standard template this business needs and does not have."""
    counts = {"submitted": 0, "failed": 0, "already": 0}
    business_name, phone = (
        await session.execute(
            text(
                "SELECT o.name, a.display_phone_number FROM organizations o "
                "LEFT JOIN whatsapp_accounts a ON a.id = :aid WHERE o.id = :tid"
            ),
            {"tid": tenant_id, "aid": account_id},
        )
    ).one()
    languages = standard_languages(tenant_id)
    for template in standard_for(await capabilities_for(session, tenant_id)):
        examples = _examples(template, _clean(business_name), _clean(phone))
        for language in languages:
            new_id = await insert_template(
                session,
                tenant_id=tenant_id,
                account_id=account_id,
                name=template.name,
                language=language,
                category="UTILITY",
                body=template.bodies[language],
                variables=[
                    {"label": label, "example": example}
                    for label, example in zip(template.variables, examples, strict=True)
                ],
                origin="whyb",
                purpose=template.purpose,
            )
            if new_id is None:
                counts["already"] += 1
                continue
            outcome = await submit(session, template_id=new_id, waba_id=waba_id, token=token)
            counts["failed" if outcome == "submit_failed" else "submitted"] += 1
    if counts["failed"]:
        # Left unstamped, so the account's next setup step (`accounts.finish_setup`) seeds
        # again, and `insert_template` hands the failed rows back for another submission.
        return counts
    await session.execute(
        text("UPDATE whatsapp_accounts SET templates_seeded_at = now() WHERE id = :id"),
        {"id": account_id},
    )
    return counts


@dataclass(frozen=True, slots=True)
class StatusUpdate:
    meta_template_id: str | None
    name: str | None
    language: str | None
    event: str
    reason: str | None
    new_category: str | None = None


async def apply_status_update(
    session: AsyncSession, *, account_id: UUID, update: StatusUpdate
) -> str | None:
    """Record Meta's verdict on one template. Returns our new status, or None if unknown."""
    ours = map_meta_status(update.event)
    params: dict[str, Any] = {
        "aid": account_id,
        "mid": update.meta_template_id,
        "name": update.name,
        "lang": update.language,
        "meta": update.event[:32],
        "status": ours,
        "reason": (update.reason or "")[:128] or None,
        "cat": (update.new_category or "")[:32] or None,
        "at": datetime.now(UTC),
    }
    result = await session.execute(
        text(
            "UPDATE whatsapp_templates SET "
            "meta_status = COALESCE(NULLIF(:meta, ''), meta_status), "
            "status = COALESCE(CAST(:status AS text), status), "
            "rejection_code = CASE WHEN CAST(:status AS text) IN ('rejected', 'paused', "
            "'disabled') THEN CAST(:reason AS text) WHEN CAST(:status AS text) = 'approved' "
            "THEN NULL ELSE rejection_code END, "
            # Moved back to the category it was submitted in (an appeal won) is no change.
            "category_changed_to = CASE WHEN CAST(:cat AS text) IS NULL "
            "THEN category_changed_to WHEN CAST(:cat AS text) = category THEN NULL "
            "ELSE CAST(:cat AS text) END, "
            "decided_at = CASE WHEN CAST(:status AS text) IS NULL THEN decided_at "
            "ELSE CAST(:at AS timestamptz) END, "
            "updated_at = now() "
            "WHERE account_id = :aid AND ((CAST(:mid AS text) IS NOT NULL "
            "AND meta_template_id = CAST(:mid AS text)) "
            "OR (name = :name AND language = :lang)) RETURNING status"
        ),
        params,
    )
    row = result.first()
    return str(row[0]) if row is not None else None


__all__ = [
    "BUSINESS_NAME_VARIABLE",
    "BUSINESS_PHONE_VARIABLE",
    "ENGLISH_VARIANTS",
    "FALLBACK_LANGUAGE",
    "MAX_TEMPLATES_PER_ACCOUNT",
    "MAX_VARIABLES",
    "META_STATUS",
    "STANDARD",
    "TEMPLATE_CHECK_JOB",
    "StandardTemplate",
    "StatusUpdate",
    "apply_status_update",
    "blanks",
    "check_template",
    "client_template_languages",
    "insert_template",
    "map_meta_status",
    "refuse_duplicate",
    "seed_standard",
    "standard_for",
    "standard_languages",
    "submit",
]
