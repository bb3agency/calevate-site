"""The Voices panel on an engine that HOSTS its voices (D-687) — admin realm, `ops:manage`.

    GET    /v1/ops/voices/hosted              the hosted voices (`?scope=all` for every synced
                                              one), each with state, rung and preview status
    POST   /v1/ops/voices/hosted              ADD one synced voice (audited); arrives disabled
    PATCH  /v1/ops/voices/hosted              enable | disable | archive one (audited)
    GET    /v1/ops/voices/hosted/agents       the agents set to one voice, in every account
    PATCH  /v1/ops/voices/hosted/display-name  the name clients see (audited)
    PATCH  /v1/ops/voices/hosted/tags          its tone and gender, the shelf's filters
                                              (audited; D-1053)
    PATCH  /v1/ops/voices/hosted/person-clone  mark a cloned voice of a real person (step-up,
                                              audited; D-721)
    POST   /v1/ops/voices/hosted/clone-consent  record that person's consent (step-up, audited)
    GET    /v1/ops/voices/hosted/clone-consent/document  the signed consent (audited)
    GET    /v1/ops/voices/hosted/preview      play any hosted voice's stored preview
    POST   /v1/ops/voices/hosted/preview      upload a preview clip for a voice (audited)
    POST   /v1/ops/voices/hosted/preview/fetch  speak and store a preview (audited)
    GET    /v1/ops/voices/studio-voices       whether Studio can be sold
    GET    /v1/ops/voices/own-model           whether our own model can answer calls (D-764)
    GET    /v1/ops/voices/own-model/cache-shares  the cached share of listed calls' input

The operator plays a preview from `GET /v1/ops/voices/hosted/preview`, for any hosted voice
added or not; a client plays an offered one from `GET /v1/agents/engine-catalogue/preview`.
Both read through `engine_catalogue_routes.stored_preview_response`. On an engine that does not
host voices every route here answers that it does not apply.

Voice ids travel in the body or the query, never the path: half of a catalogue id is a
vendor's alphabet.

STEP-UP ON A PERSON'S CLONE, NOT ON CURATION. Marking a voice as a real person's clone and
recording their consent are attestations about that person. Adding, enabling and previewing
touch no agent and no call and are reversible in a click. A voice is cloned in its
provider's own console, never from here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Final, Literal, cast
from uuid import UUID

from calevate_shared.config import OWN_KEY_ENGINES
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.engine_catalogue_routes import PREVIEW_RESPONSES, stored_preview_response
from apps.api.agents.hosted_voices import (
    MAX_AGENTS_ON_VOICE,
    CloneConsent,
    HostedVoiceRow,
    VoiceScope,
    accent_name,
    add_hosted_voice,
    agents_on_hosted_voice,
    band_not_sold,
    clone_offer_refusal,
    consent_document_key,
    count_hosted_voices,
    count_listed_bands,
    is_own_stack_clear,
    list_hosted_voices,
    live_studio_agents,
    no_sold_band_sentence,
    read_hosted_voice,
    record_clone_consent,
    record_preview,
    rung_of_source,
    set_display_label,
    set_hosted_curation,
    set_person_clone,
    set_voice_tags,
    sold_hosted_band,
)
from apps.api.agents.llm_models import (
    NO_ATTESTED_PRICE_REASON,
    NO_CREDENTIAL_REASON,
    NO_DEPLOYMENT_REASON,
)
from apps.api.agents.own_model import own_model_readiness
from apps.api.agents.studio_voices import StudioReadiness, studio_open_to, studio_readiness
from apps.api.agents.voice_consent import (
    accept_document,
    keep_consent_document,
    open_consent_document,
)
from apps.api.agents.voice_curation import (
    NOT_IN_USE,
    VoiceUsage,
    VoiceUse,
    count_agents_by_engine_voice,
)
from apps.api.agents.voices import TONE_TAGS, CurationState, GenderTag, VoiceTone
from apps.api.billing.own_model_prompt import PromptSource, current_prompt_basis
from apps.api.billing.plans import IST
from apps.api.billing.rates import own_model_floor_inr_per_min
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.disposition import attachment_disposition
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.stepup import StepUpGate
from apps.api.db.session import joined_tenant_session
from apps.api.engine import get_engine
from apps.api.engine.catalogue import HostedVoiceBand, HostsVoices, OwnVoiceKeyState
from apps.api.engine.hosted_platform import engine_platform_label
from apps.api.ops.own_model_cache import call_cache_shares, current_fleet_cache_share

log = get_logger(__name__)

router = APIRouter(prefix="/v1/ops/voices", tags=["ops"])

GlobalSession = Annotated[AsyncSession, Depends(global_db)]
VoiceCurator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]

#: The confirmation strings (`core/stepup.py`), each naming the voice it is about.


def consent_confirmation(voice_id: str) -> str:
    """Recording a person's consent is an attestation about one voice, so the confirmation
    names it: a header captured for one voice cannot be replayed against another."""
    return f"record_voice_consent:{voice_id}"


def person_clone_confirmation(voice_id: str) -> str:
    return f"set_voice_person_clone:{voice_id}"


#: An uploaded preview is played by a browser `<audio>`; MP3 and WAV play everywhere.
_READ_CHUNK_BYTES: Final = 64 * 1024
#: A language tag such as `te-IN`.
LANGUAGE_TAG: Final = r"^[A-Za-z]{2,3}([-_][A-Za-z]{2,4})?$"
_UPLOAD_THEN_ENABLE: Final = "Upload a preview, then enable it."


PreviewSource = Literal["vendor", "upload"]


class CloneConsentOut(Strict):
    """The speaker's recorded consent to a cloned voice being offered (D-721)."""

    speaker_name: str
    statement: str
    consented_on: date
    #: What the consent covers; the same sentence on every record.
    scope: str
    recorded_by: str
    #: The operator's name, when it could be read.
    recorded_by_name: str | None
    recorded_at: datetime
    #: A signed document is stored with it.
    has_document: bool


