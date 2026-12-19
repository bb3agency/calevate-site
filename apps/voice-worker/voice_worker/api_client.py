"""The loop's side of `/v1/worker/voice`, and the in-call tools our API answers.

A phone caller is waiting on every request here except the last one, so `open`, a tool and a
hand-over are short and bounded. The report and the recording go out after the line has closed
and are tried for minutes: without the report a call is settled from the carrier's facts alone,
with no transcript.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import quote

import httpx
from loguru import logger
from whyb_shared.backoff import ladder_delay_s
from whyb_shared.voice_session import (
    SESSIONS_PATH,
    CallReport,
    HandOverAsk,
    OpenSession,
    RefusedSession,
    SessionTool,
    VoiceSession,
)

from voice_worker.settings import WorkerSettings
from voice_worker.tls import shared_tls

#: The API answers `open` in well under a second. The tries after the first cover an API that is
#: restarting, for as long as a caller waits on a quiet line. Opening twice returns the same
#: session.
OPEN_TIMEOUT_S: Final = 3.0
OPEN_WAITS_S: Final = (0.2, 1.0, 2.0, 3.0)
#: An idle connection to our API is kept this long: as long as Pipecat Cloud keeps an idle copy
#: (`pipecat-docs/pipecat-cloud/guides/capacity-planning.md`, "Agent Cooldown").
KEEP_OPEN_S: Final = 300.0
#: No try starts later than this, however slowly the ones before it failed.
OPEN_PATIENCE_S: Final = 8.0
#: How long the caller hears nothing but "one moment" before the agent says it did not work.
#: Longer than our API takes to say honestly what became of a slow one (two seconds to know the
#: call and six for the business's own system, `apps/api/actions/in_call.py`): given up sooner,
#: a booking that was made is reported to the caller as one that was not.
TOOL_TIMEOUT_S: Final = 8.5
#: Longer than our API waits for the phone company (`vendor_http.REQUEST_TIMEOUT_S`) and then asks
#: it what became of a transfer it did not answer for (`voice_service.MOVED_LOOK_S`). Asked again
#: sooner, it answers "connecting" for one that then fails, and the caller is left in silence until
#: the line closes.
HAND_OVER_TIMEOUT_S: Final = 14.0
#: A hand-over is asked on `open`'s ladder. Its patience lets one more try start after a first
#: that timed out, so the caller hears "nobody could be reached" after about 30 seconds at most.
HAND_OVER_PATIENCE_S: Final = HAND_OVER_TIMEOUT_S + 1.0
#: Before a stream is closed, with the caller still on it and nothing more to say to them.
LEAVING_TIMEOUT_S: Final = 1.0
_LEAVING_TRIES: Final = 2
SO_FAR_TIMEOUT_S: Final = 5.0
REPORT_TIMEOUT_S: Final = 15.0
#: The waits between tries of the report: about five minutes in all, longer than a deploy.
REPORT_WAITS_S: Final = (0.5, 1, 2, 5, 10, 20, 40, 60, 60, 60)
#: The longest a report can take to be delivered or given up: every wait at its full step (the
#: jitter only shortens one) and every try at its timeout.
REPORT_BUDGET_S: Final = sum(REPORT_WAITS_S) + (len(REPORT_WAITS_S) + 1) * REPORT_TIMEOUT_S
RECORDING_TIMEOUT_S: Final = 90.0
RECORDING_WAITS_S: Final = (1.0, 4.0)


@dataclass(frozen=True, slots=True)
class HandOverAnswer:
    connecting: bool
    #: The carrier moves the caller once this loop has closed its stream.
    close: bool = False
    #: What to tell the caller when nobody can take them; empty when the API did not say.
    say: str = ""


#: What our API makes of this loop: `refused` is a secret that is not the console's, which would
#: turn every call away. `unknown` until it has been asked, and from an API older than the question.
ApiStanding = Literal["unknown", "ok", "refused", "unreachable"]


class ApiUnavailableError(Exception):
    """Our API did not answer, so the call has no configuration to run on."""


async def _tried[T](
    attempt: Callable[[], Awaitable[T | None]], waits: tuple[float, ...], what: str
) -> T | None:
    """`attempt` until it returns something, waiting the ladder between tries."""
    for number in range(len(waits) + 1):
        got = await attempt()
        if got is not None:
            return got
        if number < len(waits):
            await asyncio.sleep(ladder_delay_s(waits, number + 1))
    logger.bind(what=what, tries=len(waits) + 1).error("gave_up")
    return None


def _later(answered: httpx.Response) -> bool:
    """An answer that asking again can change: our API restarting or busy, and no 4xx but the two
    that say so."""
    return answered.status_code >= 500 or answered.status_code in (408, 429)


async def _while_the_caller_waits(
    send: Callable[[], Awaitable[httpx.Response]],
    waits: tuple[float, ...],
    patience_s: float,
    what: str,
) -> httpx.Response | None:
    """`send` again after a lost answer, a 5xx, a 408 or a 429, on the ladder `waits`. No try starts
    later than `patience_s` after the first, because a caller is listening to the quiet. The last
    answer comes back, None when there was none."""
    answered: httpx.Response | None = None
    give_up = time.monotonic() + patience_s
    for wait in (0.0, *waits):
        if time.monotonic() + wait > give_up:
            break
        await asyncio.sleep(wait)
        try:
            answered = await send()
        except httpx.HTTPError as exc:
            logger.bind(what=what, error=type(exc).__name__).warning("api_unanswered")
            continue
        if not _later(answered):
            break
        logger.bind(what=what, status=answered.status_code).warning("api_unanswered")
    return answered


#: One for each event loop, which a connection belongs to. The process has one loop and so one
#: client; the tests have one a test.
_kept: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    weakref.WeakKeyDictionary()
)


def _kept_client() -> httpx.AsyncClient:
    """Kept alive between calls: the handshake would be most of the time `open` takes. The
    process's and not one call's, because on Pipecat Cloud every call makes its own `ApiClient`
    (`bot.py`) in a process that takes the next call too."""
    loop = asyncio.get_running_loop()
    client = _kept.get(loop)
    if client is None or client.is_closed:
        client = _kept[loop] = httpx.AsyncClient(
            limits=httpx.Limits(max_keepalive_connections=20, keepalive_expiry=KEEP_OPEN_S),
            verify=shared_tls(),
        )
    return client


class ApiClient:
    def __init__(self, cfg: WorkerSettings, *, client: httpx.AsyncClient | None = None) -> None:
        self._base = cfg.worker_api_base_url.rstrip("/")
        self._auth = {"Authorization": f"Bearer {cfg.worker_api_token.get_secret_value()}"}
        self._own = client

    @property
    def _http(self) -> httpx.AsyncClient:
        return self._own or _kept_client()

    async def aclose(self) -> None:
        """Closes a client this one was given. The process's outlives the call."""
        if self._own is not None:
            await self._own.aclose()

    async def standing(self) -> ApiStanding:
        """Would our API take a call from this loop now? Asked between calls, so a wrong secret
        shows before a caller meets it."""
        try:
            answered = await self._http.get(
                f"{self._base}{SESSIONS_PATH}", headers=self._auth, timeout=OPEN_TIMEOUT_S
            )
        except httpx.HTTPError:
            return "unreachable"
        if answered.is_success:
            return "ok"
        if answered.status_code in (401, 403):
            return "refused"
        return "unreachable" if answered.status_code >= 500 else "unknown"

    async def open(self, request: OpenSession) -> VoiceSession | RefusedSession:
        answered = await _while_the_caller_waits(
            lambda: self._http.post(
                f"{self._base}{SESSIONS_PATH}/open",
                headers=self._auth,
                json=request.model_dump(mode="json"),
                timeout=OPEN_TIMEOUT_S,
            ),
            OPEN_WAITS_S,
            OPEN_PATIENCE_S,
            "open",
        )
        if answered is None or _later(answered):
            raise ApiUnavailableError
        if answered.status_code >= 400:
            # A claim our API did not sign, or one already used: there is no call here.
            return RefusedSession(reason=f"http_{answered.status_code}")
        body = answered.json()
        if body.get("refused"):
            return RefusedSession.model_validate(body, extra="ignore")
        # A newer API may say more than this build reads. Refusing it would drop every call for
        # as long as the two are deployed at different versions.
        return VoiceSession.model_validate(body, extra="ignore")

    async def run_tool(self, tool: SessionTool, values: Mapping[str, Any]) -> dict[str, Any]:
        """The tool's answer, or one that tells the model it did not happen."""
        failed = {
            "status": "failed",
            "say": "This did not work. Say so plainly, and never say it was done.",
        }
        try:
            answered = await self._http.post(
                tool.url,
                headers={k: v.get_secret_value() for k, v in tool.headers.items()},
                json=dict(values),
                timeout=TOOL_TIMEOUT_S,
            )
            body = answered.json() if answered.is_success else None
        except (httpx.HTTPError, ValueError) as exc:
            logger.bind(tool=tool.name, error=type(exc).__name__).warning("tool_failed")
            return failed
        if not isinstance(body, dict):
            logger.bind(tool=tool.name, status=answered.status_code).warning("tool_failed")
            return failed
        return body

    async def hand_over(self, engine_call_id: str, *, reason: str = "") -> HandOverAnswer:
        """Ask the API to move this call to the person on duty (`apps/api/worker/voice_routes`):
        200 once the carrier is moving it, 409 when nobody can take it, with what the agent says
        instead. The carrier then takes the call off our stream.

        Asked again after a lost answer, a 5xx, a 408 or a 429, because the caller may already be on
        their way and the API answers a second asking with the first one's 200. `reason` is what
        the person hears the caller wants, on a warm hand-over."""
        address = f"{self._base}{SESSIONS_PATH}/{quote(engine_call_id, safe='')}/hand-over"
        asked = HandOverAsk(reason=reason).model_dump()
        answered = await _while_the_caller_waits(
            lambda: self._http.post(
                address, json=asked, headers=self._auth, timeout=HAND_OVER_TIMEOUT_S
            ),
            OPEN_WAITS_S,
            HAND_OVER_PATIENCE_S,
            "hand_over",
        )
        if answered is None:
            return HandOverAnswer(connecting=False)
        if answered.is_success:
            close = False
            with suppress(ValueError, AttributeError):
                close = bool(answered.json().get("close"))
            return HandOverAnswer(connecting=True, close=close)
        logger.bind(status=answered.status_code).warning("hand_over_refused")
        say = ""
        if answered.status_code == 409:
            with suppress(ValueError, AttributeError):
                say = str(answered.json().get("say") or "")
        return HandOverAnswer(connecting=False, say=say)

    async def leaving(self, engine_call_id: str, part: int) -> None:
        """Say that this stream is about to be closed on purpose. Unsaid, the phone company connects
        the caller again after a goodbye, so it is tried twice; an API that has no such question
        never does that."""
        await self._before_closing("leaving", engine_call_id, part)

    async def cannot_begin(self, engine_call_id: str, part: int) -> None:
        """Say that this call could not be begun, so its caller is put through to their business
        and not to another stream that fails alike. An older API has no such question, and has the
        caller connected again."""
        await self._before_closing("cannot-begin", engine_call_id, part)

    async def _before_closing(self, what: str, engine_call_id: str, part: int) -> None:
        address = f"{self._base}{SESSIONS_PATH}/{quote(engine_call_id, safe='')}/{what}"
        for _ in range(_LEAVING_TRIES):
            try:
                answered = await self._http.post(
                    address, params={"part": part}, headers=self._auth, timeout=LEAVING_TIMEOUT_S
                )
            except httpx.HTTPError as exc:
                logger.bind(what=what, error=type(exc).__name__).warning("leaving_unsaid")
                continue
            if not _later(answered):
                return
            logger.bind(what=what, status=answered.status_code).warning("leaving_unsaid")

    async def so_far(self, report: CallReport) -> bool:
        """Keep what has been said until now. Tried once: the next one says it again. False from an
        API that takes none."""
        address = f"{self._base}{SESSIONS_PATH}/{quote(report.engine_call_id, safe='')}/so-far"
        try:
            answered = await self._http.post(
                address,
                headers={**self._auth, "Content-Type": "application/json"},
                content=report.model_dump_json(),
                timeout=SO_FAR_TIMEOUT_S,
            )
        except httpx.HTTPError as exc:
            logger.bind(error=type(exc).__name__).warning("so_far_unsaid")
            return True
        return answered.status_code not in (404, 405)

    async def report(self, report: CallReport) -> bool:
        """Deliver the call's one report. `end` is idempotent, so a try whose answer was lost
        is safe to repeat."""
        address = f"{self._base}{SESSIONS_PATH}/{quote(report.engine_call_id, safe='')}/end"
        body = report.model_dump_json()

        async def attempt() -> Literal["taken", "refused"] | None:
            try:
                answered = await self._http.post(
                    address,
                    headers={**self._auth, "Content-Type": "application/json"},
                    content=body,
                    timeout=REPORT_TIMEOUT_S,
                )
            except httpx.HTTPError as exc:
                logger.bind(error=type(exc).__name__).warning("report_failed")
                return None
            if answered.is_success:
                return "taken"
            if not _later(answered):
                logger.bind(status=answered.status_code).error("report_refused")
                return "refused"
            logger.bind(status=answered.status_code).warning("report_failed")
            return None

        return await _tried(attempt, REPORT_WAITS_S, "report") == "taken"

    async def recording_so_far(self, address: str, into: Path) -> bool | None:
        """The audio of this call that is already put away, written to `into`. False when there
        is none, None when the store could not say."""

        async def attempt() -> Literal["here", "none"] | None:
            try:
                async with self._http.stream(
                    "GET", address, timeout=RECORDING_TIMEOUT_S
                ) as answered:
                    if answered.status_code == 404:
                        return "none"
                    if not answered.is_success:
                        logger.bind(status=answered.status_code).warning("recording_unread")
                        return None
                    with into.open("wb") as audio:
                        async for chunk in answered.aiter_bytes(1 << 16):
                            await asyncio.to_thread(audio.write, chunk)
            except httpx.HTTPError as exc:
                logger.bind(error=type(exc).__name__).warning("recording_unread")
                return None
            return "here"

        found = await _tried(attempt, RECORDING_WAITS_S, "recording_so_far")
        return None if found is None else found == "here"

    async def put_recording(self, address: str, path: Path) -> bool:
        """Upload the call's audio to the address the API signed for it."""
        size = (await asyncio.to_thread(path.stat)).st_size

        async def attempt() -> Literal[True] | None:
            async def body() -> AsyncIterator[bytes]:
                with path.open("rb") as audio:
                    while chunk := await asyncio.to_thread(audio.read, 1 << 16):
                        yield chunk

            try:
                answered = await self._http.put(
                    address,
                    content=body(),
                    headers={"Content-Type": "audio/wav", "Content-Length": str(size)},
                    timeout=RECORDING_TIMEOUT_S,
                )
            except httpx.HTTPError as exc:
                logger.bind(error=type(exc).__name__).warning("recording_failed")
                return None
            if not answered.is_success:
                logger.bind(status=answered.status_code).warning("recording_failed")
            return True if answered.is_success else None

        return await _tried(attempt, RECORDING_WAITS_S, "recording") is not None


__all__ = ["ApiClient", "ApiUnavailableError", "HandOverAnswer"]
