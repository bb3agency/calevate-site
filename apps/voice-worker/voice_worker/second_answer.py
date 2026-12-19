"""The model asked once more, because nothing in its first answer could be said.

The request is on its way while the first answer is still being read, so the caller waits for the
difference between the two and not for both.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Final

from loguru import logger
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator

#: Marks that end a sentence whatever comes after them. A full stop may be inside a figure or
#: follow an initial, so it waits for the next letter.
_ENDS: Final = ("?", "!", "।", "॥")


class Sentences:
    """The model's text as whole sentences."""

    def __init__(self, language: str) -> None:
        self._held = SimpleTextAggregator(language=language.split("-")[0])

    async def add(self, text: str) -> list[str]:
        whole = [piece.text async for piece in self._held.aggregate(text)]
        if self._held.text.text.endswith(_ENDS):
            whole += await self.rest()
        return whole

    async def rest(self) -> list[str]:
        last = await self._held.flush()
        return [last.text] if last is not None else []

    async def forget(self) -> None:
        await self._held.reset()


class SecondAnswer:
    def __init__(self, ask: Callable[[str], AsyncIterator[str]], note: str, language: str) -> None:
        self.asked_at = asyncio.get_running_loop().time()
        self._found: asyncio.Queue[str | None] = asyncio.Queue()
        self._task = asyncio.create_task(self._read(ask, note, language), name="second-answer")

    async def _read(
        self, ask: Callable[[str], AsyncIterator[str]], note: str, language: str
    ) -> None:
        sentences = Sentences(language)
        try:
            async for text in ask(note):
                for sentence in await sentences.add(text):
                    self._found.put_nowait(sentence)
            for sentence in await sentences.rest():
                self._found.put_nowait(sentence)
        except Exception as exc:
            # The first answer is still there to be said.
            logger.bind(error=type(exc).__name__).warning("second_answer_failed")
        finally:
            self._found.put_nowait(None)

    async def next(self, limit_s: float) -> str | None:
        """The next sentence; None when there is no more of it, or none came in time."""
        try:
            return await asyncio.wait_for(self._found.get(), max(0.0, limit_s))
        except TimeoutError:
            return None

    def drop(self) -> None:
        self._task.cancel()


__all__ = ["SecondAnswer", "Sentences"]