class HostedVoiceAgentOut(Strict):
    tenant_id: str
    tenant_name: str
    agent_id: str
    agent_name: str
    status: str
    #: `live` | `ready` (published, not taking calls) | `not_published`.
    use: VoiceUse


class HostedVoiceAgentsOut(Strict):
    voice_id: str
    #: Every agent set to this voice, in every account: live, then ready, then the rest.
    agents: list[HostedVoiceAgentOut]


class VoiceUsageOut(Strict):
    """The non-deleted agents in every account set to one voice, by how they use it (D-880)."""

    live: int
    #: Published and not taking calls (D-838): its test calls speak the voice.
    ready: int
    #: Drafts, agents paused before they were published, archived agents.
    not_published: int
    total: int

    @classmethod
    def of(cls, usage: VoiceUsage) -> VoiceUsageOut:
        return cls(
            live=usage.live,
            ready=usage.ready,
            not_published=usage.not_published,
            total=usage.total,
        )


class SetDisplayLabelIn(Strict):
    voice_id: str = Field(min_length=1, max_length=255)
    #: The name clients see; null or blank goes back to the provider's own name.
    display_label: str | None = Field(default=None, max_length=60)


class SetVoiceTagsIn(Strict):
    voice_id: str = Field(min_length=1, max_length=255)
    #: How the voice sounds; the whole set, replacing what it had. Empty clears it.
    tones: list[VoiceTone] = Field(default_factory=list, max_length=len(TONE_TAGS))
    #: The voice's gender, or null to follow the listing (which says none for the
    #: platform's own voices).
    gender_tag: GenderTag | None = None


class SetPersonCloneIn(Strict):
    voice_id: str = Field(min_length=1, max_length=255)
    person_clone: bool


class HostedVoiceOut(Strict):
    """One hosted voice as the operator's table shows it."""

    voice_id: str
    label: str
    #: `engine` — the platform's own voice or our clone; `byok` — a voice of our Cartesia
    #: key (Studio).
    source: Literal["engine", "byok"]
    #: The rung it is sold on, or null for a voice in a band we do not sell.
    rung: Literal["clear", "studio"] | None
    #: The voice platform's own price band for one of its voices (`standard`, `premium`,
    #: `studio`); null for a Studio (own-key) voice.
    band: HostedVoiceBand | None
    #: In a band we sell. Only such a voice can be added and offered.
    sold: bool
    #: Why it cannot be added, for a voice in a band we do not sell; null otherwise.
    not_sold_reason: str | None
    is_custom: bool
    accent: str | None
    description: str | None
    language_note: str
    #: `enabled` | `disabled` | `archived`.
    state: CurationState
    #: Added by an operator: only added voices can be enabled and offered.
    added: bool
    #: Added, enabled and still listed: on the client picker (subject to its price).
    offered: bool
    synced_at: datetime
    curated_at: datetime | None
    #: When the platform stopped listing it (a deleted clone), or null.
    withdrawn_at: datetime | None
    preview_available: bool
    #: `vendor` (spoken by the voice's provider) | `upload` (an operator's), or null.
    preview_source: PreviewSource | None
    #: Every non-deleted agent across every account set to this voice, by use. Archiving
    #: is refused while `total` is above zero (`voice_in_use`, D-880).
    used_by: VoiceUsageOut
    #: The provider's own id for the voice, for an operator to copy; never shown to a client.
    vendor_id: str
    #: The provider's own name. `label` is what clients see: `display_label` when set.
    vendor_label: str
    display_label: str | None
    #: The accent or language tag (`accent`) as a person reads it.
    accent_label: str | None
    #: The provider's word for its gender, when its listing gives one.
    gender: str | None
    #: The gender an operator recorded, which clients filter on before `gender` (D-1053).
    gender_tag: GenderTag | None
    #: How it sounds, as an operator tagged it; the client shelf's tone filter.
    tones: list[VoiceTone]
    #: The product languages the voice is offered for.
    languages: list[str]
    #: Marked as a cloned voice of a real person (D-721).
    person_clone: bool
    clone_consent: CloneConsentOut | None
    #: Why this voice cannot be offered while it is a person's clone, or null.
    clone_blocker: str | None

    @classmethod
    def of(
        cls,
        row: HostedVoiceRow,
        *,
        engine: str,
        used_by: VoiceUsage,
        admin_names: Mapping[UUID, str] | None = None,
    ) -> HostedVoiceOut:
        refusal = clone_offer_refusal(row)
        consent = row.consent
        return cls(
            vendor_id=row.vendor_id,
            vendor_label=row.vendor_label,
            display_label=row.display_label,
            accent_label=accent_name(row.accent),
            gender=row.gender,
            gender_tag=row.gender_tag,
            tones=list(row.tones),
            languages=list(row.languages),
            person_clone=row.person_clone,
            clone_consent=(
                None
                if consent is None
                else CloneConsentOut(
                    speaker_name=consent.speaker_name,
                    statement=consent.statement,
                    consented_on=consent.given_on,
                    scope=consent.scope,
                    recorded_by=str(consent.recorded_by),
                    recorded_by_name=(admin_names or {}).get(consent.recorded_by),
                    recorded_at=consent.recorded_at,
                    has_document=consent.has_document,
                )
            ),
            clone_blocker=None if refusal is None else refusal.title,
            voice_id=row.voice_id,
            label=row.label,
            source=row.source,
            rung=rung_of_source(engine, row.source) if row.sold else None,
            # A Clear voice of our Sarvam key is filed in no vendor band.
            band=None if is_own_stack_clear(row.voice_id) else row.band,
            sold=row.sold,
            not_sold_reason=None if row.sold else band_not_sold(row).detail,
            is_custom=row.is_custom,
            accent=row.accent,
            description=row.description,
            language_note=row.language_note,
            state=row.state,
            added=row.added,
            offered=row.offered,
            synced_at=row.synced_at,
            curated_at=row.curated_at,
            withdrawn_at=row.withdrawn_at,
            preview_available=row.preview_available,
            # The CHECK `ck_platform_voice_catalog_preview_source` holds the vocabulary.
            preview_source=cast("PreviewSource | None", row.preview_source),
            used_by=VoiceUsageOut.of(used_by),
        )


