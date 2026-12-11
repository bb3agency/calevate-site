"""The call loop on Pipecat Cloud: its base image imports this file and calls `bot` per call.

One process carries one call there, so there is no cap and no drain here; the platform's own
scaling is both (`own-loop-findings/2026-12-02/pipecat/pipecat-cloud_fundamentals_scaling.md`).
The report is delivered before `bot` returns, because the instance may be stopped after it.

A session started on the generic WebSocket with a `measure` body is the delay measure, not a
call (`voice_worker/measure.py`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from voice_worker.api_client import ApiClient
from voice_worker.call import settle, talk
from voice_worker.logs import set_up_logging
from voice_worker.measure import is_measure, measure_for_a_client
from voice_worker.settings import settings
from voice_worker.warm_up import warm_up

if TYPE_CHECKING:
    from pipecat.runner.types import WebSocketRunnerArguments

# While the instance is being made ready, before it is given a call.
warm_up()


async def bot(runner_args: WebSocketRunnerArguments) -> None:
    cfg = settings()
    # Again on every call: the base image puts its own log handlers back, and they print what
    # was said.
    set_up_logging(cfg.log_level)
    if is_measure(runner_args.body):
        await measure_for_a_client(runner_args.websocket, runner_args.body, cfg)
        return
    api = ApiClient(cfg)
    try:
        call = await talk(runner_args.websocket, runner_args.body, cfg, api)
        if call is not None:
            await settle(call, api)
    finally:
        await api.aclose()
