"""The client's own caller-notice draft (LEGAL-SURFACE F-8, D-179).

    GET /v1/compliance/caller-notice

DPDP Rule 3 wants an ITEMISED description of the personal data collected, and for a
WHYB Voice client that list is their extraction schema — which only we hold. This hands it
back in the shape the rule asks for, as a draft for their counsel. The reasoning, and
everything it deliberately refuses to do, is in `compliance/caller_notice.py`; this module
is the surface.

Four shapes, and each one is the same decision the erasure surfaces next door made:

- **`org:read`, not `org:manage`.** Reading your own configuration back is not changing
  it, and `org:manage` is in `MUTATING_PERMISSIONS`, so requiring it would hide this from
  the read-only "view as client" session (D-22) that support is in when a client rings
  asking how to write their privacy notice. That is the call this exists for.
- **A GET, unlike the erasure and export surfaces.** Those are keyed by a phone number, so
  a GET would write personal data into access logs, proxy logs and browser history (hard
  rule 6). This response is about the ACCOUNT's configuration and carries no caller's
  data — no number, no transcript, no extracted value, only field labels the client wrote
  themselves.
- **Not audited.** Same reason the erasure status read is not: it discloses no personal
  data, it is a screen a client may reload, and an audit chain that grows a row per page
  view stops being readable.
- **A 200 on an empty account.** A client with no published agent still gets the draft,
  with the inherent items a phone call always collects and their retention rows. "You have
  not launched yet" is not an answer to "what will I be collecting?" — and the wizard's
  last step is exactly where somebody asks.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.caller_notice import DRAFT_WARNING, build_caller_notice
from apps.api.compliance.privacy_notice import (
    NOTICE_LANGUAGES,
    build_short_notice,
    disclaimer,
    notice_language_name,
)
from apps.api.core.auth import requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta

router = APIRouter(prefix="/v1/compliance/caller-notice", tags=["compliance"])

# The `Annotated` alias form rather than a `Depends()` default: B008 is waived only for
# `**/routes.py`, and this module is `caller_notice_routes.py` — same situation and same
# resolution as `deletion_routes.py`.
Session = Annotated[AsyncSession, Depends(db)]
NoticeReader = Annotated[Principal, Depends(requires("org:read"))]


class CollectedItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    what: str
    why: str


class RetentionLineOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    what: str
    days: int


class CallerNoticeOut(BaseModel):
    """The draft, structured and rendered.

    Both halves ship on purpose: a screen renders the structure into its own layout, and
    `notice_markdown` is what a client actually pastes into their website. Rebuilding the prose on
    the client side would put the wording — the part counsel reviews — outside the thing
    that was reviewed.
    """

    model_config = ConfigDict(extra="forbid")

    #: Repeated in the response AND inside the document itself. A disclaimer that lives
    #: only in the envelope does not travel with the document once it is copied out.
    disclaimer: str
    collected: list[CollectedItemOut]
    retention: list[RetentionLineOut]
    #: Named, not counted: with an announcement switched off, the client's own notice is
    #: where the obligation lands, and they need to know which agent it is.
    ai_disclosure_off: list[str]
    recording_notice_off: list[str]
    open_questions: list[str]
    #: `notice_markdown`, never `text`: `text` is this repository's word for a transcript
    #: turn and `scripts/check_redaction_exposure.py` refuses it on a response schema.
    #: This document carries no caller's data, but the guard reads NAMES — and a
    #: per-field exemption would be a hole with a comment on it.
    notice_markdown: str


@router.get(
    "",
    response_model=CallerNoticeOut,
    openapi_extra=permission_meta("org:read"),
    summary="A draft of the privacy notice you owe your own callers",
    description=(
        "Indian data-protection law requires you to tell your callers, item by item, "
        "what you collect from them and how long you keep it. For a WHYB Voice account "
        "that list is the fields your agents capture, your retention settings and your "
        "announcement settings — which live here. This generates a DRAFT from them, "
        "with blanks marked where only you can answer. It is not legal advice and must "
        "be reviewed by your own advocate before you publish it."
    ),
)
async def read_caller_notice(session: Session, principal: NoticeReader) -> CallerNoticeOut:
    assert principal.tenant_id is not None
    draft = await build_caller_notice(session, tenant_id=principal.tenant_id)
    return CallerNoticeOut(
        disclaimer=DRAFT_WARNING,
        collected=[CollectedItemOut(what=item.what, why=item.why) for item in draft.collected],
        retention=[RetentionLineOut(what=line.what, days=line.days) for line in draft.retention],
        ai_disclosure_off=draft.ai_disclosure_off,
        recording_notice_off=draft.recording_notice_off,
        open_questions=draft.open_questions,
        notice_markdown=draft.markdown,
    )


class NoticeLanguageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The base language code the notice is keyed by ("en", "te").
    code: str
    #: Its English name ("Telugu").
    name: str


class ShortNoticeOut(BaseModel):
    """The short notice in one language (D-943). Same blanks as the full draft."""

    model_config = ConfigDict(extra="forbid")

    language: str
    disclaimer: str
    notice_markdown: str
    #: Every language the short notice can be read in, English first.
    languages: list[NoticeLanguageOut]


@router.get(
    "/short",
    response_model=ShortNoticeOut,
    openapi_extra=permission_meta("org:read"),
    summary="The short privacy notice for your callers, in English or another language",
    description=(
        "A one-page notice built from the same settings as the full draft, to put on your "
        "website or send to a customer. Every language but English is machine-drafted; have "
        "it checked. Not legal advice. `languages` lists the languages it can be read in."
    ),
)
async def read_short_notice(
    session: Session,
    principal: NoticeReader,
    language: Annotated[str, Query(max_length=8)] = "en",
) -> ShortNoticeOut:
    assert principal.tenant_id is not None
    if language not in NOTICE_LANGUAGES:
        raise ProblemError.business_rule(
            "notice_language_unavailable",
            "The short notice is not written in that language yet.",
            remediation="Choose one of: "
            + ", ".join(notice_language_name(code) for code in NOTICE_LANGUAGES)
            + ".",
        )
    body = await build_short_notice(session, tenant_id=principal.tenant_id, language=language)
    return ShortNoticeOut(
        language=language,
        disclaimer=disclaimer(language),
        notice_markdown=body,
        languages=[
            NoticeLanguageOut(code=code, name=notice_language_name(code))
            for code in NOTICE_LANGUAGES
        ],
    )
