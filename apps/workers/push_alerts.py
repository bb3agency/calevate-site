"""Phone alerts (D-1054): finding what a phone should hear about, and sending it.

THE SWEEP (`sweep_phone_alerts`, every minute). The bell is assembled when it is read
(`notifications/service`), so nothing announces a new item; the sweep reads the four
attention sources that reach a phone (`push.PUSH_ATTENTION_KINDS`) for each account holding a
subscription and hands every item it has not seen before to the alert gate on the `phone`
channel. The gate's row under `phone:<kind>:<id>` is what "seen before" means, so a retried or
doubled tick sends nothing twice. Only items newer than the account's first subscription and
than `LOOKBACK` are considered: turning phone alerts on never replays the backlog.

THE GATE decides for the account: quiet hours hold a hot lead until the window ends, the
daily cap folds the rest, and the always-on kinds pass straight through
(`notifications/preferences.gate`). Held and folded items go out with the release sweep as
one "N alerts waited" message (`workers/notifications.release_one`).

THE SEND (`send_push`, an outbox job keyed per delivery). Each person's own Phone cell, their
paused devices and their membership are read at send time, so a person removed from the account
or one who switched the row off hears nothing. A 404 or 410 from the push service means the
browser dropped the subscription, and the row is deleted. A retry re-sends to every device,
and the notification's tag makes a second copy replace the first without a second buzz.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.plans import IST
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.crm import attention
from apps.api.crm.attention import AttentionItem
from apps.api.db.session import admin_session, tenant_session
from apps.api.notifications import preferences, push
from apps.api.notifications.push import PushMessage
from apps.api.reliability.service import enqueue_outbox_once
from apps.workers.fleet_walk import WalkCursor, rotating_page

log = get_logger(__name__)

#: This module's own job (`send_push`), spelled here as well as in `push_routes` because
#: `check_job_wiring` reads each enqueue site's job name from its own file.
SEND_PUSH_JOB: Final = "send_push"

#: Accounts one sweep reaches; the rest wait a minute.
PUSH_TENANTS_PER_TICK: Final = 200
#: Rows read from each attention source per account per tick.
SOURCE_LIMIT: Final = 20
#: Nothing older than this reaches a phone; it is on the bell.
LOOKBACK: Final = timedelta(hours=24)
#: Devices one send reaches on one account.
MAX_DEVICES_PER_SEND: Final = 500
RETRY_BACKOFF_S: Final[tuple[float, ...]] = (20.0, 60.0)

#: The walk's name for its `fleet_walk` cursor: each tick starts after the last account reached.
SWEEP_WALK: Final = "phone-alerts"
_TENANTS = text(
    "SELECT scanned_tenant_id, first_subscribed_at FROM push_subscription_scan() "
    "WHERE CAST(:after AS uuid) IS NULL OR scanned_tenant_id > CAST(:after AS uuid) "
    "ORDER BY scanned_tenant_id LIMIT :lim"
)
_SLUG = text("SELECT slug FROM organizations WHERE deleted_at IS NULL")
_SEEN = text(
    "SELECT dedupe_key FROM notification_deliveries "
    "WHERE channel = 'phone' AND dedupe_key = ANY(:keys)"
)
_SENT_IDS = text(
    "SELECT id FROM notification_deliveries "
    "WHERE channel = 'phone' AND state = 'sent' AND dedupe_key = ANY(:keys)"
)
_DELIVERIES = text(
    "SELECT id, kind, title, detail, href, ref, dedupe_key FROM notification_deliveries "
    "WHERE channel = 'phone' AND id = ANY(:ids) ORDER BY created_at, id"
)
#: Live devices of people still on the account whose login is not deactivated.
_DEVICES = text(
    "SELECT s.id, s.user_id, s.endpoint, s.p256dh, s.auth, s.created_at "
    "FROM push_subscriptions s JOIN memberships m ON m.user_id = s.user_id "
    "JOIN users u ON u.id = s.user_id WHERE u.deactivated_at IS NULL "
    "AND (s.paused_until IS NULL OR s.paused_until <= :now) "
    "ORDER BY s.created_at, s.id LIMIT :lim"
)
_ONE_DEVICE = text(
    "SELECT s.id, s.user_id, s.endpoint, s.p256dh, s.auth, s.created_at "
    "FROM push_subscriptions s JOIN memberships m ON m.user_id = s.user_id "
    "JOIN users u ON u.id = s.user_id WHERE s.id = :id AND u.deactivated_at IS NULL"
)


def dedupe_key(item: AttentionItem, *, now: datetime) -> str:
    """One key per thing worth hearing about once. Low credit is a live state with no id of
    its own, so it is heard about once per IST day while it lasts; a line that stopped
    answering is one episode per silence."""
    if item.kind == "credit_low":
        return f"phone:credit_low:{now.astimezone(IST).date().isoformat()}"
    if item.kind == "inbound_stopped":
        return f"phone:inbound_stopped:{item.id}:{int(item.occurred_at.timestamp())}"
    return f"phone:{item.kind}:{item.id}"


async def candidates(session: AsyncSession, *, since: datetime) -> list[AttentionItem]:
    sources = [
        await attention.hot_leads(session, limit=SOURCE_LIMIT),
        await attention.failed_calls(session, limit=SOURCE_LIMIT),
        await attention.inbound_stopped(session, limit=SOURCE_LIMIT),
        await attention.low_credit(session),
    ]
    return sorted(
        (i for s in sources for i in s.items if i.occurred_at >= since),
        key=lambda i: i.occurred_at,
    )


async def sweep_one(tenant_id: UUID, *, first_subscribed_at: datetime, now: datetime) -> int:
    """Gate and queue one account's new phone alerts. Returns how many were queued."""
    since = max(first_subscribed_at, now - LOOKBACK)
    async with tenant_session(tenant_id) as session:
        items = await candidates(session, since=since)
        if not items:
            return 0
        keyed = {dedupe_key(i, now=now): i for i in items}
        seen = set((await session.execute(_SEEN, {"keys": list(keyed)})).scalars())
        fresh = [k for k in keyed if k not in seen]
        for key in fresh:
            item = keyed[key]
            await preferences.gate(
                session,
                tenant_id=tenant_id,
                kind=push.PUSH_ATTENTION_KINDS[item.kind],
                channel="phone",
                dedupe_key=key,
                title=item.title,
                detail=item.detail,
                href=item.href,
                ref={"occurred_at": item.occurred_at.isoformat()},
                now=now,
            )
        sent = [UUID(str(i)) for i in (await session.execute(_SENT_IDS, {"keys": fresh})).scalars()]
        for delivery_id in sent:
            await queue_send(session, tenant_id=tenant_id, delivery_ids=[delivery_id])
        return len(sent)


