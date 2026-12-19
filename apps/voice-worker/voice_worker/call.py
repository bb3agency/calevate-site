"""One phone call, from the carrier's socket to the report our API settles it by.

    shake hands -> open the session -> run the pipeline -> upload the audio -> report once

Nothing here is shared between calls but the HTTP clients and the certificate store, so a call
that breaks breaks alone.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from fastapi import WebSocket, WebSocketDisconnect
from fastapi.websockets import WebSocketState
from loguru import logger
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext, LLMContextMessage
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.turns.user_start import TranscriptionUserTurnStartStrategy
from pipecat.turns.user_stop import EagerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner
from whyb_shared.speech_stops import SpeechWatch
from whyb_shared.turn_checks import looks_something_up
from whyb_shared.voice_session import (
    CallReport,
    CameBack,
    EndReason,
    FirstWord,
    LoopTuning,
    RefusedSession,
    ReportedTurn,
    VoiceSession,
)

from voice_worker.ambience import Ambience
from voice_worker.api_client import REPORT_BUDGET_S, ApiClient, ApiUnavailableError
from voice_worker.carrier import (
    CarrierStream,
    LateAudio,
    NotACallError,
    carrier_signature,
    framing,
    open_request,
    shake_hands,
)
from voice_worker.gauges import Gauges
from voice_worker.guard import LeakCheck, SpokenGuard
from voice_worker.keypad import Keypad
from voice_worker.ledger import STAND_IN_VOICE, CallLedger
from voice_worker.machine import MachineCheck
from voice_worker.manners import Conductor, ProviderPart
from voice_worker.opening import Arrival
from voice_worker.providers import (
    build_hearing,
    build_thinking,
    build_voice,
    last_words,
    stand_in_behind,
)
from voice_worker.recorder import joined, start_recording
from voice_worker.settings import SAMPLE_RATE, WorkerSettings
from voice_worker.stages import Ear, Mouth, Turns
from voice_worker.tools import CallTools
from voice_worker.turn_taking import CallerWords, FinishedTurn
from voice_worker.word_lists import use_lists_of

#: The wait for a second piece of one utterance; Sarvam has already waited out the silence.
_PIECES_S: Final = 0.2
#: A turn that began on a sound and never became words is given up after this.
_WORDLESS_TURN_S: Final = 3.0
#: Between two keepings of what has been said so far when no turn has ended: a long reply, or
#: what has been spent. A turn that ends, or a tool that answers, is kept sooner (`so_far_gap_s`).
_SO_FAR_EVERY_S: Final = 10.0
#: The keepings all of this process's calls may make in a minute between them: half of what our API
#: lets the loop's one secret make (`apps/api/core/ratelimit.py`, `worker_api`, 600 a minute), so
#: the opens, reports and hand-overs that share it keep the other half.
_SO_FAR_SHARE_PER_MIN: Final = 300
#: However few calls there are, one call's keepings are never closer together than this.
_SO_FAR_GAP_MIN_S: Final = 1.0
#: A provider that cannot be reached holds the pipeline back this long and no longer.
_SETUP_S: Final = 8.0
_TEARDOWN_S: Final = 5.0
#: A call whose frames stop moving is said once to be stalled, and then no more often than this.
_STALL_EVERY_S: Final = 60.0
#: The audio is put away before the report, which says whether it was. A store that has not taken
#: it by then costs the recording and never the report.
RECORDING_PATIENCE_S: Final = 300.0
#: The longest `settle` takes, which a process that is stopping waits out (`serve.py`).
SETTLE_BUDGET_S: Final = RECORDING_PATIENCE_S + REPORT_BUDGET_S


def so_far_gap_s(max_calls: int) -> float:
    """The least time between two keepings of one call, with every place of the process taken."""
    return max(_SO_FAR_GAP_MIN_S, 60.0 * max_calls / _SO_FAR_SHARE_PER_MIN)


def _earlier(back: CameBack) -> list[LLMContextMessage]:
    """The conversation so far, for the model of a call that goes on: what each side said and what
    each tool found, in the order it happened."""
    told: list[tuple[int, str, str]] = [
        (turn.start_ms, "user" if turn.speaker == "caller" else "assistant", turn.text)
        for turn in back.turns
    ]
    told += [
        (run.at_ms, "developer", f"Earlier in this call the {run.name} tool answered: {run.answer}")
        for run in back.tool_runs
    ]
    told.sort(key=lambda each: each[0])
    return [cast("LLMContextMessage", {"role": role, "content": text}) for _, role, text in told]


def early_stop(loop: LoopTuning) -> EagerUserTurnStopStrategy:
    """Pipecat's own end of a turn, which also lets out an answer asked for early.

    `timeout` is not a parameter of this class but of its base, `ExternalUserTurnStopStrategy`
    (`pipecat/turns/user_stop/external_user_turn_stop_strategy.py:53-58` in 1.18.0). A release
    that moved it would have `BaseObject` swallow it without a word, and the turn would wait
    Pipecat's 0.5 s instead; the test of this function says so first."""
    return EagerUserTurnStopStrategy(
        timeout=_PIECES_S, speculation_timeout=loop.speculation_timeout_ms / 1000
    )


