"""Point our Plivo applications at the web address this deployment answers on now.

Run once after `webhook_base_url` changes (`runbooks/whyb-cutover.md` step 11). Safe to repeat.

    python -m scripts.refresh_plivo_addresses
"""

from __future__ import annotations

import asyncio

from apps.api.core.platform_config import refresh as refresh_platform_config
from apps.api.engine.plivo_hygiene import plivo, refresh_our_addresses


async def run() -> str:
    if not plivo().ready():
        return "Plivo is not set up here, so there is nothing to change."
    return f"Plivo applications answering on our current address: {await refresh_our_addresses()}"


async def _main() -> None:
    await refresh_platform_config(force=True)
    print(await run())


if __name__ == "__main__":
    asyncio.run(_main())
