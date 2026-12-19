"""Ops > How agents speak: the review of one language, one item at a time (D-1137).

    GET  /v1/ops/speaking/{language}/review   everything to judge, in the order to judge it, with
                                               how often real calls used it
    POST /v1/ops/speaking/{language}/review   keep, change, remove or undo one item
    POST /v1/ops/speaking/{language}/hear     one line spoken in a voice agents use
    POST /v1/ops/speaking/{language}/suggest  up to three other ways to say one item

The decisions are the ones the spoken-style screen and Lines callers hear already make, kept in
the same two append-only tables: this module only puts them in one queue. They wait in the working
copy, so none takes the step-up gate; `POST /v1/ops/spoken-style/{language}/publish` is what
reaches callers, and it takes it.

Hear and Suggest cost money, so each runs only when pressed, says its price beforehand, and is
absent from the answer (and from the screen) where its key is not set up.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared import voice_lines
from whyb_shared.languages import find_language
from whyb_shared.spoken_style import (
    MAX_SHORT,
    EntryKind,
    default_entries,
    english_in_own_letters,
    style_for,
)

from apps.api.agents.assist_leg import dashboard_gemini_model
from apps.api.agents.engine_catalogue_routes import PREVIEW_RESPONSES
from apps.api.agents.hosted_voices import (
    HostedVoiceRow,
    offered_hosted_voices,
    speaks_here,
    studio_key_ready,
)
from apps.api.billing import rates
from apps.api.billing.ai_quota import new_assist_ref
from apps.api.billing.own_stack_costs import (
    GNANI_SPEECH_INR_PER_KCHAR,
    SARVAM_SPEECH_INR_PER_KCHAR,
)
from apps.api.billing.platform_ai import require_platform_ai
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.brand import SPOKEN_PRODUCT
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.crm import assist as crm_assist
from apps.api.db.session import untenanted_session
from apps.api.engine import get_engine
from apps.api.engine.catalogue import HostsVoices
from apps.api.engine.own_stack import PREVIEW_TEXT_MAX, clear_voice_of, gnani_voice_of
from apps.api.ops import call_words_store, line_review, spoken_usage
from apps.api.ops import spoken_style_routes as style
from apps.api.ops.hosted_voice_routes import sniff_preview_type
from apps.api.ops.spoken_style_routes import EntryOut, EntryValue
from apps.api.ops.voice_comparison import clip_identity
from apps.workers import spoken_suggest
from apps.workers.extraction import SpentRefusalError

log = get_logger(__name__)

router = APIRouter(prefix="/v1/ops/speaking", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Reviewer = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]
LanguageTag = Annotated[str, Path(max_length=16, pattern=r"^[a-z]{2,3}-[A-Z]{2}$")]

#: What the review asks about: the spoken-style entries and the fixed lines callers hear.
ItemKind = EntryKind | Literal["line"]
ASSIST_FEATURE_SPOKEN_SUGGEST: Final = "spoken_suggest"

#: The kinds whose value is words an agent says, so another wording can be offered. The rest are
#: instructions in English or a whole conversation.
SPOKEN_KINDS: Final[frozenset[str]] = frozenset({"line", "opening", "filler", "swap"})

_SLOT: Final = re.compile(r"\{([a-z_]+)\}")


class HeardOut(BaseModel):
    """On how many of the calls read agents used the words. For a swap, `calls` is the formal
    word and `instead` the spoken one that should replace it."""

    model_config = ConfigDict(extra="forbid")

    calls: int
    instead: int


class ReviewItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ItemKind
    key: str
    status: Literal["approved", "needs_review", "retired"]
    #: The words as they stand in the working copy; null when removed.
    value: EntryValue | None
    #: What callers get now; null when nothing published has it.
    before: EntryValue | None
    #: When it is said, in English, for a line or a filler.
    said_when: str | None
    #: Where a line's words come from (`voice_lines.LineSource`); null for everything else.
    source: voice_lines.LineSource | None
    #: A machine's draft of a line nobody wrote, to start from.
    draft: str | None
    #: A sentence of ours with the spoken word in it, for a swap.
    example: str | None
    #: Null when the calls could not be read, or the item is not words that can be counted.
    heard: HeardOut | None
    #: The newest decision, which an undo sends back.
    revision: int | None
    can_remove: bool


class ReviewProgressOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    left: int
    #: What publishing now would carry.
    kept: int
    changed: int
    removed: int


class HearHelpOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The voice that speaks, as clients know it.
    voice: str
    inr_per_character: Decimal


class SuggestHelpOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: What one press is expected to cost.
    about_inr: Decimal


class ReviewOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: str
    name: str
    items: list[ReviewItemOut]
    progress: ReviewProgressOut
    #: How many real calls the counts come from; null when they could not be read.
    calls_read: int | None
    calls_days: int
    #: Null where the help's key is not set up.
    hear: HearHelpOut | None
    suggest: SuggestHelpOut | None
    #: The longest a line callers hear may be.
    max_line_chars: int


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ItemKind
    key: str = Field(min_length=1, max_length=120)
    action: Literal["keep", "change", "remove", "undo"]
    #: The new words, for a change.
    value: EntryValue | None = None
    #: For an undo: the decision it takes back (`ReviewItemOut.revision`).
    revision: int | None = None


class DecisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ReviewItemOut
    progress: ReviewProgressOut


class HearIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=600)


class SuggestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ItemKind
    key: str = Field(min_length=1, max_length=120)


class SuggestionsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Offers only: none is saved until the reviewer keeps it as their own change.
    suggestions: list[str]
    cost_inr: Decimal


# --- the queue ----------------------------------------------------------------------------


def _from_entry(entry: EntryOut, tag: str) -> ReviewItemOut:
    value = entry.value or entry.published_value
    return ReviewItemOut(
        kind=entry.kind,
        key=entry.key,
        status=entry.status,
        value=entry.value,
        before=entry.published_value,
        said_when=(value.use or None) if value is not None and entry.kind == "filler" else None,
        source=None,
        draft=None,
        example=(
            _example(tag, value.spoken)
            if value is not None and value.spoken and entry.kind == "swap"
            else None
        ),
        heard=None,
        revision=entry.revision,
        can_remove=entry.kind not in style.REQUIRED,
    )


def _from_line(line: line_review.LineItem) -> ReviewItemOut:
    return ReviewItemOut(
        kind="line",
        key=line.line,
        status="approved" if line.approved else "needs_review",
        value=EntryValue(text=line.text),
        before=EntryValue(text=line.now.said),
        said_when=line.use,
        source=line.now.source,
        draft=line.now.draft,
        example=None,
        heard=None,
        revision=line.revision,
        # Something is always said there, so a line is rewritten, never taken away.
        can_remove=False,
    )


def _example(tag: str, spoken: str) -> str | None:
    """One sentence of ours that says `spoken` as a word of its own, the shortest there is."""
    if spoken.startswith("("):
        return None
    whole = re.compile(rf"(?<![\w\u0900-\u0d7f]){re.escape(spoken)}(?![\w\u0900-\u0d7f])")
    row = style_for(tag)
    said = [
        *(
            turn["text"]
            for entry in default_entries(tag)
            if entry.kind == "example"
            for turn in entry.value["turns"]
            if turn["speaker"] == "agent"
        ),
        *(
            turn.text
            for exchange in (row.prompt_examples if row is not None else ())
            for turn in exchange
            if turn.speaker == "agent"
        ),
    ]
    return min((s for s in said if s != spoken and whole.search(s)), key=len, default=None)


async def _items(session: AsyncSession, tag: str) -> tuple[style.LanguageOut, list[ReviewItemOut]]:
    view = await style.language_view(session, tag)
    lines = line_review.line_items(await call_words_store.latest(session), tag)
    return view, [
        *(_from_line(line) for line in lines),
        *(_from_entry(entry, tag) for entry in view.entries),
    ]


def _progress(view: style.LanguageOut, lines: list[line_review.LineItem]) -> ReviewProgressOut:
    waiting = [e for e in view.entries if e.unpublished]
    removed = sum(1 for e in waiting if e.value is None)
    kept = sum(1 for e in waiting if e.value is not None and e.value == e.published_value)
    moved = [line for line in lines if line.unpublished]
    kept_lines = sum(1 for line in moved if line.text == line.now.said)
    return ReviewProgressOut(
        total=view.review_total,
        left=view.review_left,
        kept=kept + kept_lines,
        changed=len(waiting) - removed - kept + len(moved) - kept_lines,
        removed=removed,
    )


def _phrases(item: ReviewItemOut) -> tuple[str | None, str | None]:
    """The words of an item as calls are searched for them: (its own, a swap's spoken form)."""
    now = item.value or item.before
    if now is None or item.kind not in SPOKEN_KINDS:
        return None, None
    if item.kind == "swap":
        return spoken_usage.phrase(now.formal or ""), spoken_usage.phrase(now.spoken or "")
    said = (item.before or now).text or ""
    return spoken_usage.phrase(said), None


#: What a caller is most likely to hear first: our fixed lines, the openings, the fillers, then
#: the swaps every agent's instructions carry.
_IMPORTANCE: Final[dict[str, int]] = {
    "line": 0,
    "opening": 1,
    "filler": 2,
    "swap": 4,
    "register": 5,
    "example": 6,
    "number_rule": 7,
    "punctuation": 8,
}


def _rank(item: ReviewItemOut) -> tuple[int, int, int]:
    """Words agents used on real calls first, the most used first; then what every caller hears;
    then the rest, each kind in the table's own order."""
    used = item.heard.calls + item.heard.instead if item.heard is not None else 0
    weight = _IMPORTANCE[item.kind]
    if item.kind == "swap" and item.value is not None and item.value.in_prompt:
        weight = 3
    return (0 if used else 1, -used, weight)


# --- the two paid helps ---------------------------------------------------------------------


async def _review_voice(
    session: AsyncSession, tag: str
) -> tuple[HostsVoices, HostedVoiceRow] | None:
    """The voice a line is played in: the one agents in this language spoke on most real calls
    while clients can still choose it, else the one a new agent starts with, else any on their
    list that speaks the language."""
    engine = get_engine()
    if not isinstance(engine, HostsVoices):
        return None
    studio = await studio_key_ready(engine)
    clear = bool((get_settings().sarvam_voice_api_key or "").strip())
    can = [
        row
        for row in await offered_hosted_voices(session, tenant_id=None)
        if speaks_here(engine.name, row.voice_id)
        and (studio if row.source == "byok" else clear)
        and (not row.languages or tag in row.languages)
    ]
    if not can:
        return None
    usage = await spoken_usage.language_usage(tag, ())
    spoke = usage.voices if usage is not None else {}
    standard = get_settings().default_agent_voice_id
    return engine, max(can, key=lambda r: (spoke.get(r.voice_id, 0), r.voice_id == standard))


def _inr_per_character(row: HostedVoiceRow) -> Decimal:
    """The provider's published price of one character: Sarvam's list or Gnani's for a Clear
    voice, Cartesia's past its monthly allowance for a Studio one. Shown before a press, never
    billed."""
    if row.source == "byok":
        return rates.CARTESIA_MARGINAL_TTS_INR_PER_10K_CHARS / 10_000
    if gnani_voice_of(row.vendor_id) is not None:
        return GNANI_SPEECH_INR_PER_KCHAR / 1000
    voice = clear_voice_of(row.vendor_id)
    dearest = max(SARVAM_SPEECH_INR_PER_KCHAR.values())
    per_thousand = SARVAM_SPEECH_INR_PER_KCHAR.get(voice.model, dearest) if voice else dearest
    return per_thousand / 1000


def _suggest_help() -> SuggestHelpOut | None:
    model = dashboard_gemini_model()
    if model is None or not (get_settings().gemini_api_key or "").strip():
        return None
    price = rates.llm_inr_per_ktok(model)
    cost = (
        price["in"] * spoken_suggest.ESTIMATED_TOKENS_IN
        + price["out"] * spoken_suggest.ESTIMATED_TOKENS_OUT
    ) / 1000
    return SuggestHelpOut(about_inr=cost)


def _filled(words: str) -> str:
    """A template as it would be heard: our own spoken name as the business, and the name a new
    agent starts with."""
    sample = {"business": SPOKEN_PRODUCT, "name": get_settings().default_agent_name.strip()}
    return _SLOT.sub(lambda slot: sample.get(slot.group(1), ""), words).strip()


# --- the routes -----------------------------------------------------------------------------


@router.get(
    "/{language}/review",
    response_model=ReviewOut,
    summary="One language's review: every item, the ones real calls used most first",
    description=(
        "The spoken-style entries and the fixed lines callers hear, as one queue. The call "
        "counts are numbers only, over agents' own words on the newest real calls."
    ),
    openapi_extra=permission_meta("ops:manage"),
)
async def read_review(
    session: GlobalSession, _operator: Reviewer, language: LanguageTag
) -> ReviewOut:
    tag = style.known_language(language)
    view, items = await _items(session, tag)
    phrases = {id(item): _phrases(item) for item in items}
    usage = await spoken_usage.language_usage(
        tag, {p for pair in phrases.values() for p in pair if p is not None}
    )
    if usage is not None:
        for item in items:
            own, instead = phrases[id(item)]
            if own is not None:
                item.heard = HeardOut(
                    calls=usage.said.get(own, 0),
                    instead=usage.said.get(instead, 0) if instead is not None else 0,
                )
    speaks = await _review_voice(session, tag)
    return ReviewOut(
        language=tag,
        name=view.name,
        items=sorted(items, key=_rank),
        progress=_progress(view, await _lines(session, tag)),
        calls_read=usage.calls if usage is not None else None,
        calls_days=spoken_usage.WINDOW_DAYS,
        hear=(
            HearHelpOut(voice=speaks[1].label, inr_per_character=_inr_per_character(speaks[1]))
            if speaks is not None
            else None
        ),
        suggest=_suggest_help(),
        max_line_chars=voice_lines.MAX_LINE_CHARS,
    )


async def _lines(session: AsyncSession, tag: str) -> list[line_review.LineItem]:
    return line_review.line_items(await call_words_store.latest(session), tag)


@router.post(
    "/{language}/review",
    response_model=DecisionOut,
    summary="Keep, change, remove or undo one item of a language's review (audited)",
    description=(
        "Writes the working copy only. Nothing reaches a caller until the language is published "
        "with `POST /v1/ops/spoken-style/{language}/publish`."
    ),
    openapi_extra=permission_meta("ops:manage"),
)
async def decide_item(
    decision: DecisionIn,
    session: GlobalSession,
    request: Request,
    principal: Reviewer,
    language: LanguageTag,
) -> DecisionOut:
    tag = style.known_language(language)
    if decision.kind == "line":
        await _decide_line(session, tag, decision, principal=principal, request=request)
    elif decision.action == "undo":
        await style.undo_change(
            session,
            tag=tag,
            kind=decision.kind,
            key=decision.key,
            revision=decision.revision,
            principal=principal,
            request=request,
        )
    else:
        actions: dict[str, style.EntryAction] = {
            "keep": "approve",
            "change": "edit",
            "remove": "retire",
        }
        await style.record_change(
            session,
            tag=tag,
            change=style.EntryChangeIn(
                kind=decision.kind,
                action=actions[decision.action],
                key=decision.key,
                value=decision.value,
            ),
            principal=principal,
            request=request,
        )
    view, items = await _items(session, tag)
    return DecisionOut(
        item=_find(items, decision.kind, decision.key),
        progress=_progress(view, await _lines(session, tag)),
    )


def _find(items: list[ReviewItemOut], kind: str, key: str) -> ReviewItemOut:
    found = next((i for i in items if i.kind == kind and i.key == key), None)
    if found is None:
        raise ProblemError.not_found("Review item")
    return found


async def _decide_line(
    session: AsyncSession,
    tag: str,
    decision: DecisionIn,
    *,
    principal: Principal,
    request: Request,
) -> None:
    if principal.user_id is None:
        raise style.no_actor()
    await style.lock_language(session, tag)
    line = next((i for i in await _lines(session, tag) if i.line == decision.key), None)
    if line is None:
        raise ProblemError.not_found("Line")
    if decision.action == "undo":
        seq = await line_review.undo(
            session,
            line=line.line,
            tag=tag,
            revision=decision.revision,
            actor_id=principal.user_id,
        )
        if seq is None:
            raise style.changed_since()
    else:
        words = line.text
        if decision.action == "remove":
            raise _invalid("A caller always hears something here. Change the line instead.")
        if decision.action == "change":
            words = " ".join(((decision.value.text if decision.value else None) or "").split())
            if (wrong := voice_lines.problem(tag, words)) is not None:
                raise _invalid(wrong)
        seq = await line_review.decide(
            session,
            line=line.line,
            tag=tag,
            text=words,
            kept=words == line.now.said,
            actor_id=principal.user_id,
        )
    await write_audit(
        session,
        action=f"platform.voice_line_review_{decision.action}",
        actor=principal,
        object_type="call_word_revisions",
        object_id=str(seq),
        ip=client_request_ip(request),
        summary={"line": line.line, "language": tag},
    )


def _invalid(detail: str) -> ProblemError:
    return ProblemError(
        kind="validation",
        code="voice_line_invalid",
        title="That line cannot be said",
        detail=detail,
    )


@router.post(
    "/{language}/hear",
    response_class=Response,
    summary="Hear one line in a voice agents use in this language",
    description=(
        "Spoken on our own voice key, which the provider charges per character, and kept: the "
        "same words in the same voice are never paid for twice. `{business}` and `{name}` are "
        "said as sample names."
    ),
    responses=PREVIEW_RESPONSES,
    openapi_extra=permission_meta("ops:manage"),
)
async def hear_line(
    payload: HearIn, session: GlobalSession, _operator: Reviewer, language: LanguageTag
) -> Response:
    from apps.workers.storage import read_voice_preview, store_voice_preview, voice_preview_key

    tag = style.known_language(language)
    speaks = await _review_voice(session, tag)
    if speaks is None:
        raise ProblemError(
            kind="business_rule",
            code="speaking_voice_unavailable",
            title="No voice can say this yet",
            detail="No voice on offer speaks this language with a key that is set up.",
            remediation="Add one on Ops, Voices.",
        )
    engine, row = speaks
    words = _filled(payload.text)
    if not words or len(words) > PREVIEW_TEXT_MAX:
        raise ProblemError(
            kind="validation",
            code="speaking_line_length",
            title="That line cannot be played",
            detail=f"Play a line of 1 to {PREVIEW_TEXT_MAX} letters.",
        )
    key = voice_preview_key(clip_identity(row.provider, row.vendor_id, tag, words))
    held = await read_voice_preview(key)
    kind = sniff_preview_type(held) if held is not None else None
    if held is None or kind is None:
        audio = await engine.preview_own_key_voice(voice_id=row.vendor_id, text=words, language=tag)
        held, kind = audio.data, sniff_preview_type(audio.data)
        if kind is None:
            raise ProblemError(
                kind="business_rule",
                code="speaking_audio_unplayable",
                title="The voice sent sound we cannot play",
                detail="The clip it returned is not MP3 or WAV audio.",
                remediation="Try again in a minute.",
            )
        await store_voice_preview(key=key, data=held, content_type=kind)
        log.info(
            "speaking_line_spoken",
            extra={"language": tag, "voice_id": row.voice_id, "characters": len(words)},
        )
    return Response(
        content=held,
        media_type=kind,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


def _writing_rule(tag: str, kind: ItemKind) -> str:
    row = find_language(tag)
    name = row.english_name if row is not None else tag
    if kind == "line" or tag.split("-")[0] in english_in_own_letters():
        return f"Every word in {name} letters, English words too. One plain line, no marks."
    return f"{name} words in {name} letters, English words in English letters. One plain line."


def _suggestion_problem(tag: str, item: ReviewItemOut, words: str) -> Callable[[str], str | None]:
    """What keeps an offer off the screen: words the review itself would refuse to save, or a
    slot lost on the way."""
    slots = sorted(_SLOT.findall(words))
    limit = MAX_SHORT if item.kind in ("swap", "filler") else voice_lines.MAX_LINE_CHARS

    def problem(said: str) -> str | None:
        if item.kind == "line":
            return voice_lines.problem(tag, said)
        if len(said) > limit:
            return "too long"
        return None if sorted(_SLOT.findall(said)) == slots else "slots"

    return problem


@router.post(
    "/{language}/suggest",
    response_model=SuggestionsOut,
    summary="Up to three other natural ways to say one item (our own AI spend)",
    description=(
        "Our Gemini, asked with the line and nothing about any client or caller. The answer is "
        "an offer: nothing is saved."
    ),
    openapi_extra=permission_meta("ops:manage"),
)
async def suggest_item(
    payload: SuggestIn, principal: Reviewer, language: LanguageTag
) -> SuggestionsOut:
    tag = style.known_language(language)
    if principal.user_id is None:
        raise style.no_actor()
    async with untenanted_session() as session:
        item = _find((await _items(session, tag))[1], payload.kind, payload.key)
        await require_platform_ai(session)
    now = item.value or item.before
    words = ((now.spoken if item.kind == "swap" else now.text) or "") if now is not None else ""
    if item.kind not in SPOKEN_KINDS or not words or words.startswith("("):
        raise ProblemError(
            kind="validation",
            code="speaking_nothing_to_suggest",
            title="There is nothing to suggest here",
            detail="Suggestions are for words an agent says.",
        )
    if item.source == "missing" and item.draft:
        words = item.draft
    try:
        answer = await spoken_suggest.suggest_words(
            words=words,
            language=tag,
            said_when=_said_when(item),
            rule=_writing_rule(tag, item.kind),
            instead_of=(now.formal or "") if item.kind == "swap" and now is not None else "",
            problem=_suggestion_problem(tag, item, words),
        )
    except SpentRefusalError as refused:
        await _meter(principal.user_id, refused.earlier)
        raise
    cost = await _meter(principal.user_id, [*answer.earlier, answer])
    return SuggestionsOut(suggestions=answer.value, cost_inr=cost)


def _said_when(item: ReviewItemOut) -> str:
    if item.kind == "opening":
        return "The first thing the agent says on a call."
    if item.kind == "swap":
        return "Inside a sentence, as one word or phrase of it."
    return item.said_when or "A short spoken reaction inside a reply."


async def _meter(admin_id: UUID, paid: Sequence[crm_assist.MeterableAssist]) -> Decimal:
    """Put every paid turn on the platform's AI ledger at its own model; their cost together."""
    total = Decimal(0)
    async with untenanted_session() as session:
        for turn in paid:
            metered = await crm_assist.meter_platform_assist(
                session,
                admin_user_id=admin_id,
                viewing_tenant_id=None,
                ref=new_assist_ref(),
                result=turn,
                feature=ASSIST_FEATURE_SPOKEN_SUGGEST,
                model=getattr(turn, "model", None),
            )
            total += metered.cost_inr
    return total


__all__ = ["router"]
