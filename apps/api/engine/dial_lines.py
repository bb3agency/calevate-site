"""How many outbound dials the engine's account admits at once, and the hold-off after a refusal.

`agents.service.dispatch_call` is the platform's one outbound entry point, so it is where
the line limit is enforced, once per dial, for every caller: the campaign tick, the
call-back pass, the "call this lead" and "call back" buttons and lead ingest.

LINES (`outbound_line_pool`). The account's simultaneous calls, inbound and outbound
together, of which `inbound_line_reserve` are kept for callers: outbound may use the rest.
The count itself is a database question answered inside the dial's intent transaction;
this module holds the arithmetic and the horizon so the dispatch tick's budget and the dial
gate agree.

AN ENGINE WITH ITS OWN CALL CEILING (`engine_concurrency_cap`: every real engine) uses that
ceiling as the account's lines, and only calls on that engine count against it: after an
engine switch, calls still running on the old one hold its lines and none of the new one's.
Its inbound calls are invisible to us until they end, so
the pool is counted from our outbound rows, and a `429` holds the engine's dials off for the
vendor's wait (`start_dial_backoff`) instead of being re-asked once per claimed contact. An
engine with no ceiling of its own (the fake) uses `Settings.carrier_concurrency`.
"""

from __future__ import annotations

import math
from datetime import timedelta
from decimal import Decimal
from typing import Final
from uuid import UUID

from calevate_shared.config import Settings

from apps.api.agents.models import CALL_CAP_MAX_S
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.engine import acting_engine_name
from apps.api.engine.vendor_http import (
    LINES_BUSY_CODE,
    lines_busy_error,
)

log = get_logger(__name__)

#: The code a dial is refused under when the account's outbound lines are all in use.
LINES_BUSY_RULE: Final = LINES_BUSY_CODE

#: How long a live outbound row counts as a line in use: the longest call an agent may run
#: plus a margin for the lag between hang-up and the row going terminal. Past it, a row
#: whose end was never reported stops holding a line.
LIVE_LINE_HORIZON: Final = timedelta(seconds=CALL_CAP_MAX_S) + timedelta(minutes=10)

#: How long an outbound row on an engine-capped account counts as holding a line. A row whose
#: end was never reported stays `queued`, and the live horizon applies to it.
ENGINE_LINE_HORIZON: Final = LIVE_LINE_HORIZON

#: The transaction-scoped advisory lock every dial's line check takes, so two dials cannot
#: both count `pool - 1` lines and both go out. Any constant works as long as nothing else in
#: the schema uses it; this one spells "carrier lines" in ASCII.
CARRIER_LINES_LOCK_KEY: Final = 0x4341_524C_494E_4553


def inbound_line_reserve(concurrency: int, reserved_lines: int | None, ratio: float) -> int:
    """Lines kept free for inbound callers: the operator's count, or else `ratio` of them.

    Never zero: the receptionist is the product a client is paying for every minute of the
    day, and a campaign that takes the last line turns a caller away. Never more than the
    account has, so a count typed above the line limit reserves every line rather than a
    negative pool. The share is taken in `Decimal` from the ratio's decimal string, because
    `10 * 0.3` is `3.0000000000000004` in binary floating point and its ceiling would
    reserve four lines.
    """
    if reserved_lines is None:
        return max(1, math.ceil(Decimal(concurrency) * Decimal(str(ratio))))
    return max(1, min(reserved_lines, concurrency))


def engine_concurrency_cap(settings: Settings | None = None) -> int | None:
    """The simultaneous-call ceiling of the account the acting engine runs calls on, or None
    when the engine has none we hold (the fake).

    The phone carrier's account under our own loop counts inbound and outbound together.
    Bolna's account limit is on outbound calls only: "Inbound calls: No concurrency limits"
    (`bolna-findings/snapshots/2026-12-02/pages/docs/pricing/outbound-calling-concurrency.md`).
    The inbound reserve is still taken on Bolna, because its calls can ride our Plivo or Exotel
    account, whose limit on simultaneous calls we hold no source for. Each is the setting named
    after its engine (`bolna_` and `pipecat_max_concurrent_calls`).
    """
    cfg = settings or get_settings()
    cap = getattr(cfg, f"{acting_engine_name()}_max_concurrent_calls", None)
    return None if cap is None else int(cap)


def outbound_line_pool(settings: Settings | None = None) -> int:
    """Lines outbound dials may hold at once: the account's lines minus the inbound reserve.

    At 5 lines that is three outbound and two kept for callers, who share the same ceiling and
    whom we cannot see while they talk. Zero when the account is too small to
    spare one, which the dispatch tick reports as `outbound_pool_empty`.
    """
    cfg = settings or get_settings()
    cap = engine_concurrency_cap(cfg)
    lines = cfg.carrier_concurrency if cap is None else cap
    reserve = inbound_line_reserve(lines, cfg.inbound_reserved_lines, cfg.inbound_reserve_ratio)
    return max(0, lines - reserve)


