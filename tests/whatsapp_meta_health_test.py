"""Clients' own WhatsApp after connecting (D-784): the business token's life and Reconnect,
Meta's account, number, template and delivery webhooks, and duplicate templates.

Graph is reached only through `httpx.MockTransport` (the request asserted is the one httpx
would put on the wire) or a per-test replacement of one `graph` call. Each test mints its own
tenant, so the file runs beside other suites on the shared Postgres.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.actions import execution
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.ingest import meta
from apps.api.main import app as api_app
from apps.api.whatsapp import accounts, graph, hook_routes, signup, templates, token_health
from apps.api.whatsapp.webhooks import SUBSCRIBE_TO, WabaEvent, extract_events
from apps.workers import whatsapp_meta
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]

APP_ID = "123456789012345"
APP_SECRET = "test-meta-app-secret-0123456789"


async def _client() -> UUID:
    created = await create_org_with_receptionist(
        name="WhatsApp Health",
        slug=f"wah-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"]))


def _waba() -> str:
    return str(10**14 + uuid.uuid4().int % 10**14)


@pytest.fixture
def meta_app(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "meta_app_id", APP_ID)
    monkeypatch.setattr(s, "meta_app_secret", APP_SECRET)
    monkeypatch.setattr(s, "whatsapp_signup_config_id", "987654321098765")
    monkeypatch.setattr(s, "whatsapp_onboarding_weekly_limit", 1000)
    monkeypatch.setattr(s, "whatsapp_reconnect_warning_days", 14)


@pytest.fixture
def fake_graph(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"register": [], "expires_at": None, "codes": iter(range(1, 99))}

    async def exchange(*, app_id: str, app_secret: str, code: str) -> str:
        return f"business-token-{next(state['codes'])}"

    async def subscribe(*, waba_id: str, token: str) -> None:
        return None

    async def register(*, phone_number_id: str, token: str, pin: str) -> None:
        state["register"].append(phone_number_id)

    async def info(*, phone_number_id: str, token: str) -> graph.PhoneInfo:
        return graph.PhoneInfo(
            "+91 98765 43210", "Lakshmi Traders", "GREEN", "APPROVED", "TIER_250"
        )

    async def create(**kw: Any) -> tuple[str, str]:
        return str(uuid.uuid4().int % 10**12), "PENDING"

    async def token(**kw: Any) -> graph.TokenInfo:
        return graph.TokenInfo(valid=True, expires_at=state["expires_at"])

    monkeypatch.setattr(graph, "exchange_code", exchange)
    monkeypatch.setattr(graph, "subscribe_app", subscribe)
    monkeypatch.setattr(graph, "register_number", register)
    monkeypatch.setattr(graph, "phone_info", info)
    monkeypatch.setattr(graph, "create_template", create)
    monkeypatch.setattr(graph, "token_info", token)
    return state


async def _connect(
    tenant_id: UUID, waba: str, *, reconnect: bool = False, number: str = "555000111"
) -> signup.ConnectOutcome:
    user_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        _setup, state = await signup.start(
            session, tenant_id=tenant_id, user_id=user_id, reconnect=reconnect
        )
        return await signup.connect(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            payload=signup.ConnectIn(
                state=state,
                code="abc",
                event="FINISH",
                waba_id=waba,
                phone_number_id=number,
                business_id="777",
            ),
        )


async def _account(tenant_id: UUID, account_id: UUID) -> accounts.Account:
    async with tenant_session(tenant_id) as session:
        return await accounts.get_account(session, account_id)


# --- Graph, on the wire -------------------------------------------------------------------


def _graph_answering(
    monkeypatch: pytest.MonkeyPatch, status: int, body: Any, seen: list[httpx.Request]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    monkeypatch.setattr(
        graph,
        "egress_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw),
    )


async def test_metas_reading_of_the_token_is_asked_with_the_app_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []
    expires = int((datetime.now(UTC) + timedelta(days=60)).timestamp())
    _graph_answering(monkeypatch, 200, {"data": {"is_valid": True, "expires_at": expires}}, seen)
    info = await graph.token_info(app_id=APP_ID, app_secret=APP_SECRET, token="biz")
    assert info.valid is True
    assert info.expires_at == datetime.fromtimestamp(expires, UTC)
    request = seen[0]
    assert request.url.path == f"/{graph.GRAPH_BASE.rsplit('/', 1)[1]}/debug_token"
    assert request.url.params["input_token"] == "biz"
    assert request.url.params["access_token"] == f"{APP_ID}|{APP_SECRET}"


async def test_a_token_meta_states_no_expiry_for_has_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _graph_answering(monkeypatch, 200, {"data": {"is_valid": True, "expires_at": 0}}, [])
    info = await graph.token_info(app_id=APP_ID, app_secret=APP_SECRET, token="biz")
    assert info.expires_at is None


@pytest.mark.parametrize(
    ("status", "body", "dead"),
    [
        (400, {"error": {"code": 190, "message": "Error validating access token"}}, True),
        (401, {"error": {"code": 102}}, True),
        (400, {"error": {"code": 100}}, False),
        (500, None, False),
    ],
)
async def test_a_refused_token_is_told_apart_from_any_other_refusal(
    monkeypatch: pytest.MonkeyPatch, status: int, body: Any, dead: bool
) -> None:
    _graph_answering(monkeypatch, status, body, [])
    with pytest.raises(graph.GraphError) as caught:
        await graph.subscribe_app(waba_id="1", token="t")
    assert caught.value.token_dead is dead
    assert graph.token_refused(status, body) is dead


def test_the_pinned_graph_version_is_still_served() -> None:
    from apps.api.actions.whatsapp import META_GRAPH_VERSION, META_GRAPH_VERSION_EXPIRES

    assert graph.GRAPH_BASE.endswith(f"/{META_GRAPH_VERSION}")
    assert datetime.now(UTC).date() < META_GRAPH_VERSION_EXPIRES


# --- the token's life ---------------------------------------------------------------------


async def test_a_stated_expiry_is_stored_and_its_check_queued(
    meta_app: None, fake_graph: dict[str, Any]
) -> None:
    tenant_id = await _client()
    fake_graph["expires_at"] = datetime.now(UTC).replace(microsecond=0) + timedelta(days=60)
    outcome = await _connect(tenant_id, _waba())
    account = await _account(tenant_id, outcome.account_id)
    assert account.token_expires_at == fake_graph["expires_at"]
    assert account.token_checked_at is not None
    assert account.token_state() == "ok"
    async with tenant_session(tenant_id) as session:
        queued = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages WHERE job = :j "
                    "AND payload->>'account_id' = :a"
                ),
                {"j": token_health.TOKEN_CHECK_JOB, "a": str(outcome.account_id)},
            )
        ).scalar_one()
    assert queued == 1


async def test_no_stated_expiry_queues_no_check(meta_app: None, fake_graph: dict[str, Any]) -> None:
    tenant_id = await _client()
    outcome = await _connect(tenant_id, _waba())
    account = await _account(tenant_id, outcome.account_id)
    assert (account.token_expires_at, account.token_state()) == (None, "ok")


async def test_a_token_close_to_its_expiry_asks_the_owner_to_reconnect(
    meta_app: None, fake_graph: dict[str, Any]
) -> None:
    tenant_id = await _client()
    fake_graph["expires_at"] = datetime.now(UTC) + timedelta(days=3)
    outcome = await _connect(tenant_id, _waba())
    assert (await _account(tenant_id, outcome.account_id)).token_state() == "expiring"


async def test_a_refused_token_stops_further_calls_and_alarms_once(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    alarms: list[str] = []
    monkeypatch.setattr(token_health, "alert", lambda _s, code, **_k: alarms.append(code))
    tenant_id = await _client()
    outcome = await _connect(tenant_id, _waba())
    async with tenant_session(tenant_id) as session:
        first = await token_health.mark_token_invalid(
            session, account_id=outcome.account_id, cause="send"
        )
        again = await token_health.mark_token_invalid(
            session, account_id=outcome.account_id, cause="send"
        )
    assert (first, again) == (True, False)
    assert alarms == ["whatsapp_token_invalid"]
    account = await _account(tenant_id, outcome.account_id)
    assert (account.status, account.token_state()) == ("needs_attention", "invalid")
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as caught:
            await accounts.account_token(session, tenant_id=tenant_id, account=account)
    assert caught.value.code == "whatsapp_reconnect_needed"


async def test_a_setup_step_meta_refuses_with_190_marks_the_token_not_the_step(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(**kw: Any) -> None:
        raise graph.GraphError("register", status=400, meta_code=190)

    monkeypatch.setattr(graph, "register_number", refuse)
    tenant_id = await _client()
    outcome = await _connect(tenant_id, _waba())
    account = await _account(tenant_id, outcome.account_id)
    assert outcome.status == "needs_attention"
    assert account.setup_error == token_health.TOKEN_INVALID_ERROR
    assert account.token_state() == "invalid"


async def test_reconnect_reseals_the_same_key_and_redoes_nothing(
    meta_app: None, fake_graph: dict[str, Any]
) -> None:
    tenant_id = await _client()
    waba = _waba()
    first = await _connect(tenant_id, waba)
    before = await _account(tenant_id, first.account_id)
    async with tenant_session(tenant_id) as session:
        await token_health.mark_token_invalid(session, account_id=first.account_id, cause="send")
        version = (
            await session.execute(
                text("SELECT version FROM integration_credentials WHERE id = :id"),
                {"id": before.credential_id},
            )
        ).scalar_one()
    again = await _connect(tenant_id, waba, reconnect=True)
    after = await _account(tenant_id, again.account_id)
    assert again.reconnected is True and first.reconnected is False
    assert again.account_id == first.account_id
    assert after.credential_id == before.credential_id
    assert (after.status, after.token_state(), after.setup_error) == ("connected", "ok", None)
    # Registered once, at the first connect; the number keeps its PIN.
    assert fake_graph["register"] == ["555000111"] and again.pin is None
    async with tenant_session(tenant_id) as session:
        assert (
            await session.execute(
                text("SELECT version FROM integration_credentials WHERE id = :id"),
                {"id": after.credential_id},
            )
        ).scalar_one() == version + 1
        token = await accounts.account_token(session, tenant_id=tenant_id, account=after)
    assert token == "business-token-2"


async def test_reconnect_with_another_number_registers_that_number(
    meta_app: None, fake_graph: dict[str, Any]
) -> None:
    tenant_id = await _client()
    waba = _waba()
    await _connect(tenant_id, waba)
    again = await _connect(tenant_id, waba, reconnect=True, number="555000222")
    assert fake_graph["register"] == ["555000111", "555000222"]
    assert again.pin is not None


async def test_reconnect_needs_a_live_number_and_is_not_held_by_the_weekly_limit(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _client()
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as caught:
            await signup.start(session, tenant_id=tenant_id, user_id=uuid.uuid4(), reconnect=True)
    assert caught.value.code == "whatsapp_nothing_to_reconnect"
    await _connect(tenant_id, _waba())
    monkeypatch.setattr(get_settings(), "whatsapp_onboarding_weekly_limit", 1)

    async def full(_session: Any) -> int:
        return 5

    monkeypatch.setattr(signup, "onboardings_this_week", full)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as new:
            await signup.start(session, tenant_id=tenant_id, user_id=uuid.uuid4())
        _setup, state = await signup.start(
            session, tenant_id=tenant_id, user_id=uuid.uuid4(), reconnect=True
        )
    assert new.value.code == "whatsapp_signup_weekly_limit"
    assert state


async def test_the_check_waits_then_warns_then_marks_the_token_dead(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduled: list[tuple[str, datetime]] = []
    alarms: list[str] = []

    async def capture(job: str, payload: dict[str, Any], **kw: Any) -> str:
        scheduled.append((kw["job_id"], kw["_defer_until"]))
        return "job"

    monkeypatch.setattr(whatsapp_meta, "enqueue", capture)
    monkeypatch.setattr(whatsapp_meta, "alert", lambda _s, code, **_k: alarms.append(code))
    monkeypatch.setattr(token_health, "alert", lambda _s, code, **_k: alarms.append(code))
    tenant_id = await _client()
    expires = datetime.now(UTC).replace(microsecond=0) + timedelta(days=60)
    fake_graph["expires_at"] = expires
    outcome = await _connect(tenant_id, _waba())
    payload = {"tenant_id": str(tenant_id), "account_id": str(outcome.account_id)}

    assert await whatsapp_meta.check_whatsapp_token({}, payload) == "scheduled"
    assert scheduled[-1][1] == expires - timedelta(days=14) and alarms == []

    async def move(when: datetime) -> None:
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE whatsapp_accounts SET token_expires_at = :e WHERE id = :id"),
                {"e": when, "id": outcome.account_id},
            )

    soon = datetime.now(UTC) + timedelta(days=2)
    await move(soon)
    assert await whatsapp_meta.check_whatsapp_token({}, payload) == "warned"
    assert alarms == ["whatsapp_token_expiring"] and scheduled[-1][1] == soon
    assert scheduled[-1][0] != scheduled[0][0]

    await move(datetime.now(UTC) - timedelta(minutes=1))
    assert await whatsapp_meta.check_whatsapp_token({}, payload) == "expired"
    assert alarms[-1] == "whatsapp_token_invalid"
    assert (await _account(tenant_id, outcome.account_id)).token_state() == "invalid"
    assert await whatsapp_meta.check_whatsapp_token({}, payload) == "settled"


async def test_an_in_call_send_meta_refuses_for_the_token_marks_the_account(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(token_health, "alert", lambda *_a, **_k: None)
    tenant_id = await _client()
    outcome = await _connect(tenant_id, _waba())
    account = await _account(tenant_id, outcome.account_id)
    assert account.credential_id is not None
    refused = httpx.Response(401, json={"error": {"code": 190}})
    other = httpx.Response(400, json={"error": {"code": 131026}})
    async with tenant_session(tenant_id) as session:
        await execution._note_refused_meta_token(
            session, credential_id=account.credential_id, response=other
        )
        assert (await accounts.get_account(session, account.id)).token_state() == "ok"
        await execution._note_refused_meta_token(
            session, credential_id=account.credential_id, response=refused
        )
        assert (await accounts.get_account(session, account.id)).token_state() == "invalid"
        # A key pasted by hand has no account: nothing to mark, nothing raised.
        assert not await token_health.mark_token_invalid_for_credential(
            session, credential_id=uuid.uuid4(), cause="send"
        )


# --- Meta's webhooks, read ----------------------------------------------------------------


def _entry(field: str, value: dict[str, Any], waba: str = "4242", at: int = 1000) -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": waba, "time": at, "changes": [{"field": field, "value": value}]}],
    }


def test_a_ban_and_a_reinstatement_are_different_codes() -> None:
    ban = extract_events(
        _entry(
            "account_update",
            {"event": "DISABLED_UPDATE", "ban_info": {"waba_ban_state": "DISABLE"}},
        )
    )
    back = extract_events(
        _entry(
            "account_update",
            {"event": "DISABLED_UPDATE", "ban_info": {"waba_ban_state": "REINSTATE"}},
        )
    )
    bare = extract_events(_entry("account_update", {"event": "DISABLED_UPDATE"}))
    assert [ban[0].code, back[0].code, bare[0].code] == ["DISABLE", "REINSTATE", "DISABLED_UPDATE"]


def test_a_restriction_names_what_is_restricted() -> None:
    value = {
        "event": "ACCOUNT_RESTRICTION",
        "restriction_info": [
            {"restriction_type": "RESTRICTED_BIZ_INITIATED_MESSAGING", "expiration": 1700000000}
        ],
    }
    assert extract_events(_entry("account_update", value))[0].code == (
        "RESTRICTED_BIZ_INITIATED_MESSAGING"
    )


def test_the_number_limit_is_read_from_the_field_that_replaces_current_limit() -> None:
    new = extract_events(
        _entry(
            "phone_number_quality_update",
            {"event": "THROUGHPUT_UPGRADE", "max_daily_conversations_per_business": "TIER_10K"},
        )
    )
    old = extract_events(
        _entry("phone_number_quality_update", {"event": "UPGRADE", "current_limit": "TIER_1K"})
    )
    assert (new[0].detail["limit"], old[0].detail["limit"]) == ("TIER_10K", "TIER_1K")


def test_a_category_notice_carries_the_category_it_will_become() -> None:
    notice = extract_events(
        _entry(
            "template_category_update",
            {
                "message_template_id": 99,
                "message_template_name": "order_ready",
                "message_template_language": "en",
                "new_category": "UTILITY",
                "correct_category": "MARKETING",
            },
        )
    )
    applied = extract_events(
        _entry(
            "template_category_update",
            {
                "message_template_id": 99,
                "new_category": "MARKETING",
                "previous_category": "UTILITY",
            },
        )
    )
    assert notice[0].code == applied[0].code == "MARKETING"


def test_a_pause_keeps_its_kind_and_free_text_is_never_kept() -> None:
    paused = extract_events(
        _entry(
            "message_template_status_update",
            {
                "event": "PAUSED",
                "message_template_id": 5,
                "reason": "NONE",
                "other_info": {"title": "FIRST_PAUSE", "description": "paused"},
            },
        )
    )
    rejected = extract_events(
        _entry(
            "message_template_status_update",
            {
                "event": "REJECTED",
                "message_template_id": 5,
                "reason": "INVALID_FORMAT",
                "rejection_info": {"reason": "words about the body", "recommendation": "fix it"},
            },
        )
    )
    assert paused[0].detail["reason"] == "FIRST_PAUSE"
    assert rejected[0].detail["reason"] == "INVALID_FORMAT"
    assert "words about the body" not in json.dumps(rejected[0].payload())


def test_delivered_and_read_are_kept_without_the_message_or_the_person() -> None:
    value = {
        "statuses": [
            {
                "id": "wamid.HBgLMTY1MDM4Nzk0MzkVAgARGBI3",
                "status": "delivered",
                "recipient_id": "919876543210",
            },
            {
                "id": "wamid.HBgLMTY1MDM4Nzk0MzkVAgARGBI4",
                "status": "read",
                "recipient_id": "919876543210",
            },
            {"id": "wamid.x", "status": "sent", "recipient_id": "919876543210"},
        ]
    }
    events = extract_events(_entry("messages", value))
    assert [e.kind for e in events] == ["delivered", "delivered"]
    dumped = json.dumps([e.payload() for e in events])
    assert "919876543210" not in dumped and "wamid" not in dumped


def _signed(body: bytes) -> dict[str, str]:
    digest = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={digest}", "content-type": "application/json"}


async def test_delivery_statuses_are_coalesced_without_an_inbox_row_each(
    meta_app: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued: list[str] = []

    async def fake_enqueue(job: str, payload: dict[str, Any], **kw: Any) -> str:
        assert "inbox_id" not in payload
        queued.append(kw["job_id"])
        return "job"

    monkeypatch.setattr(hook_routes, "enqueue", fake_enqueue)
    value = {"statuses": [{"id": "wamid.a", "status": "delivered", "recipient_id": "91"}]}
    body = json.dumps(_entry("messages", value, waba=_waba())).encode()
    transport = httpx.ASGITransport(app=api_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as http:
        bad = await http.post("/hooks/v1/meta/whatsapp", content=body)
        answer = await http.post("/hooks/v1/meta/whatsapp", content=body, headers=_signed(body))
    assert bad.status_code == 401
    assert answer.status_code == 200 and answer.json()["accepted"] == 1
    assert queued and queued[0].startswith("wa-delivered:")


# --- Meta's webhooks, applied -------------------------------------------------------------


async def _connected(tenant_id: UUID) -> tuple[UUID, str]:
    waba = _waba()
    outcome = await _connect(tenant_id, waba)
    return outcome.account_id, waba


async def test_a_client_removing_our_app_kills_the_token(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(whatsapp_meta, "alert", lambda *_a, **_k: None)
    monkeypatch.setattr(token_health, "alert", lambda *_a, **_k: None)
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    event = WabaEvent(waba, "account", "account_update", "PARTNER_APP_UNINSTALLED")
    assert await whatsapp_meta._apply(account_id, tenant_id, event) == "account_recorded"
    account = await _account(tenant_id, account_id)
    assert (account.status, account.token_state()) == ("needs_attention", "invalid")


async def test_a_reinstated_account_is_connected_again(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    alarms: list[str] = []
    monkeypatch.setattr(whatsapp_meta, "alert", lambda _s, code, **_k: alarms.append(code))
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    await whatsapp_meta._apply(
        account_id, tenant_id, WabaEvent(waba, "account", "account_update", "DISABLE")
    )
    assert (await _account(tenant_id, account_id)).status == "needs_attention"
    await whatsapp_meta._apply(
        account_id, tenant_id, WabaEvent(waba, "account", "account_update", "REINSTATE")
    )
    account = await _account(tenant_id, account_id)
    assert (account.status, account.account_alert) == ("connected", "REINSTATE")
    assert alarms == ["whatsapp_account_restricted"]


async def test_a_routine_event_does_not_hide_that_meta_stopped_the_account(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    alarms: list[str] = []
    monkeypatch.setattr(whatsapp_meta, "alert", lambda _s, code, **_k: alarms.append(code))
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)

    async def arrives(field: str, value: dict[str, Any]) -> tuple[str, str | None]:
        (event,) = extract_events(_entry(field, value, waba=waba))
        await whatsapp_meta._apply(account_id, tenant_id, event)
        account = await _account(tenant_id, account_id)
        return account.status, account.account_alert

    rejected = await arrives("account_review_update", {"decision": "REJECTED"})
    assert rejected == ("needs_attention", "ACCOUNT_REVIEW_REJECTED")
    assert await arrives("account_update", {"event": "PARTNER_ADDED"}) == rejected
    approved = await arrives("account_review_update", {"decision": "APPROVED"})
    assert approved == ("connected", "ACCOUNT_REVIEW_APPROVED")
    photo = {"alert_info": {"alert_type": "PROFILE_PICTURE_LOST", "alert_severity": "WARNING"}}
    assert await arrives("account_alerts", photo) == ("connected", "PROFILE_PICTURE_LOST")
    assert alarms == ["whatsapp_account_restricted"]


async def test_a_changed_pin_and_a_new_limit_are_acted_on(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    alarms: list[str] = []
    monkeypatch.setattr(whatsapp_meta, "alert", lambda _s, code, **_k: alarms.append(code))

    async def unread(session: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(whatsapp_meta, "_refresh_number", unread)
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    for name in ("PIN_RESET_REQUEST", "PIN_CHANGED"):
        (event,) = extract_events(_entry("security", {"event": name}, waba=waba))
        assert await whatsapp_meta._apply(account_id, tenant_id, event) == "security_recorded"
    assert alarms == ["whatsapp_number_pin_changed"], "asking for a reset changes nothing yet"
    for limit, kept in (("TIER_2K", "TIER_2K"), (10000, "10000")):
        value = {"max_daily_conversations_per_business": limit, "max_phone_numbers_per_waba": 25}
        (event,) = extract_events(_entry("business_capability_update", value, waba=waba))
        assert await whatsapp_meta._apply(account_id, tenant_id, event) == "quality_recorded"
        assert (await _account(tenant_id, account_id)).messaging_limit == kept


def test_every_field_we_ask_meta_for_is_one_we_act_on() -> None:
    for name in SUBSCRIBE_TO:
        if name == "messages":
            continue
        produced = extract_events(_entry(name, {"event": "X", "decision": "X"}))
        assert [event.kind for event in produced] != ["activity"], name


async def test_a_delivery_as_big_as_meta_sends_is_taken(
    meta_app: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = json.dumps(_entry("automatic_events", {"padding": "x" * (3 * 1024 * 1024 - 400)}))
    raw = body.encode()
    assert 2 * 1024 * 1024 < len(raw) < hook_routes.MAX_HOOK_BODY_BYTES

    async def taken(*_a: Any, **_k: Any) -> str:
        return "id"

    monkeypatch.setattr(hook_routes, "enqueue", taken)
    headers = {meta.SIGNATURE_HEADER: meta.sign(app_secret=APP_SECRET, body=raw)}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_app), base_url="http://api"
    ) as http:
        answer = await http.post("/hooks/v1/meta/whatsapp", content=raw, headers=headers)
        over = await http.post(
            "/hooks/v1/meta/whatsapp", content=raw + b" " * 200_000, headers=headers
        )
    assert answer.status_code == 200, answer.text
    assert over.status_code == 413


async def test_a_number_event_rereads_the_number_and_keeps_the_account_alert(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(whatsapp_meta, "alert", lambda *_a, **_k: None)
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    await whatsapp_meta._apply(
        account_id,
        tenant_id,
        WabaEvent(waba, "account", "account_update", "RESTRICTED_BIZ_INITIATED_MESSAGING"),
    )

    async def yellow(*, phone_number_id: str, token: str) -> graph.PhoneInfo:
        return graph.PhoneInfo(
            "+91 98765 43210", "Lakshmi Traders", "YELLOW", "APPROVED", "TIER_2K"
        )

    monkeypatch.setattr(graph, "phone_info", yellow)
    await whatsapp_meta._apply(
        account_id,
        tenant_id,
        WabaEvent(
            waba, "phone_quality", "phone_number_quality_update", "FLAGGED", {"limit": "TIER_2K"}
        ),
    )
    account = await _account(tenant_id, account_id)
    assert (account.quality_rating, account.messaging_limit) == ("YELLOW", "TIER_2K")
    assert account.account_alert == "RESTRICTED_BIZ_INITIATED_MESSAGING"


async def test_a_number_event_with_a_dead_token_marks_it(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(whatsapp_meta, "alert", lambda *_a, **_k: None)
    monkeypatch.setattr(token_health, "alert", lambda *_a, **_k: None)
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)

    async def dead(**kw: Any) -> graph.PhoneInfo:
        raise graph.GraphError("phone_info", status=401, meta_code=190)

    monkeypatch.setattr(graph, "phone_info", dead)
    await whatsapp_meta._apply(
        account_id,
        tenant_id,
        WabaEvent(waba, "phone_quality", "phone_number_quality_update", "UPGRADE"),
    )
    assert (await _account(tenant_id, account_id)).token_state() == "invalid"


async def test_a_delivery_moves_last_delivered(meta_app: None, fake_graph: dict[str, Any]) -> None:
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    assert (await _account(tenant_id, account_id)).last_delivered_at is None
    outcome = await whatsapp_meta._apply(
        account_id, tenant_id, WabaEvent(waba, "delivered", "messages", "read")
    )
    assert outcome == "delivery_recorded"
    assert (await _account(tenant_id, account_id)).last_delivered_at is not None


async def _template(tenant_id: UUID, account_id: UUID, name: str = "order_ready") -> str:
    meta_id = str(uuid.uuid4().int % 10**12)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO whatsapp_templates (id, tenant_id, account_id, name, language, "
                "category, body, variables, origin, status, meta_template_id, created_at, "
                "updated_at) VALUES (:id, :t, :a, :n, 'en', 'UTILITY', 'Your order is ready.', "
                "'[]'::jsonb, 'client', 'pending', :m, now(), now())"
            ),
            {"id": uuid.uuid4(), "t": tenant_id, "a": account_id, "n": name, "m": meta_id},
        )
    return meta_id


async def _template_row(tenant_id: UUID, meta_id: str) -> tuple[str, str | None, str | None]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, rejection_code, category_changed_to FROM whatsapp_templates "
                    "WHERE meta_template_id = :m"
                ),
                {"m": meta_id},
            )
        ).one()
    return str(row[0]), row[1], row[2]


async def test_a_pause_keeps_its_reason_and_approval_clears_it(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(whatsapp_meta, "alert", lambda *_a, **_k: None)
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    meta_id = await _template(tenant_id, account_id)

    def status(event: str, reason: str | None) -> WabaEvent:
        detail = {"template_id": meta_id, "name": "order_ready", "language": "en"}
        if reason:
            detail["reason"] = reason
        return WabaEvent(waba, "template_status", "message_template_status_update", event, detail)

    await whatsapp_meta._apply(account_id, tenant_id, status("PAUSED", "FIRST_PAUSE"))
    assert await _template_row(tenant_id, meta_id) == ("paused", "FIRST_PAUSE", None)
    await whatsapp_meta._apply(account_id, tenant_id, status("REINSTATED", None))
    assert await _template_row(tenant_id, meta_id) == ("approved", None, None)


async def test_a_category_change_is_shown_and_a_return_to_the_original_clears_it(
    meta_app: None, fake_graph: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(whatsapp_meta, "alert", lambda *_a, **_k: None)
    tenant_id = await _client()
    account_id, waba = await _connected(tenant_id)
    meta_id = await _template(tenant_id, account_id)

    def moved(to: str) -> WabaEvent:
        return WabaEvent(
            waba,
            "template_category",
            "template_category_update",
            to,
            {"template_id": meta_id, "name": "order_ready", "language": "en"},
        )

    await whatsapp_meta._apply(account_id, tenant_id, moved("MARKETING"))
    assert (await _template_row(tenant_id, meta_id))[2] == "MARKETING"
    await whatsapp_meta._apply(account_id, tenant_id, moved("UTILITY"))
    assert (await _template_row(tenant_id, meta_id))[2] is None


# --- templates ----------------------------------------------------------------------------


async def test_the_same_words_twice_in_one_language_are_refused_before_meta(
    meta_app: None, fake_graph: dict[str, Any]
) -> None:
    tenant_id = await _client()
    account_id, _ = await _connected(tenant_id)
    await _template(tenant_id, account_id)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as caught:
            await templates.refuse_duplicate(
                session,
                account_id=account_id,
                name="order_done",
                language="en",
                body="  Your order   is ready. ",
            )
        assert caught.value.code == "whatsapp_template_duplicate"
        # The same name (a resubmission) and another language are not duplicates.
        await templates.refuse_duplicate(
            session,
            account_id=account_id,
            name="order_ready",
            language="en",
            body="Your order is ready.",
        )
        await templates.refuse_duplicate(
            session,
            account_id=account_id,
            name="order_done",
            language="hi",
            body="Your order is ready.",
        )


def test_whybs_own_owner_templates_pass_the_rules_clients_templates_are_held_to() -> None:
    """The drafts the founder submits for WHYB Voice's own number are checked by the same
    rules a client's template is, so Meta does not refuse one for a reason we can see."""
    from pathlib import Path

    drafts = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "apps/api/notifications/owner_whatsapp_templates.json"
        ).read_text(encoding="utf-8")
    )["templates"]
    for draft in drafts.values():
        templates.check_template(
            name=draft["proposed_name"],
            language="en",
            category="UTILITY",
            body=draft["body"],
            examples=list(draft["examples"]),
        )
        assert len(draft["variables"]) == len(draft["examples"])
