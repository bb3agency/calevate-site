"""The operator's webhook view: what is remembered, the states, the self-test, Resend's one press
and the watch that alarms. The receivers themselves are `vendor_webhooks_test.py`."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from apps.api.billing import payment_routes, payments
from apps.api.core import alert_admission, errors
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.core.transport import ResendTransport
from apps.api.db.session import untenanted_session
from apps.api.main import app
from apps.api.notifications import resend_hook_routes, resend_webhooks
from apps.api.ops import secret_routes, webhook_routes, webhook_status
from apps.api.ops.secret_service import read_secrets
from apps.api.reliability import hook_health
from apps.api.whatsapp import hook_routes
from apps.workers import webhook_watch
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.platform_secrets_test import _purge as _purge_secrets
from tests.vendor_webhooks_test import HOOK_KEYS, RAZORPAY_SECRET, RESEND_SECRET, SAVED, UNSET

ADDRESS = "https://api.hooks.test/hooks/v1/resend"


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    await get_redis().delete(*HOOK_KEYS)
    yield
    await get_redis().delete(*HOOK_KEYS)


@pytest.fixture
def nothing_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in UNSET:
        monkeypatch.setattr(get_settings(), key, None)


@pytest.fixture
def all_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in SAVED.items():
        monkeypatch.setattr(get_settings(), key, value)


def _http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="https://api.hooks.test")


async def _operator(**extra: str) -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Webhooks', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}", **extra}


# --- what is remembered ----------------------------------------------------------------------


async def test_a_delivery_heard_ends_a_run_of_refusals_and_a_silence() -> None:
    hook_health.note_expected("resend")
    first = (await hook_health.read_notes("resend")).expected_since
    hook_health.note_expected("resend")
    await hook_health.note_refused("resend", "mismatch")
    await hook_health.note_refused("resend", "mismatch")
    notes = await hook_health.read_notes("resend")
    assert first is not None and notes.expected_since == first
    assert notes.refused_in_a_row == 2 and notes.received_at is None
    await hook_health.note_received("resend")
    notes = await hook_health.read_notes("resend")
    assert notes.received_at is not None
    assert (notes.refused_in_a_row, notes.expected_since) == (0, None)
    assert notes.refused_reason == "mismatch", "the last refusal is still shown"


async def test_a_redis_that_is_down_costs_no_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_a: Any, **_k: Any) -> Any:
        raise ConnectionError("redis is away")

    with monkeypatch.context() as patch:
        patch.setattr(hook_health, "get_redis", down)
        patch.setattr(alert_admission, "sync_redis", down)
        await hook_health.note_received("razorpay")
        await hook_health.note_refused("razorpay", "bad_signature")
        hook_health.note_expected("resend")
    assert await hook_health.read_notes("razorpay") == hook_health.HookNotes()


async def test_an_email_sent_starts_the_wait_for_its_report_only_once_set_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "resend_webhook_secret", None)
    ResendTransport._expect_a_report()
    assert (await hook_health.read_notes("resend")).expected_since is None
    monkeypatch.setattr(get_settings(), "resend_webhook_secret", RESEND_SECRET)
    ResendTransport._expect_a_report()
    assert (await hook_health.read_notes("resend")).expected_since is not None


# --- the view --------------------------------------------------------------------------------


async def _listed() -> dict[str, dict[str, Any]]:
    async with _http() as http:
        answer = await http.get("/v1/ops/webhooks", headers=await _operator())
    assert answer.status_code == 200, answer.text
    return {row["key"]: row for row in answer.json()["webhooks"]}


async def test_the_view_says_what_is_missing(nothing_saved: None) -> None:
    rows = await _listed()
    assert set(rows) == set(webhook_status.BY_KEY)
    assert rows["razorpay"]["state"] == "not_set_up"
    assert "razorpay_webhook_secret" in rows["razorpay"]["missing"]
    assert rows["resend"]["missing"] == ["resend_webhook_secret"]
    assert rows["kyc"]["missing"][0] == "kyc_verification_provider"
    assert not rows["razorpay"]["testable"]


async def test_the_view_follows_a_webhook_from_saved_to_heard_to_refusing(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "webhook_refusals_alarm_count", 2)
    rows = await _listed()
    assert RAZORPAY_SECRET not in json.dumps(rows) and RESEND_SECRET not in json.dumps(rows)
    assert rows["whatsapp"]["base"] == "https://api.hooks.test"
    assert rows["razorpay"]["events"] == list(payments.SUBSCRIBED_EVENTS)
    assert rows["razorpay"]["testable"]

    await hook_health.note_received("whatsapp")
    assert (await _listed())["whatsapp"]["state"] == "receiving"
    await hook_health.note_refused("whatsapp", "bad_signature")
    await hook_health.note_refused("whatsapp", "bad_signature")
    refusing = (await _listed())["whatsapp"]
    assert refusing["state"] == "refusing" and refusing["refused_in_a_row"] == 2
    assert refusing["last_refused_why"] == webhook_status.REASONS["bad_signature"]


def test_every_address_shown_is_one_the_app_serves() -> None:
    served = app.openapi()["paths"]
    for hook in webhook_status.HOOKS:
        if hook.host != "api" or hook.key == "lead_sources":
            continue
        path = "/hooks/v1/kyc/{provider}" if hook.key == "kyc" else hook.path
        assert path in served, hook.key


async def test_a_payment_mode_that_disagrees_is_not_set_up(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "razorpay_mode", "live")
    assert (await _listed())["razorpay"]["missing"] == ["razorpay_mode"]


async def test_an_identity_provider_that_is_ready_misses_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "kyc_verification_provider", "cashfree")
    monkeypatch.setattr(get_settings(), "kyc_verification_client_id", "id")
    monkeypatch.setattr(get_settings(), "kyc_verification_client_secret", "secret")
    assert (await _listed())["kyc"]["missing"] == []


async def test_notes_that_cannot_be_read_are_not_called_never_heard(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(_hook: str) -> Any:
        raise ConnectionError("redis is away")

    monkeypatch.setattr(webhook_status, "read_notes", down)
    rows = await _listed()
    assert rows["resend"]["heard_known"] is False
    assert rows["plivo"]["heard_known"] is True


async def test_the_phone_companys_calls_are_read_from_the_inbox_and_the_refusals() -> None:
    async with untenanted_session() as session:
        for name in ("completed", "ucc:created:1"):
            await session.execute(
                text(
                    "INSERT INTO webhook_inbox_events (id, provider, event_key, payload_hash, "
                    "status, event_name, created_at, updated_at) VALUES (:id, 'pipecat', :k, 'h', "
                    "'processed', :n, now(), now())"
                ),
                {"id": uuid.uuid4(), "k": uuid.uuid4().hex, "n": name},
            )
        await session.execute(
            text(
                "INSERT INTO platform_alerts (id, fingerprint, code, stage, severity, service, "
                "detail, occurrences) VALUES (:id, :f, 'webhook_source_rejected', "
                "'ROUTE_HANDLER', 'record', 'voice-runtime', "
                "'a plivo request did not carry our callback key', 1)"
            ),
            {"id": uuid.uuid4(), "f": uuid.uuid4().hex},
        )
    rows = await _listed()
    assert rows["plivo"]["last_received_at"] and rows["plivo_ucc"]["last_received_at"]
    assert "callback key" in rows["plivo"]["last_refused_why"]


# --- the self-test ---------------------------------------------------------------------------


def _through(
    monkeypatch: pytest.MonkeyPatch, module: Any, transport: httpx.AsyncBaseTransport
) -> None:
    real = httpx.AsyncClient

    def client(**kw: Any) -> httpx.AsyncClient:
        return real(transport=transport, **kw)

    shim = SimpleNamespace(AsyncClient=client, HTTPError=httpx.HTTPError)
    monkeypatch.setattr(module, "httpx", shim)


@pytest.mark.parametrize("key", ["razorpay", "resend", "whatsapp"])
async def test_the_self_test_goes_through_the_real_receiver_and_is_not_counted_as_heard(
    key: str, all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    for module in (payment_routes, resend_hook_routes, hook_routes, errors):
        monkeypatch.setattr(module, "alert", lambda _s, code, **_k: raised.append(code))
    _through(monkeypatch, webhook_status, ASGITransport(app=app))
    result = await webhook_status.self_test(key)
    assert (result.outcome, result.status) == ("ok", 200), result.detail
    assert (await hook_health.read_notes(key)).received_at is None
    assert raised == []


async def test_the_self_test_tells_a_block_from_a_refusal_from_silence(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def away(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    def challenged(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, html="<html>Just a moment...</html>")

    def refused(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"title": "Unauthorized"})

    outcomes = []
    for handler in (challenged, refused, away):
        with monkeypatch.context() as patch:
            _through(patch, webhook_status, httpx.MockTransport(handler))
            outcomes.append((await webhook_status.self_test("razorpay")).outcome)
    assert outcomes == ["blocked", "refused", "unreachable"]
    monkeypatch.setattr(get_settings(), "resend_webhook_secret", "not a resend secret")
    assert (await webhook_status.self_test("resend")).outcome == "refused"


async def test_the_test_route_refuses_what_it_cannot_test_and_audits_what_it_does(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fine(_key: str) -> webhook_status.TestResult:
        return webhook_status.TestResult("ok", 200, "fine")

    headers = await _operator()
    async with _http() as http:
        plivo = await http.post("/v1/ops/webhooks/plivo/test", headers=headers)
        monkeypatch.setattr(get_settings(), "resend_webhook_secret", None)
        unset = await http.post("/v1/ops/webhooks/resend/test", headers=headers)
        monkeypatch.setattr(get_settings(), "engine_actions_base_url", None)
        nowhere = await http.post("/v1/ops/webhooks/razorpay/test", headers=headers)
        monkeypatch.setattr(webhook_routes, "self_test", fine)
        done = await http.post("/v1/ops/webhooks/razorpay/test", headers=headers)
    codes = [r.json()["type"].rsplit("/", 1)[-1] for r in (plivo, unset, nowhere)]
    assert codes == ["webhook_not_testable", "webhook_not_set_up", "webhook_address_unset"]
    assert done.json() == {"outcome": "ok", "status": 200, "detail": "fine"}


# --- Resend, in one press ----------------------------------------------------------------------


class _Resend:
    """resend.com/docs/api-reference/webhooks, as documented, one row to a page."""

    def __init__(self, *existing: dict[str, Any]) -> None:
        self.rows = list(existing)
        self.calls: list[tuple[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, body))
        if request.headers["authorization"] != "Bearer re_full_access":
            return httpx.Response(401, json={"name": "restricted_api_key"})
        if request.method == "GET" and request.url.path == "/webhooks":
            after = request.url.params.get("after")
            start = next((i + 1 for i, r in enumerate(self.rows) if r["id"] == after), 0)
            page = self.rows[start : start + 1]
            more = start + 1 < len(self.rows)
            return httpx.Response(200, json={"object": "list", "has_more": more, "data": page})
        if request.method == "PATCH":
            return httpx.Response(200, json={"object": "webhook", "id": "wh_ours"})
        return httpx.Response(200, json={"id": "wh_new", "signing_secret": RESEND_SECRET})


@pytest.fixture
async def secrets_table(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    async def stay() -> None:
        """The saved secret must not come into force for the rest of the suite."""

    monkeypatch.setattr(secret_routes, "propagate", stay)
    await _purge_secrets("resend_webhook_secret")
    yield
    await _purge_secrets("resend_webhook_secret")


async def _connect(full_access_key: str | None = "re_full_access") -> httpx.Response:
    headers = await _operator(**{"X-Confirm-Action": webhook_routes.CONNECT_RESEND_CONFIRMATION})
    async with _http() as http:
        return await http.post(
            "/v1/ops/webhooks/resend/connect",
            json={"full_access_key": full_access_key},
            headers=headers,
        )


async def test_one_press_makes_our_webhook_at_resend_and_saves_its_secret(
    all_saved: None, secrets_table: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    vendor = _Resend({"id": "wh_other", "endpoint": "https://elsewhere.test/hook"})
    _through(monkeypatch, resend_webhooks, httpx.MockTransport(vendor))
    answer = await _connect()
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"result": "created", "address": ADDRESS}
    method, body = vendor.calls[-1]
    assert method == "POST" and body["endpoint"] == ADDRESS
    assert set(body["events"]) == set(resend_webhooks.SUBSCRIBE_TO)
    async with untenanted_session() as session:
        stored = {row.key: row for row in await read_secrets(session)}
    assert stored["resend_webhook_secret"].last_four == RESEND_SECRET[-4:]


async def test_one_press_switches_a_disabled_webhook_back_on(
    all_saved: None, secrets_table: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    vendor = _Resend(
        {"id": "wh_other", "endpoint": "https://elsewhere.test/hook"},
        {"id": "wh_ours", "endpoint": ADDRESS, "status": "disabled"},
    )
    _through(monkeypatch, resend_webhooks, httpx.MockTransport(vendor))
    answer = await _connect()
    assert answer.json()["result"] == "repaired"
    (patched,) = [body for method, body in vendor.calls if method == "PATCH"]
    assert patched["status"] == "enabled"
    assert "POST" not in [method for method, _ in vendor.calls]


async def test_a_sending_key_is_told_what_key_to_make(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _through(monkeypatch, resend_webhooks, httpx.MockTransport(_Resend()))
    monkeypatch.setattr(get_settings(), "resend_api_key", "re_sending_only")
    answer = await _connect(None)
    assert answer.status_code == 422, answer.text
    assert "Full access" in answer.json()["remediation"]
    monkeypatch.setattr(get_settings(), "resend_api_key", None)
    assert (await _connect(None)).json()["type"].endswith("/resend_key_missing")


async def test_connecting_refuses_when_it_could_not_take_effect(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(webhook_routes, "env_declares", lambda _key: True)
        assert (await _connect()).json()["type"].endswith("/secret_set_in_environment")
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", None)
    assert (await _connect()).json()["type"].endswith("/webhook_address_unset")


async def test_a_resend_that_answers_nonsense_saves_nothing(
    all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def away(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    def never_ends(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"has_more": True, "data": [{"id": "wh_x"}]})
        return httpx.Response(200, json=["not", "an", "object"])

    handlers = (
        away,
        lambda _r: httpx.Response(500, json={}),
        lambda _r: httpx.Response(200, text="<html>"),
        never_ends,
    )
    for handler in handlers:
        with monkeypatch.context() as patch:
            _through(patch, resend_webhooks, httpx.MockTransport(handler))
            answer = await _connect()
        assert answer.status_code >= 500, answer.text
        assert answer.json()["type"].endswith("/resend_unreachable")


# --- the watch -------------------------------------------------------------------------------


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[str, str]]]:
    seen: dict[str, list[tuple[str, str]]] = {"raised": [], "ended": []}
    monkeypatch.setattr(
        webhook_watch,
        "alert",
        lambda _s, code, *, episode, **_k: seen["raised"].append((code, episode)),
    )
    monkeypatch.setattr(
        webhook_watch,
        "resolve_alert",
        lambda _s, code, *, episode: seen["ended"].append((code, episode)),
    )
    return seen


async def test_the_watch_alarms_on_refusals_and_on_emails_never_reported_on(
    all_saved: None, board: dict[str, list[tuple[str, str]]]
) -> None:
    for _ in range(get_settings().webhook_refusals_alarm_count):
        await hook_health.note_refused("whatsapp", "bad_signature")
    quiet_for = timedelta(hours=get_settings().webhook_silence_alarm_hours, minutes=5)
    since = str(int((datetime.now(UTC) - quiet_for).timestamp()))
    await get_redis().hset(hook_health.note_key("resend"), hook_health.EXPECTED, since)
    assert json.loads(await webhook_watch.watch_webhooks({})) == {
        "whatsapp": "refusing",
        "resend": "silent",
    }
    assert set(board["raised"]) == {("webhook_refusing", "whatsapp"), ("webhook_silent", "resend")}
    assert (await _listed())["resend"]["state"] == "silent"

    board["raised"].clear()
    await hook_health.note_received("resend")
    await hook_health.note_received("whatsapp")
    assert json.loads(await webhook_watch.watch_webhooks({})) == {}
    assert ("webhook_silent", "resend") in board["ended"]
    assert ("webhook_refusing", "whatsapp") in board["ended"]
    # A WhatsApp verdict found by asking is raised elsewhere, so it is not this watch's to end.
    assert ("webhook_silent", "whatsapp") not in board["ended"]


async def test_a_webhook_that_is_not_set_up_never_alarms(
    nothing_saved: None, board: dict[str, list[tuple[str, str]]]
) -> None:
    for _ in range(9):
        await hook_health.note_refused("resend", "no_secret")
    assert json.loads(await webhook_watch.watch_webhooks({})) == {}
    assert board["raised"] == []
