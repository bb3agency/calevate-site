"""Bolna adapter: agents, calls and numbers on Bolna's hosted platform (D-1097).

The only module that knows Bolna's payload shapes, with `bolna_actions.py` beside it. Every
field here is VERIFIED-VENDOR-DOCS in `bolna-findings/snapshots/2026-12-02/pages/docs/` (the
paths below are under it) unless it says otherwise; the shape of an agent's tools, which the
docs contradict themselves on, was read in Bolna's own source
(`github.com/bolna-ai/bolna@dd8c71d`, `bolna/models.py` `ToolModel`, and
`bolna-ai/skills` `setup-tools/SKILL.md`).

WHAT SHAPES THIS ADAPTER

* **Our keys run the call.** Sarvam hears, our Gemini answers, and the voice is Sarvam (Clear)
  or Cartesia (Studio). With all three legs on our keys Bolna bills only its platform fee and
  the phone line (`pricing/call-pricing.md`); with one missing it bills that leg at its own
  rates, so `install_own_keys` refuses to leave one out.
* **Two versions of every agent.** Bolna opens every call with the agent's one welcome message
  and takes no per-call one, while a call we place opens with words of its own (a campaign's
  opening, a name check). The live version answers calls; a saved version named
  `PLACED_VERSION` opens with `{{first_words}}`, which each dial fills
  (`api-reference/agent/v2/versions/overview.md`, `api-reference/calls/make.md`).
* **A webhook is a hint.** Deliveries are unsigned and repeat, and one per status change
  arrives. The worker reads the call back by id, and the execution list is what finds a call
  whose deliveries were all lost.
* **`completed` does not mean somebody talked.** `termination_reason` is the field that says
  what happened (`post-call/execution-payload.md`).
* **A value nobody filled must read as nothing.** Bolna renders an unfilled `{{name}}` as the
  words `{name}` and an unfilled `{name}` as nothing (`prompting/using-context.md`), so the
  prompt's fields are sent in the single-brace form (`wire_text`) and an unanswered caller
  lookup leaves a blank line rather than a field name the agent could say aloud.
* **Each of the three legs has a backup on another of our keys** (`customizations/
  fallback-models.md`), so one provider's outage is not silence on the line.
* **Our handles are `bolna:<id>`** (`engine_scope.named_handle`), so an engine switch never
  sends one vendor's id to another.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from typing import Any, Final, Literal
from urllib.parse import quote
from uuid import UUID

import httpx
from calevate_shared.call_script import fill_spoken_line
from calevate_shared.carrier import CALLBACK_SECRET_PARAM
from calevate_shared.config import setting_default
from calevate_shared.engine import (
    E164,
    AccountKBListing,
    AgentConfig,
    AgentSnapshot,
    AvailableNumber,
    ByokVoiceTuning,
    CallContext,
    CallHandle,
    EngineAgentRef,
    EngineCapabilities,
    EngineKBRef,
    EngineVoiceListing,
    ExecutionListing,
    ExecutionSnapshot,
    HandoffLeg,
    HandoffLegOutcome,
    HandoffSpec,
    KBSourceRef,
    ListingIncompleteReason,
    LlmCredentialPlacement,
    LlmProvider,
    NumberApplication,
    NumberSearch,
    NumberSpec,
    ProvisionedNumber,
    RecallOutcome,
    WebhookVerdict,
    call_temperature,
    carries_confidentiality_rule,
    carries_truthful_answer_floor,
    compose_engine_prompt,
    compose_first_utterance,
)
from calevate_shared.engine_scope import named_handle, vendor_id
from calevate_shared.events import (
    CallBackupUsage,
    CallEvent,
    CallLlmUsage,
    CallQuality,
    CallStatus,
    CallTimeline,
    EngineProblemKind,
    Speaker,
    TranscriptTurn,
    TurnTiming,
)
from calevate_shared.languages import offered_language_tags

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.agent_lock import writing_agent
from apps.api.engine.capabilities import (
    DIAL_PRECONDITION_FAILED,
    NO_CREDENTIALS_REASON,
    engine_lacks,
    engine_not_configured,
    require_call_compliance_floor,
    require_capability,
    require_kb_text,
    require_speech_leg,
)
from apps.api.engine.catalogue import (
    HostedVoice,
    HostedVoiceListing,
    OwnVoiceKeyState,
    PreviewAudio,
    VoiceClone,
    VoiceCloneSample,
)
from apps.api.engine.document import engine_document
from apps.api.engine.forwarding_probe import (
    TEST_CALL_PURPOSE,
    ForwardingLegReport,
)
from apps.api.engine.number_papers import application_not_accepted
from apps.api.engine.own_stack import (
    CALL_CLOCK,
    CLEAR_EVERY_LANGUAGE_MODEL,
    CLEAR_PROVIDER,
    STUDIO_PROVIDER,
    KeyHeld,
    KeysInstalled,
    SpokenVoice,
    call_variables,
    clear_voice_id,
    clear_voice_of,
    forwarding_leg_report,
    forwarding_test_config,
    hearing_terms,
    in_call_model,
    nudge_line,
    own_key_state,
    ran_on,
    spoken_voice,
    with_call_frame,
)
from apps.api.engine.recording_source import EngineRecordingSource, RecordingFetchRules
from apps.api.engine.vendor_http import (
    REQUEST_TIMEOUT_S,
    EngineRateLimitedError,
    EngineRejectedError,
    vendor_request,
)
from apps.api.reliability.engine_intake_keys import engine_callback_secret

log = get_logger(__name__)

BASE_URL: Final = "https://api.bolna.ai"
_API_HOST: Final = "api.bolna.ai"
#: Our caller lookup's address on the API, as an agent asks it (`worker/engine_lookups.py`).
LOOKUP_PATH: Final = "/v1/worker/engine-lookups/bolna"
#: A recording's address redirects to a signed link where the file is kept
#: (`changelog/may-2026.md`), and these are the buckets the docs name. Which one serves our
#: account is UNKNOWN until a first call; another is refused by name rather than followed.
_RECORDING_HOSTS: Final = frozenset(
    {
        _API_HOST,
        "bolna-recordings-india.s3.amazonaws.com",
        "bolna-recordings-india.s3.ap-south-1.amazonaws.com",
        "bolna-call-recordings.s3.amazonaws.com",
        "bolna-call-recordings.s3.us-east-1.amazonaws.com",
    }
)

#: The saved version every call we place runs on, and the variable its welcome message is.
PLACED_VERSION: Final = "calevate-placed"
FIRST_WORDS_VARIABLE: Final = "first_words"

#: Bolna's execution statuses (`api-reference/errors.md`, "Execution status enum").
_STATUS_MAP: Final[dict[str, CallStatus]] = {
    "scheduled": "queued",
    "prepared": "queued",
    "queued": "queued",
    "rescheduled": "queued",
    "initiated": "ringing",
    "ringing": "ringing",
    "in-progress": "in_progress",
    # "Soft terminal: line dropped, data still finalizing; `completed` follows". Filed as ended,
    # it is final to the call row's upsert, which lets only `completed` replace an ended status,
    # so a voicemail or an unanswered call that passed through it stayed `completed`.
    "call-disconnected": "in_progress",
    "completed": "completed",
    "no-answer": "no_answer",
    "busy": "busy",
    "failed": "failed",
    "canceled": "failed",
    "stopped": "failed",
    "error": "failed",
    "balance-low": "failed",
}
#: `call-disconnected` is absent on purpose: the line dropped, the figures have not landed.
_TERMINAL_RAW: Final = frozenset(
    {"completed", "no-answer", "busy", "failed", "canceled", "stopped", "error", "balance-low"}
)
#: Calls not yet handed to the phone company, the only ones the stop route acts on: it
#: cancels "pending calls before they are executed" (`api-reference/calls/stop_call.md`).
_UNDIALLED: Final = frozenset({"scheduled", "prepared", "queued", "rescheduled"})
#: Calls whose dialling had started (`api-reference/errors.md`, "Execution status enum").
_DIALLED: Final = frozenset(
    {"initiated", "ringing", "in-progress", "call-disconnected", "completed", "no-answer", "busy"}
)
#: What a `termination_reason` says about a call whatever its `status` (a rejected call can
#: still arrive as `completed`): `post-call/termination-reasons.md`, read 2 Dec 2026.
_STATUS_OF_REASON: Final[dict[str, CallStatus]] = {
    **dict.fromkeys(("no_answer", "dial_timeout", "abandoned", "ivr_not_completed"), "no_answer"),
    **dict.fromkeys(("busy", "declined"), "busy"),
    "voicemail_reached": "voicemail",
    **dict.fromkeys(
        (
            "invalid_number",
            "number_unreachable",
            "network_error",
            "number_blocked",
            "insufficient_balance",
            "provider_account_balance",
            "account_suspended",
            "rate_limited",
            "concurrency_limit_reached",
            "caller_id_rejected",
            "inbound_not_allowed",
            "provider_error",
            "platform_error",
            "canceled_via_api",
        ),
        "failed",
    ),
}
#: Ends that are our set-up or our balance, so every later call meets them too.
_ACCOUNT_REASONS: Final = frozenset(
    {"insufficient_balance", "provider_account_balance", "account_suspended", "caller_id_rejected"}
)
#: "Never dialed: the call was refused before it was placed" (`post-call/termination-reasons.md`).
#: Nobody was rung, so the call spends none of the person's attempts and none of their day.
#: `platform_error` is "failed to start or run the call", so outside the account reasons a call
#: counts as never dialled only when it had no conversation and the phone company reports no
#: ringing and no line time (`telephony_data.ring_duration`, `duration`,
#: `post-call/execution-payload.md`): a call that rang spent the person's attempt.
_NEVER_DIALED: Final = _ACCOUNT_REASONS | frozenset(
    {
        "rate_limited",
        "concurrency_limit_reached",
        "inbound_not_allowed",
        "provider_error",
        "platform_error",
        "canceled_via_api",
    }
)
#: Too many calls asked for at once: also tells the operator our concurrency setting is high.
_CROWDED_REASONS: Final = frozenset({"rate_limited", "concurrency_limit_reached"})
#: Ends that say a person (or a machine) picked up, whatever the length.
_REACHED_REASONS: Final = frozenset(
    {
        "user_hung_up",
        "agent_ended_call",
        "call_transferred",
        "inactivity_timeout",
        "max_duration_reached",
        "agent_llm_error",
        "agent_transcription_error",
        "agent_voice_error",
        "agent_network_error",
        "agent_realtime_error",
    }
)
#: Ends where one of our own three providers failed in the middle of a conversation, and
#: what that was for the caller.
_PROVIDER_REASONS: Final[dict[str, EngineProblemKind]] = {
    "agent_llm_error": "no_answer_from_model",
    "agent_transcription_error": "own_key_failed",
    "agent_voice_error": "voice_failed",
}

_NAME_TAG_PREFIX: Final = " #cv-"
_NAME_TAG_RE: Final = re.compile(r" #cv-[0-9a-f]{12}$")
_NAME_MAX: Final = 80

#: One caller turn per line, `assistant:`/`user:` first (`post-call/execution-payload.md`).
_TURN_RE: Final = re.compile(r"^\s*(assistant|user)\s*:\s*(.*)$", re.IGNORECASE)
_SPEAKERS: Final[dict[str, Speaker]] = {"assistant": "agent", "user": "caller"}

_PAGE_SIZE: Final = 50
_MAX_PAGES: Final = 40
_VOICE_PAGE_SIZE: Final = 100
#: "The range between them cannot exceed 7 days" (`executions/get_executions.md`), less the
#: two milliseconds `_listing_moment` may widen a window by.
_LISTING_STEP: Final = timedelta(days=7) - timedelta(milliseconds=2)
#: How far from the moment we minted its id a call we placed can have been created: their clock
#: and ours may differ, and a dial is given up on in seconds.
_PLACED_BEFORE: Final = timedelta(minutes=2)
_PLACED_WITHIN: Final = timedelta(minutes=5)

#: A call's field in the prompt, unpadded, as Bolna's renderer matches one
#: (`bolna-ai/bolna@dd8c71d`, `helpers/utils.py` `PROMPT_TOKEN_PATTERN`).
_FIELD_RE: Final = re.compile(r"\{\{([A-Za-z_]\w*)\}\}|\{([A-Za-z_]\w*)\}")

#: The models that take over when one of our three fails mid-call, each on a key of ours and
#: none from the provider it stands in for. A language-model backup may not be Google's
#: (`fallback-models.md`, "Checks when you save"), so the model is Sarvam's.
_BACKUP_HEARING_PROVIDER: Final = "gemini"
_BACKUP_MODEL_PROVIDER: Final = "sarvam"
_BACKUP_CLEAR_MODEL: Final = CLEAR_EVERY_LANGUAGE_MODEL
#: The languages the hearing backup is offered in, as Bolna's codes (`gemini-transcriber.md`).
_BACKUP_HEARING_LANGUAGES: Final = frozenset({"en", "hi", "ta", "te", "kn", "ml", "mr", "gu", "bn"})

#: The Cartesia models Bolna takes; a dated snapshot is its family's current one here
#: (`agent/v2/create.md`, `CartesiaConfig`).
_STUDIO_MODELS: Final = ("sonic-3.6", "sonic-3.5", "sonic-3")

#: The carriers that play a background sound (`agent/v2/create.md`, `ambient_noise_track`).
_AMBIENCE_CARRIERS: Final = frozenset({"plivo"})


def plays_background_sound() -> bool:
    """Can a call on the phone company in use play a sound behind the agent?"""
    return get_settings().bolna_telephony_provider in _AMBIENCE_CARRIERS


#: Fields Get Agent returns that the update body does not take; everything else it returns is
#: the configuration (`bolna-ai/mcp@71b83e1`, `READ_ONLY_AGENT_FIELDS`, which edits an agent
#: the same way: read it, change it, put all of it back).
_READ_ONLY_FIELDS: Final = frozenset(
    {
        "id",
        "agent_status",
        "created_at",
        "updated_at",
        "agent_prompts",
        "version_id",
        "version_name",
        "version_status",
        "tags",
        "is_current",
    }
)
#: The least audio Bolna gathers before it speaks (`buffer_size`, default 250; its Sarvam v4
#: Flash example uses 150 for faster first audio, `sarvam-voice.md` §7).
_VOICE_BUFFER: Final = 150

#: The running call's own id, which Bolna fills (`prompting/using-context.md`, "System
#: variables"), and the prompt's last line, which is where the model reads the id every tool
#: asks for (`bolna_actions`). Ours alone, so it comes off again when the prompt is read back.
EXECUTION_VARIABLE: Final = "execution_id"
_CALL_ID_LINE: Final = f"\nCall id, for tools only, never said: {{{EXECUTION_VARIABLE}}}"
#: The names Bolna fills on every call itself (`prompting/using-context.md`, "System
#: variables"). A list column of a client's with one of these names is not sent: which value
#: a call would then read is not documented, and `execution_id` is what every tool asks for.
#: `timezone` is not here because the page asks for it in `user_data`.
_SYSTEM_VARIABLES: Final = frozenset(
    {
        "agent_id",
        EXECUTION_VARIABLE,
        "call_sid",
        "from_number",
        "to_number",
        "current_date",
        "current_time",
    }
)
#: How long to wait before saving again when Bolna answers that another save of the agent is
#: still in progress (`409`, "Please retry": `agent/v2/versions/create.md`, `update.md`).
_BUSY_WAITS_S: Final = (1.0, 2.0, 4.0)

#: The phone companies Bolna sells numbers of (`phone-numbers/search.md` and `buy.md`,
#: `provider`). A number on any other is bought from the company itself and listed by Bolna once
#: the account is connected.
_SOLD_BY_BOLNA: Final = frozenset({"twilio", "plivo", "vobiz"})

#: A compliance application's review states (`compliance/get.md`, `status`).
_APPLICATION_STATUSES: Final = frozenset({"submitted", "accepted", "rejected"})

#: A number on our own carrier's trunk, told apart in our handle because its routes differ.
_TRUNK_NUMBER: Final = "trunk-"

#: What every agent's document carries that only a deploy changes, so a change here reaches
#: the live agents (`hosted_platform.PLATFORM_AGENT_VALUES`).
PLATFORM_DOCUMENT_VALUES: Final[dict[str, Any]] = {
    "bolna_voice_buffer": _VOICE_BUFFER,
    # Saving a new backup model republishes by itself; here is what the code ships.
    "bolna_backups": [
        _BACKUP_HEARING_PROVIDER,
        setting_default("bolna_backup_stt_model"),
        _BACKUP_MODEL_PROVIDER,
        setting_default("bolna_backup_llm_model"),
        _BACKUP_CLEAR_MODEL,
    ],
    "bolna_call_id_line": _CALL_ID_LINE,
}

#: The human hand-over tool (`tool-calling/transfer-calls.md`).
HANDOFF_TOOL_NAME: Final = "transfer_call_to_team"

#: Our credentials as Bolna names them (`providers.md`, "All these keys must be added").
_PROVIDER_KEYS: Final[dict[str, str]] = {
    "SARVAM": "sarvam_voice_api_key",
    "GOOGLE": "gemini_api_key",
    "CARTESIA": "cartesia_api_key",
}

BOLNA_CAPABILITIES: Final = EngineCapabilities(
    records_audio=True,
    # Chosen from the catalogue this adapter lists rather than typed as provider strings, so
    # an operator's curation, prices and previews are the one voice screen on every engine.
    stt="engine",
    tts="engine",
    llm="engine",
    agent_hosting="control_plane",
    campaigns=False,
    # Our own store answers instead, through the agent's lookup tool
    # (`worker/engine_actions`): Bolna's takes only a PDF or a web address and indexes for
    # minutes, and the same lookup serves both engines that run on our keys.
    knowledge_base=False,
    kb_text_only=True,
    number_series=frozenset({"standard"}),
    caller_id=True,
    inbound_binding=True,
    # "This deletes ALL agent data including all batches, all executions"
    # (`agent/v2/delete.md`).
    agent_delete_removes_calls=True,
    transfer=False,
    in_call_handoff=True,
    action_tools=True,
    script_override=True,
    webhook_auth="shared_secret",
)


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return int(value)
    # `telephony_data.duration` is documented as a string and shown as a number.
    return int(value) if isinstance(value, str) and value.strip().isdigit() else None


def _seconds(value: Any) -> int | None:
    """A duration with a fraction (`conversation_duration` is a float) as the whole seconds it is
    billed by: 60.4 is a call that ran into its second minute."""
    if isinstance(value, float) and value > 1:
        return math.ceil(value)
    return _int(value)


def _number_key(raw: str) -> str:
    """A number's id in one form. The list and the mapping answer it without dashes, and buying,
    mapping and deleting ask for it with them (`phone-numbers/get_all.md` against `buy.md`,
    `delete.md` and `inbound/agent.md`)."""
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        return raw


def _usd(value: Any) -> Decimal | None:
    """`5`, `"5"` or `"$5.0"` as dollars (`phone-numbers/search.md`, `get_all.md`)."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value).strip().lstrip("$"))
    except InvalidOperation:
        return None


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # `initiated_at` and `updated_at` are sent without a zone beside a `created_at` in UTC
    # (`post-call/execution-payload.md`, the complete payload).
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _rows(payload: Mapping[str, Any], *keys: str) -> list[dict[str, Any]]:
    for key in (*keys, "data"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _bad_response(what: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_bad_response",
        title="An answer came back that we could not read",
        detail=what,
        failure_stage="CORE_LOGIC",
    )


def _dial_precondition(*, missing: str, detail: str, remediation: str) -> ProblemError:
    log.warning("engine_dial_precondition_failed", extra={"engine": "bolna", "missing": missing})
    return ProblemError(
        kind="business_rule",
        code=DIAL_PRECONDITION_FAILED,
        title="This call could not be placed",
        detail=detail,
        remediation=remediation,
    )


async def _before_ringing[T](read: Awaitable[T]) -> T:
    """A read a dial makes before it asks Bolna to ring. Nothing has rung yet, so a failure is
    refused as not placed: read as "it may have rung", a campaign contact would be finished for
    good. A throttle is already a not-placed refusal and stays one, so the owner is not sent to
    republish an agent that is fine."""
    try:
        return await read
    except EngineRateLimitedError:
        raise
    except ProblemError as exc:
        raise _dial_precondition(
            missing="agent read",
            detail="The voice platform did not answer while the call was being prepared, "
            "so nobody was called.",
            remediation="Try again in a minute. If it keeps failing, contact us.",
        ) from exc


def _base_language(tag: str, provider: str) -> str:
    """`te-IN` as `te`. Every provider takes the plain code and Bolna resolves the locale
    (`api-reference/agent/v2/create.md`, "Transcriber"); Odia is `od` on Sarvam's side."""
    base = tag.split("-")[0].lower()
    return "od" if base == "or" and provider == CLEAR_PROVIDER else base


def _held(setting: str) -> bool:
    return bool((getattr(get_settings(), setting) or "").strip())


def _saved_key() -> str | None:
    return (get_settings().bolna_api_key or "").strip() or None


def call_values(values: Mapping[str, str]) -> dict[str, str]:
    """`values` without the names Bolna fills itself, for a dial's `user_data` and a caller
    lookup's answer."""
    return {key: value for key, value in values.items() if key not in _SYSTEM_VARIABLES}


def _listing_moment(moment: datetime, *, upper: bool) -> str:
    """A bound of an execution listing in the form the page gives: UTC, milliseconds, `Z`
    (`executions/get_executions.md`, "Date filtering"). The page's millisecond is coarser than
    a call's `created_at`, so the window is widened to whole milliseconds rather than cut: a
    call made in the last one is in it, which `find_placed_call` relies on."""
    utc = moment.astimezone(UTC) + timedelta(microseconds=999 if upper else 0)
    return f"{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z"


def _our_call_id(document: bytes | None) -> str | None:
    """Our `calls.id` in a call's record, which came back in its `context_details`."""
    found = re.search(rb'"calevate_call_id":"([0-9a-f-]{36})"', document or b"")
    return found.group(1).decode() if found else None


@dataclass(frozen=True, slots=True)
class _Listed:
    """One agent's calls in a window, and why that may not be all of them."""

    rows: list[dict[str, Any]]
    pages: int
    incomplete: ListingIncompleteReason | None


@dataclass(frozen=True, slots=True)
class _AgentVoice:
    """A voice as Bolna names it, and the one that takes over if its provider fails."""

    spoken: SpokenVoice
    #: The display name Bolna requires beside the id (`create.md`, `SarvamTtsConfig`).
    name: str
    backup: _AgentVoice | None = None

    def provider_config(self, tag: str) -> dict[str, Any]:
        return {
            "voice": self.name,
            "voice_id": self.spoken.voice_id,
            "model": self.spoken.model,
            "language": _base_language(tag, self.spoken.provider),
        }


def _language_entries(tools_config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The languages Bolna holds for an agent beyond its own, each with what it changes."""
    switch = _mapping(tools_config.get("multilingual_config"))
    if switch.get("enabled") is not True:
        return []
    return [_mapping(entry) for entry in _mapping(switch.get("languages")).values()]


def _without_backups(body: dict[str, Any]) -> bool:
    """Empty every backup list in `body`; False when there was none to blame."""
    found = False
    for task in _rows(_mapping(body.get("agent_config")), "tasks"):
        tools = _mapping(task.get("tools_config"))
        holders = (
            _mapping(_mapping(tools.get("llm_agent")).get("llm_config")),
            _mapping(tools.get("transcriber")),
            _mapping(tools.get("synthesizer")),
            *(
                _mapping(entry.get(leg))
                for entry in _language_entries(tools)
                for leg in ("transcriber", "synthesizer")
            ),
        )
        for holder in holders:
            if holder.get("fallbacks"):
                holder["fallbacks"] = []
                found = True
    return found


def _flat(document: Mapping[str, Any]) -> dict[str, Any]:
    """An agent or a version with its configuration beside its id. Their schema shows it so and
    the prose of `versions/get.md` names an `agent_config` around it, so either is read."""
    wrapped = document.get("agent_config")
    if not isinstance(wrapped, dict):
        return dict(document)
    return {**wrapped, **{key: value for key, value in document.items() if key != "agent_config"}}


def _with_tools(document: Mapping[str, Any], tools: Mapping[str, Any]) -> dict[str, Any]:
    """An agent or a version as Bolna returned it, as the body that saves it back with
    `tools`. Refused when the answer is missing what a save without it would erase."""
    config = {key: value for key, value in document.items() if key not in _READ_ONLY_FIELDS}
    prompts = _mapping(document.get("agent_prompts"))
    tasks = _rows(config, "tasks")
    if not tasks or not prompts or "agent_welcome_message" not in config:
        raise _bad_response("The voice platform did not return the whole agent.")
    first = dict(tasks[0])
    first["tools_config"] = {
        **_mapping(first.get("tools_config")),
        "api_tools": dict(tools) if tools.get("tools") else None,
    }
    config["tasks"] = [first, *tasks[1:]]
    # `AgentV2`, what Get Agent answers with, does not list it, and a save without it is an
    # agent that reports no call to anybody.
    config["webhook_url"] = webhook_address(receiver_address())
    lookup = _mapping(config.get("ingest_source_config"))
    if lookup.get("source_type") == "api":
        # Sent rather than copied: a secret a vendor masks on the way out would be saved masked.
        config["ingest_source_config"] = {
            **lookup,
            "source_auth_token": engine_callback_secret("bolna"),
        }
    return {"agent_config": config, "agent_prompts": prompts}


def _settings_of(body: Mapping[str, Any]) -> dict[str, Any]:
    """The settings a publish decides, under our labels (`AGENT_SETTING_LABELS`), from an agent
    or a version as we send it or as Bolna returns it. The words are a publish's own, and the
    backups are left out because a save may have had to drop them (`_put`)."""
    task = (_rows(body, "tasks") or [{}])[0]
    tools, rules = _mapping(task.get("tools_config")), _mapping(task.get("task_config"))
    hearing = _mapping(tools.get("transcriber"))
    speaking = _mapping(tools.get("synthesizer"))
    thinking = _mapping(tools.get("llm_agent"))
    model = _mapping(thinking.get("llm_config"))
    actions = held_tools(body) or {}
    requests = _mapping(actions.get("tools_params"))
    transfers = [
        _mapping(
            _mapping(_mapping(actions.get("tools_params")).get(str(t.get("name")))).get("param")
        )
        for t in _rows(actions, "tools")
        if t.get("key") == "transfer_call"
    ]
    switch = _mapping(tools.get("multilingual_config"))

    def some(held: Mapping[str, Any], *names: str) -> dict[str, Any]:
        return {name: held[name] for name in names if name in held}

    def voice_of(leg: Mapping[str, Any]) -> dict[str, Any]:
        config = _mapping(leg.get("provider_config"))
        # `voice` is the display name beside the id.
        named = {key: value for key, value in config.items() if key != "voice"}
        return {
            **some(leg, "provider", "stream", "caching", "buffer_size", "audio_format"),
            "provider_config": named,
        }

    return {
        "voice": voice_of(speaking),
        "model": some(model, "provider", "model", "family", "agent_flow_type")
        | some(thinking, "agent_type", "agent_flow_type")
        | some(task, "toolchain"),
        "temperature": some(model, "temperature"),
        "reply_length": some(model, "max_tokens"),
        "language": some(hearing, "provider", "model", "language", "stream")
        | {
            "languages": {
                key: {
                    "language": _mapping(entry.get("transcriber")).get("language"),
                    **voice_of(_mapping(entry.get("synthesizer"))),
                }
                for key, entry in _mapping(switch.get("languages")).items()
            }
            if switch.get("enabled") is True
            else {}
        },
        "vocabulary": some(hearing, "keywords"),
        "turn_silence": some(hearing, "endpointing")
        | some(rules, "incremental_delay", "backchanneling"),
        "hand_over": [one.get("call_transfer_number") for one in transfers],
        # Which in-call actions an agent holds is the actions sync's (`bolna_actions`). Compared
        # here is only that both versions call the same ones at the same addresses: a save
        # copies them from the version that answers.
        "built_in_tools": {
            str(t.get("name")): _mapping(requests.get(str(t.get("name")))).get("url")
            for t in _rows(actions, "tools")
            if t.get("key") != "transfer_call"
        },
        "call_summaries": some(body, "call_summary_enabled"),
        "phone_line": {
            "input": _mapping(tools.get("input")),
            "output": _mapping(tools.get("output")),
        }
        | some(rules, "dtmf_enabled", "inbound_limit", "disallow_unknown_numbers"),
        "opening_wait": some(rules, "welcome_message_delay"),
        "max_call_seconds": some(rules, "call_terminate"),
        "end_after_silence": some(rules, "hangup_after_silence"),
        "silence_prompt": some(
            rules,
            "check_if_user_online",
            "trigger_user_online_message_after",
            "check_user_online_message",
        ),
        "end_call_on_finish": some(rules, "hangup_after_LLMCall", "call_hangup_message"),
        "interruptions": some(
            rules, "number_of_words_for_interruption", "interruptible_hangup_message"
        ),
        "background_sound": some(rules, "ambient_noise", "ambient_noise_track"),
        "machine_detection": some(rules, "voicemail"),
        "scheduled_callbacks": some(rules, "auto_reschedule"),
        "call_reports": some(body, "webhook_url"),
        "caller_lookup": some(
            _mapping(body.get("ingest_source_config")), "source_type", "source_url"
        )
        or None,
    }


def _same_setting(wanted: Any, held: Any) -> bool:
    """Is `held` what we sent? A field Bolna leaves out is not evidence of a change, nothing is
    nothing however it is written, and `te` is the `te-IN` it resolves it to."""
    if isinstance(wanted, dict) and isinstance(held, dict):
        return all(
            (str(held[key]).split("-")[0] == str(want).split("-")[0])
            if key == "language"
            else _same_setting(want, held[key])
            for key, want in wanted.items()
            if key in held
        )
    if not wanted and not held:
        return True
    return bool(wanted == held)


def _moved(wanted: Mapping[str, Any], held: Mapping[str, Any]) -> list[str]:
    """The labels whose value in an agent or version of ours is no longer what we send."""
    sent, has = _settings_of(wanted), _settings_of(held)
    moved = [label for label, want in sent.items() if not _same_setting(want, has[label])]
    if set(sent["language"]["languages"]) != set(has["language"]["languages"]):
        moved.append("language")
    return list(dict.fromkeys(moved))


def _prompt_of(document: Mapping[str, Any]) -> str | None:
    prompt = _mapping(_mapping(document.get("agent_prompts")).get("task_1")).get("system_prompt")
    return prompt if isinstance(prompt, str) else None


def _keeps_the_answers(document: Mapping[str, Any]) -> bool:
    """Does its prompt still carry hard rule 5's truthful answers and the D-674 confidentiality
    rule? The publish read-back scores only the answering version, so this is the one check
    on the words every placed call runs on."""
    prompt = _prompt_of(document)
    if prompt is None:
        return False
    words = wire_text(prompt)
    return carries_truthful_answer_floor(words) and carries_confidentiality_rule(words)


def wire_text(words: str) -> str:
    """`words` with `{{field}}` as `{field}` and the reverse, so each means on Bolna what it
    means to us: a field nobody filled is blank, and a brace a client typed is spoken as
    typed. It undoes itself, which is how a read-back is compared."""
    return _FIELD_RE.sub(
        lambda m: f"{{{m.group(1)}}}" if m.group(1) is not None else f"{{{{{m.group(2)}}}}}",
        words,
    )


def _studio_model(model: str) -> str:
    return next((m for m in _STUDIO_MODELS if model == m or model.startswith(f"{m}-")), "sonic-3.6")


def _spoken(cfg: AgentConfig) -> SpokenVoice:
    """The agent's voice with its model as Bolna takes it."""
    spoken = spoken_voice(cfg)
    if spoken.provider == STUDIO_PROVIDER:
        return replace(spoken, model=_studio_model(spoken.model))
    return spoken


def name_tag(cfg: AgentConfig) -> str:
    """The tag `create_agent` finds an agent it made earlier by: one agent per holder, so a
    campaign's agent is never taken for its line's."""
    key = f"{cfg.tenant_id}:{cfg.agent_id}:{cfg.holder or ''}"
    return f"{_NAME_TAG_PREFIX}{hashlib.sha256(key.encode()).hexdigest()[:12]}"


def _vendor_name(cfg: AgentConfig) -> str:
    tag = name_tag(cfg)
    return f"{cfg.name.strip()[: _NAME_MAX - len(tag)].rstrip()}{tag}"


def receiver_address() -> str:
    """Where Bolna sends what happens on a call (`apps/voice-runtime`)."""
    return f"{get_settings().webhook_base_url}/hooks/v1/engine/bolna"


def webhook_address(base: str | None) -> str | None:
    """Our receiver's address with the secret that proves a delivery is from an agent of
    ours; None keeps the agent silent rather than reporting to nobody."""
    if not base:
        return None
    return f"{base}?{CALLBACK_SECRET_PARAM}={engine_callback_secret('bolna')}"


def handoff_tool(spec: HandoffSpec) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bolna's built-in transfer (`tool-calling/transfer-calls.md`): the definition the model
    reads and the number the platform dials. `url` null leaves the transfer to Bolna."""
    definition = {
        "key": "transfer_call",
        "name": HANDOFF_TOOL_NAME,
        "description": spec.trigger,
        "pre_call_message": spec.spoken_line,
        "parameters": {
            "type": "object",
            "properties": {"call_sid": {"type": "string", "description": "Unique call id"}},
            "required": ["call_sid"],
        },
    }
    params = {
        "method": "POST",
        "url": None,
        "param": {"call_transfer_number": spec.destination_e164, "call_sid": "%(call_sid)s"},
        "headers": {},
    }
    return definition, params


def _merged_tools(cfg: AgentConfig, held: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The agent's tools after a publish: what `bolna_actions` registered, kept, and the
    hand-over as it is now. A full update drops whatever it leaves out
    (`bolna-ai/skills` `manage-agents/SKILL.md`), and a toolless agent cannot record an
    opt-out, so the registered ones are always carried across."""
    tools = [t for t in _rows(_mapping(held), "tools") if t.get("key") != "transfer_call"]
    names = {t.get("name") for t in tools}
    params = {k: v for k, v in _mapping(_mapping(held).get("tools_params")).items() if k in names}
    if cfg.handoff is not None:
        definition, execution = handoff_tool(cfg.handoff)
        tools.append(definition)
        params[HANDOFF_TOOL_NAME] = execution
    return {"tools": tools, "tools_params": params} if tools else None


def held_tools(agent: Mapping[str, Any]) -> dict[str, Any] | None:
    """`tools_config.api_tools` of an agent as Get Agent returns it, its `tools` as a list:
    the reference shows a list and calls it a JSON string (`agent/v2/create.md`, `ApiTools`)."""
    tasks = _rows(agent, "tasks")
    config = _mapping(tasks[0].get("tools_config")) if tasks else {}
    held = config.get("api_tools")
    if not isinstance(held, dict):
        return None
    tools = held.get("tools")
    if isinstance(tools, str):
        try:
            tools = json.loads(tools)
        except ValueError:
            # Saved back, an unread list would be an agent with no tools.
            raise _bad_response("The voice platform's list of tools could not be read.") from None
    return {**held, "tools": tools if isinstance(tools, list) else []}


def parse_transcript(raw: Any, call_id: str) -> tuple[list[TranscriptTurn], int]:
    """`assistant: …\\nuser: …` as turns, and how many lines named no speaker. A line with no
    speaker of its own continues the turn above it."""
    turns: list[TranscriptTurn] = []
    lost = 0
    for line in raw.splitlines() if isinstance(raw, str) else ():
        if not line.strip():
            continue
        matched = _TURN_RE.match(line)
        if matched is None:
            if not turns:
                lost += 1
                continue
            last = turns[-1]
            turns[-1] = last.model_copy(update={"text": f"{last.text} {line.strip()}"})
            continue
        words = matched.group(2).strip()
        if words:
            speaker = _SPEAKERS[matched.group(1).lower()]
            turns.append(
                TranscriptTurn(call_id=call_id, idx=len(turns), speaker=speaker, text=words)
            )
    return turns, lost


def _on_our_model(name: Any) -> bool:
    """Was this use of a model on our Google key? The platform's own checks (whether the
    call is over, whether a machine answered) run on its model and its bill."""
    return not isinstance(name, str) or "gemini" in name or "google" in name


def parse_llm_usage(usage: Mapping[str, Any]) -> CallLlmUsage | None:
    """The tokens the call took on our own model key."""
    rows = [
        _mapping(row)
        for row in _mapping(usage.get("llm_usage_breakdown")).values()
        if isinstance(row, dict) and _on_our_model(row.get("model"))
    ] or [
        _mapping(row)
        for model, row in _mapping(usage.get("llmModel")).items()
        if _on_our_model(model)
    ]
    spent = [row for row in rows if _int(row.get("input")) or _int(row.get("output"))]
    if not spent:
        return None
    return CallLlmUsage(
        input_tokens=sum(_int(row.get("input")) or 0 for row in spent),
        output_tokens=sum(_int(row.get("output")) or 0 for row in spent),
        cached_input_tokens=sum(_int(row.get("cached_tokens")) or 0 for row in spent),
    )


_BACKUP_COMPONENTS: Final[Mapping[str, Literal["model", "hearing", "voice"]]] = {
    "llm": "model",
    "transcriber": "hearing",
    "synthesizer": "voice",
}


def parse_backup_usage(usage: Mapping[str, Any]) -> list[CallBackupUsage]:
    """What each backup served (`fallback-models.md`, "What you see on the execution"). Ours
    run on our own keys, so Bolna charges nothing for them and their providers bill us."""
    served: list[CallBackupUsage] = []
    for row in _rows(usage, "fallback_usage"):
        component = _BACKUP_COMPONENTS.get(str(row.get("component")))
        if component is None:
            continue
        used = _mapping(row.get("usage"))
        provider = (_text(row.get("provider")) or "unknown").lower()
        audio = used.get("audio_s")
        heard = isinstance(audio, int | float) and not isinstance(audio, bool) and audio > 0
        served.append(
            CallBackupUsage(
                component=component,
                provider=provider,
                # Some models are named with their provider in front (`azure/gpt-4.1-mini`).
                model=(_text(row.get("model")) or "unknown").removeprefix(f"{provider}/"),
                input_tokens=_int(used.get("input_tokens")) or 0,
                output_tokens=_int(used.get("output_tokens")) or 0,
                cached_input_tokens=_int(used.get("cached_tokens")) or 0,
                audio_seconds=Decimal(str(audio)) if heard else Decimal(0),
                characters=_int(used.get("characters")) or 0,
            )
        )
    return served


def _on_bolnas_keys(payload: Mapping[str, Any]) -> list[str]:
    """Which of hearing, model and voice this call ran on Bolna's account instead of ours
    (`post-call/execution-payload.md`, `provider_source`), or was charged for in cents. The
    platform's own checks (`llm_breakdown.hangup` and the like) are its bill either way."""
    source = _mapping(_mapping(payload.get("usage_breakdown")).get("provider_source"))
    cost = _mapping(payload.get("cost_breakdown"))
    charged = {
        "transcriber": cost.get("transcriber"),
        "llm": _mapping(cost.get("llm_breakdown")).get("conversation"),
        "synthesizer": cost.get("synthesizer"),
    }
    return [
        leg
        for leg, cents in charged.items()
        if source.get(leg) == "bolna" or (_usd(cents) or Decimal(0)) > 0
    ]


def _middle(values: list[int], share: float) -> int | None:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))] if ordered else None


