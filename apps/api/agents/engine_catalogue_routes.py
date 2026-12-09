"""The voices and models an agent may be put on, where the ENGINE hosts them (D-678, D-687).

For an engine that speaks voices it hosts and runs its own models (`engine/catalogue.
HostsVoices` / `HoldsCatalogue`); on any other engine the answer says there is no such list
and the voice picker at `/v1/agents/voices` is the one to read.

THE VOICES ARE THE OPERATOR'S LIST, NOT THE VENDOR'S. Only voices an operator added and
enabled are returned (`agents/hosted_voices.py`), each with its rung, a language note and
whether a preview can be played; the vendor's live catalogue is read by the sync, never by a
picker render. The models are the engine's live list, operators only: a client chooses a
tier and is sent no models at all (D-679). Only models the engine says can answer a call and
our plan may pick, and that are not recorded as paid (D-750), are listed, each with the band
an operator recorded (`agents/engine_model_bands.py`) and availability from
`agents/engine_catalogue_offer.py`.
Sentences are in the reader's own audience
(an operator reads the ground they can fix; a client reads the one action they have).

Mounted BEFORE `agents.routes.router`: `/v1/agents/
{agent_id}` would otherwise swallow the literal segment.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from apps.api.agents.engine_catalogue_offer import offered_models
from apps.api.agents.engine_choice import (
    BYOK_CHOICE_NOTE,
    byok_in_force,
    in_call_default_model,
)
from apps.api.agents.engine_model_bands import (
    band_disagrees,
    pickable_models,
    recorded_bands,
    with_recorded_bands,
)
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
    own_model_on,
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
from apps.api.engine.catalogue import EngineCatalogue, HoldsCatalogue, HostsVoices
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
#: an operator replaces them, and an hour is what the vendor itself allows for its own
#: preview audio (preview-byok-voice.md:367-370).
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
    #: The engine's own name. Operators only: a client is sent no models (D-679).
    label: str
    call_capable: bool
    plan_allows: bool
    #: May an agent on a Studio voice use it? A Studio voice runs the call on the
    #: platform's standard models only, and any other is refused at publish (D-687).
    usable_with_studio_voice: bool
    #: The per-minute band an operator recorded for the model, "none" or "premium", or
    #: null when nobody has (then it is not offered).
    price_band: Literal["none", "premium"] | None = None
    #: The reply latency the platform's console shows, in milliseconds, when on record.
    latency_ms: int | None = None
    #: The tier the platform itself lists for a call on this model with a standard voice,
    #: "standard" or "premium", or null when it does not say. Information: the recorded band
    #: prices the model, never this.
    platform_call_tier: Literal["standard", "premium"] | None = None
    #: The platform's own price for one call minute at that tier, in `platform_currency`,
    #: our plan's discount included; null when it could not say.
    platform_price_per_minute: Decimal | None = None
    platform_currency: str | None = None
    #: The recorded band and the platform's tier disagree: re-check the record.
    band_disagrees: bool = False
    offerable: bool
    reason: str | None


class EngineCatalogueOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Does the selected voice platform host its own voices? False on every engine whose
    #: voices come from Calevate's catalogue (`/v1/agents/voices`).
    available: bool
    #: False when the platform's model list was cut short; the entries shown are still real.
    complete: bool
    note: str
    #: May an agent choose one of these per agent? False when the platform runs on the
    #: account's own keys (`Settings.thinnest_byok_enabled`), where `choice_note` says why.
    choosable: bool = True
    choice_note: str | None = None
    #: Can this reader put an agent on a Studio voice? False before Studio is ready on this
    #: deployment. A free-trial account may (D-727).
    studio_available: bool = False
    #: Why Studio cannot be chosen, in the reader's words; null when it can. Names no vendor.
    studio_note: str | None = None
    #: What "Platform default" means for an agent on a Clear voice: the in-call model it is
    #: sent when none is chosen (`Settings.thinnest_in_call_default_model`), by the name the
    #: operator is shown. Always null to a client, who reads no model names (D-679), and null
    #: when the platform's own default applies or the model is unlisted.
    default_model_label: str | None = None
    voices: list[EngineCatalogueVoiceOut]
    #: The engine's models that can answer a call on our plan, to an operator. Always empty
    #: to a client, who chooses a tier instead (`/v1/organization/llm-defaults`).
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
    """Why a reader cannot choose a Studio voice, or None. A free-trial account may choose one
    like any other while our developer workspace is on our key (D-727, D-806)."""
    return None if studio_ready else STUDIO_NOT_READY_NOTE


@router.get(
    "/v1/agents/engine-catalogue",
    response_model=EngineCatalogueOut,
    openapi_extra=permission_meta("agents:read"),
    summary="The voices an agent may be put on, and the platform's models, with availability",
    description=(
        "On a voice platform that hosts its own voices: the voices an operator added and "
        "enabled, each with its rung (Clear or Studio), a language note, whether a preview "
        "can be played, and whether it can be chosen right now. To an operator, the "
        "platform's own models that can answer a call on our plan, with their recorded "
        "band; a client is sent no models. With `agent_id`, that agent's own voice is listed "
        "too when it is no longer on offer, with `standing` `kept` or `unavailable`, so the "
        "picker can show it selected. On any other platform `available` is false and "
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
            complete=True,
            note="Voices on this account come from Calevate's own catalogue.",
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
        rows = await offered_hosted_voices(session)
        bands = await recorded_bands(session, engine=engine.name)
        account = principal.tenant_id if audience == "client" else None
        studio_ready = account is None and await studio_open_to(session, tenant_id=None)
    if account is not None:
        # Whether THIS account's Studio publish would go through: a trial's needs our
        # developer workspace, a paying client's its own (D-806).
        async with tenant_session(account) as session:
            studio_ready = await studio_open_to(session, tenant_id=account)
    studio_note = _studio_note(studio_ready=studio_ready)
    is_client = audience == "client"
    # A client chooses a tier, never one of the engine's models, and never reads their
    # names (D-679; the 10 Oct 2026 exception that showed them was revoked 11 Oct 2026), so
    # the client realm does not read the engine's model list at all.
    catalogue = (
        EngineCatalogue(models=[], complete=True)
        if is_client or not isinstance(engine, HoldsCatalogue)
        else with_recorded_bands(await engine.read_catalogue(), bands)
    )
    models = offered_models(
        catalogue.model_copy(update={"models": pickable_models(catalogue.models)}),
        attested=attested,
        platform=platform,
        audience=audience,
    )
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
    byok = byok_in_force(engine)
    default_model = in_call_default_model(engine, voice_id=None)
    default_label = (
        None
        if is_client
        else next((m.label for m in catalogue.models if m.model_id == default_model), None)
    )
    own_model = own_model_on(engine)
    if own_model and not is_client:
        # OUR model is on (D-764): an agent runs a Google model of our key, chosen per agent
        # by an operator, so the engine's own models are not the choice here.
        default_label = own_model_label(get_settings().thinnest_own_model_default)
    return EngineCatalogueOut(
        available=True,
        complete=catalogue.complete,
        choosable=not byok,
        choice_note=BYOK_CHOICE_NOTE if byok else None,
        studio_available=studio_ready,
        studio_note=studio_note,
        default_model_label=default_label,
        note=(
            f"{offerable} of {len(rows)} voices can be chosen today."
            if rows
            else "No voices have been made available yet."
        ),
        voices=voices,
        models=_own_model_rows()
        if own_model and not is_client
        else [
            EngineCatalogueModelOut(
                model_id=engine_model_token(m.model.model_id),
                label=m.model.label,
                call_capable=m.model.call_capable,
                plan_allows=m.model.plan_allows,
                usable_with_studio_voice=m.model.voice_only_byok,
                price_band=m.model.surcharge,
                latency_ms=m.model.console_latency_ms,
                platform_call_tier=m.model.listed_call_tier,
                platform_price_per_minute=m.model.listed_price_per_minute,
                platform_currency=m.model.listed_currency,
                band_disagrees=band_disagrees(m.model),
                offerable=m.offerable,
                reason=m.reason,
            )
            for m in models
        ],
    )


def _own_model_rows() -> list[EngineCatalogueModelOut]:
    """The Google models of our key an operator may put an agent on (D-764, D-817): permitted
    on our own-model leg with no Google access limit, our key installed and the price
    attested. Their cost is ours; the client's minute price is
    the voice's, so each is offered with no band."""
    return [
        EngineCatalogueModelOut(
            model_id=engine_model_token(own_model_choice_id(model)),
            label=own_model_label(model),
            call_capable=True,
            plan_allows=True,
            usable_with_studio_voice=True,
            price_band="none",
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
        "The stored preview audio for one voice, served by Calevate (never a link to the "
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
    return await stored_preview_response(voice_id, offered_only=not principal.is_admin)


async def stored_preview_response(voice_id: str, *, offered_only: bool) -> Response:
    """THE ONE READ of a voice's stored preview, for this route and the ops console's
    (`ops/hosted_voice_routes.hosted_voice_preview`). `offered_only` limits it to a voice on
    the client picker; a voice outside it, with no preview, or whose object is gone, is 404."""
    async with untenanted_session() as session:
        key, content_type = await preview_object(
            session, voice_id=voice_id, offered_only=offered_only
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
