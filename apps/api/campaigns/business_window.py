"""When a campaign may call: its own hours and days, else the business's (Leads & hours).

The business keeps one set of calling hours and days for the whole account
(`lead_call_policies`, the "When to call" card). A campaign that set none of its own calls
inside the business's; one that set its own keeps them, still inside the platform's
09:00-21:00 IST, which is the law and is enforced per dial by the compliance gate whatever
either of these says. Hours and days resolve separately: a campaign may keep the
business's days and narrow the hours, or the other way round.

`effective_hours_sql` is the one place that resolves the two, in the statement that reads
the campaign, so the dispatcher, the per-dial re-check, the retry spreader, call-backs held
by a pause, the after-call booking and the campaign screen all read the same window. Its
value has the stored `calling_hours` shape plus an optional `days` list, and is NULL when
neither the campaign nor the business narrows anything.

Holidays are not here: the business's one holiday list closes every campaign as it is
(`campaigns.service.holiday_today`), with its own rule and its own screen line.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from apps.api.core.errors import ProblemError
from apps.api.ingest.models import WEEKDAYS


def _plan_column(column: str, alias: str) -> str:
    """`column` of the business's row for the campaign aliased `alias`; one row per tenant
    (`uq_lead_call_policies_tenant`)."""
    return f"(SELECT {column} FROM lead_call_policies p WHERE p.tenant_id = {alias}.tenant_id)"


def effective_hours_sql(alias: str = "c") -> str:
    """A jsonb expression: `{start, end, days}` for the campaign aliased `alias`, each key
    the campaign's own or else the business's, the keys neither sets left out, NULL when
    none is set. `time::text` is `HH:MM:SS`, so its first five characters are the stored
    `HH:MM`."""
    return (
        "NULLIF(jsonb_strip_nulls(jsonb_build_object("
        f"'start', coalesce({alias}.calling_hours->>'start', "
        f"{_plan_column('substr(p.hours_start::text, 1, 5)', alias)}), "
        f"'end', coalesce({alias}.calling_hours->>'end', "
        f"{_plan_column('substr(p.hours_end::text, 1, 5)', alias)}), "
        f"'days', coalesce(to_jsonb({alias}.calling_days), "
        f"{_plan_column('to_jsonb(p.days)', alias)})"
        ")), '{}'::jsonb)"
    )


def calling_days_of(window: Mapping[str, Any] | None) -> frozenset[str] | None:
    """The weekdays a window allows, or None when it does not limit the days."""
    if not window:
        return None
    days = window.get("days")
    if not isinstance(days, list):
        return None
    return frozenset(str(day) for day in days)


def day_open(window: Mapping[str, Any] | None, day: date) -> bool:
    """May a campaign with this window call on `day` (an IST date)? An empty list fails
    closed: nothing writes one (the CHECKs refuse it), so it is a window we cannot read."""
    days = calling_days_of(window)
    return days is None or WEEKDAYS[day.weekday()] in days


def validated_days(days: Iterable[str]) -> list[str]:
    """`days` as stored: known weekdays, Monday first, each once, at least one; else a 422."""
    chosen = set(days)
    ordered = [day for day in WEEKDAYS if day in chosen]
    if not ordered or len(ordered) != len(chosen):
        raise ProblemError(
            kind="validation",
            code="campaign_days_invalid",
            title="Choose the calling days",
            detail="Choose at least one day to call on.",
            fields=[{"field": "calling_days", "rule": "days", "message": "at least one day"}],
        )
    return ordered


__all__ = ["day_open", "effective_hours_sql", "validated_days"]
