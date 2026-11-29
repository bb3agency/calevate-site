"""Draft a business's lead fields ONCE, from what the platform knows about it.

Founder decision 15 (10 Oct 2026): a business that fits no known type gets its business
fields drafted by AI from everything known about it at that point — its profile, services,
FAQs, booking rules, knowledge titles and what its agents do — and never again. The owner
keeps the drafted fields one by one before any agent gets them (D-821), and
edits them freely afterwards.

Enqueued through the outbox by `agents/lead_fields.request_draft`, in the transaction that
queued the `lead_field_drafts` row. One request on the dashboard AI ladder
(`script_assist.ask_json`) and no job retry: a failed draft marks the row `failed` with a
code, and the client or an operator asks again.

WHAT THE MODEL SEES. Only the business's own words about itself (the class
`workers/script_assist` serves), never a caller, a lead or a transcript. It still passes
through `redact()` first, because a business types its own phone numbers and addresses
into FAQs and booking rules and the draft needs none of them. Nothing of it is logged
(hard rule 6).

WHAT IT COSTS. One completion per business, ever. Recorded on the tenant's ledger under
`billing.models.ASSIST_FEATURE_LEAD_FIELDS` at our cost through `crm/assist.meter_assist`
(hard rule 7), and absorbed: it never counts against the client's AI allowance.
"""

from __future__ import annotations

import json
import re
from typing import Any, Final, cast
from uuid import UUID

from calevate_shared.business_frame import BUSINESS_KIND
from calevate_shared.extraction import (
    ExtractionField,
    FieldType,
    call_level_detail,
    is_phone_field,
)
from calevate_shared.lead_fields import CORE_KEYS, CORE_LEAD_FIELDS, OUTPUT_KEYS, core_meaning
from sqlalchemy import text

from apps.api.agents.assist_leg import account_assist_leg
from apps.api.agents.draft_checks import (
    asks_sensitive,
    carries_personal_data,
    distinct,
    is_filler,
    normalise,
    same_detail,
    too_wordy,
)
from apps.api.agents.extraction_routes import (
    MAX_ENUM_VALUE_LEN,
    MAX_LABEL_LEN,
    MAX_REASON_LEN,
)
from apps.api.agents.lead_fields import business_type_label, has_standard_set, standard_fields
from apps.api.billing.ai_quota import new_assist_ref
from apps.api.billing.models import ASSIST_FEATURE_LEAD_FIELDS
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.crm import assist as crm_assist
from apps.api.crm.columns import FIXED_KEYS
from apps.api.db.session import tenant_session
from apps.api.tenancy.business_profile import load_profile
from apps.workers.extraction import SpentRefusalError, TenantModelLeg
from apps.workers.redaction import redact
from apps.workers.script_assist import (
    ANSWER_UNUSABLE_CODE,
    JsonAnswer,
    UnusableAnswerError,
    ask_json,
)

log = get_logger(__name__)

#: The ARQ name; `agents/lead_fields.DRAFT_JOB` is the enqueue side's spelling.
JOB_NAME: Final = "draft_lead_fields"

#: Nobody is waiting on this, but a hung provider must not hold a worker slot.
DRAFT_TIMEOUT_S: Final = 45.0
#: A draft is at most `MAX_DRAFTED_FIELDS` short objects; this only fires on a runaway.
DRAFT_MAX_TOKENS: Final = 1500
#: Enough to be useful, few enough that the client reads every one.
MAX_DRAFTED_FIELDS: Final = 6
#: Fewer kept than this after the checks, with some dropped, and the model is asked once to
#: replace what was dropped; the prompt asks for at least this many.
MIN_DRAFTED_FIELDS: Final = 3
#: The business description handed to the model, in characters.
MAX_CONTEXT_CHARS: Final = 6000
#: The owner's brief inside it, so a long brief leaves room for the profile's own lines.
MAX_BRIEF_CONTEXT_CHARS: Final = 1500

_CORE_LABELS = ", ".join(f.label.lower() for f in CORE_LEAD_FIELDS)

