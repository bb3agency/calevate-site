"""Whose turn it is, judged from the words: has the caller finished, are they only listening, and
is it the caller at all or the agent's own voice coming back down the line.

The words themselves come with the call's session (`TurnTaking`), so nothing here is in any
language. Every rule is made to be wrong in the cheap direction: a caller taken to have more to
say is answered a second late, and one whose word over the agent was taken for listening is
answered when the agent stops.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Sequence
from difflib import SequenceMatcher
from typing import Final

from loguru import logger
from pipecat.frames.frames import (
    EagerTranscriptionFrame,
    Frame,
    InterimTranscriptionFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
)
from pipecat.turns.user_stop import BaseUserTurnStopStrategy, NormalizedMatch
from whyb_shared.indian_mobile import MOBILE_LEADING_DIGITS
from whyb_shared.voice_session import TurnTaking

_MOBILE_DIGITS: Final = 10
#: Digits at the end of a sentence that are a mobile number in the making, when the agent has just
#: asked for one and when it has not. A flat or a price is shorter, and is not waited for.
_PART_WHEN_ASKED: Final = 2
_PART_UNASKED: Final = 5
#: The agent's own words this many in a row are its echo; fewer may be the caller choosing one of
#: the things it offered.
_ECHO_WORDS: Final = 3
_ECHO_SHARE: Final = 0.75
#: A word that is "wait" in a longer sentence is not an order to stop.
_STOP_WORDS: Final = 3
#: Speech that ended with no words in it, after words: the pause was a noise.
_WORDLESS_S: Final = 0.4
#: The check gets this long; a caller waits for its answer.
_CHECK_S: Final = 1.0

Check = Callable[[str, str], Awaitable[bool]]


def plain_words(text: str) -> list[str]:
    """Casefolded words with the punctuation around them gone. Split on spaces, because `\\w`
    does not match an Indian vowel sign and would cut the words apart."""
    words = []
    for raw in text.split():
        word = raw.strip("".join(ch for ch in raw if unicodedata.category(ch)[0] in "PS"))
        if word:
            words.append(word.casefold())
    return words


def _squeezed(word: str) -> str:
    """`hmmm` and `hm` are one sound, however long the recogniser wrote it."""
    return re.sub(r"(.)\1+", r"\1", word)


class _Phrases:
    def __init__(self, phrases: Iterable[str]) -> None:
        cut = (tuple(map(_squeezed, plain_words(phrase))) for phrase in phrases)
        self._known = {words for words in cut if words}
        self._longest = max(map(len, self._known), default=0)

    def cover(self, words: Sequence[str]) -> bool:
        """Whether `words` are nothing but these phrases, one after another."""
        said = [_squeezed(word) for word in words]
        reach = [True] + [False] * len(said)
        for at in range(len(said)):
            if reach[at]:
                for size in range(1, min(self._longest, len(said) - at) + 1):
                    reach[at + size] |= tuple(said[at : at + size]) in self._known
        return bool(said) and reach[-1]

    def end(self, words: Sequence[str]) -> bool:
        said = [_squeezed(word) for word in words[-self._longest :]] if self._longest else []
        return any(tuple(said[at:]) in self._known for at in range(len(said)))

    def within(self, words: Sequence[str]) -> bool:
        return any(self.end(words[:upto]) for upto in range(1, len(words) + 1))


class CallerWords:
    """This call's word lists, as the questions asked of what the caller said."""

    def __init__(self, cfg: TurnTaking) -> None:
        self._cfg = cfg
        self._listening = _Phrases(cfg.listening)
        self._stop = _Phrases(cfg.stop)
        self._more = _Phrases(cfg.more_to_come)
        self._digits = {_squeezed(word) for phrase in cfg.digits for word in plain_words(phrase)}
        self._times = {
            _squeezed(word): times
            for times, phrases in ((2, cfg.twice), (3, cfg.thrice))
            for phrase in phrases
            for word in plain_words(phrase)
        }
        try:
            self._number_question = re.compile(cfg.number_question or "(?!)", re.IGNORECASE)
        except re.error:
            logger.warning("number_question_unreadable")
            self._number_question = re.compile("(?!)")

    def only_listening(self, text: str) -> bool:
        return self._listening.cover(plain_words(text))

    def asks_to_stop(self, text: str) -> bool:
        words = plain_words(text)
        return len(words) <= _STOP_WORDS and self._stop.within(words)

    def repeats(self, text: str, agent: str) -> bool:
        """The agent's own words and no others, in its order: an echo, or too little to tell."""
        words, said = plain_words(text), plain_words(agent)
        return bool(words) and any(
            said[at : at + len(words)] == words for at in range(len(said) - len(words) + 1)
        )

    def is_echo(self, text: str, agent: str) -> bool:
        words, said = plain_words(text), plain_words(agent)
        if len(words) < _ECHO_WORDS or not said:
            return False
        same = SequenceMatcher(None, words, said, autojunk=False).find_longest_match()
        return same.size >= max(_ECHO_WORDS, len(words) * _ECHO_SHARE)

    def wait_ms(self, text: str, agent: str) -> int:
        """How much longer to listen after `text`; 0 when the words are a whole turn."""
        if self._cfg.mode == "timer" or not plain_words(text):
            return 0
        if self._in_a_number(text, agent):
            return self._cfg.number_wait_ms
        end = text.rstrip()[-1]
        if end == "?":
            return 0
        if end in ",\N{HORIZONTAL ELLIPSIS}-" or text.rstrip().endswith("..."):
            return self._cfg.unfinished_wait_ms
        return self._cfg.unfinished_wait_ms if self._more.end(plain_words(text)) else 0

    def _in_a_number(self, text: str, agent: str) -> bool:
        digits = ""
        for raw in reversed(text.split()):
            word = "".join(plain_words(raw))
            bare = re.sub(r"[-\s]", "", word)
            # A grouped figure (85,000) is an amount, and an amount is said whole.
            if bare.isdecimal():
                digits = "".join(str(unicodedata.digit(ch)) for ch in bare) + digits
            elif _squeezed(word) in self._digits:
                # Which digit does not matter, only that there is one; it could begin a mobile.
                digits = MOBILE_LEADING_DIGITS[-1] + digits
            elif (times := self._times.get(_squeezed(word))) is not None:
                # "double nine" is two digits; with none after it yet, one is still to be said.
                digits = (digits[:1] or MOBILE_LEADING_DIGITS[-1]) * (times - 1) + digits
            else:
                break
        if digits.startswith("91") and len(digits) > _MOBILE_DIGITS:
            digits = digits[2:]
        if not digits or digits[0] not in MOBILE_LEADING_DIGITS:
            return False
        asked = self._number_question.search(agent) is not None
        least = _PART_WHEN_ASKED if asked else _PART_UNASKED
        return least <= len(digits) < _MOBILE_DIGITS


