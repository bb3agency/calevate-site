"""Runs an agent's saved test cases against the LIVE agent (`apps/api/teach/test_cases.py`).

Each test is one conversation in the test chat on our own model (`agents/own_stack_chat`):
its caller lines are sent in order with the session carried between them, and the agent's
replies are stored on the test for the owner to compare with what they expected. A pause
separates messages so one run's turns do not arrive at our model as a burst.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text

from apps.api.agents.own_stack_chat import OwnStackChat, chat_engine
from apps.api.agents.paid_test_calls import agent_test_ref
from apps.api.agents.test_conversations import can_be_tested
from apps.api.agents.test_window import send_test_message
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session
from apps.api.engine import acting_for, engine_for, get_engine
from apps.api.engine.hosted_platform import hosted_agent_limits
from apps.api.teach.test_cases import RUN_CASES_JOB, queue_run
from apps.workers.agent_test_conversations import PAUSE_S

log = get_logger(__name__)

JOB_NAME: Final = RUN_CASES_JOB


async def _pause() -> None:
    await asyncio.sleep(PAUSE_S)


async def _store(
    tenant_id: UUID,
    case_id: UUID,
    *,
    result: list[dict[str, Any]] | None,
    error: str | None,
    version: int | None,
) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agent_test_cases SET status = 'idle', "
                "last_result = COALESCE(CAST(:result AS jsonb), last_result), "
                "last_error = :error, last_run_at = now(), last_prompt_version = :version, "
                "updated_at = now() WHERE id = :id AND status = 'running'"
            ),
            {
                "id": case_id,
                "result": json.dumps(result) if result is not None else None,
                "error": error,
                "version": version,
            },
        )


async def run_case_lines(
    engine: OwnStackChat,
    ref: str,
    lines: list[str],
    *,
    agent_id: UUID,
    knowledge_tool: str | None,
    pause: Any,
    stop_at: float | None = None,
) -> list[dict[str, Any]]:
    """Send each line in one conversation; answer what the agent said to each. With `stop_at`
    (a `time.monotonic()` instant) no line is sent after it, so a long test stores what it
    reached instead of being killed at the job limit with nothing stored."""
    session: str | None = None
    turns: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        if stop_at is not None and time.monotonic() >= stop_at:
            break
        if index:
            await pause()
        turn = await send_test_message(
            engine, agent_id=agent_id, engine_agent_ref=ref, message=line, session=session
        )
        session = turn.session or session
        turns.append(
            {
                "said": line,
                "reply": turn.reply,
                "looked_up_knowledge": knowledge_tool is not None and knowledge_tool in turn.tools,
                "cut_short": turn.failed_part_way,
            }
        )
    return turns


#: ONE test per job. A test is up to `MAX_CASE_LINES` lines a `PAUSE_S` apart plus the
#: replies; twenty tests in one job ran past the 300 s job limit, which arq does not retry,
#: and every test not yet stored stayed `running`. Each job runs the oldest queued test and
#: queues the next job while any remain.
#:
#: A twenty-line test usually takes about three minutes; slow replies could take it past the
#: job limit, so no line is sent after `RUN_BUDGET_S` and the test is stored with the replies it
#: reached and `last_error = 'too_long'`.
RUN_BUDGET_S: Final = 240.0
TOO_LONG: Final = "too_long"
_CLAIM_ONE: Final = (
    "UPDATE agent_test_cases SET status = 'running', updated_at = now() WHERE id = ("
    "SELECT id FROM agent_test_cases WHERE agent_id = :aid AND status = 'queued' "
    "ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id, caller_lines"
)


async def _queue_next(tenant_id: UUID, agent_id: UUID) -> None:
    async with tenant_session(tenant_id) as session:
        waiting = (
            await session.execute(
                text(
                    "SELECT 1 FROM agent_test_cases WHERE agent_id = :aid "
                    "AND status = 'queued' LIMIT 1"
                ),
                {"aid": agent_id},
            )
        ).first()
        if waiting is not None:
            # `chained`: this job sent a message moments ago, so the next one pauses first.
            await queue_run(session, tenant_id=tenant_id, agent_id=agent_id, chained=True)


async def run_agent_test_cases(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    engine = get_engine()
    async with tenant_session(tenant_id) as session:
        agent = (
            await session.execute(
                text(
                    "SELECT a.engine_agent_ref, pv.version, a.status FROM agents a "
                    "LEFT JOIN prompt_versions pv ON pv.id = a.live_prompt_id WHERE a.id = :aid"
                ),
                {"aid": agent_id},
            )
        ).first()
        version = int(agent[1]) if agent is not None and agent[1] is not None else None
        if agent is not None and agent[0] is not None:
            # Where the agent is, which after an engine switch may not be the selected one yet.
            with acting_for(str(agent[0])):
                engine = get_engine()
        tried_on = chat_engine(engine)
        # An engine agent of a retired engine (C2) holds no prompt anyone can read back.
        retired = agent is not None and agent[0] is not None and engine_for(str(agent[0])) is None
        if agent is None or retired or not can_be_tested(agent[0], agent[2]) or tried_on is None:
            # Nothing can run: every queued test is told so at once.
            unavailable = (
                await session.execute(
                    text(
                        "UPDATE agent_test_cases SET status = 'idle', last_error = 'unavailable', "
                        "last_run_at = now(), last_prompt_version = :version, updated_at = now() "
                        "WHERE agent_id = :aid AND status = 'queued' RETURNING id"
                    ),
                    {"aid": agent_id, "version": version},
                )
            ).all()
            return "unavailable" if unavailable else "nothing_queued"
        cases = (await session.execute(text(_CLAIM_ONE), {"aid": agent_id})).all()
    if not cases:
        return "nothing_queued"
    try:
        ref = await agent_test_ref(
            tenant_id=tenant_id,
            agent_id=agent_id,
            own_ref=None if agent[0] is None else str(agent[0]),
        )
    except ProblemError as exc:
        # The test copy could not be readied (a call on it, the agreements): the claimed test
        # says so, and the owner runs it again.
        log.warning(
            "agent_test_case_copy_refused", extra={"agent_id": str(agent_id), "reason": exc.code}
        )
        for case_id, _lines in cases:
            await _store(tenant_id, case_id, result=None, error=exc.code, version=version)
        await _queue_next(tenant_id, agent_id)
        return "copy_refused"
    knowledge_tool = hosted_agent_limits(engine).knowledge_tool
    if payload.get("chained"):
        await _pause()
    stop_at = time.monotonic() + RUN_BUDGET_S
    for case_id, lines in cases:
        try:
            turns = await run_case_lines(
                tried_on,
                ref,
                [str(line) for line in lines],
                agent_id=agent_id,
                knowledge_tool=knowledge_tool,
                pause=_pause,
                stop_at=stop_at,
            )
        except ProblemError as exc:
            log.warning(
                "agent_test_case_failed", extra={"case_id": str(case_id), "reason": exc.code}
            )
            await _store(tenant_id, case_id, result=None, error=exc.code, version=version)
            continue
        except Exception:
            log.exception("agent_test_case_crashed", extra={"case_id": str(case_id)})
            await _store(tenant_id, case_id, result=None, error="crashed", version=version)
            continue
        short = len(turns) < len(lines)
        await _store(
            tenant_id, case_id, result=turns, error=TOO_LONG if short else None, version=version
        )
    await _queue_next(tenant_id, agent_id)
    log.info("agent_test_cases_done", extra={"agent_id": str(agent_id), "cases": len(cases)})
    return "done"


__all__ = ["JOB_NAME", "run_agent_test_cases", "run_case_lines"]