#: The hold-off key, one per engine, shared by every dialling process so a refusal is honoured
#: by all of them, not only the one that was refused. A client whose own account at the carrier
#: was refused (`EngineRateLimitedError.one_client`) has a key of its own, which holds no other.
ENGINE_BACKOFF_KEY_PREFIX: Final = "calevate:engine:dial_backoff"

#: The hold-off after a throttled dial that named no wait. A floor as well, because a call
#: ceiling frees only when a call ends and a shorter wait would just collect another 429.
ENGINE_BACKOFF_DEFAULT_S: Final = 60.0

#: The longest hold-off taken from a vendor's answer, so a malformed one cannot stop dialling
#: for a day.
ENGINE_BACKOFF_MAX_S: Final = 900.0


def _backoff_key(tenant_id: UUID | None = None) -> str:
    key = f"{ENGINE_BACKOFF_KEY_PREFIX}:{acting_engine_name()}"
    return key if tenant_id is None else f"{key}:{tenant_id}"


async def _remaining_s(key: str) -> float:
    return max(0, int(await get_redis().pttl(key))) / 1000


async def dial_backoff_remaining_s(tenant_id: UUID | None = None) -> float:
    """Seconds left on the acting engine's hold-off, or on this client's own when that is longer;
    0.0 when none, or when the engine has no ceiling of its own. Fails
    OPEN on a Redis error: the vendor's own 429 still refuses the dial, and a dial path that stops
    because Redis hiccuped is an outage of its own."""
    if engine_concurrency_cap() is None:
        return 0.0
    try:
        held = await _remaining_s(_backoff_key())
        return held if tenant_id is None else max(held, await _remaining_s(_backoff_key(tenant_id)))
    except Exception:
        log.warning("engine_dial_backoff_unavailable", extra={"engine": acting_engine_name()})
    return 0.0


async def dial_backoff_refusal(tenant_id: UUID) -> ProblemError | None:
    """The refusal for this client's dial inside a hold-off, or None when none holds it."""
    return engine_backoff_refusal() if await dial_backoff_remaining_s(tenant_id) > 0 else None


async def start_dial_backoff(
    retry_after_s: float | None, *, tenant_id: UUID | None = None
) -> float:
    """Hold dials off after the vendor refused one for a limit: every dial on the engine, or
    `tenant_id`'s when the limit was that client's own account's. Returns the hold-off taken. A
    longer one already running is never shortened."""
    key = _backoff_key(tenant_id)
    engine = acting_engine_name()
    seconds = min(max(retry_after_s or 0.0, ENGINE_BACKOFF_DEFAULT_S), ENGINE_BACKOFF_MAX_S)
    try:
        # One transaction rather than read-then-set: two dials refused at once would each read
        # the hold-off before either wrote it, and the shorter wait written last would cut the
        # longer one short. NX makes it when absent; GT only ever lengthens it.
        async with get_redis().pipeline(transaction=True) as pipe:
            pipe.set(key, "1", px=int(seconds * 1000), nx=True)
            pipe.pexpire(key, int(seconds * 1000), gt=True)
            await pipe.execute()
    except Exception:
        log.warning("engine_dial_backoff_unavailable", extra={"engine": engine})
        return 0.0
    log.warning(
        "engine_dial_backoff",
        extra={
            "engine": engine,
            "seconds": seconds,
            "tenant_id": None if tenant_id is None else str(tenant_id),
        },
    )
    return seconds


def engine_backoff_refusal() -> ProblemError:
    """The refusal for a dial inside the hold-off. Nothing was dialled, and the code is the
    one `DIAL_NOT_PLACED_CODES` already reads as a throttle, so no attempt is spent; the
    wording is `vendor_http.EngineRateLimitedError`'s, because it is the same refusal."""
    return ProblemError(
        kind="transient",
        code="engine_rate_limited",
        title="Our phone lines are busy",
        detail="Too many calls are starting at once just now.",
        remediation="The lines are busy. Try again in a minute.",
        failure_stage="CORE_LOGIC",
    )


def lines_busy() -> ProblemError:
    """The refusal for a dial while every outbound line is in use. Nothing was dialled."""
    return lines_busy_error()


__all__ = [
    "CARRIER_LINES_LOCK_KEY",
    "ENGINE_BACKOFF_DEFAULT_S",
    "ENGINE_BACKOFF_KEY_PREFIX",
    "ENGINE_BACKOFF_MAX_S",
    "ENGINE_LINE_HORIZON",
    "LINES_BUSY_RULE",
    "LIVE_LINE_HORIZON",
    "dial_backoff_refusal",
    "dial_backoff_remaining_s",
    "engine_backoff_refusal",
    "engine_concurrency_cap",
    "inbound_line_reserve",
    "lines_busy",
    "outbound_line_pool",
    "start_dial_backoff",
]
