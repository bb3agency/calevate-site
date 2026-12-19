"""`ENGINE=pipecat`: our own call loop, `apps/voice-worker`, on a phone carrier (D-1097).

No vendor holds an agent or a call here. An agent is a `pipecat_agents` row the loop's next
session is built from, so a publish takes effect on the next call and a read-back is what a
caller will hear. A call is a `voice_calls` row, written before the phone rings and settled
from two accounts of it:

* **the loop's report**, the only account of a call somebody answered: what was said, how long
  replies took, what it used;
* **the phone company's**, the only account of a call nobody answered, and the fallback for an
  answered one whose report was lost (`workers/voice_calls`).

`engine/carriers.py` speaks to the phone companies, `engine/own_stack.py` holds the voices and
keys shared with the other engine that runs on them, and `worker/voice_service.py` answers the
loop.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast
from uuid import UUID

from sqlalchemy import text
from whyb_shared.call_script import fill_spoken_line
from whyb_shared.engine import (
    E164,
    SARVAM_VOICE_PROVIDER,
    AgentConfig,
    AgentSnapshot,
    AvailableNumber,
    ByokVoiceTuning,
    CallContext,
    CallHandle,
    EngineAgentRef,
    EngineCapabilities,
    EngineVoiceListing,
    ExecutionListing,
    ExecutionSnapshot,
    HandoffLeg,
    HandoffLegOutcome,
    HandoffSpec,
    LlmCredentialPlacement,
    LlmProvider,
    NumberSearch,
    NumberSpec,
    PhoneLeg,
    ProvisionedNumber,
    RecallOutcome,
    WebhookVerdict,
    tenant_of_pipecat_ref,
)
from whyb_shared.events import (
    TERMINAL_STATUSES,
    CallBackupUsage,
    CallBilling,
    CallDirection,
    CallEnding,
    CallEvent,
    CallLlmUsage,
    CallQuality,
    CallStatus,
    CallTimeline,
    EngineProblemKind,
    NotPlacedReason,
    TranscriptTurn,
    TurnTiming,
)
from whyb_shared.turn_checks import looks_something_up
from whyb_shared.voice_lines import stand_in_voice
from whyb_shared.voice_session import CallReport, CarrierName, FirstWord
from whyb_shared.voice_session import TurnTiming as ReportedTiming

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import env_var_for, get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import joined_tenant_session, tenant_session
from apps.api.engine import opening_sound
from apps.api.engine import voice_records as records
from apps.api.engine.business_places import has_room
from apps.api.engine.capabilities import (
    DIAL_PRECONDITION_FAILED,
    engine_lacks,
    require_call_compliance_floor,
    require_capability,
    require_speech_leg,
)
from apps.api.engine.carrier_refusals import (
    NUMBER_NOT_ON_ACCOUNT,
    SETUP_REFUSAL_CODES,
    note_setup_refusal,
    papers_hold,
    setup_refusal,
)
from apps.api.engine.carriers import (
    Carrier,
    carrier,
    carriers_holding_numbers,
    line_of_number,
    lines_were_full,
    number_at,
    number_handle,
    refused_for_our_account,
)
from apps.api.engine.catalogue import (
    HostedVoiceListing,
    OwnVoiceKeyState,
    PreviewAudio,
)
from apps.api.engine.dial_lines import inbound_line_reserve
from apps.api.engine.document import engine_document
from apps.api.engine.forwarding_probe import (
    TEST_CALL_MAX_SECONDS,
    TEST_CALL_PURPOSE,
    ForwardingLegReport,
)
from apps.api.engine.loop_health import loop_reading
from apps.api.engine.loop_wake import before_a_dial
from apps.api.engine.own_stack import (
    GNANI_PROVIDER,
    STUDIO_PROVIDER,
    call_variables,
    clear_voice_of,
    forwarding_leg_report,
    forwarding_test_config,
    gnani_voice_of,
    in_call_model,
    missing_own_keys,
    own_key_state,
    ran_on,
    spoken_voice,
)
from apps.api.engine.recording_source import EngineRecordingSource
from apps.api.engine.vendor_http import (
    REQUEST_TIMEOUT_S,
    DialsQueuedError,
    EngineRateLimitedError,
    EngineRejectedError,
    lines_busy_error,
    request_never_sent,
)
from apps.api.engine.voice_records import CallFacts, CallRow
from apps.api.engine.voice_sessions import call_prompt, first_words

log = get_logger(__name__)

#: Seconds over the agent's own limit before the phone company ends a call nobody can be put
#: through on: the loop closes first, with a goodbye, and this stops one whose loop has hung.
TIME_LIMIT_MARGIN_S: Final = 60
#: The longest limit Plivo documents, its default for a call and for a transfer
#: (`own-loop-findings/2026-12-02/plivo/voice_xml_routing.md`, "Dial Attributes").
CARRIER_LIMIT_MAX_S: Final = 14_400
#: The most calls one reconciliation listing reads. Past it the caller is told there are more.
LISTING_CAP: Final = 2000

#: How often a recall looks again for the phone company's id of a dial still being placed.
_PLACING_POLL_S: Final = 0.25

PIPECAT_CAPABILITIES: Final = EngineCapabilities(
    records_audio=True,
    # Voices come from the catalogue this adapter lists, as on every hosted engine.
    stt="engine",
    tts="engine",
    llm="engine",
    agent_hosting="control_plane",
    campaigns=False,
    number_series=frozenset({"standard"}),
    caller_id=True,
    inbound_binding=True,
    transfer=False,
    in_call_handoff=True,
    action_tools=True,
    script_override=True,
    webhook_auth="hmac",
)


_CARRIER_KEYS: Final[dict[str, tuple[str, ...]]] = {
    "plivo": ("plivo_auth_id", "plivo_auth_token"),
    "exotel": ("exotel_account_sid", "exotel_api_key", "exotel_api_token"),
}
_LOOP_KEYS: Final = (
    "sarvam_voice_api_key",
    "gemini_api_key",
    "voice_worker_api_token",
    "voice_worker_stream_url",
)


def needed_keys() -> tuple[str, ...]:
    """The settings a call on our own loop cannot run without, for the carrier new numbers are
    bought on."""
    cfg = get_settings()
    hosted = ("voice_worker_service_host",) if cfg.voice_worker_runs_on == "pipecat_cloud" else ()
    return (*_LOOP_KEYS, *hosted, *_CARRIER_KEYS[cfg.carrier])


class _CredentialKeys:
    """Every key any deployment of this engine reads when asked of the class, and only the ones
    THIS deployment needs when asked of an adapter: readiness names what to set, and naming the
    other carrier's keys would send an operator after an account we do not use."""

    def __get__(self, instance: object | None, owner: type | None = None) -> tuple[str, ...]:
        every = (*_LOOP_KEYS, *(key for keys in _CARRIER_KEYS.values() for key in keys))
        return tuple(env_var_for(key) for key in (every if instance is None else needed_keys()))


