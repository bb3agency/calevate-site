"""A signed engine event whose job gave up can be re-sent and run again.

The receiver keys each signed event's job on the event (`webhook_routes._signed_job_id`), and
when the job stops its worker marks the inbox row failed so the vendor console's re-send is
re-claimed — the step the `engine_optout_abandoned` alarm asks an operator to take. arq refuses
an id whose result key it still keeps, so with the worker-wide hour of `keep_result` that
re-send was claimed and never run (`webhook_claimed_without_job`). These events have no poller
behind them: an opt-out never filed is a person who may be rung again.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.core.queue import get_queue, job_id_for, redis_settings
from apps.workers.settings import FUNCTIONS, WorkerSettings
from arq.worker import Worker, func

SIGNED_EVENT_JOBS = (
    "ingest_engine_event",
    "ingest_engine_opt_out",
    "ingest_engine_notice",
    "ingest_engine_problem",
    "ingest_engine_workspace_event",
)


def _registered(job: str) -> Any:
    return {f.name: f for f in map(func, FUNCTIONS)}[job]


@pytest.mark.parametrize("job", SIGNED_EVENT_JOBS)
async def test_a_failed_run_does_not_refuse_the_re_send(job: str) -> None:
    runs = 0

    async def failing_once(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
        nonlocal runs
        runs += 1
        if runs == 1:
            raise RuntimeError("the vendor did not answer")
        return "ok"

    queue_name = f"arq:test-signed-{uuid.uuid4().hex[:8]}"
    worker = Worker(
        functions=[func(failing_once, name=job, keep_result=_registered(job).keep_result_s)],
        redis_settings=redis_settings(),
        queue_name=queue_name,
        keep_result=WorkerSettings.keep_result,
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
        ctx={},
    )
    redis = await get_queue()
    job_id = job_id_for(job, "thinnest", f"evt_{uuid.uuid4().hex}")
    try:
        assert await redis.enqueue_job(job, {}, _job_id=job_id, _queue_name=queue_name)
        await worker.main()
        again = await redis.enqueue_job(job, {}, _job_id=job_id, _queue_name=queue_name)
        assert again is not None, "the failed run's kept result refused the re-send"
        await worker.main()
    finally:
        await worker.close()
    assert runs == 2
