"""The call loop's own server, judged by what it last said of itself (D-1140).

`workers/voice_loop_watch` asks the loop whether it takes calls. This one is about the machine under
it, and speaks before a caller would: a disk that fills, processor time the host gives to others, a
certificate that runs out, or a machine that has stopped reporting at all.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.settings import get_settings
from apps.api.reliability.voice_server import ServerReport, kept_report

#: It reports every five minutes, so this is three reports missed.
SILENT_AFTER_S: Final = 15 * 60
WATCH_MINUTES: Final = set(range(4, 60, 5))


def _judge(report: ServerReport, *, carries_calls: bool) -> dict[str, str]:
    """Each trouble by its alarm, with what to say. One that carries no calls is not missed."""
    cfg = get_settings()
    if report.age_s() > SILENT_AFTER_S:
        if not carries_calls:
            return {}
        return {
            "voice_server_silent": "the call loop's own server has told us nothing for "
            f"{SILENT_AFTER_S // 60} minutes. The loop may still take calls: look at its other "
            "alarms first, then at the server's whyb-voice-report timer."
        }
    found: dict[str, str] = {}
    if report.disk_percent >= cfg.voice_server_disk_percent:
        found["voice_server_disk"] = (
            f"the call loop's server has used {report.disk_percent}% of its disk. Calls' audio is "
            "kept there until it is uploaded, and the next deploy needs room to build."
        )
    if carries_calls and report.steal_percent >= cfg.voice_server_steal_percent:
        found["voice_server_steal"] = (
            f"the call loop's server was refused {report.steal_percent}% of its processor time by "
            "the machine it shares, so agents may speak late or in pieces. Look at the voice "
            "response times; if they grew, ask the host or move to a dedicated processor."
        )
    until = report.certificate_until
    if until is not None and until - datetime.now(UTC) < timedelta(
        days=cfg.voice_server_certificate_days
    ):
        found["voice_server_certificate"] = (
            f"the certificate on the call loop's server runs out on {until:%d %b %Y}. After that "
            "Cloudflare refuses it and every call to our own loop fails."
        )
    return found


async def watch_voice_server(ctx: dict[str, Any]) -> str:
    del ctx
    report = await kept_report()
    if report is None:
        # No server of its own yet. Where the loop runs on one all the same, it is asked itself.
        return "never_reported"
    carries_calls = get_settings().voice_worker_runs_on == "own_server"
    found = _judge(report, carries_calls=carries_calls)
    if (said := found.get("voice_server_silent")) is not None:
        alert("WORKER_STALL", "voice_server_silent", detail=said)
        return "voice_server_silent"
    resolve_alert("WORKER_STALL", "voice_server_silent")
    if (said := found.get("voice_server_disk")) is not None:
        alert("WORKER_STALL", "voice_server_disk", detail=said)
    if (said := found.get("voice_server_steal")) is not None:
        alert("WORKER_STALL", "voice_server_steal", detail=said)
    if (said := found.get("voice_server_certificate")) is not None:
        alert("WORKER_STALL", "voice_server_certificate", detail=said)
    return ",".join(sorted(found)) or "ok"


__all__ = ["SILENT_AFTER_S", "WATCH_MINUTES", "watch_voice_server"]
