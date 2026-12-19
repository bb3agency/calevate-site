"""Jobs for clients' own WhatsApp accounts (D-784).

* `ingest_whatsapp_event` applies one normalized Meta webhook event (`api/whatsapp/
  webhooks.py`) to the client it belongs to: a template's review verdict, an account or
  number event, a failed delivery. The WABA names the client through
  `whatsapp_waba_session`, then everything runs under that client's `tenant_session`.
* `seed_whatsapp_templates` submits WHYB Voice's standard templates to a newly connected
  account (enqueued through the outbox by `api/whatsapp/signup.queue_templates`).

Alarms an operator acts on: a rejected or paused template, an account Meta restricted or a
partner removal, a number whose quality dropped, and repeated delivery failures.
Ids and codes only in every log line (hard rule 6).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from arq import Retry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.backoff import ladder_delay_s

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, enqueue, job_id_for, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session, whatsapp_waba_session
from apps.api.reliability.service import mark_inbox_failed, mark_inbox_processed
from apps.api.whatsapp import accounts, graph, templates, token_health
from apps.api.whatsapp.webhooks import WabaEvent, event_from_payload

log = get_logger(__name__)

#: Account-level codes (`webhooks._account_code`) that mean sending is stopped or at risk.
#: `DISABLED_UPDATE` and `ACCOUNT_RESTRICTION` stand for a delivery that named no ban state
#: or restriction, read the cautious way.
ACCOUNT_STOPPING: Final = frozenset(
    {
        "PARTNER_REMOVED",
        "PARTNER_APP_UNINSTALLED",
        "DISABLED_UPDATE",
        "DISABLE",
        "SCHEDULE_FOR_DISABLE",
        "ACCOUNT_VIOLATION",
        "ACCOUNT_RESTRICTION",
        "RESTRICTED_BIZ_INITIATED_MESSAGING",
        "RESTRICTED_CUSTOMER_INITIATED_MESSAGING",
        "ACCOUNT_DELETED",
        "ACCOUNT_OFFBOARDED",
        "BUSINESS_VERIFICATION_REJECTED",
        "ACCOUNT_REVIEW_REJECTED",
    }
)
#: The client took our app's access away in Meta Business settings: the token is dead.
TOKEN_GONE: Final = frozenset({"PARTNER_REMOVED", "PARTNER_APP_UNINSTALLED"})
#: Meta lifted what stopped the account. It returns to `connected` unless a set-up step or
#: the token still needs the owner.
ACCOUNT_RESTORED: Final = frozenset({"REINSTATE", "ACCOUNT_RECONNECTED", "ACCOUNT_REVIEW_APPROVED"})
#: Number quality events that lower what the number may send.
QUALITY_DROPS: Final = frozenset({"FLAGGED", "DOWNGRADE"})
#: Seconds before each retry of an event that failed to apply.
_RETRY_AFTER_S: Final = (30.0, 120.0)


async def _resolve(waba_id: str) -> tuple[UUID, UUID] | None:
    async with whatsapp_waba_session(waba_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT id, tenant_id FROM whatsapp_accounts WHERE waba_id = :w "
                    "AND status <> 'disconnected' ORDER BY created_at DESC LIMIT 1"
                ),
                {"w": waba_id},
            )
        ).first()
    return (UUID(str(row[0])), UUID(str(row[1]))) if row is not None else None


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
        log.exception("whatsapp_event_inbox_unmarked")


async def _refresh_number(session: AsyncSession, *, tenant_id: UUID, account_id: UUID) -> None:
    """Read the number's quality, limit and name from Meta after Meta says one changed.

    The quality webhook names a throughput or limit event, not the quality rating the owner's
    screen shows, so the number itself is asked. Best effort: the webhook's own facts are
    already stored, and a Meta that cannot be read now is read again at the next event.
    """
    account = await accounts.get_account(session, account_id)
    if account.phone_number_id is None:
        return
    try:
        token = await accounts.account_token(session, tenant_id=tenant_id, account=account)
        info = await graph.phone_info(phone_number_id=account.phone_number_id, token=token)
    except graph.GraphError as exc:
        if exc.token_dead:
            await token_health.mark_token_invalid(session, account_id=account_id, cause=exc.step)
        else:
            log.warning(
                "whatsapp_number_unread",
                extra={"account_id": str(account_id), "meta_code": exc.meta_code},
            )
        return
    except ProblemError:
        return
    await session.execute(
        text(
            "UPDATE whatsapp_accounts SET "
            "quality_rating = COALESCE(CAST(:qr AS text), quality_rating), "
            "messaging_limit = COALESCE(CAST(:ml AS text), messaging_limit), "
            "name_status = COALESCE(CAST(:ns AS text), name_status), updated_at = now() "
            "WHERE id = :id"
        ),
        {
            "id": account_id,
            "qr": info.quality_rating,
            "ml": info.messaging_limit,
            "ns": info.name_status,
        },
    )


async def _apply(account_id: UUID, tenant_id: UUID, event: WabaEvent) -> str:
    ids = {"tenant_id": str(tenant_id), "account_id": str(account_id), "kind": event.kind}
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE whatsapp_accounts SET last_event_at = now() WHERE id = :id"),
            {"id": account_id},
        )
        if event.kind in ("template_status", "template_category"):
            update = templates.StatusUpdate(
                meta_template_id=event.detail.get("template_id"),
                name=event.detail.get("name"),
                language=event.detail.get("language"),
                event=(event.code or "") if event.kind == "template_status" else "",
                reason=event.detail.get("reason"),
                new_category=event.code if event.kind == "template_category" else None,
            )
            status = await templates.apply_status_update(
                session, account_id=account_id, update=update
            )
            if status in ("rejected", "paused", "disabled"):
                alert("WORKER_DELIVERY", "whatsapp_template_not_usable", status=status or "", **ids)
            if event.kind == "template_category":
                alert("WORKER_DELIVERY", "whatsapp_template_recategorised", **ids)
            return status or "template_unknown"
        if event.kind == "template_quality":
            if (event.code or "").upper() == "RED":
                alert("WORKER_DELIVERY", "whatsapp_template_quality_low", **ids)
            return "quality_recorded"
        if event.kind == "account":
            code = (event.code or event.change)[:64]
            stopping = code.upper() in ACCOUNT_STOPPING
            restored = code.upper() in ACCOUNT_RESTORED
            # A routine event (a partner added, terms signed) must not replace the standing
            # word that Meta stopped this account: the owner's screen reads this column.
            await session.execute(
                text(
                    "UPDATE whatsapp_accounts SET "
                    "account_alert = CASE WHEN :stop OR :back OR status <> 'needs_attention' "
                    "THEN CAST(:code AS text) ELSE account_alert END, "
                    "account_alert_at = CASE WHEN :stop OR :back OR status <> 'needs_attention' "
                    "THEN now() ELSE account_alert_at END, "
                    "status = CASE WHEN :stop THEN 'needs_attention' "
                    "WHEN :back AND status = 'needs_attention' AND setup_error IS NULL "
                    "AND token_invalid_at IS NULL THEN 'connected' ELSE status END "
                    "WHERE id = :id AND status <> 'disconnected'"
                ),
                {"id": account_id, "code": code, "stop": stopping, "back": restored},
            )
            if code.upper() in TOKEN_GONE:
                await token_health.mark_token_invalid(session, account_id=account_id, cause=code)
            if stopping:
                alert("WORKER_DELIVERY", "whatsapp_account_restricted", meta_event=code, **ids)
            return "account_recorded"
        if event.kind == "security":
            # A new two-step PIN is how a number is moved to another WhatsApp account. The
            # client may have done it themselves, so it is put in front of an operator, no more.
            if event.code != "PIN_RESET_REQUEST":
                alert(
                    "WORKER_DELIVERY",
                    "whatsapp_number_pin_changed",
                    meta_event=event.code or "unknown",
                    **ids,
                )
            return "security_recorded"
        if event.kind in ("phone_quality", "capability"):
            await session.execute(
                text(
                    "UPDATE whatsapp_accounts SET "
                    "messaging_limit = COALESCE(CAST(:lim AS text), messaging_limit) WHERE id = :id"
                ),
                {"id": account_id, "lim": event.detail.get("limit")},
            )
            await _refresh_number(session, tenant_id=tenant_id, account_id=account_id)
            if (event.code or "").upper() in QUALITY_DROPS:
                alert("WORKER_DELIVERY", "whatsapp_number_quality_dropped", **ids)
            return "quality_recorded"
        if event.kind == "delivered":
            await session.execute(
                text("UPDATE whatsapp_accounts SET last_delivered_at = now() WHERE id = :id"),
                {"id": account_id},
            )
            return "delivery_recorded"
        if event.kind == "reply":
            from apps.api.follow_ups.runner import stop_for_reply

            sender = event.detail.get("from_e164")
            stopped = await stop_for_reply(session, phone_e164=sender) if sender else 0
            return f"reply_stopped_{stopped}"
        if event.kind == "phone_name":
            await session.execute(
                text("UPDATE whatsapp_accounts SET name_status = :ns WHERE id = :id"),
                {"id": account_id, "ns": (event.code or "")[:32] or None},
            )
            return "name_recorded"
        if event.kind == "send_failed":
            await session.execute(
                text(
                    "UPDATE whatsapp_accounts SET last_send_error = :code, "
                    "last_send_error_at = now() WHERE id = :id"
                ),
                {"id": account_id, "code": (event.code or "unknown")[:64]},
            )
            ref = event.detail.get("message_ref")
            if ref:
                # A message sent to a lead said "sent" when Meta took it; the owner reads
                # the lead's timeline, not our alert, so the failure goes there too.
                from apps.api.crm.swipe import record_whatsapp_not_delivered

                await record_whatsapp_not_delivered(session, ref=ref, meta_code=event.code)
            alert(
                "WORKER_DELIVERY",
                "whatsapp_message_not_delivered",
                episode=str(account_id),
                meta_code=event.code or "unknown",
                **ids,
            )
            return "send_failure_recorded"
    return "activity"


async def ingest_whatsapp_event(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    raw = payload.get("event")
    if not isinstance(raw, dict):
        return "malformed"
    event = event_from_payload(raw)
    inbox_id = payload.get("inbox_id")
    attempt = job_try(ctx)
    try:
        resolved = await _resolve(event.waba_id)
        if resolved is None:
            # A WABA no client has live with us (disconnected, or never ours). Nothing to do.
            log.info("whatsapp_event_unclaimed", extra={"kind": event.kind})
            outcome = "unclaimed"
        else:
            outcome = await _apply(resolved[0], resolved[1], event)
    except Exception as exc:
        # The webhook already answered Meta 200, so Meta will not redeliver: this job's
        # retries are the only ones, and arq treats a plain raise as terminal, hence
        # `Retry`. The inbox row stays open across retries so the one that succeeds can
        # close it (`mark_inbox_processed` only closes an open row), and is marked 'failed'
        # when the last attempt gives up rather than sitting at 'enqueued'.
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        await _fail_inbox(inbox_id, error=type(exc).__name__)
        alert(
            "WORKER_TERMINAL",
            "whatsapp_event_not_applied",
            detail=(
                f"a {event.kind} event from Meta for a client's WhatsApp account failed "
                f"{attempt} time(s) ({type(exc).__name__}) and was dropped"
            ),
            kind=event.kind,
        )
        return "abandoned"
    await _close_inbox(inbox_id)
    return outcome


#: When the first direct check runs, counted from submission: Meta says review "can take up
#: to 24 hours" (`whatsapp/graph.py`), plus an hour for the webhook to land first.
TEMPLATE_FIRST_CHECK_AFTER: Final = timedelta(hours=25)
#: Spacing of later checks, and how many checks run before a still-pending template alarms.
TEMPLATE_RECHECK_EVERY: Final = timedelta(hours=24)
TEMPLATE_CHECKS: Final = 3
_NOT_USABLE: Final = frozenset({"rejected", "paused", "disabled"})
#: `templates.TEMPLATE_CHECK_JOB`, spelled here because `scripts/check_job_wiring` resolves
#: an enqueued job name only through the calling file's own constants.
_CHECK_JOB: Final = "check_whatsapp_template"


async def _schedule_check(payload: dict[str, Any], *, check: int, due: datetime) -> None:
    template_id = str(payload["template_id"])
    await enqueue(
        _CHECK_JOB,
        {**payload, "check": check},
        job_id=job_id_for(_CHECK_JOB, template_id, str(check)),
        _defer_until=due,
    )


async def check_whatsapp_template(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Ask Meta for a submitted template's verdict when its webhook has not brought one.

    Queued by `templates.submit` for every template Meta accepted as pending. It waits until
    review should be over, asks `GET /<template id>`, and records the answer exactly as the
    webhook would. A template still pending after `TEMPLATE_CHECKS` checks alarms
    `whatsapp_templates_stuck_pending`: the client cannot send it and nothing else will move it.
    """
    tenant_id = UUID(str(payload["tenant_id"]))
    template_id = UUID(str(payload["template_id"]))
    check = int(payload.get("check") or 0)
    ids = {"tenant_id": str(tenant_id), "template_id": str(template_id)}
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, meta_template_id, name, language, submitted_at, account_id "
                    "FROM whatsapp_templates WHERE id = :id"
                ),
                {"id": template_id},
            )
        ).first()
        if row is None or row[0] != "pending" or row[1] is None or row[4] is None:
            return "settled"
        due = row[4] + TEMPLATE_FIRST_CHECK_AFTER + TEMPLATE_RECHECK_EVERY * check
        if datetime.now(UTC) < due:
            await _schedule_check(payload, check=check, due=due)
            return "scheduled"
        account_id = UUID(str(row[5]))
        account = await accounts.get_account(session, account_id)
        if account.status == "disconnected":
            return "disconnected"
        token: str | None
        try:
            token = await accounts.account_token(session, tenant_id=tenant_id, account=account)
        except ProblemError:
            # Read as "Meta could not be read": the next check is still scheduled, so a key
            # that stays unreadable ends in `whatsapp_templates_stuck_pending`, not silence.
            log.warning("whatsapp_template_check_no_token", extra=ids)
            token = None
    meta_id, name, language = str(row[1]), str(row[2]), str(row[3])
    word: str | None = None
    reason: str | None = None
    if token is not None:
        try:
            word, reason = await graph.template_status(template_id=meta_id, token=token)
        except graph.GraphError as exc:
            word, reason = None, None
            if exc.token_dead:
                async with tenant_session(tenant_id) as session:
                    await token_health.mark_token_invalid(
                        session, account_id=account_id, cause=exc.step
                    )
    status: str | None = "pending"
    if word is not None:
        async with tenant_session(tenant_id) as session:
            status = await templates.apply_status_update(
                session,
                account_id=account_id,
                update=templates.StatusUpdate(
                    meta_template_id=meta_id,
                    name=name,
                    language=language,
                    event=word,
                    reason=reason,
                ),
            )
    if status in _NOT_USABLE:
        alert("WORKER_DELIVERY", "whatsapp_template_not_usable", status=status or "", **ids)
    if status != "pending":
        # Meta had decided and its webhook never said so (`message_template_status_update`).
        alert(
            "WORKER_STALL",
            "webhook_silent",
            detail=(
                "Meta decided on a client's WhatsApp template and never told us. Check our "
                "webhook in Meta's app dashboard: Operations, Webhooks shows what to look for."
            ),
            episode="whatsapp",
            hook="whatsapp",
        )
        return status or "unknown"
    if check + 1 < TEMPLATE_CHECKS:
        await _schedule_check(
            payload, check=check + 1, due=datetime.now(UTC) + TEMPLATE_RECHECK_EVERY
        )
        return "still_pending"
    alert(
        "WORKER_DELIVERY",
        "whatsapp_templates_stuck_pending",
        detail=(
            f"a client's WhatsApp template is still pending at Meta after {TEMPLATE_CHECKS} "
            "daily checks (or Meta could not be read); the client cannot send it"
        ),
        **ids,
    )
    return "stuck_pending"


