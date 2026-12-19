"""A session on Pipecat Cloud that carries no call: it starts this copy before one comes
(`whyb_shared.loop_knock`)."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from typing import Any, Final

from fastapi import WebSocket, WebSocketDisconnect
from loguru import logger
from whyb_shared.loop_knock import API_SAID, AWAKE, START_LIMIT_S, is_ours

from voice_worker.api_client import ApiClient
from voice_worker.settings import WorkerSettings

#: Whoever knocks for several copies holds each until the last has started, or the same copy would
#: answer for them all.
_HOLD_S: Final = START_LIMIT_S + 10.0


async def answer_a_knock(
    websocket: WebSocket, body: Any, cfg: WorkerSettings, api: ApiClient
) -> None:
    ours = is_ours(body, cfg.worker_api_token.get_secret_value())
    logger.bind(ours=ours).info("knocked")
    with suppress(WebSocketDisconnect, RuntimeError):
        await websocket.send_text(json.dumps({"event": AWAKE, "ours": ours}))
        if ours:
            said = await api.standing()
            await websocket.send_text(json.dumps({"event": API_SAID, "said": said}))
            with suppress(TimeoutError):
                async with asyncio.timeout(_HOLD_S):
                    while True:
                        await websocket.receive_text()
        await websocket.close()


__all__ = ["answer_a_knock"]
