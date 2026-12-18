"""The call loop on our own server: many calls in one process.

    python serve.py          listens on PORT (default 8080)

`/ws/plivo` and `/ws/exotel` take carriers' audio streams, on the same paths Pipecat Cloud's
gateway serves, so the address our API hands a carrier differs only in its host. `/healthz`
says whether it takes calls and whether our API takes this loop's secret, and answers 503 once the
process is stopping. How many calls are on it says only to whoever holds that secret.

STOPPING. The first SIGTERM refuses new calls and lets the ones on finish, for up to
`DRAIN_SECONDS`; calls still on then are left to the next process where the phone company can
connect them again, and told goodbye where it cannot. The process leaves when the last report
has been delivered or given up, which takes at most `call.SETTLE_BUDGET_S` after the last call.
Whatever stops it must wait longer than all of that (`compose.voice.yml`). A second SIGTERM
changes nothing: it is how `docker compose up` replaces a container that is already draining, and
it would otherwise end the calls and lose the reports a deploy waited for. A second SIGINT, a
person at a terminal, ends it at once.

STUCK. Docker restarts a process that ends and never one that hangs, so a thread ends this one when
its event loop has not turned for `_STUCK_S`.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import signal
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from types import FrameType
from typing import Any, Final

import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket
from loguru import logger
from voice_worker.api_client import ApiClient, ApiStanding
from voice_worker.call import SETTLE_BUDGET_S, Call, settle, talk
from voice_worker.logs import set_up_logging
from voice_worker.recorder import clear_left_over_audio
from voice_worker.settings import WorkerSettings, settings
from voice_worker.warm_up import warm_up

#: After the drain: time for a goodbye. The reports behind it have `SETTLE_BUDGET_S`.
_LAST_CALLS_S: Final = 20.0
#: The carrier's own close code for "try again later".
_BUSY: Final = 1013
#: Sockets open at once that are not calls yet. Anybody can open one, and a call takes its place
#: among `max_calls` only once our API has said it is one, so this is the memory they may hold and
#: never the room for callers.
_MOST_STRANGERS: Final = 500
#: Between two askings of whether our API takes this loop's secret.
_STANDING_EVERY_S: Final = 60.0
#: While the answer is not yes, so a secret just corrected is not still called wrong for a minute.
_STANDING_AGAIN_S: Final = 5.0
#: A carrier gives up on a silent stream within the minute, so calls held by a process this stuck
#: are lost already and only the next ones can be saved.
_STUCK_S: Final = 30.0


class Board:
    """What this process is carrying."""

    def __init__(self, max_calls: int) -> None:
        self.max_calls = max_calls
        self.sockets = 0
        self.settling = 0
        self.refused = 0
        self.draining = False
        self.api: ApiStanding = "unknown"
        self.live: set[Call] = set()
        #: Calls with a place, our API asked about them or not yet.
        self.calls = 0

    def take_place(self) -> bool:
        """A place for a call that has just arrived. A socket that never says a carrier's first
        words asks for none, and one that names a call that is not ours has it for as long as our
        API takes to say so: ten silent strangers would otherwise be a full loop."""
        if self.calls >= self.max_calls:
            self.refused += 1
            return False
        self.calls += 1
        return True

    @property
    def full(self) -> bool:
        return (
            self.draining
            or self.calls >= self.max_calls
            or self.sockets - self.calls >= _MOST_STRANGERS
        )

    def facts(self) -> dict[str, Any]:
        return {
            "status": "draining" if self.draining else "ok",
            "calls": self.calls,
            "max_calls": self.max_calls,
            "full": self.full,
            "refused": self.refused,
            "reports_pending": self.settling,
            "api": self.api,
        }


class Watchdog(threading.Thread):
    """Ends the process when the event loop stops turning."""

    def __init__(
        self,
        *,
        stuck_s: float = _STUCK_S,
        look_every_s: float = 5.0,
        give_up: Callable[[int], None] = os._exit,
    ) -> None:
        super().__init__(name="watchdog", daemon=True)
        self._stuck_s = stuck_s
        self._look_every_s = look_every_s
        self._give_up = give_up
        self._beat = time.monotonic()
        self._over = threading.Event()

    async def beat(self) -> None:
        while True:
            self._beat = time.monotonic()
            await asyncio.sleep(1)

    def stop(self) -> None:
        self._over.set()

    def run(self) -> None:
        late = 0
        while not self._over.wait(self._look_every_s):
            # Twice, because a machine that was paused wakes this thread before the loop can beat.
            late = late + 1 if time.monotonic() - self._beat > self._stuck_s else 0
            if late >= 2:
                logger.bind(seconds=round(time.monotonic() - self._beat)).error("loop_stuck")
                self._give_up(1)
                return


async def _watch_standing(board: Board, client: ApiClient) -> None:
    """One question our API did not answer is asked again before it is believed: callers are turned
    away on the strength of it, and a call rides out an API that restarts (`ApiClient.open`)."""
    missed = False
    while True:
        standing = await client.standing()
        missed = standing == "unreachable" and board.api == "ok" and not missed
        if missed:
            await asyncio.sleep(_STANDING_AGAIN_S)
            continue
        if standing != board.api:
            log = logger.bind(api=standing)
            (log.info if standing == "ok" else log.warning)("api_standing")
        board.api = standing
        await asyncio.sleep(_STANDING_EVERY_S if standing == "ok" else _STANDING_AGAIN_S)


def build_app(cfg: WorkerSettings, board: Board, *, api: ApiClient | None = None) -> FastAPI:
    client = api or ApiClient(cfg)
    ours = f"Bearer {cfg.worker_api_token.get_secret_value()}".encode()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        watchdog = Watchdog()
        watchdog.start()
        tasks = [
            asyncio.create_task(watchdog.beat()),
            asyncio.create_task(_watch_standing(board, client)),
        ]
        yield
        watchdog.stop()
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await client.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz(request: Request, response: Response) -> dict[str, Any]:
        if board.draining:
            response.status_code = 503
        facts = board.facts()
        presented = request.headers.get("authorization", "").encode()
        if hmac.compare_digest(presented, ours):
            return facts
        return {name: facts[name] for name in ("status", "api")}

    async def take(websocket: WebSocket) -> None:
        if board.full:
            # Refused before the socket is accepted, so the carrier sees a failed connection
            # and not a call that goes quiet.
            board.refused += 1
            logger.bind(calls=board.calls, sockets=board.sockets).warning("call_refused_full")
            await websocket.close(code=_BUSY)
            return
        board.sockets += 1
        call: Call | None = None
        taken: list[Call] = []
        placed = False

        def arrived() -> bool:
            nonlocal placed
            placed = board.take_place()
            return placed

        def connected(opened: Call) -> None:
            taken.append(opened)
            board.live.add(opened)

        try:
            await websocket.accept()
            call = await talk(
                websocket,
                websocket.query_params.get("body"),
                cfg,
                client,
                on_arrived=arrived,
                on_connected=connected,
                sees_the_carrier=True,
            )
        finally:
            board.sockets -= 1
            board.calls -= placed
            # However it ended: a call left here would hold a caller's place for ever.
            board.live.difference_update(taken)
        if call is None:
            return
        board.settling += 1
        try:
            await settle(call, client)
        finally:
            board.settling -= 1

    app.add_api_websocket_route("/ws/plivo", take)
    app.add_api_websocket_route("/ws/exotel", take)
    return app


class DrainingServer(uvicorn.Server):
    """Uvicorn closes every socket the moment it is told to stop; a phone call is a socket."""

    def __init__(self, config: uvicorn.Config, board: Board, drain_s: float) -> None:
        super().__init__(config)
        self._board = board
        self._drain_s = drain_s
        self._drain_task: asyncio.Task[None] | None = None

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if self._board.draining:
            if sig == signal.SIGINT:
                super().handle_exit(sig, frame)
            else:
                # Logged from the loop: a signal handler that takes the logger's lock can find
                # it held by the code it interrupted.
                asyncio.get_running_loop().call_soon_threadsafe(self._asked_again)
            return
        self._board.draining = True
        asyncio.get_running_loop().call_soon_threadsafe(self._begin)

    def _asked_again(self) -> None:
        board = self._board
        logger.bind(calls=board.sockets, reports_pending=board.settling).info("already_draining")

    def _begin(self) -> None:
        self._drain_task = asyncio.get_running_loop().create_task(self._drain())

    async def _until(self, done: Any, limit_s: float) -> None:
        for _ in range(int(limit_s / 0.1)):
            if done():
                return
            await asyncio.sleep(0.1)

    async def _drain(self) -> None:
        board = self._board
        logger.bind(calls=board.sockets, seconds=self._drain_s).info("draining")
        await self._until(lambda: not board.sockets, self._drain_s)
        await asyncio.gather(
            *(call.leave() for call in list(board.live)),
            # One that cannot be ended must not keep the process from ending the rest.
            return_exceptions=True,
        )
        await self._until(lambda: not board.sockets, _LAST_CALLS_S)
        await self._until(lambda: not board.settling, SETTLE_BUDGET_S)
        logger.bind(calls=board.sockets, reports_pending=board.settling).info("drained")
        self.should_exit = True


def make_server(cfg: WorkerSettings) -> DrainingServer:
    board = Board(cfg.max_calls)
    config = uvicorn.Config(
        build_app(cfg, board),
        host=cfg.host,
        port=cfg.port,
        log_config=None,
        access_log=False,
        # A carrier that answers no ping is not a dead line: the caller's own audio is the
        # proof of one, and `manners.STREAM_LOST_S` is the judge.
        ws_ping_interval=None,
        ws_max_size=1 << 20,
        timeout_graceful_shutdown=5,
    )
    return DrainingServer(config, board, cfg.drain_seconds)


def main() -> None:
    cfg = settings()
    set_up_logging(cfg.log_level)
    clear_left_over_audio()
    warm_up()
    server = make_server(cfg)
    logger.bind(max_calls=cfg.max_calls).info("listening")
    server.run()


if __name__ == "__main__":
    # By its own name, so its records are known as ours (`voice_worker/logs.py`).
    from serve import main as run

    run()

__all__ = ["Board", "DrainingServer", "Watchdog", "build_app", "main", "make_server"]
