"""Finish a client's slow in-call write after the agent has already moved on (D-700).

`actions/in_call.run_in_call_action` acknowledges a CRM push or a sheet row at once — the
caller does not need to hear the result — and enqueues this. It runs the SAME executor the
in-call door runs (`actions/execution.execute_action`, source `background`), so the action
behaves the same however it is reached.

THE CALLER'S NUMBER is not in the payload: it is read back from our `calls` row by the
engine's call id (`execution.caller_of_call`), which the in-call door made sure exists.

RETRIES. A transient failure (the vendor rate-limited us, timed out, or answered 5xx) is
retried with `arq.Retry` — a plain raise is terminal under arq — and a last failure alarms.
Both writes are safe to repeat: a sheet row is keyed by the call, a CRM record by the phone.
A refusal (no credential, the sheet is not shared) is not retried: it is the client's to fix
and their Needs-attention queue shows it.

HARD RULE 6: ids, kinds and outcome codes only.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from arq import Retry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.backoff import ladder_delay_s

from apps.api.actions.execution import (
    CallFacts,
    caller_of_call,
    execute_action,
    may_have_acted,
)
from apps.api.actions.schema import ParamSpec, lead_field_key
from apps.api.actions.service import LoadedTool, actions_enabled, get_tool, list_tools
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.redis import get_redis
from apps.api.db.session import tenant_session

log = get_logger(__name__)

#: Seconds before each retry, indexed by the attempt that just failed.
RETRY_BACKOFF_S: Final[tuple[float, ...]] = (10.0, 60.0)
#: Outcomes worth another attempt: the vendor was slow, busy or broken, not refusing us.
#: The httpx names are the transport failures `execute_action` reports by type: a timeout,
#: a connection that could not be made or was dropped mid-exchange, or a full pool.
_TRANSIENT_PREFIXES: Final = (
    "http_5",
    # Another save of the same call's sheet row was still running.
    "sheet_busy",
    "timeout",
    "unreachable",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
    "ConnectTimeout",
    "ConnectError",
    "ReadError",
    "WriteError",
    "RemoteProtocolError",
)
_TRANSIENT_CODES: Final = frozenset({"crm_error", "sheet_error", "auth_unavailable"})


def _transient(status: str, payload: dict[str, Any]) -> bool:
    if status.startswith(_TRANSIENT_PREFIXES):
        return True
    code = payload.get("status_code")
    return status in _TRANSIENT_CODES and (code == 429 or (isinstance(code, int) and code >= 500))


async def run_client_action(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    tool_id = UUID(str(payload["tool_id"]))
    call_ref = str(payload.get("call_ref") or "")
    raw_args = payload.get("args")
    args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, dict) else {}
    attempt = job_try(ctx)
    ids = {"tenant_id": str(tenant_id), "tool_id": str(tool_id)}
    async with tenant_session(tenant_id) as session:
        tool = await get_tool(session, tool_id=tool_id)
        if tool is None:
            log.info("client_action_background_tool_gone", extra=ids)
            return "tool_gone"
        facts = await caller_of_call(session, engine_call_id=call_ref) or CallFacts(
            call_ref=call_ref, caller_e164=None
        )
        result = await execute_action(
            session, tool=tool, received=args, source="background", call=facts
        )
    if result.ok:
        return result.status
    if _transient(result.status, result.payload):
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
        alert(
            "WORKER_TERMINAL",
            "client_action_not_completed",
            detail=(
                f"a client's in-call {tool.kind} write failed {attempt} time(s) "
                f"(last outcome {result.status}); the caller was told it was noted. Check the "
                "client's connection on their Connections screen."
            ),
            **ids,
        )
    log.info("client_action_background_refused", extra={**ids, "status": result.status})
    return result.status


#: The ARQ job that runs an agent's after-call actions for one finished call.
AFTER_CALL_ACTIONS_JOB: Final = "run_after_call_actions"


async def _reading_owed(session: AsyncSession, call_id: UUID) -> bool:
    """Is this call's details reading failed and still to be tried again?"""
    from apps.workers.extraction import MODEL_FAILURE
    from apps.workers.extraction_reread import REREAD_FINISHED_SQL

    return bool(
        (
            await session.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM call_extractions e WHERE e.call_id = :cid "
                    f"AND (e.errors ->> :failed) IS NOT NULL AND NOT {REREAD_FINISHED_SQL})"
                ),
                {"cid": call_id, "failed": MODEL_FAILURE},
            )
        ).scalar()
    )


def _says_what_was_read(tool: LoadedTool) -> bool:
    """Does this action carry anything the reading captured?"""
    return any(
        spec.source == "ai" or lead_field_key(spec.lead_var) is not None
        for spec in (ParamSpec.model_validate(raw) for raw in tool.params)
    )