def answered_turns(turns: Sequence[TranscriptTurn]) -> int:
    """Caller turns the agent answered, from what was said."""
    return sum(
        before.speaker == "caller" and after.speaker == "agent" for before, after in pairwise(turns)
    )


def parse_quality(
    latency: Mapping[str, Any], usage: Mapping[str, Any] | None = None, *, answered: int = 0
) -> CallQuality | None:
    """How long replies took, from Bolna's per-turn timings (`latency_data`). Numbers only:
    the transcriber's entries also hold what was recognised, which is never read here.

    `answered` stands in for the turns where a record carries no per-turn timings, as Bolna's
    own example does not (`executions/get_execution.md`): a talked call with no figures at all
    reads as one the caller heard nothing on (`healer/health.silent_call_sql`)."""
    backups = [
        _int(_mapping(row.get("usage")).get("turns")) or 0
        for row in _rows(_mapping(usage), "fallback_usage")
        if row.get("component") == "llm"
    ]
    firsts = [
        value
        for turn in _rows(_mapping(latency.get("llm")), "turns")
        if (value := _int(turn.get("time_to_first_token"))) is not None
    ]
    stats = _mapping(latency.get("interruption_stats"))
    if not firsts and not stats and not answered:
        return None
    return CallQuality(
        turns=len(firsts) or answered or None,
        first_token_ms_median=_middle(firsts, 0.5),
        first_token_ms_p90=_middle(firsts, 0.9),
        first_token_ms_max=max(firsts, default=None),
        interruptions=_int(stats.get("total_interruptions")),
        backup_answers=sum(backups) if backups else None,
    )


