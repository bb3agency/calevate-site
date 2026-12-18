"""Each email is sent from the sender of its purpose, and an unset purpose changes nothing.

D-933 splits the From address by purpose (security, notifications, billing, alerts,
operator). One mailbox serves them all until a purpose is given its own
(`notifications_from`), so what tells them apart in an inbox is the display name each is sent
under. `docs/EMAILS.md` is the inventory these call sites are held to.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from apps.api.core import brand
from apps.api.core import transport as transport_module
from apps.api.core.platform_config import FIELD_APPLIES, LIVE
from apps.api.core.settings import get_settings
from apps.api.ops.config_catalog import FIELD_META
from apps.workers import auth_email
from whyb_shared.config import EMAIL_SENDER_FIELDS, EmailPurpose, Settings, email_sender

REPO = Path(__file__).resolve().parents[1]

#: Every module that sends mail, and the purposes it sends under. A new sender, or a
#: purpose changed at a call site, fails here until `docs/EMAILS.md` and this map agree.
SENDERS: dict[str, frozenset[EmailPurpose]] = {
    "apps/api/core/alerting.py": frozenset({EmailPurpose.OPERATOR}),
    "apps/workers/alerts.py": frozenset({EmailPurpose.OPERATOR}),
    "apps/workers/account_closure.py": frozenset(
        {EmailPurpose.SECURITY, EmailPurpose.NOTIFICATIONS}
    ),
    "apps/workers/auth_email.py": frozenset({EmailPurpose.SECURITY, EmailPurpose.NOTIFICATIONS}),
    "apps/workers/billing.py": frozenset({EmailPurpose.BILLING}),
    "apps/workers/call_line_requests.py": frozenset({EmailPurpose.OPERATOR}),
    "apps/workers/campaign_archive_notice.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/carrier_complaints.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/comp_notices.py": frozenset({EmailPurpose.OPERATOR, EmailPurpose.BILLING}),
    "apps/workers/credit_expiry.py": frozenset({EmailPurpose.BILLING}),
    "apps/workers/engine_erasure_requests.py": frozenset({EmailPurpose.OPERATOR}),
    "apps/workers/healer.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/new_numbers.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/kb_aggregation.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/maintenance.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/notifications.py": frozenset({EmailPurpose.ALERTS}),
    "apps/workers/number_holds.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/owner_digest.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/rate_card_notice.py": frozenset({EmailPurpose.BILLING}),
    "apps/workers/razorpay_jobs.py": frozenset({EmailPurpose.BILLING}),
    "apps/workers/kyc_notices.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/team_alerts.py": frozenset({EmailPurpose.ALERTS, EmailPurpose.SECURITY}),
    "apps/workers/trial_notices.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "apps/workers/wallet_alerts.py": frozenset({EmailPurpose.BILLING}),
    "apps/workers/webhooks_breaker.py": frozenset({EmailPurpose.NOTIFICATIONS}),
    "scripts/bootstrap_admin.py": frozenset({EmailPurpose.SECURITY}),
}


def _calls_get_transport(tree: ast.AST) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == "get_transport")
            or (isinstance(node.func, ast.Attribute) and node.func.attr == "get_transport")
        )
    ]


def _purposes_named(tree: ast.AST) -> set[EmailPurpose]:
    return {
        EmailPurpose[node.attr]
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "EmailPurpose"
        and node.attr in EmailPurpose.__members__
    }


def _sending_modules() -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for root in ("apps", "scripts"):
        for path in (REPO / root).rglob("*.py"):
            rel = path.relative_to(REPO).as_posix()
            if rel.endswith("_test.py") or "/tests/" in rel or rel == "apps/api/core/transport.py":
                continue
            source = path.read_text(encoding="utf-8")
            if "get_transport(" not in source:
                continue
            tree = ast.parse(source)
            if _calls_get_transport(tree):
                found[rel] = tree
    return found


def test_every_sending_module_is_in_the_inventory() -> None:
    """FAILS IF: a module starts sending mail without a purpose decided for it."""
    assert set(_sending_modules()) == set(SENDERS)


@pytest.mark.parametrize("rel", sorted(SENDERS))
def test_every_call_names_its_purpose(rel: str) -> None:
    """FAILS IF: a call leans on the default, or a module's purposes drift from the map."""
    tree = _sending_modules()[rel]
    for call in _calls_get_transport(tree):
        assert call.args or call.keywords, f"{rel}:{call.lineno} sends with no purpose named"
    assert _purposes_named(tree) == set(SENDERS[rel])


def _today(**senders: str) -> Settings:
    """Settings with only `notifications_from` set, plus whatever senders a test names."""
    unset: dict[str, Any] = dict.fromkeys(EMAIL_SENDER_FIELDS.values())
    return get_settings().model_copy(
        update={**unset, "notifications_from": "support@example.test", **senders}
    )


@pytest.mark.parametrize("purpose", list(EmailPurpose))
def test_an_unset_purpose_sends_from_the_one_shared_address(purpose: EmailPurpose) -> None:
    assert email_sender(_today(), purpose) == "support@example.test"


def test_every_purpose_sender_defaults_to_unset() -> None:
    """One mailbox for every sender unless somebody gives a purpose its own."""
    for purpose, field in EMAIL_SENDER_FIELDS.items():
        if purpose is EmailPurpose.NOTIFICATIONS:
            continue
        assert Settings.model_fields[field].default is None, field


