"""The call loop on Pipecat Cloud: its base image imports this file and calls `bot` per call.

One process carries one call there, so there is no cap and no drain here; the platform's own
scaling is both (`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/fundamentals/
scaling.md:25-31`). The report is delivered before `bot` returns, because the instance may be
stopped after it.

Plivo's stream arrives on the generic endpoint (`apps/api/reliability/call_claims.
stream_address`), which relays Plivo's messages untouched and hands `?body=` over decoded as
`runner_args.body` (`.../pipecat-cloud/guides/generic-websocket.md:58-64`). So the platform
parses nothing of Plivo's here: `talk` reads Plivo's `start` and frames the audio with our own
Plivo serializer (`voice_worker/carrier.py`), exactly as on our own server.

A session started on the generic WebSocket with a `measure` body is the delay measure, not a
call (`voice_worker/measure.py`), and one with a `warm` body only starts this copy before a call
comes (`voice_worker/knock.py`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from voice_worker.api_client import ApiClient
from voice_worker.call import settle, talk
from voice_worker.knock import answer_a_knock
from voice_worker.logs import set_up_logging
from voice_worker.measure import is_measure, measure_for_a_client
from voice_worker.settings import settings
from voice_worker.warm_up import warm_up
from whyb_shared.loop_knock import is_knock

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
        if is_knock(runner_args.body):
            await answer_a_knock(runner_args.websocket, runner_args.body, cfg, api)
            return
        call = await talk(runner_args.websocket, runner_args.body, cfg, api)
        if call is not None:
            await settle(call, api)
    finally:
        await api.aclose()
