"""The bell's feed (D-869): one list built from what already exists, plus a read mark.

Two sources, merged newest first:

* the needs-attention queue (`crm/attention.attention_queue`) — every thing the platform
  refused to do quietly, hot leads and low credit included;
* the announcements this account is shown (`announcements/service.active_for`).

Nothing the queue already holds is copied into a notifications table: a second store of the
same facts would drift from the queue the attention screen reads. What is stored is one
high-water mark per person (`notification_reads`), and "unread" is "newer than the mark".

D-1048 adds the bell's own sources (`notifications/sources.py`): items a job posted (a
finished campaign), milestones, reminders to call people and opt-outs, and it tells a "needs
you" call apart into a call-back request and a message for the owner. Each person's bell
column of the alert table (`notifications/preferences.py`) decides which rows they see; a kind
that is not a row of that table is on every bell.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.announcements import service as announcements
from apps.api.announcements.models import Tone
from apps.api.campaigns import improve
from apps.api.core.schemas import Instant
from apps.api.crm.attention import attention_queue
from apps.api.crm.stage_labels import stage_labels
from apps.api.db.base import uuid7
from apps.api.notifications import preferences, sources
from apps.api.tenancy import call_line_requests
from apps.api.tenancy.call_line_requests import LineRequest
from apps.api.tenancy.caller_words import caller_words_for

MAX_FEED: Final = 100

NotificationSource = Literal[
    "attention",
    "announcement",
    "plan",
    "call_lines",
    "campaign",
    "posted",
    "milestone",
    "reminder",
    "opt_out",
]

#: Realm-relative: the Phone numbers screen, where the "Calls at once" tile is.
CALL_LINES_HREF: Final = "/phone-number"

#: How loud each attention kind is on the bell. A kind missing here is `warning`: an
#: unlisted refusal is still something to look at.
_ATTENTION_TONE: Final[dict[str, Tone]] = {
    "lead_hot": "success",
    "inbound_stopped": "critical",
    "credit_low": "critical",
    "call_failed": "warning",
    "call_needs_you": "warning",
    "lead_blocked": "warning",
    "delivery_failed": "warning",
    "campaign_stalled": "warning",
    "kb_rejected": "warning",
    "action_broken": "warning",
    "forwarded_line_quiet": "warning",
    "caller_memory_paused": "warning",
    "rights_request_due": "warning",
}

#: A "needs you" call, told apart (W4.3): what it becomes on the bell and the end of its title.
_NEEDS_YOU_SUFFIX: Final = " needs you"
_SPLIT: Final[dict[str, tuple[str, str]]] = {
    "callback_asked": ("callback_asked", " asked for a call back"),
    "message_left": ("message_left", " left you a message"),
}


class NotificationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Unique within the feed: `<source>:<id>`.
    id: str
    source: NotificationSource
    #: The attention kind (`crm/schemas.AttentionKind`), `announcement`, or `plan_finished`.
    kind: str
    tone: Tone
    title: str
    detail: str | None
    #: Realm-relative link for an attention item; an https address or a console path for an
    #: announcement. None when there is nowhere to go.
    href: str | None
    link_label: str | None
    occurred_at: datetime
    unread: bool


class NotificationFeedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[NotificationOut]
    #: Unread among `items`.
    unread: int
    #: Everything the attention queue holds, not just this page (`AttentionOut.total`).
    attention_total: int
    #: The reader's mark; None before they have opened the bell, or for an operator viewing
    #: the account (who has no mark of their own here).
    seen_through: datetime | None


class SeenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Everything up to this instant has been seen; now when left out. A mark never moves
    #: backwards and never past now. `Instant`: a bare local time names no instant,
    #: and comparing it with the server's clock in `mark_seen` would raise, not refuse.
    through: Instant | None = None


class SeenOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seen_through: datetime | None


async def read_mark(session: AsyncSession, *, user_id: UUID | None) -> datetime | None:
    if user_id is None:
        return None
    value = (
        await session.execute(
            text("SELECT seen_through FROM notification_reads WHERE user_id = :uid"),
            {"uid": user_id},
        )
    ).scalar_one_or_none()
    return value if isinstance(value, datetime) else None


#: How far back a finished Pip plan stays on the bell (D-893).
PLAN_NOTICE_DAYS: Final = 7


@dataclass(frozen=True, slots=True)
class _FinishedPlan:
    id: UUID
    title: str
    status: str
    result: str | None
    failed_count: int
    finished_at: datetime


async def _finished_plans(session: AsyncSession, *, user_id: UUID | None) -> list[_FinishedPlan]:
    """The reader's own plans that finished or were stopped in the last week — the "when it
    finishes" notice of PIP-AGENT-PLAN §3 F3. Read from the plans themselves, not copied."""
    if user_id is None:
        return []
    rows = await session.execute(
        text(
            "SELECT id, title, status, result, failed_count, finished_at FROM copilot_plans "
            "WHERE user_id = :uid AND status IN ('done', 'cancelled') "
            "AND finished_at > now() - make_interval(days => :days) "
            "ORDER BY finished_at DESC LIMIT :lim"
        ),
        {"uid": user_id, "days": PLAN_NOTICE_DAYS, "lim": MAX_FEED},
    )
    return [
        _FinishedPlan(
            id=UUID(str(r[0])),
            title=str(r[1]),
            status=str(r[2]),
            result=r[3],
            failed_count=int(r[4]),
            finished_at=r[5],
        )
        for r in rows.all()
    ]