async def queue_send(session: AsyncSession, *, tenant_id: UUID, delivery_ids: list[UUID]) -> None:
    """One `send_push` for these deliveries: one alert, or the several that waited."""
    first = min(delivery_ids)
    await enqueue_outbox_once(
        session,
        job=SEND_PUSH_JOB,
        payload={"tenant_id": str(tenant_id), "delivery_ids": [str(d) for d in delivery_ids]},
        dedupe_key=f"push:{tenant_id}:{first}:{len(delivery_ids)}",
    )


async def _subscribed_accounts(after: str | None, limit: int) -> list[tuple[UUID, datetime]]:
    async with admin_session() as directory:
        rows = (await directory.execute(_TENANTS, {"after": after, "lim": limit})).all()
    return [(UUID(str(r[0])), r[1]) for r in rows]


async def sweep_phone_alerts(ctx: dict[str, Any]) -> str:
    """Every minute: new phone alerts for every account with a subscription. A failure in one
    account is counted and never stops the rest."""
    del ctx
    if push.vapid_from(get_settings()) is None:
        return "push_off"
    now = datetime.now(UTC)
    accounts = await rotating_page(
        SWEEP_WALK, _subscribed_accounts, limit=PUSH_TENANTS_PER_TICK, key=lambda a: str(a[0])
    )
    cursor = WalkCursor(SWEEP_WALK)
    queued = failed = 0
    for tenant_id, first in accounts:
        try:
            queued += await sweep_one(tenant_id, first_subscribed_at=first, now=now)
        except Exception as exc:
            failed += 1
            log.error(
                "phone_alert_sweep_failed",
                extra={"tenant_id": str(tenant_id), "error": exc.__class__.__name__},
            )
        await cursor.reached(tenant_id)
    return f"accounts={len(accounts)} queued={queued} failed={failed}"


# --- sending ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Device:
    id: UUID
    user_id: UUID
    endpoint: str
    p256dh: str
    auth: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Alert:
    kind: str
    title: str
    detail: str | None
    href: str | None
    key: str
    occurred_at: datetime


def _device(row: Any) -> Device:
    return Device(
        id=UUID(str(row[0])),
        user_id=UUID(str(row[1])),
        endpoint=str(row[2]),
        p256dh=str(row[3]),
        auth=str(row[4]),
        created_at=row[5],
    )


def _alert(row: Any) -> Alert:
    ref = row[5] or {}
    occurred = ref.get("occurred_at")
    return Alert(
        kind=str(row[1]),
        title=str(row[2]),
        detail=row[3],
        href=row[4],
        key=str(row[6]),
        occurred_at=datetime.fromisoformat(occurred)
        if occurred
        else datetime.min.replace(tzinfo=UTC),
    )