class OwnVoiceKeyOut(Strict):
    enabled: bool
    scope: str | None
    complete: bool
    using: str
    voice_provider: str | None
    #: Calls there speak on our own voice key, and only the voice is ours.
    speaks_on_own_voice: bool

    @classmethod
    def of(cls, state: OwnVoiceKeyState) -> OwnVoiceKeyOut:
        return cls(
            enabled=state.enabled,
            scope=state.scope,
            complete=state.complete,
            using=state.using,
            voice_provider=state.voice_provider,
            speaks_on_own_voice=state.speaks_on_own_voice,
        )


class CallCacheShareOut(Strict):
    """One own-model call's input: how much of it the provider served from its cache."""

    call_id: str
    cached_input_tokens: int
    input_tokens: int
    #: Cached as a fraction of all input, e.g. "0.6200"; null with no input counted.
    share: str | None


class CallCacheSharesOut(Strict):
    #: Only the listed calls that ran on our own model with counted tokens.
    calls: list[CallCacheShareOut]


class StudioVoicesOut(Strict):
    #: The engine's own report of our voice keys.
    key: OwnVoiceKeyOut
    #: Studio can be sold: our Cartesia key held, both prices attested, voices listed.
    ready: bool
    #: Our Cartesia key is set in the ops console.
    cartesia_key_configured: bool
    #: The Studio (`byok_llm_voice`) per-minute rate is attested.
    minute_attested: bool
    #: The Cartesia TTS price is attested.
    synthesis_priced: bool
    #: Studio voices are listed in the catalogue.
    voices_listed: bool
    #: What an operator still has to do, in order.
    missing: list[str]
    #: Published agents on a Studio voice.
    live_studio_agents: int
    #: How Studio works on this platform, said where the operator decides.
    explanation: str
    note: str


class HostedVoicesOut(Strict):
    #: Does the selected voice platform host its own voices? False: this panel does not apply.
    available: bool
    #: The voice platform, as an operator knows it.
    platform: str
    #: Every call there runs on our own keys: Clear speaks on Sarvam and Studio on Cartesia, and
    #: a voice is cloned in the provider's console, not here.
    own_keys: bool
    scope: VoiceScope
    voices: list[HostedVoiceOut]
    #: Hosted voices synced altogether, added or not.
    cached: int
    offered: int
    #: Studio voices can be offered (`studio_voices.studio_open_to`).
    studio_ready: bool
    #: The band Clear voices are filed under, or null on an engine that does not host
    #: voices.
    clear_band: HostedVoiceBand | None
    note: str
    #: Voices the platform currently lists of its own, per band (withdrawn ones excluded).
    bands: dict[str, int]
    #: Set when the platform lists voices but none in the band we sell, saying why.
    plan_note: str | None


class AddHostedVoiceIn(Strict):
    voice_id: str = Field(min_length=1, max_length=255)


class SetHostedCurationIn(Strict):
    voice_id: str = Field(min_length=1, max_length=255)
    state: CurationState


class HostedVoiceWriteOut(Strict):
    voice: HostedVoiceOut
    next_step: str


class FetchPreviewIn(Strict):
    voice_id: str = Field(min_length=1, max_length=255)
    #: The line it speaks (charged per character by the voice's provider).
    text: str | None = Field(default=None, max_length=200)
    #: A language tag such as `te-IN` for the spoken line.
    language: str | None = Field(default=None, max_length=12, pattern=LANGUAGE_TAG)


def _hosting_engine() -> HostsVoices:
    engine = get_engine()
    if not isinstance(engine, HostsVoices) or engine.capabilities.is_ours("tts"):
        raise ProblemError(
            kind="business_rule",
            code="voices_not_hosted",
            title="This voice platform does not host its own voices",
            detail="Voices on this deployment come from Calevate's own catalogue.",
            remediation="Manage voices from the Voices panel instead.",
        )
    return engine


async def _admin_names(session: AsyncSession, rows: list[HostedVoiceRow]) -> dict[UUID, str]:
    """The names of the operators who recorded the consents on `rows`."""
    ids = list({row.consent.recorded_by for row in rows if row.consent is not None})
    if not ids:
        return {}
    found = await session.execute(
        text("SELECT id, name FROM admin_users WHERE id = ANY(:ids)"), {"ids": ids}
    )
    return {UUID(str(r[0])): str(r[1]) for r in found.all() if r[1]}


