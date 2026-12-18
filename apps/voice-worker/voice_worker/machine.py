"""On a call we place: a person, or a mailbox? Decided before the opening is heard.

Pipecat's `VoicemailDetector` (`pipecat/fundamentals/voicemail.md`,
`api-reference/server/extensions/voicemail.md`) asks a classifier about what the other side says,
and its gate holds the agent's speech until it has a verdict. A person then hears the opening, the
AI and recording notices in it included, as soon as the verdict is in (hard rule 5); a mailbox
never records it. The model's own `voicemail_reached` tool stays as the backstop for a mailbox the
detector took for a person: its verdict is final (`voicemail.md`, "The verdict is final").

    hearing -> Marks -> VoicemailDetector -> Unmarks -> Ear ...  voice -> Gate -> carrier

The detector times its verdict by the turn's start and end (`UserStarted/StoppedSpeakingFrame`).
Ours are taken only once the opening has been heard, which is what the detector holds back, so
`Marks` gives it the hearing's own start and end of speech instead, and `Unmarks` takes them out
again before anything else sees them. After a mailbox verdict they still time the message: the
detector starts its wait over each time the greeting goes quiet again, so a greeting that pauses
is not spoken over before its tone.

The gate is ours and not Pipecat's `TTSGate`, which opens at a mailbox verdict
(`pipecat/extensions/voicemail/voicemail_detector.py:149-152` in 1.18.0) and so lets through
whatever the voice still sends of the opening until the verdict's interruption has travelled up to
it. Ours stays shut to a mailbox until its greeting is over, and opens only to a person or for the
message left after the tone.

Its `on_voicemail_detected` fires only once a greeting has gone quiet, for a message to be left
after the tone. The verdict itself is the interruption it sends at once (`voicemail.md`, "the held
speech is dropped and the pipeline is interrupted"): `Unmarks` reads it as the one interruption
that did not come through `Marks`, so a call that only hangs up does so at the verdict.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Final, Literal

from pipecat.classifiers.base_classifier import (
    ClassifierError,
    ClassifierInput,
    ClassifierQuestion,
    ClassifierResult,
)
from pipecat.classifiers.llm.classifier import LLMClassifier
from pipecat.extensions.voicemail.voicemail_detector import VoicemailDetector
from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from whyb_shared.voice_session import CallManners

from voice_worker.providers import Thinking

#: A person who said "hello?" waits in silence for this as well as for the quiet that ends their
#: hello, so the model gets less than Pipecat's ten seconds (`LLMClassifier.timeout`). One that has
#: not answered by then counts as no answer, which the detector takes for a person.
_CLASSIFY_S: Final = 2.0
#: Room for the JSON answer and for a model that cannot be told not to think.
_CLASSIFY_TOKENS: Final = 256
#: What a nudge waits past the detector's own decision, so the two never meet.
_NUDGE_SLACK_S: Final = 1.0

Event = Callable[[], Awaitable[None]]
Verdict = Callable[[], None]
#: What the voice makes, as `TTSGate` holds it.
_SPEECH: Final = (TTSStartedFrame, TTSStoppedFrame, TTSTextFrame, TTSAudioRawFrame)


class _Speaking(UserStartedSpeakingFrame):
    """The hearing heard speech begin, for the detector alone."""


class _Quiet(UserStoppedSpeakingFrame):
    """The hearing heard speech end, or the loop says nothing has been said, for the detector."""


class _Marks(FrameProcessor):
    def __init__(self) -> None:
        super().__init__(name="machine-marks")
        #: No verdict yet: the one interruption not from further up is the mailbox's.
        self.deciding = True
        #: The detector is timing something by the other side's speech: its verdict, or after a
        #: mailbox verdict the message.
        self.marking = True
        #: Interruptions that came from further up, which are not the detector's.
        self.passed: set[int] = set()

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        downstream = direction is FrameDirection.DOWNSTREAM
        if downstream and isinstance(frame, InterruptionFrame):
            self.passed.add(frame.id)
        await self.push_frame(frame, direction)
        if not self.marking or not downstream:
            return
        if isinstance(frame, ProposedUserStartedSpeakingFrame):
            await self.push_frame(_Speaking())
        elif isinstance(frame, ProposedUserStoppedSpeakingFrame):
            await self.push_frame(_Quiet())


class _Unmarks(FrameProcessor):
    def __init__(self, marks: _Marks, on_machine: Verdict) -> None:
        super().__init__(name="machine-unmarks")
        self._marks = marks
        self._on_machine = on_machine

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, _Speaking | _Quiet):
            return
        if direction is FrameDirection.DOWNSTREAM and isinstance(frame, InterruptionFrame):
            if frame.id in self._marks.passed:
                self._marks.passed.discard(frame.id)
            elif self._marks.deciding:
                self._marks.deciding = False
                self._on_machine()
        await self.push_frame(frame, direction)


class _Gate(FrameProcessor):
    """Right after the voice: its speech held until the verdict, then let through to a person and
    dropped for a mailbox until the greeting is over."""

    def __init__(self) -> None:
        super().__init__(name="machine-gate")
        self._held: list[tuple[Frame, FrameDirection]] = []
        self._state: Literal["checking", "open", "shut"] = "checking"

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if not isinstance(frame, _SPEECH) or self._state == "open":
            await self.push_frame(frame, direction)
        elif self._state == "checking":
            self._held.append((frame, direction))

    async def open(self) -> None:
        """A person: what was held is played, in order."""
        self._state = "open"
        held, self._held = self._held, []
        for frame, direction in held:
            await self.push_frame(frame, direction)

    def shut(self) -> None:
        """A mailbox: what was held, and whatever the voice still sends of it, is dropped."""
        self._state = "shut"
        self._held.clear()

    def open_for_the_message(self) -> None:
        """The greeting is over, and the speech that was cut off with it long gone."""
        self._state = "open"


class _OnOurModel(LLMClassifier):
    """Pipecat's LLM classifier on the agent's own Gemini model and key, with what it spends
    counted with the call's (`Thinking.answer_once`). Only the request differs from the base's
    `_ask`; the question, the schema and the reading of the answer are Pipecat's."""

    def __init__(self, model: Thinking) -> None:
        super().__init__(llm=model, timeout=_CLASSIFY_S, max_tokens=_CLASSIFY_TOKENS)
        self._model = model

    async def _ask(
        self,
        state: str | dict[str, Any] | list[Any],
        questions: Mapping[str, ClassifierQuestion],
        inputs: Sequence[ClassifierInput] = (),
    ) -> tuple[dict[str, ClassifierResult], None]:
        try:
            reply = await asyncio.wait_for(
                self._model.answer_once(
                    self._render(state, questions),
                    instruction=self._instructions,
                    max_tokens=_CLASSIFY_TOKENS,
                    schema=self._schema(questions),
                ),
                self._timeout,
            )
        except Exception as exc:
            # The kind only: the text of a provider's error can quote the request, which holds
            # what the other side said.
            raise ClassifierError(type(exc).__name__) from exc
        answers = self._parse(reply)
        if len(questions) == 1 and not any(name in answers for name in questions):
            answers = {next(iter(questions)): answers}
        results: dict[str, ClassifierResult] = {}
        for name, question in questions.items():
            answer = answers.get(name)
            if not isinstance(answer, dict):
                raise ClassifierError(f"no answer for {name}")
            results[name] = self._result(question, answer)
        return results, None