#: The instruction. Pinned by `tests/lead_fields_test.py`: no repeat of the core, no
#: invented facts, nothing sensitive, short spoken-business vocabulary.
SYSTEM_PROMPT: Final = (
    "You choose the details an AI phone agent should write down after each call "
    f"for one {BUSINESS_KIND}. Every call already records: "
    f"{_CORE_LABELS}. Never repeat any of those. "
    f"Propose between 3 and {MAX_DRAFTED_FIELDS} more details that THIS business needs "
    "to follow up a caller, chosen from what it does for its callers and how it works. "
    "For each give: label (2 to 4 plain English words, as a column heading a business owner "
    "understands, naming the thing itself: 'Visit day', 'Budget range', 'Number of guests'; "
    "never a heading that fits any business, such as 'Customer details', 'Additional notes' "
    "or 'Other information'), type (one of text, number, bool, enum, date), reason (one sentence "
    "telling the note-taker exactly what to listen for in the caller's own words), "
    "required (true for at most one detail, the one every caller gives), and choices "
    "(2 to 6 short values, only when type is enum; otherwise an empty list). "
    "Each detail is something the caller SAYS: a day or time, a choice, an amount, a "
    "place, a name of a thing. Never a status, progress, outcome, result or goal detail: "
    "how far the call got and how it ended are already recorded from the agent's steps "
    "and outcomes, and a second copy disagrees with them. "
    "Type each by its answer: date for a day, number for a plain count or amount (say "
    "the unit in the label), enum for one of a few fixed choices, bool only for a clear "
    "yes/no the caller states, text only when the answer is free words. "
    "Never ask for a phone number, email, address proof, Aadhaar, PAN, bank or card "
    "details, passwords, religion, caste, or health conditions unless the business is "
    "itself a health business. Do not invent prices, products or services the "
    "description does not mention, and never put a phone number, email or person's name "
    "in a label, reason or choice. "
    'Return ONLY JSON: {"fields": [{"label": str, "type": str, "reason": str, '
    '"required": bool, "choices": [str]}]}.'
)