def compose(alerts: list[Alert], *, slug: str) -> PushMessage:
    """One alert as the bell words it, or several as one "waited" message."""
    if len(alerts) == 1:
        alert = alerts[0]
        return PushMessage(
            title=alert.title,
            body=alert.detail or "Open your dashboard to see it.",
            url=f"/c/{slug}{alert.href or '/attention'}",
            tag=alert.key,
            urgent=True,
        )
    more = len(alerts) - 1
    return PushMessage(
        title=f"{len(alerts)} alerts waited for you",
        body=f"{alerts[0].title}, and {more} more.",
        url=f"/c/{slug}/attention",
        tag=f"waited:{alerts[0].key}",
        urgent=False,
    )


def sample(slug: str, device_id: UUID) -> PushMessage:
    return PushMessage(
        title="This is a test alert",
        body="Phone alerts are working on this device. No call happened.",
        url=f"/c/{slug}/settings/alerts",
        tag=f"test:{device_id}",
        urgent=False,
    )


async def _targets(
    session: AsyncSession, payload: dict[str, Any], *, slug: str, now: datetime
) -> list[tuple[Device, PushMessage]]:
    if payload.get("test_device_id"):
        device_id = UUID(str(payload["test_device_id"]))
        row = (await session.execute(_ONE_DEVICE, {"id": device_id})).first()
        return [] if row is None else [(_device(row), sample(slug, device_id))]
    ids = [UUID(str(d)) for d in payload.get("delivery_ids") or []]
    alerts = [_alert(r) for r in (await session.execute(_DELIVERIES, {"ids": ids})).all()]
    if not alerts:
        return []
    rows = (await session.execute(_DEVICES, {"now": now, "lim": MAX_DEVICES_PER_SEND})).all()
    choices: dict[UUID, preferences.Preferences] = {}
    out: list[tuple[Device, PushMessage]] = []
    for device in (_device(r) for r in rows):
        if device.user_id not in choices:
            choices[device.user_id] = await preferences.read_for(session, device.user_id)
        prefs = choices[device.user_id]
        mine = [
            a
            for a in alerts
            if prefs.allows(a.kind, "phone") and device.created_at <= a.occurred_at
        ]
        if mine:
            out.append((device, compose(mine, slug=slug)))
    return out


async def send_push(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Send one phone alert (or the several that waited, or a test) to every device that
    should hear it."""
    attempt = job_try(ctx)
    vapid = push.vapid_from(get_settings())
    if vapid is None:
        return "push_off"
    tenant_id = UUID(str(payload["tenant_id"]))
    now = datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        slug = (await session.execute(_SLUG)).scalar_one_or_none()
        targets = [] if slug is None else await _targets(session, payload, slug=str(slug), now=now)
    if not targets:
        return "no_device"
    outcomes: dict[str, list[UUID]] = {"sent": [], "gone": [], "retry": [], "refused": []}
    async with push.push_client() as client:
        for device, message in targets:
            outcome, status = await push.send(
                client,
                endpoint=device.endpoint,
                p256dh=device.p256dh,
                auth=device.auth,
                message=message,
                vapid=vapid,
                now=now,
            )
            outcomes[outcome].append(device.id)
            if outcome == "refused":
                # Ids and the status only (hard rule 6): a refusal is our configuration or a
                # message the service would not take, never something to retry.
                log.warning(
                    "push_refused",
                    extra={
                        "tenant_id": str(tenant_id),
                        "device_id": str(device.id),
                        "status": status,
                    },
                )
    async with tenant_session(tenant_id) as session:
        if outcomes["gone"]:
            await session.execute(
                text("DELETE FROM push_subscriptions WHERE id = ANY(:ids)"),
                {"ids": outcomes["gone"]},
            )
        if outcomes["sent"]:
            await session.execute(
                text(
                    "UPDATE push_subscriptions SET last_sent_at = :now, updated_at = now() "
                    "WHERE id = ANY(:ids)"
                ),
                {"ids": outcomes["sent"], "now": now},
            )
    summary = " ".join(f"{k}={len(v)}" for k, v in outcomes.items() if v)
    if outcomes["retry"]:
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
        log.error(
            "push_undelivered",
            extra={"tenant_id": str(tenant_id), "devices": len(outcomes["retry"])},
        )
    return summary


__all__ = [
    "LOOKBACK",
    "PUSH_TENANTS_PER_TICK",
    "candidates",
    "compose",
    "dedupe_key",
    "queue_send",
    "sample",
    "send_push",
    "sweep_one",
    "sweep_phone_alerts",
]