#: `token_health.TOKEN_CHECK_JOB`, spelled here for `scripts/check_job_wiring` (see `_CHECK_JOB`).
_TOKEN_JOB: Final = "check_whatsapp_token"


async def check_whatsapp_token(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Warn before a client's business token expires, and mark it dead once it has.

    Queued at connect when Meta states an expiry (`token_health.record_token_info`). It reads
    the account's CURRENT expiry each time, so a Reconnect that brought a new date moves the
    next run instead of alarming about the old one. Two stops: the warning,
    `whatsapp_reconnect_warning_days` before, when the owner's screen already asks for a
    Reconnect; and the expiry itself, when the token is marked invalid so nothing tries it.
    """
    tenant_id = UUID(str(payload["tenant_id"]))
    account_id = UUID(str(payload["account_id"]))
    ids = {"tenant_id": str(tenant_id), "account_id": str(account_id)}
    now = datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        account = await accounts.get_account(session, account_id)
        expires = account.token_expires_at
        if account.status == "disconnected" or account.token_invalid_at is not None:
            return "settled"
        if expires is None:
            return "no_expiry"
        if now >= expires:
            await token_health.mark_token_invalid(session, account_id=account_id, cause="expired")
            return "expired"
        warn_at = expires - timedelta(days=get_settings().whatsapp_reconnect_warning_days)
    if now < warn_at:
        due, stage = warn_at, "warn"
    else:
        alert(
            "WORKER_DELIVERY",
            "whatsapp_token_expiring",
            detail=(
                f"a client's WhatsApp key stops working on {expires.date().isoformat()}; "
                "the owner's screen asks them to press Reconnect WhatsApp"
            ),
            **ids,
        )
        due, stage = expires, "expire"
    await enqueue(
        _TOKEN_JOB,
        payload,
        job_id=job_id_for(_TOKEN_JOB, str(account_id), str(int(expires.timestamp())), stage),
        _defer_until=due,
    )
    return "warned" if stage == "expire" else "scheduled"


async def seed_whatsapp_templates(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    account_id = UUID(str(payload["account_id"]))
    ids = {"tenant_id": str(tenant_id), "account_id": str(account_id)}
    async with tenant_session(tenant_id) as session:
        account = await accounts.get_account(session, account_id)
        if account.status == "disconnected":
            return "disconnected"
        try:
            token = await accounts.account_token(session, tenant_id=tenant_id, account=account)
        except Exception:
            # Nothing else submits these templates again, so an operator must hear of it.
            alert(
                "WORKER_DELIVERY",
                "whatsapp_templates_not_submitted",
                detail="the account's key could not be read, so no template was submitted",
                reason="no_token",
                **ids,
            )
            return "no_token"
        counts = await templates.seed_standard(
            session,
            tenant_id=tenant_id,
            account_id=account_id,
            waba_id=account.waba_id,
            token=token,
        )
    if counts["failed"]:
        alert(
            "WORKER_DELIVERY",
            "whatsapp_templates_not_submitted",
            failed=str(counts["failed"]),
            **ids,
        )
    log.info("whatsapp_templates_seeded", extra={**ids, **counts})
    return "seeded"


__all__ = [
    "ACCOUNT_STOPPING",
    "TEMPLATE_CHECKS",
    "check_whatsapp_template",
    "check_whatsapp_token",
    "ingest_whatsapp_event",
    "seed_whatsapp_templates",
]
