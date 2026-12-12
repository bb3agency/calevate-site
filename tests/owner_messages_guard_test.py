"""What we send a business owner outside the dashboard says nothing internal.

Every producer of an owner message (emails, WhatsApp variables and template drafts, phone
alerts, bell and Needs-attention titles, the daily and weekly summaries) is rendered here
with fixture data, and its text is refused if it carries a uuid outside a link, a
snake_case key, an event's wire name, an ISO or UTC time, a bare `YYYY-MM` month, an empty
placeholder ("None", "null") or a provider's name (D-679). `apps/api/core/owner_text.py`
holds the helpers the producers use to stay clear of these.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final
from uuid import UUID

import pytest
from apps.api.billing.platform_fee import FeeCharge
from apps.api.campaigns.weekly_summary import WeekFigures, composed_summary
from apps.api.core import owner_text
from apps.api.crm.attention import (
    RIGHTS_REQUEST_WORDS,
    delivery_title,
    goal_title,
    rights_request_title,
)
from apps.api.integrations.service import EVENT_TYPES, EVENT_WORDS
from apps.api.notifications import campaign_finished
from apps.api.notifications.daily_summary import (
    DailySummary,
    HotLead,
    email_facts,
    email_lines,
    email_subject,
    whatsapp_variables,
)
from apps.api.team_alerts.service import reason_label
from apps.api.tenancy.caller_words import CallerWords
from apps.workers import billing as fee_mail
from apps.workers import (
    campaign_archive_notice,
    credit_expiry,
    kyc_notices,
    notifications,
    push_alerts,
    razorpay_jobs,
    team_alerts,
    whatsapp,
)
from apps.workers.email_render import Email

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
TEMPLATES: Final = REPO_ROOT / "apps/api/notifications/owner_whatsapp_templates.json"

LEAD_ID: Final = UUID("01937a2b-0000-7000-8000-000000000001")
CALL_ID: Final = UUID("01937a2b-0000-7000-8000-000000000002")
AT: Final = datetime(2026, 12, 2, 6, 30, tzinfo=UTC)

#: Links are where a uuid or a path belongs, and an address is the reader's own.
_LINKS: Final = re.compile(r"https?://\S+|\S+@\S+\.\S+")

LEAK_RULES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("a uuid", re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")),
    ("a snake_case key", re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")),
    ("an event's wire name", re.compile(r"\b(?:lead|call|campaign|dnc)\.[a-z_]+\b")),
    ("an ISO or UTC time", re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}|\+00:00|\bUTC\b")),
    ("a bare YYYY-MM month", re.compile(r"\b\d{4}-\d{2}\b")),
    ("an empty placeholder", re.compile(r"\b(?:None|null|undefined|NaN)\b")),
    (
        "a provider",
        re.compile(
            r"\b(?:sarvam|cartesia|saaras|sonic|plivo|bolna|exotel"
            r"|gemini|azure|openai|gpt-\w+|resend)\b",
            re.I,
        ),
    ),
)


def leaks(text: str) -> list[str]:
    """Each internal thing `text` carries, named with what matched."""
    readable = _LINKS.sub(" ", text)
    return [
        f"{name}: {match.group(0)!r}"
        for name, pattern in LEAK_RULES
        for match in pattern.finditer(readable)
    ]


def assert_clean(*texts: str) -> None:
    found = [hit for text in texts for hit in leaks(text)]
    assert not found, found


def _email(message: Email) -> tuple[str, ...]:
    return (message.subject, message.text)


def test_the_detector_catches_each_class() -> None:
    """A guard that cannot fail guards nothing."""
    for bad in (
        f"Lead {LEAD_ID}",
        "Why: preferred_time",
        "lead.created did not reach your system",
        "at 2026-12-02T06:30:00+00:00",
        "Your platform fee for 2026-12",
        "Name: None",
        "Voiced by Cartesia",
    ):
        assert leaks(bad), bad
    assert not leaks(f"Open it: https://app.whybvoice.com/c/acme/leads/{LEAD_ID}")


# --- the helpers -------------------------------------------------------------------------


def test_owner_text_helpers() -> None:
    assert owner_text.ist_moment(AT) == "02 Dec 2026, 12:00 pm IST"
    assert owner_text.ist_day(AT) == "2 Dec 2026"
    assert owner_text.ist_day(date(2026, 1, 5)) == "5 Jan 2026"
    assert owner_text.month_words("2026-12") == "December 2026"
    assert owner_text.month_words("2026-13") == "2026-13"
    assert owner_text.key_words("preferred_time") == "Preferred time"
    assert owner_text.label_or_key("", "site_visit") == "Site visit"
    assert owner_text.label_or_key("Wants a visit", "site_visit") == "Wants a visit"
    for empty in (None, "", "None", "null", "  "):
        assert owner_text.shown_or(empty, "not captured") == "not captured"


# --- the hot-lead alert (email and WhatsApp) ---------------------------------------------


@pytest.mark.parametrize("test_call", [False, True])
def test_hot_lead_email(test_call: bool) -> None:
    words = CallerWords(sells=False, caller_noun="farmer")
    subject = notifications.hot_lead_subject(words, "Wants a demo", test_call=test_call)
    email = notifications._compose(
        None,
        "+919876543210",
        "hot",
        "They asked about the price.",
        [reason_label({"kind": "field", "key": "preferred_time", "values": ["Morning"]})],
        subject=subject,
        business="Acme Homes",
        slug="acme",
        lead_id=LEAD_ID,
        words=words,
        stages={"hot": "Demo booked"},
        test_call=test_call,
    )
    assert_clean(*_email(email))
    body = email.text
    assert "Stage: Demo booked" in body
    assert "Why: Preferred time: Morning" in body
    assert subject.startswith("Test call: ") is test_call
    assert ("This was a test call" in body) is test_call


def test_hot_lead_whatsapp_variable() -> None:
    assert_clean(*whatsapp._compose_variables([]))
    assert_clean(*whatsapp._compose_variables([], {"hot": "Visit booked"}))
    reasons = [reason_label({"kind": "outcome", "key": "wants_visit", "label": ""})]
    assert_clean(*whatsapp._compose_variables(reasons))


def test_digest_and_sample_emails() -> None:
    digest = notifications.compose_digest(
        [("Call flagged", "Wants a demo: a call your AI agent flagged")],
        held=1,
        folded=0,
        slug="acme",
    )
    assert_clean(*_email(digest), *_email(notifications.compose_sample("acme")))


# --- team alerts -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reason",
    [
        {"kind": "outcome", "key": "wants_callback", "label": None},
        {"kind": "field", "key": "budget_range", "label": "", "values": ["Above 10 lakh"]},
        {"kind": "follow_up", "why": "Asked for the brochure"},
        {"kind": "in_call"},
    ],
)
def test_team_alert_reasons(reason: dict[str, object]) -> None:
    assert_clean(reason_label(reason), team_alerts._reason_line(reason) or "")


@pytest.mark.parametrize("test_call", [False, True])
def test_team_alert_email(test_call: bool) -> None:
    email = team_alerts.compose_alert(
        business="Acme Homes",
        agent_name="Receptionist",
        caller_name="null",
        phone="",
        at=AT,
        reasons=[{"kind": "outcome", "key": "wants_callback", "label": ""}],
        problem="",
        summary=None,
        link=f"https://app.whybvoice.com/c/acme/calls/{CALL_ID}",
        test_call=test_call,
    )
    assert_clean(*_email(email), *_email(team_alerts.compose_code("Acme Homes", "123456")))
    assert ("This was a test call" in email.text) is test_call


# --- the daily summary, campaign finished, the weekly summary ----------------------------


def _summary(slot: str) -> DailySummary:
    return DailySummary(
        day=date(2026, 12, 1),
        business_name="Acme Homes",
        slug="acme",
        answered=12,
        missed=2,
        leads=4,
        hot_leads=1,
        top_hot=(HotLead(name=None, phone_masked="**10", goal=None),),
        spent_inr=Decimal("212.50"),
        per_lead_inr=None,
        follow_ups_waiting=1,
        words=CallerWords(sells=True),
        slot=slot,  # type: ignore[arg-type]
        stages={"hot": "Site visit booked"},
    )


@pytest.mark.parametrize("slot", ["evening", "morning"])
def test_daily_summary(slot: str) -> None:
    summary = _summary(slot)
    facts = [f"{label}: {value}" for label, value in email_facts(summary)]
    assert_clean(email_subject(summary), *email_lines(summary), *facts)
    assert_clean(*whatsapp_variables(summary))


def test_campaign_finished_title() -> None:
    assert_clean(
        campaign_finished.title("Diwali offer", (40, 6, 2), CallerWords(), goal=3),
        campaign_finished.title("", (1, 0, 0), CallerWords(sells=True)),
    )


def test_weekly_summary_paragraph() -> None:
    figures = WeekFigures(
        week_start="2026-11-23",
        calls=30,
        answered=20,
        answer_rate=0.5,
        drop_off_step="Ask for a visit",
        drop_off_lost=4,
        goals=3,
        fixes=1,
        best_name="Diwali offer",
        best_goal_rate=0.2,
        people_word="farmers",
        goal_name="Visit booked",
        outgoing_placed=20,
        outgoing_answered=10,
        answer_rate_pct=50,
        drop_off_judged=12,
        best_answered=10,
        best_goal_rate_pct=20,
    )
    assert_clean(composed_summary(figures))


# --- phone alerts and the Needs-attention / bell titles ----------------------------------


def test_phone_alerts() -> None:
    alerts = [
        push_alerts.Alert(
            kind="goal_reached",
            title=goal_title(None, None, CallerWords(), {"hot": "Visit booked"}),
            detail=None,
            href=f"/leads/{LEAD_ID}",
            key="a",
            occurred_at=AT,
        ),
        push_alerts.Alert(
            kind="call_failed",
            title="A test call to a caller failed",
            detail=None,
            href=None,
            key="b",
            occurred_at=AT,
        ),
    ]
    for message in (
        push_alerts.compose(alerts[:1], slug="acme"),
        push_alerts.compose(alerts, slug="acme"),
        push_alerts.sample("acme", CALL_ID),
    ):
        assert_clean(message.title, message.body)


@pytest.mark.parametrize("event_type", [*EVENT_TYPES, "lead.someday"])
@pytest.mark.parametrize("kind", ["google_sheets", "leadsquared", "webhook"])
def test_delivery_failed_titles(kind: str, event_type: str) -> None:
    assert_clean(delivery_title(kind, event_type))


def test_every_event_has_owner_words() -> None:
    assert set(EVENT_WORDS) == set(EVENT_TYPES)


@pytest.mark.parametrize("kind", [*RIGHTS_REQUEST_WORDS, "unheard_of"])
def test_rights_request_titles(kind: str) -> None:
    title = rights_request_title(kind, datetime(2026, 12, 2, 20, 0, tzinfo=UTC))
    assert_clean(title)
    assert title.endswith("by 3 Dec"), "the due day is the IST day"


# --- billing, credit, verification and campaign notices ----------------------------------


@pytest.mark.parametrize("notice", ["issued", "reminder", "paused"])
def test_platform_fee_mail(notice: str) -> None:
    charge = FeeCharge(
        id=LEAD_ID,
        tenant_id=CALL_ID,
        period="2026-12",
        amount_inr=Decimal("999.00"),
        issued_at=AT,
        grace_ends_at=AT,
        provider_order_id=None,
        paid_at=None,
        payment_method=None,
        issued_notice_sent_at=None,
        reminder_sent_at=None,
        paused_notice_sent_at=None,
    )
    email = fee_mail.compose(
        notice,  # type: ignore[arg-type]
        charge=charge,
        business="Acme Homes",
        slug="acme",
    )
    assert_clean(*_email(email))
    assert "December 2026" in email.text


@pytest.mark.parametrize(
    "kind",
    [
        "recharge_started",
        "recharge_captured",
        "recharge_failed",
        "auto_recharge_disabled",
        "mandate_confirmed",
        "mandate_ended",
    ],
)
def test_payment_notices(kind: str) -> None:
    for amount in ("500.00", None):
        email = razorpay_jobs.compose(
            kind, amount_inr=amount, reason=None, business="Acme Homes", slug="acme"
        )
        assert_clean(*_email(email))


def test_credit_kyc_and_campaign_notices() -> None:
    for email in (
        credit_expiry.compose_lapse_notice(
            remaining=Decimal("120"), expires_at=AT, business="Acme Homes", slug="acme"
        ),
        kyc_notices.compose_decision("approve", reason=None, business="Acme Homes", slug="acme"),
        kyc_notices.compose_decision("reject", reason=None, business="Acme Homes", slug="acme"),
        campaign_archive_notice.compose(
            event=campaign_archive_notice.EVENT_ARCHIVED,
            business="Acme Homes",
            campaign="Diwali offer",
            reason="It was calling the wrong list.",
            slug="acme",
        ),
    ):
        assert_clean(*_email(email))


# --- WHYB Voice's own WhatsApp template drafts ---------------------------------------------


def test_whatsapp_template_drafts() -> None:
    """The drafts the founder submits to Meta: no "hot lead", nothing internal, at most
    1024 characters, and as many blanks as the code fills."""
    drafts = json.loads(TEMPLATES.read_text(encoding="utf-8"))["templates"]
    filled = {
        "hot_lead": whatsapp.TEMPLATE_VARIABLE_COUNT,
        "owner_digest": len(whatsapp_variables(_summary("evening"))),
        "new_number": 2,
    }
    assert set(drafts) == set(filled)
    for purpose, draft in drafts.items():
        body = draft["body"]
        assert "hot" not in body.lower(), purpose
        assert len(body) <= 1024, purpose
        blanks = [int(n) for n in re.findall(r"\{\{(\d+)\}\}", body)]
        assert blanks == list(range(1, filled[purpose] + 1)), purpose
        assert len(draft["variables"]) == len(draft["examples"]) == filled[purpose], purpose
        assert_clean(re.sub(r"\{\{\d+\}\}", "X", body), draft["button"]["text"])