class FinishedTurn(BaseUserTurnStopStrategy):
    """The last say on whether the caller is done, beside Pipecat's own strategy, which ends a
    turn at the recogniser's first pause. It decides only once the words of that pause are in, so
    a turn that was held open is not closed on its first half."""

    def __init__(
        self,
        words: CallerWords,
        *,
        unfinished_wait_ms: int,
        agent_said: Callable[[], str],
        check: Check | None,
    ) -> None:
        super().__init__()
        self._words = words
        self._unfinished_s = unfinished_wait_ms / 1000
        self._agent_said = agent_said
        self._check = check
        self._open = self._speaking = False
        #: Since the caller last began to speak: words are coming, and they have all come.
        self._coming = self._in = False
        self._text = ""
        self._pending: asyncio.Task[None] | None = None
        self._asked: tuple[str, asyncio.Task[bool]] | None = None

    @property
    def decision_scheduled(self) -> bool:
        return self._pending is not None

    async def handle_user_turn_started(self) -> None:
        await self._forget()
        self._open = True

    async def handle_user_turn_stopped(self) -> None:
        await self._forget()
        self._open = False

    async def cleanup(self) -> None:
        await self._forget()
        await super().cleanup()

    async def _forget(self) -> None:
        self._text = ""
        await self._wait_no_more()
        await self._ask_no_more()

    async def process_frame(self, frame: Frame) -> None:
        if isinstance(frame, ProposedUserStartedSpeakingFrame):
            self._speaking, self._coming, self._in = True, False, False
            await self._wait_no_more()
        elif isinstance(frame, ProposedUserStoppedSpeakingFrame):
            self._speaking = False
            await self._consider()
        elif isinstance(frame, InterimTranscriptionFrame):
            self._coming = True
        elif isinstance(frame, EagerTranscriptionFrame):
            await self._ask(f"{self._text} {frame.text}".strip())
        elif isinstance(frame, TranscriptionFrame):
            self._text = f"{self._text} {frame.text.strip()}".strip()
            self._in = True
            await self._consider()

    async def _consider(self) -> None:
        if not self._open or self._speaking or not self._text:
            return
        if not self._in:
            if not self._coming:
                await self._report_after(_WORDLESS_S)
            return
        wait = self._words.wait_ms(self._text, self._agent_said())
        if wait:
            await self._report_after(wait / 1000)
        elif self._check is None:
            await self._report()
        else:
            await self._ask(self._text)
            await self._wait_no_more()
            self._pending = self.create_task(self._report_when_checked(), "turn-check")

    async def _report(self) -> None:
        await self._wait_no_more()
        await self.report_user_turn_stopped()

    async def _report_after(self, seconds: float) -> None:
        await self._wait_no_more()
        self._pending = self.create_task(self._later(seconds), "turn-wait")

    async def _later(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        self._pending = None
        await self.report_user_turn_stopped()

    async def _report_when_checked(self) -> None:
        assert self._asked is not None
        if not await asyncio.shield(self._asked[1]):
            await asyncio.sleep(self._unfinished_s)
        self._pending = None
        await self.report_user_turn_stopped()

    async def _ask(self, text: str) -> None:
        """Ask the model about `text`, unless it was asked about the same words already."""
        if self._check is None or not text:
            return
        if self._asked is not None and NormalizedMatch().matches(self._asked[0], text):
            return
        if self._words.wait_ms(text, self._agent_said()):
            return
        await self._ask_no_more()
        self._asked = (text, self.create_task(self._finished(text), "turn-ask"))

    async def _finished(self, text: str) -> bool:
        assert self._check is not None
        try:
            return await asyncio.wait_for(self._check(self._agent_said(), text), _CHECK_S)
        except Exception as exc:
            logger.bind(error=type(exc).__name__).warning("turn_not_checked")
            return True

    async def _wait_no_more(self) -> None:
        task, self._pending = self._pending, None
        if task is not None:
            await self.cancel_task(task)

    async def _ask_no_more(self) -> None:
        asked, self._asked = self._asked, None
        if asked is not None and not asked[1].done():
            await self.cancel_task(asked[1])


__all__ = ["CallerWords", "Check", "FinishedTurn", "plain_words"]
