"""How one answer is asked of Gemini: the request in the shape Google takes, and a second request
beside one that is slow to begin.

THE SHAPE. Google refuses a whole request for one fault in it, and Pipecat counts a 400 as
permanent, so the call would end on the caller's first sentence. Two things Pipecat leaves as they
are: an action that takes nothing is declared with an empty object (`parameters.properties: should
be non-empty for OBJECT type`, github.com/GreenArrow-7/Master-Suit/pull/248, 5 Nov 2026; the same
shape on `generateContent`, discuss.ai.google.dev/t/56501), and the agent's words and the action it
then calls stand as two model turns running, where the model wrote them as one.

THE SECOND REQUEST. Most answers begin in about a second and one in ten takes much longer. When no
word has come by `Plan.second_after_s` the same question is asked again beside the first, and
whichever speaks first is the answer; the other is dropped before anything of it is read, so nothing
is said twice and no action runs twice. `Allowance` keeps it to a share of what the process asks:
when Google is slow for everybody, doubling every request would make it slower.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from google.genai.types import Content
from loguru import logger
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.adapters.llm.services.gemini_adapter import GeminiLLMAdapter, GeminiLLMInvocationParams
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.google.utils import close_stream
from pipecat.utils.errors import ErrorCategory, classify_http_exception

#: After a 429 nothing is asked beside a slow request for this long, over the whole process.
_BUSY_FOR_S: Final = 30.0
#: The wait before the model that answered 429 is asked again, where there is no other to ask.
_BUSY_WAIT_S: Final = 0.8
#: A process that has asked little may still ask beside a slow request this many times, and one
#: that has asked much never saves up more than that.
_SAVED_MOST: Final = 3.0
_SAVED_AT_FIRST: Final = 1.0
#: For a dropped request to close its stream.
_CLOSE_S: Final = 0.5


class GeminiTurns(GeminiLLMAdapter):
    """Pipecat's request with what Google refuses in it put right (the module docstring)."""

    def to_provider_tools_format(self, tools_schema: ToolsSchema) -> list[dict[str, Any]]:
        tools = super().to_provider_tools_format(tools_schema)
        for tool in tools:
            for declared in tool.get("function_declarations", ()):
                if not declared.get("parameters", {}).get("properties"):
                    declared.pop("parameters", None)
        return tools

    async def get_llm_invocation_params(  # type: ignore[override]
        self,
        context: LLMContext,
        *,
        system_instruction: str | None = None,
        ensure_last_message_is_user: bool = False,
    ) -> GeminiLLMInvocationParams:
        params = await super().get_llm_invocation_params(
            context,
            system_instruction=system_instruction,
            ensure_last_message_is_user=ensure_last_message_is_user,
        )
        params["messages"] = one_model_turn(params["messages"])
        return params


def one_model_turn(messages: list[Content]) -> list[Content]:
    """`messages` with model turns that follow one another made one."""
    turns: list[Content] = []
    for message in messages:
        last = turns[-1] if turns else None
        if last is not None and last.role == message.role == "model":
            turns[-1] = Content(role="model", parts=[*(last.parts or ()), *(message.parts or ())])
        else:
            turns.append(message)
    return turns


def has_begun(chunk: Any) -> bool:
    """`chunk` holds a word of the answer or an action, and not only a thought or a count."""
    return any(
        (part.text and not part.thought) or part.function_call
        for candidate in chunk.candidates or ()
        for part in (candidate.content.parts if candidate.content else None) or ()
    )