def _handoff_leg(payload: Mapping[str, Any]) -> HandoffLeg | None:
    leg = _mapping(payload.get("transfer_call_data"))
    raw = _text(leg.get("status"))
    if raw is None:
        return None
    duration = _int(leg.get("duration"))
    reason = _text(leg.get("termination_reason"))
    outcome: HandoffLegOutcome
    if raw in ("completed", "call-disconnected") and (duration or 0) > 0:
        outcome = "connected"
    elif raw in ("queued", "initiated", "ringing", "in-progress"):
        outcome = "unknown"
    else:
        outcome = "unreached"
    recording = _text(leg.get("recording_url"))
    return HandoffLeg(
        outcome=outcome,
        raw_status=reason or raw,
        duration_s=duration,
        recording_present=recording is not None,
        recording_url=recording,
        cost_reported=leg.get("cost") is not None,
    )


def our_status(raw: str, reason: str | None, *, talked_s: int | None = None) -> CallStatus:
    """The call's status in our vocabulary. The reason decides once the call is over; while
    it is live there is none. A call that ended with no conversation and no reason that says
    somebody picked up reached nobody, however it is filed."""
    stated = _STATUS_OF_REASON.get(reason or "")
    if stated is not None and raw in _TERMINAL_RAW:
        return stated
    if raw == "completed" and talked_s == 0 and reason not in _REACHED_REASONS:
        return "no_answer"
    return _STATUS_MAP.get(raw, "failed")


