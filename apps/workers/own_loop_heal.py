"""The healer playbook `own_call_service`: the failures only our own call loop has.

On a hosted platform a missing key, a full line or a stopped server is the platform's to see.
On our loop (`ENGINE=pipecat`) they are ours, and each already has an alarm. This gives each
one problem on the healer's screen, says what it waits for, tries the one repair that is safe,
and closes it when the thing itself is right again, not when its alarm goes quiet:

* keys not saved, or refused by the company that gave them (`_keys_missing`, `_keys_refused`);
* the loop down, holding the wrong secret or full, read from the loop (`loop_health`);
* Pipecat Cloud not answering us, so a stopped loop there would not be seen;
* calls connecting to a loop that says it is well and never takes them (a bad release);
* the phone company's balance, its refusals for our account, and full lines.

THE ONE REPAIR: on Pipecat Cloud a loop holding the wrong secret is sent the right one, which
also restarts it. Nothing is lost by the restart, because a loop with the wrong secret takes no
call. Everything else needs money, a key or a release, which are a person's.

Runs as the playbook's own job (`healer_sweep`, so the kill switches and the ledger apply).
`run_healer` is kept off its incidents by a far `next_attempt_at`; the one it does bring
forward is a wait for keys once a key or a setting was saved, and it looks here (`look_again`).
Nothing here pages: the alarm a problem came from already did.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.logging import get_logger
from apps.api.core.settings import env_var_for, get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.loop_health import LoopHealth, missing_loop_keys, read_loop_health
from apps.api.engine.pipecat_cloud import runs_on_pipecat_cloud
from apps.api.healer import incidents, ledger
from apps.api.healer.incidents import Incident
from apps.api.healer.playbooks import OWN_CALL_SERVICE, PLAYBOOK_BY_KEY, in_shadow
from apps.api.ops.carrier_balance import kept_balance, standing
from apps.api.ops.secret_probes import probe_credential
from apps.api.reliability.loop_reading import REFUSED_KEPT_S, secret_was_refused
from apps.api.reliability.service import enqueue_outbox_once
from apps.workers.voice_loop_watch import PIPECAT_CLOUD_UNREAD, loop_in_use, trouble

log = get_logger(__name__)

PLAYBOOK: Final = OWN_CALL_SERVICE
#: Every five minutes, between the balance reading and the next loop watch.
WATCH_MINUTES: Final = set(range(4, 60, 5))
#: Longer than any gap between two of this job's ticks, so `run_healer` never claims one.
_NOT_FOR_THE_TICK_S: Final = 7 * 24 * 60 * 60

#: The keys a phone company gave us; every other needed key is the call service's own.
_CARRIER_PREFIXES: Final = ("plivo_", "exotel_")
#: Our keys a failing call can be checked against, for nothing or under a paisa
#: (`secret_probes.PROBES`).
_GNANI_KEY: Final = "gnani_api_key"
_PROVIDER_KEYS: Final = (
    "sarvam_voice_api_key",
    "gemini_api_key",
    "cartesia_api_key",
    _GNANI_KEY,
)
_CARRIER_KEY: Final = "plivo_auth_token"
#: A Gnani voice gave way to its Sarvam stand-in (`worker/gnani_places`).
_STOOD_IN: Final = "gnani_voice_stood_in"


@dataclass(frozen=True, slots=True)
class Trouble:
    """One problem found now. `code` is the alarm it belongs to, and its incident's key."""

    code: str
    detail: str
    waiting_for: incidents.WaitingFor | None = None
    #: False for one that clears by itself and needs nobody.
    handed: bool = True


_NOT_SET_UP: Final = "voice_worker_not_configured"
#: What one call says, not a standing fact: it counts only this long after it last happened, so
#: a loop put right is not held to the alarm's quiet hour.
_ONE_CALLS_WORD: Final = "voice_loop_did_not_answer"