class Call:
    """A connected call with its session, run once."""

    def __init__(
        self,
        websocket: WebSocket,
        stream: CarrierStream,
        session: VoiceSession,
        cfg: WorkerSettings,
        api: ApiClient,
        arrival: Arrival | None = None,
    ) -> None:
        self._websocket = websocket
        self._arrival = arrival
        self._stream = stream
        self._session = session
        self._cfg = cfg
        self._api = api
        self._context = LLMContext()
        for message in _earlier(session.came_back) if session.came_back else ():
            self._context.add_message(message)
        self.ledger = CallLedger(self._context)
        self._recorder = start_recording() if session.recording_url is not None else None
        self.conductor = Conductor(
            session,
            self.ledger,
            say_over_http=lambda text: last_words(cfg, session, text),
            hang_up=self._hang_up,
            leaving=lambda: api.leaving(session.engine_call_id, session.part),
        )
        self._could_look_up = any(looks_something_up(tool.name) for tool in session.tools)
        self._watch = SpeechWatch(
            session.speech,
            language=session.speaking.language,
            given=session.system_prompt,
            can_search=self._could_look_up,
        )
        self._watch.catch_up(self.ledger.conversation())
        self._guard: SpokenGuard | None = None
        self._worker: PipelineWorker | None = None
        self._keypad: Keypad | None = None
        self._gauges: Gauges | None = None
        self._stalled_at = float("-inf")
        self._late = LateAudio()
        self._prompt = ""
        self._checked_for_a_machine = False
        self._ended_at: datetime | None = None

    @property
    def engine_call_id(self) -> str:
        return self._session.engine_call_id

    async def leave(self) -> None:
        """This process must stop: leave the caller to the next one, or say goodbye to one the phone
        company cannot connect again."""
        if self._session.comes_back:
            await self.conductor.leave_to_the_next(
                lambda: self._api.so_far(self._account(self.ledger.turns(), recorded=False))
            )
        else:
            await self.conductor.finish("shut_down", "trouble")

    async def _hang_up(self) -> None:
        """End the pipeline, which closes the carrier's stream, which ends the call."""
        if self._worker is not None:
            await self._worker.cancel(reason="call over")

    async def run(self) -> None:
        """Talk until the line closes. Returns whatever happened; never raises."""
        tasks: list[asyncio.Task[None]] = []
        tools = CallTools(self._session, self._api, self.conductor)
        try:
            self._worker = self._build(tools)
            runner = WorkerRunner(handle_sigint=False, check_dangling_tasks=False)
            await runner.add_workers(self._worker)
            tasks = [
                asyncio.create_task(self.conductor.run(), name="call-clock"),
                asyncio.create_task(self._keep_so_far(), name="call-so-far"),
            ]
            await runner.run()
        except Exception as exc:
            logger.opt(exception=exc).error("call_failed")
            self.conductor.broke = self.conductor.broke or type(exc).__name__[:80]
            self.conductor.end_reason = self.conductor.end_reason or "provider_failed"
        finally:
            for task in tasks:
                task.cancel()
            tools.stop()
            self.ledger.close()
            # Uploading the audio is not part of the call.
            self._ended_at = datetime.now(UTC)
            # The pipeline closes the carrier's stream when it stops. One that was never built,
            # or never set up, has not, and the caller would wait on a silent line through the
            # upload and the report, which may be retried for minutes.
            if self._websocket.application_state is not WebSocketState.DISCONNECTED:
                await self._say_if_it_never_began()
                await _close(self._websocket)

    async def _say_if_it_never_began(self) -> None:
        """Before the stream closes: the next one would fail alike."""
        if self.conductor.broke and not self.conductor.began:
            await self._api.cannot_begin(self._session.engine_call_id, self._session.part)

    def _build(self, tools: CallTools) -> PipelineWorker:
        session, cfg, ledger, conductor = self._session, self._cfg, self.ledger, self.conductor
        manners, language = session.manners, session.speaking.language
        turn_taking = session.turn_taking
        words = CallerWords(turn_taking)

        transport = FastAPIWebsocketTransport(
            websocket=self._websocket,
            params=FastAPIWebsocketParams(
                audio_in_enabled=True,
                audio_out_enabled=True,
                audio_in_sample_rate=SAMPLE_RATE,
                audio_out_sample_rate=SAMPLE_RATE,
                audio_out_10ms_chunks=self._stream.out_steps,
                audio_out_end_silence_secs=0,
                audio_out_mixer=Ambience(manners.background_sound, manners.background_volume_pct)
                if manners.background_sound is not None
                else None,
                serializer=framing(self._stream, conductor.caller_gone, self._late),
                # A carrier sends no Origin, and what may connect is decided by the claim.
                allowed_origins=[],
            ),
        )
        hearing = build_hearing(
            cfg,
            session.hearing,
            session.keys.sarvam.get_secret_value(),
            ledger,
            [session.speaking.language, *session.speaking.other_languages],
        )
        model = build_thinking(cfg, session, ledger)
        voice = build_voice(cfg, session, ledger)
        stand_in = stand_in_behind(cfg, session, ledger, voice)
        speaking: Any = stand_in if stand_in is not None else voice
        self._prompt = model.held_prompt()
        self._context.set_tools(tools.schema())
        tools.register(model)
        self._keypad = keypad = Keypad(
            wait_ms=turn_taking.keypad_wait_ms, may_cut=lambda: not conductor.opening_unheard
        )
        machine = self._machine_check(model)
        self._checked_for_a_machine = machine is not None

        ear = Ear(
            ledger=ledger,
            conductor=conductor,
            recorder=self._recorder,
            silence_ms=session.hearing.silence_ms,
            interrupt_words=manners.interrupt_words,
            words=words,
            early_answers=turn_taking.early_answers,
            ask_after_quiet_ms=turn_taking.ask_after_quiet_ms,
            noise_wait_ms=turn_taking.noise_wait_ms,
        )
        turns = LLMContextAggregatorPair(
            self._context,
            user_params=LLMUserAggregatorParams(
                # Sarvam's own detector decides who is speaking. A local one is not tuned for
                # Indian lines and holds turns open on noise (production guide, section 4).
                user_turn_strategies=UserTurnStrategies(
                    # Words and never a sound: a cough or a horn that stopped the agent would
                    # leave it silent, with nothing said to answer. `Ear` lets by only the words
                    # that may take the turn.
                    start=[TranscriptionUserTurnStartStrategy()],
                    # Both have to agree. Pipecat's own also asks the model early, when `Ear`
                    # says the words so far.
                    stop=[
                        early_stop(session.loop),
                        FinishedTurn(
                            words,
                            unfinished_wait_ms=turn_taking.unfinished_wait_ms,
                            agent_said=ledger.last_line,
                            check=model.caller_finished if turn_taking.mode == "check" else None,
                        ),
                    ],
                ),
                user_turn_stop_timeout=_WORDLESS_TURN_S,
            ),
        )
        before_model = Turns(ledger=ledger, conductor=conductor, ear=ear, watch=self._watch)
        self._guard = guard = SpokenGuard(
            ledger=ledger,
            leak=LeakCheck(
                session.system_prompt, session.first_words, tools.names, conductor.wording.line
            ),
            language=language,
            wording=conductor.wording,
            watch=self._watch,
            note_sent=before_model.note_sent,
            ask_again=lambda note: model.answer_again(self._context, note),
            second_answer=conductor.second_answer,
            cannot_share=lambda: conductor.line("cannot_share"),
            on_start=conductor.reply_started,
            on_speech=conductor.reply_speaks,
            on_end=conductor.reply_ended,
            closing=lambda: conductor.closing,
        )
        voices = [voice] if stand_in is None else list(stand_in.services)
        self._gauges = Gauges(
            {
                hearing.name: "hearing",
                model.name: "thinking",
                **{each.name: "speaking" for each in voices},
                # Counted under this name by whichever service speaks for it.
                STAND_IN_VOICE: "speaking",
            }
        )
        loop = session.loop
        worker = PipelineWorker(
            Pipeline(
                [
                    transport.input(),
                    hearing,
                    keypad,
                    *(machine.listening if machine is not None else ()),
                    ear,
                    turns.user(),
                    before_model,
                    model,
                    guard,
                    speaking,
                    *((machine.gate,) if machine is not None else ()),
                    transport.output(),
                    Mouth(ledger=ledger, conductor=conductor, recorder=self._recorder),
                    turns.assistant(),
                ]
            ),
            params=PipelineParams(
                audio_in_sample_rate=SAMPLE_RATE,
                audio_out_sample_rate=SAMPLE_RATE,
                enable_metrics=True,
                enable_usage_metrics=True,
                enable_heartbeats=loop.heartbeat_seconds > 0,
                heartbeats_monitor_secs=float(loop.heartbeat_seconds or 10),
            ),
            observers=[self._gauges],
            # The conductor ends a quiet call by the client's rules first; this is Pipecat's
            # backstop for one where nothing at all is said either way
            # (`pipeline/pipeline-idle-detection.md`).
            idle_timeout_secs=loop.idle_seconds or None,
            # The conductor closes it, which tells our API first: a stream that closes without that
            # is taken for a broken line, and the caller is connected again.
            cancel_on_idle_timeout=False,
            enable_rtvi=False,
            enable_turn_tracking=False,
            check_dangling_tasks=False,
            setup_timeout_secs=_SETUP_S,
            cancel_timeout_secs=_TEARDOWN_S,
        )
        conductor.connect(
            voice=speaking,
            model=model,
            speaker=transport.output(),
            player=machine.gate if machine is not None else None,
        )
        failing: list[tuple[ProviderPart, Any]] = [("hearing", hearing), ("thinking", model)]
        failing += [("speaking", each) for each in voices]
        self._listen(worker, transport, failing, speaking)
        return worker

    def _machine_check(self, model: Any) -> MachineCheck | None:
        """On a call we placed whose agent hangs up on a mailbox, unless the console turned the
        hold off. Only on the part where the line is first answered: a later one goes on with a
        person already talking to the agent, whatever an API deployed apart asks for."""
        session, conductor = self._session, self.conductor
        manners = session.manners
        if not (
            session.direction == "outbound"
            and session.part == 0
            and session.came_back is None
            and manners.leave_on_voicemail
            and manners.voicemail_hold_opening
        ):
            return None
        machine = MachineCheck(
            model,
            manners,
            on_person=conductor.person_answered,
            on_machine=conductor.machine_answered,
            on_greeting_over=conductor.greeting_over,
        )
        conductor.check_for_machine(machine.nothing_said, every_s=machine.nudge_every_s)
        return machine

    def _listen(
        self,
        worker: PipelineWorker,
        transport: FastAPIWebsocketTransport,
        providers: list[tuple[ProviderPart, Any]],
        speaking: Any,
    ) -> None:
        conductor = self.conductor

        @worker.event_handler("on_pipeline_started")
        async def started(_worker: Any, _frame: Any) -> None:
            conductor.ready()

        @worker.event_handler("on_setup_timeout")
        async def stuck(_worker: Any) -> None:
            conductor.end_reason = conductor.end_reason or "provider_failed"
            conductor.broke = conductor.broke or "setup_timeout"

        @worker.event_handler("on_idle_timeout")
        async def idle(_worker: Any) -> None:
            logger.warning("call_idle")
            await conductor.finish("silence")

        @worker.event_handler("on_heartbeat_timeout")
        async def stalled(_worker: Any) -> None:
            # Pipecat raises it every few seconds for as long as the stall lasts.
            now = asyncio.get_running_loop().time()
            if now - self._stalled_at >= _STALL_EVERY_S:
                self._stalled_at = now
                logger.warning("call_stalled")

        @transport.event_handler("on_client_disconnected")
        async def gone(_transport: Any, _socket: Any) -> None:
            await conductor.caller_gone()

        for part, provider in providers:

            def failed(_service: Any, error: Any, part: ProviderPart = part) -> None:
                # A voice with a stand-in behind it can still speak when this one cannot.
                usable = speaking.is_usable if part == "speaking" else None
                conductor.provider_failed(part, error, usable=usable)

            provider.add_event_handler("on_error", failed)

    async def _keep_so_far(self) -> None:
        """Have our API hold what has been said, so a process that dies does not take it along: the
        caller is connected to another, which goes on from there. Kept when a turn ends or a tool
        answers, and every `_SO_FAR_EVERY_S` while anything else changes; never closer together
        than `so_far_gap_s`, so a quick exchange is kept as one."""
        progressed, clock = self.ledger.progressed, asyncio.get_running_loop()
        gap = so_far_gap_s(self._cfg.max_calls)
        kept: tuple[int, int] | None = None
        last = float("-inf")
        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(progressed.wait(), _SO_FAR_EVERY_S)
            await asyncio.sleep(max(0.0, last + gap - clock.time()))
            progressed.clear()
            try:
                turns = self.ledger.turns()
                said = (sum(len(turn.text) for turn in turns), len(self.ledger.tool_runs))
                if said == kept:
                    continue
                last = clock.time()
                if not await self._api.so_far(self._account(turns, recorded=False)):
                    return
                kept = said
            except Exception as exc:
                logger.opt(exception=exc).warning("so_far_failed")

    async def report(self) -> CallReport:
        """Upload the audio and write the call's one report."""
        recorded = False
        if self._recorder is not None and self._session.recording_url is not None:
            try:
                audio = await self._recorder.finish()
                async with asyncio.timeout(RECORDING_PATIENCE_S):
                    if audio is not None and self._session.came_back is not None:
                        audio = await self._with_the_audio_so_far(self._session.came_back, audio)
                    if audio is not None:
                        address = self._session.recording_url.get_secret_value()
                        recorded = await self._api.put_recording(address, audio)
            except Exception as exc:
                logger.opt(exception=exc).error("recording_lost")
            finally:
                await asyncio.to_thread(self._recorder.discard)
        # Without a reason only when the task running the call was cancelled from outside, which is
        # how Pipecat Cloud stops a session.
        return self._account(self.ledger.turns(), recorded=recorded, if_none="shut_down")

    def _account(
        self,
        turns: list[ReportedTurn],
        *,
        recorded: bool,
        if_none: EndReason = "caller_hung_up",
    ) -> CallReport:
        return CallReport(
            engine_call_id=self._session.engine_call_id,
            carrier_call_id=self._stream.call_id,
            end_reason=self.conductor.end_reason or if_none,
            answered_at=self.ledger.answered_at,
            ended_at=self._ended_at or datetime.now(UTC),
            prompt_sha256=hashlib.sha256(self._prompt.encode("utf-8")).hexdigest(),
            turns=turns,
            tool_runs=self.ledger.tool_runs[:200],
            timings=self.ledger.timings[:2000],
            spend=self.ledger.spend,
            first_word=self._first_word(),
            interruptions=self.ledger.interruptions,
            failed_provider=self.conductor.failed,
            recorded=recorded,
            cut_off=self.conductor.cut_off,
            part=self._session.part,
            failure_category=self.conductor.failure_category,
            service_timings=self._gauges.timings() if self._gauges is not None else [],
            service_spend=self._gauges.spend() if self._gauges is not None else None,
            side_spend=self.ledger.side_spend,
            answered_by=self.conductor.answered_by,
            keypad_entries=self._keypad.pressed if self._keypad is not None else 0,
            stand_in_why=self.ledger.stand_in_why,
            broke=self.conductor.broke,
            agent_spoke=self.conductor.said(turns),
            could_look_up=self._could_look_up,
            speech_stops=self._watch.stops(),
            fillers=self.ledger.fillers(),
            stale_audio_ms=self._late.left_out_ms,
            second_requests=self.ledger.second_requests,
            second_requests_won=self.ledger.second_requests_won,
            second_model=self._session.thinking.second_model or "",
            second_answers_asked=self._guard.asked_again if self._guard is not None else 0,
            second_answers_said=self._guard.said_again if self._guard is not None else 0,
        )

    def _first_word(self) -> FirstWord | None:
        """None on a later part of the call, which the caller did not begin by waiting for."""
        session = self._session
        if self._arrival is None or session.part or session.came_back is not None:
            return None
        return self._arrival.first_word(
            ready=self.conductor.ready_at,
            sounded=self.ledger.first_sounded_at(),
            held=session.manners.wait_to_open_ms is not None or self._checked_for_a_machine,
            made_ahead=self.conductor.opening_made_ahead,
        )

    async def _with_the_audio_so_far(self, back: CameBack, audio: Path) -> Path | None:
        """The whole call as one file. None when the audio so far cannot be read: what is in the
        store is then left as it is, rather than replaced by the end of the call alone."""
        assert self._recorder is not None
        before = audio.with_name("so-far.wav")
        found: bool | None = False
        if back.recording_so_far is not None:
            address = back.recording_so_far.get_secret_value()
            found = await self._api.recording_so_far(address, before)
        if found is None:
            return None
        return await asyncio.to_thread(joined, before if found else None, audio, back.began_ms)


