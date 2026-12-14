"""Analytics over a chosen range of IST calendar days (D-869).

Every read here is an aggregate over `calls`, `leads` and `campaigns` under the caller's
own tenant session, so RLS is the scoping and no query names a tenant. The definitions are
the ones the product already uses and are imported, never restated: "answered" is
`crm/performance.CONNECTED_SQL`, and the zone is `crm/performance.IST_ZONE`.

THE RANGE IS DAYS, NOT INSTANTS. A request names how many IST calendar days (1 to
`MAX_RANGE_DAYS`) ending on which IST date (today by default). Every bucket is an IST day or
an IST (weekday, hour), computed with `AT TIME ZONE` on the instant, so the result is the
same on a database whose session zone is UTC and on one whose zone is IST. The half-open
instant range `[start 00:00 IST, end+1 00:00 IST)` is what the `WHERE` clause compares, so
`ix_calls_tenant_started` serves the call reads.

Not cached. Each read is one or two indexed aggregates over at most a year of one account's
rows; a cache would add an invalidation question to a number a client expects to move the
moment a call ends.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.analytics.schemas import (
    CallGroupBy,
    CallGroupOut,
    CallGroupsOut,
    CampaignDayOut,
    CampaignSeriesOut,
    CampaignTimelinesOut,
    DurationGroupBy,
    DurationGroupOut,
    DurationsOut,
    HeatmapCellOut,
    HeatmapMetric,
    HeatmapOut,
    MetricKey,
    OutcomeSource,
    RangeOut,
    SpendWithheld,
    StatsMetricOut,
    StatsOut,
    SummaryBucket,
    SummaryOut,
    SummaryRowOut,
    TimelineDayOut,
    TimelineOut,
)
from apps.api.billing.history import spend_series
from apps.api.billing.plans import IST
from apps.api.core.errors import ProblemError
from apps.api.crm.lead_definition import BECAME_LEADS_SQL, GOAL_BAND
from apps.api.crm.lens import CallDirection
from apps.api.crm.performance import (
    CONNECTED_SQL,
    IST_ZONE,
    OUTCOME_GROUP_SQL,
    OUTCOME_SOURCE_SQL,
)

#: A year and a leap day: the longest window a brush chart offers, and the ceiling that
#: keeps every aggregate here inside one year of one account's rows.
MAX_RANGE_DAYS: Final = 366
DEFAULT_RANGE_DAYS: Final = 30
#: The earliest `to` a range may end on: before this platform held any call.
EARLIEST_RANGE_END: Final = date(2020, 1, 1)

#: The bin widths the ridgeline offers, in seconds, and how many bins every group gets.
#: Twenty bins at 30 s covers ten minutes, the length past which a phone enquiry is rare;
#: the last bin is open-ended so a long call is counted rather than dropped.
DURATION_BIN_WIDTHS: Final = (15, 30, 60, 120)
DURATION_BINS: Final = 20
MAX_DURATION_GROUPS: Final = 12

MAX_CAMPAIGN_SERIES: Final = 10

#: Of the range's leads, those that reached the business's goal (`crm/lead_definition.GOAL_BAND`).
HOT_STATUSES: Final = GOAL_BAND

_ONE_DP = Decimal("0.1")

#: The calls a range covers, by when they started. `:test` False leaves out free-trial and
#: paid test calls (D-697, D-859), which are the owner ringing their own agent.
_CALLS_IN_RANGE = (
    "started_at >= :start AND started_at < :end "
    "AND (CAST(:aid AS uuid) IS NULL OR agent_id = CAST(:aid AS uuid)) "
    "AND (CAST(:test AS boolean) OR NOT (trial_call OR paid_test_call)) "
    "AND forwarding_test_id IS NULL "
    "AND (CAST(:cid AS uuid) IS NULL OR campaign_id = CAST(:cid AS uuid)) "
    "AND (CAST(:lid AS uuid) IS NULL OR inbound_line_id = CAST(:lid AS uuid)) "
    "AND (CAST(:dir AS text) IS NULL OR direction = CAST(:dir AS text))"
)
#: The people who became a lead in a range (`crm/lead_definition`), dated by when they did,
#: not by when their contact row was made: every person called gets a row.
_LEADS_FROM = f"{BECAME_LEADS_SQL} AS bl"
#: A lead belongs to a campaign, a line or a direction by the call that first reached them,
#: the rule `campaign_timelines` already counts a campaign's leads by.
_LEADS_IN_RANGE = (
    "bl.became_lead_at >= :start AND bl.became_lead_at < :end "
    "AND (CAST(:aid AS uuid) IS NULL OR bl.agent_id = CAST(:aid AS uuid)) "
    "AND ((CAST(:cid AS uuid) IS NULL AND CAST(:lid AS uuid) IS NULL "
    "AND CAST(:dir AS text) IS NULL) OR EXISTS (SELECT 1 FROM calls fc "
    "WHERE fc.id = bl.first_call_id "
    "AND (CAST(:cid AS uuid) IS NULL OR fc.campaign_id = CAST(:cid AS uuid)) "
    "AND (CAST(:lid AS uuid) IS NULL OR fc.inbound_line_id = CAST(:lid AS uuid)) "
    "AND (CAST(:dir AS text) IS NULL OR fc.direction = CAST(:dir AS text))))"
)


@dataclass(frozen=True, slots=True)
class Narrowing:
    """Which calls a read covers beyond its agent: one campaign, one inbound line, one
    direction. Leads follow the call that first reached them."""

    campaign_id: UUID | None = None
    line_id: UUID | None = None
    direction: CallDirection | None = None

    @property
    def narrowed(self) -> bool:
        return (
            self.campaign_id is not None or self.line_id is not None or self.direction is not None
        )


EVERY_CALL: Final = Narrowing()


@dataclass(frozen=True, slots=True)
class Window:
    """Inclusive IST calendar days and the half-open instant range they span."""

    start: date
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def start_at(self) -> datetime:
        return datetime.combine(self.start, time.min, tzinfo=IST)

    @property
    def end_at(self) -> datetime:
        return datetime.combine(self.end + timedelta(days=1), time.min, tzinfo=IST)

    def previous(self) -> Window:
        """The same number of days immediately before."""
        return Window(
            start=self.start - timedelta(days=self.days), end=self.start - timedelta(days=1)
        )

    def out(self) -> RangeOut:
        return RangeOut(from_date=self.start, to_date=self.end, days=self.days)

    def calendar(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range(self.days)]


def today_ist(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(IST).date()


def resolve_window(*, days: int, to: date | None, now: datetime | None = None) -> Window:
    """`days` IST days ending on `to` (today when absent). The route bounds `days`; this
    refuses an end in the future, which would be a range of empty buckets that reads as a
    collapse rather than as "has not happened yet"."""
    today = today_ist(now)
    end = to or today
    if end > today:
        raise ProblemError(
            kind="validation",
            code="analytics_range_in_future",
            title="That range has not happened yet",
            detail="`to` is after today in India time.",
            remediation="Send `to` as today's date or earlier (YYYY-MM-DD, IST), or leave it out.",
        )
    if not 1 <= days <= MAX_RANGE_DAYS:
        raise ProblemError(
            kind="validation",
            code="analytics_range_too_long",
            title="That range is too long",
            detail=f"A range covers 1 to {MAX_RANGE_DAYS} days.",
            remediation=f"Send `days` between 1 and {MAX_RANGE_DAYS}.",
        )
    if end < EARLIEST_RANGE_END:
        # A window and the one before it (`Window.previous`) step back up to two ranges
        # from `end`; near `date.min` that subtraction raises `OverflowError`, a 500.
        raise ProblemError(
            kind="validation",
            code="analytics_range_too_early",
            title="That range is too early",
            detail=f"`to` is before {EARLIEST_RANGE_END.isoformat()}, when no call exists.",
            remediation="Send a later `to` (YYYY-MM-DD, IST), or leave it out.",
        )
    return Window(start=end - timedelta(days=days - 1), end=end)


def _params(
    window: Window,
    *,
    agent_id: UUID | None,
    test_calls: bool = True,
    narrow: Narrowing = EVERY_CALL,
) -> dict[str, Any]:
    return {
        "start": window.start_at,
        "end": window.end_at,
        "aid": agent_id,
        "test": test_calls,
        "cid": narrow.campaign_id,
        "lid": narrow.line_id,
        "dir": narrow.direction,
    }


# --- heatmap ------------------------------------------------------------------------

_IST_OF = "({column} AT TIME ZONE '" + IST_ZONE + "')"


def _weekday_hour_sql(table: str, column: str, where: str) -> str:
    local = _IST_OF.format(column=column)
    return (
        f"SELECT EXTRACT(ISODOW FROM {local})::int AS weekday, "
        f"EXTRACT(HOUR FROM {local})::int AS hour, count(*) AS n "
        f"FROM {table} WHERE {where} GROUP BY 1, 2"
    )


_CALLS_HEATMAP_SQL: Final = _weekday_hour_sql("calls", "started_at", _CALLS_IN_RANGE)
_LEADS_HEATMAP_SQL: Final = _weekday_hour_sql(_LEADS_FROM, "bl.became_lead_at", _LEADS_IN_RANGE)


async def heatmap(
    session: AsyncSession,
    *,
    window: Window,
    metric: HeatmapMetric,
    agent_id: UUID | None,
    test_calls: bool,
    narrow: Narrowing = EVERY_CALL,
) -> HeatmapOut:
    rows = (
        await session.execute(
            text(_CALLS_HEATMAP_SQL if metric == "calls" else _LEADS_HEATMAP_SQL),
            _params(window, agent_id=agent_id, test_calls=test_calls, narrow=narrow),
        )
    ).all()
    counts = {(int(r.weekday), int(r.hour)): int(r.n) for r in rows}
    cells = [
        HeatmapCellOut(weekday=wd, hour=hr, count=counts.get((wd, hr), 0))
        for wd in range(1, 8)
        for hr in range(24)
    ]
    return HeatmapOut(
        window=window.out(),
        metric=metric,
        total=sum(counts.values()),
        max_count=max(counts.values(), default=0),
        cells=cells,
    )


# --- durations (ridgeline) ----------------------------------------------------------

_AGENT_KEY: Final = "c.agent_id::text"
_OUTCOME_KEY: Final = "COALESCE(c.outcome_tag, 'unread')"
_GROUP_KEYS: Final[dict[str, str]] = {
    "agent": _AGENT_KEY,
    "outcome": _OUTCOME_KEY,
    "business_outcome": OUTCOME_GROUP_SQL.format(platform=_OUTCOME_KEY),
}
#: Whose word each grouping's key is; NULL where the question does not arise. Every group is a
#: key, so the read below subscripts rather than `.get()`s: `scripts/check_raw_sql.py` traces a
#: subscript of literals and cannot vouch for a method call's default.
_GROUP_SOURCES: Final[dict[str, str]] = {
    "agent": "NULL",
    "outcome": "NULL",
    "business_outcome": OUTCOME_SOURCE_SQL,
}

_DURATIONS_FROM = (
    "FROM calls c WHERE c.status = 'completed' AND c.duration_s IS NOT NULL "
    "AND c.started_at >= :start AND c.started_at < :end "
    "AND (CAST(:aid AS uuid) IS NULL OR c.agent_id = CAST(:aid AS uuid)) "
    "AND (CAST(:test AS boolean) OR NOT (c.trial_call OR c.paid_test_call)) "
    "AND c.forwarding_test_id IS NULL "
    "AND (CAST(:cid AS uuid) IS NULL OR c.campaign_id = CAST(:cid AS uuid)) "
    "AND (CAST(:lid AS uuid) IS NULL OR c.inbound_line_id = CAST(:lid AS uuid)) "
    "AND (CAST(:dir AS text) IS NULL OR c.direction = CAST(:dir AS text))"
)


def _durations_totals_sql(group_by: str) -> str:
    key = _GROUP_KEYS[group_by]
    source = _GROUP_SOURCES[group_by]
    return (
        f"SELECT {key} AS key, count(*) AS n, "
        "percentile_disc(0.5) WITHIN GROUP (ORDER BY c.duration_s) AS median_s, "
        "percentile_disc(0.9) WITHIN GROUP (ORDER BY c.duration_s) AS p90_s, "
        f"min({source}) AS source "
        f"{_DURATIONS_FROM} GROUP BY 1 ORDER BY 2 DESC, 1"
    )


def _durations_bins_sql(group_by: str) -> str:
    key = _GROUP_KEYS[group_by]
    return (
        f"SELECT {key} AS key, LEAST(c.duration_s / :bin, :last_bin) AS bin, count(*) AS n "
        f"{_DURATIONS_FROM} GROUP BY 1, 2"
    )


async def durations(
    session: AsyncSession,
    *,
    window: Window,
    group_by: DurationGroupBy,
    bin_s: int,
    limit: int,
    agent_id: UUID | None,
    test_calls: bool,
    narrow: Narrowing = EVERY_CALL,
) -> DurationsOut:
    params = _params(window, agent_id=agent_id, test_calls=test_calls, narrow=narrow)
    totals = (await session.execute(text(_durations_totals_sql(group_by)), params)).all()
    shown = totals[:limit]
    shown_keys = [str(r.key) for r in shown]
    bins = (
        await session.execute(
            text(_durations_bins_sql(group_by)),
            {**params, "bin": bin_s, "last_bin": DURATION_BINS - 1},
        )
    ).all()
    per_key: dict[str, list[int]] = {k: [0] * DURATION_BINS for k in shown_keys}
    for row in bins:
        key = str(row.key)
        if key in per_key:
            per_key[key][int(row.bin)] = int(row.n)
    labels = await _agent_names(session, shown_keys) if group_by == "agent" else {}
    return DurationsOut(
        window=window.out(),
        group_by=group_by,
        bin_s=bin_s,
        bin_edges_s=[i * bin_s for i in range(DURATION_BINS)],
        groups=[
            DurationGroupOut(
                key=str(r.key),
                label=labels.get(str(r.key), str(r.key)),
                calls=int(r.n),
                counts=per_key[str(r.key)],
                median_s=int(r.median_s),
                p90_s=int(r.p90_s),
                outcome_source=(
                    None if group_by == "agent" else cast(OutcomeSource, r.source or "platform")
                ),
            )
            for r in shown
        ],
        other_calls=sum(int(r.n) for r in totals[limit:]),
    )


async def _agent_names(session: AsyncSession, ids: Sequence[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = (
        await session.execute(
            text("SELECT id::text, name FROM agents WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": list(ids)},
        )
    ).all()
    return {str(r[0]): str(r[1]) for r in rows}


# --- timelines (brush charts) -------------------------------------------------------

_TIMELINE_SQL: Final = (
    "WITH d AS (SELECT generate_series(CAST(:start_day AS date), CAST(:end_day AS date), "
    "  interval '1 day')::date AS day), "
    "c AS (SELECT " + _IST_OF.format(column="started_at") + "::date AS day, count(*) AS calls, "
    f"  count(*) FILTER (WHERE {CONNECTED_SQL}) AS answered "
    f"  FROM calls WHERE {_CALLS_IN_RANGE} GROUP BY 1), "
    "l AS (SELECT " + _IST_OF.format(column="bl.became_lead_at") + "::date AS day, "
    f"  count(*) AS leads FROM {_LEADS_FROM} WHERE {_LEADS_IN_RANGE} GROUP BY 1) "
    "SELECT d.day, COALESCE(c.calls, 0) AS calls, COALESCE(c.answered, 0) AS answered, "
    "COALESCE(l.leads, 0) AS leads FROM d LEFT JOIN c ON c.day = d.day "
    "LEFT JOIN l ON l.day = d.day ORDER BY d.day"
)


async def timeline(
    session: AsyncSession,
    *,
    window: Window,
    agent_id: UUID | None,
    test_calls: bool,
    narrow: Narrowing = EVERY_CALL,
) -> TimelineOut:
    rows = (
        await session.execute(
            text(_TIMELINE_SQL),
            {
                **_params(window, agent_id=agent_id, test_calls=test_calls, narrow=narrow),
                "start_day": window.start,
                "end_day": window.end,
            },
        )
    ).all()
    days = [
        TimelineDayOut(
            ist_date=r.day, calls=int(r.calls), answered=int(r.answered), leads=int(r.leads)
        )
        for r in rows
    ]
    return TimelineOut(
        window=window.out(),
        days=days,
        calls=sum(d.calls for d in days),
        answered=sum(d.answered for d in days),
        leads=sum(d.leads for d in days),
    )


#: A dial is counted on the IST day it was PLACED (`created_at`): a dial the network never
#: connected has no `started_at`, and it is still a dial the campaign spent. One that was
#: never placed (`not_placed_reason`: lines full, our account refused) rang nobody.
_DIALS_RANGE = "c.created_at >= :start AND c.created_at < :end AND c.not_placed_reason IS NULL"

_TOP_CAMPAIGNS_SQL: Final = (
    "SELECT cp.id, cp.name, cp.status, count(c.id) AS dials FROM campaigns cp "
    f"JOIN calls c ON c.campaign_id = cp.id AND {_DIALS_RANGE} "
    "GROUP BY cp.id, cp.name, cp.status, cp.created_at "
    "ORDER BY dials DESC, cp.created_at DESC, cp.id LIMIT :limit"
)
_ONE_CAMPAIGN_SQL: Final = "SELECT cp.id, cp.name, cp.status FROM campaigns cp WHERE cp.id = :cid"

_CAMPAIGN_DIALS_SQL: Final = (
    "SELECT c.campaign_id, " + _IST_OF.format(column="c.created_at") + "::date AS day, "
    "count(*) AS dials, "
    f"count(*) FILTER (WHERE {CONNECTED_SQL}) "
    "AS connected "
    f"FROM calls c WHERE c.campaign_id = ANY(CAST(:ids AS uuid[])) AND {_DIALS_RANGE} GROUP BY 1, 2"
)
#: A campaign's lead is a person whose FIRST call was one of the campaign's dials and who
#: became a lead (`crm/lead_definition`), on the day they did — not every person it rang.
_CAMPAIGN_LEADS_SQL: Final = (
    "SELECT c.campaign_id, " + _IST_OF.format(column="bl.became_lead_at") + "::date AS day, "
    f"count(*) AS leads FROM {_LEADS_FROM} JOIN calls c ON c.id = bl.first_call_id "
    "WHERE c.campaign_id = ANY(CAST(:ids AS uuid[])) "
    "AND bl.became_lead_at >= :start AND bl.became_lead_at < :end GROUP BY 1, 2"
)


async def campaign_timelines(
    session: AsyncSession, *, window: Window, campaign_id: UUID | None, limit: int
) -> CampaignTimelinesOut:
    params = {"start": window.start_at, "end": window.end_at}
    if campaign_id is not None:
        heads = (await session.execute(text(_ONE_CAMPAIGN_SQL), {"cid": campaign_id})).all()
        if not heads:
            raise ProblemError.not_found("Campaign")
    else:
        heads = (await session.execute(text(_TOP_CAMPAIGNS_SQL), {**params, "limit": limit})).all()
    ids = [str(h.id) for h in heads]
    dials: dict[tuple[str, date], tuple[int, int]] = {}
    leads: dict[tuple[str, date], int] = {}
    if ids:
        for r in (await session.execute(text(_CAMPAIGN_DIALS_SQL), {**params, "ids": ids})).all():
            dials[(str(r.campaign_id), r.day)] = (int(r.dials), int(r.connected))
        for r in (await session.execute(text(_CAMPAIGN_LEADS_SQL), {**params, "ids": ids})).all():
            leads[(str(r.campaign_id), r.day)] = int(r.leads)
    series: list[CampaignSeriesOut] = []
    for head in heads:
        cid = str(head.id)
        days = [
            CampaignDayOut(
                ist_date=day,
                dials=dials.get((cid, day), (0, 0))[0],
                connected=dials.get((cid, day), (0, 0))[1],
                leads=leads.get((cid, day), 0),
            )
            for day in window.calendar()
        ]
        series.append(
            CampaignSeriesOut(
                campaign_id=head.id,
                name=str(head.name),
                status=str(head.status),
                dials=sum(d.dials for d in days),
                connected=sum(d.connected for d in days),
                leads=sum(d.leads for d in days),
                days=days,
            )
        )
    return CampaignTimelinesOut(window=window.out(), campaigns=series)


# --- stats band ---------------------------------------------------------------------

_FIGURES_SQL: Final = (
    "SELECT count(*) AS calls, "
    f"count(*) FILTER (WHERE {CONNECTED_SQL}) AS answered, "
    "avg(duration_s) FILTER (WHERE status = 'completed') AS avg_duration, "
    f"COALESCE(sum(duration_s) FILTER (WHERE {CONNECTED_SQL}), 0) AS talk_s "
    f"FROM calls WHERE {_CALLS_IN_RANGE}"
)
_LEAD_FIGURES_SQL: Final = (
    "SELECT count(*) AS leads, count(*) FILTER (WHERE bl.status = ANY(:hot)) AS hot "
    f"FROM {_LEADS_FROM} WHERE {_LEADS_IN_RANGE}"
)
#: Of the people whose call was answered in the range, those who are a lead by its end
#: (`crm/lead_definition`). People over people, so the rate cannot pass 100%: the band's
#: lead count is dated by when each person became one, and dividing it by answered CALLS
#: would mix a person count with a call count.
_INTEREST_SQL: Final = (
    "SELECT count(*) AS reached, count(bl.id) AS interested FROM "
    f"(SELECT DISTINCT lead_id FROM calls WHERE lead_id IS NOT NULL AND {CONNECTED_SQL} "
    f"AND {_CALLS_IN_RANGE}) p "
    f"LEFT JOIN {_LEADS_FROM} ON bl.id = p.lead_id AND bl.became_lead_at < :end"
)


@dataclass(frozen=True, slots=True)
class _Figures:
    calls: int
    answered: int
    avg_duration_s: Decimal | None
    talk_minutes: Decimal
    leads: int
    hot_leads: int
    reached: int
    interested: int

    @property
    def answer_rate_pct(self) -> Decimal | None:
        return _rate(self.answered, self.calls)

    @property
    def interested_rate_pct(self) -> Decimal | None:
        return _rate(self.interested, self.reached)


def _rate(part: int, whole: int) -> Decimal | None:
    if whole == 0:
        return None
    return (Decimal(part) * 100 / Decimal(whole)).quantize(_ONE_DP, rounding=ROUND_HALF_UP)


async def _figures(
    session: AsyncSession,
    window: Window,
    *,
    agent_id: UUID | None,
    test_calls: bool,
    narrow: Narrowing,
) -> _Figures:
    params = _params(window, agent_id=agent_id, test_calls=test_calls, narrow=narrow)
    calls = (await session.execute(text(_FIGURES_SQL), params)).one()
    lead_row = (
        await session.execute(text(_LEAD_FIGURES_SQL), {**params, "hot": list(HOT_STATUSES)})
    ).one()
    interest = (await session.execute(text(_INTEREST_SQL), params)).one()
    avg = calls.avg_duration
    return _Figures(
        calls=int(calls.calls),
        answered=int(calls.answered),
        avg_duration_s=None
        if avg is None
        else Decimal(str(avg)).quantize(Decimal("1"), rounding=ROUND_HALF_UP),
        talk_minutes=(Decimal(int(calls.talk_s)) / 60).quantize(_ONE_DP, rounding=ROUND_HALF_UP),
        leads=int(lead_row.leads),
        hot_leads=int(lead_row.hot),
        reached=int(interest.reached),
        interested=int(interest.interested),
    )


def change_pct(value: Decimal | None, previous: Decimal | None) -> Decimal | None:
    """Percentage change, 1 dp; None when there is nothing to compare against."""
    if value is None or previous is None or previous == 0:
        return None
    return ((value - previous) * 100 / previous).quantize(_ONE_DP, rounding=ROUND_HALF_UP)


def _metric(
    key: MetricKey,
    value: Decimal | None,
    previous: Decimal | None,
    *,
    higher_is_better: bool = True,
) -> StatsMetricOut:
    return StatsMetricOut(
        key=key,
        value=value,
        previous=previous,
        change_pct=change_pct(value, previous),
        higher_is_better=higher_is_better,
    )


def spend_withheld(
    *, may_see_spend: bool, agent_id: UUID | None, narrow: Narrowing
) -> SpendWithheld | None:
    """Why a read may not carry the wallet's spend, or None when it may."""
    if not may_see_spend:
        return "no_billing_access"
    if agent_id is not None:
        return "one_agent"
    if narrow.narrowed:
        return "narrowed"
    return None


