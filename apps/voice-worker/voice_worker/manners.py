"""How the agent behaves on the line: when it opens, waits, asks, recovers and hangs up.

ONE CLOCK, NOT TWENTY TIMERS. Every rule here is "this long since that", so the moments are
kept as plain times and one loop asks all the questions ten times a second. Timers that each
rule started and cancelled for itself left a call silent whenever two of them disagreed about
whose turn it was.

THE CALLER NEVER HEARS NOTHING. Whatever fails, one of three things happens inside a few
seconds: the work is tried again, the agent says a short line, or the agent says it cannot go
on and the line closes with the reason on the report.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from typing import Any, Final, Literal, Protocol

from loguru import logger
from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    LLMContextFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
)
from whyb_shared.opening_notices import says_recorded
from whyb_shared.voice_session import EndReason, ReportedTurn, VoiceSession

from voice_worker.ledger import CallLedger, Kind
from voice_worker.letters import in_the_letters_of, language_of
from voice_worker.lines import LineKey, line_for
from voice_worker.opening import made_ahead
from voice_worker.providers import LastWords, Line
from voice_worker.settings import SAMPLE_RATE
from voice_worker.wording import wording_of

ProviderPart = Literal["hearing", "thinking", "speaking"]

TICK_S: Final = 0.1
#: A reply this late has been lost somewhere no provider reported. Above the model's own two
#: tries (`providers.FIRST_WORDS_S`), so it is only ever the backstop.
REPLY_LOST_S: Final = 12.0
#: Speech sent to the voice with no sound by now, and no error either.
SPEECH_LOST_S: Final = 7.0
REPLY_WRITTEN_S: Final = 1.0
#: Both carriers stream the caller without a pause, silence included, so this long with
#: nothing means the line is gone and the socket has not noticed.
STREAM_LOST_S: Final = 20.0
#: The carrier still holds a moment of sound when our last piece has been sent.
LAST_SOUND_S: Final = 0.5
#: A sound the hearing calls speech and has made no word of for this long is not somebody
#: talking, and does not hold back a line of the agent's.
WORDLESS_SOUND_S: Final = 3.0
#: A last line that has not been said by now will not be.
LAST_LINE_S: Final = 15.0
#: How long before the limit the last line begins.
TIME_UP_S: Final = 6.0
#: After our API agreed to a hand-over, how long the carrier has to take the call.
HAND_OVER_S: Final = 35.0
#: How long a call whose stream has closed waits for that agreement: both tries of the request.
PUT_THROUGH_ANSWER_S: Final = 30.0
#: The longest a stopping process lets the agent finish what it is saying.
LEAVE_WITHIN_S: Final = 8.0
#: Replies lost one after another before the call is given up.
_REPLIES_LOST: Final = 2
_SPEECH_LOST: Final = 2

#: The quiet before the agent says what came of something that finished late.
LATE_QUIET_S: Final = 0.6

_REASK_NOTE: Final = (
    "The person has not answered your last question and the line is quiet. Ask it once more in "
    "one short sentence, in other and simpler words. Say nothing else."
)

_VOICEMAIL_NOTE: Final = (
    "This call reached a voicemail and its greeting has ended, so you are being recorded. Your "
    "opening has just been said. Add one or two short sentences: why you called and how they can "
    "reach you. Then say goodbye. Ask nothing."
)

_WRAP_UP_NOTE: Final = (
    "The call must end within {seconds} seconds. Finish what you are doing, tell the person the "
    "next step in one short sentence, and say goodbye."
)


_LATE_NOTE: Final = (
    "The line is quiet, and what you were doing for the person is finished (above). If they do not "
    "know yet what came of it, tell them in one short sentence. If they do, go on from where you "
    "were. Say nothing else."
)


class _Queue(Protocol):
    async def queue_frame(self, frame: Frame) -> None: ...


class _Model(_Queue, Protocol):
    #: When it was last asked to speak, on the clock of `Conductor`.
    asked_at: float

    @property
    def asked_twice(self) -> bool:
        """Its last answer was asked for twice already."""


def _asks(line: str) -> bool:
    """`line` leaves the caller with a question. An opening may say after its question that the call
    is recorded, which answers nothing and asks nothing."""
    sentences = [s for s in re.split(r"(?<=[.?!।])\s+", line.strip()) if s]
    return any(s.endswith("?") for s in sentences[-1:]) or (
        len(sentences) > 1 and sentences[-2].endswith("?") and says_recorded(sentences[-1])
    )


def _as_speech(key: str, sound: bytes) -> tuple[Frame, ...]:
    """`sound` as the frames a voice would have sent."""
    return (
        TTSStartedFrame(context_id=key),
        TTSAudioRawFrame(sound, SAMPLE_RATE, 1, context_id=key),
        TTSStoppedFrame(context_id=key),
    )


class Conductor:
    """The state of one conversation and the decisions made on it.

    The pipeline's stages (`stages.py`) and the tools (`tools.py`) tell it what happened; it
    speaks through the voice, asks the model again, and closes the line. It holds no lock:
    everything runs on the event loop's thread.
    """

    def __init__(
        self,
        session: VoiceSession,
        ledger: CallLedger,
        *,
        say_over_http: Callable[[str], Awaitable[LastWords | None]],
        hang_up: Callable[[], Awaitable[None]],
        leaving: Callable[[], Coroutine[Any, Any, None]],
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = session
        self._manners = session.manners
        self.wording = wording_of(session)
        self._ledger = ledger
        self._say_over_http = say_over_http
        self._hang_up = hang_up
        self._say_leaving = leaving
        self._leaving: asyncio.Task[None] | None = None
        self._now = now
        self._voice: _Queue | None = None
        self._model: _Model | None = None
        self._speaker: _Queue | None = None
        self._player: _Queue | None = None
        #: The opening was played from the sound that came with the session.
        self.opening_made_ahead = False

        self.end_reason: EndReason | None = None
        self.failed: ProviderPart | Literal[""] = ""
        #: What of our own broke: an exception's class, or `setup_timeout` (`CallReport.broke`).
        self.broke = ""
        #: Why each part first failed, as Pipecat classes it.
        self._why: dict[ProviderPart, str] = {}
        #: Whether a mailbox check is under way on this call, and what it found.
        self._machine: Literal["", "checking", "person", "machine"] = ""
        self._nothing_said: Callable[[], Awaitable[None]] | None = None
        self._machine_nudge_every = 0.0
        self._machine_nudged_at = float("-inf")

        began = now()
        self._answered = began
        self._ready: float | None = None
        self._opened = False
        self._opening_heard = False

        self._streamed_at = began
        self._caller_speaking = False
        #: When they last began to speak or were heard to say a word.
        self._caller_heard_at = began
        self._agent_speaking = False
        self._agent_stopped_at = began
        self._last_sound = began
        #: Since when the caller has had the floor and said nothing.
        self._silent_from = began
        self._nudges = 0
        self._nudging = False
        self._nudged_at: float | None = None
        #: The agent asked its unanswered question again, until the caller next speaks.
        self._reasked = False

        #: Goes up with every turn and every cut, so a reply to a turn that is over is known.
        self._turn = 0
        self._awaiting: float | None = None
        #: Since when the caller has had no word of an answer, however many steps it takes: a tool
        #: that starts and one that ends begin `_awaiting` again and not this.
        self._waited_from: float | None = None
        #: Their last sound, and whether this turn's answer is being looked up.
        self._stopped_at = began
        self._looking_up = False
        #: Something was done for the caller after they had spoken over it, and when.
        self._late_at: float | None = None
        self._asked_again = False
        self._filler_at: float | None = None
        self._last_filler = ""
        #: Since when the caller has waited for the model's second answer, and whether a line
        #: covered it: no other is said in that turn.
        self._second_from: float | None = None
        self._second_filled = False
        self._owed = True
        #: The agent has answered this turn, if only to say it will look.
        self._spoke = False
        self._fillers = 0
        self._replies_lost = 0
        self._speech_lost = 0
        self._speech_sent_at = began
        self._tools = 0
        self._tasks: set[asyncio.Task[None]] = set()
        self._written = asyncio.Event()
        self._written.set()

        self._goodbye = False
        #: The model was asked for the goodbye it hung up without, this turn.
        self._goodbye_asked = False
        self._warned = False
        self._handing_over: float | None = None
        self._put_through = False
        self._asked_over = asyncio.Event()
        self._asked_over.set()
        self._closing_at: float | None = None
        self._last_line: str | None = None
        self._last_line_over_http = False
        self._hung_up = False

    def connect(
        self, *, voice: _Queue, model: _Model, speaker: _Queue, player: _Queue | None = None
    ) -> None:
        """The stages it speaks through. `speaker` is the carrier's end of the pipeline, for
        sound the voice did not make; `player` the same for the opening, which on a call being
        checked for a mailbox goes through the gate that holds the voice."""
        self._voice, self._model, self._speaker = voice, model, speaker
        self._player = player or speaker

    # -- what the stages report --------------------------------------------------

    def ready(self) -> None:
        """The pipeline runs, though a provider's socket may still be opening."""
        self._ready = self._silent_from = self._last_sound = self._now()
        if self._wait_to_open() is None:
            # Not at the clock's next stroke, which is up to a tenth of a second of silence.
            self._spawn(self._open())

    def _wait_to_open(self) -> int | None:
        """How long the opening is held for the person to speak first; None when it is not.
        Whoever came back from a transfer is waiting to hear what became of it."""
        return None if self._session.came_back else self._manners.wait_to_open_ms

    @property
    def ready_at(self) -> float | None:
        return self._ready

    @property
    def waiting_to_open(self) -> bool:
        return not self._opened

    @property
    def opening_unheard(self) -> bool:
        """The opening has not begun to sound. What is said until then cannot cut it off: the
        "hello?" of somebody picking up would otherwise be answered in its place, and the
        notices an opening carries would never be said."""
        return not self._opening_heard

    @property
    def agent_speaking(self) -> bool:
        return self._agent_speaking

    @property
    def reply_coming(self) -> bool:
        """The caller is owed an answer that has not begun to sound. A question being put again is
        not one: what they say meanwhile answers it."""
        return self._awaiting is not None and self._owed

    def person_spoke_first(self) -> None:
        """Whoever picked up has said something, which the opening was waiting for."""
        if not self._opened and self._ready is not None:
            self._spawn(self._open())

    def streamed(self) -> None:
        """A piece of the caller's audio arrived, whatever is in it."""
        self._streamed_at = self._now()

    def caller_started(self) -> None:
        self._caller_speaking = True
        self._last_sound = self._caller_heard_at = self._now()

    def caller_heard(self) -> None:
        """A word more of what the caller is saying."""
        self._caller_heard_at = self._now()

    def _caller_talks(self, now: float) -> bool:
        return self._caller_speaking and now - self._caller_heard_at < WORDLESS_SOUND_S

    def caller_stopped(self) -> None:
        self._caller_speaking = False
        self._last_sound = self._now()

    def caller_said(self) -> None:
        self._silent_from = self._last_sound = self._now()
        self._nudges = 0
        self._reasked = self._nudging = False

    def agent_started(self) -> None:
        self._agent_speaking = True
        self._opening_heard = True
        self._speech_lost = 0

    def agent_stopped(self) -> None:
        self._agent_speaking = False
        self._agent_stopped_at = self._last_sound = self._now()
        if self._nudging:
            self._nudging, self._nudged_at = False, self._last_sound
        else:
            self._silent_from = self._last_sound

    @property
    def closing(self) -> bool:
        """The last line has been asked for. A reply the model writes after it, such as one a
        tool's late answer started, is not said: the caller has been told the call is over."""
        return self._closing_at is not None

    def takes_turns(self) -> bool:
        """Whether what the caller says is answered: not while the line is closing or the call
        is being put through, nor by a mailbox."""
        return self._closing_at is None and self._handing_over is None and not self.on_a_machine

    @property
    def on_a_machine(self) -> bool:
        return self._machine == "machine"

    def turn_began(self, caller_stopped_ms: int) -> None:
        self._turn += 1
        self._awaiting = self._waited_from = self._now()
        self._stopped_at = self._awaiting - max(0, self._ledger.now_ms() - caller_stopped_ms) / 1000
        self._asked_again = self._goodbye = self._goodbye_asked = self._spoke = False
        self._looking_up = False
        self._filler_at, self._owed = None, True
        self._second_from, self._second_filled = None, False
        self._ledger.turn_began(caller_stopped_ms)

    def cut(self) -> None:
        """The caller took the turn from the agent, or from a reply still being made."""
        self._turn += 1
        self._awaiting = self._waited_from = self._second_from = None

    def second_answer(self, waited_for: bool) -> None:
        """Nothing of the model's answer could be said and it was asked again, or that is over."""
        self._second_from = self._now() if waited_for else None

    def reply_started(self) -> int:
        self._written.clear()
        return self._turn

    def reply_speaks(self, reply: int) -> None:
        self._speech_sent_at = self._now()
        if reply == self._turn:
            self._awaiting, self._waited_from, self._spoke = None, None, True

    async def reply_written(self) -> None:
        """Until the reply that called a tool has been written to its end. A tool starts while
        the last sentence of the same reply is still on its way to the voice."""
        with suppress(TimeoutError):
            await asyncio.wait_for(self._written.wait(), REPLY_WRITTEN_S)

    async def reply_ended(self, reply: int, spoke: bool, called: bool) -> None:
        self._written.set()
        if reply != self._turn or self._closing_at is not None:
            return
        if spoke:
            self._replies_lost = 0
        elif called:
            # The answer comes after the tool's, so the wait starts again.
            self._awaiting, self._spoke = self._now(), False
        else:
            await self._reply_lost()

    def provider_failed(
        self, part: ProviderPart, error: ErrorFrame, *, usable: bool | None = None
    ) -> None:
        """A provider's error, from the service that met it. Handled in a task of its own,
        because the service reports from inside the work that failed. `usable` is whether the part
        can still work, when that is not the failing service's alone to say: a voice with a
        stand-in behind it can."""
        if usable is None:
            usable = self._can_speak_itself(error)
        kind = type(error.exception).__name__ if error.exception else ""
        category = error.category.value if error.category is not None else ""
        self._why.setdefault(part, category)
        logger.bind(part=part, usable=usable, error=kind, category=category).warning(
            "provider_failed"
        )
        if part == "speaking" and usable and not self._can_speak_itself(error):
            # The stand-in speaks from here on and the caller hears no failure, so this is all
            # that says the agent's own voice is gone.
            self._ledger.stand_in_why = self._ledger.stand_in_why or category or "unknown"
        self._spawn(self._after_failure(part, usable))

    @staticmethod
    def _can_speak_itself(error: ErrorFrame) -> bool:
        return bool(error.processor is None or error.processor.is_usable)

    @property
    def began(self) -> bool:
        """The pipeline ran: there has been a call to go on with."""
        return self._ready is not None

    def said(self, turns: Sequence[ReportedTurn]) -> bool:
        """Was the agent heard in `turns`? Not when all there was of it is our own last line."""
        last = self._last_line or ""
        return any(turn.speaker == "agent" and not last.startswith(turn.text) for turn in turns)

    @property
    def failure_category(self) -> str:
        """Why the part the call failed on failed; empty when none did or nobody could say."""
        return self._why.get(self.failed, "") if self.failed else ""

    def _spawn(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        # Held until it is done: the event loop keeps only a weak reference to a task.
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _after_failure(self, part: ProviderPart, usable: bool) -> None:
        if part == "speaking":
            await self._voice_failed(usable)
        elif not usable:
            self.failed = self.failed or part
            await self.finish("provider_failed", "trouble")
        # A model request that failed ends its reply with nothing said (`reply_ended`), and a
        # hearing socket that dropped is being reopened by its own service.

    # -- a person or a mailbox --------------------------------------------------

    def check_for_machine(
        self, nothing_said: Callable[[], Awaitable[None]], *, every_s: float
    ) -> None:
        """The other side is being checked for a mailbox, and everything the agent says is held
        until it is known (`machine.MachineCheck`). While nobody talks the check is told so,
        at most once every `every_s`, so a person who picked up and waits in silence gets a
        verdict too."""
        self._machine, self._nothing_said = "checking", nothing_said
        self._machine_nudge_every = every_s

    @property
    def answered_by(self) -> Literal["person", "machine", ""]:
        machine = self._machine
        return machine if machine == "person" or machine == "machine" else ""

    async def person_answered(self) -> None:
        logger.info("person_answered")
        self._machine = "person"

    def machine_answered(self) -> None:
        """A mailbox: what the agent was going to say has been dropped unheard. The line closes
        now, or after the greeting when a message is left."""
        logger.info("machine_answered")
        self._machine = "machine"
        self.end_reason = self.end_reason or "voicemail"
        if not self._manners.voicemail_message:
            self._spawn(self.finish("voicemail"))

    async def greeting_over(self) -> None:
        """The mailbox's greeting has been quiet long enough for a message to be recorded."""
        if self._machine != "machine" or not self._manners.voicemail_message:
            return
        if self._closing_at is not None:
            return
        # The opening carries the AI and recording notices in the agent's own words, checked when
        # it was saved (hard rule 5), so the message begins with it rather than with new words.
        first = self._session.first_words.strip()
        if first:
            await self.say(first, interruptible=False, as_written=True)
        self.note(_VOICEMAIL_NOTE)
        self._goodbye = True
        await self.ask_model(owed=False)

    async def _tick_machine(self, now: float) -> None:
        if self._nothing_said is None or self._caller_talks(now):
            return
        if now - self._machine_nudged_at >= self._machine_nudge_every:
            self._machine_nudged_at = now
            await self._nothing_said()

    # -- what the tools ask for --------------------------------------------------

    def tool_started(self) -> None:
        """The caller is owed what it finds, also when the agent has said it will look: an "okay"
        to that is listening, and taken for a turn it would call the tool off."""
        self._tools += 1
        self._owed = True
        if self._awaiting is None:
            self._awaiting = self._now()
        if self._waited_from is None:
            self._waited_from = self._now()

    def looking_up(self) -> None:
        """This turn's answer comes after a tool's, which is a second pass of the model's too."""
        self._looking_up = True

    def told_late(self) -> None:
        """What a tool did reached the model after the caller had spoken over it. A reply already
        asked for knows nothing of it, so the agent says it at the first quiet moment."""
        self._late_at = self._now()

    def tool_ended(self) -> None:
        self._tools -= 1
        if self._awaiting is not None:
            self._awaiting = self._now()

    def tool_answered(self, name: str, answer: Mapping[str, Any]) -> None:
        self._ledger.tool_ran(name, answer)

    @property
    def spoke_this_turn(self) -> bool:
        return self._spoke

    @property
    def cut_off(self) -> bool:
        """The stream ended, or is ending, without this side having ended the call."""
        return self._leaving is None

    def after_goodbye_hang_up(self) -> None:
        self._goodbye = True

    def may_ask_goodbye(self) -> bool:
        """Once a turn: a model that hangs up again and says nothing would otherwise be asked for
        ever, to a caller who hears silence."""
        asked, self._goodbye_asked = self._goodbye_asked, True
        return not asked

    def note(self, text: str) -> None:
        """Tell the model something that is not the caller's words, without asking it to
        answer."""
        self._ledger.context.add_message({"role": "developer", "content": text})

    async def ask_model(self, *, owed: bool = True) -> None:
        """Have the model speak next, on the conversation as it stands. Not `owed` when the caller
        is waiting for nothing."""
        assert self._model is not None
        self._owed = owed
        self._turn += 1
        self._awaiting = self._waited_from = self._now()
        self._looking_up = False
        self._asked_again = self._spoke = False
        await self._model.queue_frame(LLMContextFrame(self._ledger.context))

    def handing_over(self, under_way: bool) -> None:
        """While a call is being put through nobody is answered but the person it goes to."""
        self._handing_over = self._now() if under_way else None
        self._awaiting = None

    @contextmanager
    def asking_to_put_through(self) -> Iterator[None]:
        """While our API is asked. The carrier may take the caller before the API has answered,
        and only the answer tells that from a caller who hung up."""
        self._asked_over.clear()
        try:
            yield
        finally:
            self._asked_over.set()

    def put_through(self) -> None:
        """Our API agreed. The carrier takes the call off this stream next."""
        self._put_through = True
        self._handing_over = self._now()

    # -- speaking --------------------------------------------------

    async def say(
        self,
        text: str,
        *,
        kind: Kind = "line",
        interruptible: bool = True,
        anchor: int | None = None,
        as_written: bool = False,
    ) -> None:
        """`as_written`: the opening, which our API made ready and whose notices nothing here may
        touch, or words made ready already."""
        assert self._voice is not None
        if not as_written:
            text = self.wording.line(text)
        self._speech_sent_at = self._now()
        if kind == "filler":
            self._filler_at = self._speech_sent_at
        line = Line(text=text, append_to_context=False, kind=kind, anchor=anchor)
        line.interruptible = interruptible
        await self._voice.queue_frame(line)

    def line(self, key: LineKey) -> str:
        """In the language the agent is speaking, which a caller may have changed."""
        return line_for(key, self._session, self._ledger.language)

    async def quiet(self, limit_s: float) -> None:
        """Until the agent has finished everything it was saying, or `limit_s` at the most."""
        for _ in range(int(limit_s / TICK_S)):
            if not self._agent_speaking and not self._ledger.speech_open():
                return
            await asyncio.sleep(TICK_S)

    async def _open(self) -> None:
        if self._opened or self._closing_at is not None:
            # A provider can refuse the call before the pipeline runs: the last line is then on its
            # way, and an opening after it would be nonsense.
            return
        self._opened = True
        self._silent_from = self._now()
        back = self._session.came_back
        first = self._session.first_words.strip()
        if first:
            # Also of a call whose line broke before it was said.
            if not await self._play_the_opening(first):
                await self.say(first, as_written=True)
            return
        self._opening_heard = True
        self.note(back.note if back else "The call has connected. Greet the person and begin.")
        await self.ask_model()

    async def _play_the_opening(self, text: str) -> bool:
        """`text` from the sound made before the call, if it came with one that can be used. To
        the ledger it is a line like any other, heard, cut and remembered by the sound played,
        but no voice is asked for it and so none is charged."""
        speaking = self._session.speaking
        language = language_of(text, speaking.language, speaking.other_languages)
        sound = made_ahead(self._session.opening, text, language)
        if sound is None or self._player is None:
            return False
        self.opening_made_ahead = True
        self._speech_sent_at = self._now()
        self._ledger.language = language
        key = "opening"
        self._ledger.sent(
            key,
            text,
            kind="line",
            anchor=self._ledger.anchor(),
            interruptible=True,
            charged=False,
        )
        self._ledger.received(key, len(sound))
        self._ledger.synthesis_done(key)
        for frame in _as_speech(key, sound):
            await self._player.queue_frame(frame)
        return True

    # -- ending --------------------------------------------------

    async def finish(self, reason: EndReason, line: LineKey | None = None) -> None:
        """Say `line`, if any, then close the line. The first reason given is the one kept."""
        if self._closing_at is not None:
            return
        self.end_reason = self.end_reason or reason
        self._closing_at = self._now()
        self._turn += 1
        self._awaiting = None
        # While the last line is said, so that the line closes as soon as it has been.
        self._leaving = self._spawn(self._say_leaving())
        if line is None:
            await self._close()
            return
        self._last_line = self.wording.line(self.line(line))
        if self.failed == "speaking":
            await self._last_words()
        else:
            await self.say(self._last_line, interruptible=False, as_written=True)

    async def leave_to_the_next(self, tell: Callable[[], Awaitable[object]]) -> None:
        """This process must stop and the caller is connected to another: close the stream between
        two sentences, without the word that would end the call. `tell` has our API hold all that
        was said first, because the report waits for the recording and the caller does not."""
        if self._put_through:
            # The carrier takes them off this stream itself.
            return
        if self._handing_over is not None:
            await self.finish("shut_down", "trouble")
            return
        await self.quiet(LEAVE_WITHIN_S)
        if self._closing_at is None:
            self.end_reason = self.end_reason or "shut_down"
            self._closing_at = self._now()
            await tell()
            await self._close()

    async def _last_words(self) -> None:
        """The last line without the voice socket."""
        if self._last_line is None or self._last_line_over_http:
            return
        self._last_line_over_http = True
        said = await self._say_over_http(self._last_line)
        if said is None or self._speaker is None:
            await self._close()
            return
        sound, key = said.sound, "last-words"
        self._ledger.sent(
            key,
            self._last_line,
            kind="line",
            anchor=self._ledger.anchor(),
            interruptible=False,
            stand_in=said.stand_in,
            side=True,
        )
        self._ledger.received(key, len(sound))
        self._ledger.synthesis_done(key)
        for frame in _as_speech(key, sound):
            frame.interruptible = False
            await self._speaker.queue_frame(frame)

    async def _close(self) -> None:
        if not self._hung_up:
            self._hung_up = True
            if self._leaving is not None:
                await asyncio.wait({self._leaving})
            await self._hang_up()

    async def caller_gone(self) -> None:
        """The carrier closed the stream: the caller hung up, or the call was put through."""
        with suppress(TimeoutError):
            await asyncio.wait_for(self._asked_over.wait(), PUT_THROUGH_ANSWER_S)
        if self.end_reason is None:
            self.end_reason = "handed_over" if self._put_through else "caller_hung_up"
        await self._close()

    # -- failures --------------------------------------------------

    async def _reply_lost(self) -> None:
        assert self._model is not None
        if not (self._asked_again or self._model.asked_twice):
            self._asked_again = True
            self._awaiting = self._now()
            await self._model.queue_frame(LLMContextFrame(self._ledger.context))
            return
        self._awaiting = None
        self._turn += 1
        self._replies_lost += 1
        self.failed = self.failed or "thinking"
        if self._replies_lost >= _REPLIES_LOST:
            await self.finish("provider_failed", "trouble")
        else:
            await self.say(self.line("say_again"))

    async def _voice_failed(self, usable: bool) -> None:
        if self._closing_at is not None:
            if self._last_line is not None:
                self.failed = self.failed or "speaking"
                await self._last_words()
            return
        unsaid = self._ledger.take_unsaid()
        if not unsaid and usable:
            return
        self._speech_lost += 1
        if usable and self._speech_lost <= _SPEECH_LOST:
            for text, kind, anchor in unsaid:
                if kind != "filler":
                    # Made ready when it was first sent.
                    await self.say(text, kind=kind, anchor=anchor, as_written=True)
            return
        self.failed = "speaking"
        await self.finish("provider_failed", "trouble")

    # -- the clock --------------------------------------------------

    async def run(self) -> None:
        """The one clock. Ends when the line is closed."""
        while not self._hung_up:
            try:
                await self.tick()
            except Exception as exc:
                # A rule that breaks must not leave the line open with nobody behind it.
                logger.opt(exception=exc).error("call_clock_failed")
                self.broke = self.broke or type(exc).__name__[:80]
                self.end_reason = self.end_reason or "provider_failed"
                await self._close()
            await asyncio.sleep(TICK_S)

    async def tick(self) -> None:
        now = self._now()
        if now - self._streamed_at >= STREAM_LOST_S:
            logger.warning("stream_lost")
            await self.caller_gone()
            return
        if self._closing_at is not None:
            await self._tick_closing(now)
            return
        limit = self._manners.max_call_seconds
        if now - self._answered >= limit - TIME_UP_S:
            await self.finish("time_limit", "time_up")
            return
        wrap_up = self._manners.wrap_up_s
        if not self._warned and limit > 2 * wrap_up and now - self._answered >= limit - wrap_up:
            self._warned = True
            self.note(_WRAP_UP_NOTE.format(seconds=wrap_up))
        if self._handing_over is not None:
            # Not while our API is asked: it may still say that nobody can take them.
            if self._asked_over.is_set() and now - self._handing_over >= HAND_OVER_S:
                await self.finish("handed_over")
            return
        if not self._opened:
            await self._tick_opening(now)
            return
        if self._machine == "checking":
            await self._tick_machine(now)
        if self._speech_lost_by(now):
            self._speech_sent_at = now
            self._ledger.give_up_unfinished()
            await self._voice_failed(usable=True)
        elif self._second_from is not None:
            await self._fill_second(now, self._second_from)
        elif self._awaiting is not None:
            await self._tick_awaiting(now)
        elif not (
            self._agent_speaking
            or self._ledger.speech_open()
            or self._caller_talks(now)
            or self._tools
        ):
            await self._tick_quiet(now)

    def _speech_lost_by(self, now: float) -> bool:
        # Held, not lost, until the mailbox check lets it through.
        return (
            self._machine != "checking"
            and not self._agent_speaking
            and self._ledger.speech_open()
            and now - max(self._speech_sent_at, self._last_sound) >= SPEECH_LOST_S
        )

    async def _tick_closing(self, now: float) -> None:
        assert self._closing_at is not None
        silent = not self._agent_speaking and not self._ledger.speech_open()
        # A sound has ended since the closing began, and it was the last line's: the line was
        # queued behind whatever was being said.
        said = silent and self._agent_stopped_at > self._closing_at
        if (said and now - self._agent_stopped_at >= LAST_SOUND_S) or (
            now - self._closing_at >= LAST_LINE_S
        ):
            await self._close()

    async def _tick_opening(self, now: float) -> None:
        if self._ready is None:
            return
        wait = self._wait_to_open()
        if wait is None or (now - self._ready >= wait / 1000 and not self._caller_talks(now)):
            await self._open()

    async def _tick_awaiting(self, now: float) -> None:
        assert self._awaiting is not None
        if not (self._agent_speaking or self._caller_talks(now)):
            await self._fill(now, self._waited_from or self._awaiting)
        if self._tools:
            return
        if self._ledger.answer_open():
            # What a tool found is asked about once the words before it have been said.
            self._awaiting = now
        elif now - self._awaiting >= REPLY_LOST_S:
            self._turn += 1
            await self._reply_lost()

    async def _fill(self, now: float, waiting_from: float) -> None:
        """A short line over a wait: the first after the client's delay, another after a longer
        one has been said and gone."""
        lines, manners = self._manners.filler_lines, self._manners
        if not lines or not self._owed or self._second_filled or self._ledger.speech_open():
            return
        since, wait_ms = max(waiting_from, self._agent_stopped_at), manners.filler_after_ms
        if self._filler_at is not None and self._filler_at >= waiting_from:
            # From when it was asked for: a voice that is reopening has not begun to say it.
            since, wait_ms = max(since, self._filler_at), manners.filler_repeat_ms
        elif self._looking_up and manners.lookup_filler_after_ms is not None:
            sooner = max(self._stopped_at, self._agent_stopped_at)
            if now - sooner >= manners.lookup_filler_after_ms / 1000:
                wait_ms = 0
        if now - since < wait_ms / 1000:
            return
        await self.say(self._next_filler(), kind="filler")

    def _next_filler(self) -> str:
        # A client's list holds every language the agent speaks.
        lines = in_the_letters_of(self._ledger.last_line(), self._manners.filler_lines)
        self._last_filler = lines[self._fillers % len(lines)]
        self._fillers += 1
        return self._last_filler

    async def _fill_second(self, now: float, waiting_from: float) -> None:
        """Cover the wait for a second answer: sooner than a slow reply is covered, once a turn, and
        never with the line said last, which twice running is heard as a machine."""
        if (
            self._agent_speaking
            or self._caller_talks(now)
            or self._ledger.speech_open()
            or not self._owed
            or self._filler_at is not None
            or not self._manners.filler_lines
            or now - waiting_from < self._session.speech.ask_again_filler_ms / 1000
        ):
            return
        self._second_filled = True
        before = self._last_filler
        if (line := self._next_filler()) != before or (line := self._next_filler()) != before:
            await self.say(line, kind="filler")

    async def _tick_quiet(self, now: float) -> None:
        if self._goodbye:
            if now - self._last_sound >= self._manners.goodbye_wait_ms / 1000:
                await self.finish("agent_finished")
            return
        if self._late_at is not None:
            assert self._model is not None
            if self._model.asked_at > self._late_at:
                # It has been asked since, with the note before it.
                self._late_at = None
            elif now - self._last_sound >= LATE_QUIET_S:
                self._late_at = None
                self.note(_LATE_NOTE)
                await self.ask_model(owed=False)
                return
        manners = self._manners
        silent = now - self._silent_from
        since_nudge = now - (self._nudged_at or 0)
        if (
            manners.end_after_silence_s is not None
            and silent >= manners.end_after_silence_s
            and (not self._nudges or since_nudge >= manners.nudge_answer_ms / 1000)
        ):
            await self.finish("silence")
            return
        if (
            manners.reask_after_ms is not None
            and not self._reasked
            and not self._nudges
            and now - self._last_sound >= manners.reask_after_ms / 1000
            and _asks(self._ledger.last_line())
        ):
            self._reasked = self._nudging = True
            self.note(_REASK_NOTE)
            await self.ask_model(owed=False)
            return
        if (
            manners.nudge_after_s is not None
            and manners.nudge_phrase
            and self._nudges < manners.nudge_count
            and now - self._last_sound >= manners.nudge_after_s
        ):
            self._nudges += 1
            self._nudging = True
            await self.say(manners.nudge_phrase)


__all__ = ["Conductor", "ProviderPart"]
