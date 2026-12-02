"""The call loop on our own server: many calls in one process.

    python serve.py          listens on PORT (default 8080)

`/ws/plivo` and `/ws/exotel` take carriers' audio streams, on the same paths Pipecat Cloud's
gateway serves, so the address our API hands a carrier differs only in its host. `/healthz`
says how many calls are on and answers 503 once the process is stopping.

STOPPING. The first SIGTERM refuses new calls and lets the ones on finish, for up to
`DRAIN_SECONDS`; calls still on then are told goodbye. The process leaves when the last report
has been delivered. Whatever stops it must wait longer than that (`compose.voice.yml`).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import FrameType
from typing import Any, Final

import uvicorn
from fastapi import FastAPI, Response, WebSocket
from loguru import logger
from voice_worker.api_client import ApiClient
from voice_worker.call import Call, settle, talk
from voice_worker.logs import set_up_logging
from voice_worker.recorder import clear_left_over_audio
from voice_worker.settings import WorkerSettings, settings
from voice_worker.warm_up import warm_up

#: After the drain: time for a goodbye and for the reports behind it.
_LAST_CALLS_S: Final = 20.0
_LAST_REPORTS_S: Final = 60.0
#: The carrier's own close code for "try again later".
_BUSY: Final = 1013


class Board:
    """What this process is carrying."""

    def __init__(self, max_calls: int) -> None:
        self.max_calls = max_calls
        self.sockets = 0
        self.settling = 0
        self.refused = 0
        self.draining = False
        self.live: set[Call] = set()

    @property
    def full(self) -> bool:
        return self.draining or self.sockets >= self.max_calls

    def facts(self) -> dict[str, Any]:
        return {
            "status": "draining" if self.draining else "ok",
            "calls": self.sockets,
            "max_calls": self.max_calls,
            "full": self.full,
            "refused": self.refused,
            "reports_pending": self.settling,
        }


def build_app(cfg: WorkerSettings, board: Board, *, api: ApiClient | None = None) -> FastAPI:
    client = api or ApiClient(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await client.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz(response: Response) -> dict[str, Any]:
        if board.draining:
            response.status_code = 503
        return board.facts()

    async def take(websocket: WebSocket) -> None:
        if board.full:
            # Refused before the socket is accepted, so the carrier sees a failed connection
            # and not a call that goes quiet.
            board.refused += 1
            logger.bind(calls=board.sockets).warning("call_refused_full")
            await websocket.close(code=_BUSY)
            return
        board.sockets += 1
        call: Call | None = None
        try:
            await websocket.accept()
            call = await talk(
                websocket,
                websocket.query_params.get("body"),
                cfg,
                client,
                on_connected=board.live.add,
            )
        finally:
            board.sockets -= 1
            if call is not None:
                board.live.discard(call)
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
            # Asked twice: whoever is asking cannot wait.
            super().handle_exit(sig, frame)
            return
        self._board.draining = True
        asyncio.get_running_loop().call_soon_threadsafe(self._begin)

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
        for call in list(board.live):
            await call.conductor.finish("shut_down", "trouble")
        await self._until(lambda: not board.sockets, _LAST_CALLS_S)
        await self._until(lambda: not board.settling, _LAST_REPORTS_S)
        logger.bind(calls=board.sockets, reports_pending=board.settling).info("drained")
        self.should_exit = True


def make_server(cfg: WorkerSettings, host: str, port: int) -> DrainingServer:
    board = Board(cfg.max_calls)
    config = uvicorn.Config(
        build_app(cfg, board),
        host=host,
        port=port,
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
    server = make_server(cfg, os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", 8080)))
    logger.bind(max_calls=cfg.max_calls).info("listening")
    server.run()


if __name__ == "__main__":
    # By its own name, so its records are known as ours (`voice_worker/logs.py`).
    from serve import main as run

    run()

__all__ = ["Board", "DrainingServer", "build_app", "main", "make_server"]
