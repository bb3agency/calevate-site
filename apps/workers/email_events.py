"""`record_email_event`: one Resend delivery outcome applied to `email_suppressions` (D-1130).

Queued by `apps/api/notifications/resend_hook_routes.py` after the signature and the inbox
claim. An address moving into a blocking state raises `email_address_bouncing`, because from
then on the emails to it are skipped at send time and somebody should know whose they were.

Ids, domains and codes only in every log line (hard rule 6).
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from arq import Retry
from whyb_shared.backoff import ladder_delay_s

from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.notifications.email_events import Outcome, apply_outcome, outcomes
from apps.api.reliability.service import mark_inbox_failed, mark_inbox_processed

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (30.0, 120.0)

_STATE_WORDS: Final = {
    "hard_bounce": "a hard bounce",
    "complaint": "a spam complaint",
    "suppressed": "a suppression",
}


async def _close_inbox(inbox_id: str | None) -> None:
    if not inbox_id:
        return
    async with untenanted_session() as session:
        await mark_inbox_processed(session, row_id=UUID(inbox_id))


async def _fail_inbox(inbox_id: str | None, *, error: str) -> None:
    if not inbox_id:
        return
    try:
        async with untenanted_session() as session:
            await mark_inbox_failed(session, row_id=UUID(inbox_id), error=error)
    except Exception:
        log.exception("email_event_inbox_unmarked")


def _domain(address: str) -> str:
    return address.rpartition("@")[2] or "unknown"


def _raise_bouncing(outcome: Outcome, state: str) -> None:
    alert(
        "WORKER_DELIVERY",
        "email_address_bouncing",
        detail=(
            f"our email provider reported {_STATE_WORDS.get(state, state)} for an address at "
            f"{_domain(outcome.address)} ({outcome.purpose or 'unknown'} email); emails to it "
            "are skipped until it clears or its owner asks to try again"
        ),
        state=state,
        purpose=outcome.purpose or "unknown",
        recipient_domain=_domain(outcome.address),
    )


async def record_email_event(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    event = payload.get("event")
    if not isinstance(event, dict):
        return "malformed"
    inbox_id = payload.get("inbox_id")
    kind = str(event.get("type"))
    if kind == "email.failed":
        data = event.get("data")
        email_id = data.get("email_id") if isinstance(data, dict) else None
        log.warning("email_failed_at_provider", extra={"provider_email_id": email_id})
        await _close_inbox(inbox_id)
        return "noted"
    moved = outcomes(event, get_settings())
    attempt = job_try(ctx)
    blocked: list[tuple[Outcome, str]] = []
    try:
        async with untenanted_session() as session:
            for outcome in moved:
                applied = await apply_outcome(session, outcome)
                if applied.newly_blocked and applied.after is not None:
                    blocked.append((outcome, applied.after))
    except Exception as exc:
        # Resend was answered 200, so this job's retries are the only ones; the inbox row
        # stays open across them and is marked `failed` when the last gives up.
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        await _fail_inbox(inbox_id, error=type(exc).__name__)
        alert(
            "WORKER_TERMINAL",
            "email_event_not_applied",
            detail=(
                f"a {kind} event from our email provider failed {attempt} time(s) "
                f"({type(exc).__name__}) and was dropped"
            ),
            event=kind,
        )
        return "abandoned"
    await _close_inbox(inbox_id)
    for outcome, state in blocked:
        _raise_bouncing(outcome, state)
    log.info(
        "email_event_recorded",
        extra={"event": kind, "addresses": len(moved), "newly_blocked": len(blocked)},
    )
    return f"applied:{len(moved)}"


__all__ = ["record_email_event"]