class Allowance:
    """How many second requests this process may make: `share` of what it asks, with a few to begin
    on. One call has a process of its own on Pipecat Cloud; on our own server they share one."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._saved = _SAVED_AT_FIRST
        self._busy_until = float("-inf")

    def asked(self, share: float) -> None:
        self._saved = min(_SAVED_MOST, self._saved + share)

    def busy(self) -> None:
        """Google answered that we ask too much."""
        self._busy_until = self._now() + _BUSY_FOR_S

    def take(self) -> bool:
        if self._now() < self._busy_until or self._saved < 1:
            return False
        self._saved -= 1
        return True


#: This process's.
ALLOWANCE: Final = Allowance()


@dataclass(frozen=True, slots=True)
class Plan:
    """How one answer is asked for."""

    model: str
    #: Another model of the same key, asked where the first is slow or fails; None asks the same.
    second_model: str | None
    #: When the second request goes out beside the first; 0 never.
    second_after_s: float
    #: Second requests for each hundred ordinary ones.
    share_pct: int
    #: With no word by then the first is given up and asked again, when none went beside it.
    first_words_s: float
    #: With no word from either by this long after that, the answer is lost.
    last_chance_s: float
    #: Between two pieces of an answer that has begun.
    next_words_s: float


class Attempt:
    """One request, read into a queue from the moment it is made."""

    def __init__(
        self, ask: Callable[[str], Awaitable[AsyncIterator[Any]]], model: str, after_s: float = 0
    ) -> None:
        self.model = model
        #: Google's own count, if any came.
        self.usage: Any = None
        self.failed = False
        self._chunks: asyncio.Queue[Any] = asyncio.Queue()
        #: True once it has begun, False when it ended without a word; or what it failed with.
        self.began: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._read(ask, after_s), name="gemini-request")

    async def _read(
        self, ask: Callable[[str], Awaitable[AsyncIterator[Any]]], after_s: float
    ) -> None:
        stream: Any = None
        try:
            if after_s:
                await asyncio.sleep(after_s)
            stream = await ask(self.model)
            async for chunk in stream:
                self.usage = chunk.usage_metadata or self.usage
                self._chunks.put_nowait(chunk)
                if not self.began.done() and has_begun(chunk):
                    self.began.set_result(True)
            self._chunks.put_nowait(None)
            if not self.began.done():
                self.began.set_result(False)
        except Exception as exc:
            self.failed = True
            self._chunks.put_nowait(exc)
            if not self.began.done():
                self.began.set_exception(exc)
        finally:
            if stream is not None:
                await close_stream(stream)

    async def rest(self, idle_s: float) -> AsyncIterator[Any]:
        """Everything it has written and writes, from its first piece."""
        while True:
            chunk = await asyncio.wait_for(self._chunks.get(), idle_s)
            if chunk is None:
                return
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    def drop(self) -> None:
        self._task.cancel()
        if self.began.done() and not self.began.cancelled():
            # Read, or asyncio says nobody ever did.
            self.began.exception()

    async def closed(self) -> None:
        await asyncio.wait({self._task}, timeout=_CLOSE_S)


class Asking:
    """One answer being asked for: one request, or two, and which of them speaks."""

    def __init__(
        self,
        ask: Callable[[str], Awaitable[AsyncIterator[Any]]],
        plan: Plan,
        allowance: Allowance = ALLOWANCE,
    ) -> None:
        self._ask, self._plan, self._allowance = ask, plan, allowance
        #: The one whose answer is used, and the ones given up.
        self.speaks: Attempt | None = None
        self.given_up: list[Attempt] = []
        #: A second request was made, whatever for.
        self.asked_second = False
        self._open: list[Attempt] = []
        self._first: Attempt | None = None
        self._failures: list[BaseException] = []

    @property
    def second_speaks(self) -> bool:
        return self.speaks is not None and self.speaks is not self._first

    async def answer(self) -> AsyncIterator[Any]:
        try:
            self._allowance.asked(self._plan.share_pct / 100)
            first = await self._first_to_speak()
            self.speaks = first
            self._open.remove(first)
            # Not waited for: the caller is, and the answer has begun.
            self._drop_the_rest()
            async for chunk in first.rest(self._plan.next_words_s):
                yield chunk
        finally:
            self._drop_the_rest()
            if self.speaks is not None:
                self.speaks.drop()
            for attempt in (*self.given_up, *([self.speaks] if self.speaks else [])):
                await attempt.closed()

    def _drop_the_rest(self) -> None:
        while self._open:
            left = self._open.pop()
            self.given_up.append(left)
            left.drop()

    def _start(self, model: str, after_s: float = 0) -> None:
        self._open.append(Attempt(self._ask, model, after_s))

    def _start_second(self, why: str, after_s: float = 0) -> None:
        self.asked_second = True
        model = self._plan.second_model or self._plan.model
        logger.bind(why=why, other=model != self._plan.model).info("model_asked_beside")
        self._start(model, after_s)

    async def _first_to_speak(self) -> Attempt:
        """The request whose words come first. Raises what the last of them failed with, or a
        `TimeoutError` when none has begun in time."""
        plan, clock = self._plan, asyncio.get_running_loop()
        began = clock.time()
        self._start(plan.model)
        self._first = self._open[0]
        give_up_at = began + plan.first_words_s + plan.last_chance_s
        beside = 0 < plan.second_after_s < plan.first_words_s
        second_at = began + (plan.second_after_s if beside else plan.first_words_s)
        while True:
            until = give_up_at if self.asked_second else second_at
            await asyncio.wait(
                {attempt.began for attempt in self._open},
                timeout=max(0.0, until - clock.time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            found = self._settled()
            if found is not None:
                return found
            if clock.time() < until or not self._open:
                continue
            if self.asked_second:
                raise TimeoutError
            if beside and self._allowance.take():
                self._start_second("slow")
            elif beside:
                beside, second_at = False, began + plan.first_words_s
            else:
                self._drop_the_rest()
                self._start_second("late")

    def _settled(self) -> Attempt | None:
        """What became of the requests that are no longer waited for."""
        for attempt in [a for a in self._open if a.began.done()]:
            failure = attempt.began.exception()
            if failure is None and (attempt.began.result() or len(self._open) == 1):
                return attempt
            # It failed, or ended without a word while the other may still say something.
            self._open.remove(attempt)
            self.given_up.append(attempt)
            attempt.drop()
            if failure is not None:
                self._failed(failure)
        return None

    def _failed(self, failure: BaseException) -> None:
        category = classify_http_exception(failure)
        busy = category in (ErrorCategory.RATE_LIMIT, ErrorCategory.QUOTA)
        if busy:
            self._allowance.busy()
        if self._open:
            self._failures.append(failure)
            return
        self._failures.append(failure)
        if self.asked_second or category.is_permanent:
            # A failure that may pass speaks for both: the other kind ends the call, and a second
            # model that refuses us says nothing of the agent's own.
            raise next(
                (f for f in self._failures if not classify_http_exception(f).is_permanent), failure
            )
        # Another model has a limit of its own; the same one is given a moment.
        wait = _BUSY_WAIT_S if busy and self._plan.second_model is None else 0.0
        self._start_second(category.value, wait)


__all__ = [
    "ALLOWANCE",
    "Allowance",
    "Asking",
    "Attempt",
    "GeminiTurns",
    "Plan",
    "has_begun",
    "one_model_turn",
]
