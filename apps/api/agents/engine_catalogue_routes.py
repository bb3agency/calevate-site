"""The voices and models an agent may be put on, where the ENGINE hosts its voices (D-687).

For an engine that speaks voices it hosts (`engine/catalogue.HostsVoices`: Bolna and our own
call loop); on any other engine the answer says there is no such list and the voice picker at
`/v1/agents/voices` is the one to read.

THE VOICES ARE THE OPERATOR'S LIST, NOT THE VENDOR'S. Only voices an operator added and
enabled are returned (`agents/hosted_voices.py`), each with its rung, a language note and
whether a preview can be played; the vendor's live catalogue is read by the sync, never by a
picker render. The models are the Google models of our key an operator may put an agent on
(`agents/own_model.py`), operators only: a client chooses a tier and is sent no models at all
(D-679). Sentences are in the reader's own audience (an operator reads the ground they can
fix; a client reads the one action they have).

Mounted BEFORE `agents.routes.router`: `/v1/agents/
{agent_id}` would otherwise swallow the literal segment.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from apps.api.agents.engine_voices import spoken_voice_id
from apps.api.agents.hosted_voices import (
    STUDIO_VOICE_PROVIDER,
    HostedVoiceRow,
    hosted_voice_unofferable_reason,
    offered_hosted_voices,
    preview_object,
    read_hosted_voice,
    rung_of_source,
)
from apps.api.agents.languages import BUILT_LANGUAGES, Language
from apps.api.agents.llm_models import LlmReasonAudience
from apps.api.agents.llm_tiers import engine_model_token
from apps.api.agents.own_model import (
    offerable_own_models,
    own_model_choice_id,
    own_model_label,
)
from apps.api.agents.studio_voices import studio_open_to
from apps.api.agents.voice_offer import tts_price_is_billable
from apps.api.agents.voices import GenderTag, VoiceTone
from apps.api.billing.engine_minutes import attested_rate_keys
from apps.api.core.auth import requires
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.engine.catalogue import HostsVoices
from apps.api.engine.hosted_platform import engine_platform_label

router = APIRouter(tags=["agents"])

CatalogueReader = Annotated[Principal, Depends(requires("agents:read"))]

VoiceStanding = Literal["offered", "kept", "unavailable"]
KEPT_VOICE_NOTE: Final = (
    "No longer offered. This agent keeps it, but once you switch to another voice it cannot "
    "be chosen again."
)
UNAVAILABLE_VOICE_NOTE: Final = (
    "This voice is no longer available. Choose another voice for this agent now."
)
#: Read on the reader's own tenant session, so an id from another account finds nothing.
_AGENT_VOICE_SQL: Final = (
    "SELECT engine_voice_id FROM agents WHERE id = :aid AND deleted_at IS NULL"
)

#: How long a browser may keep a preview clip. The bytes for one voice id only change when
#: an operator replaces them.
PREVIEW_CACHE_CONTROL = "private, max-age=3600"

#: The OpenAPI description of a preview answer: audio bytes, never a JSON body.
PREVIEW_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    200: {
        "description": "The preview audio.",
        "content": {
            "audio/mpeg": {"schema": {"type": "string", "format": "binary"}},
            "audio/wav": {"schema": {"type": "string", "format": "binary"}},
        },
    }
}


class EngineCatalogueVoiceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Our catalogue id: what `PATCH /v1/agents/{agent_id}` takes as `engine_voice_id`.
    voice_id: str
    label: str
    #: The client price rung a minute on this voice is billed at.
    rung: Literal["clear", "studio"]
    #: Cloned by our account rather than one of the platform's own voices.
    is_custom: bool
    #: What language the voice speaks, in a sentence a client reads.
    language_note: str
    #: A preview clip can be played from `GET /v1/agents/engine-catalogue/preview`.
    preview_available: bool
    #: How it sounds, as an operator tagged it (D-1053); empty when nobody has.
    tones: list[VoiceTone]
    #: Its gender as the shelf filters on it, or null when nothing says.
    gender: GenderTag | None
    #: The agent languages it can speak.
    languages: list[Language]
    #: The one of those it speaks as its own, for "speaks Telugu natively"; null when the
    #: listing does not say.
    native_language: Language | None
    offerable: bool
    #: Why it cannot be chosen right now, in the reader's audience. Null exactly when offerable.
    reason: str | None
    #: `offered`: on the picker. Asked with `agent_id`, that agent's own voice when it is not:
    #: `kept` (no longer offered; the agent keeps it, D-880) or `unavailable` (it can no
    #: longer be used, and the agent needs another voice now). Neither can be chosen.
    standing: VoiceStanding


class EngineCatalogueModelOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: An OPAQUE id (`llm_tiers.engine_model_token`) in both realms — the one
    #: `AgentOut.engine_model_id` carries and `PATCH /v1/agents/{agent_id}` accepts. An
    #: engine's model ids name the companies that make them (D-679).
    model_id: str
    #: The model's name. Operators only: a client is sent no models (D-679).
    label: str
    offerable: bool
    reason: str | None


class EngineCatalogueOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Does the selected voice platform host its own voices? False on every engine whose
    #: voices come from WHYB Voice's catalogue (`/v1/agents/voices`).
    available: bool
    note: str
    #: Can this reader put an agent on a Studio voice? False before Studio is ready on this
    #: deployment.
    studio_available: bool = False
    #: Why Studio cannot be chosen, in the reader's words; null when it can. Names no vendor.
    studio_note: str | None = None
    #: What "Platform default" means: the in-call model an agent that chose none answers with
    #: (`Settings.in_call_model_default`), by the name the operator is shown. Always null to a
    #: client, who reads no model names (D-679).
    default_model_label: str | None = None
    voices: list[EngineCatalogueVoiceOut]
    #: The models an operator may put an agent on. Always empty to a client, who chooses a
    #: tier instead (`/v1/organization/llm-defaults`).
    models: list[EngineCatalogueModelOut]


#: What a client reads while Studio is not open to its account, beside the note and on each
#: Studio voice. No vendor name (D-679).
STUDIO_NOT_READY_NOTE: Final = "Studio voices are not available yet."


async def _held_voice_off_offer(
    principal: Principal, agent_id: UUID | None, *, offered: Sequence[HostedVoiceRow]
) -> HostedVoiceRow | None:
    """The catalogue row of `agent_id`'s voice when it is not among `offered`, else None.

    Without it the picker of an agent whose voice an operator stopped offering shows no
    voice selected while the agent still speaks it."""
    if agent_id is None or principal.tenant_id is None:
        return None
    async with tenant_session(principal.tenant_id) as scoped:
        voice_id = (
            await scoped.execute(text(_AGENT_VOICE_SQL), {"aid": agent_id})
        ).scalar_one_or_none()
        voice_id = await spoken_voice_id(scoped, agent_id=agent_id, voice_id=voice_id)
    if voice_id is None or any(row.voice_id == voice_id for row in offered):
        return None
    async with untenanted_session() as session:
        try:
            return await read_hosted_voice(session, str(voice_id))
        except ProblemError:
            # Not a hosted catalogue id at all: nothing to show beside the list.
            return None


def _shelf_facts(row: HostedVoiceRow) -> dict[str, Any]:
    """What the shelf filters and groups a voice by (D-1053)."""
    languages: list[Language] = [tag for tag in row.languages if tag in BUILT_LANGUAGES]
    native = row.native_language
    return {
        "tones": list(row.tones),
        "gender": row.shelf_gender,
        "languages": languages,
        "native_language": native if native in languages else None,
    }


def _studio_note(*, studio_ready: bool) -> str | None:
    """Why a reader cannot choose a Studio voice, or None."""
    return None if studio_ready else STUDIO_NOT_READY_NOTE


@router.get(
    "/v1/agents/engine-catalogue",
    response_model=EngineCatalogueOut,
    openapi_extra=permission_meta("agents:read"),
    summary="The voices an agent may be put on, and our models, with availability",
    description=(
        "On a voice platform that hosts its own voices: the voices an operator added and "
        "enabled, each with its rung (Clear or Studio), a language note, whether a preview "
        "can be played, and whether it can be chosen right now. To an operator, the "
        "Google models of our key an agent may answer with; a client is sent no models. "
        "With `agent_id`, that agent's own voice is listed too when it is no longer on "
        "offer, with `standing` `kept` or `unavailable`, so the picker can show it "
        "selected. On any other platform `available` is false and "
        "the voice picker at `/v1/agents/voices` is the one to read."
    ),
)
async def engine_catalogue(
    principal: CatalogueReader, agent_id: Annotated[UUID | None, Query()] = None
) -> EngineCatalogueOut:
    engine = get_engine()
    if not isinstance(engine, HostsVoices):
        return EngineCatalogueOut(
            available=False,
            note="Voices on this account come from WHYB Voice's own catalogue.",
            voices=[],
            models=[],
        )
    audience: LlmReasonAudience = "operator" if principal.is_admin else "client"
    platform = engine_platform_label(engine)
    voice_key_priced = tts_price_is_billable(STUDIO_VOICE_PROVIDER)
    # Platform-scoped rows with no RLS, read on their own short session, through the one
    # door that decides whether a minute may be sold (hard rule 7).
    async with untenanted_session() as session:
        attested = await attested_rate_keys(session, engine=engine.name, at=datetime.now(UTC))
        rows = await offered_hosted_voices(session, tenant_id=principal.tenant_id)
        studio_ready = await studio_open_to(session, tenant_id=None)
    studio_note = _studio_note(studio_ready=studio_ready)
    is_client = audience == "client"
    reasons = [
        STUDIO_NOT_READY_NOTE
        if row.source == "byok" and not studio_ready
        else hosted_voice_unofferable_reason(
            row,
            attested=attested,
            voice_key_priced=voice_key_priced,
            platform=platform,
            audience=audience,
        )
        for row in rows
    ]
    voices = [
        EngineCatalogueVoiceOut(
            voice_id=row.voice_id,
            label=row.label,
            rung=rung_of_source(engine.name, row.source),
            is_custom=row.is_custom,
            language_note=row.language_note,
            preview_available=row.preview_available,
            **_shelf_facts(row),
            offerable=reason is None,
            reason=reason,
            standing="offered",
        )
        for row, reason in zip(rows, reasons, strict=True)
    ]
    offerable = sum(1 for v in voices if v.offerable)
    held = await _held_voice_off_offer(principal, agent_id, offered=rows)
    if held is not None:
        voices.append(
            EngineCatalogueVoiceOut(
                voice_id=held.voice_id,
                label=held.label,
                rung=rung_of_source(engine.name, held.source),
                is_custom=held.is_custom,
                language_note=held.language_note,
                # A client's preview route serves offered voices only (`preview_object`).
                preview_available=held.preview_available and not is_client,
                **_shelf_facts(held),
                offerable=False,
                reason=KEPT_VOICE_NOTE if held.keepable else UNAVAILABLE_VOICE_NOTE,
                standing="kept" if held.keepable else "unavailable",
            )
        )
    return EngineCatalogueOut(
        available=True,
        studio_available=studio_ready,
        studio_note=studio_note,
        # A client chooses a tier, never a model, and never reads model names (D-679).
        default_model_label=None
        if is_client
        else own_model_label(get_settings().in_call_model_default),
        note=(
            f"{offerable} of {len(rows)} voices can be chosen today."
            if rows
            else "No voices have been made available yet."
        ),
        voices=voices,
        models=[] if is_client else _own_model_rows(),
    )


def _own_model_rows() -> list[EngineCatalogueModelOut]:
    """The Google models of our key an operator may put an agent on (D-764, D-817): permitted
    on the in-call leg with no Google access limit, our key installed and the price attested.
    Their cost is ours; the client's minute price is the voice's."""
    return [
        EngineCatalogueModelOut(
            model_id=engine_model_token(own_model_choice_id(model)),
            label=own_model_label(model),
            offerable=True,
            reason=None,
        )
        for model in offerable_own_models()
    ]


@router.get(
    "/v1/agents/engine-catalogue/preview",
    response_class=Response,
    openapi_extra=permission_meta("agents:read"),
    summary="Play one voice's preview clip",
    description=(
        "The stored preview audio for one voice, served by WHYB Voice (never a link to the "
        "voice platform). A client may play a voice on offer; an admin impersonating a "
        "client may play any voice that has a preview. A voice with no preview, or one the "
        "reader may not see, is a 404. The ops console plays from "
        "`GET /v1/ops/voices/hosted/preview`."
    ),
    responses=PREVIEW_RESPONSES,
)
async def engine_voice_preview(
    principal: CatalogueReader,
    voice_id: Annotated[str, Query(min_length=1, max_length=255)],
) -> Response:
    return await stored_preview_response(
        voice_id, offered_only=not principal.is_admin, tenant_id=principal.tenant_id
    )


async def stored_preview_response(
    voice_id: str, *, offered_only: bool, tenant_id: UUID | None = None
) -> Response:
    """THE ONE READ of a voice's stored preview, for this route and the ops console's
    (`ops/hosted_voice_routes.hosted_voice_preview`). `offered_only` limits it to a voice on
    `tenant_id`'s picker; a voice outside it, with no preview, or whose object is gone, is 404."""
    async with untenanted_session() as session:
        key, content_type = await preview_object(
            session, voice_id=voice_id, offered_only=offered_only, tenant_id=tenant_id
        )
    from apps.workers.storage import read_voice_preview

    data = await read_voice_preview(key)
    if data is None:
        raise ProblemError.not_found("Voice preview")
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": PREVIEW_CACHE_CONTROL, "X-Content-Type-Options": "nosniff"},
    )


__all__ = ["PREVIEW_CACHE_CONTROL", "PREVIEW_RESPONSES", "router", "stored_preview_response"]
