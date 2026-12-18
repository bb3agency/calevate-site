"""Rendered emails say WHYB Voice, link only to whybvoice.com, and carry a plain-text part.

`email_brand_guard_test` reads the SOURCE for literals; this one reads what is SENT, so a
name or host that reaches a message through a constant, a setting default or a shared
helper is caught too.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest
from apps.api.core import brand
from apps.workers import (
    campaign_archive_notice,
    email_render,
    kb_aggregation,
    kyc_notices,
    notifications,
    team_alerts,
    webhooks_breaker,
)
from apps.workers.email_render import Email

_OLD = re.compile(r"calevate", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s\"'<>)]+")
_SECRET = "TOKEN123456"


def _emails() -> list[tuple[str, Email]]:
    rendered: list[tuple[str, Email]] = []
    for kind in email_render.SUBJECTS:
        for realm in ("client", "admin"):
            secret = "123456" if kind.startswith("otp_") else _SECRET
            rendered.append(
                (
                    f"auth:{kind}:{realm}",
                    email_render.render(
                        kind, realm, secret, business="Ravi Dental", inviter="Sita"
                    ),
                )
            )
    rendered += [
        (
            "alert_digest",
            notifications.compose_digest([("Hot lead", "Ravi")], held=1, folded=0, slug="ravi"),
        ),
        ("alert_sample", notifications.compose_sample("ravi")),
        (
            "campaign_archived",
            campaign_archive_notice.compose(
                event=campaign_archive_notice.EVENT_ARCHIVED,
                business="Ravi Dental",
                campaign="Diwali",
                reason="Asked by the owner",
                slug="ravi",
            ),
        ),
        (
            "kb_digest",
            kb_aggregation.compose_digest("Two new answers.", business="Ravi Dental", slug="ravi"),
        ),
        (
            "kyc_verified",
            kyc_notices.compose_decision(
                "verified", reason=None, business="Ravi Dental", slug="ravi"
            ),
        ),
        (
            "webhooks_stopped",
            webhooks_breaker.compose(
                business="Ravi Dental",
                destination="https://hooks.example.org/in",
                since=datetime(2026, 12, 18, tzinfo=UTC),
                slug="ravi",
            ),
        ),
        ("team_code", team_alerts.compose_code("Ravi Dental", "482913")),
    ]
    return rendered


_RENDERED = _emails()

#: Hosts a message may link to that are not ours: what the test data itself supplied.
_SUPPLIED_HOSTS = frozenset({"hooks.example.org"})


def test_the_renderer_covers_every_auth_kind() -> None:
    assert len(_RENDERED) >= 2 * len(email_render.SUBJECTS) + 7


@pytest.mark.parametrize(("name", "email"), _RENDERED, ids=[n for n, _ in _RENDERED])
def test_a_rendered_email_names_the_product_and_only_its_domain(name: str, email: Email) -> None:
    whole = "\n".join((email.subject, email.text, email.html or ""))
    assert not _OLD.search(whole), f"{name} still carries the old name"
    assert email.text.strip(), f"{name} has no plain-text part"
    assert brand.PRODUCT in email.text
    if email.html is not None:
        assert brand.PRODUCT in email.html
    for url in _URL.findall(whole):
        host = (urlsplit(url.rstrip(".,;")).hostname or "").lower()
        assert (
            host == brand.DOMAIN or host.endswith(f".{brand.DOMAIN}") or host in _SUPPLIED_HOSTS
        ), f"{name} links to {host}"
