"""The owner's daily summary (D-944): what the phones brought, in one short message a day.

Each summary covers from where the one before it stopped (`window_for`), so a call late in the
evening is in the next one rather than in none. The first covers its day from midnight.

The owner opts in (`organizations.owner_digest_enabled`, off for every account until they
turn it on); `workers/owner_digest` sends it once a day by email to the account's owners and
billing address, and by WhatsApp to the owner where their WhatsApp opt-in is on file.

WHAT EACH CHANNEL CARRIES, AND WHY THEY DIFFER. The WhatsApp template carries counts and
rupees only: Calevate's WhatsApp account goes through a foreign processor, and the platform's
templates carry no caller's details (`workers/whatsapp.py`, the hot-lead reasoning). The email
also names the top three people who reached a goal and are waiting, each by the business's
own outcome for their call, the name whole and the number masked to its last two
digits, the hot-lead email's rule (`workers/notifications._compose`): a name is what makes the
lead recognisable and nobody can ring it; the full number stays behind the dashboard login.

Figures: answered calls by `crm/performance.CONNECTED_SQL`; missed = inbound calls that did not
connect; the owner's own test calls left out; leads are the people who became a lead that day
(`crm/lead_definition`), not everyone called; spend is what left the wallet that day
(`billing/history.spend_series`); follow-ups waiting are open call-backs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.analytics.proof import per_unit
from apps.api.billing.display import display_inr
from apps.api.billing.history import spent_between
from apps.api.billing.plans import IST
from apps.api.core.console_links import CONSOLE_BASE
from apps.api.core.errors import ProblemError
from apps.api.crm.attention import goal_outcome_labels
from apps.api.crm.lead_definition import (
    BECAME_LEADS_SQL,
    GOAL_BAND,
    goal_reached_words,
    stage_name,
)
from apps.api.crm.lens import CALL_AT, CALL_STATUS_GROUPS
from apps.api.crm.performance import CONNECTED_SQL
from apps.api.crm.stage_labels import stage_labels
from apps.api.tenancy.caller_words import CallerWords, caller_words_for
from apps.workers.redaction import redact

#: When the summary goes (D-1048): `evening` (20:58 IST) covers up to `EVENING_CUT`, `morning`
#: (08:00 IST) the day before, whole.
Slot = Literal["evening", "morning"]
SLOTS: Final[tuple[Slot, ...]] = ("evening", "morning")

#: Where an evening summary stops, IST. Just before it is sent, so what was being written at
#: that moment is either there to be read or plainly the next summary's.
EVENING_CUT: Final = time(20, 55)
#: A call with no meter row yet is taken to settle this long after it ended: long enough that a
#: call still being written up is left to the next summary, which then counts it once.
UNSETTLED_FOR: Final = timedelta(hours=1)

#: People who reached a goal and are waiting, named in the email.
TOP_HOT_LEADS: Final = 3
#: A name is cut to this many characters in the email.
NAME_MAX: Final = 40


@dataclass(frozen=True, slots=True)
class HotLead:
    #: The lead's name on one line, or None when none was captured.
    name: str | None
    #: The number masked to its last two digits (`redaction.PHONE_MASK`).
    phone_masked: str
    #: The business's own outcome their latest goal call ended on, or None.
    goal: str | None = None


@dataclass(frozen=True, slots=True)
class Window:
    """The stretch `[start, end)` one summary covers."""

    start: datetime
    end: datetime


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=IST)


def _cut(day: date, slot: Slot) -> datetime:
    """Where the summary of `day` stops."""
    if slot == "morning":
        return _midnight(day + timedelta(days=1))
    return datetime.combine(day, EVENING_CUT, tzinfo=IST)


def window_for(day: date, slot: Slot, *, previous: date | None) -> Window:
    """From where the last summary (`owner_digest_sent_on`) stopped to where this one does. A
    day nobody could be sent its summary is in the next, because its claim was put back."""
    start = _midnight(day) if previous is None or previous >= day else _cut(previous, slot)
    return Window(start=start, end=_cut(day, slot))


def _clock(at: datetime) -> str:
    local = at.astimezone(IST)
    hour = local.strftime("%I").lstrip("0")
    return f"{local.day} {local:%b}, {hour}:{local:%M} {local:%p}".replace("AM", "am").replace(
        "PM", "pm"
    )


@dataclass(frozen=True, slots=True)
class DailySummary:
    day: date
    business_name: str
    slug: str
    answered: int
    missed: int
    leads: int
    #: Of `leads`, those that reached the business's goal (`GOAL_BAND`).
    hot_leads: int
    top_hot: tuple[HotLead, ...]
    spent_inr: Decimal
    per_lead_inr: Decimal | None
    follow_ups_waiting: int
    #: What this business calls a lead; the platform's words until it is judged.
    words: CallerWords = field(default_factory=CallerWords)
    slot: Slot = "evening"
    #: The business's own stage names (`crm.stage_labels`); `{}` reads the platform's.
    stages: dict[str, str] = field(default_factory=dict)
    #: What the figures cover; None is the whole of `day`.
    window: Window | None = None

    @property
    def when(self) -> str:
        """What the figures cover, as the owner reads it in a sentence."""
        plain = "yesterday" if self.slot == "morning" else "today"
        if self.window is None or self.window.start >= _midnight(self.day):
            return plain
        since = self.window.start.astimezone(IST)
        if self.slot == "morning":
            return f"since {since.day} {since:%b}"
        if self.window.start == _cut(self.day - timedelta(days=1), "evening"):
            return "since yesterday evening"
        return f"since the evening of {since.day} {since:%b}"

    @property
    def covers(self) -> str | None:
        """The exact stretch, on an evening summary: its day is not over when it is sent."""
        if self.window is None or self.slot == "morning":
            return None
        return (
            f"This covers {_clock(self.window.start)} to {_clock(self.window.end)}. "
            "Anything later is in your next summary."
        )

    @property
    def dashboard_url(self) -> str:
        return f"{CONSOLE_BASE}/c/{self.slug}"

    @property
    def settings_url(self) -> str:
        return f"{CONSOLE_BASE}/c/{self.slug}/settings/alerts"

    @property
    def quiet(self) -> bool:
        """Nothing happened: no call, no lead, nothing waiting, nothing spent."""
        return (
            not (self.answered or self.missed or self.leads or self.follow_ups_waiting)
            and self.spent_inr == 0
        )


def _one_line(value: str | None) -> str | None:
    line = " ".join((value or "").split())[:NAME_MAX]
    return line or None


#: Missed is the call log's own group, so a caller still on the line when the evening summary
#: goes out is not one, and a call is filed under the day the log files it under.
_CALLS_SQL: Final = text(
    f"SELECT count(*) FILTER (WHERE {CONNECTED_SQL}), "
    "count(*) FILTER (WHERE c.direction = 'inbound' AND c.status = ANY(:missed)) "
    f"FROM calls c WHERE {CALL_AT} >= :start AND {CALL_AT} < :end "
    "AND NOT (trial_call OR paid_test_call) AND forwarding_test_id IS NULL"
)
#: The evening's calls, by when each was settled rather than when it began: a caller on the line
#: at the cut is in no summary yet, and is in exactly the next one however long they talk. The
#: meter row is written once per call, when it settles, and is never rewritten.
_SETTLED_CALLS_SQL: Final = text(
    f"SELECT count(*) FILTER (WHERE {CONNECTED_SQL}), "
    "count(*) FILTER (WHERE direction = 'inbound' AND status = ANY(:missed)) FROM ("
    "SELECT c.status, c.direction, c.duration_s, "
    "COALESCE((SELECT min(u.created_at) FROM usage_events u "
    f"WHERE u.call_id = c.id), GREATEST(c.ended_at, {CALL_AT}) + :unsettled) AS settled "
    f"FROM calls c WHERE {CALL_AT} >= :start - interval '1 day' AND {CALL_AT} < :end "
    "AND NOT (c.trial_call OR c.paid_test_call) AND c.forwarding_test_id IS NULL) calls "
    "WHERE settled >= :start AND settled < :end"
)
#: People who became a lead that day (`crm/lead_definition`) and how many of them reached a
#: goal (`GOAL_BAND`, the definition the stats band and campaign results count too).
_LEADS_SQL: Final = text(
    "SELECT count(*), count(*) FILTER (WHERE bl.status = ANY(:goal)) "
    f"FROM {BECAME_LEADS_SQL} AS bl "
    "WHERE bl.became_lead_at >= :start AND bl.became_lead_at < :end"
)
#: The day's people still waiting at the goal stage (`hot`; a `won` one needs no follow-up).
_TOP_HOT_SQL: Final = text(
    f"SELECT l.name, l.phone_e164, l.id FROM {BECAME_LEADS_SQL} AS bl "
    "JOIN leads l ON l.id = bl.id "
    "WHERE bl.status = 'hot' AND bl.became_lead_at >= :start AND bl.became_lead_at < :end "
    "ORDER BY l.status_set_at DESC NULLS LAST, bl.became_lead_at DESC LIMIT :n"
)
_FOLLOW_UPS_SQL: Final = text("SELECT count(*) FROM scheduled_callbacks WHERE status = 'scheduled'")
_ORG_SQL: Final = text(
    "SELECT name, slug, owner_digest_enabled FROM organizations WHERE deleted_at IS NULL"
)


async def build_summary(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    day: date,
    slot: Slot = "evening",
    window: Window | None = None,
) -> DailySummary:
    """The figures of `window`, or of the whole of `day`, under the client's own RLS session."""
    org = (await session.execute(_ORG_SQL)).first()
    if org is None:
        raise ProblemError.not_found("Business")
    over = window or Window(_midnight(day), _midnight(day + timedelta(days=1)))
    binds: dict[str, Any] = {"start": over.start, "end": over.end}
    counted = {**binds, "missed": list(CALL_STATUS_GROUPS["missed"])}
    by_settling = window is not None and slot == "evening"
    answered, missed = (
        await session.execute(
            _SETTLED_CALLS_SQL if by_settling else _CALLS_SQL,
            {**counted, "unsettled": UNSETTLED_FOR} if by_settling else counted,
        )
    ).one()
    leads, hot = (await session.execute(_LEADS_SQL, {**binds, "goal": list(GOAL_BAND)})).one()
    top = (await session.execute(_TOP_HOT_SQL, {**binds, "n": TOP_HOT_LEADS})).all()
    goals = await goal_outcome_labels(session, [row[2] for row in top])
    follow_ups = int((await session.execute(_FOLLOW_UPS_SQL)).scalar_one())
    spent = await spent_between(session, tenant_id=tenant_id, start=over.start, end=over.end)
    return DailySummary(
        day=day,
        business_name=str(org[0]),
        slug=str(org[1]),
        answered=int(answered),
        missed=int(missed),
        leads=int(leads),
        hot_leads=int(hot),
        top_hot=tuple(
            HotLead(
                name=_one_line(row[0]),
                phone_masked=redact(str(row[1])).text,
                goal=goals.get(row[2]),
            )
            for row in top
        ),
        spent_inr=spent,
        per_lead_inr=per_unit(spent, int(leads)),
        follow_ups_waiting=follow_ups,
        words=await caller_words_for(session, tenant_id),
        slot=slot,
        stages=await stage_labels(session, tenant_id=tenant_id),
        window=window,
    )