async def run_after_call_actions(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Every switched-on AFTER-call action of the call's agent, once, when the post-call
    pipeline has finished (a thank-you WhatsApp with a booking link, a CRM record, a sheet
    row). The values an action collects are read from the call's extraction by name, so an
    action asking for `name` gets the extracted `name`; the caller's number is the call
    row's. Queued through the outbox, once per call (`pipeline._post_call_stages`).

    A transient failure retries the job on `RETRY_BACKOFF_S`, and the re-run skips every
    action already finished for this call (a Redis marker per call and action), so a
    thank-you message that went out is not sent again. Nor is one whose answer was lost: it
    may have gone out, so it is alarmed instead. A refusal is not retried."""
    tenant_id = UUID(str(payload["tenant_id"]))
    call_id = UUID(str(payload["call_id"]))
    attempt = job_try(ctx)
    ran: list[str] = []
    retry_kinds: list[str] = []
    unanswered: list[str] = []
    unmarked = False
    # The call and the actions are read in one short transaction, and each action then runs
    # in its own: an action waits on a vendor (a WhatsApp send, a CRM write), and one
    # transaction around them all would hold a pooled connection, and the row locks taken
    # along the way, for the sum of every vendor's latency.
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT c.agent_id, c.engine_call_id, c.direction, c.from_e164, c.to_e164, "
                    "e.data, l.actions_off, c.caller_id_hidden, p.phone_e164, "
                    "c.forwarding_test_id IS NOT NULL FROM calls c "
                    "LEFT JOIN call_extractions e ON e.call_id = c.id "
                    "LEFT JOIN inbound_lines l ON l.id = c.inbound_line_id "
                    "LEFT JOIN leads p ON p.id = c.lead_id "
                    "WHERE c.id = :cid"
                ),
                {"cid": call_id},
            )
        ).first()
        if row is None or not await actions_enabled(session, agent_id=UUID(str(row[0]))):
            return "none"
        if row[9]:
            # Our own check that a forwarded number reaches the agent: nobody called.
            return "forwarding_test"
        # The actions the inbound line that took the call switched off (D-997).
        off = set(row[6] or ())
        tools = [
            tool
            for tool in await list_tools(session, agent_id=UUID(str(row[0])))
            if tool.enabled and tool.trigger == "after_call" and tool.name not in off
        ]
        # A call whose reading failed is read again for a day (`workers/extraction_reread`),
        # which queues this job once more: an action that carries its details waits for that
        # rather than send or save them blank.
        if not payload.get("read") and tools and await _reading_owed(session, call_id):
            tools = [tool for tool in tools if not _says_what_was_read(tool)]
    # A forwarded call that showed the business's own number is filed under the call-back
    # number the caller gave, or under nobody (D-746).
    caller = row[4] if row[2] == "outbound" else row[8] if row[7] else row[3]
    # `call_id` lets a CRM push note the call's summary on the record it saved.
    facts = CallFacts(
        call_ref=row[1] or str(call_id), caller_e164=caller, direction=row[2], call_id=call_id
    )
    extracted = row[5] if isinstance(row[5], dict) else {}
    received = {k: v for k, v in extracted.items() if isinstance(v, str | int | float | bool)}
    for tool in tools:
        if await _after_call_done(call_id, tool.id):
            continue
        async with tenant_session(tenant_id) as session:
            result = await execute_action(
                session, tool=tool, received=received, source="after_call", call=facts
            )
        ran.append(result.status)
        lost = may_have_acted(tool, result.status)
        if lost:
            unanswered.append(f"{tool.kind}:{result.status}")
        if not lost and not result.ok and _transient(result.status, result.payload):
            retry_kinds.append(f"{tool.kind}:{result.status}")
        elif not await _mark_after_call_done(call_id, tool.id):
            unmarked = True
    ids = {"tenant_id": str(tenant_id), "call_id": str(call_id)}
    log.info("after_call_actions_ran", extra={**ids, "count": len(ran)})
    if unanswered:
        alert(
            "WORKER_TERMINAL",
            "client_action_not_completed",
            detail=(
                f"{len(unanswered)} after-call action(s) of a client's agent got no answer "
                f"({', '.join(unanswered)}). Each may have gone through, so it is not sent "
                "again. Check it in the client's connected account."
            ),
            **ids,
        )
    if retry_kinds:
        # Only when every finished action is recorded as done: otherwise a re-run would
        # send a thank-you message or a record a second time.
        if attempt < WORKER_MAX_TRIES and not unmarked:
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
        alert(
            "WORKER_TERMINAL",
            "client_action_not_completed",
            detail=(
                f"{len(retry_kinds)} after-call action(s) of a client's agent failed on "
                f"attempt {attempt} ({', '.join(retry_kinds)}) and will not be tried again. "
                "Check the client's connection on their Connections screen."
            ),
            **ids,
        )
    return ",".join(ran) or "none"


#: How long an after-call action is remembered as done for its call: longer than the whole
#: retry ladder, so a re-run of the job never repeats one that went out.
AFTER_CALL_DONE_TTL_S: Final = 2 * 86_400


def _after_call_done_key(call_id: UUID, tool_id: UUID) -> str:
    return f"after_call:done:{call_id}:{tool_id}"


async def _after_call_done(call_id: UUID, tool_id: UUID) -> bool:
    """True when this action already finished for this call. Unreadable reads as not done:
    on the first run nothing can be marked yet, and a re-run is only scheduled when every
    finished action was marked (`run_after_call_actions`)."""
    try:
        return bool(await get_redis().exists(_after_call_done_key(call_id, tool_id)))
    except Exception as exc:
        log.warning("after_call_done_unreadable", extra={"error": type(exc).__name__})
        return False


async def _mark_after_call_done(call_id: UUID, tool_id: UUID) -> bool:
    try:
        await get_redis().set(_after_call_done_key(call_id, tool_id), "1", ex=AFTER_CALL_DONE_TTL_S)
    except Exception as exc:
        log.warning("after_call_done_unsaved", extra={"error": type(exc).__name__})
        return False
    return True


__all__ = [
    "AFTER_CALL_ACTIONS_JOB",
    "RETRY_BACKOFF_S",
    "run_after_call_actions",
    "run_client_action",
]