@pytest.mark.parametrize(
    ("purpose", "field"),
    [(p, f) for p, f in EMAIL_SENDER_FIELDS.items() if p is not EmailPurpose.NOTIFICATIONS],
)
def test_a_set_purpose_sends_from_its_own_address(purpose: EmailPurpose, field: str) -> None:
    settings = _today(**{field: " own@example.test "})
    assert email_sender(settings, purpose) == "own@example.test"
    others = [p for p in EmailPurpose if p is not purpose]
    assert all(email_sender(settings, p) == "support@example.test" for p in others)


@pytest.mark.parametrize("field", sorted(set(EMAIL_SENDER_FIELDS.values())))
def test_every_sender_is_a_live_console_setting(field: str) -> None:
    """Set from the ops console without a deploy, and read on every send."""
    assert FIELD_APPLIES[field].applies == LIVE
    assert field in FIELD_META


def test_the_transport_sends_from_the_purpose_and_keeps_the_reply_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "resend_api_key", "re_test_not_a_key")
    monkeypatch.setattr(settings, "notifications_from", "support@example.test")
    monkeypatch.setattr(settings, "notifications_reply_to", "reply@example.test")
    monkeypatch.setattr(settings, "sender_billing", "billing@example.test")
    monkeypatch.setattr(settings, "sender_security", None)

    billing = transport_module.get_transport(EmailPurpose.BILLING)
    security = transport_module.get_transport(EmailPurpose.SECURITY)
    assert isinstance(billing, transport_module.ResendTransport)
    assert isinstance(security, transport_module.ResendTransport)
    assert billing._sender == "billing@example.test"
    assert security._sender == "support@example.test"
    assert billing._reply_to == security._reply_to == "reply@example.test"


def test_a_reply_to_equal_to_the_sender_is_left_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """FAILS IF: the shipped defaults (both `support@`) write a Reply-To beside its own From,
    while a purpose sending from elsewhere keeps the reply address."""
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "resend_api_key", "re_test_not_a_key")
    monkeypatch.setattr(settings, "notifications_from", "support@example.test")
    monkeypatch.setattr(settings, "notifications_reply_to", "Support@Example.test")
    monkeypatch.setattr(settings, "sender_billing", "billing@example.test")
    monkeypatch.setattr(settings, "sender_security", None)

    security = transport_module.get_transport(EmailPurpose.SECURITY)
    billing = transport_module.get_transport(EmailPurpose.BILLING)
    assert isinstance(security, transport_module.ResendTransport)
    assert isinstance(billing, transport_module.ResendTransport)
    assert security._reply_to is None
    assert billing._reply_to == "Support@Example.test"


@pytest.mark.parametrize("provider", ["resend", "smtp"])
@pytest.mark.parametrize(
    ("purpose", "name"),
    [
        (EmailPurpose.SECURITY, brand.PRODUCT),
        (EmailPurpose.NOTIFICATIONS, brand.PRODUCT),
        (EmailPurpose.BILLING, f"{brand.PRODUCT} Billing"),
        (EmailPurpose.ALERTS, f"{brand.PRODUCT} Alerts"),
        (EmailPurpose.OPERATOR, f"{brand.PRODUCT} Ops"),
    ],
)
def test_each_purpose_is_sent_under_its_own_name_from_the_one_mailbox(
    monkeypatch: pytest.MonkeyPatch, provider: str, purpose: EmailPurpose, name: str
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "email_provider", provider)
    monkeypatch.setattr(settings, "resend_api_key", "re_test_not_a_key")
    monkeypatch.setattr(settings, "smtp_host", "mail.example.test")
    monkeypatch.setattr(settings, "notifications_from", "support@example.test")
    for field in set(EMAIL_SENDER_FIELDS.values()) - {"notifications_from"}:
        monkeypatch.setattr(settings, field, None)
    transport = transport_module.get_transport(purpose)
    assert isinstance(transport, transport_module.ResendTransport | transport_module.SmtpTransport)
    assert transport._from == f"{name} <support@example.test>"


def test_a_sender_name_is_quoted_or_encoded_where_the_header_needs_it() -> None:
    header = transport_module._from_header
    assert header("a@example.test", "Acme, Inc.") == '"Acme, Inc." <a@example.test>'
    assert header("a@example.test", "తెలుగు").startswith("=?utf-8?")
    assert header("a@example.test", None) == "a@example.test"


def test_an_address_configured_with_a_name_is_sent_under_ours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "resend_api_key", "re_test_not_a_key")
    monkeypatch.setattr(settings, "notifications_from", "Old Name <support@example.test>")
    monkeypatch.setattr(settings, "sender_billing", None)
    transport = transport_module.get_transport(EmailPurpose.BILLING)
    assert isinstance(transport, transport_module.ResendTransport)
    assert transport._from == f"{brand.PRODUCT} Billing <support@example.test>"


class _Recorder:
    name = "recorder"

    def __init__(self) -> None:
        self.purposes: list[EmailPurpose] = []

    def __call__(self, purpose: EmailPurpose) -> Any:
        self.purposes.append(purpose)
        return self

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        return True


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("otp_login_challenge", EmailPurpose.SECURITY),
        ("password_reset", EmailPurpose.SECURITY),
        ("invite_password", EmailPurpose.NOTIFICATIONS),
    ],
)
async def test_auth_mail_is_security_except_the_invitation(
    monkeypatch: pytest.MonkeyPatch, kind: str, expected: EmailPurpose
) -> None:
    recorder = _Recorder()
    monkeypatch.setattr(auth_email, "get_transport", recorder)
    payload = {"kind": kind, "realm": "client", "to": "a@example.test", "secret": "123456"}
    assert await auth_email.deliver_auth_email({"job_try": 1}, payload) == "sent"
    assert recorder.purposes == [expected]
