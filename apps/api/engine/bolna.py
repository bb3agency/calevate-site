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
* **Our handles are `bolna:<id>`** (`engine_scope.named_handle`), so an engine switch never
  sends one vendor's id to another.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import quote

import httpx
from calevate_shared.call_script import fill_spoken_line
from calevate_shared.carrier import CALLBACK_SECRET_PARAM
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
    NumberSearch,
    NumberSpec,
    ProvisionedNumber,
    RecallOutcome,
    WebhookVerdict,
    call_temperature,
    compose_engine_prompt,
    compose_first_utterance,
    without_this_call,
)
from calevate_shared.engine_scope import named_handle, vendor_id
from calevate_shared.events import (
    CallEvent,
    CallLlmUsage,
    CallQuality,
    CallStatus,
    CallTimeline,
    Speaker,
    TranscriptTurn,
)
from calevate_shared.languages import offered_language_tags

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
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
from apps.api.engine.own_stack import (
    CLEAR_PROVIDER,
    STUDIO_PROVIDER,
    call_variables,
    clear_voice_id,
    in_call_model,
    own_key_state,
    spoken_voice,
)
from apps.api.engine.recording_source import EngineRecordingSource, RecordingFetchRules
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S, vendor_request
from apps.api.reliability.engine_intake_keys import engine_callback_secret

log = get_logger(__name__)

BASE_URL: Final = "https://api.bolna.ai"
_API_HOST: Final = "api.bolna.ai"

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
    "call-disconnected": "completed",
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
#: Ends where one of our own three providers failed in the middle of a conversation.
_PROVIDER_REASONS: Final = frozenset(
    {"agent_llm_error", "agent_transcription_error", "agent_voice_error"}
)

_NAME_TAG_PREFIX: Final = " #cv-"
_NAME_TAG_RE: Final = re.compile(r" #cv-[0-9a-f]{12}$")
_NAME_MAX: Final = 80

#: One caller turn per line, `assistant:`/`user:` first (`post-call/execution-payload.md`).
_TURN_RE: Final = re.compile(r"^\s*(assistant|user)\s*:\s*(.*)$", re.IGNORECASE)
_SPEAKERS: Final[dict[str, Speaker]] = {"assistant": "agent", "user": "caller"}

_PAGE_SIZE: Final = 50
_MAX_PAGES: Final = 40
_VOICE_PAGE_SIZE: Final = 100
#: "At most seven days" of one agent's history per request is what the old account served;
#: the current page states no bound (`api-reference/executions/get_executions.md`), so a
#: wider window is read in steps of this.
_LISTING_STEP: Final = timedelta(days=7)

#: `keywords` on `saaras:v4`: 50 terms of 64 characters (`sarvam-transcriber.md`).
_KEYWORD_MAX: Final = 64
#: The gap a caller's own unfinished sentence gets before the reply starts, on top of the
#: end-of-speech silence the agent's setting names (`incremental_delay`).
_INCREMENTAL_DELAY_MS: Final = 100
#: The least audio Bolna gathers before it speaks (`buffer_size`, default 250; its Sarvam v4
#: Flash example uses 150 for faster first audio, `sarvam-voice.md` §7).
_VOICE_BUFFER: Final = 150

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
        title="Voice engine returned an unusable response",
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


def _base_language(tag: str) -> str:
    """`te-IN` as `te`. Every provider takes the plain code and Bolna resolves the locale
    (`api-reference/agent/v2/create.md`, "Transcriber"); Odia is `od` on Sarvam's side."""
    base = tag.split("-")[0].lower()
    return "od" if base == "or" else base


def name_tag(cfg: AgentConfig) -> str:
    """The tag `create_agent` finds an agent it made earlier by: one agent per holder, so a
    campaign's agent is never taken for its line's."""
    key = f"{cfg.tenant_id}:{cfg.agent_id}:{cfg.holder or ''}"
    return f"{_NAME_TAG_PREFIX}{hashlib.sha256(key.encode()).hexdigest()[:12]}"