async def _open_alarms(codes: Sequence[str]) -> set[str]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT DISTINCT code FROM platform_alerts WHERE cleared_at IS NULL "
                "AND code = ANY(CAST(:codes AS text[])) AND (code <> :call OR last_seen_at > "
                "now() - make_interval(secs => :recent))"
            ),
            {"codes": list(codes), "call": _ONE_CALLS_WORD, "recent": REFUSED_KEPT_S},
        )
        return {str(code) for code in rows.scalars()}


def _saved(key: str) -> bool:
    return bool(str(getattr(get_settings(), key) or "").strip())


def _named(keys: Sequence[str]) -> str:
    return ", ".join(env_var_for(key) for key in keys)


def _keys_missing() -> list[Trouble]:
    missing = missing_loop_keys(get_settings())
    carrier = [key for key in missing if key.startswith(_CARRIER_PREFIXES)]
    service = [key for key in missing if key not in carrier]
    found: list[Trouble] = []
    if carrier:
        found.append(
            Trouble("carrier_not_configured", f"not saved: {_named(carrier)}", "carrier_keys")
        )
    if service:
        found.append(Trouble(_NOT_SET_UP, f"not saved: {_named(service)}", "engine_keys"))
    return found


async def _refused(keys: Sequence[str]) -> list[str]:
    refused: list[str] = []
    for key in keys:
        if not _saved(key):
            continue
        result = await probe_credential(key, str(getattr(get_settings(), key)))
        if result.outcome == "rejected":
            refused.append(key)
    return refused


async def _keys_refused(alarms: set[str]) -> list[Trouble]:
    """Asked only while a call or a reading has just failed: each is a request to a company."""
    found: list[Trouble] = []
    if "voice_provider_failed" in alarms:
        refused = await _refused(_PROVIDER_KEYS)
        found.append(
            Trouble(
                "voice_provider_failed",
                f"refused: {_named(refused)}"
                if refused
                else "the keys are accepted; the company itself or its balance is failing calls",
                "engine_keys" if refused else None,
            )
        )
    if _STOOD_IN in alarms and await _refused((_GNANI_KEY,)):
        # Callers hear the stand-in, so only a key that stays refused needs anybody.
        found.append(Trouble(_STOOD_IN, f"refused: {_named((_GNANI_KEY,))}", "engine_keys"))
    if "carrier_balance_unread" in alarms:
        refused = await _refused((_CARRIER_KEY,))
        found.append(
            Trouble(
                "carrier_balance_unread",
                f"refused: {_named(refused)}" if refused else "the phone company did not answer",
                "carrier_keys" if refused else None,
            )
        )
    return found


def _loop_trouble(health: LoopHealth, alarms: set[str], *, refused: bool) -> list[Trouble]:
    """The loop as it stands now, once the watch that looks twice has raised it. Pipecat Cloud
    cannot say that its loop holds the wrong secret: calls it does not take while our API is
    refusing somebody's secret say it."""
    found = trouble(health)
    if found == "down" and "voice_loop_down" in alarms:
        return [Trouble("voice_loop_down", f"the call service is {health.state}")]
    if found == "secret" and "voice_loop_secret_refused" in alarms:
        return [Trouble("voice_loop_secret_refused", "the call service holds another secret")]
    if found == "full" and "voice_loop_full" in alarms:
        return [Trouble("voice_loop_full", f"{health.calls} of {health.max_calls} calls on")]
    if found in (None, "unread") and _ONE_CALLS_WORD in alarms:
        if refused and runs_on_pipecat_cloud(get_settings()):
            return [Trouble("voice_loop_secret_refused", "our API refuses the service's secret")]
        return [
            Trouble(
                _ONE_CALLS_WORD,
                "the call service says it is well and calls do not reach it",
            )
        ]
    if found == "unread" and PIPECAT_CLOUD_UNREAD in alarms:
        return [Trouble(PIPECAT_CLOUD_UNREAD, "Pipecat Cloud does not answer our questions")]
    return []