_DRAFT_SCHEMA: Final = {
    "type": "object",
    "properties": {
        "fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "type": {"type": "string", "enum": ["text", "number", "bool", "enum", "date"]},
                    "reason": {"type": "string"},
                    "required": {"type": "boolean"},
                    "choices": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["label", "type", "reason", "required", "choices"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["fields"],
    "additionalProperties": False,
}

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

#: What every call records already under these keys: the core, the fixed Leads columns and
#: the after-call reading ("Summary", "Sentiment"). A drafted label that keys to one of
#: them is that detail again.
_RECORDED_KEYS: Final = frozenset(CORE_KEYS) | frozenset(FIXED_KEYS) | frozenset(OUTPUT_KEYS)


def _key_for(label: str, taken: set[str]) -> str | None:
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    base = re.sub(r"^[^a-z]+", "", base)[:36].rstrip("_")
    if not base:
        return None
    key, n = base, 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    return key if _KEY_RE.match(key) else None


def fields_from_model(raw: dict[str, Any]) -> list[ExtractionField]:
    """The model's answer as fields the editor and the extractor accept, or fewer
    (`draft_fields` without the reasons)."""
    return draft_fields(raw)[0]


def draft_fields(raw: dict[str, Any]) -> tuple[list[ExtractionField], list[str]]:
    """The fields that can stand, and why each dropped item was dropped, by its position
    and a rule, never its text (`script_assist.REPAIR_NOTE`).

    Tolerant by design: a dropped item does not fail the draft. Dropped: anything that
    collides with the core or a fixed Leads column, a repeat of a detail already kept in
    other words (`draft_checks.same_detail`), a heading that fits any business or reads as a
    sentence, anything holding personal data, anything the extractor would treat as a phone
    field (the core already has one), and a judgement of the call (`call_level_detail`: a
    status, progress, outcome, result or goal). Every agent reads where its calls got to
    from its steps and how they ended from its outcomes, so such a field only restates them,
    and on the Rytu Khata call of 28 Nov 2026 "Installation Status" said "Not mentioned" of
    a step the step reading showed confirmed. Repeated choices are merged; an enum left with
    fewer than two becomes free text.
    """
    items = raw.get("fields")
    if not isinstance(items, list):
        return [], ["`fields` must be a list"]
    taken: set[str] = set(CORE_KEYS) | set(FIXED_KEYS) | set(OUTPUT_KEYS)
    labels_seen = {normalise(f.label) for f in CORE_LEAD_FIELDS}
    out: list[ExtractionField] = []
    problems: list[str] = []
    required_used = False
    for n, item in enumerate(items):
        if len(out) >= MAX_DRAFTED_FIELDS:
            break
        if not isinstance(item, dict):
            problems.append(f"fields[{n}]: not an object")
            continue
        label = " ".join(str(item.get("label", "")).split())[:MAX_LABEL_LEN]
        kind = str(item.get("type", "text"))
        reason = " ".join(str(item.get("reason", "")).split())[:MAX_REASON_LEN]
        choices = distinct(
            str(c)[:MAX_ENUM_VALUE_LEN] for c in (item.get("choices") or []) if str(c).strip()
        )[:6]
        why = _dropped_because(label, kind, reason, choices, labels_seen)
        if why is not None:
            problems.append(f"fields[{n}]: {why}")
            continue
        if kind == "enum" and len(choices) < 2:
            kind, choices = "text", []
        key = _key_for(label, taken)
        if key is None:
            problems.append(f"fields[{n}]: the label needs letters")
            continue
        required = bool(item.get("required")) and not required_used
        try:
            field = ExtractionField(
                key=key,
                label=label,
                type=cast(FieldType, kind),
                enum_values=choices if kind == "enum" else None,
                reason=reason,
                required=required,
            )
        except ValueError:
            problems.append(f"fields[{n}]: not a valid detail")
            continue
        if is_phone_field(field):
            problems.append(f"fields[{n}]: asks for a phone number, which every call records")
            continue
        if any(same_detail(field, kept) for kept in out):
            problems.append(f"fields[{n}]: records what an earlier detail records")
            continue
        taken.add(key)
        labels_seen.add(normalise(label))
        required_used = required_used or required
        out.append(field)
    return out, problems


def _dropped_because(
    label: str, kind: str, reason: str, choices: list[str], labels_seen: set[str]
) -> str | None:
    """Why one drafted detail cannot be offered, as a rule the model can act on; None when
    it can."""
    if not label:
        return "the label is empty"
    if kind not in ("text", "number", "bool", "enum", "date"):
        return "the type is not one of text, number, bool, enum, date"
    if call_level_detail(label):
        return "a status, progress, outcome, result or goal of the call, which is already read"
    if (
        core_meaning(label) is not None
        or normalise(label) in labels_seen
        or _key_for(label, set()) in _RECORDED_KEYS
    ):
        return "repeats a detail every call already records, or one already given"
    if is_filler(label):
        return "the label fits any business; name the thing this business records"
    if too_wordy(label):
        return "the label is longer than 2 to 4 words"
    if carries_personal_data(label, reason, *choices):
        return "holds a phone number, email or other personal data"
    if asks_sensitive(label):
        return "asks for an identity document, a bank or card detail, or a sensitive trait"
    return None


async def business_context(
    tenant_id: UUID, *, include_type: bool = True, include_agents: bool | None = None
) -> tuple[str, str | None]:
    """Everything known about the business, as one redacted description, and its type.

    `include_type=False` is the business-type suggestion's view (`workers/business_type`):
    it leaves out the type on file and the agents' names, because on an account given a
    type by default both were written from that default (a "Clinic receptionist") and would
    hand the model the answer being questioned. `include_agents` (default: as
    `include_type`) keeps the type, which is now always a person's choice (D-722), while
    leaving out the agents' names, for the company training.
    """
    if include_agents is None:
        include_agents = include_type
    async with tenant_session(tenant_id) as session:
        org = (
            await session.execute(
                text("SELECT name, vertical_template FROM organizations WHERE id = :tid"),
                {"tid": tenant_id},
            )
        ).first()
        profile = await load_profile(session, tenant_id=tenant_id)
        titles = (
            (
                await session.execute(
                    text(
                        "SELECT name FROM kb_sources WHERE status <> 'rejected' "
                        "ORDER BY created_at DESC LIMIT 30"
                    )
                )
            )
            .scalars()
            .all()
        )
        agents = (
            await session.execute(
                text(
                    "SELECT name, direction FROM agents WHERE deleted_at IS NULL "
                    "ORDER BY created_at LIMIT 10"
                )
            )
        ).all()
        # The owner's own description from "Meet your agent" (D-855): the richest thing we
        # know about the business, in their words.
        brief = (await session.execute(text("SELECT brief FROM first_runs LIMIT 1"))).scalar()
    name = str(org[0]) if org else ""
    vertical = None if org is None or org[1] is None else str(org[1])
    lines = [f"Business name: {name}"]
    if include_type:
        lines.append(f"Business type: {business_type_label(vertical)}")
    if brief:
        # Redacted whole, then cut: cut first, a phone number across the cut keeps too few
        # digits for `redact` to know it, and those reach the model unmasked.
        lines.append(f"In the owner's words: {brief_excerpt(str(brief))}")
    for item in profile.services[:40]:
        note = f" ({item.notes})" if item.notes else ""
        lines.append(f"Sells or offers: {item.name}{note}")
    for faq in profile.faqs[:15]:
        lines.append(f"Callers ask: {faq.question}")
    roles = sorted({p.role for p in profile.staff if p.role})
    if roles:
        lines.append("Staff roles: " + ", ".join(roles))
    if profile.booking_rules:
        lines.append(f"How orders or bookings are taken: {profile.booking_rules}")
    # The business's own facts under their own names (D-1071): what a step's outcome or a
    # starter's steps may quote as the business's.
    for fact in profile.facts:
        lines.append(f"{fact.label.lstrip('[') or 'Fact'}: {fact.value}")
    for branch in profile.branches[:5]:
        lines.append(f"Branch: {branch.label}")
    for fact in profile.facts[:20]:
        lines.append(f"{fact.label}: {fact.value}")
    for title in titles:
        lines.append(f"Knowledge on file: {title}")
    for agent_name, direction in agents if include_agents else []:
        job = "answers calls" if direction == "inbound" else "calls leads"
        lines.append(f"Phone agent '{agent_name}' {job}")
    description = redact("\n".join(" ".join(line.split()) for line in lines)).text
    return description[:MAX_CONTEXT_CHARS], vertical


def brief_excerpt(brief: str) -> str:
    """The owner's own description, redacted and then cut to its share of the context."""
    return redact(" ".join(brief.split())).text[:MAX_BRIEF_CONTEXT_CHARS]


def seed_lines(vertical: str | None) -> str:
    """The business type's standard set, offered to the model as a starting point only: a
    known type's usual details are a fair guess, and this business's own details decide
    which of them it keeps (two shops of one type rarely need the same ones)."""
    if not has_standard_set(vertical):
        return ""
    fields = ", ".join(
        f"{f.label} ({f.type})" for f in standard_fields(vertical) if f.key not in CORE_KEYS
    )
    if not fields:
        return ""
    return (
        "\nUsual details for this type of business, a starting point to keep, change or "
        f"drop as THIS business needs: {fields}"
    )


def _drafted_fields(raw: dict[str, Any]) -> list[ExtractionField] | None:
    """The fields, or None when nothing usable came back, so the ladder's next leg gets its
    chance. When the checks dropped some and fewer than `MIN_DRAFTED_FIELDS` stand, the
    model is told which and why, once (`ask_json`'s repair); after that `_salvaged` keeps
    whatever stood. One clean field is a usable answer: nothing was wrong with it."""
    kept, problems = draft_fields(raw)
    if problems and len(kept) < MIN_DRAFTED_FIELDS:
        raise UnusableAnswerError("; ".join(problems))
    return kept or None


def _salvaged(raw: dict[str, Any]) -> list[ExtractionField] | None:
    return fields_from_model(raw) or None


async def _draft(
    description: str, tenant_leg: TenantModelLeg | None
) -> JsonAnswer[list[ExtractionField]]:
    """The fields, on the dashboard AI ladder every assist uses (`script_assist.ask_json`):
    the account's Gemini leg or Azure, then the disclosed standby. Raises the ladder's
    refusal when nothing answered usefully."""
    return await ask_json(
        description,
        SYSTEM_PROMPT,
        parse=_drafted_fields,
        salvage=_salvaged,
        azure_format={
            "type": "json_schema",
            "json_schema": {"name": "lead_fields_draft", "strict": True, "schema": _DRAFT_SCHEMA},
        },
        tenant_leg=tenant_leg,
        max_tokens=DRAFT_MAX_TOKENS,
        temperature=0.2,
        timeout_s=DRAFT_TIMEOUT_S,
        health_leg="lead_fields",
    )


async def _store(tenant_id: UUID, answer: JsonAnswer[list[ExtractionField]]) -> bool:
    """Meter the answer and store the draft in ONE transaction, so a failed store charges
    nothing. False when the claim is no longer ours (read as dead and asked for again)."""
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text(
                    "UPDATE lead_field_drafts SET status = 'done', "
                    "fields = CAST(:fields AS jsonb), model = :model, error_code = NULL, "
                    "completed_at = now(), updated_at = now() WHERE status = 'running' "
                    "RETURNING id"
                ),
                {
                    "fields": json.dumps([f.model_dump() for f in answer.value]),
                    "model": answer.model,
                },
            )
        ).first()
        if stored is None:
            return False
        await crm_assist.meter_earlier(
            session, tenant_id=tenant_id, earlier=answer.earlier, feature=ASSIST_FEATURE_LEAD_FIELDS
        )
        await crm_assist.meter_assist(
            session,
            tenant_id=tenant_id,
            ref=new_assist_ref(),
            result=answer,
            feature=ASSIST_FEATURE_LEAD_FIELDS,
            model=answer.model,
        )
    return True