def _vendor_name(cfg: AgentConfig) -> str:
    tag = name_tag(cfg)
    return f"{cfg.name.strip()[: _NAME_MAX - len(tag)].rstrip()}{tag}"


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
    tools = [t for t in _rows(_mapping(held), "tools") if t.get("name") != HANDOFF_TOOL_NAME]
    params = {
        k: v
        for k, v in _mapping(_mapping(held).get("tools_params")).items()
        if k != HANDOFF_TOOL_NAME
    }
    if cfg.handoff is not None:
        definition, execution = handoff_tool(cfg.handoff)
        tools.append(definition)
        params[HANDOFF_TOOL_NAME] = execution
    return {"tools": tools, "tools_params": params} if tools else None


def held_tools(agent: Mapping[str, Any]) -> dict[str, Any] | None:
    """`tools_config.api_tools` of an agent as Get Agent returns it."""
    tasks = _rows(agent, "tasks")
    config = _mapping(tasks[0].get("tools_config")) if tasks else {}
    tools = config.get("api_tools")
    return tools if isinstance(tools, dict) else None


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


def parse_llm_usage(usage: Mapping[str, Any]) -> CallLlmUsage | None:
    """The tokens every model use of the call took, conversation and the platform's own
    end-of-call check alike, because each runs on our key."""
    rows = [
        _mapping(row)
        for row in _mapping(usage.get("llm_usage_breakdown")).values()
        if isinstance(row, dict)
    ] or [_mapping(row) for row in _mapping(usage.get("llmModel")).values()]
    spent = [row for row in rows if _int(row.get("input")) or _int(row.get("output"))]
    if not spent:
        return None
    return CallLlmUsage(
        input_tokens=sum(_int(row.get("input")) or 0 for row in spent),
        output_tokens=sum(_int(row.get("output")) or 0 for row in spent),
        cached_input_tokens=sum(_int(row.get("cached_tokens")) or 0 for row in spent),
    )


def _middle(values: list[int], share: float) -> int | None:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))] if ordered else None