async def _out(session: AsyncSession, row: HostedVoiceRow, *, engine: str) -> HostedVoiceOut:
    usage = await count_agents_by_engine_voice()
    return HostedVoiceOut.of(
        row,
        engine=engine,
        used_by=usage.get(row.voice_id, NOT_IN_USE),
        admin_names=await _admin_names(session, [row]),
    )


async def _audit(
    session: AsyncSession,
    request: Request,
    principal: Principal,
    *,
    action: str,
    voice_id: str | None,
    summary: dict[str, object],
) -> None:
    await write_audit(
        session,
        action=action,
        actor=principal,
        object_type="platform_voice_catalog",
        object_id=voice_id,
        ip=client_request_ip(request),
        summary=summary,
    )


async def _read_upload(file: UploadFile, *, what: str) -> bytes:
    """The upload body. Its size is already bounded by the API's request limit
    (`core/middleware.BodyLimitMiddleware`, which counts a chunked body too)."""
    chunks: list[bytes] = []
    while chunk := await file.read(_READ_CHUNK_BYTES):
        chunks.append(chunk)
    if not chunks:
        raise ProblemError(
            kind="validation",
            code="voice_upload_empty",
            title=f"The {what} is empty",
            detail=f"No audio was received for the {what}.",
            remediation=f"Choose the {what} file again.",
        )
    return b"".join(chunks)


def sniff_preview_type(data: bytes) -> str | None:
    """The content type a clip is served with, decided from its leading bytes, or None for
    a clip a browser cannot be trusted to play (MP3 and WAV only)."""
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    return None


async def _store_preview(
    session: AsyncSession, *, voice_id: str, data: bytes, source: str
) -> HostedVoiceRow:
    content_type = sniff_preview_type(data)
    if content_type is None:
        raise ProblemError(
            kind="validation",
            code="voice_preview_format",
            title="This preview is not MP3 or WAV audio",
            detail="A preview must be an MP3 or WAV clip so every browser can play it.",
            remediation="Convert the clip to MP3 or WAV and upload it again.",
        )
    from apps.workers.storage import store_voice_preview, voice_preview_key

    key = await store_voice_preview(
        key=voice_preview_key(voice_id), data=data, content_type=content_type
    )
    return await record_preview(
        session, voice_id=voice_id, object_key=key, content_type=content_type, source=source
    )


# --- the table -------------------------------------------------------------------------


@router.get(
    "/hosted",
    response_model=HostedVoicesOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="The voices the voice platform hosts, as curated here (admin realm)",
    description=(
        "On a voice platform that hosts its own voices: by default the voices an operator "
        "added; `?scope=all` adds every voice the last sync read, in every band the platform "
        "lists, with `band` and `sold`. Only ADDED and ENABLED voices in a sold band are offered "
        "to clients; `plan_note` says why when the platform lists none in the band we sell. "
        "`available` is false on a platform whose voices come from Calevate's own catalogue."
    ),
)
async def list_hosted(
    session: GlobalSession,
    _: VoiceCurator,
    scope: Annotated[VoiceScope, Query()] = "added",
) -> HostedVoicesOut:
    engine = get_engine()
    if not isinstance(engine, HostsVoices) or engine.capabilities.is_ours("tts"):
        return HostedVoicesOut(
            available=False,
            platform=engine_platform_label(engine),
            own_keys=engine.name in OWN_KEY_ENGINES,
            scope=scope,
            voices=[],
            cached=0,
            offered=0,
            studio_ready=False,
            clear_band=None,
            note="Voices on this deployment come from Calevate's own catalogue.",
            bands={},
            plan_note=None,
        )
    rows = await list_hosted_voices(session, scope=scope)
    usage = await count_agents_by_engine_voice()
    names = await _admin_names(session, list(rows))
    voices = [
        HostedVoiceOut.of(
            row,
            engine=engine.name,
            used_by=usage.get(row.voice_id, NOT_IN_USE),
            admin_names=names,
        )
        for row in rows
    ]
    offered = sum(1 for v in voices if v.offered)
    bands = await count_listed_bands(session, engine=engine.name)
    listed = sum(bands.values())
    return HostedVoicesOut(
        available=True,
        platform=engine_platform_label(engine),
        own_keys=engine.name in OWN_KEY_ENGINES,
        scope=scope,
        voices=voices,
        cached=await count_hosted_voices(session),
        offered=offered,
        studio_ready=await studio_open_to(session, tenant_id=None),
        clear_band=sold_hosted_band(),
        note=(
            f"{offered} voice(s) offered to clients. Add a voice from the full list, check "
            "its preview, then enable it."
        ),
        bands={str(band): count for band, count in bands.items()},
        plan_note=(
            no_sold_band_sentence(listed) if listed and not bands.get(sold_hosted_band()) else None
        ),
    )


@router.post(
    "/hosted",
    response_model=HostedVoiceWriteOut,
    status_code=201,
    openapi_extra=permission_meta("ops:manage"),
    summary="Add one synced voice to the voices that can be offered (audited)",
    description=(
        "Marks a voice the last sync read as ADDED. It arrives disabled, so a client cannot "
        "choose it until it is enabled; give it a preview first. Only a voice in a band we sell "
        "(the platform's band sold as Clear, or a Studio voice of our own key) can be added: "
        "any other is refused with `voice_band_not_sold`. Idempotent."
    ),
)
async def add_hosted(
    payload: AddHostedVoiceIn, session: GlobalSession, request: Request, principal: VoiceCurator
) -> HostedVoiceWriteOut:
    engine = _hosting_engine()
    row = await add_hosted_voice(session, voice_id=payload.voice_id)
    await _audit(
        session,
        request,
        principal,
        action="ops.hosted_voice_added",
        voice_id=row.voice_id,
        summary={"voice_id": row.voice_id, "source": row.source},
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step=(
            f"{row.label} was added. "
            + (
                "Enable it to offer it to clients."
                if row.preview_available
                else "Give it a preview, then enable it to offer it to clients."
            )
        ),
    )


