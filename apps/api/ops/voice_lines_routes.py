"""Ops > How agents speak, Lines callers hear: the founder writes the fixed lines agents say, and
what our own call loop says when something goes wrong (D-1119).

    GET /v1/ops/voice-lines                    every line in every language: what is said now and
                                                where it comes from
    PUT /v1/ops/voice-lines/{line}/{language}  save one line, or put the shipped one back (null);
                                                step-up `change_voice_line:<line>:<language>`

Two kinds, one list. The agents' lines (`spoken_lines.AgentLineKey`: the hand-over and the
questions to a quiet caller) are written into each agent when it is published, so a save queues a
platform live-apply. The loop's own (`voice_lines.LineKey`) are sent when a call opens, so the next
call says them. The AI and recording notices, and everything joined to them, are not on this
screen and cannot be changed through these routes.

A save is a revision beside the call words' (`call_words_store`) and reaches each API process
within its poll. A caller hears it word for word, so it takes the step-up gate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared import spoken_lines, voice_lines
from whyb_shared.config import OWN_KEY_ENGINES
from whyb_shared.languages import Language, built_languages
from whyb_shared.spoken_lines import AgentLineKey
from whyb_shared.voice_lines import ENGLISH, LineKey, LineSource

from apps.api.agents.languages import client_language_tags
from apps.api.agents.live_apply import queue_live_apply
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.ops import call_words_store as store

router = APIRouter(prefix="/v1/ops/voice-lines", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
LinesOperator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]
LanguageTag = Annotated[str, Path(max_length=16, pattern=r"^[a-z]{2,3}-[A-Z]{2}$")]


#: Every line the screen holds: the agents' and the loop's own.
CallLineKey = AgentLineKey | LineKey


def change_confirmation(line: str, language: str) -> str:
    """The step-up string, bound to the line and the language."""
    return f"change_voice_line:{line}:{language}"


class VoiceLineOut(BaseModel):
    """One line in one language."""

    model_config = ConfigDict(extra="forbid")

    language: str
    language_name: str
    #: What a caller in this language hears now; empty where the voice platform asks in its own
    #: words.
    said: str
    #: "written" by the founder, "shipped" with the product, "draft" for a machine's draft of it,
    #: "missing": nobody wrote it in this language, and `said` is the English line, or "platform":
    #: nobody did, and the voice platform asks in the caller's language.
    source: LineSource
    #: A machine's draft nobody hears, to start from.
    draft: str | None
    #: Clients may have an agent in this language, so a caller can hear the line.
    offered: bool
    #: The founder is asked for it: offered, and a draft or missing.
    waiting: bool
    changed_at: datetime | None
    #: Other words decided in the language review, which callers hear once it is published.
    decided: str | None
    #: The step-up string `PUT` needs.
    confirmation: str


class VoiceLineGroupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line: CallLineKey
    #: "agents": written into each agent, so a save republishes the live ones. "loop": said by our
    #: own call loop when something goes wrong, from the next call.
    said_by: Literal["agents", "loop"]
    #: When it is said.
    use: str
    languages: list[VoiceLineOut]


class VoiceLinesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: How many lines wait for the founder's words.
    waiting: int
    #: The longest a line may be.
    max_chars: int
    lines: list[VoiceLineGroupOut]


class VoiceLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The line as the caller hears it; null puts the shipped one back.
    text: str | None = Field(max_length=1000)


def agents_line(line: CallLineKey) -> AgentLineKey | None:
    return next((key for key in spoken_lines.AGENT_LINE_KEYS if key == line), None)


def _loops(line: CallLineKey) -> LineKey | None:
    return next((key for key in voice_lines.LINE_KEYS if key == line), None)


def line_use(line: CallLineKey) -> str:
    mine = _loops(line)
    if mine is not None:
        return voice_lines.use(mine)
    theirs = agents_line(line)
    assert theirs is not None
    return spoken_lines.said_when(theirs)


def line_languages(line: CallLineKey) -> tuple[Language, ...]:
    """The languages a line is written in. The last resort for a quiet caller is English by
    definition: it is asked when nothing is written in theirs."""
    rows = built_languages()
    return tuple(r for r in rows if r.bcp47 == ENGLISH) if line == "still_on_call" else rows


def line_row(
    line: CallLineKey, row: Language, revisions: dict[str, store.Revision], offered: bool
) -> VoiceLineOut:
    written = store.written_lines(revisions)
    draft: str | None = None
    mine, theirs = _loops(line), agents_line(line)
    if mine is not None:
        now = voice_lines.said(mine, row.bcp47, written=written)
    else:
        assert theirs is not None
        now = voice_lines.agent_line(
            theirs,
            row.bcp47,
            written=written,
            platform_asks=get_settings().engine not in OWN_KEY_ENGINES,
        )
        offer = spoken_lines.drafts(theirs).get(row.bcp47)
        if offer and voice_lines.problem(row.bcp47, offer) is None:
            draft = str(offer)
    revision = revisions.get(store.line_key(line, row.bcp47))
    decision = store.line_decision(revisions, line, row.bcp47)
    decided = str(decision.value["text"]) if decision is not None else now.text
    return VoiceLineOut(
        language=row.bcp47,
        language_name=row.english_name,
        said=now.text,
        source=now.source,
        draft=draft,
        offered=offered,
        waiting=offered and now.source in ("draft", "missing"),
        changed_at=revision.created_at if revision is not None else None,
        decided=decided if decided != now.text else None,
        confirmation=change_confirmation(line, row.bcp47),
    )


async def _view(session: AsyncSession) -> VoiceLinesOut:
    revisions = await store.latest(session)
    offered = set(client_language_tags())
    groups = [
        VoiceLineGroupOut(
            line=line,
            said_by="agents" if agents_line(line) else "loop",
            use=line_use(line),
            languages=[
                line_row(line, row, revisions, row.bcp47 in offered) for row in line_languages(line)
            ],
        )
        for line in (*spoken_lines.AGENT_LINE_KEYS, *voice_lines.LINE_KEYS)
    ]
    return VoiceLinesOut(
        waiting=sum(row.waiting for group in groups for row in group.languages),
        max_chars=voice_lines.MAX_LINE_CHARS,
        lines=groups,
    )


@router.get(
    "",
    response_model=VoiceLinesOut,
    summary="The fixed lines agents and our own call loop say, in every language",
    openapi_extra=permission_meta("ops:manage"),
)
async def list_voice_lines(session: GlobalSession, _operator: LinesOperator) -> VoiceLinesOut:
    return await _view(session)


@router.put(
    "/{line}/{language}",
    response_model=VoiceLinesOut,
    summary="Save one line callers hear, or put the shipped one back (step-up, audited)",
    description=(
        "The line as the caller hears it, in the language's own letters, or null for the shipped "
        "one. A line of our own call loop is said on the next call; a line of the agents' "
        "republishes every live agent with it. Requires "
        "`X-Confirm-Action: change_voice_line:<line>:<language>`."
    ),
    openapi_extra=permission_meta("ops:manage"),
)
async def change_voice_line(
    payload: VoiceLineIn,
    session: GlobalSession,
    request: Request,
    principal: LinesOperator,
    line: CallLineKey,
    language: LanguageTag,
    step_up: StepUpGate,
    tasks: BackgroundTasks,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> VoiceLinesOut:
    if language not in {row.bcp47 for row in line_languages(line)}:
        raise ProblemError.not_found("Language")
    step_up.require(x_confirm_action, change_confirmation(line, language))
    if principal.user_id is None:
        raise ProblemError(
            kind="auth",
            code="voice_line_actor_unknown",
            title="This session has no admin identity",
            detail="A change to a line has to be attributable to an operator.",
        )
    said = " ".join(payload.text.split()) if payload.text is not None else None
    if said is not None and (wrong := voice_lines.problem(language, said)) is not None:
        raise ProblemError(
            kind="validation",
            code="voice_line_invalid",
            title="That line cannot be said",
            detail=wrong,
        )
    key = store.line_key(line, language)
    current = (await store.latest(session)).get(key)
    if (current.value if current is not None else None) == said:
        raise ProblemError(
            kind="conflict",
            code="voice_line_unchanged",
            title="Nothing to save",
            detail="That is what callers already hear.",
        )
    revision = await store.add_revision(
        session, key=key, value=said, note=None, actor_id=principal.user_id
    )
    if agents_line(line):
        await queue_live_apply(
            session, scope="platform", reason=f"call_line:{line}", requested_by=principal.user_id
        )
    await write_audit(
        session,
        action="platform.voice_line_reset" if said is None else "platform.voice_line_changed",
        actor=principal,
        object_type="call_word_revisions",
        object_id=str(revision.seq),
        ip=client_request_ip(request),
        summary={"line": line, "language": language},
    )
    # This process uses the line at once; every other within its poll.
    tasks.add_task(store.refresh_call_words)
    return await _view(session)


__all__ = [
    "CallLineKey",
    "VoiceLineOut",
    "agents_line",
    "change_confirmation",
    "line_languages",
    "line_row",
    "line_use",
    "router",
]
