"""Keys the caller presses on the phone, as an answer the model reads.

Both carriers send a key as its own message (`pipecat/serializers/plivo.py:254-263`,
`exotel.py:173-181`), which reaches the pipeline as an `InputDTMFFrame`. Pipecat's
`DTMFAggregator` (`api-reference/server/utilities/dtmf-aggregator.md`) gathers the keys of one
entry into a transcription. Here it is reported as the hearing reports spoken words, with the start
and end of speech around it, so the turn begins and ends on the entry: our turn rules otherwise wait
for a pause the hearing never reports.

The keys are what a caller types for a PIN, an account or a phone number, so they are counted and
never logged (hard rule 6): they go only where spoken words go, into the conversation and the call's
report.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from pipecat.frames.frames import (
    Frame,
    InputDTMFFrame,
    InterimTranscriptionFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
)
from pipecat.processors.aggregators.dtmf_aggregator import DTMFAggregator
from pipecat.processors.frame_processor import FrameDirection

#: How Pipecat's aggregator writes an entry, which is replaced before anything reads it.
_THEIRS: Final = "\x00keys:"
#: The entry as the model reads it. The keys come first: a turn that ends in digits is taken for a
#: phone number still being said (`turn_taking.CallerWords.wait_ms`), and would wait for the rest.
PRESSED: Final = "{keys} (pressed on the phone's keypad)"


class Keypad(DTMFAggregator):
    """Placed after the hearing, which lets the keys through untouched."""

    def __init__(self, *, wait_ms: int, may_cut: Callable[[], bool]) -> None:
        super().__init__(timeout=wait_ms / 1000, prefix=_THEIRS, name="keypad")
        self._may_cut = may_cut
        #: Keys pressed in the call; the report carries the count.
        self.pressed = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, InputDTMFFrame):
            self.pressed += 1
        await super().process_frame(frame, direction)

    async def broadcast_interruption(self) -> None:
        """The aggregator stops the agent at an entry's first key. Not while the opening is still
        unheard: the notices it carries must be said (hard rule 5), as `Ear` holds spoken words
        then too."""
        if self._may_cut():
            await super().broadcast_interruption()

    async def push_frame(
        self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM
    ) -> None:
        if not (isinstance(frame, TranscriptionFrame) and frame.text.startswith(_THEIRS)):
            await super().push_frame(frame, direction)
            return
        frame.text = PRESSED.format(keys=frame.text.removeprefix(_THEIRS))
        # In the order the hearing reports a spoken answer: speech begins, the words so far (on
        # which the turn begins), speech ends, the final words (on which it ends). The turn's
        # beginning interrupts, and an interruption empties every stage's queue of what may be
        # interrupted, which the last two would still be in: the hearing sends them a pause later.
        heard = InterimTranscriptionFrame(frame.text, frame.user_id, frame.timestamp)
        stopped = ProposedUserStoppedSpeakingFrame()
        stopped.interruptible = frame.interruptible = False
        for each in (ProposedUserStartedSpeakingFrame(), heard, stopped, frame):
            await super().push_frame(each, direction)


__all__ = ["PRESSED", "Keypad"]