def whatsapp_variables(summary: DailySummary) -> tuple[str, ...]:
    """The template's seven variables, in order. Counts and rupees only."""
    return (
        summary.business_name,
        str(summary.answered),
        str(summary.missed),
        str(summary.leads),
        str(summary.hot_leads),
        display_inr(summary.spent_inr),
        str(summary.follow_ups_waiting),
    )


def _count(n: int, one: str, many: str | None = None) -> str:
    """`many` for a business's own noun, which `CallerWords` pluralises properly
    ("businesses", not "businesss"); our own fixed words take an "s"."""
    return f"{n} {one}" if n == 1 else f"{n} {many or one + 's'}"


def _new_leads(summary: DailySummary) -> str:
    return _count(summary.leads, summary.words.new_lead, summary.words.new_leads)


def email_subject(summary: DailySummary) -> str:
    when = f"{summary.when[0].upper()}{summary.when[1:]}"
    return f"{when}: {_count(summary.answered, 'call')} answered, {_new_leads(summary)}"


def email_lines(summary: DailySummary) -> list[str]:
    reached = goal_reached_words(summary.stages)
    lines = [
        f"{_count(summary.answered, 'call')} answered and {summary.missed} missed {summary.when}.",
        f"{_new_leads(summary)}, {summary.hot_leads} of them {reached}.",
        f"{_count(summary.follow_ups_waiting, 'call-back')} waiting for you.",
    ]
    return [*lines, summary.covers] if summary.covers is not None else lines