async def stats(
    session: AsyncSession,
    *,
    window: Window,
    agent_id: UUID | None,
    test_calls: bool,
    narrow: Narrowing = EVERY_CALL,
    tenant_id: UUID | None = None,
    may_see_spend: bool = False,
) -> StatsOut:
    """The band. Spend is the wallet's for the whole account, so it is added only for a
    reader who may see billing and an unnarrowed read (`spend_withheld`)."""
    before = window.previous()
    now = await _figures(session, window, agent_id=agent_id, test_calls=test_calls, narrow=narrow)
    then = await _figures(session, before, agent_id=agent_id, test_calls=test_calls, narrow=narrow)
    withheld = spend_withheld(
        may_see_spend=may_see_spend and tenant_id is not None, agent_id=agent_id, narrow=narrow
    )
    spend: list[StatsMetricOut] = []
    if withheld is None and tenant_id is not None:
        spent_now = await spend_series(
            session, tenant_id=tenant_id, start=window.start, end=window.end
        )
        spent_then = await spend_series(
            session, tenant_id=tenant_id, start=before.start, end=before.end
        )
        spend.append(
            _metric("spent_inr", spent_now.spent_inr, spent_then.spent_inr, higher_is_better=False)
        )

    def count(value: int) -> Decimal:
        return Decimal(value)

    return StatsOut(
        window=window.out(),
        previous_window=before.out(),
        metrics=[
            _metric("calls", count(now.calls), count(then.calls)),
            _metric("answered", count(now.answered), count(then.answered)),
            _metric("answer_rate_pct", now.answer_rate_pct, then.answer_rate_pct),
            _metric("leads", count(now.leads), count(then.leads)),
            _metric("hot_leads", count(now.hot_leads), count(then.hot_leads)),
            _metric("avg_duration_s", now.avg_duration_s, then.avg_duration_s),
            _metric("talk_minutes", now.talk_minutes, then.talk_minutes),
            _metric("interested_rate_pct", now.interested_rate_pct, then.interested_rate_pct),
            *spend,
        ],
        spend_withheld=withheld,
    )