class _Capabilities:
    """On Exotel a caller can be put through only once its flow has the step for it, so until an
    operator says so the hand-over is refused at publish instead of promised on a call. Read per
    use, because the carrier and its flow are settings."""

    def __get__(self, instance: object | None, owner: type | None = None) -> EngineCapabilities:
        if instance is None or carrier().hands_over:
            return PIPECAT_CAPABILITIES
        return PIPECAT_CAPABILITIES.model_copy(update={"in_call_handoff": False})


def _precondition(missing: str, *, detail: str, remediation: str) -> ProblemError:
    """A dial refused before anything rang (`agents.service.DIAL_NOT_PLACED_CODES`)."""
    log.warning("engine_dial_precondition_failed", extra={"engine": "pipecat", "missing": missing})
    return ProblemError(
        kind="business_rule",
        code=DIAL_PRECONDITION_FAILED,
        title="This call could not be placed",
        detail=detail,
        remediation=remediation,
    )


async def _refuse_without_a_loop(ref: str = "") -> None:
    """Nobody is rung while there is nothing to speak to them, nor while the copy that would speak
    to `ref`'s person is still to be started (`engine/loop_wake`). The phone company accepts a dial
    whatever state our loop is in, so without this a campaign rings its whole list while the loop
    is down, and everybody who picks up hears silence. The last places are left for people who
    ring in, whom the count of our own dials (`dial_lines`) does not see."""
    # Imported here: `outage` reads the engine in use from this package.
    from apps.api.engine.outage import note_dial_failure, outage_hold_error

    cfg = get_settings()
    loop = await loop_reading(cfg)
    kept = (
        inbound_line_reserve(loop.max_calls, cfg.inbound_reserved_lines, cfg.inbound_reserve_ratio)
        if loop.max_calls > 1
        else 0
    )
    if loop.standing == "full" or (loop.max_calls and loop.max_calls - loop.calls <= kept):
        raise lines_busy_error()
    if loop.standing == "down":
        # Counted like a dial the engine failed, so the second one holds every other.
        await note_dial_failure()
        raise outage_hold_error()
    await before_a_dial(cfg, loop, ref)


async def caller_id_held(tenant_id: UUID, caller_id: E164) -> ProblemError | None:
    """Why no call goes out from this number while the phone company has stopped the business's
    papers, or None: what a dial asks, for a screen that says a campaign is calling nobody."""
    line = await _line_of_caller_id(tenant_id, caller_id)
    return await papers_hold(tenant_id, caller_id) if line.name == "plivo" else None


async def _account_to_dial_from(line: Carrier, tenant_id: UUID, caller_id: E164) -> Carrier:
    """`line_of_number` for a dial: a read made before the phone company is asked to ring, so any
    failure of it is refused as not placed. Read as "it may have rung", the owner is told so, and
    a campaign person waits ten minutes on a call nobody made."""
    # Imported here: `outage` reads the engine in use from this package.
    from apps.api.engine.outage import counts_as_engine_down, note_dial_failure, outage_hold_error

    try:
        return await line_of_number(line, caller_id, strict=True)
    except ProblemError as exc:
        if isinstance(exc, EngineRejectedError) and exc.object_absent:
            refused = setup_refusal(NUMBER_NOT_ON_ACCOUNT)
            await note_setup_refusal(refused, tenant_id=tenant_id, caller_id=caller_id)
            raise refused from exc
        if counts_as_engine_down(exc):
            await note_dial_failure()
            raise outage_hold_error() from exc
        if isinstance(exc, EngineRateLimitedError):
            # A limit on reads, which Plivo counts apart from calls ("The limit applies separately",
            # `own-loop-findings/2026-12-02/plivo/voice_concepts_account-limits.md`): this dial
            # waits, and no other is held for it.
            raise DialsQueuedError(retry_after_s=exc.retry_after_s) from exc
        if isinstance(exc, EngineRejectedError):
            raise
        raise _precondition(
            "phone company account",
            detail="The phone company did not answer while the call was being prepared, so "
            "nobody was called.",
            remediation="Try again in a minute. If it keeps failing, contact us.",
        ) from exc


def _not_placed_reason(call: Mapping[str, Any], status: CallStatus) -> NotPlacedReason | None:
    """Why the phone company took this dial and never rang it, when that was not the person's."""
    if status != "failed":
        return None
    if call.get("cause") == records.NEVER_PLACED:
        return "dial_lost"
    if lines_were_full(call.get("carrier"), call.get("cause")):
        return "lines_full"
    return "refused" if refused_for_our_account(call.get("carrier"), call.get("cause")) else None


#: `AgentConfig`'s fields behind each setting the check compares, by our label for it
#: (`agents/engine_settings.AGENT_SETTING_LABELS`).
_SETTING_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "voice": ("engine_voice_id", "engine_byok_voice_id"),
    "voice_tuning": ("engine_byok_voice_tuning",),
    "speaking_speed": ("engine_speaking_speed",),
    "model": ("engine_own_model",),
    "language": ("language_primary", "languages_extra"),
    "max_call_seconds": ("max_call_duration_s",),
    "machine_detection": ("detect_machines",),
    "end_call_on_finish": ("end_call_on_finish",),
    "opening_waits_for_caller": ("opening_waits_for_caller",),
    "opening_wait": ("opening_wait_ms",),
    "turn_silence": ("turn_silence_ms", "turn_detection"),
    "early_answers": ("early_answers",),
    "interruptions": ("interrupt_words",),
    "temperature": ("temperature",),
    "reply_length": ("max_reply_tokens",),
    "silence_prompt": ("nudge_after_seconds", "nudge_count", "nudge_phrase"),
    "end_after_silence": ("end_after_silence_seconds",),
    "reask_wait": ("reask_after_ms",),
    "filler_lines": ("filler_lines",),
    "filler_timing": ("thinking_delay_ms", "thinking_repeat_ms"),
    "background_sound": ("ambience", "ambience_volume_pct"),
}


# --- one call as our own document, and that document as a snapshot ------------------------


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _present_part_s(row: CallRow, facts: CallFacts, report: CallReport | None) -> float:
    """How long our loop has been, or was, on the latest part of the call."""
    if row.answered_at is None:
        return 0.0
    left = report.ended_at if report is not None else row.handed_over_at or row.ended_at
    if left is None:
        return 0.0
    began = row.answered_at + timedelta(milliseconds=facts.began_ms)
    return max(0.0, (left - began).total_seconds())


def _agent_seconds(row: CallRow, facts: CallFacts, report: CallReport | None) -> int | None:
    """How long our loop was on a call it put through to a person, every time the caller was with
    it counted; None on any other."""
    if row.answered_at is None or (row.handed_over_at is None and not facts.parts):
        return None
    earlier = sum(part.seconds for part in facts.parts)
    return round(earlier + _present_part_s(row, facts, report))