class MachineCheck:
    """The detector and its gate for one call, wired to what the conductor does on each verdict.

    `on_person` and `on_machine` run at the verdict, `on_machine` without being awaited: what it
    starts ends the pipeline the verdict travels in. `on_greeting_over` runs once a mailbox greeting
    has been quiet for `voicemail_message_wait_ms`, which is when a message is left."""

    def __init__(
        self,
        model: Thinking,
        manners: CallManners,
        *,
        on_person: Event,
        on_machine: Verdict,
        on_greeting_over: Event,
    ) -> None:
        self._marks = _Marks()
        self._gate = _Gate()
        self._quiet_s = manners.voicemail_quiet_ms / 1000
        self._detector = VoicemailDetector(
            classifier=_OnOurModel(model),
            decision_timeout=self._quiet_s,
            voicemail_response_delay=manners.voicemail_message_wait_ms / 1000,
        )

        @self._detector.event_handler("on_conversation_detected")
        async def person(_detector: Any) -> None:
            self._marks.deciding = self._marks.marking = False
            await self._gate.open()
            await on_person()

        @self._detector.event_handler("on_voicemail_detected")
        async def greeting_over(_detector: Any) -> None:
            self._marks.marking = False
            self._gate.open_for_the_message()
            await on_greeting_over()

        def machine() -> None:
            self._gate.shut()
            on_machine()

        self._unmarks = _Unmarks(self._marks, machine)

    @property
    def listening(self) -> list[FrameProcessor]:
        """In this order, between the hearing and `Ear`."""
        return [self._marks, self._detector, self._unmarks]

    @property
    def gate(self) -> FrameProcessor:
        """Right after the voice."""
        return self._gate

    @property
    def nudge_every_s(self) -> float:
        """The least time between two `nothing_said`. Each starts the detector's quiet over, so
        they must be further apart than its decision takes (the quiet, then one classification
        at most) or a silent person never gets a verdict and never hears the opening."""
        return self._quiet_s + _CLASSIFY_S + _NUDGE_SLACK_S

    async def nothing_said(self) -> None:
        """Start the detector's quiet without a word from the other side, which it then takes for a
        person (`voicemail.md`, "If the classifier can't answer at all ... assumes a
        conversation"). For a person who picked up and waits silently."""
        await self._marks.queue_frame(_Quiet())


__all__ = ["MachineCheck"]