async def _balance_trouble() -> list[Trouble]:
    held = standing(await kept_balance(), get_settings())
    if held not in ("low", "critical"):
        return []
    return [Trouble(f"carrier_balance_{held}", f"the phone company's balance is {held}")]


#: Alarms with nothing of their own to read again: the problem lasts as long as its alarm does.
_FOLLOWED: Final[dict[str, str]] = {
    "pipecat_cloud_secret_not_synced": "the secret has not reached Pipecat Cloud",
    "pipecat_cloud_loop_not_restarted": "the secret is saved and the service was not restarted",
    "engine_dial_setup_refused": "the phone company refuses dials for our account",
    "carrier_lines_busy": "every line is in use; waiting calls go out as lines come free",
    "voice_loop_stood_in": "our own call server takes no calls; Pipecat Cloud answers in its place",
    "voice_server_silent": "our call server has stopped reporting how it is",
    "voice_server_disk": "our call server's disk is filling up",
    "voice_server_steal": "our call server is short of processor time",
    "voice_server_certificate": "our call server's certificate runs out soon",
}
_WATCHED: Final = (
    "voice_provider_failed",
    _STOOD_IN,
    "carrier_balance_unread",
    "voice_loop_down",
    "voice_loop_secret_refused",
    "voice_loop_full",
    _ONE_CALLS_WORD,
    PIPECAT_CLOUD_UNREAD,
    *_FOLLOWED,
)


async def find_trouble() -> list[Trouble]:
    """Everything wrong with our own call service now."""
    alarms = await _open_alarms(_WATCHED)
    found = [*_keys_missing(), *await _keys_refused(alarms), *await _balance_trouble()]
    if _saved("voice_worker_stream_url"):
        health = await read_loop_health(get_settings())
        if health.state == "absent":
            return [
                *(t for t in found if t.code != _NOT_SET_UP),
                Trouble(_NOT_SET_UP, "the call service is not made yet", "engine_keys"),
            ]
        found += _loop_trouble(health, alarms, refused=await secret_was_refused())
    found += [
        Trouble(code, why, handed=code != "carrier_lines_busy")
        for code, why in _FOLLOWED.items()
        if code in alarms
    ]
    return found


# --- the incidents ------------------------------------------------------------------------------


async def _open_incidents(session: AsyncSession) -> dict[str, Incident]:
    return {
        i.trigger_code: i
        for i in await incidents.list_incidents(session, days=1, limit=200, open_only=True)
        if i.playbook == PLAYBOOK
    }


async def _record(session: AsyncSession, incident: Incident, **kwargs: Any) -> None:
    await ledger.record(
        session,
        playbook=PLAYBOOK,
        incident_id=incident.id,
        alarm_code=incident.trigger_code,
        attempt=incident.attempts,
        **kwargs,
    )


async def _hand_over(
    session: AsyncSession, incident: Incident, *, waiting_for: incidents.WaitingFor | None
) -> None:
    """Give it to a person, who must act: with what it waits for where that is a key."""
    if waiting_for is None:
        await incidents.advance(
            session,
            incident,
            state="escalated",
            next_in_s=_NOT_FOR_THE_TICK_S,
            outcome="escalated",
        )
        return
    await incidents.wait_for(
        session,
        incident.id,
        waiting_for=waiting_for,
        outcome="escalated",
        state="escalated",
        next_in_s=_NOT_FOR_THE_TICK_S,
    )


def _repairable(found: Trouble) -> bool:
    return found.code == "voice_loop_secret_refused" and runs_on_pipecat_cloud(get_settings())


def _still_checking(incident: Incident) -> bool:
    """Is the last repair still inside the time it is given to show?"""
    if incident.state != "mitigated" or incident.mitigated_at is None:
        return False
    given = timedelta(seconds=PLAYBOOK_BY_KEY[PLAYBOOK].cooldown_s * incident.attempts)
    return datetime.now(UTC) < incident.mitigated_at + given