async def talk(
    websocket: WebSocket,
    body: Any,
    cfg: WorkerSettings,
    api: ApiClient,
    *,
    on_arrived: Callable[[], bool] = lambda: True,
    on_connected: Callable[[Call], None] = lambda call: None,
    sees_the_carrier: bool = False,
) -> Call | None:
    """Answer one accepted carrier socket and stay until the line closes. None when there was
    no call to take; otherwise the caller of this owes it a `settle`.

    `on_arrived` is asked for a place once a carrier has said which call this is, and before our API
    is: calls that ring together must not all find the last place free. `sees_the_carrier`: the
    socket is the carrier's own, with its headers, so its signature goes to our API to be checked.
    """
    arrival = Arrival()
    try:
        stream = await shake_hands(websocket)
        signed = carrier_signature(websocket) if sees_the_carrier else None
        request = open_request(stream, body, websocket.query_params, signed=signed)
    except NotACallError:
        logger.warning("not_a_call")
        await _close(websocket)
        return None
    log = logger.bind(carrier=stream.carrier, carrier_call_id=stream.call_id)
    if not on_arrived():
        log.warning("call_refused_full")
        await _close(websocket)
        return None
    arrival.asked = time.monotonic()
    try:
        session = await api.open(request)
    except (ApiUnavailableError, ValueError) as exc:
        log.bind(error=type(exc).__name__).error("call_not_opened")
        await _close(websocket)
        return None
    arrival.opened = time.monotonic()
    if isinstance(session, RefusedSession):
        log.bind(reason=session.reason).info("call_refused")
        await _close(websocket)
        return None
    # Off the loop's own thread: a list that changed has patterns to build, and other calls talk.
    await asyncio.to_thread(use_lists_of, session)
    call = Call(websocket, stream, session, cfg, api, arrival)
    with logger.contextualize(engine_call_id=session.engine_call_id):
        log.info("call_started")
        on_connected(call)
        await call.run()
    return call


async def settle(call: Call, api: ApiClient) -> None:
    """Upload the call's audio and deliver its one report."""
    with logger.contextualize(engine_call_id=call.engine_call_id):
        report = await call.report()
        logger.bind(
            reason=report.end_reason,
            seconds=round((report.ended_at - report.answered_at).total_seconds()),
            turns=len(report.turns),
            failed=report.failed_provider,
            recorded=report.recorded,
        ).info("call_ended")
        if not await api.report(report):
            # The API settles the call from the carrier's own facts after a grace period.
            logger.error("report_lost")


async def _close(websocket: WebSocket) -> None:
    try:
        await websocket.close()
    except (RuntimeError, WebSocketDisconnect):
        # Closed by us already, or by the carrier while we were closing it.
        logger.debug("socket_already_closed")


__all__ = ["Call", "settle", "talk"]
