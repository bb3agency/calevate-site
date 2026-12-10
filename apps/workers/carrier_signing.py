"""Keep Plivo's signing token where voice-runtime can check Plivo's requests with it
(`reliability/carrier_signing`). The workers hold every credential the console resolved; the
receiver holds none but this one, sealed under the engine intake key."""

from __future__ import annotations

from typing import Any, Final

from apps.api.core.settings import get_settings
from apps.api.reliability.carrier_signing import keep_plivo_token

#: Every minute: how long a new token takes to reach voice-runtime, beside its own `HELD_S`.
KEEP_SECONDS: Final = {47}


async def keep_carrier_signing(ctx: dict[str, Any]) -> str:
    """`kept`, `rotated`, or `none` where this deployment has no Plivo token, which then refuses
    every Plivo request rather than one forged under a token left behind."""
    del ctx
    return await keep_plivo_token(get_settings().plivo_auth_token)


__all__ = ["KEEP_SECONDS", "keep_carrier_signing"]