def email_facts(summary: DailySummary) -> list[tuple[str, str]]:
    words = summary.words
    facts = [
        (f"Spent {summary.when}", display_inr(summary.spent_inr)),
        (
            f"Cost per {words.lead} {summary.when}",
            display_inr(summary.per_lead_inr)
            if summary.per_lead_inr is not None
            else f"No {words.leads}",
        ),
    ]
    facts += [
        (
            lead.goal or stage_name("hot", summary.stages),
            f"{lead.name or 'Name not captured'} ({lead.phone_masked})",
        )
        for lead in summary.top_hot
    ]
    return facts


# --- the switch ---------------------------------------------------------------------------


async def read_switch(session: AsyncSession) -> bool:
    row = (await session.execute(_ORG_SQL)).first()
    if row is None:
        raise ProblemError.not_found("Business")
    return bool(row[2])


async def write_switch(session: AsyncSession, *, enabled: bool) -> bool:
    """Set the switch; True when it changed. RLS confines the UPDATE to this account's row
    (`kb/curation.write_switch` argues why no tenant predicate is added)."""
    current = (
        await session.execute(
            text(
                "SELECT owner_digest_enabled FROM organizations WHERE deleted_at IS NULL FOR UPDATE"
            )
        )
    ).first()
    if current is None:
        raise ProblemError.not_found("Business")
    if bool(current[0]) is enabled:
        return False
    await session.execute(
        text(
            "UPDATE organizations SET owner_digest_enabled = :on, "
            # Switched on after a break, the summary starts again from that day's midnight.
            "owner_digest_sent_on = CASE WHEN :on AND owner_digest_sent_on < "
            "(now() AT TIME ZONE 'Asia/Kolkata')::date - 1 THEN NULL "
            "ELSE owner_digest_sent_on END, updated_at = now() "
            "WHERE deleted_at IS NULL"
        ),
        {"on": enabled},
    )
    return True