@router.patch(
    "/hosted",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Enable, disable or archive one hosted voice for every client (audited)",
    description=(
        "Only an ADDED voice can be enabled. It changes no agent and no call: an agent on "
        "this voice keeps speaking it and can be republished on it; disabling only takes it "
        "off the picker. Archiving is refused with `voice_in_use` while any agent, published "
        "or not, is set to the voice (D-880). Idempotent."
    ),
)
async def set_hosted_state(
    payload: SetHostedCurationIn,
    session: GlobalSession,
    request: Request,
    principal: VoiceCurator,
) -> HostedVoiceWriteOut:
    engine = _hosting_engine()
    row = await set_hosted_curation(session, voice_id=payload.voice_id, state=payload.state)
    out = await _out(session, row, engine=engine.name)
    await _audit(
        session,
        request,
        principal,
        action="ops.hosted_voice_curation_set",
        voice_id=row.voice_id,
        summary={
            "voice_id": row.voice_id,
            "state": row.state,
            "agents_using": out.used_by.total,
        },
    )
    if row.state == "enabled":
        step = f"{row.label} can now be chosen for an agent."
    elif out.used_by.total:
        step = (
            f"{row.label} can no longer be chosen. The {out.used_by.total} agent(s) on it keep "
            "it until each is moved to another voice."
        )
    else:
        step = f"{row.label} can no longer be chosen. No agent uses it."
    return HostedVoiceWriteOut(voice=out, next_step=step)


@router.get(
    "/hosted/agents",
    response_model=HostedVoiceAgentsOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="The agents set to one hosted voice, in every account (admin realm)",
    description=(
        "Every agent, live or not, whose voice is this hosted voice, with its account and "
        "`use` (`live`, `ready`, `not_published`), live ones first, then ready. Read one "
        "voice at a time, for the voice's detail."
    ),
)
async def hosted_voice_agents(
    session: GlobalSession,
    _: VoiceCurator,
    voice_id: Annotated[str, Query(min_length=1, max_length=255)],
    limit: Annotated[int, Query(ge=1, le=MAX_AGENTS_ON_VOICE)] = MAX_AGENTS_ON_VOICE,
) -> HostedVoiceAgentsOut:
    _hosting_engine()
    await read_hosted_voice(session, voice_id)
    agents = await agents_on_hosted_voice(voice_id, limit=limit)
    return HostedVoiceAgentsOut(
        voice_id=voice_id,
        agents=[
            HostedVoiceAgentOut(
                tenant_id=str(a.tenant_id),
                tenant_name=a.tenant_name,
                agent_id=str(a.agent_id),
                agent_name=a.agent_name,
                status=a.status,
                use=a.use,
            )
            for a in agents
        ],
    )


@router.patch(
    "/hosted/display-name",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Set the name clients see for one hosted voice (audited)",
    description=(
        "Clients see this name instead of the provider's; null or blank goes back to the "
        "provider's name. The sync never changes it. For a cloned voice of a real person it "
        "may not contain the speaker's name (`voice_clone_name_reveals_speaker`)."
    ),
)
async def set_hosted_display_name(
    payload: SetDisplayLabelIn, session: GlobalSession, request: Request, principal: VoiceCurator
) -> HostedVoiceWriteOut:
    engine = _hosting_engine()
    before = await read_hosted_voice(session, payload.voice_id)
    row = await set_display_label(
        session, voice_id=payload.voice_id, display_label=payload.display_label
    )
    await _audit(
        session,
        request,
        principal,
        action="ops.hosted_voice_display_name_set",
        voice_id=row.voice_id,
        summary={
            "voice_id": row.voice_id,
            "display_label": row.display_label,
            "previous": before.display_label,
        },
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step=f"Clients see this voice as {row.label}.",
    )


@router.patch(
    "/hosted/tags",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Tag one hosted voice's tone and gender (audited)",
    description=(
        "Clients filter the voice shelf by these. `tones` is the whole set and replaces what "
        "the voice had; `gender_tag` null follows the platform's listing, which names no "
        "gender for its own voices. The sync never changes either."
    ),
)
async def set_hosted_voice_tags(
    payload: SetVoiceTagsIn, session: GlobalSession, request: Request, principal: VoiceCurator
) -> HostedVoiceWriteOut:
    engine = _hosting_engine()
    before = await read_hosted_voice(session, payload.voice_id)
    row = await set_voice_tags(
        session,
        voice_id=payload.voice_id,
        tones=payload.tones,
        gender_tag=payload.gender_tag,
    )
    await _audit(
        session,
        request,
        principal,
        action="ops.hosted_voice_tags_set",
        voice_id=row.voice_id,
        summary={
            "voice_id": row.voice_id,
            "tones": list(row.tones),
            "gender_tag": row.gender_tag,
            "previous_tones": list(before.tones),
            "previous_gender_tag": before.gender_tag,
        },
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step="Clients can now find this voice by these tags.",
    )