def _call_lines_notice(
    answered: LineRequest, unread: Callable[[datetime], bool]
) -> NotificationOut:
    """Our answer to the account's request for more calls at once, read from the request."""
    assert answered.resolved_at is not None
    tone: Tone
    if answered.status == "done":
        lines = answered.lines_granted or 0
        tone = "success"
        title = f"You can now have {lines} {'call' if lines == 1 else 'calls'} at once."
        detail = None
    else:
        tone = "warning"
        title = "We could not add more calls at once."
        detail = answered.decline_reason
    return NotificationOut(
        id=f"call_lines:{answered.id}",
        source="call_lines",
        kind=f"call_lines_{answered.status}",
        tone=tone,
        title=title,
        detail=detail,
        href=CALL_LINES_HREF,
        link_label="See your lines",
        occurred_at=answered.resolved_at,
        unread=unread(answered.resolved_at),
    )


async def feed(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID | None, limit: int
) -> NotificationFeedOut:
    mark = await read_mark(session, user_id=user_id)
    queue = await attention_queue(session, limit=limit)
    shown = await announcements.active_for(
        session, tenant_id=tenant_id, limit=announcements.MAX_ACTIVE
    )

    prefs = await preferences.read_for(session, user_id)

    def unread(at: datetime) -> bool:
        return mark is None or at > mark

    def on_bell(kind: str) -> bool:
        return prefs.allows(kind, "bell")

    asked = await sources.needs_you_split(
        session,
        [UUID(str(i["id"])) for i in queue["items"] if i["kind"] == "call_needs_you"],
    )
    items: list[NotificationOut] = []
    for item in queue["items"]:
        kind, title = str(item["kind"]), str(item["title"])
        row = preferences.ATTENTION_KIND.get(kind)
        if kind == "call_needs_you":
            row = "callback_asked" if UUID(str(item["id"])) in asked else "message_left"
            kind, suffix = _SPLIT[row]
            if title.endswith(_NEEDS_YOU_SUFFIX):
                title = title.removesuffix(_NEEDS_YOU_SUFFIX) + suffix
        if row is not None and not on_bell(row):
            continue
        items.append(
            NotificationOut(
                id=f"attention:{item['kind']}:{item['id']}",
                source="attention",
                kind=kind,
                tone=_ATTENTION_TONE.get(str(item["kind"]), "warning"),
                title=title,
                detail=str(item["detail"]) if item.get("detail") else None,
                href=item.get("href"),
                link_label=None,
                occurred_at=item["occurred_at"],
                unread=unread(item["occurred_at"]),
            )
        )
    items += [
        NotificationOut(
            id=f"announcement:{a.id}",
            source="announcement",
            kind="announcement",
            tone=a.tone,
            title=a.message,
            detail=None,
            href=a.link_url,
            link_label=a.link_label,
            occurred_at=a.starts_at,
            unread=unread(a.starts_at),
        )
        for a in shown
    ]
    items += [
        NotificationOut(
            id=f"plan:{plan.id}",
            source="plan",
            kind="plan_finished",
            tone="warning" if plan.failed_count else "success",
            title=f"{plan.title}: {'stopped' if plan.status == 'cancelled' else 'finished'}",
            detail=plan.result,
            href=None,
            link_label=None,
            occurred_at=plan.finished_at,
            unread=unread(plan.finished_at),
        )
        for plan in await _finished_plans(session, user_id=user_id)
    ]
    items += [
        _call_lines_notice(answered, unread)
        for answered in await call_line_requests.resolved_recently(session, limit=limit)
    ]
    # What a campaign changed on its own (`campaigns/improve.py`): a decided opening test,
    # hours Pip narrowed. Read from the campaigns themselves, as every source here is.
    items += [
        NotificationOut(
            id=f"campaign:{notice.id}",
            source="campaign",
            kind="campaign_improved",
            tone="success",
            title=notice.title,
            detail=notice.detail,
            href=f"/campaigns/{notice.campaign_id}",
            link_label="Open the campaign",
            occurred_at=notice.occurred_at,
            unread=unread(notice.occurred_at),
        )
        for notice in await improve.recent_notices(session, limit=limit)
    ]
    words = await caller_words_for(session, tenant_id)
    own: list[tuple[NotificationSource, sources.BellItem]] = [
        ("posted", b) for b in await sources.posted(session, limit=limit)
    ]
    if on_bell("milestone"):
        own += [
            ("milestone", b)
            for b in await sources.milestones(
                session,
                words=words,
                now=datetime.now(UTC),
                stages=await stage_labels(session, tenant_id=tenant_id),
            )
        ]
    if on_bell("reminder"):
        own += [("reminder", b) for b in await sources.reminders(session, words=words)]
    if on_bell("opt_out"):
        own += [("opt_out", b) for b in await sources.opt_outs(session)]
    items += [
        NotificationOut(
            id=b.id,
            source=source,
            kind=b.kind,
            tone=b.tone,
            title=b.title,
            detail=b.detail,
            href=b.href,
            link_label=None,
            occurred_at=b.occurred_at,
            unread=unread(b.occurred_at),
        )
        for source, b in own
        if on_bell(b.kind)
    ]
    items.sort(key=lambda n: (n.occurred_at, n.id), reverse=True)
    items = items[:limit]
    return NotificationFeedOut(
        items=items,
        unread=sum(1 for n in items if n.unread),
        attention_total=int(queue["total"]),
        seen_through=mark,
    )


async def mark_seen(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID, through: datetime | None
) -> datetime:
    """Move the person's mark forward to `through` (clamped to now). Never backwards: two
    tabs marking at once land on the later of the two."""
    now = datetime.now(UTC)
    at = now if through is None or through > now else through
    value = (
        await session.execute(
            text(
                "INSERT INTO notification_reads (id, tenant_id, user_id, seen_through, "
                "created_at, updated_at) VALUES (:id, :tid, :uid, :at, now(), now()) "
                "ON CONFLICT (tenant_id, user_id) DO UPDATE SET "
                "seen_through = GREATEST(notification_reads.seen_through, EXCLUDED.seen_through), "
                "updated_at = now() RETURNING seen_through"
            ),
            {"id": uuid7(), "tid": tenant_id, "uid": user_id, "at": at},
        )
    ).scalar_one()
    assert isinstance(value, datetime)
    return value


__all__ = [
    "MAX_FEED",
    "NotificationFeedOut",
    "NotificationOut",
    "SeenIn",
    "SeenOut",
    "feed",
    "mark_seen",
    "read_mark",
]
