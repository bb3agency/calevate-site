"""Ops > Call lines: the founder writes what our own call loop says on its own account (D-1101).

    GET /v1/ops/voice-lines                    every line in every language: what is said now and
                                                where it comes from
    PUT /v1/ops/voice-lines/{line}/{language}  save one line, or put the shipped one back (null);
                                                step-up `change_voice_line:<line>:<language>`

The lines are the keys of `calevate_shared/voice_lines.json`. A save is a revision beside the call
words' (`call_words_store`), reaches each API process within its poll, and is sent to a call when
the call opens, so the next call says it. A caller hears it word for word, so it takes the
step-up gate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from calevate_shared import voice_lines
from calevate_shared.languages import Language, built_languages
from calevate_shared.voice_lines import LineKey, LineSource
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.languages import client_language_tags
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.stepup import StepUpGate
from apps.api.ops import call_words_store as store

router = APIRouter(prefix="/v1/ops/voice-lines", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
LinesOperator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]
LanguageTag = Annotated[str, Path(max_length=16, pattern=r"^[a-z]{2,3}-[A-Z]{2}$")]


def change_confirmation(line: str, language: str) -> str:
    """The step-up string, bound to the line and the language."""
    return f"change_voice_line:{line}:{language}"


class VoiceLineOut(BaseModel):
    """One line in one language."""

    model_config = ConfigDict(extra="forbid")

    language: str
    language_name: str
    #: What a caller in this language hears now.
    said: str
    #: "written" by the founder, "shipped" with the product, "draft" for a machine's draft of it,
    #: or "missing": nobody wrote it in this language, and `said` is the English line.
    source: LineSource
    #: Clients may have an agent in this language, so a caller can hear the line.
    offered: bool
    #: The founder is asked for it: offered, and a draft or missing.
    waiting: bool
    changed_at: datetime | None
    #: The step-up string `PUT` needs.
    confirmation: str


class VoiceLineGroupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line: LineKey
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


def _line(
    line: LineKey, row: Language, revisions: dict[str, store.Revision], offered: bool
) -> VoiceLineOut:
    now = voice_lines.said(line, row.bcp47, written=store.written_lines(revisions))
    revision = revisions.get(store.line_key(line, row.bcp47))
    return VoiceLineOut(
        language=row.bcp47,
        language_name=row.english_name,
        said=now.text,
        source=now.source,
        offered=offered,
        waiting=offered and now.source in ("draft", "missing"),
        changed_at=revision.created_at if revision is not None else None,
        confirmation=change_confirmation(line, row.bcp47),
    )


async def _view(session: AsyncSession) -> VoiceLinesOut:
    revisions = await store.latest(session)
    offered = set(client_language_tags())
    groups = [
        VoiceLineGroupOut(
            line=line,
            use=voice_lines.use(line),
            languages=[
                _line(line, row, revisions, row.bcp47 in offered) for row in built_languages()
            ],
        )
        for line in voice_lines.LINE_KEYS
    ]
    return VoiceLinesOut(
        waiting=sum(row.waiting for group in groups for row in group.languages),
        max_chars=voice_lines.MAX_LINE_CHARS,
        lines=groups,
    )


@router.get(
    "",
    response_model=VoiceLinesOut,
    summary="What our own call loop says on its own account, in every language",
    openapi_extra=permission_meta("ops:manage"),
)
async def list_voice_lines(session: GlobalSession, _operator: LinesOperator) -> VoiceLinesOut:
    return await _view(session)


@router.put(
    "/{line}/{language}",
    response_model=VoiceLinesOut,
    summary="Save one line of our own call loop, or put the shipped one back (step-up, audited)",
    description=(
        "The line as the caller hears it, in the language's own letters, or null for the shipped "
        "one. The next call says it, without a deploy. Requires "
        "`X-Confirm-Action: change_voice_line:<line>:<language>`."
    ),
    openapi_extra=permission_meta("ops:manage"),
)
async def change_voice_line(
    payload: VoiceLineIn,
    session: GlobalSession,
    request: Request,
    principal: LinesOperator,
    line: LineKey,
    language: LanguageTag,
    step_up: StepUpGate,
    tasks: BackgroundTasks,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> VoiceLinesOut:
    if language not in {row.bcp47 for row in built_languages()}:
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


__all__ = ["change_confirmation", "router"]