async def _send_the_secret(session: AsyncSession, incident: Incident) -> None:
    """Ask for the sync the console's own button asks for, once per attempt."""
    if in_shadow(PLAYBOOK):
        await _record(session, incident, step="act", outcome="shadow", detail="would send secret")
        await _hand_over(session, incident, waiting_for=None)
        return
    message = await enqueue_outbox_once(
        session,
        job="push_pipecat_cloud_secrets",
        payload={"reason": "healer"},
        dedupe_key=f"own-call-service:secret:{incident.id}:{incident.attempts}",
    )
    if message is None:
        return
    await _record(
        session,
        incident,
        step="act",
        outcome="ok",
        detail="the call service's secret is being sent to Pipecat Cloud",
    )
    await incidents.advance(
        session,
        incident,
        state="mitigated",
        next_in_s=_NOT_FOR_THE_TICK_S,
        outcome="repaired",
        attempted=True,
    )


async def _take(session: AsyncSession, found: Trouble, held: Incident | None) -> str:
    if held is None:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key(PLAYBOOK, found.code),
            playbook=PLAYBOOK,
            trigger_code=found.code,
            scope="platform",
        )
        held = await incidents.read_incident(session, incident_id)
        assert held is not None
    if _repairable(found):
        if _still_checking(held):
            return "repairing"
        if held.attempts < PLAYBOOK_BY_KEY[PLAYBOOK].max_attempts:
            await _send_the_secret(session, held)
            return "repairing"
    if not found.handed:
        await incidents.advance(
            session, held, state="mitigated", next_in_s=_NOT_FOR_THE_TICK_S, outcome="passing"
        )
        return "passing"
    changed = held.state != "escalated" or held.waiting_for != found.waiting_for
    await _hand_over(session, held, waiting_for=found.waiting_for)
    if changed:
        # Once when it is handed over and once when what it waits for changes: the newest such
        # row is the reason the healer's page shows (`healer/board`).
        await _record(session, held, step="escalate", outcome="ok", detail=found.detail)
    return "waiting"


async def _clear(session: AsyncSession, incident: Incident) -> None:
    await _record(session, incident, step="verify", outcome="ok", detail="working again")
    await incidents.advance(session, incident, state="resolved", next_in_s=None, outcome="verified")


async def watch_own_call_service(ctx: dict[str, Any]) -> str:
    """THE CRON: one incident per problem of our own call service, opened, repaired or handed
    over, and closed when it is gone. All of them close once nothing of ours runs on the loop."""
    del ctx
    found = {t.code: t for t in await find_trouble()} if await loop_in_use() else {}
    async with untenanted_session() as session:
        held = await _open_incidents(session)
        did = [await _take(session, t, held.get(code)) for code, t in found.items()]
        cleared = [i for code, i in held.items() if code not in found]
        for incident in cleared:
            await _clear(session, incident)
    log.info("own_call_service_watched", extra={"found": sorted(found), "cleared": len(cleared)})
    return (
        f"problems={len(found)} repairing={did.count('repairing')} cleared={len(cleared)}"
        if found or cleared
        else "nothing to fix"
    )


async def look_again(incident: Incident) -> None:
    """The healer's tick, for a problem whose missing key may just have been saved."""
    del incident
    await watch_own_call_service({})


#: Every code one of these problems is opened with.
CODES: Final = frozenset(
    {
        "carrier_not_configured",
        _NOT_SET_UP,
        "carrier_balance_low",
        "carrier_balance_critical",
        *_WATCHED,
    }
)


__all__ = [
    "CODES",
    "PLAYBOOK",
    "WATCH_MINUTES",
    "Trouble",
    "find_trouble",
    "look_again",
    "watch_own_call_service",
]
