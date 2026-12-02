"""The three points in the pipeline where a call is watched: what came in, what is answered,
and what went out.

    carrier in -> hearing -> Ear -> caller's turns -> Turns -> model -> guard -> voice
        -> carrier out -> Mouth -> agent's turns

Everything these learn goes to the ledger (what happened) and the conductor (what to do). They
change the flow in three ways: `Ear` holds back words that should not stop the agent, `Turns`
trims what was said before the model is asked again, and `Mouth` keeps Pipecat from writing the
agent's words into the conversation, which the ledger does from the sound really played.
"""

from __future__ import annotations

from typing import Final

from pipecat.frames.frames import (
    AggregatedTextFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
    LLMContextFrame,
    OutputAudioRawFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.utils.text.word_count import count_spoken_words

from voice_worker.ledger import CallLedger
from voice_worker.manners import Conductor
from voice_worker.recorder import Recorder

#: A short answer spoken over the agent's last words is answered if it came this late in them.
#: "Yes" said as a question ends is the answer to it; the same word earlier was listening.
_STILL_AN_ANSWER_MS: Final = 2000


class Ear(FrameProcessor):
    """After the hearing: what the caller did, and whether it may stop the agent."""

    def __init__(
        self,
        *,
        ledger: CallLedger,
        conductor: Conductor,
        recorder: Recorder | None,
        silence_ms: int,
        interrupt_words: int,
    ) -> None:
        super().__init__(name="ear")
        self._ledger = ledger
        self._conductor = conductor
        self._recorder = recorder
        self._silence_ms = silence_ms
        self._words = interrupt_words
        self._held: list[str] = []
        self._held_at = 0
        self._cut = False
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
            return
        if isinstance(frame, ProposedUserStartedSpeakingFrame):
            self._ledger.caller_started()
            self._conductor.caller_started()
            if self._conductor.opening_unheard:
                return
        elif isinstance(frame, ProposedUserStoppedSpeakingFrame):
            self.stopped_ms = max(0, self._ledger.now_ms() - self._silence_ms)
            self._conductor.caller_stopped()
            if self._conductor.opening_unheard:
                return
        elif isinstance(frame, InterimTranscriptionFrame):
            if self._conductor.opening_unheard:
                return
        elif isinstance(frame, TranscriptionFrame):
            await self._said(frame)
            return
        await self.push_frame(frame, direction)

    async def _said(self, frame: TranscriptionFrame) -> None:
        text = frame.text.strip()
        if not text:
            return
        self._ledger.caller_said(text, self.stopped_ms or self._ledger.now_ms())
        self._conductor.caller_said()
        if self._conductor.waiting_to_open:
            # Said before the agent has opened: the model reads it, and the opening answers it.
            self._ledger.context.add_message({"role": "user", "content": text})
            self._conductor.person_spoke_first()
            return
        over_agent = self._conductor.agent_speaking or self._conductor.opening_unheard
        if over_agent and (
            self._conductor.opening_unheard or count_spoken_words(text) < self._words
        ):
            self._held.append(text)
            self._held_at = self._ledger.now_ms()
            return
        # Words held earlier in the same breath belong in front of these.
        frame.text = " ".join([*self._held, text])
        self._held.clear()
        await self.push_frame(frame)

    async def _agent_stopped(self) -> None:
        cut, self._cut = self._cut, False
        if cut or not self._held:
            return
        text = " ".join(self._held)
        self._held.clear()
        late = self._ledger.now_ms() - self._held_at <= _STILL_AN_ANSWER_MS
        if late or count_spoken_words(text) >= max(self._words, 2):
            await self.push_frame(
                TranscriptionFrame(text, "", self._ledger.answered_at.isoformat(), finalized=True)
            )


class Turns(FrameProcessor):
    """In front of the model: the last place before it is asked to answer."""

    def __init__(self, *, ledger: CallLedger, conductor: Conductor, ear: Ear) -> None:
        super().__init__(name="turns")
        self._ledger = ledger
        self._conductor = conductor
        self._ear = ear

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, InterruptionFrame):
                # Before anything is asked again, so the model reads what was heard and not
                # what was written.
                self._ledger.cut()
                self._conductor.cut()
            elif isinstance(frame, LLMContextFrame):
                if not self._conductor.takes_turns():
                    return
                self._conductor.turn_began(self._ear.stopped_ms or self._ledger.now_ms())
        await self.push_frame(frame, direction)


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
