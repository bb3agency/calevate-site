"""What the call loop's own server says of itself, every five minutes (D-1140).

That machine runs the loop and nothing else: no database, no mail, no key but the loop's. So it
tells our API the few things a full disk, a crowded host or an old certificate would otherwise show
first on a caller's line, with the loop's secret (`scripts/deploy/voice-server-report.sh`,
`worker/voice_routes`), and `workers/voice_server_watch` judges them.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

KEY: Final = "whyb:voice_server:report"
#: Kept long past the silence that is alarmed, so the console still says when it was last heard.
_KEPT_S: Final = 7 * 24 * 3600


class ServerReport(BaseModel):
    #: The machine may be a release behind or ahead of this one.
    model_config = ConfigDict(extra="ignore")

    disk_percent: int = Field(ge=0, le=100)
    #: Of the time since its last report, the part its processors wanted to run and the host gave to
    #: somebody else.
    steal_percent: int = Field(ge=0, le=100)
    memory_free_mb: int = Field(ge=0)
    cpus: int = Field(ge=1, le=1024)
    #: The certificate nginx serves there; None when none could be read.
    certificate_until: datetime | None = None
    #: The commit it last deployed.
    version: str = Field(default="", max_length=40, pattern=r"^[0-9a-f]*$")
    #: When it arrived here, by our clock.
    told_at: float = 0.0

    def age_s(self) -> float:
        return time.time() - self.told_at


async def keep_report(report: ServerReport) -> None:
    held = report.model_copy(update={"told_at": time.time()})
    await get_redis().set(KEY, held.model_dump_json(), ex=_KEPT_S)


async def kept_report() -> ServerReport | None:
    """None when it has never reported, or Redis cannot say."""
    try:
        held = await get_redis().get(KEY)
        return ServerReport.model_validate_json(held) if held else None
    except ValidationError:
        return None
    except Exception as exc:
        log.warning("voice_server_report_unread", extra={"error": type(exc).__name__})
        return None


__all__ = ["KEY", "ServerReport", "keep_report", "kept_report"]