async def read_slot(session: AsyncSession) -> Slot:
    value = (
        await session.execute(
            text("SELECT owner_digest_slot FROM organizations WHERE deleted_at IS NULL")
        )
    ).scalar_one_or_none()
    if value is None:
        raise ProblemError.not_found("Business")
    return "morning" if value == "morning" else "evening"


async def write_slot(session: AsyncSession, *, slot: Slot) -> bool:
    """Set when the summary goes; True when it changed.

    `owner_digest_sent_on` says a day was summarised whole in the morning, and only to
    `EVENING_CUT` in the evening. Moved to the morning, the last day covered whole is the one
    before, so the next morning takes up the hours after that evening's summary (and says the
    day again, whole) rather than leaving them out."""
    changed = (
        await session.execute(
            text(
                "UPDATE organizations SET owner_digest_slot = :slot, owner_digest_sent_on = "
                "owner_digest_sent_on - CASE WHEN :slot = 'morning' THEN 1 ELSE 0 END, "
                "updated_at = now() "
                "WHERE deleted_at IS NULL AND owner_digest_slot IS DISTINCT FROM :slot "
                "RETURNING id"
            ),
            {"slot": slot},
        )
    ).first()
    return changed is not None


__all__ = [
    "NAME_MAX",
    "SLOTS",
    "TOP_HOT_LEADS",
    "DailySummary",
    "HotLead",
    "Slot",
    "Window",
    "build_summary",
    "email_facts",
    "email_lines",
    "email_subject",
    "read_slot",
    "read_switch",
    "whatsapp_variables",
    "window_for",
    "write_slot",
    "write_switch",
]