def _consent_summary(consent: CloneConsent | None) -> dict[str, object] | None:
    """A consent record for the audit stream. The name and the wording are fingerprinted, not
    copied: the stream is a log (hard rule 6), and the row holds the record itself; a
    fingerprint still proves which record an entry was about."""
    if consent is None:
        return None
    return {
        "speaker_sha256": hashlib.sha256(consent.speaker_name.encode()).hexdigest(),
        "statement_sha256": hashlib.sha256(consent.statement.encode()).hexdigest(),
        "consented_on": consent.given_on.isoformat(),
        "scope": consent.scope,
        "recorded_by": str(consent.recorded_by),
        "recorded_at": consent.recorded_at.isoformat(),
        "document": consent.has_document,
    }


@router.patch(
    "/hosted/person-clone",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Mark or unmark a voice as a cloned voice of a real person (step-up, audited)",
    description=(
        "A voice marked as a person's clone cannot be offered until the speaker's consent is "
        "recorded (D-721). Marking an offered voice that could not stay offered is refused "
        "(`voice_clone_consent_missing`, `voice_clone_name_missing`). Unmarking keeps the "
        "consent record and its document. Requires "
        "`X-Confirm-Action: set_voice_person_clone:<voice_id>`."
    ),
)
async def set_hosted_person_clone(
    payload: SetPersonCloneIn,
    session: GlobalSession,
    request: Request,
    principal: VoiceCurator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> HostedVoiceWriteOut:
    step_up.require(x_confirm_action, person_clone_confirmation(payload.voice_id))
    engine = _hosting_engine()
    row = await set_person_clone(
        session, voice_id=payload.voice_id, person_clone=payload.person_clone
    )
    await _audit(
        session,
        request,
        principal,
        action="ops.voice_person_clone_set",
        voice_id=row.voice_id,
        summary={
            "voice_id": row.voice_id,
            "person_clone": row.person_clone,
            "consent": _consent_summary(row.consent),
        },
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step=(
            "Marked as a cloned voice of a real person. Record the speaker's consent before "
            "offering it."
            if row.person_clone and row.consent is None
            else "Marked as a cloned voice of a real person."
            if row.person_clone
            else "No longer marked as a cloned voice of a real person."
        ),
    )


@router.post(
    "/hosted/clone-consent",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Record a real person's consent to their cloned voice (step-up, audited)",
    description=(
        "Records the speaker's name, the statement they consented to, the date, and the "
        "operator recording it, with an optional signed document (PDF, JPEG or PNG, at most "
        "2 MB, stored sealed), and marks the voice as a person's clone. Replaces an earlier "
        "record; without a new document the stored one is kept. The scope is fixed: calls "
        "made by Calevate clients' agents. Requires "
        "`X-Confirm-Action: record_voice_consent:<voice_id>`."
    ),
)
async def record_hosted_clone_consent(
    session: GlobalSession,
    request: Request,
    principal: VoiceCurator,
    step_up: StepUpGate,
    voice_id: Annotated[str, Form(min_length=1, max_length=255)],
    speaker_name: Annotated[str, Form(min_length=1, max_length=120)],
    statement: Annotated[str, Form(min_length=1, max_length=2000)],
    consented_on: Annotated[date, Form()],
    document: Annotated[UploadFile | None, File()] = None,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> HostedVoiceWriteOut:
    step_up.require(x_confirm_action, consent_confirmation(voice_id))
    engine = _hosting_engine()
    if consented_on > datetime.now(IST).date():
        raise ProblemError(
            kind="validation",
            code="voice_consent_date_future",
            title="The consent date is in the future",
            detail="Consent is recorded on or after the day it was given.",
            remediation="Enter the date the speaker gave their consent.",
        )
    speaker, wording = speaker_name.strip(), statement.strip()
    if not speaker or not wording:
        raise ProblemError(
            kind="validation",
            code="voice_consent_incomplete",
            title="The speaker's name and the consent statement are both needed",
            detail="A consent record names the person and says what they agreed to.",
            remediation="Fill in both, then record the consent again.",
        )
    await read_hosted_voice(session, voice_id)
    key: str | None = None
    if document is not None and document.filename:
        accepted = accept_document(
            filename=document.filename, data=await _read_upload(document, what="document")
        )
        key = await keep_consent_document(voice_id=voice_id, document=accepted)
    if principal.user_id is None:
        # A consent record names the operator who recorded it; an admin principal always has
        # an id, so this is a sentence for an impossible state rather than a CHECK failure.
        raise ProblemError(
            kind="auth",
            code="voice_consent_actor_unknown",
            title="This session has no admin identity",
            detail="A consent record has to name the operator who recorded it.",
        )
    row, replaced = await record_clone_consent(
        session,
        voice_id=voice_id,
        speaker_name=speaker,
        statement=wording,
        given_on=consented_on,
        recorded_by=principal.user_id,
        document_key=key,
    )
    await _audit(
        session,
        request,
        principal,
        action="ops.voice_clone_consent_recorded",
        voice_id=row.voice_id,
        summary={
            "voice_id": row.voice_id,
            "consent": _consent_summary(row.consent),
            "replaced": _consent_summary(replaced),
        },
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step=(
            "The speaker's consent is recorded. "
            + (
                "Give the voice the name clients will see, then offer it."
                if row.display_label is None
                else "The voice can now be offered."
            )
        ),
    )


@router.get(
    "/hosted/clone-consent/document",
    response_class=Response,
    openapi_extra=permission_meta("ops:manage"),
    summary="Download the signed consent for one cloned voice (admin realm, audited)",
    responses={
        200: {
            "description": "The signed consent document.",
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in ("application/pdf", "image/jpeg", "image/png")
            },
        }
    },
)
async def hosted_clone_consent_document(
    session: GlobalSession,
    request: Request,
    principal: VoiceCurator,
    voice_id: Annotated[str, Query(min_length=1, max_length=255)],
) -> Response:
    key = await consent_document_key(session, voice_id=voice_id)
    document = None if key is None else await open_consent_document(voice_id=voice_id, key=key)
    if document is None:
        raise ProblemError.not_found("Consent document")
    await _audit(
        session,
        request,
        principal,
        action="ops.voice_clone_consent_document_read",
        voice_id=voice_id,
        summary={"voice_id": voice_id},
    )
    return Response(
        content=document.data,
        media_type=document.content_type,
        headers={
            "Content-Disposition": attachment_disposition(document.filename, fallback="consent"),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- clones ----------------------------------------------------------------------------


@router.post(
    "/hosted/preview",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Upload a preview clip for one hosted voice (audited)",
    description=(
        "For a voice the platform gives no sample of: an MP3 or WAV clip, at most 2 MB, "
        "stored here and played to clients from Calevate. Replaces any earlier preview."
    ),
)
async def upload_preview(
    session: GlobalSession,
    request: Request,
    principal: VoiceCurator,
    voice_id: Annotated[str, Form(min_length=1, max_length=255)],
    sample: Annotated[UploadFile, File()],
) -> HostedVoiceWriteOut:
    engine = _hosting_engine()
    await read_hosted_voice(session, voice_id)
    data = await _read_upload(sample, what="preview")
    row = await _store_preview(session, voice_id=voice_id, data=data, source="upload")
    await _audit(
        session,
        request,
        principal,
        action="ops.voice_preview_uploaded",
        voice_id=voice_id,
        summary={"voice_id": voice_id, "bytes": len(data)},
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step=f"{row.label} now has a preview.",
    )


@router.post(
    "/hosted/preview/fetch",
    response_model=HostedVoiceWriteOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Speak and store a preview of one hosted voice (audited)",
    description=(
        "The voice's provider speaks one line on our own key (charged per character by the "
        "provider; `text` at most 200 characters), and the clip is stored as its preview."
    ),
)
async def fetch_preview(
    payload: FetchPreviewIn, session: GlobalSession, request: Request, principal: VoiceCurator
) -> HostedVoiceWriteOut:
    engine = _hosting_engine()
    row = await read_hosted_voice(session, payload.voice_id)
    audio = await engine.preview_own_key_voice(
        voice_id=row.vendor_id, text=payload.text, language=payload.language
    )
    data = audio.data
    row = await _store_preview(session, voice_id=row.voice_id, data=data, source="vendor")
    await _audit(
        session,
        request,
        principal,
        action="ops.voice_preview_fetched",
        voice_id=row.voice_id,
        summary={"voice_id": row.voice_id, "bytes": len(data)},
    )
    return HostedVoiceWriteOut(
        voice=await _out(session, row, engine=engine.name),
        next_step=f"{row.label} now has a preview.",
    )


@router.get(
    "/hosted/preview",
    response_class=Response,
    openapi_extra=permission_meta("ops:manage"),
    summary="Play any hosted voice's stored preview (admin realm)",
    description=(
        "The stored preview audio for one hosted voice, added or not and in any state, "
        "served by Calevate. A voice with no stored preview is a 404."
    ),
    responses=PREVIEW_RESPONSES,
)
async def hosted_voice_preview(
    _: VoiceCurator, voice_id: Annotated[str, Query(min_length=1, max_length=255)]
) -> Response:
    return await stored_preview_response(voice_id, offered_only=False)


# --- Studio voices: our Cartesia key ----------------------------------------------------


async def _studio_out(
    session: AsyncSession, engine: HostsVoices, readiness: StudioReadiness, state: OwnVoiceKeyState
) -> StudioVoicesOut:
    if readiness.ready:
        note = "Ready: every Studio call carries our Cartesia key."
    else:
        note = "Not ready: " + " ".join(readiness.missing())
    return StudioVoicesOut(
        key=OwnVoiceKeyOut.of(state),
        ready=readiness.ready,
        cartesia_key_configured=readiness.console_key,
        minute_attested=readiness.minute_attested,
        synthesis_priced=readiness.synthesis_priced,
        voices_listed=readiness.voices_listed,
        missing=readiness.missing(),
        live_studio_agents=await live_studio_agents(session, engine=engine.name),
        explanation=OWN_KEYS_STUDIO_EXPLAINED,
        note=note,
    )


@router.get(
    "/studio-voices",
    response_model=StudioVoicesOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Whether Studio voices can be sold",
)
async def studio_voices(session: GlobalSession, _: VoiceCurator) -> StudioVoicesOut:
    engine = _hosting_engine()
    state = await engine.own_key_state()
    readiness = await studio_readiness(session, engine, developer=state)
    return await _studio_out(session, engine, readiness, state)


# --- our own model (D-764) ------------------------------------------------------------

OWN_KEYS_STUDIO_EXPLAINED: Final = (
    "Every call here carries our Cartesia key, so Studio needs no switching on per client: the "
    "key, its two prices and the list of voices are all of it."
)

OWN_MODEL_EXPLAINED: Final = (
    "Every agent, free-trial ones included, answers on our Google key: Clear agents speak "
    "with Sarvam and Studio agents with Cartesia, each billed at its attested minute, and our "
    "model's tokens are metered apart."
)


#: Where an unofferable default model is fixed (`default_fix`).
DefaultFix = Literal["key", "price", "deployment", "default"]


class OwnModelOut(Strict):
    #: Every condition below holds, so agents can answer calls on our model.
    ready: bool
    #: The model an agent with none of its own runs (`in_call_model_default`).
    default_model: str
    google_key_configured: bool
    #: The default model is permitted on our own-model leg, not limited by Google to earlier
    #: users, its key installed and its price attested (D-817).
    default_offerable: bool
    #: Why it is not, for an operator; null when it is.
    default_reason: str | None
    #: Where that is fixed: `key` (the Google key, Credentials), `price` (the model's price,
    #: Model prices), `deployment` (a deployment, Language models) or `default` (choose
    #: another default model, Voice engine). Null when the default is offerable.
    default_fix: DefaultFix | None
    #: The latest in-call data-use attestation for our Google project permits caller speech
    #: (D-839, gate 41); the dashboard attestation does not count here.
    data_use_attested: bool
    #: The Studio (`byok_llm_voice`) per-minute rate is attested.
    llm_voice_minute_attested: bool
    #: The Google models an agent may run on our key now.
    offerable_models: list[str]
    #: What an operator still has to do, in order.
    missing: list[str]
    #: The prompt size the cost floor adds our model's cost at (`billing/own_model_prompt`),
    #: where it came from, and that model half for the default model. Admin only.
    floor_prompt_tokens: int
    floor_prompt_source: PromptSource
    floor_prompt_basis: str
    #: Null when the default model has no catalogue reference price to strike it at.
    floor_model_inr_per_min: str | None
    #: The fleet's cached input over the last 30 days as a fraction of all input, e.g.
    #: "0.6200" (`ops/own_model_cache`); null until the hourly sweep has measured it or when
    #: no input was counted. The cost floor assumes none of it cached.
    fleet_cache_share: str | None
    #: The own-model calls that figure counts, and when it was measured.
    fleet_cache_calls: int
    fleet_cache_measured_at: datetime | None
    explanation: str
    note: str


def _model_half(model: str, prompt_tokens: int) -> str | None:
    try:
        return str(own_model_floor_inr_per_min(model, prompt_tokens=prompt_tokens))
    except ValueError:
        return None


def default_fix(reason: str | None) -> DefaultFix | None:
    """Where an operator fixes an unofferable default (`llm_models` names one sentence per
    ground): a missing key, an unattested price or a missing deployment each have their own
    place; any other ground (a model Google limits, one the platform does not run) is fixed
    by choosing another default."""
    if reason is None:
        return None
    if reason == NO_CREDENTIAL_REASON:
        return "key"
    if reason == NO_ATTESTED_PRICE_REASON:
        return "price"
    if reason == NO_DEPLOYMENT_REASON:
        return "deployment"
    return "default"


async def _own_model_out(session: AsyncSession, engine: HostsVoices) -> OwnModelOut:
    readiness = await own_model_readiness(session, engine=engine.name)
    basis = await current_prompt_basis()
    fleet = await current_fleet_cache_share()
    note = (
        "Ready: agents answer on our Google key."
        if readiness.ready
        else "Not ready: " + " ".join(readiness.missing())
    )
    share = fleet.totals.share if fleet is not None else None
    return OwnModelOut(
        ready=readiness.ready,
        default_model=readiness.default_model,
        google_key_configured=readiness.google_key,
        default_offerable=readiness.default_offerable,
        default_reason=readiness.default_reason,
        default_fix=default_fix(readiness.default_reason),
        data_use_attested=readiness.data_use_attested,
        llm_voice_minute_attested=readiness.llm_voice_minute_attested,
        offerable_models=list(readiness.offerable_models),
        missing=readiness.missing(),
        floor_prompt_tokens=basis.prompt_tokens,
        floor_prompt_source=basis.source,
        floor_prompt_basis=basis.label,
        floor_model_inr_per_min=_model_half(readiness.default_model, basis.prompt_tokens),
        fleet_cache_share=str(share) if share is not None else None,
        fleet_cache_calls=fleet.totals.calls if fleet is not None else 0,
        fleet_cache_measured_at=fleet.computed_at if fleet is not None else None,
        explanation=OWN_MODEL_EXPLAINED,
        note=note,
    )


@router.get(
    "/own-model",
    response_model=OwnModelOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Whether agents can answer on our own model",
)
async def own_model_status(session: GlobalSession, _: VoiceCurator) -> OwnModelOut:
    return await _own_model_out(session, _hosting_engine())


@router.get(
    "/own-model/cache-shares",
    response_model=CallCacheSharesOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="How much of each listed own-model call's input was served from cache",
    description=(
        "For one client's listed calls (the admin Spend screen's call list), the input "
        "tokens each own-model call counted and the part served from the provider's cache. "
        "A call not on our own model, or metered before the counts were reported, is left "
        "out."
    ),
)
async def own_model_cache_shares(
    _: VoiceCurator,
    tenant_id: Annotated[UUID, Query()],
    call_id: Annotated[list[UUID], Query(max_length=200)],
) -> CallCacheSharesOut:
    async with joined_tenant_session(tenant_id) as tenant:
        shares = await call_cache_shares(tenant, call_id)
    return CallCacheSharesOut(
        calls=[
            CallCacheShareOut(
                call_id=str(cid),
                cached_input_tokens=s.cached_input_tokens,
                input_tokens=s.input_tokens,
                share=str(s.share) if s.share is not None else None,
            )
            for cid, s in shares.items()
        ]
    )


__all__ = [
    "consent_confirmation",
    "person_clone_confirmation",
    "router",
    "sniff_preview_type",
]
