"""What the model wrote, made fit to be said, one sentence at a time before the voice has it.

Two jobs. `said_aloud` is the deterministic speaking rules every other writer is held to
(`whyb_shared.spoken_guard`): markdown, brackets and web prefixes the voice would read out
mark by mark, a respect word said twice, and the founder's list of textbook words. `LeakCheck`
is the enforcement half of D-674: a reply that begins to recite the platform's own rules, or a
tool's name or an internal id, is not said. It catches verbatim text only; a paraphrase or a
translation is the prompt's job.

The sentence is cut here rather than inside the voice service, which holds each sentence until
it ends either way, so the check costs its own running time (about half a millisecond). What the
caller has heard before, and what must wait for their answer, is `whyb_shared.speech_stops`.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Final

from loguru import logger
from pipecat.frames.frames import (
    Frame,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.utils.text.base_text_aggregator import TextType
from whyb_shared.engine import (
    CLIENT_SCRIPT_CLOSE,
    CLIENT_SCRIPT_OPEN,
    PLATFORM_RULES_TAIL_HEADER,
)
from whyb_shared.speech_stops import NOTE_LINES, Note, ReplyGate, SpeechWatch
from whyb_shared.spoken_guard import honorific_once, said_as_read, spoken_swapped

from voice_worker.ledger import CallLedger
from voice_worker.providers import NEXT_WORDS_S, Sentence
from voice_worker.second_answer import SecondAnswer, Sentences
from voice_worker.turn_taking import plain_words

#: Consecutive words in common with the platform's rules that make a sentence a recital.
_RUN: Final = 10
_UUID: Final = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)
_CODE: Final = re.compile(r"(?<![\w@.])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![\w@])")
_SPACES: Final = re.compile(r"[^\S\n]{2,}")
#: Emoji variation selectors, which are marks (Mn) like an Indian vowel sign is.
_SELECTORS: Final = {0xFE0E: None, 0xFE0F: None}
#: An Indian mobile as it is written, and a figure too long to be an amount nobody grouped. A
#: voice may read either as crores: Cartesia's page promises an American number's reading only
#: (`cartesia/text-normalization.md`), and Sarvam's promise no phone number's.
_MOBILE: Final = re.compile(r"(?<![\w.,])(?:\+?91[\s-]?)?([6-9]\d{4})[\s-]?(\d{5})(?![\w]|[.,]\d)")
_LONG_FIGURE: Final = re.compile(r"(?<![\w.,₹$])\d{7,}(?![\w]|[.,]\d)")
_IN_A_BREATH: Final = 4


def _by_digit(*groups: str) -> str:
    return ", ".join(" ".join(group) for group in groups)


def digits_one_by_one(text: str) -> str:
    """Phone numbers and long codes as they are said: digit by digit, a mobile in fives."""
    out = _MOBILE.sub(lambda found: _by_digit(found[1], found[2]), text)
    return _LONG_FIGURE.sub(
        lambda found: _by_digit(
            *(found[0][at : at + _IN_A_BREATH] for at in range(0, len(found[0]), _IN_A_BREATH))
        ),
        out,
    )


def said_aloud(text: str, language: str, *, on_swap: Callable[[], None] = lambda: None) -> str:
    """`text` as the voice should have it; empty when nothing in it is speech. `on_swap` is told
    when a textbook word was in it."""
    out = digits_one_by_one(honorific_once(said_as_read(text)))
    # Pictures and leftover marks: the voice names them or stumbles on them.
    out = "".join(
        " " if unicodedata.category(ch) == "So" or ch in "*#`~|<>_\\" else ch
        for ch in out.translate(_SELECTORS)
    )
    everyday = spoken_swapped(out, language)
    if everyday != out:
        on_swap()
    out = _SPACES.sub(" ", everyday).strip()
    return out if any(ch.isalnum() for ch in out) else ""


def _runs(text: str) -> Iterable[tuple[str, ...]]:
    words = plain_words(text)
    return (tuple(words[i : i + _RUN]) for i in range(len(words) - _RUN + 1))


class LeakCheck:
    """What this call's agent may not recite: the platform's rules, and not the business's own
    script, which holds the facts and lines it is there to say. The truthful answers about
    being an AI and being recorded are left out too, because it must give them."""

    def __init__(self, prompt: str, first_words: str, tool_names: Iterable[str]) -> None:
        rules = prompt[: prompt.rfind(PLATFORM_RULES_TAIL_HEADER)] if prompt else ""
        before, fence, rest = rules.partition(CLIENT_SCRIPT_OPEN)
        parts = [before, rest.rpartition(CLIENT_SCRIPT_CLOSE)[2]] if fence else [rules]
        parts += NOTE_LINES
        # English only: the rules are written in it, and a run in another language is one of
        # the example lines the agent is shown so that it will speak like them.
        # The opening is quoted in the prompt (START OF THE CALL) as `quoted_client_words`
        # renders it: one line, straight quotes swapped, a caller's name as a mark. The session
        # holds it filled in, so the two rarely match as text; their runs of words are taken
        # out instead, because the opening carries the AI and recording notices, which the
        # agent must be free to say again when asked (hard rule 5).
        self._rules = {
            run for part in parts for run in _runs(part) if all(word.isascii() for word in run)
        } - set(_runs(first_words))
        # A business may name an action with one plain word (`book`, `menu`: the API's rule is
        # `^[a-z][a-z0-9_]{2,39}$`). Such a name is also everyday speech, and looking for it
        # inside every sentence dropped "I can book that for you" without a sound.
        self._names = tuple(name for name in tool_names if not name.isalpha())

    def recites(self, sentence: str) -> bool:
        return any(run in self._rules for run in _runs(sentence))

    def names_our_parts(self, sentence: str) -> bool:
        return bool(
            _UUID.search(sentence)
            or _CODE.search(sentence)
            or any(name in sentence for name in self._names)
        )


@contextmanager
def never_costs_a_reply(step: str) -> Iterator[None]:
    """A check that breaks is logged, and the model is then said as it wrote."""
    try:
        yield
    except Exception as exc:
        logger.bind(step=step, error=type(exc).__name__).error("speech_check_failed")


class SpokenGuard(FrameProcessor):
    """Between the model and the voice: text in, finished sentences out, without the mistakes the
    call's `SpeechWatch` can see coming."""

    def __init__(
        self,
        *,
        ledger: CallLedger,
        leak: LeakCheck,
        language: str,
        watch: SpeechWatch,
        note_sent: Callable[[], Note | None],
        ask_again: Callable[[str], AsyncIterator[str]],
        second_answer: Callable[[bool], None],
        cannot_share: Callable[[], str],
        on_start: Callable[[], int],
        on_speech: Callable[[int], None],
        on_end: Callable[[int, bool, bool], Awaitable[None]],
        closing: Callable[[], bool],
    ) -> None:
        super().__init__(name="spoken-guard")
        self._ledger = ledger
        self._leak = leak
        self._language = language
        self._watch = watch
        self._note_sent = note_sent
        self._ask_again = ask_again
        self._second_answer = second_answer
        self._cannot_share = cannot_share
        self._on_start = on_start
        self._on_speech = on_speech
        self._on_end = on_end
        self._closing = closing
        self._sentences = Sentences(language)
        self._reply: int | None = None
        self._gate: ReplyGate | None = None
        self._second: SecondAnswer | None = None
        self._anchor = 0
        self._spoke = False
        self._called = False
        self._silenced = False
        #: The model was asked again because nothing sayable was left, and that answer was said.
        self.asked_again = 0
        self.said_again = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMTextFrame):
            for sentence in await self._sentences.add(frame.text):
                await self._release(sentence)
            return
        if isinstance(frame, InterruptionFrame):
            self._drop_second()
            await self._sentences.forget()
            self._reply = self._gate = None
        elif isinstance(frame, LLMFullResponseStartFrame):
            await self._begin()
        elif isinstance(frame, FunctionCallsStartedFrame):
            self._called = True
            self._drop_second()
            if self._gate is not None:
                await self._say_all(self._gate.tool_called())
        elif isinstance(frame, LLMFullResponseEndFrame) and self._reply is not None:
            for sentence in await self._sentences.rest():
                await self._release(sentence)
            gate = await self._settle()
            reply, self._reply, self._gate = self._reply, None, None
            await self.push_frame(frame, direction)
            if reply is not None:
                await self._on_end(reply, self._spoke, self._called)
            if gate is not None:
                with never_costs_a_reply("reply_over"):
                    gate.over()
            return
        await self.push_frame(frame, direction)

    async def cleanup(self) -> None:
        self._drop_second()
        await super().cleanup()

    async def _begin(self) -> None:
        self._drop_second()
        await self._sentences.forget()
        self._reply = self._on_start()
        self._anchor = self._ledger.anchor()
        self._spoke = self._called = self._silenced = False
        note = self._note_sent()
        if note is not None:
            self._watch.note_used(note)
        self._gate = None
        if self._watch.anything_on:
            with never_costs_a_reply("reply"):
                self._gate = self._watch.reply(self._ledger.conversation())

    async def _release(self, written: str) -> None:
        text = await self._fit_to_say(written)
        if not text:
            return
        gate = self._gate
        if gate is None:
            await self._say(text)
            return
        said = [text]
        with never_costs_a_reply("sentence"):
            said = gate.offer(text)
        await self._say_all(said)
        if self._called:
            await self._say_all(gate.tool_called())
        elif gate.needs_another and self._second is None:
            # Now and not at the end of the reply: most of the wait is the model's first word.
            self._ask(gate)
        elif gate.substance:
            self._drop_second()

    async def _fit_to_say(self, written: str) -> str:
        """`written` as the voice should have it; empty when it must not or need not be said."""
        if self._reply is None or self._silenced or self._closing():
            return ""
        if self._leak.recites(written):
            logger.bind(words=len(written.split())).warning("reply_recited_rules")
            self._silenced = True
            self._drop_second()
            await self._say(self._cannot_share())
            return ""
        if self._leak.names_our_parts(written):
            logger.bind(words=len(written.split())).warning("reply_named_our_parts")
            return ""
        return said_aloud(
            written, self._language, on_swap=lambda: self._watch.count("formal_words", "dropped")
        )

    # -- when nothing sayable is left --------------------------------------------------

    def _ask(self, gate: ReplyGate) -> SecondAnswer:
        self.asked_again += 1
        logger.bind(kind=gate.held_kind or "stalled").info("model_asked_again")
        self._second = SecondAnswer(self._ask_again, gate.again_note(), self._language)
        self._second_answer(True)
        return self._second

    def _drop_second(self) -> None:
        second, self._second = self._second, None
        if second is not None:
            second.drop()
            self._second_answer(False)

    async def _settle(self) -> ReplyGate | None:
        """The reply is written. Say what the second answer brings, or what was held after all; the
        caller cutting in ends the wait with the frame it is in."""
        gate = self._gate
        if gate is None or self._silenced:
            return gate
        second = self._second
        if second is None and gate.only_reacted and not (self._called or self._closing()):
            second = self._ask(gate)
        if second is not None:
            answer = await self._say_second(second, gate)
            self._drop_second()
            if answer is not None:
                return answer
        if not (self._closing() or self._silenced):
            await self._say_all(gate.close())
        return gate

    async def _say_second(self, second: SecondAnswer, gate: ReplyGate) -> ReplyGate | None:
        """The second answer's gate when any of it was said."""
        answer = gate.second()
        clock = asyncio.get_running_loop()
        first_by = second.asked_at + self._watch.rules.ask_again_limit_ms / 1000
        while True:
            limit_s = NEXT_WORDS_S if answer.spoke else first_by - clock.time()
            written = await second.next(limit_s)
            if written is None:
                break
            text = await self._fit_to_say(written)
            said = answer.offer(text) if text else []
            if said:
                self._second_answer(False)
                await self._say_all(said)
        if not answer.spoke:
            return None
        self.said_again += 1
        gate.answered_again()
        await self._say_all(answer.close())
        return answer

    # -- to the voice --------------------------------------------------

    async def _say_all(self, texts: list[str]) -> None:
        for text in texts:
            await self._say(text)

    async def _say(self, text: str) -> None:
        self._spoke = True
        self._ledger.first_sentence()
        if self._reply is not None:
            self._on_speech(self._reply)
        await self.push_frame(Sentence(text=text, text_type=TextType.SENTENCE, anchor=self._anchor))


__all__ = ["LeakCheck", "SpokenGuard", "never_costs_a_reply", "said_aloud"]
