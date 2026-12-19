"""The three points in the pipeline where a call is watched: what came in, what is answered,
and what went out.

    carrier in -> hearing -> Ear -> caller's turns -> Turns -> model -> guard -> voice
        -> carrier out -> Mouth -> agent's turns

Everything these learn goes to the ledger (what happened) and the conductor (what to do). They
change the flow in three ways: `Ear` holds back words that should not stop the agent and those
that are its own coming back, `Turns` trims what was said before the model is asked again, and
`Mouth` keeps Pipecat from writing the agent's words into the conversation, which the ledger does
from the sound really played.
"""

from __future__ import annotations

import asyncio
from typing import Final

import numpy as np
from loguru import logger
from pipecat.frames.frames import (
    AggregatedTextFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    EagerTranscriptionFrame,
    Frame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
    LLMContextFrame,
    OutputAudioRawFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    UserTurnResponseCancelFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.turns.user_stop import NormalizedMatch
from pipecat.utils.text.word_count import count_spoken_words
from whyb_shared.speech_stops import Note, SpeechWatch

from voice_worker.guard import never_costs_a_reply
from voice_worker.ledger import CallLedger
from voice_worker.manners import Conductor
from voice_worker.providers import told
from voice_worker.recorder import Recorder
from voice_worker.turn_taking import CallerWords

#: A short answer spoken over the agent's last words is answered if it came this late in them.
#: "Yes" said as a question ends is the answer to it; the same word earlier was listening.
_STILL_AN_ANSWER_MS: Final = 2000
#: How far behind the agent its own voice may come back, the recogniser's start included.
_ECHO_LATE_MS: Final = 1200
#: The line is quiet when its sound is this many times softer than the loudest of what is being
#: said. Where the noise is louder than that the model is asked at the recogniser's pause, as ever.
_QUIETER: Final = 6
#: Milliseconds a turn's words may take to be written into the conversation once it is over.
_WRITTEN_STEPS: Final = 200


class Ear(FrameProcessor):
    """After the hearing: what the caller did, and whether it may stop the agent.

    Words that get past here take the turn (`TranscriptionUserTurnStartStrategy`), so whatever
    must not stop the agent is stopped here: too few words, a listener's "haan ji", and the
    agent's own voice."""

    def __init__(
        self,
        *,
        ledger: CallLedger,
        conductor: Conductor,
        recorder: Recorder | None,
        silence_ms: int,
        interrupt_words: int,
        words: CallerWords,
        early_answers: bool,
        ask_after_quiet_ms: int,
        noise_wait_ms: int,
    ) -> None:
        super().__init__(name="ear")
        self._ask_after_ms = ask_after_quiet_ms if early_answers else 0
        #: The words the model was last asked about early; empty when no such answer stands.
        self._asked = ""
        #: The loudest sample of what is being said, and when the line last sounded like speech.
        self._loudest = 0
        self._loud_at = 0
        self._rules = words
        self._early = early_answers
        self._noise_wait_ms = noise_wait_ms
        self._ledger = ledger
        self._conductor = conductor
        self._recorder = recorder
        self._silence_ms = silence_ms
        self._words = interrupt_words
        self._held: list[str] = []
        self._held_at = 0
        self._cut = False
        self._speaking = False
        #: They began to speak while the agent was speaking.
        self._over_agent = False
        self._began_at = 0
        #: The words so far of what is being said, since when they have not changed, and whether
        #: they went on to take the turn.
        self._partial = ""
        self._partial_at = 0
        self._let_by = False
        #: How many of them were answered already, because a noise went on after them.
        self._answered = 0
        #: The caller's last sound, on the call's clock: Sarvam says so only after the quiet
        #: that ends a turn, so that quiet is taken off.
        self.stopped_ms = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.UPSTREAM:
            await self.push_frame(frame, direction)
            if isinstance(frame, InterruptionFrame):
                self._cut = True
            elif isinstance(frame, BotStartedSpeakingFrame):
                # A turn taken while the agent was quiet cut nothing.
                self._cut = False
            elif isinstance(frame, BotStoppedSpeakingFrame):
                await self._agent_stopped()
            return
        if isinstance(frame, InputAudioRawFrame):
            # Nothing further on hears the caller, and fifty of these a second through every
            # stage was most of what a call cost this process.
            self._conductor.streamed()
            if self._recorder is not None:
                self._recorder.add("caller", frame.audio)
            await self._mind_the_noise()
            if self._ask_after_ms:
                await self._mind_the_quiet(frame.audio)
            return
        if isinstance(frame, ProposedUserStartedSpeakingFrame):
            self._speaking, self._over_agent = True, self._conductor.agent_speaking
            self._partial, self._let_by, self._answered = "", False, 0
            self._asked, self._loudest = "", 0
            self._began_at = self._ledger.now_ms()
            self._ledger.caller_started()
            self._conductor.caller_started()
            if self._conductor.opening_unheard:
                return
        elif isinstance(frame, ProposedUserStoppedSpeakingFrame):
            if self._speaking and (self._partial or not self._answered):
                self.stopped_ms = max(0, self._ledger.now_ms() - self._silence_ms)
            self._speaking = False
            self._conductor.caller_stopped()
            if self._conductor.opening_unheard:
                return
            await self.push_frame(frame, direction)
            await self._answer_early()
            return
        elif isinstance(frame, InterimTranscriptionFrame):
            await self._hears(frame)
            return
        elif isinstance(frame, TranscriptionFrame):
            self._ledger.words_in()
            await self._said(frame)
            return
        await self.push_frame(frame, direction)

    def _new(self, text: str) -> str:
        """`text` without the words answered already."""
        return " ".join(text.split()[self._answered :])

    def _only_listening(self, text: str) -> bool:
        """Said over the agent or while its answer is on its way, and no reason for another."""
        busy = self._conductor.agent_speaking or self._conductor.reply_coming
        return busy and self._rules.only_listening(text)

    def _kept_back(self, text: str) -> bool:
        """Said over the agent and not enough to stop it."""
        if not self._conductor.agent_speaking:
            return False
        if self._rules.asks_to_stop(text):
            return False
        return (
            count_spoken_words(text) < self._words
            or self._rules.only_listening(text)
            or self._rules.repeats(text, self._ledger.last_line())
        )

    async def _hears(self, frame: InterimTranscriptionFrame) -> None:
        text = self._new(frame.text)
        if not text:
            return
        self._conductor.caller_heard()
        if text != self._partial:
            self._partial, self._partial_at = text, self._ledger.now_ms()
        if self._conductor.opening_unheard:
            return
        if self._only_listening(text) or self._kept_back(text) or self._is_echo(text):
            return
        if self._answered and not self._let_by:
            # The noise was a person after all, who went on.
            await self.push_frame(ProposedUserStartedSpeakingFrame())
        self._let_by = True
        frame.text = text
        await self.push_frame(frame)
        if self._ask_after_ms:
            await self._other_words()

    def _is_echo(self, text: str) -> bool:
        """An echo is of what the agent is saying now. The same words from earlier in its line are
        the caller choosing one of the things it offered."""
        if not (self._over_agent or self._conductor.agent_speaking):
            return False
        return self._rules.is_echo(text, self._ledger.said_since(self._began_at - _ECHO_LATE_MS))

    async def _answer_early(self) -> None:
        """Have the model begin on the words so far. The final ones take the recogniser most of a
        second longer (`sarvam/pipecat-production-guide.md`, section 12: 1.31 s from the end of
        speech with 0.5 s of it the pause), and they are nearly always the same."""
        if not self._early or not self._let_by or not self._partial:
            return
        text = " ".join([*self._held, self._partial])
        if self._ask_after_ms and self._asked and NormalizedMatch().matches(self._asked, text):
            return
        if self._rules.wait_ms(text, self._ledger.last_line()):
            return
        self._asked = text
        await self.push_frame(
            EagerTranscriptionFrame(text, "", self._ledger.answered_at.isoformat())
        )

    async def _mind_the_quiet(self, audio: bytes) -> None:
        """Ask as soon as the line itself has gone quiet. The recogniser says so only after its
        whole pause, and its message back."""
        samples = np.frombuffer(audio[: len(audio) // 2 * 2], dtype=np.int16)
        peak = int(np.abs(samples.astype(np.int32)).max()) if samples.size else 0
        now = self._ledger.now_ms()
        self._loudest = max(self._loudest, peak)
        if peak * _QUIETER > self._loudest:
            self._loud_at = now
        elif self._speaking and not self._asked and now - self._loud_at >= self._ask_after_ms:
            await self._answer_early()

    async def _other_words(self) -> None:
        """The words changed. An answer to the ones before them is no use, and if the caller has
        fallen quiet these are asked about now."""
        text = " ".join([*self._held, self._partial])
        if self._asked and not NormalizedMatch().matches(self._asked, text):
            self._asked = ""
            await self.push_frame(UserTurnResponseCancelFrame())
        if not self._speaking:
            await self._answer_early()

    async def _mind_the_noise(self) -> None:
        """A fan, a road or a television can keep the recogniser hearing speech after the caller
        has finished, and it gives its final words only once that ends."""
        if not (self._speaking and self._let_by and self._partial):
            return
        if self._ledger.now_ms() - self._partial_at < self._noise_wait_ms:
            return
        text = self._partial
        logger.info("caller_taken_as_finished")
        self.stopped_ms = self._partial_at
        self._answered += len(text.split())
        self._partial, self._let_by = "", False
        self._conductor.caller_stopped()
        await self.push_frame(ProposedUserStoppedSpeakingFrame())
        self._ledger.words_in()
        await self._heard(text)

    async def _said(self, frame: TranscriptionFrame) -> None:
        text = self._new(frame.text)
        self._answered = 0
        if not text:
            return
        if self._is_echo(text):
            # Not the caller's, so in no record of what they said.
            logger.info("own_voice_heard")
            return
        await self._heard(text, kept=not frame.interruptible)

    async def _heard(self, text: str, *, kept: bool = False) -> None:
        """`kept`: the words must outlast the interruption their own turn makes (`keypad`)."""
        self._ledger.caller_said(text, self.stopped_ms or self._ledger.now_ms())
        self._conductor.caller_said()
        if self._conductor.waiting_to_open:
            # Said before the agent has opened: the model reads it, and the opening answers it.
            self._ledger.context.add_message({"role": "user", "content": text})
            self._conductor.person_spoke_first()
            return
        if self._conductor.opening_unheard or self._kept_back(text):
            self._held.append(text)
            self._held_at = self._ledger.now_ms()
            return
        if self._only_listening(text):
            return
        # Words held earlier in the same breath belong in front of these.
        await self._pass_on(" ".join([*self._held, text]), kept=kept)

    async def _pass_on(self, text: str, *, kept: bool = False) -> None:
        self._held.clear()
        said = TranscriptionFrame(text, "", self._ledger.answered_at.isoformat(), finalized=True)
        said.interruptible = not kept
        await self.push_frame(said)

    async def _agent_stopped(self) -> None:
        cut, self._cut = self._cut, False
        if self._conductor.on_a_machine:
            # A mailbox's greeting, heard before it was known for one, is not answered.
            self._held.clear()
        if cut or not self._held:
            return
        text = " ".join(self._held)
        late = self._ledger.now_ms() - self._held_at <= _STILL_AN_ANSWER_MS
        enough = count_spoken_words(text) >= max(self._words, 2)
        if late or (enough and not self._rules.only_listening(text)):
            await self._pass_on(text)
        self._held.clear()


class Turns(FrameProcessor):
    """In front of the model: the last place before it is asked to answer.

    An answer asked for early belongs to no turn until that turn is over. The model service holds
    it (Pipecat's `SpeculationGate`) and lets it go on `UserStoppedSpeakingFrame`, which passes
    here first, so the turn is begun here before its answer comes out."""

    def __init__(
        self, *, ledger: CallLedger, conductor: Conductor, ear: Ear, watch: SpeechWatch
    ) -> None:
        super().__init__(name="turns")
        self._watch = watch
        self._note: Note | None = None
        self._ledger = ledger
        self._conductor = conductor
        self._ear = ear
        #: The conversation's length when an answer was asked for early; None when none is held.
        self._early: int | None = None
        self._turn_open = False

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, InterruptionFrame):
                # Before anything is asked again, so the model reads what was heard and not
                # what was written.
                self._early = self._note = None
                self._ledger.cut()
                self._conductor.cut()
            elif isinstance(frame, UserTurnResponseCancelFrame):
                self._early = self._note = None
            elif isinstance(frame, UserStartedSpeakingFrame):
                self._turn_open = True
            elif isinstance(frame, UserStoppedSpeakingFrame):
                self._turn_open = False
                if self._early is not None:
                    await self._let_it_out(self._early)
                    self._early = None
            elif isinstance(frame, LLMContextFrame):
                if not self._conductor.takes_turns():
                    return
                self._ledger.model_asked()
                frame.context = self._noted(frame.context)
                if frame.speculation and self._turn_open:
                    self._early = len(self._ledger.context.messages)
                else:
                    self._begin()
        await self.push_frame(frame, direction)

    def _noted(self, asked: LLMContext) -> LLMContext:
        """The conversation with a line about this turn after it, when there is one to say. Last, so
        what the model's provider has cached of the request still serves; on a copy, so the next
        turn does not read it."""
        self._note = None
        with never_costs_a_reply("note"):
            self._note = self._watch.note(self._ledger.conversation(asked.messages))
        if self._note is None:
            return asked
        return LLMContext([*asked.messages, told(self._note.text)], asked.tools, asked.tool_choice)

    def note_sent(self) -> Note | None:
        """The line the reply that begins now was asked for with."""
        note, self._note = self._note, None
        return note

    def _begin(self) -> None:
        self._conductor.turn_began(self._ear.stopped_ms or self._ledger.now_ms())

    async def _let_it_out(self, before: int) -> None:
        if not self._conductor.takes_turns():
            await self.push_frame(UserTurnResponseCancelFrame())
            return
        # Pipecat says the turn is over just before it writes the caller's words, and an answer
        # let out first would take its place in front of them.
        for _ in range(_WRITTEN_STEPS):
            if len(self._ledger.context.messages) > before:
                break
            await asyncio.sleep(0.001)
        self._begin()


class Mouth(FrameProcessor):
    """After the carrier's end: sound that has really gone to the caller."""

    def __init__(
        self, *, ledger: CallLedger, conductor: Conductor, recorder: Recorder | None
    ) -> None:
        super().__init__(name="mouth")
        self._ledger = ledger
        self._conductor = conductor
        self._recorder = recorder

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, OutputAudioRawFrame):
                # The office sound comes by too, between and under what the agent says.
                if isinstance(frame, TTSAudioRawFrame):
                    self._ledger.played(len(frame.audio))
                if self._recorder is not None:
                    self._recorder.add("agent", frame.audio)
                return
            if isinstance(frame, AggregatedTextFrame):
                return
            if isinstance(frame, TTSStartedFrame):
                self._ledger.playing(frame.context_id)
            elif isinstance(frame, TTSStoppedFrame):
                self._ledger.finished(frame.context_id)
            elif isinstance(frame, BotStartedSpeakingFrame):
                self._conductor.agent_started()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self._conductor.agent_stopped()
        await self.push_frame(frame, direction)


__all__ = ["Ear", "Mouth", "Turns"]
