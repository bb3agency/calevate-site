"""A phone company's callback whose job gave up can be re-sent and run again.

The receiver keys a carrier callback's job on the call and what the callback says
(`carrier_routes._take_in`), and when the job stops its worker marks the inbox row failed so
the phone company's re-send is re-claimed. arq refuses an id whose result key it still keeps,
so with the worker-wide hour of `keep_result` that re-send was claimed and never run
(`webhook_claimed_without_job`).
"""

from __future__ import annotations

import uuid
from typing import Any

from apps.api.core.queue import get_queue, job_id_for, redis_settings
from apps.workers.settings import FUNCTIONS, WorkerSettings
from arq.worker import Worker, func

JOB = "settle_carrier_event"


def test_the_carrier_job_keeps_no_result() -> None:
    registered = {f.name: f for f in map(func, FUNCTIONS)}[JOB]
    assert registered.keep_result_s == 0


async def test_a_failed_run_does_not_refuse_the_re_sent_callback() -> None:
    runs = 0

    async def failing_once(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
        nonlocal runs
        runs += 1
        if runs == 1:
            raise RuntimeError("the database did not answer")
        return "ok"

    registered = {f.name: f for f in map(func, FUNCTIONS)}[JOB]
    queue_name = f"arq:test-carrier-{uuid.uuid4().hex[:8]}"
    worker = Worker(
        functions=[func(failing_once, name=JOB, keep_result=registered.keep_result_s)],
        redis_settings=redis_settings(),
        queue_name=queue_name,
        keep_result=WorkerSettings.keep_result,
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
        ctx={},
    )
    redis = await get_queue()
    job_id = job_id_for(JOB, "pipecat", f"plivo:{uuid.uuid4()}", "over:completed")
    try:
        assert await redis.enqueue_job(JOB, {}, _job_id=job_id, _queue_name=queue_name)
        await worker.main()
        again = await redis.enqueue_job(JOB, {}, _job_id=job_id, _queue_name=queue_name)
        assert again is not None, "the failed run's kept result refused the re-send"
        await worker.main()
    finally:
        await worker.close()
    assert runs == 2
