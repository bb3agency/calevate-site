"""Every email a person receives: one frame, one button that goes where it says, and the
sentences each one may not lose (`docs/EMAILS.md` Part 3).

`tests/owner_messages_guard_test.py` refuses internal words; `tests/auth_email_html_test.py`
covers the sign-in mails. This file covers what the jobs compose.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final
from uuid import UUID

import pytest
from apps.api.billing.service import WALLET_LEVEL_EMPTY, WALLET_LEVEL_LOW
from apps.api.core import brand
from apps.api.healer import notices
from apps.api.tenancy.call_line_requests import LineRequest
from apps.workers import (
    account_closure,
    call_line_requests,
    comp_notices,
    credit_expiry,
    kb_aggregation,
    kyc_notices,
    maintenance,
    number_holds,
    rate_card_notice,
    razorpay_jobs,
    team_alerts,
    wallet_alerts,
    webhooks_breaker,
)
from apps.workers.email_render import Email, product_email

AT: Final = datetime(2026, 11, 6, 18, 30, tzinfo=UTC)  # midnight IST on 7 November
BUSINESS: Final = "Acme Homes"
ID: Final = UUID("01937a2b-0000-7000-8000-000000000001")


def _closure(event: str, *, erase_on: str | None = None, reason: str | None = None) -> Email:
    return account_closure._compose(
        event=event, business=BUSINESS, slug="acme", erase_on=erase_on, reason=reason
    )


def _maintenance(kind: str) -> Email:
    return maintenance._compose(
        kind=kind,
        business=BUSINESS,
        slug="acme",
        reason="Moving to a faster server.",
        starts_at=AT,
        ends_at=datetime(2026, 11, 6, 20, 30, tzinfo=UTC),
    )


def _hold(event: str, reason: str) -> Email:
    return number_holds.compose(
        event=event, business=BUSINESS, slug="acme", rows=[(reason, AT, "Anjali")]
    )


def _dispute(kind: str, *, still_paused: bool) -> Email:
    return razorpay_jobs.compose_dispute(
        kind,
        amount_inr="400.00",
        balance_inr="600.00",
        still_paused=still_paused,
        business=BUSINESS,
        slug="acme",
    )


def _wallet(level: str) -> Email:
    return wallet_alerts.compose(
        level=level, balance_inr=Decimal("0"), minutes_left=(), business=BUSINESS, slug="acme"
    )


def _comp(kind: str, amount: str | None) -> Email:
    return comp_notices.client_email(
        kind=kind,
        amount=Decimal(amount) if amount else None,
        balance=Decimal("2000"),
        business=BUSINESS,
        slug="acme",
    )


def _line_notice(state: str) -> Email:
    notice = notices.line_notice(
        kind="broken",
        protection="paused",
        agent_name="Anjali",
        campaigns_paused=1,
        fallback_phone=None,
        state=state,
        missed_calls=2,
        requeued=1,
    )
    return product_email(
        subject=notice.headline,
        preheader=notice.what_we_did,
        heading=notice.headline,
        lines=notice.lines(),
        cta="See what happened",
        url=notices.incident_link("acme"),
        reason="r",
    )


#: (email, the path its button opens, or None for an email with no button).
EMAILS: Final[dict[str, tuple[Email, str | None]]] = {
    "closed": (_closure("closed", erase_on="6 Dec 2026", reason="Moved away"), None),
    "closed, nothing erased": (_closure("closed"), None),
    "restored": (_closure("restored"), "/c/acme"),
    "address changed": (_closure("notice_address_changed"), None),
    "maintenance advance": (_maintenance("advance"), notices.STATUS_PAGE_URL),
    "maintenance amended": (_maintenance("amended"), notices.STATUS_PAGE_URL),
    "maintenance active": (_maintenance("active"), notices.STATUS_PAGE_URL),
    "maintenance ended": (_maintenance("ended"), "/c/acme"),
    "held": (_hold("held", "wallet_negative"), "/c/acme/credits"),
    "held, closed account": (_hold("held", "account_closed"), None),
    "released": (_hold("released", "wallet_negative"), "/c/acme/phone-number"),
    "dispute won": (_dispute("dispute_won", still_paused=False), "/c/acme/billing"),
    "dispute lost": (_dispute("dispute_lost", still_paused=True), "/c/acme/billing"),
    "wallet empty": (_wallet(WALLET_LEVEL_EMPTY), "/c/acme/credits"),
    "wallet low": (_wallet(WALLET_LEVEL_LOW), "/c/acme/credits"),
    "credit lapsing": (
        credit_expiry.compose_lapse_notice(
            remaining=Decimal("120"), expires_at=AT, business=BUSINESS, slug="acme"
        ),
        "/c/acme/billing?tab=credits",
    ),
    "rates": (
        rate_card_notice.compose(
            starts_on="1 December 2026", rungs=(), business=BUSINESS, slug="acme"
        ),
        "/c/acme/credits",
    ),
    "gift": (_comp("grant", "1500"), "/c/acme"),
    "paid account": (_comp("paid", "1500"), "/c/acme"),
    "verified": (
        kyc_notices.compose_decision("approve", reason=None, business=BUSINESS, slug="acme"),
        "/c/acme/verify-business",
    ),
    "destination paused": (
        webhooks_breaker.compose(
            business=BUSINESS, destination="your Google Sheet", since=AT, slug="acme"
        ),
        "/c/acme/integrations",
    ),
    "digest": (
        kb_aggregation.compose_digest(
            "What your callers asked Anjali this week\n\nAcross 9 completed calls:\n\n"
            "These are counts only.",
            business=BUSINESS,
            slug="acme",
        ),
        "/c/acme/knowledge",
    ),
    "line down": (_line_notice("open"), "/c/acme/settings/line-protection"),
    "line back": (_line_notice("resolved"), "/c/acme/settings/line-protection"),
    "team code": (team_alerts.compose_code(BUSINESS, "482913"), None),
}


@pytest.mark.parametrize("name", sorted(EMAILS))
def test_every_email_is_in_the_product_frame(name: str) -> None:
    email, path = EMAILS[name]
    assert f'src="{brand.LOGO_URL}"' in email.html
    for part in (email.text, email.html):
        assert f"{brand.LEGAL_ENTITY_NAME} · {brand.REGISTERED_ADDRESS}" in part
        assert "You got this because" in part or name.startswith("line ")
    words = re.sub(r"<[^>]+>|https?://\S+", " ", f"{email.subject}\n{email.text}")
    assert "!" not in words, words
    links = re.findall(r'href="([^"]+)"', email.html)
    if path is None:
        assert links == [], "an email with no button links nowhere"
        return
    url = path if path.startswith("http") else f"https://app.{brand.DOMAIN}{path}"
    assert links == [url]
    assert f":\n{url}\n" in email.text, "the text part carries the same link"


def test_a_closed_account_is_told_the_erasure_date_and_how_to_stop_it() -> None:
    text = EMAILS["closed"][0].text
    assert "permanently erased on 6 Dec 2026" in text
    assert "cannot be undone" in text
    assert "a copy of your data, reply to this email before that date" in text
    assert "Reason: Moved away" in text
    assert "No erasure is scheduled" in EMAILS["closed, nothing erased"][0].text


def test_the_old_address_is_told_what_to_do_if_it_was_not_them() -> None:
    text = EMAILS["address changed"][0].text
    assert "Reply to this email or telephone us straight away" in text
    assert "@" not in text.split("— ")[0], "neither address is named"


def test_maintenance_names_the_zone_and_says_the_phones_stay_answered() -> None:
    email = EMAILS["maintenance advance"][0]
    assert email.subject == "Planned maintenance on 7 Nov 2026"
    assert "from 07 Nov 2026, 12:00 am IST to 07 Nov 2026, 02:00 am IST" in email.text
    assert "Your phone numbers keep ringing" in email.text
    assert "Nothing is deleted" in email.text
    assert "Why: Moving to a faster server." in email.text


def test_a_number_given_up_cannot_come_back() -> None:
    for name in ("held", "held, closed account", "released"):
        assert "We cannot get it back" in EMAILS[name][0].text, name


def test_a_gift_says_nothing_is_owed() -> None:
    email = EMAILS["gift"][0]
    assert email.subject == "₹1,500 of credit added to your account"
    assert "no payment was taken and nothing is owed" in email.text
    assert "Balance now: ₹2,000" in email.text


def test_operator_mail_names_the_client_and_why_they_got_it() -> None:
    granted = comp_notices.superadmin_email(
        kind="grant",
        amount=Decimal("1500.25"),
        business=BUSINESS,
        slug="acme",
        actor="Umesh",
        reason="outage goodwill",
    )
    assert "₹1500.25 of credit granted" in granted.subject, "the exact amount, not the display one"
    assert "by Umesh" in granted.text and "Reason given: outage goodwill" in granted.text
    asked = call_line_requests.operator_email(
        business=BUSINESS,
        slug="acme",
        request=LineRequest(
            id=ID,
            status="open",
            requested_by=None,
            lines_at_request=2,
            wanted_lines=4,
            note="festival rush",
            created_at=AT,
            resolved_at=None,
            lines_granted=None,
            decline_reason=None,
        ),
        asked_by="Ravi",
        tenant_id=ID,
    )
    assert "Their note: festival rush" in asked.text and "Asked by: Ravi" in asked.text
    for email in (granted, asked):
        assert f"You got this because you are an administrator of {brand.PRODUCT}." in email.text