def parse_quality(latency: Mapping[str, Any]) -> CallQuality | None:
    """How long replies took, from Bolna's per-turn timings (`latency_data`). Numbers only:
    the transcriber's entries also hold what was recognised, which is never read here."""
    firsts = [
        value
        for turn in _rows(_mapping(latency.get("llm")), "turns")
        if (value := _int(turn.get("time_to_first_token"))) is not None
    ]
    stats = _mapping(latency.get("interruption_stats"))
    if not firsts and not stats:
        return None
    return CallQuality(
        turns=len(firsts) or None,
        first_token_ms_median=_middle(firsts, 0.5),
        first_token_ms_p90=_middle(firsts, 0.9),
        first_token_ms_max=max(firsts, default=None),
        interruptions=_int(stats.get("total_interruptions")),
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


def our_status(raw: str, reason: str | None) -> CallStatus:
    """The call's status in our vocabulary. The reason decides once the call is over; while
    it is live there is none."""
    stated = _STATUS_OF_REASON.get(reason or "")
    if stated is not None and raw in _TERMINAL_RAW | {"call-disconnected"}:
        return stated
    return _STATUS_MAP.get(raw, "failed")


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
        self._api_key = (api_key or "").strip() or None
        self._base_url = base_url
        self._client = client

    def holds_credentials(self) -> bool:
        return self._api_key is not None or self._client is not None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            if self._api_key is None:
                raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{self.name}")
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=REQUEST_TIMEOUT_S,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        return self._client

    async def request(self, method: str, path: str, *, route: str, **kwargs: Any) -> dict[str, Any]:
        """One round trip. `route` is the path template, the only form that is logged."""
        return await vendor_request(
            self._http(), method, path, engine=self.name, route=route, **kwargs
        )

    # --- agents ------------------------------------------------------------------------

    def _agent_body(
        self,
        cfg: AgentConfig,
        *,
        placed: bool,
        voice_name: str,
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
        prompt = compose_engine_prompt(cfg)
        if not placed:
            # The answering version's values come from our caller lookup, which answers only
            # what it knows; the labelled lines of a placed call would read as their own names.
            prompt = without_this_call(prompt)
        telephony = {"provider": settings.bolna_telephony_provider, "format": "wav"}
        if settings.bolna_telephony_provider == "trunk":
            telephony["format"] = "linear16"
        actions_base = (settings.engine_actions_base_url or "").strip().rstrip("/")
        config: dict[str, Any] = {
            "agent_name": _vendor_name(cfg),
            "agent_type": "other",
            "agent_welcome_message": f"{{{{{FIRST_WORDS_VARIABLE}}}}}"
            if placed
            else compose_first_utterance(cfg),
            "webhook_url": webhook_address(cfg.webhook_url),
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
                            },
                        },
                        "synthesizer": self._synthesizer(cfg, voice_name),
                        "transcriber": self._transcriber(cfg),
                        "input": dict(telephony),
                        "output": dict(telephony),
                        "api_tools": _merged_tools(cfg, tools),
                        "multilingual_config": None,
                    },
                    "task_config": self._task_config(cfg),
                }
            ],
        }
        if actions_base and not placed:
            # Who is calling, asked of us before the agent speaks
            # (`customizations/identify-incoming-callers.md`).
            config["ingest_source_config"] = {
                "source_type": "api",
                "source_url": f"{actions_base}/v1/worker/engine-lookups/bolna",
                "source_auth_token": engine_callback_secret("bolna"),
            }
        return {
            "agent_config": config,
            "agent_prompts": {"task_1": {"system_prompt": prompt}},
        }

    @staticmethod
    def _transcriber(cfg: AgentConfig) -> dict[str, Any]:
        terms = [term[:_KEYWORD_MAX] for term in (cfg.business.strip(), cfg.name.strip()) if term]
        return {
            "provider": CLEAR_PROVIDER,
            "model": get_settings().own_stack_stt_model,
            # One language: the models detect a caller speaking another, and Bolna's
            # per-language switch needs a voice and a prompt for each.
            "language": _base_language(cfg.language_primary),
            "stream": True,
            "endpointing": cfg.turn_silence_ms,
            "keywords": ",".join(term.replace(",", " ") for term in terms) or None,
        }

    @staticmethod
    def _synthesizer(cfg: AgentConfig, voice_name: str) -> dict[str, Any]:
        voice = spoken_voice(cfg)
        config: dict[str, Any] = {
            "voice": voice_name,
            "voice_id": voice.voice_id,
            "model": voice.model,
            "language": _base_language(cfg.language_primary),
        }
        tuning = cfg.engine_byok_voice_tuning
        speed = tuning.speed if tuning is not None else cfg.engine_speaking_speed
        if speed is not None:
            config["speed"] = float(speed)
        if voice.provider == STUDIO_PROVIDER and tuning is not None:
            if tuning.model:
                config["model"] = tuning.model
            if tuning.dictionary_id:
                config["pronunciation_dict_id"] = tuning.dictionary_id
        return {
            "provider": voice.provider,
            "provider_config": config,
            "stream": True,
            "caching": True,
            "buffer_size": _VOICE_BUFFER,
            "audio_format": "wav",
        }

    @staticmethod
    def _task_config(cfg: AgentConfig) -> dict[str, Any]:
        """The client's call settings as Bolna's `ConversationConfig` names them
        (`api-reference/agent/v2/create.md`). Stated whole, so a console edit is undone by
        the next publish."""
        silence = cfg.end_after_silence_seconds or 0
        nudge = cfg.nudge_after_seconds or 0
        return {
            "call_terminate": cfg.max_call_duration_s,
            # 0 is "never" in the engine's own source (`ConversationConfig`).
            "hangup_after_silence": nudge * max(cfg.nudge_count, 0) + silence if silence else 0,
            "check_if_user_online": nudge > 0 and cfg.nudge_count > 0,
            "trigger_user_online_message_after": nudge or 15,
            **({"check_user_online_message": cfg.nudge_phrase} if cfg.nudge_phrase else {}),
            "hangup_after_LLMCall": cfg.end_call_on_finish,
            # The caller's last question, asked over the goodbye, is still answered.
            "interruptible_hangup_message": True,
            "call_hangup_message": None,
            "number_of_words_for_interruption": cfg.interrupt_words,
            "incremental_delay": _INCREMENTAL_DELAY_MS,
            "backchanneling": cfg.acknowledgements,
            "ambient_noise": cfg.ambience is not None,
            "ambient_noise_track": "office-ambience" if cfg.ambience is not None else None,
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
        agents, _reason, _pages = await self._agents()
        for row in agents:
            if (_text(row.get("agent_name")) or "").endswith(tag):
                return _text(row.get("id"))
        return None

    async def _agents(self) -> tuple[list[dict[str, Any]], ListingIncompleteReason | None, int]:
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(1, _MAX_PAGES + 1):
            payload = await self.request(
                "GET",
                "/v2/agent/all",
                route="/v2/agent/all",
                params={"page_number": page, "page_size": _PAGE_SIZE},
            )
            rows = _rows(payload, "agents")
            fresh = [r for r in rows if (i := _text(r.get("id"))) is not None and i not in seen]
            seen.update(str(r["id"]).strip() for r in fresh)
            found.extend(fresh)
            if len(rows) < _PAGE_SIZE:
                return found, None, page
            if not fresh:
                return found, "next_link_no_progress", page
        return found, "page_cap_reached", _MAX_PAGES

    async def read_agent(self, raw: str) -> dict[str, Any]:
        return await self.request("GET", f"/v2/agent/{raw}", route="/v2/agent/{id}")

    async def create_agent(self, cfg: AgentConfig) -> EngineAgentRef:
        voice_name = await self._voice_name(cfg)
        existing = await self._find_agent(cfg)
        if existing is not None:
            log.info("engine_agent_adopted", extra={"engine": self.name})
            await self._write(existing, cfg, voice_name)
            return named_handle("bolna", existing)
        created = await self.request(
            "POST",
            "/v2/agent",
            route="/v2/agent",
            json=self._agent_body(cfg, placed=False, voice_name=voice_name, tools=None),
        )
        raw = _text(created.get("agent_id"))
        if raw is None:
            raise _bad_response("The voice platform did not return an agent id.")
        ref = named_handle("bolna", raw)
        try:
            await self._save_placed(raw, cfg, voice_name, None)
        except ProblemError:
            # The caller never learns the id of an agent whose create raised, so nobody else
            # could remove it.
            await self.delete_agent(ref)
            raise
        return ref

    async def update_agent(self, ref: EngineAgentRef, cfg: AgentConfig) -> None:
        await self._write(vendor_id(ref), cfg, await self._voice_name(cfg))

    async def _write(self, raw: str, cfg: AgentConfig, voice_name: str) -> None:
        tools = held_tools(await self.read_agent(raw))
        await self.request(
            "PUT",
            f"/v2/agent/{raw}",
            route="/v2/agent/{id}",
            json=self._agent_body(cfg, placed=False, voice_name=voice_name, tools=tools),
        )
        await self._save_placed(raw, cfg, voice_name, tools)

    async def _save_placed(
        self, raw: str, cfg: AgentConfig, voice_name: str, tools: Mapping[str, Any] | None
    ) -> None:
        body = self._agent_body(cfg, placed=True, voice_name=voice_name, tools=tools)
        await self.save_placed_version(raw, body)

    async def save_placed_version(self, raw: str, body: dict[str, Any]) -> None:
        """Save `body` as the version placed calls run on, over the one held already."""
        held = await self.placed_version(raw)
        if held is None:
            await self.request(
                "POST",
                f"/v2/agent/{raw}/versions",
                route="/v2/agent/{id}/versions",
                json={**body, "version_name": PLACED_VERSION},
            )
            return
        await self.request(
            "PUT",
            f"/v2/agent/{raw}/versions/{held}",
            route="/v2/agent/{id}/versions/{version}",
            json=body,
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
        await self.request(
            "PATCH",
            f"/v2/agent/{vendor_id(ref)}",
            route="/v2/agent/{id}",
            json={
                "agent_config": {"agent_welcome_message": opening_line.strip()},
                "agent_prompts": {"task_1": {"system_prompt": system_prompt}},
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
            system_prompt=prompt if isinstance(prompt, str) else None,
            system_prompt_readable=isinstance(prompt, str),
            greeting=greeting if isinstance(greeting, str) else "",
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
        raw = vendor_id(ref)
        version = await self.placed_version(raw)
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
            agent = await self.read_agent(raw)
            opening = fill_spoken_line(_text(agent.get("agent_welcome_message")) or "", values)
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
            "user_data": {
                **variables,
                FIRST_WORDS_VARIABLE: opening,
                # Read back from `context_details`, so a dial whose answer was lost is still
                # matched to the row written before it.
                **({"calevate_call_id": ctx.call_id} if ctx.call_id else {}),
            },
        }
        if ctx.from_e164:
            body["from_phone_number"] = ctx.from_e164
        data = await self.request("POST", "/call", route="/call", json=body)
        handle = _text(data.get("execution_id"))
        if handle is None:
            raise _bad_response("The voice platform did not return a call id.")
        return named_handle("bolna", handle)

    async def end_call(self, call_id: str) -> RecallOutcome:
        """`POST /call/{id}/stop` stops a queued call (`calls/stop_call.md`). One already
        talking is left alone, for the reason `VoiceEngine.end_call` gives."""
        raw = vendor_id(call_id)
        current = await self.get_execution(call_id)
        if current.status in ("in_progress", "completed"):
            return RecallOutcome.ALREADY_RUNNING
        data = await self.request("POST", f"/call/{raw}/stop", route="/call/{id}/stop")
        stopped = (_text(data.get("status")) or "").lower() == "stopped"
        return RecallOutcome.PREVENTED if stopped else RecallOutcome.UNKNOWN

    async def transfer(self, call_id: str, to: E164, warm: bool) -> None:
        raise engine_lacks("transfer", engine=self.name)

    def _snapshot(self, payload: dict[str, Any]) -> ExecutionSnapshot:
        raw_id = _text(payload.get("id")) or _text(payload.get("execution_id")) or ""
        if not raw_id:
            raise _bad_response("The voice platform described a call without its id.")
        call_id = named_handle("bolna", raw_id)
        raw_status = (_text(payload.get("status")) or "unknown").lower()
        reason = _text(payload.get("termination_reason"))
        telephony = _mapping(payload.get("telephony_data"))
        usage = _mapping(payload.get("usage_breakdown"))
        turns, unparsed = parse_transcript(payload.get("transcript"), call_id)
        inbound = telephony.get("call_type") == "inbound"
        human, ours = _text(payload.get("user_number")), _text(payload.get("agent_number"))
        agent = _text(payload.get("agent_id"))
        duration = _int(payload.get("conversation_duration"))
        started = _when(payload.get("initiated_at")) or _when(payload.get("created_at"))
        if duration is None:
            duration = _int(telephony.get("duration"))
        ended = _when(payload.get("updated_at")) if raw_status in _TERMINAL_RAW else None
        if reason in _ACCOUNT_REASONS:
            alert(
                "CORE_LOGIC",
                "engine_dial_setup_refused",
                detail=f"Bolna ended a call with {reason}: every call meets the same refusal "
                "until the account, its balance or its calling number is fixed",
                episode=f"bolna:{reason}",
            )
        elif reason in _PROVIDER_REASONS:
            alert(
                "CORE_LOGIC",
                "engine_own_key_failed",
                detail=f"Bolna ended a conversation with {reason}: check that provider's key, "
                "quota and balance",
                episode=f"bolna:{reason}",
            )
        return ExecutionSnapshot(
            engine_call_id=call_id,
            engine_agent_ref=named_handle("bolna", agent) if agent else None,
            direction="inbound" if inbound else "outbound",
            status=our_status(raw_status, reason),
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
            quality=parse_quality(_mapping(payload.get("latency_data"))),
            llm_usage=parse_llm_usage(usage),
            tts_characters=_int(usage.get("synthesizer_characters")),
            not_placed_reason="refused" if reason in _ACCOUNT_REASONS else None,
            handoff=_handoff_leg(payload),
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
        return None

    def placed_reference(self, snapshot: ExecutionSnapshot) -> str | None:
        """Our `calls.id`, sent with the dial and returned in `context_details`."""
        if snapshot.raw_document is None:
            return None
        found = re.search(rb'"calevate_call_id":"([0-9a-f-]{36})"', snapshot.raw_document)
        return found.group(1).decode() if found else None

    def recording_source(self, snapshot: ExecutionSnapshot) -> EngineRecordingSource | None:
        """The recording behind our key: required on every request since the week of 30 Nov
        2026 (`changelog/november-2026.md`, "API key authentication for recording URLs")."""
        if self._api_key is None or not snapshot.terminal or snapshot.recording_url is None:
            return None
        raw = vendor_id(snapshot.engine_call_id)
        return EngineRecordingSource(
            url=f"{self._base_url.rstrip('/')}/recordings/call/{quote(raw, safe='')}",
            rules=RecordingFetchRules(
                # The address redirects to where the file is kept (`changelog/may-2026.md`).
                allowed_hosts=frozenset(
                    {_API_HOST, "bolna-call-recordings.s3.us-east-1.amazonaws.com"}
                ),
                content_types=frozenset({"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav"}),
            ),
            auth_headers={"Authorization": f"Bearer {self._api_key}"},
            auth_hosts=frozenset({_API_HOST}),
        )

    async def list_executions(self, *, since: datetime) -> ExecutionListing:
        """Every call of every agent since `since`, one agent at a time: Bolna lists no
        account-wide history (`executions/get_executions.md`)."""
        now = datetime.now(UTC)
        agents, reason, pages = await self._agents()
        snapshots: dict[str, ExecutionSnapshot] = {}
        for row in agents:
            start = since.astimezone(UTC)
            while start < now:
                until = min(start + _LISTING_STEP, now)
                for page in range(1, _MAX_PAGES + 1):
                    payload = await self.request(
                        "GET",
                        f"/v2/agent/{row['id']}/executions",
                        route="/v2/agent/{id}/executions",
                        params={
                            "from": start.isoformat(),
                            "to": until.isoformat(),
                            "page_number": page,
                            "page_size": _PAGE_SIZE,
                        },
                    )
                    pages += 1
                    found = _rows(payload, "executions")
                    before = len(snapshots)
                    for item in found:
                        snapshot = self._snapshot({"agent_id": row["id"], **item})
                        snapshots.setdefault(snapshot.engine_call_id, snapshot)
                    more = payload.get("has_more")
                    if more is not True:
                        if not isinstance(more, bool) and len(found) >= _PAGE_SIZE:
                            reason = reason or "full_page_suspected"
                        break
                    if len(snapshots) == before:
                        reason = reason or "next_link_no_progress"
                        break
                else:
                    reason = reason or "page_cap_reached"
                start = until
        return ExecutionListing(
            snapshots=list(snapshots.values()),
            complete=reason is None,
            incomplete_reason=reason,
            pages_fetched=max(pages, 1),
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
            "provider": query.provider or get_settings().bolna_telephony_provider,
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
        application (`compliance/create.md`); Bolna picks the account's own when none is
        named, so the first accepted one is sent rather than left to it."""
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
            "provider": spec.provider or get_settings().bolna_telephony_provider,
        }
        if spec.country == "IN":
            application = await self._accepted_application()
            if application is None:
                raise ProblemError.business_rule(
                    "number_application_not_accepted",
                    "The voice platform has not accepted our business documents yet, so an "
                    "Indian number cannot be bought.",
                    remediation="Submit the business documents and wait for them to be accepted.",
                )
            body["compliance_application_id"] = application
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
            engine_number_ref=named_handle("bolna", raw),
            series=spec.series,
            # "Price for the phone number in cents" (`phone-numbers/buy.md`).
            purchase_price_usd=cents / 100 if cents is not None else None,
            engine_owned=payload.get("bolna_owned")
            if isinstance(payload.get("bolna_owned"), bool)
            else None,
        )

    async def _accepted_application(self) -> str | None:
        payload = await self.request("GET", "/compliance/list", route="/compliance/list")
        for row in _rows(payload, "applications", "compliance_applications"):
            if row.get("status") == "accepted":
                return _text(row.get("id"))
        return None

    async def release_number(self, number: ProvisionedNumber) -> None:
        await self.request(
            "DELETE",
            f"/phone-numbers/{self._number_id(number)}",
            route="/phone-numbers/{id}",
            absent_is_success=True,
        )

    async def list_engine_numbers(self) -> Sequence[ProvisionedNumber]:
        payload = await self.request("GET", "/phone-numbers/all", route="/phone-numbers/all")
        held: list[ProvisionedNumber] = []
        for row in _rows(payload):
            e164, raw = _text(row.get("phone_number")), _text(row.get("id"))
            if e164 is None or raw is None or not e164.startswith("+"):
                continue
            agent = _text(row.get("agent_id"))
            held.append(
                ProvisionedNumber(
                    e164=e164,
                    provider=_text(row.get("telephony_provider")),
                    engine_number_ref=named_handle("bolna", raw),
                    monthly_rental_usd=_usd(row.get("price")),
                    engine_owned=row.get("rented") if isinstance(row.get("rented"), bool) else None,
                    answering_agent_ref=named_handle("bolna", agent) if agent else None,
                )
            )
        return held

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
        return vendor_id(number.engine_number_ref)

    async def bind_inbound_number(self, ref: EngineAgentRef, number: ProvisionedNumber) -> None:
        await self.request(
            "POST",
            "/inbound/setup",
            route="/inbound/setup",
            json={"agent_id": vendor_id(ref), "phone_number_id": self._number_id(number)},
        )

    async def unbind_inbound_number(self, number: ProvisionedNumber) -> None:
        await self.request(
            "POST",
            "/inbound/unlink",
            route="/inbound/unlink",
            absent_is_success=True,
            json={"phone_number_id": self._number_id(number)},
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

    async def installed_keys(self) -> frozenset[str]:
        """Which of our three keys Bolna holds (`GET /providers`, names only)."""
        payload = await self.request("GET", "/providers", route="/providers")
        return frozenset(
            name
            for row in _rows(payload, "providers")
            if (name := _text(row.get("provider_name"))) in _PROVIDER_KEYS
        )

    async def install_own_keys(self) -> tuple[str, ...]:
        """Put our speech and model keys in Bolna's integrations, replacing what is there, and
        return the settings still missing. A leg with no key of ours is billed at Bolna's own
        rates on top of its fee, so a gap is reported rather than passed over."""
        settings = get_settings()
        held = await self.installed_keys()
        missing: list[str] = []
        for name, setting in _PROVIDER_KEYS.items():
            value = (getattr(settings, setting) or "").strip()
            if not value:
                missing.append(setting)
                continue
            if name in held:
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
        return tuple(missing)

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
        self, provider: str, *, language: str
    ) -> tuple[list[tuple[str, dict[str, Any]]], bool]:
        """`(model, voice row)` for every voice `provider` offers in `language`, and whether
        the listing was whole (`api-reference/voice/get_providers.md`, `get_all.md`)."""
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
        if row is None or provider_id is None:
            return [], True
        found: list[tuple[str, dict[str, Any]]] = []
        whole = True
        for model in _rows(row, "models"):
            model_id, internal = _text(model.get("model_id")), _text(model.get("id"))
            if model_id is None or model.get("is_supported") is False:
                continue
            for page in range(1, _MAX_PAGES + 1):
                payload = await self.request(
                    "GET",
                    "/api/v1/voice-config/tts/voices",
                    route="/api/v1/voice-config/tts/voices",
                    params={
                        "language": language,
                        "provider_id": provider_id,
                        **({"model_id": internal} if internal else {}),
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
            base = _base_language(tag)
            found, whole = await self._voices(CLEAR_PROVIDER, language=base)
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
            found, whole = await self._voices(STUDIO_PROVIDER, language=_base_language(tag))
            complete = complete and whole
            for model, row in found:
                voice_id = _text(row.get("voice_id"))
                if voice_id is None or voice_id in voices or model != wanted:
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

    async def _voice_name(self, cfg: AgentConfig) -> str:
        """The display name Bolna requires beside a voice id (`create.md`, `SarvamTtsConfig`).
        Refused when Bolna does not list the voice: it would refuse the publish itself, in
        words an owner cannot act on."""
        voice = spoken_voice(cfg)
        found, whole = await self._voices(
            voice.provider, language=_base_language(cfg.language_primary)
        )
        for _model, row in found:
            if _text(row.get("voice_id")) == voice.voice_id:
                return _text(row.get("name")) or voice.voice_id
        if not whole:
            return voice.voice_id
        raise ProblemError(
            kind="business_rule",
            code="engine_voice_not_in_catalogue",
            title="This voice is not offered",
            detail="The agent's voice cannot be used for calls in its language.",
            remediation="Choose another voice on the agent's voice settings.",
        )

    async def preview_own_key_voice(
        self,
        *,
        voice_id: str,
        text: str | None,
        language: str | None,
        tuning: ByokVoiceTuning | None = None,
    ) -> PreviewAudio:
        from apps.api.engine.cartesia_voices import speak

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


__all__ = [
    "BOLNA_CAPABILITIES",
    "FIRST_WORDS_VARIABLE",
    "HANDOFF_TOOL_NAME",
    "PLACED_VERSION",
    "BolnaEngine",
    "held_tools",
    "name_tag",
    "parse_llm_usage",
    "parse_quality",
    "parse_transcript",
    "webhook_address",
]
