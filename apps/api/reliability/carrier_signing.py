"""The token Plivo signs its requests with, handed from the workers to voice-runtime.

Plivo signs every request it makes to us with HMAC-SHA256 under the account's Auth Token
(`calevate_shared.plivo_signature`), so checking it needs the token itself. voice-runtime does not
read `platform_secrets` (`apps/voice-runtime/main.py`, `start_config_refresher(with_secrets=False)`)
and holds no `PLATFORM_KEK`, so the token reaches it the way the loop's reading does
(`reliability/loop_reading`): the workers, which hold every credential, keep it in Redis
(`workers/carrier_signing.keep_carrier_signing`, every minute), sealed under the engine intake
key that voice-runtime already holds; voice-runtime opens it and keeps it in memory for
`HELD_S`, so a request costs at most one Redis read per `HELD_S` per process.

Rotation. Plivo signs with every active token while more than one is, one signature each, comma
separated, so either token on its own verifies a request. A token replaced in the console is still
accepted for `RETIRED_S` beside the new one, which covers the minute it takes to reach here.

Failure is closed. No token kept, an unreadable one, or Redis that cannot say and nothing held:
every Plivo request is refused, and the route raises `webhook_intake_unavailable` saying which.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from calevate_shared.plivo_signature import (
    MAIN_SIGNATURE_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    signed_by,
)

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.reliability.engine_intake_keys import open_carrier_tokens, seal_carrier_tokens

log = get_logger(__name__)

KEY: Final = "calevate:carrier:plivo_signing"
#: How long what the workers kept lasts with nobody keeping it again. They keep it every minute,
#: so this only runs out when the workers have been down for a day.
KEPT_S: Final = 86_400
#: How long a replaced token is still accepted beside the one that replaced it.
RETIRED_S: Final = 3_600
#: How long voice-runtime believes what it read.
HELD_S: Final = 15.0


@dataclass(frozen=True, slots=True)
class _Held:
    tokens: tuple[str, ...]
    read_at: float


_held: _Held | None = None


def forget() -> None:
    """Drop what this process holds, so the next request reads Redis. For tests."""
    global _held
    _held = None


def _tokens_in(kept: Mapping[str, object], now: float) -> list[tuple[str, float | None]]:
    """(token, accepted until) for each token not yet past its time; None is the current one."""
    found: list[tuple[str, float | None]] = []
    listed = kept.get("tokens")
    for one in listed if isinstance(listed, list) else []:
        if not isinstance(one, dict) or not isinstance(one.get("token"), str):
            continue
        until = one.get("until")
        if until is None or (isinstance(until, int | float) and until > now):
            found.append((one["token"], None if until is None else float(until)))
    return found


async def _kept() -> dict[str, object] | None:
    held = await get_redis().get(KEY)
    if held is None:
        return None
    opened = open_carrier_tokens(json.loads(held))
    if opened is None:
        return None
    kept = json.loads(opened)
    return kept if isinstance(kept, dict) else None


async def keep_plivo_token(token: str | None) -> str:
    """Keep the token for voice-runtime, with the one it replaces for `RETIRED_S`. None clears
    what is kept: a deployment that has no Plivo account. Says what it did."""
    redis = get_redis()
    if not token:
        await redis.delete(KEY)
        return "none"
    now = time.time()
    try:
        before = _tokens_in(await _kept() or {}, now)
    except (ValueError, TypeError):
        before = []
    tokens: list[dict[str, object]] = [{"token": token, "until": None}]
    for old, until in before:
        if old != token:
            tokens.append({"token": old, "until": until if until is not None else now + RETIRED_S})
    sealed = seal_carrier_tokens(json.dumps({"tokens": tokens, "kept_at": now}))
    await redis.set(KEY, json.dumps(sealed), ex=KEPT_S)
    return "rotated" if any(until is None and old != token for old, until in before) else "kept"


async def plivo_tokens() -> tuple[str, ...]:
    """The tokens a Plivo request may be signed with; empty when there are none to check with.
    Raises `ProblemError` (`engine_intake_kek_unusable`) when the intake key cannot be built."""
    global _held
    now = time.monotonic()
    if _held is not None and now - _held.read_at < HELD_S:
        return _held.tokens
    try:
        kept = await _kept()
    except (ValueError, TypeError):
        kept = None
    except Exception as exc:
        # Redis cannot say: what was read before still stands, a moment longer.
        log.warning("carrier_signing_unread", extra={"error": type(exc).__name__})
        return _held.tokens if _held is not None else ()
    tokens = tuple(token for token, _ in _tokens_in(kept or {}, time.time()))
    _held = _Held(tokens, now)
    return tokens


def plivo_signed(
    tokens: Sequence[str],
    *,
    method: str,
    url: str,
    headers: Mapping[str, str],
    params: Mapping[str, str] | None,
) -> bool:
    """Did Plivo sign this request? V3 is made with the token of the account the call belongs
    to, Ma-V3 with the main account's; either under any of our tokens will do."""
    nonce = headers.get(NONCE_HEADER, "")
    return any(
        signed_by(token, method=method, url=url, nonce=nonce, presented=presented, params=params)
        for token in tokens
        for presented in (headers.get(SIGNATURE_HEADER, ""), headers.get(MAIN_SIGNATURE_HEADER, ""))
    )


__all__ = [
    "HELD_S",
    "KEPT_S",
    "KEY",
    "RETIRED_S",
    "forget",
    "keep_plivo_token",
    "plivo_signed",
    "plivo_tokens",
]