# --- calls grouped by caller, outcome or agent ----------------------------------------

MAX_CALL_GROUPS: Final = 50

#: The other party's number: who called in, or who was rung.
#: A forwarded call that showed the business's own number (D-746) has no number of its own
#: to group by, or every such caller with no lead would merge into one.
_PARTY = (
    "CASE WHEN direction <> 'inbound' THEN to_e164 WHEN caller_id_hidden THEN NULL "
    "ELSE from_e164 END"
)
_GROUP_KEY: Final[dict[CallGroupBy, str]] = {
    # A caller is their lead; a call no lead was filed for is grouped by its number, and
    # one with no number stands alone rather than merging every unknown caller into one.
    "caller": f"COALESCE(lead_id::text, 'n:' || {_PARTY}, 'c:' || id::text)",
    "outcome": "COALESCE(outcome_tag, '')",
    "agent": "agent_id::text",
}


def _groups_sql(by: CallGroupBy) -> str:
    # A caller with no lead name is named from the campaign list that holds their number:
    # the people a campaign rang were named by the owner who uploaded the list. Matched on
    # the number rather than the call's campaign, so a listed person who rings back is named
    # too. Only the caller grouping reads it, and only for the rows the page shows.
    listed = (
        "(SELECT cc.name FROM campaign_contacts cc WHERE cc.phone_e164 = g.party "
        "AND btrim(cc.name) <> '' ORDER BY cc.created_at DESC LIMIT 1)"
        if by == "caller"
        else "NULL"
    )
    return (
        f"WITH g AS (SELECT {_GROUP_KEY[by]} AS k, count(*) AS calls, "
        f"count(*) FILTER (WHERE {CONNECTED_SQL}) AS answered, max(started_at) AS latest_at, "
        "(array_agg(id ORDER BY started_at DESC))[1] AS latest_call_id, "
        "(array_agg(status ORDER BY started_at DESC))[1] AS latest_status, "
        "(array_agg(outcome_tag ORDER BY started_at DESC))[1] AS latest_outcome, "
        "(array_agg(business_outcome_label ORDER BY started_at DESC))[1] AS latest_business, "
        "(array_agg(lead_id ORDER BY started_at DESC))[1] AS lead_id, "
        f"(array_agg({_PARTY} ORDER BY started_at DESC))[1] AS party "
        f"FROM calls WHERE {_CALLS_IN_RANGE} GROUP BY 1) "
        "SELECT k, calls, answered, latest_at, latest_call_id, latest_status, latest_outcome, "
        f"latest_business, lead_id, right(party, 2) AS tail, {listed} AS listed_name "
        "FROM g WHERE calls >= :min ORDER BY calls DESC, latest_at DESC NULLS LAST, k "
        "LIMIT :limit"
    )