def number_application_not_accepted() -> ProblemError:
    """No Indian number is bought before the business it is for has an accepted application."""
    return ProblemError.business_rule(
        "number_application_not_accepted",
        "This business's details have not been accepted for phone numbers yet, so a number "
        "cannot be bought for it.",
        remediation="Wait until the business details are accepted, then buy the number.",
    )


class BolnaEngine:
    """`VoiceEngine` on Bolna's REST API."""

    name: str = "bolna"
    capabilities: EngineCapabilities = BOLNA_CAPABILITIES
    credential_env_keys: tuple[str, ...] = ("BOLNA_API_KEY",)

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = BASE_URL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._given = (api_key or "").strip() or None
        # An adapter lives as long as its process and the key is saved in the console, so one
        # built from the running settings reads the key as it is now.
        self._follows_settings = self._given == _saved_key()
        self._base_url = base_url
        self._injected = client is not None
        self._client = client

    @property
    def _api_key(self) -> str | None:
        return _saved_key() if self._follows_settings else self._given

    def holds_credentials(self) -> bool:
        return self._api_key is not None or self._injected

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self._base_url, timeout=REQUEST_TIMEOUT_S)
        return self._client

    def _auth(self) -> dict[str, str]:
        if self._injected:
            return {}
        key = self._api_key
        if key is None:
            raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{self.name}")
        return {"Authorization": f"Bearer {key}"}

    async def request(self, method: str, path: str, *, route: str, **kwargs: Any) -> dict[str, Any]:
        """One round trip. `route` is the path template, the only form that is logged."""
        return await vendor_request(
            self._http(),
            method,
            path,
            engine=self.name,
            route=route,
            headers=self._auth(),
            **kwargs,
        )

    # --- agents ------------------------------------------------------------------------

    def _agent_body(
        self,
        cfg: AgentConfig,
        *,
        placed: bool,
        voice: _AgentVoice,
        tools: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """`PUT`/`POST /v2/agent`'s body for the version that answers calls, or the one that
        places them."""
        for leg, value in (
            ("stt", cfg.models.stt_model),
            ("llm", cfg.models.llm_model),
            ("tts", cfg.models.tts_voice),
        ):
            require_speech_leg(leg, engine=self, value=value)  # type: ignore[arg-type]
        settings = get_settings()
        prompt = wire_text(with_call_frame(compose_engine_prompt(cfg), cfg)) + _CALL_ID_LINE
        telephony = {"provider": settings.bolna_telephony_provider, "format": "wav"}
        if settings.bolna_telephony_provider == "trunk":
            telephony["format"] = "linear16"
        actions_base = (settings.engine_actions_base_url or "").strip().rstrip("/")
        config: dict[str, Any] = {
            "agent_name": _vendor_name(cfg),
            "agent_type": "other",
            "agent_welcome_message": f"{{{FIRST_WORDS_VARIABLE}}}"
            if placed
            else wire_text(compose_first_utterance(cfg)),
            **({"webhook_url": address} if (address := webhook_address(cfg.webhook_url)) else {}),
            # Our own reading is the record of what was said; a second summary would cost
            # tokens on our key and could disagree with it.
            "call_summary_enabled": False,
            "tasks": [
                {
                    "task_type": "conversation",
                    "toolchain": {
                        "execution": "parallel",
                        "pipelines": [["transcriber", "llm", "synthesizer"]],
                    },
                    "tools_config": {
                        "llm_agent": {
                            "agent_type": "simple_llm_agent",
                            "agent_flow_type": "streaming",
                            "llm_config": {
                                "agent_flow_type": "streaming",
                                "provider": "google",
                                "family": "openai",
                                "model": in_call_model(cfg),
                                "max_tokens": cfg.max_reply_tokens,
                                "temperature": call_temperature(cfg),
                                "fallbacks": self._backup_model(),
                            },
                        },
                        "synthesizer": self._synthesizer(cfg, voice, cfg.language_primary),
                        "transcriber": self._transcriber(cfg, cfg.language_primary),
                        "input": dict(telephony),
                        "output": dict(telephony),
                        "api_tools": _merged_tools(cfg, tools),
                        **self._languages(cfg, voice),
                    },
                    "task_config": self._task_config(cfg),
                }
            ],
        }
        if actions_base and not placed:
            # Who is calling, asked of us before the agent speaks
            # (`customizations/identify-incoming-callers.md`). It fills the prompt's fields,
            # so a placed call, which brings its own, must not ask.
            config["ingest_source_config"] = {
                "source_type": "api",
                "source_url": f"{actions_base}{LOOKUP_PATH}",
                "source_auth_token": engine_callback_secret("bolna"),
            }
        return {
            "agent_config": config,
            "agent_prompts": {"task_1": {"system_prompt": prompt}},
        }

    @staticmethod
    def _transcriber(cfg: AgentConfig, tag: str) -> dict[str, Any]:
        language = _base_language(tag, CLEAR_PROVIDER)
        settings = get_settings()
        backup = {
            "provider": _BACKUP_HEARING_PROVIDER,
            "model": settings.bolna_backup_stt_model,
            "language": language,
        }
        backed = language in _BACKUP_HEARING_LANGUAGES and _held("gemini_api_key")
        return {
            "provider": CLEAR_PROVIDER,
            "model": settings.own_stack_stt_model,
            "language": language,
            "stream": True,
            "endpointing": cfg.turn_silence_ms,
            "keywords": ",".join(hearing_terms(cfg)) or None,
            "fallbacks": [backup] if backed else [],
        }

    def _languages(self, cfg: AgentConfig, voice: _AgentVoice) -> dict[str, Any]:
        """Every language the agent takes, so a caller who changes to one is heard in it
        (`customizations/multilingual-config-reference.md`). Left out for an agent of one
        language: Bolna refuses a list of fewer than two, and describes no null.

        One voice in all of them, because the caller is talking to one person. A v4 Flash voice
        keeps its own language in the document: it speaks whatever script the reply is in, and
        is listed under that language alone (`sarvam-voice.md`). No prompt of its own for any:
        ours names the languages, and a second one would lack hard rule 5's answers."""
        tags: dict[str, str] = {}
        for tag in (cfg.language_primary, *cfg.languages_extra):
            tags.setdefault(_base_language(tag, CLEAR_PROVIDER), tag)
        if len(tags) < 2:
            return {}
        own_script = voice.spoken.model.startswith("bulbul:v4")
        languages = {
            key: {
                "transcriber": self._transcriber(cfg, tag),
                "synthesizer": self._synthesizer(
                    cfg, voice, cfg.language_primary if own_script else tag
                ),
            }
            for key, tag in tags.items()
        }
        return {
            "multilingual_config": {
                "enabled": True,
                "active_language": _base_language(cfg.language_primary, CLEAR_PROVIDER),
                "language_switch_trigger": "requested_or_auto_detected",
                "languages": languages,
            }
        }

    @staticmethod
    def _backup_model() -> list[dict[str, Any]]:
        if not _held("sarvam_voice_api_key"):
            return []
        model = get_settings().bolna_backup_llm_model
        return [{"provider": _BACKUP_MODEL_PROVIDER, "model": model}]

    @staticmethod
    def _synthesizer(cfg: AgentConfig, voice: _AgentVoice, tag: str) -> dict[str, Any]:
        config = voice.provider_config(tag)
        tuning = cfg.engine_byok_voice_tuning
        speed = tuning.speed if tuning is not None else cfg.engine_speaking_speed
        if speed is not None:
            config["speed"] = float(speed)
        if voice.spoken.provider == STUDIO_PROVIDER and tuning is not None:
            # Volume and emotion have no field on Bolna, so a call speaks them as the voice does.
            if tuning.model:
                config["model"] = _studio_model(tuning.model)
            if tuning.dictionary_id:
                config["pronunciation_dict_id"] = tuning.dictionary_id
        return {
            "provider": voice.spoken.provider,
            "provider_config": config,
            "stream": True,
            "caching": True,
            "buffer_size": _VOICE_BUFFER,
            "audio_format": "wav",
            "fallbacks": [
                {
                    "provider": voice.backup.spoken.provider,
                    "provider_config": voice.backup.provider_config(tag),
                }
            ]
            if voice.backup is not None
            else [],
        }

    @staticmethod
    def _task_config(cfg: AgentConfig) -> dict[str, Any]:
        """The client's call settings as Bolna's `ConversationConfig` names them
        (`api-reference/agent/v2/create.md`). Stated whole, so a console edit is undone by
        the next publish."""
        silence = cfg.end_after_silence_seconds or 0
        line = nudge_line(cfg)
        nudge = (cfg.nudge_after_seconds or 0) if cfg.nudge_count > 0 and line else 0
        ambience = cfg.ambience is not None and plays_background_sound()
        return {
            "call_terminate": cfg.max_call_duration_s,
            # Both clocks run from the last sound on the line, the question included, and one
            # question is asked per silence, so a hang-up set below the question would come
            # before it. 0 is "never" (`bolna-ai/bolna@dd8c71d`, `ConversationConfig` and
            # `TaskManager.__check_for_completion`).
            "hangup_after_silence": max(silence, nudge + 1) if silence else 0,
            "check_if_user_online": nudge > 0,
            "trigger_user_online_message_after": nudge or 15,
            **({"check_user_online_message": line} if nudge else {}),
            "hangup_after_LLMCall": cfg.end_call_on_finish,
            # The caller's last question, asked over the goodbye, is still answered.
            "interruptible_hangup_message": True,
            "call_hangup_message": None,
            # The agent stops on MORE words than this, and 0 switches being interrupted off
            # (`bolna-ai/bolna@dd8c71d`, `InterruptionManager.should_trigger_interruption`).
            "number_of_words_for_interruption": max(cfg.interrupt_words - 1, 1),
            # Sarvam ends a turn on its own clock and Bolna's end-of-speech wait does not
            # reach it; this is the wait that applies to every recogniser
            # (`agent-setup/engine-tab.md`, "Linear Delay still applies to every
            # transcriber").
            "incremental_delay": cfg.turn_silence_ms,
            "backchanneling": cfg.acknowledgements,
            "ambient_noise": ambience,
            "ambient_noise_track": "office-ambience" if ambience else None,
            "voicemail": cfg.detect_machines,
            # A call-back is booked by our own action, through our dial gate and our
            # do-not-call list; Bolna's would ring from their side of both.
            "auto_reschedule": False,
            "dtmf_enabled": False,
            "inbound_limit": -1,
            "disallow_unknown_numbers": False,
            "welcome_message_delay": 0,
        }

    async def _find_agent(self, cfg: AgentConfig) -> str | None:
        """The agent an earlier create made and whose answer we lost, by its tag."""
        tag = name_tag(cfg)
        for row in await self._agents():
            if (_text(row.get("agent_name")) or "").endswith(tag):
                return _text(row.get("id"))
        return None

    async def _agents(self) -> list[dict[str, Any]]:
        """Every agent of the account: the route takes no page and returns them all
        (`agent/v2/get_all.md`; `bolna-ai/mcp@71b83e1`, `src/tools/index.ts`, measured there
        against the live API)."""
        payload = await self.request("GET", "/v2/agent/all", route="/v2/agent/all")
        return [_flat(row) for row in _rows(payload, "agents") if _text(row.get("id")) is not None]

    async def read_agent(self, raw: str) -> dict[str, Any]:
        return _flat(await self.request("GET", f"/v2/agent/{raw}", route="/v2/agent/{id}"))

    async def _put(self, method: str, path: str, *, route: str, body: dict[str, Any]) -> Any:
        """Save an agent's document. A backup Bolna will not take (a voice it dropped, a
        pairing no region serves) refuses the whole save, and an agent without a backup is
        better than no agent, so it is saved once more without any and an operator is told."""
        try:
            return await self._save(method, path, route=route, body=body)
        except EngineRejectedError as exc:
            if exc.vendor_status != 400 or not _without_backups(body):
                raise
            saved = await self._save(method, path, route=route, body=body)
        alert(
            "CORE_LOGIC",
            "engine_backups_refused",
            detail="Bolna refused an agent with its backup models and took it without them, so "
            "a provider failing mid-call ends that call. Bolna's message is in the line before "
            "this one.",
            episode="bolna:backups",
        )
        return saved

    async def _save(self, method: str, path: str, *, route: str, body: dict[str, Any]) -> Any:
        """One save, sent again while Bolna answers that an earlier save of the same agent is
        still being applied. Ours are serialised by `writing_agent`, so the one in progress is
        the save just before (a version follows its agent's) or one made on Bolna's screen."""
        waits = iter(_BUSY_WAITS_S)
        while True:
            try:
                return await self.request(method, path, route=route, json=body)
            except EngineRejectedError as exc:
                wait = next(waits, None)
                if exc.vendor_status != 409 or wait is None:
                    raise
                log.info("engine_agent_save_busy", extra={"engine": self.name, "route": route})
                await asyncio.sleep(wait)

    async def create_agent(self, cfg: AgentConfig) -> EngineAgentRef:
        voice = await self._agent_voice(cfg)
        # Two creates of one holder at once would each find nothing and make two agents.
        async with writing_agent("bolna", name_tag(cfg)):
            existing = await self._find_agent(cfg)
            if existing is not None:
                log.info("engine_agent_adopted", extra={"engine": self.name})
                await self._write(existing, cfg, voice)
                return named_handle("bolna", existing)
            created = await self._put(
                "POST",
                "/v2/agent",
                route="/v2/agent",
                body=self._agent_body(cfg, placed=False, voice=voice, tools=None),
            )
            raw = _text(created.get("agent_id"))
            if raw is None:
                raise _bad_response("The voice platform did not return an agent id.")
            ref = named_handle("bolna", raw)
            try:
                await self._save_placed(raw, cfg, voice, None)
            except ProblemError:
                # The caller never learns the id of an agent whose create raised, so nobody
                # else could remove it.
                await self.delete_agent(ref)
                raise
            return ref

    async def update_agent(self, ref: EngineAgentRef, cfg: AgentConfig) -> None:
        await self._write(vendor_id(ref), cfg, await self._agent_voice(cfg))

    async def _write(self, raw: str, cfg: AgentConfig, voice: _AgentVoice) -> None:
        async with writing_agent("bolna", raw):
            tools = held_tools(await self.read_agent(raw))
            await self._put(
                "PUT",
                f"/v2/agent/{raw}",
                route="/v2/agent/{id}",
                body=self._agent_body(cfg, placed=False, voice=voice, tools=tools),
            )
            await self._save_placed(raw, cfg, voice, tools)

    async def _save_placed(
        self, raw: str, cfg: AgentConfig, voice: _AgentVoice, tools: Mapping[str, Any] | None
    ) -> None:
        body = self._agent_body(cfg, placed=True, voice=voice, tools=tools)
        await self.save_placed_version(raw, body)
        # A publish reads back the version that answers (`agents/verification`); every call we
        # place runs on this one, and nobody may be rung by an agent that could deny being an AI.
        held = await self._read_placed(raw)
        if held is not None and _prompt_of(held) is not None and not _keeps_the_answers(held):
            raise ProblemError(
                kind="dependency",
                code="engine_publish_not_applied",
                title="The voice platform is not running this change",
                detail="The calls this agent places did not take the saved instructions.",
                remediation="Publish the agent again.",
            )

    async def edit_tools(
        self, raw: str, change: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> dict[str, Any]:
        """Replace the agent's `api_tools` with `change(held)` in the version that answers and
        in the one that places, and return what was saved. Each document is read whole and put
        back whole, so the same lock covers this and a publish."""
        async with writing_agent("bolna", raw):
            live = await self.read_agent(raw)
            tools = change(held_tools(live) or {"tools": [], "tools_params": {}})
            await self._put(
                "PUT",
                f"/v2/agent/{raw}",
                route="/v2/agent/{id}",
                body=_with_tools(live, tools),
            )
            placed = await self._read_placed(raw)
            if placed is not None:
                await self.save_placed_version(raw, _with_tools(placed, tools))
        return tools

    async def save_placed_version(self, raw: str, body: dict[str, Any]) -> None:
        """Save `body` as the version placed calls run on, over the one held already."""
        held = await self.placed_version(raw)
        if held is None:
            await self._put(
                "POST",
                f"/v2/agent/{raw}/versions",
                route="/v2/agent/{id}/versions",
                body={**body, "version_name": PLACED_VERSION},
            )
            return
        await self._put(
            "PUT",
            f"/v2/agent/{raw}/versions/{held}",
            route="/v2/agent/{id}/versions/{version}",
            body=body,
        )

    async def placed_version(self, raw: str) -> str | None:
        """The newest save of `PLACED_VERSION`. Every save shares the name and has its own id
        (`versions/overview.md`), so it is read per use: a kept id would dial last week's
        script after a republish elsewhere."""
        newest: tuple[str, str] | None = None
        for page in range(1, _MAX_PAGES + 1):
            payload = await self.request(
                "GET",
                f"/v2/agent/{raw}/versions",
                route="/v2/agent/{id}/versions",
                params={"page_number": page, "page_size": _PAGE_SIZE},
            )
            for row in _rows(payload, "versions"):
                version = _text(row.get("id"))
                stamp = _text(row.get("updated_at")) or _text(row.get("created_at")) or ""
                if version is None or row.get("version_name") != PLACED_VERSION:
                    continue
                if newest is None or stamp >= newest[0]:
                    newest = (stamp, version)
            if payload.get("has_more") is not True:
                break
        return newest[1] if newest is not None else None

    async def override_call_script(
        self, ref: EngineAgentRef, *, opening_line: str, system_prompt: str
    ) -> None:
        """`PATCH /v2/agent/{id}` touches only what it names (`patch_update.md`), so the voice,
        the tools and the number stay. The placed version is left alone: a paused account's
        dials are refused by our own gate."""
        raw = vendor_id(ref)
        # Under the lock: a tool sync that read the agent before this would put the old words
        # back.
        async with writing_agent("bolna", raw):
            await self.request(
                "PATCH",
                f"/v2/agent/{raw}",
                route="/v2/agent/{id}",
                json={
                    "agent_config": {"agent_welcome_message": wire_text(opening_line.strip())},
                    "agent_prompts": {"task_1": {"system_prompt": wire_text(system_prompt)}},
                },
            )

    async def get_agent(self, ref: EngineAgentRef) -> AgentSnapshot:
        raw = vendor_id(ref)
        data = await self.read_agent(raw)
        returned = _text(data.get("id"))
        if returned is not None and returned != raw:
            raise _bad_response("The voice platform described a different agent.")
        prompt = _mapping(_mapping(data.get("agent_prompts")).get("task_1")).get("system_prompt")
        greeting = data.get("agent_welcome_message")
        tools = held_tools(data) or {}
        destinations: list[str] = []
        readable = True
        params = _mapping(tools.get("tools_params"))
        for tool in _rows(tools, "tools"):
            if tool.get("key") != "transfer_call":
                continue
            param = _mapping(_mapping(params.get(str(tool.get("name")))).get("param"))
            number = _text(param.get("call_transfer_number"))
            if number is None:
                readable = False
            else:
                destinations.append(number)
        tasks = _rows(data, "tasks")
        config = _mapping(tasks[0].get("tools_config")) if tasks else {}
        model = _mapping(_mapping(config.get("llm_agent")).get("llm_config")).get("model")
        provider = _mapping(config.get("synthesizer")).get("provider")
        name = _text(data.get("agent_name"))
        return AgentSnapshot(
            engine_agent_ref=ref,
            name=_NAME_TAG_RE.sub("", name) if name else None,
            system_prompt=wire_text(prompt.removesuffix(_CALL_ID_LINE))
            if isinstance(prompt, str)
            else None,
            system_prompt_readable=isinstance(prompt, str),
            # A prompt somebody gave one language in Bolna's own console, which a caller of that
            # language is answered from.
            alternate_prompts=tuple(
                wire_text(said)
                for entry in _language_entries(config)
                if (said := _text(entry.get("system_prompt"))) is not None
            ),
            greeting=wire_text(greeting) if isinstance(greeting, str) else "",
            greeting_readable="agent_welcome_message" in data,
            knowledge_base_refs=[],
            knowledge_base_refs_readable=True,
            engine_own_voice_key=provider == STUDIO_PROVIDER if provider else None,
            engine_own_model=_text(model) or "",
            engine_own_model_readable=isinstance(model, str),
            handoff_destinations=tuple(destinations),
            handoff_destinations_readable=readable,
            engine=self.name,
        )

    async def settings_drift(self, ref: EngineAgentRef, cfg: AgentConfig) -> list[str]:
        """The settings that moved since our last save, in the version that answers and in the
        one that places calls (`apps/api/agents/engine_settings.py`). The answering version's
        words are `verify_publish`'s; nothing else reads the placing one, so it is listed whole
        when it is gone or has lost the truthful answers or the confidentiality rule."""
        raw = vendor_id(ref)
        # Neither its name nor a backup is compared, so Bolna's voices are not listed for it.
        voice = _AgentVoice(spoken=_spoken(cfg), name="")
        live = await self.read_agent(raw)
        tools = held_tools(live)
        wanted = self._agent_body(cfg, placed=False, voice=voice, tools=tools)["agent_config"]
        moved = _moved(wanted, live)
        placed = await self._read_placed(raw)
        if (
            placed is None
            or not _keeps_the_answers(placed)
            # A placed call says the opening its dial sends; anything else is said to everyone.
            or placed.get("agent_welcome_message") != f"{{{FIRST_WORDS_VARIABLE}}}"
        ):
            moved.append("placed_calls")
        else:
            wanted = self._agent_body(cfg, placed=True, voice=voice, tools=tools)["agent_config"]
            moved += _moved(wanted, placed)
        return list(dict.fromkeys(moved))

    async def repair_settings(
        self, ref: EngineAgentRef, cfg: AgentConfig, drifted: Sequence[str]
    ) -> None:
        """Both versions saved again with our settings and the words they already hold: a save
        replaces the whole document (`agent/v2/update.md`), and the script is a publish's. The
        placing version gets our words too where it has lost either."""
        raw = vendor_id(ref)
        voice = await self._agent_voice(cfg)
        async with writing_agent("bolna", raw):
            live = await self.read_agent(raw)
            tools = held_tools(live)
            body = self._agent_body(cfg, placed=False, voice=voice, tools=tools)
            if not _mapping(live.get("agent_prompts")) or "agent_welcome_message" not in live:
                raise _bad_response("The voice platform did not return the whole agent.")
            body["agent_prompts"] = live["agent_prompts"]
            body["agent_config"]["agent_welcome_message"] = live["agent_welcome_message"]
            await self._put("PUT", f"/v2/agent/{raw}", route="/v2/agent/{id}", body=body)
            placed = await self._read_placed(raw)
            body = self._agent_body(cfg, placed=True, voice=voice, tools=tools)
            if placed is not None and _keeps_the_answers(placed):
                body["agent_prompts"] = placed["agent_prompts"]
            await self.save_placed_version(raw, body)
        log.info("engine_agent_settings_put_back", extra={"engine": self.name, "moved": drifted})

    async def _read_placed(self, raw: str) -> dict[str, Any] | None:
        """The version placed calls run on, or None when the agent has none."""
        version = await self.placed_version(raw)
        if version is None:
            return None
        return _flat(
            await self.request(
                "GET",
                f"/v2/agent/{raw}/versions/{version}",
                route="/v2/agent/{id}/versions/{version}",
            )
        )

    async def delete_agent(self, ref: EngineAgentRef) -> None:
        """Bolna deletes the agent's executions with it (`agent/v2/delete.md`), so this is
        only ever an agent that took no call, or one whose calls are already copied here."""
        await self.request(
            "DELETE",
            f"/v2/agent/{vendor_id(ref)}",
            route="/v2/agent/{id}",
            absent_is_success=True,
        )

    # --- calls -------------------------------------------------------------------------

    async def start_outbound_call(
        self, ref: EngineAgentRef, to: E164, ctx: CallContext
    ) -> CallHandle:
        """`POST /call` on the placed version. `bypass_call_guardrails` is not sent: our gate
        decides the hours and no agent of ours carries guardrails of Bolna's, which would
        queue a refused dial for tomorrow behind our back."""
        # The truthful-answer rule is agent state here, proved at publish.
        require_call_compliance_floor(engine=self, prompt_on_the_wire=None)
        return await self._dial(ref, to, ctx)

    async def _dial(self, ref: EngineAgentRef, to: E164, ctx: CallContext) -> CallHandle:
        """Under the two verbs that ring a phone, each with its own gate above it:
        `start_outbound_call` and `place_forwarding_test_call`."""
        if not ctx.from_e164:
            # Left out, Bolna rings from the account's default number (`calls/make.md`), and
            # one account holds every client's numbers.
            raise _dial_precondition(
                missing="calling number",
                detail="This call has no number to ring from, so nobody was called.",
                remediation="Give the agent a number that can place calls, then try again.",
            )
        raw = vendor_id(ref)
        version = await _before_ringing(self.placed_version(raw))
        if version is None:
            raise _dial_precondition(
                missing="placed version",
                detail="This agent is not set up to place calls yet, so nobody was called.",
                remediation="Publish the agent again, then place the call.",
            )
        variables = call_variables(to, ctx, opening=ctx.opening or "")
        values: dict[str, str | None] = {**variables}
        opening = fill_spoken_line(ctx.opening or "", values)
        if not opening:
            agent = await _before_ringing(self.read_agent(raw))
            held = _text(agent.get("agent_welcome_message")) or ""
            opening = fill_spoken_line(wire_text(held), values)
        if not opening:
            raise _dial_precondition(
                missing="opening line",
                detail="This agent has no opening line, so nobody was called.",
                remediation="Give the agent an opening line and publish it again.",
            )
        body: dict[str, Any] = {
            "agent_id": raw,
            "agent_version_id": version,
            "recipient_phone_number": to,
            "from_phone_number": ctx.from_e164,
            "user_data": {
                **call_values(variables),
                # The date Bolna adds to every prompt is the zone's named here, and a US one
                # where none is (`prompting/using-context.md`, "Setting the timezone").
                **CALL_CLOCK,
                FIRST_WORDS_VARIABLE: opening,
                # Read back from `context_details`, so a dial whose answer was lost is still
                # matched to the row written before it.
                **({"calevate_call_id": ctx.call_id} if ctx.call_id else {}),
            },
        }
        data = await self.request("POST", "/call", route="/call", json=body)
        handle = _text(data.get("execution_id"))
        if handle is None:
            raise _bad_response("The voice platform did not return a call id.")
        return named_handle("bolna", handle)

    async def end_call(self, call_id: str) -> RecallOutcome:
        """`POST /call/{id}/stop` stops a call still waiting to be dialled, and only that
        (`calls/stop_call.md`), so it is asked of nothing else. A call whose dialling began
        rang; one that ended some other way before ringing was not stopped by us, and whether
        it rang is not said."""
        raw = vendor_id(call_id)
        current = await self.get_execution(call_id)
        if current.raw_status in _DIALLED:
            return RecallOutcome.ALREADY_RUNNING
        if current.raw_status not in _UNDIALLED:
            return RecallOutcome.UNKNOWN
        try:
            data = await self.request("POST", f"/call/{raw}/stop", route="/call/{id}/stop")
        except EngineRejectedError as exc:
            if exc.vendor_status != 400:
                raise
            # Its one refusal is "unexpected error" (`calls/stop_call.md`): a dial that began
            # between the read and the stop is told by its status that it rang, not filed as a
            # stop that failed. One still waiting was not stopped, and that is raised.
            after = await self.get_execution(call_id)
            if after.raw_status in _DIALLED:
                return RecallOutcome.ALREADY_RUNNING
            if after.raw_status in _UNDIALLED:
                raise
            return RecallOutcome.UNKNOWN
        stopped = (_text(data.get("status")) or "").lower() == "stopped"
        return RecallOutcome.PREVENTED if stopped else RecallOutcome.UNKNOWN

    # --- the forwarding verification call (`engine/forwarding_probe.py`) ---------------

    async def converge_forwarding_test_agent(self, leg: int, *, tenant_id: UUID) -> str:
        """One agent per leg for the whole account, which holds every client: one for each
        business tested would be left behind when that business is erased."""
        del tenant_id
        return await self.create_agent(self._forwarding_test_config(leg))

    @staticmethod
    def _forwarding_test_config(leg: int) -> AgentConfig:
        return forwarding_test_config(leg, tenant_id=UUID(int=0), recorded=True)

    async def place_forwarding_test_call(
        self, *, agent_ref: str, from_e164: str, to_e164: str, reference: str
    ) -> str:
        # The test's agent is composed like every other, so the rule is in its record too.
        require_call_compliance_floor(engine=self, prompt_on_the_wire=None)
        return await self._dial(
            agent_ref,
            to_e164,
            CallContext(call_id=reference, from_e164=from_e164, opening=TEST_CALL_PURPOSE),
        )

    async def read_forwarding_leg(self, handle: str) -> ForwardingLegReport:
        return forwarding_leg_report(
            await self.get_execution(handle), self._forwarding_test_config(1)
        )

    async def hang_up_forwarding_leg(self, handle: str) -> None:
        """Bolna stops only a call still queued (`calls/stop_call.md`). One already connected
        ends at the agent's own limit (`call_terminate`, `TEST_CALL_MAX_SECONDS`)."""
        await self.end_call(handle)

    # --- Calevate's test numbers (`campaigns/platform_line_answer.py`) ------------------

    async def read_platform_line_answerer(self, cfg: AgentConfig) -> str | None:
        raw = await self._find_agent(cfg)
        return named_handle("bolna", raw) if raw is not None else None

    async def converge_platform_line_answerer(self, cfg: AgentConfig) -> str:
        from apps.api.engine.bolna_line import converge_line_answerer

        return await converge_line_answerer(self, cfg)

    async def transfer(self, call_id: str, to: E164, warm: bool) -> None:
        raise engine_lacks("transfer", engine=self.name)

    def _snapshot(self, payload: dict[str, Any]) -> ExecutionSnapshot:
        raw_id = _text(payload.get("id")) or _text(payload.get("execution_id")) or ""
        if not raw_id:
            raise _bad_response("The voice platform described a call without its id.")
        call_id = named_handle("bolna", raw_id)
        raw_status = (_text(payload.get("status")) or "unknown").lower()
        # `balance-low` is the wallet being empty when the call was due (`concepts/glossary.md`),
        # also on a record that names no reason.
        reason = _text(payload.get("termination_reason")) or (
            "insufficient_balance" if raw_status == "balance-low" else None
        )
        telephony = _mapping(payload.get("telephony_data"))
        usage = _mapping(payload.get("usage_breakdown"))
        turns, unparsed = parse_transcript(payload.get("transcript"), call_id)
        inbound = (telephony.get("call_type") or payload.get("direction")) == "inbound"
        human, ours = _text(payload.get("user_number")), _text(payload.get("agent_number"))
        agent = _text(payload.get("agent_id"))
        duration = _seconds(payload.get("conversation_duration"))
        started = _when(payload.get("initiated_at")) or _when(payload.get("created_at"))
        if duration is None:
            duration = _seconds(telephony.get("duration"))
        rang = bool(duration) or any(
            _seconds(telephony.get(field)) for field in ("ring_duration", "duration")
        )
        handoff = _handoff_leg(payload)
        if handoff is not None and handoff.outcome == "connected" and duration is not None:
            # A person took the caller on our own account's line, which runs on after the agent
            # is gone: Bolna bills `conversation_duration`, and `telephony_data.duration` is the
            # phone company's whole call (`post-call/execution-payload.md`).
            handoff = handoff.model_copy(update={"engine_left_after_s": duration})
            duration = max(duration, _seconds(telephony.get("duration")) or 0)
        ended = _when(payload.get("updated_at")) if raw_status in _TERMINAL_RAW else None
        if reason in _ACCOUNT_REASONS:
            alert(
                "CORE_LOGIC",
                "engine_dial_setup_refused",
                detail=f"Bolna ended a call with {reason}: every call meets the same refusal "
                "until the account, its balance or its calling number is fixed",
                episode=f"bolna:{reason}",
            )
        elif reason in _CROWDED_REASONS:
            alert(
                "CORE_LOGIC",
                "bolna_call_limit_lower",
                detail=f"Bolna refused a dial with {reason}: it was asked for more calls at once "
                "than the account or the phone line takes. Nobody was rung and the call is tried "
                "again; set Simultaneous calls on the Bolna account to Bolna's figure",
                # Its own episode: the hourly account check closes `bolna:call-limit` from the
                # account's figure, which says nothing of a phone line's own limit.
                episode="bolna:call-refused",
            )
        elif reason in _PROVIDER_REASONS:
            alert(
                "CORE_LOGIC",
                "engine_own_key_failed",
                detail=f"Bolna ended a conversation with {reason}: check that provider's key, "
                "quota and balance",
                episode=f"bolna:{reason}",
            )
        elif raw_status in _TERMINAL_RAW and (theirs := _on_bolnas_keys(payload)):
            alert(
                "CORE_LOGIC",
                "engine_own_key_not_used",
                detail=f"A call ran its {', '.join(theirs)} on Bolna's account and at Bolna's "
                "rates, which the metered cost does not hold: check the keys on the Bolna page "
                "of the console, then Bolna's Providers page",
                episode="bolna:own-key-not-used",
            )
        backups = parse_backup_usage(usage)
        # One voice for the whole call, or we cannot say which of the two this names.
        spoken_by = (
            None
            if any(used.component == "voice" for used in backups)
            else _text(usage.get("synthesizer_provider"))
        )
        return ExecutionSnapshot(
            engine_call_id=call_id,
            engine_agent_ref=named_handle("bolna", agent) if agent else None,
            direction="inbound" if inbound else "outbound",
            status="voicemail"
            if payload.get("answered_by_voice_mail") is True and raw_status in _TERMINAL_RAW
            else our_status(raw_status, reason, talked_s=duration),
            raw_status=raw_status,
            terminal=raw_status in _TERMINAL_RAW,
            billable_ready=raw_status in _TERMINAL_RAW,
            started_at=started,
            ended_at=ended,
            duration_s=duration,
            from_e164=_text(telephony.get("from_number")) or (human if inbound else ours),
            to_e164=_text(telephony.get("to_number")) or (ours if inbound else human),
            recording_url=_text(telephony.get("recording_url")),
            transcript=turns,
            transcript_lines_unparsed=unparsed,
            billable_ready_at=ended if raw_status in _TERMINAL_RAW else None,
            engine_summary=_text(payload.get("summary")),
            quality=parse_quality(
                _mapping(payload.get("latency_data")), usage, answered=answered_turns(turns)
            ),
            problem=_PROVIDER_REASONS.get(reason or ""),
            llm_usage=parse_llm_usage(usage),
            backup_usage=backups,
            billing=ran_on((spoken_by or "").lower()) if raw_status in _TERMINAL_RAW else None,
            tts_characters=_int(usage.get("synthesizer_characters")),
            not_placed_reason="refused"
            if reason in _ACCOUNT_REASONS or (reason in _NEVER_DIALED and not rang)
            else None,
            handoff=handoff,
            engine=self.name,
        )

    async def get_execution(self, call_id: str) -> ExecutionSnapshot:
        payload = await self.request(
            "GET", f"/executions/{vendor_id(call_id)}", route="/executions/{id}"
        )
        return self._snapshot(payload).model_copy(
            update={"raw_document": engine_document(payload, engine=self.name)}
        )

    async def get_call_timeline(self, call_id: str) -> CallTimeline | None:
        """What Bolna times in each turn (`concepts/call-latencies.md`): the model's first words
        and the voice starting on them. It does not say when the caller stopped speaking, so
        the waits before the model are left unknown."""
        payload = await self.request(
            "GET", f"/executions/{vendor_id(call_id)}", route="/executions/{id}"
        )
        latency = _mapping(payload.get("latency_data"))
        spoken = {
            turn.get("turn"): _int(turn.get("time_to_first_token"))
            for turn in _rows(_mapping(latency.get("synthesizer")), "turns")
        }
        turns = [
            TurnTiming(
                turn=number,
                model_first_sentence_ms=_int(row.get("time_to_first_token")),
                voice_ms=spoken.get(number),
            )
            for row in _rows(_mapping(latency.get("llm")), "turns")
            # The welcome message is turn -1 and nobody waited for it.
            if (number := _int(row.get("turn"))) is not None and number > 0
        ]
        if not turns:
            return None
        return CallTimeline(turns=sorted(turns, key=lambda turn: turn.turn))

    def placed_reference(self, snapshot: ExecutionSnapshot) -> str | None:
        """Our `calls.id`, sent with the dial and returned in `context_details`."""
        return _our_call_id(snapshot.raw_document)

    def recording_source(self, snapshot: ExecutionSnapshot) -> EngineRecordingSource | None:
        """The recording behind our key: required on every request since the week of 30 Nov
        2026 (`changelog/november-2026.md`, "API key authentication for recording URLs")."""
        if snapshot.recording_url is None:
            return None
        return self._recording(snapshot, "call")

    def transfer_recording_source(
        self, snapshot: ExecutionSnapshot
    ) -> EngineRecordingSource | None:
        """The recording of the leg a person took, which needs our key as the first does."""
        if snapshot.handoff is None or snapshot.handoff.recording_url is None:
            return None
        return self._recording(snapshot, "transfer")

    def _recording(self, snapshot: ExecutionSnapshot, kind: str) -> EngineRecordingSource | None:
        if self._api_key is None or not snapshot.terminal:
            return None
        raw = vendor_id(snapshot.engine_call_id)
        return EngineRecordingSource(
            url=f"{self._base_url.rstrip('/')}/recordings/{kind}/{quote(raw, safe='')}",
            rules=RecordingFetchRules(
                # The address redirects to where the file is kept (`changelog/may-2026.md`).
                allowed_hosts=_RECORDING_HOSTS,
                content_types=frozenset({"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav"}),
            ),
            auth_headers={"Authorization": f"Bearer {self._api_key}"},
            auth_hosts=frozenset({_API_HOST}),
        )

    async def find_placed_call(
        self, reference: str, *, agent_ref: EngineAgentRef | None = None
    ) -> str | None:
        """The call we placed under `reference` (our `calls.id`), or None when none was placed.

        Bolna has no search by our id, but lists an agent's calls by when they were created
        (`executions/get_executions.md`) and gives each one's `user_data` back in
        `context_details` (`post-call/execution-payload.md`). Our id is a uuid7, minted just
        before the dial, so it says when to look.

        None is proof nobody was rung, so a list read short, or a call in it that does not say
        which of ours it is, raises."""
        try:
            minted = uuid.UUID(reference)
        except ValueError:
            # The probe of a held engine: any answer will do.
            await self.request("GET", "/user/me", route="/user/me")
            return None
        dialled = datetime.fromtimestamp((minted.int >> 80) / 1000, tz=UTC)
        agents = [vendor_id(agent_ref)] if agent_ref else [r["id"] for r in await self._agents()]
        unnamed = False
        for raw in agents:
            found = await self._executions(
                raw,
                dialled - _PLACED_BEFORE,
                min(dialled + _PLACED_WITHIN, datetime.now(UTC)),
                call_type="outbound",
            )
            for row in found.rows:
                held = _text(row.get("id")) or ""
                ours = _our_call_id(engine_document(row, engine=self.name))
                if ours is None and held:
                    # The list may be a summary; the call's own record is whole.
                    whole = await self.get_execution(named_handle("bolna", held))
                    ours = _our_call_id(whole.raw_document)
                if ours == reference and held:
                    return named_handle("bolna", held)
                unnamed = unnamed or ours is None
            if found.incomplete is not None:
                raise _bad_response("The voice platform listed its calls only in part.")
        if unnamed:
            raise _bad_response("The voice platform listed a call without saying which it is.")
        return None

    async def _executions(
        self, raw: str, start: datetime, until: datetime, **filters: str
    ) -> _Listed:
        """One agent's calls created between two moments, every page of them."""
        rows: dict[str, dict[str, Any]] = {}
        for page in range(1, _MAX_PAGES + 1):
            payload = await self.request(
                "GET",
                f"/v2/agent/{raw}/executions",
                route="/v2/agent/{id}/executions",
                params={
                    "from": _listing_moment(start, upper=False),
                    "to": _listing_moment(until, upper=True),
                    "page_number": page,
                    "page_size": _PAGE_SIZE,
                    **filters,
                },
            )
            found = _rows(payload, "executions")
            before = len(rows)
            for row in found:
                rows.setdefault(str(row.get("id")), row)
            more = payload.get("has_more")
            if more is not True:
                short = not isinstance(more, bool) and len(found) >= _PAGE_SIZE
                return _Listed(list(rows.values()), page, "full_page_suspected" if short else None)
            if len(rows) == before:
                return _Listed(list(rows.values()), page, "next_link_no_progress")
        return _Listed(list(rows.values()), _MAX_PAGES, "page_cap_reached")

    async def list_executions(self, *, since: datetime) -> ExecutionListing:
        """Every call of every agent since `since`, one agent at a time: Bolna lists no
        account-wide history (`executions/get_executions.md`)."""
        now = datetime.now(UTC)
        reason: ListingIncompleteReason | None = None
        pages = 1
        snapshots: dict[str, ExecutionSnapshot] = {}
        for agent in await self._agents():
            start = since.astimezone(UTC)
            while start < now:
                until = min(start + _LISTING_STEP, now)
                listed = await self._executions(agent["id"], start, until)
                pages += listed.pages
                reason = reason or listed.incomplete
                for item in listed.rows:
                    # A listed row may leave its agent out; it was asked for by agent.
                    snapshot = self._snapshot(
                        {**item, "agent_id": item.get("agent_id") or agent["id"]}
                    )
                    snapshots.setdefault(snapshot.engine_call_id, snapshot)
                start = until
        return ExecutionListing(
            snapshots=list(snapshots.values()),
            complete=reason is None,
            incomplete_reason=reason,
            pages_fetched=pages,
        )

    def verify_webhook(
        self, headers: dict[str, str], body: bytes, source_ip: str
    ) -> WebhookVerdict:
        """voice-runtime decides this from the address a delivery was posted to, which is not
        in its headers (`engine_intake.verify_source`); asked here, nothing can be proved."""
        return WebhookVerdict(ok=False, method="shared_secret", reason="checked_at_the_receiver")

    def parse_webhook(self, payload: dict[str, Any]) -> CallEvent:
        snapshot = self._snapshot(payload)
        return CallEvent(
            call_id=snapshot.engine_call_id,
            engine_agent_ref=snapshot.engine_agent_ref,
            direction=snapshot.direction,
            status=snapshot.status,
            raw_status=snapshot.raw_status,
            started_at=snapshot.started_at,
            ended_at=snapshot.ended_at,
            from_e164=snapshot.from_e164,
            to_e164=snapshot.to_e164,
            recording_url=snapshot.recording_url,
            engine=self.name,
        )

    # --- numbers -----------------------------------------------------------------------

    async def search_numbers(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        require_capability("numbers", engine=self)
        params = {
            "country": query.country,
            "provider": self._number_seller(query.provider),
            **({"pattern": query.pattern} if query.pattern else {}),
        }
        payload = await self.request(
            "GET", "/phone-numbers/search", route="/phone-numbers/search", params=params
        )
        return [
            AvailableNumber(
                e164=e164,
                provider=_text(row.get("provider")),
                region=_text(row.get("region")),
                locality=_text(row.get("locality")),
                monthly_price_usd=_usd(row.get("price")),
            )
            for row in _rows(payload)
            if (e164 := _text(row.get("phone_number")) or "").startswith("+")
        ]

    async def provision_number(self, spec: NumberSpec) -> ProvisionedNumber:
        """`POST /phone-numbers/buy`. An Indian number is bought under an accepted compliance
        application (`compliance/create.md`), always named: the account holds one per client,
        and left to itself Bolna may take another's."""
        require_capability("numbers", engine=self)
        if not self.capabilities.provisions(spec.series):
            raise engine_lacks("numbers", engine=self.name)
        if not spec.e164:
            raise ProblemError.business_rule(
                "number_not_chosen",
                "A number must be chosen from the search results before it can be bought.",
                remediation="Search for available numbers first, then buy the one you picked.",
            )
        body: dict[str, Any] = {
            "country": spec.country,
            "phone_number": spec.e164,
            "provider": self._number_seller(spec.provider),
        }
        if spec.country == "IN":
            if spec.application_ref is None:
                raise application_not_accepted()
            body["compliance_application_id"] = spec.application_ref
        payload = await self.request(
            "POST", "/phone-numbers/buy", route="/phone-numbers/buy", json=body
        )
        raw = _text(payload.get("id"))
        if raw is None:
            raise ProblemError(
                kind="dependency",
                code="engine_number_purchase_unusable",
                title="The number was bought and cannot be used",
                detail="The voice platform confirmed a purchase and returned no identifier.",
                remediation=(
                    "Do not buy again: that buys a second number. Record this one from the list "
                    "of numbers the voice platform holds."
                ),
            )
        cents = _usd(payload.get("price"))
        return ProvisionedNumber(
            e164=_text(payload.get("phone_number")) or spec.e164,
            provider=_text(payload.get("telephony_provider")) or spec.provider,
            engine_number_ref=named_handle("bolna", _number_key(raw)),
            series=spec.series,
            # "Price for the phone number in cents" (`phone-numbers/buy.md`).
            purchase_price_usd=cents / 100 if cents is not None else None,
            engine_owned=payload.get("bolna_owned")
            if isinstance(payload.get("bolna_owned"), bool)
            else None,
        )

    @staticmethod
    def _number_seller(asked: str | None) -> str:
        """The phone company a number is searched and bought on, refused where Bolna sells
        none: it would answer with the numbers of another company."""
        company = asked or get_settings().bolna_telephony_provider
        if company in _SOLD_BY_BOLNA:
            return company
        raise ProblemError.business_rule(
            "numbers_sold_by_the_phone_company",
            "Numbers on this phone company are bought from the company itself.",
            remediation="Buy the number there and connect that account to the voice platform, "
            "then record the number from the voice platform's list.",
        )

    async def number_applications(self) -> list[NumberApplication]:
        """Every compliance application on the account (`compliance/list.md`): its id, the
        business and GST number it was made for, and whether it is `submitted`, `accepted` or
        `rejected`."""
        require_capability("numbers", engine=self)
        payload = await self.request("GET", "/compliance/list", route="/compliance/list")
        found: list[NumberApplication] = []
        for row in _rows(payload, "applications", "compliance_applications"):
            ref = _text(row.get("id"))
            if ref is None:
                continue
            status = row.get("status")
            found.append(
                NumberApplication(
                    ref=ref,
                    status=status if status in _APPLICATION_STATUSES else "unknown",
                    business_name=_text(row.get("company_name")),
                    gst_number=_text(row.get("gst_number")),
                    rejection_reason=_text(row.get("rejection_reason")),
                    submitted_at=_when(row.get("created_at")),
                )
            )
        return found

    async def release_number(self, number: ProvisionedNumber) -> None:
        if self._number_id(number).startswith(_TRUNK_NUMBER):
            # The carrier rents it, not Bolna; taking it off the agent is all there is to do.
            await self.unbind_inbound_number(number)
            return
        await self.request(
            "DELETE",
            f"/phone-numbers/{self._number_id(number)}",
            route="/phone-numbers/{id}",
            absent_is_success=True,
        )

    async def list_engine_numbers(self) -> Sequence[ProvisionedNumber]:
        if get_settings().bolna_telephony_provider == "trunk":
            return await self._trunk_numbers()
        payload = await self.request("GET", "/phone-numbers/all", route="/phone-numbers/all")
        held: list[ProvisionedNumber] = []
        for row in _rows(payload):
            e164, raw = _text(row.get("phone_number")), _text(row.get("id"))
            if e164 is None or raw is None or not e164.startswith("+"):
                continue
            if row.get("telephony_provider") == "whatsapp":
                # Listed beside the phone lines once calling is on (`phone-numbers/get_all.md`),
                # and an agent linked to one answers WhatsApp calls (`inbound/agent.md`).
                continue
            agent = _text(row.get("agent_id"))
            held.append(
                ProvisionedNumber(
                    e164=e164,
                    provider=_text(row.get("telephony_provider")),
                    engine_number_ref=named_handle("bolna", _number_key(raw)),
                    monthly_rental_usd=_usd(row.get("price")),
                    engine_owned=row.get("rented") if isinstance(row.get("rented"), bool) else None,
                    answering_agent_ref=named_handle("bolna", agent) if agent else None,
                )
            )
        return held

    async def _trunk_numbers(self) -> list[ProvisionedNumber]:
        """The numbers on our own carrier's SIP trunks (`api-reference/trunks/list.md`), which
        are assigned to an agent by a route of their own."""
        payload = await self.request("GET", "/trunk/trunks", route="/trunk/trunks")
        return [
            ProvisionedNumber(
                e164=e164,
                provider=_text(trunk.get("preset")),
                engine_number_ref=named_handle("bolna", f"{_TRUNK_NUMBER}{raw}"),
                engine_owned=False,
                answering_agent_ref=named_handle("bolna", agent)
                if (agent := _text(row.get("agent_id"))) is not None
                else None,
            )
            for trunk in _rows(payload, "trunks")
            for row in _rows(trunk, "numbers")
            # A number carries `is_deleted` (`trunks/list.md`, `TrunkNumber`); only trunks are
            # said to be left out once deleted.
            if row.get("is_deleted") is not True
            and (e164 := _text(row.get("e164")) or "").startswith("+")
            and (raw := _text(row.get("id"))) is not None
        ]

    async def _assign_trunk_number(self, raw: str, agent: str | None) -> None:
        await self.request(
            "PATCH",
            f"/trunk/numbers/{raw.removeprefix(_TRUNK_NUMBER)}",
            route="/trunk/numbers/{id}",
            absent_is_success=agent is None,
            json={"agent_id": agent},
        )

    @staticmethod
    def _number_id(number: ProvisionedNumber) -> str:
        if not number.engine_number_ref:
            raise ProblemError(
                kind="dependency",
                code="engine_number_not_linked",
                title="This number is not known to the voice platform",
                detail="The voice platform has no record of this phone number, so no agent can "
                "answer it.",
                remediation="Record the number from the voice platform's list, then try again.",
            )
        return _number_key(vendor_id(number.engine_number_ref))

    async def bind_inbound_number(self, ref: EngineAgentRef, number: ProvisionedNumber) -> None:
        raw = self._number_id(number)
        if raw.startswith(_TRUNK_NUMBER):
            await self._assign_trunk_number(raw, vendor_id(ref))
            return
        await self.request(
            "POST",
            "/inbound/setup",
            route="/inbound/setup",
            # An agent may answer several numbers; without this a second one would unlink the
            # first (`inbound/agent.md`, `allow_multiple`).
            json={"agent_id": vendor_id(ref), "phone_number_id": raw, "allow_multiple": True},
        )

    async def unbind_inbound_number(self, number: ProvisionedNumber) -> None:
        raw = self._number_id(number)
        if raw.startswith(_TRUNK_NUMBER):
            await self._assign_trunk_number(raw, None)
            return
        await self.request(
            "POST",
            "/inbound/unlink",
            route="/inbound/unlink",
            absent_is_success=True,
            json={"phone_number_id": raw},
        )

    # --- knowledge: ours, through the lookup tool ----------------------------------------

    async def attach_kb(
        self, ref: EngineAgentRef, source: KBSourceRef, *, agent: AgentConfig | None = None
    ) -> EngineKBRef:
        require_kb_text(source.text, engine=self, url=source.source_url)
        raise engine_lacks("knowledge_base", engine=self.name)

    async def detach_kb(
        self, ref: EngineAgentRef, kb: EngineKBRef, *, agent: AgentConfig | None = None
    ) -> None:
        raise engine_lacks("knowledge_base", engine=self.name)

    async def list_kb(self, ref: EngineAgentRef) -> list[EngineKBRef]:
        raise engine_lacks("knowledge_base", engine=self.name)

    async def list_account_kb(self) -> AccountKBListing:
        raise engine_lacks("knowledge_base", engine=self.name)

    # --- our keys and the voices they speak ----------------------------------------------

    async def set_llm_credential(
        self, secret: str, *, provider: LlmProvider
    ) -> LlmCredentialPlacement:
        raise engine_lacks("llm", engine=self.name)

    async def installed_keys(self) -> dict[str, str]:
        """Which of our three keys Bolna holds, each with its masked value
        (`api-reference/providers/get.md`: all but the last characters are `x`)."""
        payload = await self.request("GET", "/providers", route="/providers")
        return {
            name: _text(row.get("provider_value")) or ""
            for row in _rows(payload, "providers")
            if (name := _text(row.get("provider_name"))) in _PROVIDER_KEYS and name is not None
        }

    async def own_keys_held(
        self, values: Mapping[str, str] | None = None
    ) -> dict[str, tuple[str, KeyHeld]]:
        """Our three keys as Bolna holds them now, by Bolna's provider name: our value for each
        (empty when none is saved here) and whether Bolna holds it. A held key is judged ours by
        its visible end, all Bolna shows of it; one shown entirely masked is taken as ours, as
        nothing visible says otherwise.

        `values` are the keys by setting name, for a caller that read them newer than this
        process's settings."""
        settings = get_settings()
        shown = await self.installed_keys()
        held: dict[str, tuple[str, KeyHeld]] = {}
        for name, setting in _PROVIDER_KEYS.items():
            stored = values.get(setting) if values is not None else None
            value = (stored or getattr(settings, setting) or "").strip()
            state: KeyHeld
            if not value:
                state = "unsaved"
            elif name not in shown:
                state = "absent"
            else:
                end = shown[name].lstrip("x*")
                state = "ours" if not end or value.endswith(end) else "another"
            held[name] = (value, state)
        return held

    async def install_own_keys(
        self,
        values: Mapping[str, str] | None = None,
        *,
        replace_settings: frozenset[str] | None = None,
    ) -> KeysInstalled:
        """Put our speech and model keys in Bolna's integrations. A leg with no key of ours is
        billed at Bolna's own rates on top of its fee, so a gap is reported rather than passed
        over.

        `replace_settings` names the ones to replace whatever is there; a key outside it that is
        ours is left, because replacing one is a delete and an add and a call between the two
        runs on Bolna's. None replaces all three."""
        installed: list[str] = []
        missing: list[str] = []
        for name, (value, state) in (await self.own_keys_held(values)).items():
            setting = _PROVIDER_KEYS[name]
            if state == "unsaved":
                missing.append(setting)
                continue
            asked = replace_settings is None or setting in replace_settings
            if state == "ours" and not asked:
                continue
            if state != "absent":
                await self.request(
                    "DELETE",
                    f"/providers/{name}",
                    route="/providers/{name}",
                    absent_is_success=True,
                )
            await self.request(
                "POST",
                "/providers",
                route="/providers",
                json={"provider_name": name, "provider_value": value},
            )
            installed.append(setting)
        return KeysInstalled(tuple(installed), tuple(missing))

    async def own_key_state(self) -> OwnVoiceKeyState:
        state = own_key_state()
        held = await self.installed_keys()
        ready = state.complete and "CARTESIA" in held
        return state.model_copy(update={"complete": ready, "using": "own" if ready else "none"})

    async def install_own_voice_key(
        self, *, provider: str, api_key: str, model: str | None
    ) -> None:
        await self.install_own_keys()

    async def enable_own_voice_key(self) -> OwnVoiceKeyState:
        return await self.own_key_state()

    async def agent_own_voice_key(self, ref: str) -> bool | None:
        return (await self.get_agent(ref)).engine_own_voice_key

    async def set_agent_own_voice_key(self, ref: str, *, on: bool) -> None:
        """Which voice an agent speaks is decided by its voice alone on this engine."""

    async def _voices(
        self, provider: str, *, language: str, model: str | None = None
    ) -> tuple[list[tuple[str, dict[str, Any]]], bool]:
        """`(model, voice row)` for every voice `provider` offers in `language`, of one `model`
        when it is named, and whether the listing was whole (`api-reference/voice/
        get_providers.md`, `get_all.md`)."""
        listing = await self.request(
            "GET",
            "/api/v1/voice-config/tts",
            route="/api/v1/voice-config/tts",
            params={"language": language},
        )
        row = next(
            (p for p in _rows(listing, "providers") if _text(p.get("slug")) == provider), None
        )
        provider_id = _text(row.get("id")) if row is not None else None
        # Every provider is listed whatever the language; `is_supported` says whether it
        # speaks this one (`voice/get_providers.md`).
        if row is None or provider_id is None or row.get("is_supported") is False:
            return [], True
        found: list[tuple[str, dict[str, Any]]] = []
        whole = True
        for offered in _rows(row, "models"):
            model_id, internal = _text(offered.get("model_id")), _text(offered.get("id"))
            if model_id is None or internal is None or offered.get("is_supported") is False:
                continue
            if model is not None and model_id != model:
                continue
            for page in range(1, _MAX_PAGES + 1):
                payload = await self.request(
                    "GET",
                    "/api/v1/voice-config/tts/voices",
                    route="/api/v1/voice-config/tts/voices",
                    params={
                        "language": language,
                        "provider_id": provider_id,
                        "model_id": internal,
                        "page": page,
                        "page_size": _VOICE_PAGE_SIZE,
                    },
                )
                rows = _rows(payload, "items")
                found.extend((model_id, voice) for voice in rows)
                if len(rows) < _VOICE_PAGE_SIZE:
                    break
            else:
                whole = False
        return found, whole

    async def list_hosted_voices(self) -> HostedVoiceListing:
        voices: dict[str, HostedVoice] = {}
        complete = True
        for tag in offered_language_tags():
            base = _base_language(tag, CLEAR_PROVIDER)
            found, whole = await self._voices(
                CLEAR_PROVIDER, language=base, model=get_settings().own_stack_clear_tts_model
            )
            if not found and whole:
                # The model the console names has no voice in this language.
                found, whole = await self._voices(
                    CLEAR_PROVIDER, language=base, model=CLEAR_EVERY_LANGUAGE_MODEL
                )
            complete = complete and whole
            for model, row in found:
                speaker = _text(row.get("voice_id"))
                ours = clear_voice_id(model, speaker) if speaker else None
                if ours is None or ours in voices:
                    continue
                voices[ours] = HostedVoice(
                    voice_id=ours,
                    label=_text(row.get("name")) or str(speaker),
                    source="engine",
                    # A v4 Flash voice speaks only its own language; a v3 one speaks them all.
                    language=tag if model.startswith("bulbul:v4") else None,
                    gender=_text(row.get("gender")),
                    description=_text(row.get("accent")),
                    sample_url=_text(row.get("preview_url")),
                    band="studio",
                )
        return HostedVoiceListing(voices=list(voices.values()), complete=complete)

    async def list_own_key_voices(self) -> HostedVoiceListing:
        voices: dict[str, HostedVoice] = {}
        complete = True
        wanted = get_settings().own_stack_studio_tts_model
        for tag in offered_language_tags():
            found, whole = await self._voices(
                STUDIO_PROVIDER, language=_base_language(tag, STUDIO_PROVIDER), model=wanted
            )
            complete = complete and whole
            for _model, row in found:
                voice_id = _text(row.get("voice_id"))
                if voice_id is None or voice_id in voices:
                    continue
                voices[voice_id] = HostedVoice(
                    voice_id=voice_id,
                    label=_text(row.get("name")) or voice_id,
                    source="byok",
                    is_custom=row.get("source") == "custom",
                    language=tag,
                    gender=_text(row.get("gender")),
                    description=_text(row.get("accent")),
                    sample_url=_text(row.get("preview_url")),
                )
        return HostedVoiceListing(
            voices=list(voices.values()), provider=STUDIO_PROVIDER, complete=complete
        )

    async def _agent_voice(self, cfg: AgentConfig) -> _AgentVoice:
        """The agent's voice with the name Bolna requires beside its id, and its backup.
        Refused when Bolna does not list the voice: it would refuse the publish itself, in
        words an owner cannot act on."""
        spoken = _spoken(cfg)
        found, whole = await self._voices(
            spoken.provider,
            language=_base_language(cfg.language_primary, spoken.provider),
            model=spoken.model,
        )
        row = next((r for _m, r in found if _text(r.get("voice_id")) == spoken.voice_id), None)
        if row is None and whole:
            raise ProblemError(
                kind="business_rule",
                code="engine_voice_not_in_catalogue",
                title="This voice is not offered",
                detail="The agent's voice cannot be used for calls in its language.",
                remediation="Choose another voice on the agent's voice settings.",
            )
        row = row or {}
        return _AgentVoice(
            spoken=spoken,
            name=_text(row.get("name")) or spoken.voice_id,
            backup=await self._backup_voice(cfg, spoken, _text(row.get("gender"))),
        )

    async def _backup_voice(
        self, cfg: AgentConfig, spoken: SpokenVoice, gender: str | None
    ) -> _AgentVoice | None:
        """A voice of our other provider in the call's language and, where both are known, the
        same gender, spoken only if the agent's own provider fails mid-call. Never a reason to
        refuse a publish."""
        if spoken.provider == CLEAR_PROVIDER:
            provider, key = STUDIO_PROVIDER, "cartesia_api_key"
            model = _studio_model(get_settings().own_stack_studio_tts_model)
        else:
            provider, key, model = CLEAR_PROVIDER, "sarvam_voice_api_key", _BACKUP_CLEAR_MODEL
        if not _held(key):
            return None
        try:
            found, _whole = await self._voices(
                provider, language=_base_language(cfg.language_primary, provider), model=model
            )
        except ProblemError as exc:
            log.warning("engine_backup_voice_unread", extra={"reason": exc.code})
            return None
        rows = [row for _model, row in found if _text(row.get("voice_id"))]
        if not rows:
            return None
        chosen = min(
            rows,
            key=lambda row: (
                gender is not None and _text(row.get("gender")) != gender,
                row.get("is_native") is not True,
                str(row["voice_id"]),
            ),
        )
        voice_id = str(chosen["voice_id"]).strip()
        return _AgentVoice(
            spoken=SpokenVoice(provider, model, voice_id),
            name=_text(chosen.get("name")) or voice_id,
        )

    async def preview_own_key_voice(
        self,
        *,
        voice_id: str,
        text: str | None,
        language: str | None,
        tuning: ByokVoiceTuning | None = None,
    ) -> PreviewAudio:
        """One line in either rung's voice, spoken by its provider and not by Bolna."""
        from apps.api.engine import cartesia_voices, sarvam_voices

        speak = cartesia_voices.speak if clear_voice_of(voice_id) is None else sarvam_voices.speak
        return await speak(voice_id=voice_id, text=text, language=language, tuning=tuning)

    async def create_voice_clone(self, sample: VoiceCloneSample) -> VoiceClone:
        raise engine_lacks("tts", engine=self.name)

    async def find_voice_clone(self, voice_id: str) -> VoiceClone | None:
        return None

    async def delete_voice_clone(self, clone_id: str) -> int:
        raise engine_lacks("tts", engine=self.name)

    async def list_voices(self) -> EngineVoiceListing:
        raise engine_lacks("tts", engine=self.name)

    async def account(self) -> tuple[Decimal | None, int | None]:
        """Our wallet in dollars and the calls we may run at once (`GET /user/me`)."""
        data = await self.request("GET", "/user/me", route="/user/me")
        return _usd(data.get("wallet")), _int(_mapping(data.get("concurrency")).get("max"))

    # --- the live line, where the documents allow (`engine/bolna_line.py`) --------------

    #: `forward_line` is the agent told to hand callers over, so a broken model may not
    #: (`agents/service.line_forward_best_effort`).
    forwards_line_by_agent: Final = True

    async def hang_up_call(self, handle: str) -> None:
        from apps.api.engine.bolna_line import hang_up_call

        await hang_up_call(self, handle)

    def ends_calls_from(self, *, own_line: str | None) -> bool:
        from apps.api.engine.bolna_line import ends_calls_from

        return ends_calls_from(own_line=own_line)

    async def forward_line(
        self,
        ref: EngineAgentRef,
        *,
        phone_e164: str,
        line: str,
        opening_line: str,
        system_prompt: str,
    ) -> None:
        from apps.api.engine.bolna_line import forward_line

        await forward_line(
            self,
            ref,
            phone_e164=phone_e164,
            line=line,
            opening_line=opening_line,
            system_prompt=system_prompt,
        )


__all__ = [
    "BOLNA_CAPABILITIES",
    "EXECUTION_VARIABLE",
    "FIRST_WORDS_VARIABLE",
    "HANDOFF_TOOL_NAME",
    "PLACED_VERSION",
    "PLATFORM_DOCUMENT_VALUES",
    "BolnaEngine",
    "held_tools",
    "name_tag",
    "parse_backup_usage",
    "parse_llm_usage",
    "parse_quality",
    "parse_transcript",
    "receiver_address",
    "webhook_address",
    "wire_text",
]