def _cloud_seconds(row: CallRow, facts: CallFacts, report: CallReport | None) -> int:
    """How long the call was on Pipecat Cloud, over every part that ran there."""
    earlier = sum(part.seconds for part in facts.parts if part.on_cloud)
    now = _present_part_s(row, facts, report) if facts.on_cloud and row.opened_at else 0.0
    return math.ceil(earlier + now)


def _hand_over_facts(row: CallRow, facts: CallFacts) -> dict[str, Any]:
    """The transfer as it ended. One the caller came back from reached nobody, and what was
    agreed with the agent afterwards stands in place of the call-back we would book."""
    tried = next((i for i, part in enumerate(facts.parts) if not part.dropped), None)
    if row.handed_over_at is not None or tried is None:
        return {
            "handedOverAt": _iso(row.handed_over_at),
            "handOverStatus": row.hand_over_status,
            "handOverSeconds": row.hand_over_s,
        }
    back_at = facts.parts[tried].began_ms + round(facts.parts[tried].seconds * 1000)
    last = max(i for i, part in enumerate(facts.parts) if not part.dropped)
    again = facts.parts[last + 1].began_ms if last + 1 < len(facts.parts) else facts.began_ms
    report = row.report()
    spoke = report is not None and any(
        turn.speaker == "caller" and turn.start_ms >= again for turn in report.turns
    )
    return {
        "handedOverAt": _iso((row.answered_at or row.created_at) + timedelta(milliseconds=back_at)),
        "handOverStatus": "no-answer",
        "handOverSeconds": 0,
        "talkedAfter": spoke,
    }


def call_document(row: CallRow) -> dict[str, Any]:
    """Everything we hold about a call, as the archive keeps it. `snapshot_of` reads nothing
    else, so a call whose row has been pruned is still read from its archived copy."""
    facts = row.facts()
    # What a loop has said so far of a call it still has is for nobody else yet.
    told = row.reported_at is not None or row.settled_at is not None
    report = row.report() if told else None
    return {
        "call": {
            "id": row.ref,
            "agent": row.engine_agent_ref,
            "direction": row.direction,
            "carrier": row.carrier,
            "carrierCallId": row.carrier_call_id,
            "status": row.status,
            "cause": row.cause,
            "reported": row.reported_at is not None,
            "person": facts.person,
            "ours": facts.ours,
            "spokenBy": facts.spoken_by,
            "spokenModel": facts.spoken_model,
            "turnedAway": facts.turned_away,
            "connectSeconds": facts.connect_s,
            # Set for a call picked up that our loop never took: the phone line alone was paid for.
            "lineSeconds": row.carrier_s if row.opened_at is None else None,
            "startedAt": _iso(row.created_at),
            "openedAt": _iso(row.opened_at),
            "answeredAt": _iso(row.answered_at),
            "endedAt": _iso(row.ended_at),
            "seconds": row.duration_s,
            "recorded": row.recorded,
            **_hand_over_facts(row, facts),
            "agentSeconds": _agent_seconds(row, facts, report),
            "cloudSeconds": _cloud_seconds(row, facts, report),
            # The business's own phone, rung in our loop's place.
            "phone": {"lineSeconds": row.carrier_s, "seconds": facts.phone_s}
            if facts.phone_was_rung and (row.carrier_s or row.opened_at is not None)
            else None,
            "settledAt": _iso(row.settled_at),
        },
        "report": report.model_dump(mode="json") if report is not None else None,
    }


def _when(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) and value else None