async def _refused(tenant_id: UUID, refused: ProblemError) -> str:
    """Meter what a refused draft spent, and the error code the draft row records:
    `no_draft` when a model answered but nothing usable came back, else `no_provider`."""
    async with tenant_session(tenant_id) as session:
        await crm_assist.meter_refusal(
            session, tenant_id=tenant_id, refusal=refused, feature=ASSIST_FEATURE_LEAD_FIELDS
        )
    answered = isinstance(refused, SpentRefusalError) or refused.code == ANSWER_UNUSABLE_CODE
    return "no_draft" if answered else "no_provider"


async def _fail(tenant_id: UUID, code: str) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE lead_field_drafts SET status = 'failed', error_code = :code, "
                "completed_at = now(), updated_at = now() WHERE status = 'running'"
            ),
            {"code": code},
        )


async def draft_lead_fields(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Claim the queued draft, ask the model once, store and apply what came back."""
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    async with tenant_session(tenant_id) as session:
        claimed = (
            await session.execute(
                text(
                    "UPDATE lead_field_drafts SET status = 'running', updated_at = now() "
                    "WHERE status = 'queued' RETURNING id"
                )
            )
        ).first()
    if claimed is None:
        # Already drafted, or claimed by an earlier delivery of this message.
        return "not_queued"

    try:
        description, vertical = await business_context(tenant_id)
        async with tenant_session(tenant_id) as session:
            tenant_leg = await account_assist_leg(session)
        try:
            answer = await _draft(description + seed_lines(vertical), tenant_leg)
        except ProblemError as refused:
            await _fail(tenant_id, await _refused(tenant_id, refused))
            return "failed"
        if not await _store(tenant_id, answer):
            return "not_running"
    except Exception:
        log.exception("lead_fields_draft_crashed", extra={"tenant_id": str(tenant_id)})
        await _fail(tenant_id, "draft_crashed")
        return "failed"
    # It reaches no agent until the owner keeps it, field by field (D-821,
    # `lead_fields.review_draft`).
    log.info(
        "lead_fields_drafted",
        extra={"tenant_id": str(tenant_id), "fields": len(answer.value)},
    )
    return "done"


__all__ = [
    "JOB_NAME",
    "SYSTEM_PROMPT",
    "brief_excerpt",
    "business_context",
    "draft_fields",
    "draft_lead_fields",
    "fields_from_model",
]
