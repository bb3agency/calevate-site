"""FLOWS §3's after-hours flag: the reader for a business's opening hours.

FLOWS.md:100 says it in one sentence — *"agent runs 24/7 by default; `after_hours` flag
set from business_hours → dashboard 'after-hours captured' metric; escalation rules can
differ after hours"*. The hours are the client's business profile
(`business_profiles.hours`, D-695), shared by every agent of the client.

**Whose timezone is the window in? IST — `Asia/Kolkata`, by name, never by a fixed
offset.**

The stored value is a human answer to a human question ("what time do you open?") typed
by an Indian SMB. It is wall-clock local time, and it carries no zone of its own:
`{"mon": {"opens": "09:30", "closes": "18:00"}}` is 09:30 in the shop, not 09:30 UTC.
Three facts make IST the correct and only defensible reading:

1. Every tenant is an Indian SMB (BRD §1, Telugu-first), and India is one zone.
2. No table holds a timezone (DATA-MODEL §2/§3), so
   there is no per-tenant zone to prefer even if we wanted one. A tenant outside IST is
   a schema change plus a migration, not a default to guess at here.
3. The repo already made this choice everywhere else time meets a human: `crm.performance`
   renders its busiest-hours histogram `AT TIME ZONE 'Asia/Kolkata'`, and billing months
   are IST months. A second convention would put two different "days" on one dashboard.

The stored windows are read in `calevate_shared.calling_window.IST`, the named zone
`Asia/Kolkata` rather than `+05:30`, for the same reason `IST_HOUR_SQL` uses
the name: an offset is a fact about today, a zone is a fact about the calendar. India
has not changed its offset since 1945, but a comparison written as arithmetic is one
that silently encodes "the DB session is in UTC" — the exact bug this docstring exists
to keep out.

**The three answers.** `is_after_hours` returns a THREE-valued result, and the third
value is the point:

* `False` — the instant falls inside a recorded open window.
* `True`  — the instant falls outside every recorded window for a day whose hours we
  actually know (including a day recorded closed).
* `None`  — *we do not know*: `business_hours` is NULL/empty, or the relevant day has no
  entry. FLOWS §3's default is that the agent runs 24/7, so an agent nobody gave hours
  to must never be reported as shut; and `DayHours` itself draws the line — "we do not
  open on Sunday" and "nobody filled Sunday in" are different answers. Callers count
  `True`, and count nothing for `None`.

**Midnight-spanning windows.** `{"sat": {"opens": "18:00", "closes": "02:00"}}` means
Saturday evening until Sunday morning. 01:00 on Sunday is INSIDE Saturday's window even
when Sunday itself is recorded closed, so every evaluation looks at the previous day's
window as well as today's. A same-day `opens <= t < closes` comparison — the obvious
implementation — reports that bar as shut during its busiest hour.

`opens` is inclusive, `closes` is exclusive: a call landing exactly at closing time is
after-hours, which is the reading that makes "18:00" mean "we stop at 18:00".
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, time
from typing import Any

from calevate_shared.calling_window import IST
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# `tenancy.business_profile.DAYS`' order, indexed the way `datetime.weekday()` counts:
# Monday = 0. Duplicated rather than imported: this module is on the call pipeline's read
# path and stays free of the profile module's imports.
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _window(raw: Any) -> tuple[time, time] | None:
    """One day's `{"opens": "09:30", "closes": "18:00"}` → the pair, or None if the
    value cannot be read as a window.

    The column is JSONB written by an admin form, so a malformed value must degrade
    rather than raise inside a worker mid-pipeline — and it degrades to UNKNOWN, not to
    closed. The stored `null` that means "closed" is recognised by the caller before it
    ever gets here; a shape we cannot parse is a shape we cannot draw conclusions from.
    """
    if not isinstance(raw, Mapping):
        return None
    opens, closes = raw.get("opens"), raw.get("closes")
    if not isinstance(opens, str) or not isinstance(closes, str):
        return None
    try:
        return time.fromisoformat(opens), time.fromisoformat(closes)
    except ValueError:
        return None


def _covers(window: tuple[time, time], at: time, *, from_previous_day: bool) -> bool:
    """Does `window` contain the local time `at`?

    A window whose `closes` is not after its `opens` spans midnight. Read from the day
    it STARTS on, it covers `opens..24:00`; read from the following day it covers
    `00:00..closes`. A window that does not span midnight covers nothing on the next
    day, which is why `from_previous_day` is not a symmetric flag.
    """
    opens, closes = window
    spans_midnight = closes <= opens
    if from_previous_day:
        return spans_midnight and at < closes
    if spans_midnight:
        return at >= opens
    return opens <= at < closes


def is_after_hours(business_hours: Mapping[str, Any] | None, at: datetime) -> bool | None:
    """Was `at` outside this agent's business hours? `None` when we cannot know.

    `at` is an instant — the timezone-aware `calls.started_at` the DB stores in UTC. It
    is converted to IST before anything is compared, because the stored window is IST
    wall clock (module docstring). A NAIVE datetime is refused rather than assumed: the
    two plausible assumptions (UTC, IST) are 5h30m apart and both are silent, which is
    precisely how a call at 03:00 gets filed as a lunchtime enquiry.
    """
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("is_after_hours needs an aware datetime; calls.started_at is timestamptz")
    if not business_hours:
        return None

    local = at.astimezone(IST)
    today_key = DAYS[local.weekday()]
    yesterday_key = DAYS[(local.weekday() - 1) % 7]
    clock = local.timetz().replace(tzinfo=None)

    # Yesterday's window first: it is the one that can still be running past midnight,
    # and it wins even over a day recorded closed.
    spill = _window(business_hours.get(yesterday_key))
    if spill is not None and _covers(spill, clock, from_previous_day=True):
        return False

    if today_key not in business_hours:
        # Nobody filled this day in. Not open, not closed — unknown (FLOWS §3: 24/7 by
        # default), so the caller counts it as neither.
        return None
    raw_today = business_hours[today_key]
    if raw_today is None:
        return True  # recorded closed, and no window spilled over into it
    today = _window(raw_today)
    if today is None:
        return None  # stored shape we cannot read — unknown, never "closed"
    return not _covers(today, clock, from_previous_day=False)


async def count_after_hours_calls(session: AsyncSession, *, since: datetime) -> int:
    """The "after-hours captured" tile (FLOWS §3, BRD §2, SURFACES §3), per business hours.

    Evaluated in Python rather than SQL deliberately: the midnight-spanning rule above needs
    the PREVIOUS day's window, which in SQL is a self-join against a JSONB object keyed by
    weekday name, and the arithmetic would then exist twice.

    The hours are the client's one business profile (D-695), read once; the calls query
    returns one timestamp per call in the window, bounded by platform capacity
    (`engine/dial_lines.engine_concurrency_cap`), not by the tenant's history.

    Runs inside the caller's tenant-scoped session, so RLS decides which profile and which
    calls are visible (hard rule 1). It counts only `True`: with no hours recorded every
    call is UNKNOWN, and the count is zero. Test calls are not captured business: they are
    left out by the predicate the rest of the dashboard uses (`REAL_CALL_SQL`).
    """
    # Imported here: `crm.schemas` imports the agents package at load, which imports this
    # module through `handoff`, so a top-level import of `crm` would be a cycle.
    from apps.api.crm.lead_definition import REAL_CALL_SQL

    raw = (await session.execute(text("SELECT hours FROM business_profiles LIMIT 1"))).scalar()
    hours: Mapping[str, Any] | None = raw if isinstance(raw, dict) and raw else None
    if hours is None:
        return 0
    rows = (
        await session.execute(
            text(f"SELECT started_at FROM calls c WHERE started_at >= :since AND {REAL_CALL_SQL}"),
            {"since": since},
        )
    ).all()
    return sum(1 for (started_at,) in rows if is_after_hours(hours, started_at) is True)


#: One day's stored window, for a reader outside this module (`ingest.lead_policy`).
day_window = _window

__all__ = ["DAYS", "count_after_hours_calls", "day_window", "is_after_hours"]
