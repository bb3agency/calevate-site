"""Our speech and model keys, kept in Bolna's account (D-1097).

A call on Bolna hears, thinks and speaks on our keys, which Bolna holds as its account's
integrations. A key we save in the console is therefore not in use until it is there, and one
that goes missing there is worse than a failure: the call still runs, on Bolna's own account
and at its rates (`bolna-findings/snapshots/2026-12-02/pages/docs/pricing/call-pricing.md`,
"BYOK on the basic plan"), so nothing looks wrong until the bill.

* `push_bolna_keys`: a key was saved. Enqueued through the outbox by `ops/secret_routes` in the
  transaction that stored it; replaces that key and adds any of the others that is missing.
* `check_bolna_keys`: hourly. Adds what is missing and replaces one whose visible end is not
  ours, and tells an operator when it had to. It also reads the account itself: a wallet
  running out, which ends every call at once, and a limit on calls below the one we dial to.

Both do nothing on a deployment with no Bolna key. Values are read from the store, which is
newer than this process's settings, and are never logged.
"""

from __future__ import annotations

from typing import Any, Final

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from calevate_shared.config import engine_is_closed

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.own_stack import KeysInstalled, install_bolna_keys, read_bolna_account
from apps.api.ops.secret_service import resolve_secrets

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (30, 120, 600)


async def _stored() -> dict[str, str]:
    async with untenanted_session() as session:
        return dict((await resolve_secrets(session)).values)


def _alarm_failed(code: str) -> None:
    alert(
        "CORE_LOGIC",
        "bolna_keys_not_installed",
        detail=(
            f"Our speech and model keys could not be put in the Bolna account ({code}). Calls "
            "there run on the previous keys, or on Bolna's own at its rates where one is "
            "missing. Test the keys from the ops console Secrets panel, then save one again, "
            "which retries all of them."
        ),
        reason=code,
    )


def _installed() -> None:
    """A pass that put every key in place closes the alarm an earlier failed push raised;
    nothing else would, since the next push may not come for months."""
    resolve_alert("CORE_LOGIC", "bolna_keys_not_installed")


def _alarm_missing(done: KeysInstalled) -> None:
    if not done.missing:
        resolve_alert("CORE_LOGIC", "bolna_keys_missing", episode="bolna:keys-missing")
    else:
        alert(
            "CORE_LOGIC",
            "bolna_keys_missing",
            detail=(
                f"These keys are not saved in the console: {', '.join(done.missing)}. Calls on "
                "Bolna use its own account for those parts, at its rates. Save them in the ops "
                "console Secrets panel."
            ),
            episode="bolna:keys-missing",
        )


async def push_bolna_keys(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Install the key that was just saved. Retried with backoff; alarmed when it gives up."""
    if engine_is_closed(get_settings(), "bolna"):
        # Sent when it is used again (`ops/engine_gone.ask_again`).
        return "engine_gone"
    rotated = str(payload.get("key") or "")
    attempt = job_try(ctx)
    try:
        done = await install_bolna_keys(await _stored(), replace_settings=frozenset({rotated}))
    except ProblemError as exc:
        permanent = exc.kind in ("validation", "business_rule")
        if not permanent and attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        _alarm_failed(exc.code)
        return "failed"
    if done is None:
        return "not_configured"
    _installed()
    _alarm_missing(done)
    log.info("bolna_keys_pushed", extra={"installed": len(done.installed)})
    return f"installed={len(done.installed)} missing={len(done.missing)}"


_WALLET_EPISODE: Final = "bolna:wallet-low"
_LIMIT_EPISODE: Final = "bolna:call-limit"


async def _check_account(stored: dict[str, str]) -> None:
    """Alarm on a wallet below the operator's figure and a limit below ours, and close each
    alarm the hour it reads healthy: the check runs once an hour, so an episode left to close
    on its own would wait out a quiet hour it can never have."""
    cfg = get_settings()
    read = await read_bolna_account(stored)
    if read is None:
        return
    wallet, most = read
    if wallet is not None and not (cfg.bolna_low_wallet_usd and wallet < cfg.bolna_low_wallet_usd):
        resolve_alert("CORE_LOGIC", "bolna_wallet_low", episode=_WALLET_EPISODE)
    if most is not None and most >= cfg.bolna_max_concurrent_calls:
        resolve_alert("CORE_LOGIC", "bolna_call_limit_lower", episode=_LIMIT_EPISODE)
    if cfg.bolna_low_wallet_usd and wallet is not None and wallet < cfg.bolna_low_wallet_usd:
        alert(
            "CORE_LOGIC",
            "bolna_wallet_low",
            detail=(
                f"${wallet:.2f} is left in the Bolna wallet. At nothing, Bolna places no call and "
                "answers none. Add money at platform.bolna.ai, beside the wallet."
            ),
            episode=_WALLET_EPISODE,
        )
    if most is not None and most < cfg.bolna_max_concurrent_calls:
        alert(
            "CORE_LOGIC",
            "bolna_call_limit_lower",
            detail=(
                f"The Bolna account runs {most} calls at once and our setting says "
                f"{cfg.bolna_max_concurrent_calls}, so calls above {most} wait at Bolna with "
                "nobody told. Set Simultaneous calls on the Bolna account to its figure."
            ),
            episode=_LIMIT_EPISODE,
        )


async def check_bolna_keys(ctx: dict[str, Any]) -> str:
    """Hourly: the keys Bolna holds are ours, or are made so, and the account can carry calls."""
    del ctx
    if engine_is_closed(get_settings(), "bolna"):
        return "engine_gone"
    try:
        stored = await _stored()
    except ProblemError as exc:
        log.warning("bolna_keys_unchecked", extra={"reason": exc.code})
        return "unchecked"
    try:
        await _check_account(stored)
    except ProblemError as exc:
        # The keys are still checked: an account page that cannot be read says nothing about
        # whether the integrations hold ours.
        log.warning("bolna_account_unread", extra={"reason": exc.code})
    try:
        done = await install_bolna_keys(stored, replace_settings=frozenset())
    except ProblemError as exc:
        # The next hour asks again; a platform that is down has its own alarm.
        log.warning("bolna_keys_unchecked", extra={"reason": exc.code})
        return "unchecked"
    if done is None:
        return "not_configured"
    _installed()
    if done.installed:
        alert(
            "CORE_LOGIC",
            "bolna_keys_repaired",
            detail=(
                f"The Bolna account did not hold our own keys for {', '.join(done.installed)}; "
                "they are there again. Calls placed meanwhile ran on Bolna's own account for "
                "those parts, at its rates. Check who changed the account's integrations."
            ),
            episode="bolna:keys-repaired",
        )
    _alarm_missing(done)
    return f"installed={len(done.installed)} missing={len(done.missing)}"


__all__ = ["check_bolna_keys", "push_bolna_keys"]