def _spread(values: list[int]) -> tuple[int | None, int | None, int | None]:
    """(median, 90th percentile, longest)."""
    ordered = sorted(values)
    if not ordered:
        return None, None, None
    last = len(ordered) - 1
    return ordered[len(ordered) // 2], ordered[min(last, int(len(ordered) * 0.9))], ordered[last]


#: What a failed provider was for the caller, by what it does.
_PROBLEMS: Final[dict[str, EngineProblemKind]] = {
    "hearing": "own_key_failed",
    "thinking": "no_answer_from_model",
    "speaking": "voice_failed",
}


#: A silence this long is counted as a long one, the measure the healer reads on every engine.
_LONG_SILENCE_MS: Final = 10_000


def _answer_ms(timing: ReportedTiming) -> int | None:
    """The first sound of the answer itself. A report from before the loop told it apart from a
    filler has only the first sound, which is it when nothing came before."""
    if timing.answer_audio_ms is not None or timing.filler_first:
        return timing.answer_audio_ms
    return timing.first_audio_ms


def _gap(later: int | None, earlier: int | None) -> int | None:
    return None if later is None or earlier is None else max(0, later - earlier)


def _silences_ms(report: CallReport) -> list[int]:
    """Every stretch between two pieces of speech in which nobody spoke, whoever it was between."""
    silences: list[int] = []
    spoken_until: int | None = None
    for turn in sorted(report.turns, key=lambda turn: turn.start_ms):
        if spoken_until is not None:
            silences.append(max(0, turn.start_ms - spoken_until))
        spoken_until = max(spoken_until or 0, turn.end_ms or turn.start_ms)
    return silences


def _provider(report: CallReport, part: str, measure: str) -> tuple[int | None, int | None]:
    """(median, p90) of one provider's own measure, or nothing when it was not measured."""
    found = next(
        (t for t in report.service_timings if t.part == part and t.measure == measure), None
    )
    return (found.median_ms, found.p90_ms) if found else (None, None)


def _lookup_turns(report: CallReport) -> int | None:
    """Replies the agent looked something up for. A lookup belongs to the reply being made when its
    answer came; one before the first reply, to the opening. None when nobody can say."""
    looked = [run.at_ms for run in report.tool_runs if looks_something_up(run.name)]
    if not looked:
        return 0 if report.could_look_up else None
    began = [t.caller_stopped_ms for t in report.timings if t.caller_stopped_ms is not None]
    return len({sum(at <= run for at in began) for run in looked})


def call_ending(cause: str, report: CallReport | None, *, reported: bool) -> CallEnding | None:
    """None when the loop reported and its report has been cleared since: what was kept of it when
    it came says more than nothing."""
    if report is None:
        return None if reported else CallEnding(how=cause)
    spoke = report.agent_spoke
    if spoke is None:
        spoke = any(turn.speaker == "agent" for turn in report.turns)
    stood_in = report.spend.stand_in_characters > 0 or bool(report.stand_in_why)
    return CallEnding(
        how=cause or report.end_reason,
        reported=reported,
        failed_part=report.failed_provider or None,
        failure_category=report.failure_category,
        broke=report.broke,
        agent_spoke=spoke,
        stood_in=(report.stand_in_why or "unknown") if stood_in else None,
    )


def _problem(report: CallReport) -> EngineProblemKind | None:
    """What the caller met. A call our own code broke is a fault like any other to them."""
    if report.end_reason == "provider_failed" and not report.failed_provider:
        return "own_key_failed"
    return _PROBLEMS.get(report.failed_provider)


def _first_word(first: FirstWord | None, connect_s: int | None) -> dict[str, Any]:
    """What passed before the agent's first word. One held for the person to speak first says
    nothing of us, so its time to the first sound is left out."""
    if first is None:
        return {}
    heard = None if first.held else first.first_sound_ms
    return {
        "first_word_ms": heard,
        "first_word_session_ms": _gap(first.opened_ms, first.asked_ms),
        "first_word_ready_ms": _gap(first.ready_ms, first.opened_ms),
        "first_word_voice_ms": _gap(heard, first.ready_ms),
        "connect_s": connect_s,
        # The process was younger than the caller's wait, so it was started for them.
        "cold_start": None if connect_s is None else int(first.process_ms < connect_s * 1000),
        "opening_made_ahead": int(first.made_ahead),
    }


def report_quality(report: CallReport, *, connect_s: int | None = None) -> CallQuality | None:
    measured = report.timings or report.service_timings or report.first_word
    if not measured and not report.interruptions and not report.keypad_entries:
        return None
    thinking = _provider(report, "thinking", "ttfb")
    speaking = _provider(report, "speaking", "ttfb")
    hearing = _provider(report, "hearing", "processing")
    reply = _spread([t.first_audio_ms for t in report.timings if t.first_audio_ms is not None])
    answer = _spread([ms for t in report.timings if (ms := _answer_ms(t)) is not None])
    # From the model being asked to its first token.
    token = _spread(
        [ms for t in report.timings if (ms := _gap(t.first_token_ms, t.asked_ms or 0)) is not None]
    )
    silences = _silences_ms(report)
    return CallQuality(
        turns=len(report.timings) or None,
        answer_ms_median=answer[0],
        answer_ms_p90=answer[1],
        answer_ms_max=answer[2],
        reply_ms_median=reply[0],
        reply_ms_p90=reply[1],
        reply_ms_max=reply[2],
        first_token_ms_median=token[0],
        first_token_ms_p90=token[1],
        first_token_ms_max=token[2],
        long_silences=sum(ms >= _LONG_SILENCE_MS for ms in silences) if silences else None,
        longest_silence_s=max(silences) / 1000 if silences else None,
        interruptions=report.interruptions,
        model_errors=1 if report.failed_provider == "thinking" else 0,
        knowledge_turns=_lookup_turns(report),
        thinking_first_byte_ms_median=thinking[0],
        thinking_first_byte_ms_p90=thinking[1],
        speaking_first_byte_ms_median=speaking[0],
        speaking_first_byte_ms_p90=speaking[1],
        hearing_processing_ms_median=hearing[0],
        hearing_processing_ms_p90=hearing[1],
        keypad_entries=report.keypad_entries,
        **_first_word(report.first_word, connect_s),
    )


def report_timeline(report: CallReport) -> CallTimeline | None:
    if not report.timings:
        return None
    return CallTimeline(
        turns=[
            TurnTiming(
                turn=number,
                caller_stopped_at_ms=timing.caller_stopped_ms,
                wait_before_decision_ms=timing.decided_ms,
                recogniser_ms=timing.heard_ms,
                ear_check_ms=_gap(timing.decided_ms, timing.heard_ms),
                model_asked_ms=timing.asked_ms,
                model_first_sentence_ms=_gap(timing.first_token_ms, timing.asked_ms),
                voice_ms=_gap(timing.answer_audio_ms, timing.first_sentence_ms),
                final_words_ms=timing.heard_ms,
                turn_decided_ms=timing.decided_ms,
                first_sound_ms=timing.first_audio_ms,
                first_sound_kind=None
                if timing.first_audio_ms is None
                else "filler"
                if timing.filler_first
                else "answer",
                answer_ms=_answer_ms(timing),
                answer_text_ms=timing.first_token_ms,
            )
            for number, timing in enumerate(report.timings, start=1)
        ]
    )


def _hand_over_leg(call: Mapping[str, Any]) -> HandoffLeg | None:
    if not call.get("handedOverAt"):
        return None
    status = str(call.get("handOverStatus") or "")
    outcome: HandoffLegOutcome = (
        "connected"
        if status == "completed"
        else "unreached"
        if status in records.PERSON_UNREACHED
        else "unknown"
    )
    return HandoffLeg(
        outcome=outcome,
        raw_status=status,
        duration_s=call.get("handOverSeconds"),
        engine_left_after_s=call.get("agentSeconds"),
        talked_after=bool(call.get("talkedAfter")),
    )


#: Who the stand-in voice is (`voice_worker.providers.stand_in_behind`).
STAND_IN_VOICE_PROVIDER: Final = SARVAM_VOICE_PROVIDER


def _voices_apart(call: Mapping[str, Any], report: CallReport | None) -> list[CallBackupUsage]:
    """The characters spoken on this call that its minute does not cover, by provider, each at
    that provider's own attested price (`workers/pipeline._backup_rows`): a Gnani voice's own, and
    what the stand-in said after the agent's voice failed, which is never inside the agent's
    voice's count and price."""
    if report is None:
        return []
    said = [
        (GNANI_PROVIDER, call.get("spokenModel") or "", report.spend.spoken_characters)
        if call.get("spokenBy") == GNANI_PROVIDER
        else ("", "", 0),
        (STAND_IN_VOICE_PROVIDER, stand_in_voice()[0], report.spend.stand_in_characters),
    ]
    return [
        CallBackupUsage(component="voice", provider=provider, model=model, characters=characters)
        for provider, model, characters in said
        if characters
    ]


def _second_model(report: CallReport | None) -> list[CallBackupUsage]:
    """What the model that answered in the agent's own one's place used, at that model's price."""
    if report is None or not report.second_model:
        return []
    spend = report.spend
    used = CallBackupUsage(
        component="model",
        provider="google",
        model=report.second_model,
        input_tokens=spend.second_model_input_tokens,
        cached_input_tokens=spend.second_model_cached_tokens,
        output_tokens=spend.second_model_output_tokens,
    )
    return [used] if used.input_tokens or used.output_tokens else []


def snapshot_of(document: Mapping[str, Any]) -> ExecutionSnapshot:
    call = document.get("call")
    if not isinstance(call, dict) or not call.get("id"):
        raise ProblemError(
            kind="dependency",
            code="engine_bad_response",
            title="A call's record could not be read",
            detail="The call's record is missing its call.",
        )
    ref = str(call["id"])
    stored = document.get("report")
    report = CallReport.model_validate(stored) if stored else None
    status = cast("CallStatus", call["status"])
    inbound = call["direction"] == "inbound"
    settled = _when(call.get("settledAt"))
    said = [turn for turn in report.turns if turn.text.strip()] if report else []
    return ExecutionSnapshot(
        engine_call_id=ref,
        engine_agent_ref=str(call["agent"]),
        direction=cast("CallDirection", call["direction"]),
        status=status,
        raw_status=status,
        terminal=status in TERMINAL_STATUSES,
        billable_ready=settled is not None,
        billable_ready_at=settled,
        started_at=_when(call.get("startedAt")),
        ended_at=_when(call.get("endedAt")),
        duration_s=call.get("seconds"),
        from_e164=(call.get("person") if inbound else call.get("ours")) or None,
        to_e164=(call.get("ours") if inbound else call.get("person")) or None,
        # Our own address of it, resolved by `recording_source` when it is fetched.
        recording_url=ref if call.get("recorded") else None,
        transcript=[
            TranscriptTurn(
                call_id=ref,
                idx=index,
                speaker=turn.speaker,
                text=turn.text,
                start_ms=turn.start_ms,
                end_ms=turn.end_ms,
            )
            for index, turn in enumerate(said)
        ],
        quality=report_quality(report, connect_s=call.get("connectSeconds")) if report else None,
        speech_stops=report.speech_stops if report else [],
        fillers=report.fillers if report else [],
        ending=call_ending(
            str(call.get("cause") or ""), report, reported=bool(call.get("reported"))
        )
        if settled is not None
        else None,
        problem=_problem(report) if report else None,
        llm_usage=CallLlmUsage(
            input_tokens=report.spend.input_tokens,
            output_tokens=report.spend.output_tokens,
            cached_input_tokens=report.spend.cached_input_tokens,
            input_tokens_estimated=False,
        )
        if report
        else None,
        tts_characters=report.spend.spoken_characters if report else None,
        backup_usage=[*_voices_apart(call, report), *_second_model(report)],
        turned_away=bool(call.get("turnedAway")),
        billing=CallBilling(keys="llm", carrier_only=True, billed_seconds=call["lineSeconds"])
        if call.get("lineSeconds")
        else ran_on(call.get("spokenBy")),
        handoff=_hand_over_leg(call),
        phone_leg=PhoneLeg(caller_s=phone["lineSeconds"], person_s=phone["seconds"])
        if (phone := call.get("phone"))
        else None,
        not_placed_reason=_not_placed_reason(call, status),
        hosted_s=call.get("cloudSeconds") or 0,
        engine=records.ENGINE,
    )


def _snapshot(row: CallRow) -> ExecutionSnapshot:
    document = call_document(row)
    return snapshot_of(document).model_copy(
        update={"raw_document": engine_document(document, engine=records.ENGINE)}
    )


# --- the engine ---------------------------------------------------------------------------


def _named_number(held: CarrierName, number: ProvisionedNumber) -> ProvisionedNumber:
    """A carrier's number as we hold it: its handle says which engine and which carrier."""
    return number.model_copy(
        update={"engine_number_ref": number_handle(held, str(number.engine_number_ref))}
    )


#: The handle of the number a dial presents. Under the tenant's RLS, so only its own.
_CALLER_ID_HANDLE_SQL: Final = (
    "SELECT engine_number_ref FROM phone_numbers WHERE e164 = :e AND released_at IS NULL "
    "AND provider = :provider"
)


async def _line_of_caller_id(tenant_id: UUID, caller_id: E164) -> Carrier:
    """The carrier that holds the number a dial presents: no other can present it. A number with
    no record here (our own test lines) or none naming its carrier is on the one new numbers are
    bought on."""
    async with joined_tenant_session(tenant_id) as session:
        handle = await session.scalar(
            text(_CALLER_ID_HANDLE_SQL), {"e": caller_id, "provider": records.ENGINE}
        )
    held = number_at(str(handle) if handle else None)
    return carrier(held[0]) if held else carrier()


def _number_at(number: ProvisionedNumber) -> tuple[Carrier, str]:
    """(the carrier that holds it, the carrier's own id for it)."""
    if not number.engine_number_ref:
        raise ProblemError(
            kind="dependency",
            code="engine_number_not_linked",
            title="This number is not connected",
            detail="Our phone company has no record of this number, so no agent can answer it.",
            remediation="Record the number from the list our phone company holds, then try again.",
        )
    held = number_at(number.engine_number_ref)
    if held is not None:
        return carrier(held[0]), held[1]
    return carrier(), number.engine_number_ref


#: `workers/opening_sound.make_opening_sound`. A literal so `scripts/check_job_wiring` reads it.
MAKE_OPENING_JOB: Final = "make_opening_sound"


async def _have_opening_made(ref: EngineAgentRef) -> None:
    """Promise the opening's sound in the transaction that saved the agent, unless the one kept is
    already this opening in this voice."""
    # Imported here: `reliability` reaches this package for its own clients.
    from apps.api.reliability.service import enqueue_outbox

    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        return
    async with joined_tenant_session(tenant_id) as session:
        want = opening_sound.wanted(await records.read_agent(ref, session))
        if await opening_sound.kept_key(session, ref) != (want.key if want is not None else None):
            await enqueue_outbox(session, job=MAKE_OPENING_JOB, payload={"ref": ref})


class PipecatEngine:
    """`VoiceEngine` over our own rows and a phone carrier."""

    name: str = records.ENGINE
    capabilities: EngineCapabilities = cast("EngineCapabilities", _Capabilities())
    credential_env_keys: tuple[str, ...] = cast("tuple[str, ...]", _CredentialKeys())
    listing_cap: int = LISTING_CAP

    def holds_credentials(self) -> bool:
        cfg = get_settings()
        return all((getattr(cfg, key) or "").strip() for key in needed_keys())

    # --- agents ------------------------------------------------------------------------

    def _check(self, cfg: AgentConfig) -> None:
        for leg, value in (
            ("stt", cfg.models.stt_model),
            ("llm", cfg.models.llm_model),
            ("tts", cfg.models.tts_voice),
        ):
            require_speech_leg(leg, engine=self, value=value)  # type: ignore[arg-type]
        if cfg.handoff is not None:
            require_capability("in_call_handoff", engine=self)
        if cfg.engine_voice_id or cfg.engine_byok_voice_id:
            # Refused at publish, where somebody can choose another, not on a ringing phone.
            spoken_voice(cfg)

    async def create_agent(self, cfg: AgentConfig) -> EngineAgentRef:
        self._check(cfg)
        ref = records.agent_ref(cfg)
        await records.save_agent(cfg, ref=ref)
        await _have_opening_made(ref)
        return ref

    async def update_agent(self, ref: EngineAgentRef, cfg: AgentConfig) -> None:
        self._check(cfg)
        await records.read_agent(ref)
        await records.save_agent(cfg, ref=ref)
        await _have_opening_made(ref)

    async def override_call_script(
        self, ref: EngineAgentRef, *, opening_line: str, system_prompt: str
    ) -> None:
        await records.set_override(
            ref, opening_line=opening_line.strip(), system_prompt=system_prompt
        )

    async def forward_line(
        self,
        ref: EngineAgentRef,
        *,
        phone_e164: str,
        line: str,
        opening_line: str,
        system_prompt: str,
    ) -> None:
        """Put every caller of this agent through to another phone. The phone company is asked
        as the call opens (`worker/voice_service`), before any part of ours that may be what is
        broken; the words are for a call it would not move."""
        require_capability("in_call_handoff", engine=self)
        await records.set_override(
            ref,
            opening_line=opening_line.strip(),
            system_prompt=system_prompt,
            forward=HandoffSpec(
                destination_e164=phone_e164,
                trigger="Straight after your greeting, whatever the caller says.",
                spoken_line=line,
            ),
        )

    async def get_agent(self, ref: EngineAgentRef) -> AgentSnapshot:
        agent = await records.read_agent(ref)
        cfg = agent.config
        return AgentSnapshot(
            engine_agent_ref=ref,
            name=cfg.name,
            system_prompt=call_prompt(agent),
            system_prompt_readable=True,
            greeting=first_words(agent),
            greeting_readable=True,
            engine_own_voice_key=bool(cfg.engine_byok_voice_id),
            engine_own_model=in_call_model(cfg),
            engine_own_model_readable=True,
            handoff_destinations=(cfg.handoff.destination_e164,) if cfg.handoff else (),
            handoff_destinations_readable=True,
            engine=self.name,
        )

    async def settings_drift(self, ref: EngineAgentRef, cfg: AgentConfig) -> list[str]:
        """The settings whose value on the agent's record is no longer what a publish now would
        write (`agents/engine_settings.py`): a release that sets one differently, or a record
        written by hand. Never the words, which are a publish's, nor recording, which the
        notices and the truthful answers speak of, nor the person a caller is put through to, who
        is asked for on every call (`worker/voice_service._taker`)."""
        held = records.dump_config((await records.read_agent(ref)).config)
        wanted = records.dump_config(cfg)
        return [
            label
            for label, fields in _SETTING_FIELDS.items()
            if any(held.get(name) != wanted.get(name) for name in fields)
        ]

    async def repair_settings(
        self, ref: EngineAgentRef, cfg: AgentConfig, drifted: Sequence[str]
    ) -> None:
        self._check(cfg)
        names = [name for label in drifted for name in _SETTING_FIELDS[label]]
        fields = {name: getattr(cfg, name) for name in names}
        await records.change_config(ref, lambda held: held.model_copy(update=fields))
        log.info(
            "engine_agent_settings_put_back",
            extra={"engine": self.name, "moved": list(drifted)},
        )

    async def delete_agent(self, ref: EngineAgentRef) -> None:
        """The agent's calls stay: they are the client's record, not the agent's."""
        await records.forget_agent(ref)

    # --- calls -------------------------------------------------------------------------

    def _ready_to_dial(self, cfg: AgentConfig, line: Carrier) -> None:
        missing = [*missing_own_keys()]
        if (
            spoken_voice(cfg).provider == STUDIO_PROVIDER
            and not (get_settings().cartesia_api_key or "").strip()
        ):
            missing.append("cartesia_api_key")
        missing += [
            key
            for key in ("voice_worker_stream_url", "voice_worker_api_token", "webhook_base_url")
            if not (getattr(get_settings(), key) or "").strip()
        ]
        if not line.ready():
            missing += _CARRIER_KEYS[line.name]
        if missing:
            raise _precondition(
                ", ".join(env_var_for(key) for key in dict.fromkeys(missing)),
                detail="Our calling service is not fully set up, so nobody was called.",
                remediation="We have been told. Try again later.",
            )

    async def start_outbound_call(
        self, ref: EngineAgentRef, to: E164, ctx: CallContext
    ) -> CallHandle:
        """Write the call, then dial it. A second dial under the same `ctx.call_id` places no
        second call: the first one's handle is the answer."""
        # The truthful-answer rule is in the agent's own record, proved at publish.
        require_call_compliance_floor(engine=self, prompt_on_the_wire=None)
        return await self._dial(ref, to, ctx)

    async def _dial(self, ref: EngineAgentRef, to: E164, ctx: CallContext) -> CallHandle:
        """Under the two verbs that ring a phone, each with its own gate above it:
        `start_outbound_call` and `place_forwarding_test_call`."""
        agent = await records.read_agent(ref)
        if not ctx.from_e164:
            raise _precondition(
                "caller id",
                detail="This agent has no number to call from, so nobody was called.",
                remediation="Give the agent a number to call from.",
            )
        tenant_id = UUID(agent.config.tenant_id)
        line = await _line_of_caller_id(tenant_id, ctx.from_e164)
        self._ready_to_dial(agent.config, line)
        if line.name == "plivo" and (held := await papers_hold(tenant_id, ctx.from_e164)):
            raise held
        line = await _account_to_dial_from(line, tenant_id, ctx.from_e164)
        opening = fill_spoken_line(
            ctx.opening or first_words(agent), {**call_variables(to, ctx, opening="")}
        )
        if not opening:
            raise _precondition(
                "opening line",
                detail="This agent has no opening line, so nobody was called.",
                remediation="Give the agent an opening line and publish it again.",
            )
        # The prompt quotes the agent's own opening; words this dial brought it is told, as said.
        values = call_variables(to, ctx, opening=opening if ctx.opening else "")
        call_id = UUID(ctx.call_id) if ctx.call_id else uuid7()
        limit = ctx.max_call_seconds or agent.config.max_call_duration_s
        line_limit = limit + TIME_LIMIT_MARGIN_S
        movable = line.hands_over and await records.may_hand_over(ref)
        if movable:
            # The limit covers the person's conversation too. The loop still ends its own part
            # at `limit`, and `workers/voice_calls` hangs up a call whose loop has not.
            line_limit = min(
                line_limit + get_settings().hand_over_max_minutes * 60, CARRIER_LIMIT_MAX_S
            )
        facts = CallFacts(
            person=to,
            ours=ctx.from_e164,
            opening=opening,
            values=values,
            movable=movable or not line.moves_on_close,
        )
        handle = records.call_ref(tenant_id, call_id)
        await _refuse_without_a_loop(handle)
        # Its own transaction, committed before the dial: the caller's may roll back, and a
        # phone that is ringing must leave a record behind whatever happens here.
        async with tenant_session(tenant_id) as session:
            fresh = await records.insert_call(
                session,
                call_id=call_id,
                tenant_id=tenant_id,
                engine_agent_ref=ref,
                direction="outbound",
                carrier=line.name,
                carrier_call_id=None,
                status="queued",
                time_limit_s=limit,
                facts=facts,
            )
            if fresh and not await has_room(
                session, get_settings(), tenant_id=tenant_id, caller=False
            ):
                # Raised here, so the row goes with the transaction and nobody is rung.
                raise lines_busy_error()
        if not fresh:
            log.info("engine_dial_repeated", extra={"engine": self.name, "call_id": str(call_id)})
            return handle
        try:
            carrier_call_id = await line.dial(
                to=to,
                caller_id=ctx.from_e164,
                ref=handle,
                time_limit_s=line_limit,
                movable=movable,
            )
        except ProblemError as exc:
            if _nobody_rung(exc):
                await _close_unplaced(tenant_id, call_id)
            await note_setup_refusal(exc, tenant_id=tenant_id, caller_id=ctx.from_e164)
            # Otherwise the phone may be ringing: its callbacks carry our id, and the settle
            # sweep asks the phone company about a call nothing was heard of.
            raise
        await _placed(tenant_id, call_id, carrier_call_id)
        return handle

    async def end_call(self, call_id: str) -> RecallOutcome:
        """Call off a dial nobody has picked up. Never `PREVENTED`: the phone company does not
        say whether it had begun to ring, and only that word may be recorded as "not called".

        A dial still being sent to the phone company has no id there to hang up yet, so the
        recall waits for one, for as long as that request may take: returning at once would
        let a number put on the do-not-call list meanwhile ring to the end."""
        row = await records.read_call(call_id)
        waited = 0.0
        while row.carrier_call_id is None and not row.over and waited < REQUEST_TIMEOUT_S:
            await asyncio.sleep(_PLACING_POLL_S)
            waited += _PLACING_POLL_S
            row = await records.read_call(call_id)
        if row.over or row.opened_at is not None or row.status == "in_progress":
            return RecallOutcome.ALREADY_RUNNING
        if row.carrier_call_id is not None:
            line = await line_of_number(carrier(row.carrier), row.facts().ours)
            await line.hang_up(row.carrier_call_id)
        return RecallOutcome.UNKNOWN

    async def can_end_call(self, call_id: str) -> bool:
        """Ending a dial needs only the keys of the carrier it went out on (D-1112), not the
        loop's nor those of the carrier new numbers are bought on."""
        try:
            row = await records.read_call(call_id)
        except ProblemError:
            # `end_call` meets the same and its failure is counted, never skipped.
            return True
        return carrier(row.carrier).ready()

    async def hang_up_call(self, handle: str) -> None:
        row = await records.read_call(handle)
        if row.over:
            return
        ended = row.carrier_call_id is not None and await (
            await line_of_number(carrier(row.carrier), row.facts().ours)
        ).hang_up(row.carrier_call_id)
        if not ended:
            log.warning("engine_call_not_hung_up", extra={"call_id": str(row.id)})

    # --- the forwarding verification call (`engine/forwarding_probe.py`) ---------------

    async def converge_forwarding_test_agent(self, leg: int, *, tenant_id: UUID) -> str:
        """Kept under the business being tested, like every call of this engine, so its legs
        are read, pruned and erased with the rest. Not recorded: no call of the client's names
        the audio, so no retention clock would reach it."""
        return await self.create_agent(
            forwarding_test_config(leg, tenant_id=tenant_id, recorded=False)
        )

    async def place_forwarding_test_call(
        self, *, agent_ref: str, from_e164: str, to_e164: str, reference: str
    ) -> str:
        # The test's agent is composed like every other, so the rule is in its record too.
        require_call_compliance_floor(engine=self, prompt_on_the_wire=None)
        return await self._dial(
            agent_ref,
            to_e164,
            CallContext(
                call_id=reference,
                from_e164=from_e164,
                opening=TEST_CALL_PURPOSE,
                max_call_seconds=TEST_CALL_MAX_SECONDS,
            ),
        )

    async def read_forwarding_leg(self, handle: str) -> ForwardingLegReport:
        row = await records.read_call(handle)
        agent = await records.read_agent(row.engine_agent_ref)
        return forwarding_leg_report(_snapshot(row), agent.config)

    async def hang_up_forwarding_leg(self, handle: str) -> None:
        await self.hang_up_call(handle)

    async def transfer(self, call_id: str, to: E164, warm: bool) -> None:
        raise engine_lacks("transfer", engine=self.name)

    async def get_execution(self, call_id: str) -> ExecutionSnapshot:
        return _snapshot(await records.read_call(call_id))

    async def get_call_timeline(self, call_id: str) -> CallTimeline | None:
        report = (await records.read_call(call_id)).report()
        return report_timeline(report) if report is not None else None

    def snapshot_from_delivery(self, payload: dict[str, Any]) -> ExecutionSnapshot:
        """A call from its archived document, once its row is gone (`engine_delivery`)."""
        return snapshot_of(payload).model_copy(
            update={"raw_document": engine_document(payload, engine=self.name)}
        )

    def placed_reference(self, snapshot: ExecutionSnapshot) -> str | None:
        """A call's id here IS its `calls.id`."""
        return str(records.parse_call_ref(snapshot.engine_call_id)[1])

    async def find_placed_call(self, reference: str, *, agent_ref: str | None = None) -> str | None:
        """None is proof nobody was rung: the row is written before the phone company is asked.
        It is asked whether it answers at all, because the hold on a failing phone company is
        lifted by this call (`engine/outage.py`). So is our own loop, when the question is the
        hold's own probe: a real id asks only whether that person was rung."""
        found = await records.find_call(reference)
        if found is not None:
            return records.call_ref(*found)
        await carrier().ping()
        from apps.api.engine.outage import PROBE_REFERENCE, outage_hold_error

        if reference == PROBE_REFERENCE and (await loop_reading(get_settings())).standing == "down":
            raise outage_hold_error()
        return None

    async def list_executions(self, *, since: datetime) -> ExecutionListing:
        wanted = await records.scan_calls("recent", since=since, cap=self.listing_cap + 1)
        by_tenant: dict[UUID, list[UUID]] = {}
        for tenant_id, call_id in wanted[: self.listing_cap]:
            by_tenant.setdefault(tenant_id, []).append(call_id)
        snapshots = [
            snapshot_of(call_document(row))
            for tenant_id, ids in by_tenant.items()
            for row in await records.load_calls(tenant_id, ids)
        ]
        whole = len(wanted) <= self.listing_cap
        return ExecutionListing(
            snapshots=snapshots,
            complete=whole,
            incomplete_reason=None if whole else "page_cap_reached",
        )

    def recording_source(self, snapshot: ExecutionSnapshot) -> EngineRecordingSource | None:
        """The loop puts the recording straight where the pipeline keeps it, so there is nothing
        to fetch: the pipeline sees that it is there, records the pointer and tells the client's
        CRM, as for every other engine."""
        if not snapshot.terminal or snapshot.recording_url is None:
            return None
        from apps.workers.storage import recording_key

        key = recording_key(*records.parse_call_ref(snapshot.engine_call_id))
        return EngineRecordingSource(url=key, held=True)

    def verify_webhook(
        self, headers: dict[str, str], body: bytes, source_ip: str
    ) -> WebhookVerdict:
        """Nothing posts to this engine's results address: the loop reports to the API with its
        own credential, and carriers post to `voice-runtime`'s carrier routes."""
        return WebhookVerdict(ok=False, method="hmac", reason="this engine takes no deliveries")

    def parse_webhook(self, payload: dict[str, Any]) -> CallEvent:
        stated = payload.get("status")
        status = cast("CallStatus", stated) if str(stated) in _STATUSES else "failed"
        agent = payload.get("agent_id")
        return CallEvent(
            call_id=str(payload.get("execution_id") or payload.get("id") or ""),
            engine_agent_ref=agent if isinstance(agent, str) else None,
            direction="inbound" if payload.get("direction") == "inbound" else "outbound",
            status=status,
            raw_status=stated if isinstance(stated, str) else "unknown",
            engine=self.name,
        )

    # --- numbers -----------------------------------------------------------------------

    async def search_numbers(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        require_capability("numbers", engine=self)
        return await carrier().search(query)

    async def provision_number(self, spec: NumberSpec) -> ProvisionedNumber:
        if not self.capabilities.provisions(spec.series):
            raise engine_lacks("numbers", engine=self.name)
        if not spec.e164:
            raise ProblemError.business_rule(
                "number_not_chosen",
                "A number must be chosen from the search results before it can be bought.",
                remediation="Search for available numbers first, then buy the one you picked.",
            )
        line = carrier()
        return _named_number(line.name, await line.buy(spec))

    async def release_number(self, number: ProvisionedNumber) -> None:
        held_by, ref = _number_at(number)
        await held_by.release(number.e164, ref)

    async def list_engine_numbers(self) -> Sequence[ProvisionedNumber]:
        """Every carrier that can hold our numbers is read, so a number left on the carrier we
        bought on before the setting changed is still listed."""
        return [
            _named_number(line.name, number)
            for line in carriers_holding_numbers()
            for number in await line.numbers()
        ]

    async def bind_inbound_number(self, ref: EngineAgentRef, number: ProvisionedNumber) -> None:
        """Have the number's calls come to us. WHICH agent answers is our own row's to say, read
        as each call arrives (`worker/voice_service`), so moving a number between agents here
        needs nothing of the phone company."""
        held_by, number_ref = _number_at(number)
        await held_by.answer_here(number.e164, number_ref, on=True)

    async def unbind_inbound_number(self, number: ProvisionedNumber) -> None:
        held_by, number_ref = _number_at(number)
        try:
            await held_by.answer_here(number.e164, number_ref, on=False)
        except EngineRejectedError as exc:
            if not exc.object_absent:
                raise

    # --- our keys and the voices they speak ----------------------------------------------

    async def set_llm_credential(
        self, secret: str, *, provider: LlmProvider
    ) -> LlmCredentialPlacement:
        raise engine_lacks("llm", engine=self.name)

    async def own_key_state(self) -> OwnVoiceKeyState:
        return own_key_state()

    async def set_agent_own_voice_key(self, ref: str, *, on: bool) -> None:
        """Which voice an agent speaks is decided by its voice alone on this engine."""

    async def list_hosted_voices(self) -> HostedVoiceListing:
        """Sarvam's and Gnani's. Gnani's also while they are switched off, so an operator can
        listen to them and choose before switching them on."""
        from apps.api.engine.gnani_voices import catalogue
        from apps.api.engine.sarvam_voices import list_clear_voices

        sarvam = await list_clear_voices()
        return sarvam.model_copy(update={"voices": [*sarvam.voices, *catalogue().values()]})

    async def list_own_key_voices(self) -> HostedVoiceListing:
        from apps.api.engine.cartesia_voices import list_studio_voices

        return await list_studio_voices()

    async def preview_own_key_voice(
        self,
        *,
        voice_id: str,
        text: str | None,
        language: str | None,
        tuning: ByokVoiceTuning | None = None,
    ) -> PreviewAudio:
        """One line in either rung's voice, spoken by the provider it belongs to."""
        from apps.api.engine import cartesia_voices, gnani_voices, sarvam_voices

        speak = (
            sarvam_voices.speak
            if clear_voice_of(voice_id) is not None
            else gnani_voices.speak
            if gnani_voice_of(voice_id) is not None
            else cartesia_voices.speak
        )
        return await speak(voice_id=voice_id, text=text, language=language, tuning=tuning)

    async def list_voices(self) -> EngineVoiceListing:
        raise engine_lacks("tts", engine=self.name)


_STATUSES: Final[frozenset[object]] = frozenset(
    {*TERMINAL_STATUSES, "queued", "ringing", "in_progress"}
)


def _nobody_rung(exc: ProblemError) -> bool:
    """Did the phone company refuse the dial, or never receive it?"""
    if isinstance(exc, EngineRejectedError):
        return exc.request_refused
    return (
        request_never_sent(exc)
        or exc.code
        in (
            "engine_rate_limited",
            "carrier_lines_busy",
            "carrier_not_configured",
            "voice_worker_not_configured",
        )
        or exc.code in SETUP_REFUSAL_CODES
    )


async def _close_unplaced(tenant_id: UUID, call_id: UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE voice_calls SET status = 'failed', cause = 'not_placed', "
                "ended_at = now(), settled_at = now(), dial_sealed = NULL, updated_at = now() "
                "WHERE id = :id AND settled_at IS NULL AND opened_at IS NULL"
            ),
            {"id": call_id},
        )


async def _placed(tenant_id: UUID, call_id: UUID, carrier_call_id: str) -> None:
    """Record the phone company's id, on the call's `calls` row too: an erasure has to quote it
    to them. A callback may have arrived first, so nothing already said is overwritten."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE voice_calls SET carrier_call_id = COALESCE(carrier_call_id, :ccid), "
                "status = CASE WHEN status = 'queued' THEN 'ringing' ELSE status END, "
                "updated_at = now() WHERE id = :id"
            ),
            {"id": call_id, "ccid": carrier_call_id},
        )
        await session.execute(
            text(
                "UPDATE calls SET carrier_call_id = :ccid, updated_at = now() "
                "WHERE id = :id AND carrier_call_id IS NULL"
            ),
            {"id": call_id, "ccid": carrier_call_id},
        )


__all__ = [
    "LISTING_CAP",
    "PIPECAT_CAPABILITIES",
    "TIME_LIMIT_MARGIN_S",
    "PipecatEngine",
    "call_document",
    "call_ending",
    "caller_id_held",
    "needed_keys",
    "number_handle",
    "report_quality",
    "report_timeline",
    "snapshot_of",
]