_TOTALS_SQL: Final = (
    "SELECT COALESCE(sum(n), 0) AS calls, count(*) FILTER (WHERE n >= 2) AS repeats, "
    "count(*) FILTER (WHERE n >= :min) AS total "
    "FROM (SELECT {key} AS k, count(*) AS n FROM calls WHERE " + _CALLS_IN_RANGE + " GROUP BY 1) g"
)


async def _lead_names(session: AsyncSession, ids: Sequence[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = (
        await session.execute(
            text(
                "SELECT id::text, name FROM leads WHERE id = ANY(CAST(:ids AS uuid[])) "
                "AND deleted_at IS NULL AND name IS NOT NULL"
            ),
            {"ids": list(ids)},
        )
    ).all()
    return {str(r[0]): str(r[1]) for r in rows}


async def call_groups(
    session: AsyncSession,
    *,
    window: Window,
    by: CallGroupBy,
    agent_id: UUID | None,
    test_calls: bool,
    min_calls: int = 1,
    limit: int = 25,
    narrow: Narrowing = EVERY_CALL,
) -> CallGroupsOut:
    """Every call in the window, counted per caller, outcome or agent, in one aggregate.

    This is the answer to "who called more than once" and "how many ended in a booking":
    the counts cover every call in the range, and only the rows are paged. A caller is
    the lead the call was filed under, else the other party's number; the number never
    leaves the query except as its last two digits. A caller is named by their lead, else
    by the campaign list that holds their number."""
    params = {
        **_params(window, agent_id=agent_id, test_calls=test_calls, narrow=narrow),
        "min": max(1, min_calls),
        "limit": max(1, min(limit, MAX_CALL_GROUPS)),
    }
    rows = (await session.execute(text(_groups_sql(by)), params)).all()
    counted = (await session.execute(text(_TOTALS_SQL.format(key=_GROUP_KEY[by])), params)).one()
    keys = [str(r.k) for r in rows]
    if by == "agent":
        labels = await _agent_names(session, keys)
    elif by == "caller":
        labels = await _lead_names(session, [str(r.lead_id) for r in rows if r.lead_id])
    else:
        labels = {}
    groups = [
        CallGroupOut(
            key=str(r.k) if not str(r.k).startswith(("n:", "c:")) else "number",
            label=(
                labels.get(str(r.lead_id)) or r.listed_name
                if by == "caller"
                else labels.get(str(r.k))
            ),
            lead_id=r.lead_id if by == "caller" else None,
            number_tail=(str(r.tail) if r.tail else None) if by == "caller" else None,
            calls=int(r.calls),
            answered=int(r.answered),
            latest_at=r.latest_at,
            latest_call_id=r.latest_call_id,
            latest_status=r.latest_status,
            latest_outcome=r.latest_outcome,
            latest_business_outcome_label=r.latest_business,
        )
        for r in rows
    ]
    return CallGroupsOut(
        window=window.out(),
        by=by,
        calls=int(counted.calls),
        groups_total=int(counted.total),
        repeat_groups=int(counted.repeats),
        min_calls=max(1, min_calls),
        groups=groups,
    )


# --- summary by day, week or month ---------------------------------------------------


def summary_buckets(window: Window, bucket: SummaryBucket) -> list[tuple[date, date]]:
    """The window cut into IST days, Monday-first IST weeks or IST calendar months, oldest
    first; the first and last bucket are clipped to the window rather than reaching past
    it, so every total covers exactly the days asked for."""
    found: list[tuple[date, date]] = []
    day = window.start
    while day <= window.end:
        if bucket == "day":
            last = day
        elif bucket == "week":
            last = day + timedelta(days=6 - day.weekday())
        else:
            last = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        last = min(last, window.end)
        found.append((day, last))
        day = last + timedelta(days=1)
    return found


async def summary(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    window: Window,
    bucket: SummaryBucket,
    agent_id: UUID | None,
    test_calls: bool,
    may_see_spend: bool,
    narrow: Narrowing = EVERY_CALL,
) -> SummaryOut:
    """`timeline`'s days and `billing/history.spend_series`' days, summed into buckets.

    Built from the two daily series rather than a third query so a week here is exactly
    the seven days the chart and the wallet's spend list show. Spend is the wallet's,
    which is debited per account: with one agent picked it is withheld rather than shown
    as the account's, and a reader without `billing:read` never receives it."""

    line = await timeline(
        session, window=window, agent_id=agent_id, test_calls=test_calls, narrow=narrow
    )
    withheld = spend_withheld(may_see_spend=may_see_spend, agent_id=agent_id, narrow=narrow)
    spent_by_day: dict[date, Decimal] = {}
    total_spent: Decimal | None = None
    if withheld is None:
        series = await spend_series(
            session, tenant_id=tenant_id, start=window.start, end=window.end
        )
        spent_by_day = {day.day: day.spent_inr for day in series.days}
        total_spent = series.spent_inr
    rows: list[SummaryRowOut] = []
    for first, last in summary_buckets(window, bucket):
        days = [d for d in line.days if first <= d.ist_date <= last]
        spent = (
            None
            if withheld is not None
            else sum((spent_by_day.get(d.ist_date, Decimal(0)) for d in days), Decimal(0))
        )
        rows.append(
            SummaryRowOut(
                from_date=first,
                to_date=last,
                calls=sum(d.calls for d in days),
                answered=sum(d.answered for d in days),
                leads=sum(d.leads for d in days),
                spent_inr=None if spent is None else str(spent),
            )
        )
    return SummaryOut(
        window=window.out(),
        bucket=bucket,
        rows=rows,
        calls=line.calls,
        answered=line.answered,
        leads=line.leads,
        spent_inr=None if total_spent is None else str(total_spent),
        spend_withheld=withheld,
    )


__all__ = [
    "DEFAULT_RANGE_DAYS",
    "DURATION_BINS",
    "DURATION_BIN_WIDTHS",
    "EVERY_CALL",
    "MAX_CALL_GROUPS",
    "MAX_CAMPAIGN_SERIES",
    "MAX_DURATION_GROUPS",
    "MAX_RANGE_DAYS",
    "Narrowing",
    "Window",
    "call_groups",
    "campaign_timelines",
    "change_pct",
    "durations",
    "heatmap",
    "resolve_window",
    "spend_withheld",
    "stats",
    "summary",
    "summary_buckets",
    "timeline",
]
