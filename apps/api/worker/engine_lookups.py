"""`/v1/worker/engine-lookups/{engine}` — who is calling, asked before the agent answers (D-716).

ONE ANSWER, TWO WAYS OF BEING ASKED (D-1097). `lookup_answer` is the answer on every engine.
Bolna GETs the address in its agent's document with a bearer token (`bolna_caller_lookup`); our
own loop calls `lookup_answer` in-process. A phone provider that repeats its request makes the
engine ask again for the same call, so the first request for a call answers it and a repeat
gets the same variables back with no second lookup (`repeat_key`).

THE ANSWER is built from our CRM for the route's tenant only (`crm/caller_lookup.py`) under
`ANSWER_BUDGET_S`; any miss, error or overrun answers no caller values so the call goes ahead
at once. Every answer carries today's IST date (`calevate_shared.engine.TODAY_VARIABLE`,
D-888): the lookup is the one way an inbound call's instructions get a value from us. HARD
RULE 6: logs carry ids and an outcome word, never the number.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Final
from uuid import UUID

from calevate_shared.engine import (
    CALLER_HIDDEN_VARIABLE,
    PLATFORM_CALL_VARIABLES,
    TODAY_VARIABLE,
    neutralise_markers,
    today_value,
)
from calevate_shared.engine_scope import named_handle
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.crm.caller_lookup import caller_variables
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.hosted_platform import bolna_lookup_values, hosted_agent_limits
from apps.api.engine.own_stack import CALL_CLOCK
from apps.api.forwarding.testing import queue_early_hang_up, record_lookup_arrival
from apps.api.ingest.service import normalize_phone
from apps.api.reliability.engine_intake_keys import callback_secret_matches, intake_ring
from apps.api.reliability.engine_lookups import BOLNA, LOOKUPS_PATH, lookup_route

log = get_logger(__name__)

router = APIRouter(prefix=LOOKUPS_PATH, tags=["engine-actions"])

_REF_MAX: Final = 128
#: Bolna waits three seconds; we answer well inside it so a slow read never makes the caller
#: hear extra ringing for nothing.
ANSWER_BUDGET_S: Final = 0.8
#: The route's other awaits, each bounded so the whole request stays inside the engine's
#: wait: the route read (`SECRET_BUDGET_S`) and up to two Redis round trips
#: (`REDIS_BUDGET_S` each) around the answer, 0.4 + 0.2 + 0.8 + 0.2 = 1.6 s at worst.
#: Without them the only bounds are the pool's 5 s checkout and redis-py's 2 s socket
#: timeout, so one slow store makes the caller ring for the engine's full wait.
SECRET_BUDGET_S: Final = 0.4
REDIS_BUDGET_S: Final = 0.2
_UNAUTHORISED: Final = {"error": "unauthorised"}


def _filled(variables: dict[str, str]) -> dict[str, str]:
    """`variables` plus today's date, which no caller record decides.

    The engine fills these into the instructions, so each value passes the prompt's one
    marker gate (`neutralise_markers`): a lead name or a captured detail cannot write a
    platform section."""
    safe = {key: neutralise_markers(value) for key, value in variables.items()}
    return {**safe, TODAY_VARIABLE: today_value(datetime.now(UTC))}


async def lookup_answer(
    engine: str,
    engine_agent_ref: str,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    caller_e164: str,
    call_id: str | None,
) -> dict[str, str]:
    """What the agent may know about who is calling, inside `ANSWER_BUDGET_S`: the values that
    fill its instructions, empty for somebody we do not know and for any failure, so the call
    is answered either way. A repeat for one `call_id` gets the first answer.

    `today` is not among them: the caller of this adds it beside the values it returns."""
    ids = {"tenant_id": str(tenant_id), "agent_id": str(agent_id)}

    async def _answer() -> dict[str, str]:
        async with tenant_session(tenant_id) as session:
            # A forwarded number (D-746): our own test arriving is recorded and gets no
            # variables; a call that shows the client's own published number instead of the
            # caller's tells the agent to ask for a call-back number, and is never looked up
            # as a caller (it would find the business's own records).
            verdict = await record_lookup_arrival(
                session, tenant_id=tenant_id, caller_e164=caller_e164, engine_call_id=call_id
            )
            if verdict.test_id is None and not verdict.caller_hidden:
                return await caller_variables(
                    session,
                    agent_id=agent_id,
                    phone_e164=caller_e164,
                    recall=hosted_agent_limits(engine).recalls_our_calls,
                )
        if verdict.test_id is not None:
            await queue_early_hang_up(tenant_id, verdict.test_id)
            return {}
        return {CALLER_HIDDEN_VARIABLE: "yes"}

    key = repeat_key(engine, engine_agent_ref, call_id) if call_id else None
    claimed = await _claim(key)
    if claimed is False:
        repeated = await _first_answer(key)
        log.info(
            "engine_lookup_answered",
            extra={**ids, "outcome": "repeat", "count": len(repeated or {})},
        )
        return repeated or {}
    try:
        variables = await asyncio.wait_for(_answer(), timeout=ANSWER_BUDGET_S)
    except TimeoutError:
        log.warning("engine_lookup_not_answered", extra={**ids, "outcome": "timeout"})
        await _keep(key, {})
        return {}
    except Exception as exc:  # the call must go ahead whatever happened here
        log.warning(
            "engine_lookup_not_answered",
            extra={**ids, "outcome": "error", "error": type(exc).__name__},
        )
        await _keep(key, {})
        return {}
    await _keep(key, variables)
    log.info(
        "engine_lookup_answered",
        extra={**ids, "outcome": "known" if variables else "unknown", "count": len(variables)},
    )
    return variables


# --- Bolna -----------------------------------------------------------------------------


def verify_lookup_bearer(header: str | None) -> bool:
    """Bolna's credential: the token every agent we publish there carries (`source_auth_token`),
    derived from the intake key and compared in constant time."""
    scheme, _, token = (header or "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    try:
        return callback_secret_matches(BOLNA, token.strip(), ring=intake_ring())
    except ProblemError as exc:
        log.error("engine_lookup_key_unusable", extra={"reason": exc.code})
        return False


def _caller_number(raw: str) -> str | None:
    """`contact_number` as E.164. Bolna's page shows the `+` unescaped in the address, where a
    query string reads it as a space (`customizations/identify-incoming-callers.md`)."""
    digits = raw.strip()
    return normalize_phone(digits if digits.startswith("+") else f"+{digits}") if digits else None


def _bolna_body(variables: dict[str, str]) -> JSONResponse:
    """Every top-level key fills the field of its name in the greeting and the instructions, and
    one left out is one Bolna has to guess at, so every field we ever name is here, blank when
    we have nothing to say. The clock is what makes the date it adds an Indian one."""
    blank = dict.fromkeys(sorted(PLATFORM_CALL_VARIABLES), "")
    return JSONResponse({**blank, **bolna_lookup_values(_filled(variables)), **CALL_CLOCK})


def _bolna_ref(raw: str) -> str | None:
    """`raw` as we hold it, or None for an id `named_handle` refuses (empty, or already
    carrying our prefix, which no Bolna id does). Refused here so a malformed query gets
    the empty answer Bolna goes ahead on, rather than a 500."""
    try:
        return named_handle(BOLNA, raw)
    except ValueError:
        return None


@router.get("/bolna", include_in_schema=False)
async def bolna_caller_lookup(
    request: Request,
    agent_id: Annotated[str, Query(max_length=_REF_MAX)] = "",
    contact_number: Annotated[str, Query(max_length=32)] = "",
    execution_id: Annotated[str, Query(max_length=_REF_MAX)] = "",
) -> JSONResponse:
    """Who is calling, for an agent on Bolna, which waits three seconds (`customizations/
    identify-incoming-callers.md`) and answers without us after that."""
    if not verify_lookup_bearer(request.headers.get("authorization")):
        log.warning("engine_lookup_unauthorised", extra={"engine": BOLNA})
        return JSONResponse(_UNAUTHORISED, status_code=401)
    route = None
    ref = _bolna_ref(agent_id)
    if ref is not None:
        try:
            async with asyncio.timeout(SECRET_BUDGET_S), untenanted_session() as session:
                route = await lookup_route(session, engine=BOLNA, engine_agent_ref=ref)
        except Exception as exc:  # the call must go ahead whatever happened here
            log.warning(
                "engine_lookup_not_answered",
                extra={"outcome": "route_unread", "error": type(exc).__name__},
            )
    phone = _caller_number(contact_number)
    if route is None or phone is None or ref is None:
        log.info(
            "engine_lookup_not_answered",
            extra={"outcome": "no_agent" if route is None else "no_number"},
        )
        return _bolna_body({})
    tenant, agent = route
    return _bolna_body(
        await lookup_answer(
            BOLNA,
            ref,
            tenant_id=tenant,
            agent_id=agent,
            caller_e164=phone,
            call_id=_bolna_ref(execution_id),
        )
    )


# --- one answer per call ---------------------------------------------------------------

#: A repeat is the phone provider asking again when our first answer was late, seconds
#: later. The kept answer holds a caller's name, so it lives only that long.
REPEAT_TTL_S: Final = 120
_PENDING: Final = "pending"
_POLL_S: Final = 0.05


def repeat_key(engine: str, agent: str, call_id: str) -> str:
    """Hashed, so neither the agent nor the call id is a Redis key name."""
    digest = hashlib.sha256(f"{engine}\x00{agent}\x00{call_id}".encode()).hexdigest()
    return f"lookup:once:{digest}"


async def _claim(key: str | None) -> bool | None:
    """True when this request answers the call, False when an earlier one does, None when
    there is nothing to dedupe on or Redis cannot say (then this one answers)."""
    if key is None:
        return None
    try:
        async with asyncio.timeout(REDIS_BUDGET_S):
            return bool(await get_redis().set(key, _PENDING, nx=True, ex=REPEAT_TTL_S))
    except Exception as exc:
        log.warning("engine_lookup_repeat_unreadable", extra={"error": type(exc).__name__})
        return None


async def _first_answer(key: str | None) -> dict[str, str] | None:
    """The variables the first request answered with, waited for inside the budget. None
    when it has not answered in time: the repeat then sends none rather than a second
    lookup, and the call goes ahead as it would on a late answer."""
    if key is None:
        return None
    loop = asyncio.get_running_loop()
    deadline = loop.time() + ANSWER_BUDGET_S
    while True:
        try:
            async with asyncio.timeout(REDIS_BUDGET_S):
                held = await get_redis().get(key)
        except Exception as exc:
            log.warning("engine_lookup_repeat_unreadable", extra={"error": type(exc).__name__})
            return None
        if held is not None and held != _PENDING:
            try:
                kept = json.loads(held)
            except ValueError:
                return None
            return {str(k): str(v) for k, v in kept.items()} if isinstance(kept, dict) else None
        if held is None or loop.time() >= deadline:
            return None
        await asyncio.sleep(_POLL_S)


async def _keep(key: str | None, variables: dict[str, str]) -> None:
    if key is None:
        return
    try:
        async with asyncio.timeout(REDIS_BUDGET_S):
            await get_redis().set(key, json.dumps(variables), ex=REPEAT_TTL_S)
    except Exception as exc:
        log.warning("engine_lookup_repeat_unsaved", extra={"error": type(exc).__name__})


__all__ = [
    "ANSWER_BUDGET_S",
    "REDIS_BUDGET_S",
    "REPEAT_TTL_S",
    "SECRET_BUDGET_S",
    "bolna_caller_lookup",
    "lookup_answer",
    "repeat_key",
    "router",
    "verify_lookup_bearer",
]
