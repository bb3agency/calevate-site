"""In-call tools on ThinnestAI: custom actions registered at publish, verified per agent, and
ending in the same writes as every other opt-out and call-back path (D-678 phase 2).

The vendor is an `httpx.MockTransport` built from the documented shapes in
`thinnest-findings/mirror/snapshots/2026-10-07/pages/api-reference/`: an action is created
OFF and `enabled` on create is refused (actions/create-action.md:7, :93-98); headers are
write-only, only `headerNames` come back (:457, :7); `PATCH` with headers replaces the set
(actions/update-action.md:7); list is `{items, nextCursor}` (actions/list-actions.md:133-147);
`test` answers `{ok, status, result}` (actions/test-action.md:99-118). An action call names
its call in the `X-Call-Id` header and the body's `{{call.id}}`
(snapshots/2026-10-08/pages/agent/custom-api.md:84-119), read back with `GET /calls/{id}`.

SHARED DATABASE DISCIPLINE: every row is minted here and every assertion is scoped to it.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from apps.api.agents.test_window import open_window
from apps.api.callbacks import service as callbacks_service
from apps.api.compliance.trial_access import TRIAL_CALLBACK_SAY
from apps.api.core.envelope import envelope_from_row
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine.thinnest_actions import (
    CALL_ID_FIELD,
    CALL_ID_HEADER,
    CALL_ID_PLACEHOLDER,
    SECRET_HEADER,
    ThinnestActions,
    set_thinnest_actions,
)
from apps.api.main import app as api_app
from apps.api.reliability.engine_actions import (
    ACTION_NAMES,
    action_secret_context,
    check_agent_actions,
    definitions,
    ensure_agent_actions,
    open_action_secret,
    retire_agent_actions,
)
from apps.api.worker import engine_actions as action_route
from apps.api.worker import in_call_tools
from apps.api.worker.engine_actions import (
    NOT_MATCHED_SAY,
    TEST_CHAT_ANSWERS,
    TEST_CHAT_CALLBACK_STATUS,
    TEST_CHAT_HEADER,
    TEST_CHAT_OPT_OUT_STATUS,
    UNAVAILABLE_SAY,
    is_test_chat,
)
from apps.api.worker.in_call_tools import CALLBACK_NOT_BOOKABLE_SAY, OPTOUT_DONE_SAY
from sqlalchemy import text
from tests.smoke_pipeline_test import _seed_tenant

pytestmark = [pytest.mark.rls]

ENGINE = "thinnest"
BASE = "https://api.calevate.example"
IST = ZoneInfo("Asia/Kolkata")


class FakeThinnest:
    """Their actions collections and live-call list, in memory."""

    def __init__(self) -> None:
        self.actions: dict[str, dict[str, dict[str, Any]]] = {}
        #: The header VALUES the vendor sealed, which its API never returns.
        self.sealed: dict[str, dict[str, str]] = {}
        self.live: list[dict[str, Any]] = []
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []
        self.calls_fail = False
        self.test_ok = True

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer ta_live_test"
        path = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        if path.startswith("/calls/") and request.method == "GET":
            if self.calls_fail:
                return httpx.Response(500, json={"error": "boom"})
            wanted = path.removeprefix("/calls/")
            row = next((c for c in self.live if c["id"] == wanted), None)
            if row is None:
                return httpx.Response(404, json={"error": "No such call.", "code": "not_found"})
            return httpx.Response(200, json=row)
        parts = path.strip("/").split("/")
        assert parts[0] == "agents" and parts[2] == "actions"
        agent = parts[1]
        held = self.actions.setdefault(agent, {})
        if len(parts) == 3 and request.method == "GET":
            return httpx.Response(200, json={"items": list(held.values()), "nextCursor": None})
        if len(parts) == 3 and request.method == "POST":
            assert body is not None
            if "enabled" in body:
                return httpx.Response(400, json={"error": "Actions are created switched off."})
            if any(a["name"] == body["name"] for a in held.values()):
                return httpx.Response(409, json={"error": "An action with that name exists."})
            action_id = f"act_{uuid.uuid4().hex[:12]}"
            headers = body.pop("headers", {})
            self.sealed[action_id] = dict(headers)
            row = {
                "id": action_id,
                "agent": agent,
                **body,
                "headerNames": sorted(headers),
                "speakBefore": body.get("speakBefore"),
                "speakAfter": None,
                "enabled": False,
                "createdAt": "2026-10-07T09:41:00Z",
                "updatedAt": "2026-10-07T09:41:00Z",
            }
            held[action_id] = row
            return httpx.Response(201, json=row)
        action_id = parts[3]
        row = held.get(action_id)
        if row is None:
            return httpx.Response(404, json={"error": "That action was not found."})
        if len(parts) == 5 and parts[4] == "test":
            return httpx.Response(
                200,
                json={"ok": self.test_ok, "status": 200 if self.test_ok else 401, "result": "."},
            )
        if request.method == "PATCH":
            assert body is not None
            if "headers" in body:
                headers = body.pop("headers")
                self.sealed[action_id] = dict(headers)
                row["headerNames"] = sorted(headers)
            row.update(body)
            return httpx.Response(200, json=row)
        if request.method == "DELETE":
            del held[action_id]
            return httpx.Response(204)
        return httpx.Response(405)

    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _ in self.requests if m != "GET" and not p.endswith("/test")]


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeThinnest]:
    fake = FakeThinnest()
    client = ThinnestActions(
        api_key="ta_live_test",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler),
            base_url="https://app.thinnest.ai/api/v1",
            headers={"Authorization": "Bearer ta_live_test"},
        ),
    )
    set_thinnest_actions(client)
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", BASE)
    monkeypatch.setattr(get_settings(), "engine", ENGINE)
    yield fake
    set_thinnest_actions(None)


async def _route(*, active: bool = True) -> tuple[uuid.UUID, uuid.UUID, str]:
    tenant_id, agent_id = await _seed_tenant(f"fakeagent_{uuid.uuid4().hex[:10]}")
    ref = f"ag_{uuid.uuid4()}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('thinnest', :ref, :tid, :aid, :act, "
                "now(), now())"
            ),
            {"ref": ref, "tid": tenant_id, "aid": agent_id, "act": active},
        )
    return tenant_id, agent_id, ref


async def _ensure(tenant_id: uuid.UUID, ref: str) -> Any:
    async with tenant_session(tenant_id) as session:
        return await ensure_agent_actions(session, engine=ENGINE, engine_agent_ref=ref)


async def _held_secret(tenant_id: uuid.UUID, ref: str) -> str | None:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT action_secret_ciphertext, action_secret_nonce, "
                    "action_secret_dek_wrapped, action_secret_dek_nonce, "
                    "action_secret_kek_version FROM engine_agent_routes "
                    "WHERE engine = 'thinnest' AND engine_agent_ref = :ref"
                ),
                {"ref": ref},
            )
        ).one()
    envelope = envelope_from_row(tuple(row))
    return (
        None
        if envelope is None
        else open_action_secret(envelope, engine=ENGINE, engine_agent_ref=ref)
    )


async def _published(vendor: FakeThinnest) -> tuple[uuid.UUID, uuid.UUID, str, str]:
    tenant_id, agent_id, ref = await _route()
    await _ensure(tenant_id, ref)
    secret = await _held_secret(tenant_id, ref)
    assert secret
    return tenant_id, agent_id, ref, secret


def _live(
    ref: str, *, phone: str, direction: str = "inbound", reference: str | None = None
) -> tuple[str, dict[str, Any]]:
    call_id = f"out_{uuid.uuid4()}" if direction == "outbound" else f"in_{uuid.uuid4()}"
    return call_id, {
        "id": call_id,
        "status": "connected",
        "direction": direction,
        "phone": phone,
        "reference": reference,
        "agent": {"id": ref, "name": "x"},
    }


async def _post(
    tool: str,
    ref: str,
    secret: str | None,
    body: dict[str, Any],
    engine: str = ENGINE,
    *,
    call_id: str | None = None,
) -> httpx.Response:
    """One action call as the platform makes it: our secret, and the call it was made on in
    `X-Call-Id` and in the body's `call_id` (both filled by the platform, never the model)."""
    headers = {SECRET_HEADER: secret} if secret is not None else {}
    if call_id is not None:
        headers[CALL_ID_HEADER] = call_id
        body = {CALL_ID_FIELD: call_id, **body}
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        return await raw.post(
            f"/v1/worker/engine-actions/{engine}/{tool}?agent={ref}",
            content=json.dumps(body),
            headers={**headers, "Content-Type": "application/json"},
        )


# --- the wire shape ------------------------------------------------------------


def test_every_action_is_a_documented_shape_with_quoted_placeholders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", BASE)
    for definition in definitions(ENGINE, "ag_x"):
        wire = definition.wire()
        assert wire["method"] == "POST" and wire["url"].startswith(f"{BASE}/v1/worker/")
        assert wire["url"].endswith("?agent=ag_x") and "{{" not in wire["url"]
        assert 3 <= len(wire["name"]) <= 40 and wire["name"].replace("_", "").isalnum()
        assert len(wire["description"]) >= 10 and len(wire["parameters"]) <= 20
        template = json.loads(wire["bodyTemplate"])
        # Every body names its call with the platform-filled `{{call.id}}`, which is not a
        # parameter the model sees (agent/custom-api.md:84-96).
        assert template == {
            CALL_ID_FIELD: CALL_ID_PLACEHOLDER,
            **{p["name"]: "{{" + p["name"] + "}}" for p in wire["parameters"]},
        }
        assert all(p["name"] != "caller_number" for p in wire["parameters"])
        assert "enabled" not in wire and "headers" not in wire
    names = {d.name for d in definitions(ENGINE, "ag_x")}
    assert names == set(ACTION_NAMES.values()) - {ACTION_NAMES["handoff"]}
    # The vendor's reserved built-ins (agent/custom-api.md:87-88).
    assert not names & {"search_knowledge", "capture_lead", "escalate_to_human"}


def test_the_agent_body_switches_off_the_vendors_own_callback_and_escalation() -> None:
    from apps.api.engine.thinnest import ThinnestEngine
    from tests.thinnest_engine_test import _cfg

    body = ThinnestEngine(api_key="ta_live_test")._agent_body(_cfg())
    assert body["scheduleCallbacks"] is False
    assert body["escalation"] == {"onNoAnswer": False, "onRequest": False}


# --- lifecycle -----------------------------------------------------------------


async def test_publish_registers_three_actions_off_then_on_with_our_sealed_header(
    vendor: FakeThinnest,
) -> None:
    tenant_id, _agent, ref = await _route()
    result = await _ensure(tenant_id, ref)
    assert (result.created, result.repaired, result.reenabled) == (3, 0, 0)
    secret = await _held_secret(tenant_id, ref)
    assert secret and len(secret) >= 32
    held = vendor.actions[ref]
    assert {a["name"] for a in held.values()} == set(ACTION_NAMES.values()) - {
        ACTION_NAMES["handoff"]
    }
    assert all(a["enabled"] is True for a in held.values())
    assert all(vendor.sealed[i] == {SECRET_HEADER: secret} for i in held)
    # Created off, enabled by PATCH: no POST body carried `enabled` (the fake refuses one).
    posts = [b for m, p, b in vendor.requests if m == "POST" and p.endswith("/actions")]
    assert len(posts) == 3 and all("enabled" not in (b or {}) for b in posts)
    # Sealed under PLATFORM_KEK, bound to this route: the AAD names the agent.
    assert action_secret_context(ENGINE, ref).endswith(ref)


async def test_republish_converges_without_duplicates_or_writes(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    await _ensure(tenant_id, ref)
    before = vendor.writes()
    again = await _ensure(tenant_id, ref)
    assert (again.created, again.repaired, again.reenabled, again.rekeyed) == (0, 0, 0, False)
    assert vendor.writes() == before
    assert len(vendor.actions[ref]) == 3


async def test_drift_is_repaired_and_reported(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    await _ensure(tenant_id, ref)
    rows = list(vendor.actions[ref].values())
    rows[0]["description"] = "Edited in the console by somebody."
    rows[1]["enabled"] = False
    verdict = await check_agent_actions(tenant_id=tenant_id, engine=ENGINE, engine_agent_ref=ref)
    assert verdict == "repaired"
    assert all(a["enabled"] for a in vendor.actions[ref].values())
    wanted = {d.name: d.description for d in definitions(ENGINE, ref)}
    assert all(a["description"] == wanted[a["name"]] for a in vendor.actions[ref].values())
    assert (
        await check_agent_actions(tenant_id=tenant_id, engine=ENGINE, engine_agent_ref=ref)
        == "in_sync"
    )


async def test_a_failed_probe_is_reported_as_unreachable(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    await _ensure(tenant_id, ref)
    vendor.test_ok = False
    verdict = await check_agent_actions(tenant_id=tenant_id, engine=ENGINE, engine_agent_ref=ref)
    assert verdict == "probe_failed"


async def test_a_lost_secret_is_replaced_on_every_action(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    await _ensure(tenant_id, ref)
    old = await _held_secret(tenant_id, ref)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE engine_agent_routes SET action_secret_ciphertext = NULL, "
                "action_secret_nonce = NULL, action_secret_dek_wrapped = NULL, "
                "action_secret_dek_nonce = NULL, action_secret_kek_version = NULL "
                "WHERE engine_agent_ref = :ref"
            ),
            {"ref": ref},
        )
    result = await _ensure(tenant_id, ref)
    new = await _held_secret(tenant_id, ref)
    assert result.rekeyed and new and new != old
    assert all(
        v == {SECRET_HEADER: new} for k, v in vendor.sealed.items() if k in vendor.actions[ref]
    )
    assert len(vendor.actions[ref]) == 3


async def test_the_drift_sweep_reports_a_rekey_as_repaired(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    await _ensure(tenant_id, ref)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE engine_agent_routes SET action_secret_ciphertext = NULL, "
                "action_secret_nonce = NULL, action_secret_dek_wrapped = NULL, "
                "action_secret_dek_nonce = NULL, action_secret_kek_version = NULL "
                "WHERE engine_agent_ref = :ref"
            ),
            {"ref": ref},
        )
    verdict = await check_agent_actions(tenant_id=tenant_id, engine=ENGINE, engine_agent_ref=ref)
    assert verdict == "repaired"


async def test_publish_refuses_without_a_public_actions_address(
    vendor: FakeThinnest, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, _agent, ref = await _route()
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", None)
    with pytest.raises(ProblemError) as caught:
        await _ensure(tenant_id, ref)
    assert caught.value.code == "engine_actions_url_not_public"
    assert vendor.requests == []


async def test_other_engines_are_untouched(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    async with tenant_session(tenant_id) as session:
        result = await ensure_agent_actions(session, engine="fake", engine_agent_ref=ref)
    assert result.outcome == "not_applicable"
    assert await retire_agent_actions(engine="fake", engine_agent_ref=ref) == 0
    assert (
        await check_agent_actions(tenant_id=tenant_id, engine="fake", engine_agent_ref=ref) is None
    )
    assert vendor.requests == []


async def test_unpublish_removes_ours_and_leaves_a_console_action(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    await _ensure(tenant_id, ref)
    vendor.actions[ref]["act_theirs"] = {
        "id": "act_theirs",
        "agent": ref,
        "name": "get_order",
        "description": "theirs",
        "method": "GET",
        "url": "https://x.example/o",
        "parameters": [],
        "bodyTemplate": None,
        "headerNames": [],
        "enabled": True,
    }
    assert await retire_agent_actions(engine=ENGINE, engine_agent_ref=ref) == 3
    assert list(vendor.actions[ref]) == ["act_theirs"]


async def test_a_publish_removes_ours_under_a_retired_name(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref = await _route()
    vendor.actions.setdefault(ref, {})["act_old"] = {
        "id": "act_old",
        "agent": ref,
        "name": "schedule_call_back",
        "description": "the earlier name",
        "method": "POST",
        "url": "https://api.calevate.tech/v1/worker/engine-actions/thinnest/callback",
        "parameters": [],
        "bodyTemplate": None,
        "headerNames": [],
        "enabled": True,
    }
    await _ensure(tenant_id, ref)
    names = {a["name"] for a in vendor.actions[ref].values()}
    assert "schedule_call_back" not in names
    assert "arrange_return_call" in names


# --- the endpoint: authentication ------------------------------------------------


async def test_unknown_agent_wrong_secret_and_no_header_are_one_401(vendor: FakeThinnest) -> None:
    _t, _a, ref, secret = await _published(vendor)
    answers = [
        await _post("opt-out", ref, "not-the-secret", {}),
        await _post("opt-out", ref, None, {}),
        await _post("opt-out", f"ag_{uuid.uuid4()}", secret, {}),
        await _post("opt-out", ref, secret, {}, engine="bolna"),
    ]
    assert {r.status_code for r in answers} == {401}
    assert {r.text for r in answers} == {answers[0].text}
    # Refused before parsing: the vendor was never asked about a call.
    assert not any(p.startswith("/calls") for _m, p, _b in vendor.requests)


async def test_one_agents_secret_cannot_act_for_another_tenants_agent(
    vendor: FakeThinnest,
) -> None:
    _ta, _aa, _ref_a, secret_a = await _published(vendor)
    _tb, _ab, ref_b, _secret_b = await _published(vendor)
    answer = await _post("handoff", ref_b, secret_a, {})
    assert answer.status_code == 401


async def test_an_inactive_route_is_refused(vendor: FakeThinnest) -> None:
    tenant_id, _agent, ref, secret = await _published(vendor)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE engine_agent_routes SET active = false WHERE engine_agent_ref = :r"),
            {"r": ref},
        )
    assert (await _post("handoff", ref, secret, {})).status_code == 401


async def test_a_call_on_the_engine_being_left_keeps_its_tools(
    vendor: FakeThinnest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An operator switches engines while a call is running, and the agent's route is retired:
    the caller still gets off the list. Once the call has ended the same request does nothing."""
    tenant_id, _agent, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511155")
    vendor.live.append(row)
    monkeypatch.setattr(get_settings(), "engine", "fake")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE engine_agent_routes SET active = false WHERE engine_agent_ref = :r"),
            {"r": ref},
        )
    answer = await _post("opt-out", ref, secret, {"reason": "stop"}, call_id=call_id)
    assert answer.json()["status"] == "recorded"
    vendor.live.clear()
    other, _row = _live(ref, phone="919876511156")
    late = await _post("opt-out", ref, secret, {"reason": "stop"}, call_id=other)
    assert late.json()["status"] == "caller_not_matched"


# --- the endpoint: identifying the call --------------------------------------------


async def test_opt_out_suppresses_the_vendor_reported_number_once_on_replay(
    vendor: FakeThinnest,
) -> None:
    tenant_id, agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511101")
    vendor.live.append(row)
    body = {"reason": "stop calling", "language": "{{language}}"}
    first = await _post("opt-out", ref, secret, body, call_id=call_id)
    second = await _post("opt-out", ref, secret, body, call_id=call_id)
    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == second.json()["status"] == "recorded"
    assert set(first.json()) == {"status", "say"}
    # The call was read by its id, never found by a number.
    assert ("GET", f"/calls/{call_id}", None) in vendor.requests
    async with tenant_session(tenant_id) as session:
        dnc = (
            await session.execute(
                text("SELECT count(*) FROM dnc_list WHERE phone_e164 = '+919876511101'")
            )
        ).scalar_one()
        calls = (
            await session.execute(
                text(
                    "SELECT agent_id, direction, from_e164, status FROM calls "
                    "WHERE engine_call_id = :e"
                ),
                {"e": call_id},
            )
        ).all()
    assert dnc == 1
    assert calls == [(agent_id, "inbound", "+919876511101", "in_progress")]


async def test_no_call_an_unknown_call_and_a_contradicting_body_get_the_same_answer(
    vendor: FakeThinnest,
) -> None:
    tenant_id, _agent, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511103")
    vendor.live.append(row)
    no_header = await _post("opt-out", ref, secret, {})
    unknown = await _post("opt-out", ref, secret, {}, call_id=f"in_{uuid.uuid4()}")
    # A body naming another call than the header is not trusted either way.
    headers = {SECRET_HEADER: secret, CALL_ID_HEADER: call_id, "Content-Type": "application/json"}
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        contradicting = await raw.post(
            f"/v1/worker/engine-actions/{ENGINE}/opt-out?agent={ref}",
            content=json.dumps({CALL_ID_FIELD: "in_other"}),
            headers=headers,
        )
    for answer in (no_header, unknown, contradicting):
        assert answer.status_code == 200
        assert answer.json() == {"status": "caller_not_matched", "say": NOT_MATCHED_SAY}
    async with tenant_session(tenant_id) as session:
        dnc = (
            await session.execute(
                text("SELECT count(*) FROM dnc_list WHERE phone_e164 = '+919876511103'")
            )
        ).scalar_one()
    assert dnc == 0


async def test_a_test_chat_opt_out_answers_as_recorded_and_writes_nothing(
    vendor: FakeThinnest,
) -> None:
    """D-724. A test chat names no call. While the owner is testing the agent, its opt-out
    tells the agent what a recorded one does, so the test shows what a real caller hears;
    nothing is written. A request that names a call still takes the real path.

    FAILS IF: a test chat's opt-out makes the agent apologise (the founder's defect), writes
    a do-not-call row, or the window weakens the real opt-out."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    before_window = await _post("opt-out", ref, secret, {})
    assert before_window.json()["status"] == "caller_not_matched"

    await open_window(agent_id)
    in_test = await _post("opt-out", ref, secret, {})
    assert in_test.status_code == 200
    assert in_test.json() == {"status": TEST_CHAT_OPT_OUT_STATUS, "say": OPTOUT_DONE_SAY}
    # Only the opt-out: a call-back still needs a call.
    callback = await _post("callback", ref, secret, {"callback_date": "2026-10-12"})
    assert callback.json()["status"] == "caller_not_matched"

    call_id, row = _live(ref, phone="919876511109")
    vendor.live.append(row)
    real = await _post("opt-out", ref, secret, {}, call_id=call_id)
    assert real.json()["status"] == "recorded"
    async with tenant_session(tenant_id) as session:
        # Scoped to this tenant: RLS also shows the platform-wide rows other suites wrote.
        rows = (
            (
                await session.execute(
                    text("SELECT phone_e164 FROM dnc_list WHERE tenant_id = :t"),
                    {"t": tenant_id},
                )
            )
            .scalars()
            .all()
        )
    assert rows == ["+919876511109"]


async def _post_test_chat(
    tool: str, ref: str, secret: str, body: dict[str, Any], *, call_id: str | None = None
) -> httpx.Response:
    """An action request as ThinnestAI's test chat makes it: `X-Test-Chat: true`, and (as
    the vendor states) no `X-Call-Id`; `call_id` adds one, which the marker overrides except
    on an opt-out."""
    headers = {SECRET_HEADER: secret, TEST_CHAT_HEADER: "true"}
    if call_id is not None:
        headers[CALL_ID_HEADER] = call_id
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        return await raw.post(
            f"/v1/worker/engine-actions/{ENGINE}/{tool}?agent={ref}",
            content=json.dumps(body),
            headers={**headers, "Content-Type": "application/json"},
        )


async def _writes(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> tuple[int, int, int, int]:
    async with tenant_session(tenant_id) as session:
        counts = (
            await session.execute(
                text(
                    "SELECT (SELECT count(*) FROM dnc_list WHERE tenant_id = :t), "
                    "(SELECT count(*) FROM scheduled_callbacks WHERE agent_id = :a), "
                    "(SELECT count(*) FROM handoff_attempts WHERE agent_id = :a), "
                    "(SELECT count(*) FROM calls WHERE agent_id = :a)"
                ),
                {"a": agent_id, "t": tenant_id},
            )
        ).one()
    return (int(counts[0]), int(counts[1]), int(counts[2]), int(counts[3]))


@pytest.mark.parametrize(
    ("tool", "body", "status"),
    [
        ("opt-out", {"reason": "stop calling"}, TEST_CHAT_OPT_OUT_STATUS),
        ("callback-cancel", {}, "cancelled_in_test"),
        ("handoff", {"reason": "wants a person"}, "handover_in_test"),
    ],
)
async def test_a_marked_test_chat_answers_success_and_writes_nothing(
    vendor: FakeThinnest, tool: str, body: dict[str, Any], status: str
) -> None:
    """F6 (12 Oct 2026). ThinnestAI's test chat marks every action request `X-Test-Chat:
    true` and sends no call id. Each platform tool answers as it does on success, says it was
    a test, and writes nothing; the vendor is not asked about a call.

    FAILS IF: a test chat writes a do-not-call row, a call-back, a hand-over or a call row,
    answers "not matched", or reads a call from the vendor."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    before = await _writes(tenant_id, agent_id)
    asked = len(vendor.requests)
    answer = await _post_test_chat(tool, ref, secret, body)
    assert answer.status_code == 200
    expected_status, expected_say = TEST_CHAT_ANSWERS[tool]
    assert answer.json() == {"status": status, "say": expected_say}
    assert expected_status == status
    assert await _writes(tenant_id, agent_id) == before
    assert not any(p.startswith("/calls") for _m, p, _b in vendor.requests[asked:])
    if tool == "opt-out":
        return
    # Even with a live call named, the marker wins: a test writes nothing.
    call_id, row = _live(ref, phone="919876511120")
    vendor.live.append(row)
    named = await _post_test_chat(tool, ref, secret, body, call_id=call_id)
    assert named.json()["status"] == status
    assert await _writes(tenant_id, agent_id) == before
    assert not any(p.startswith("/calls") for _m, p, _b in vendor.requests[asked:])


async def test_a_test_chat_call_back_answers_as_the_real_tool_would_and_writes_nothing(
    vendor: FakeThinnest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test chat's call-back goes through the real tool's read-back and refusals: an
    unconfirmed time is read back, a confirmed one is `booked_in_test` with the time, and a
    free-trial account is refused exactly as on a call.

    FAILS IF: a test chat answers "booked" before the time was read back and confirmed, or
    tells a trial account's agent it is booked, or writes a call-back."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    before = await _writes(tenant_id, agent_id)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    ask = {"callback_date": day, "callback_time": "11:00"}

    unconfirmed = (await _post_test_chat("callback", ref, secret, ask)).json()
    assert unconfirmed["status"] == "needs_confirmation"
    assert unconfirmed["booked_for"] and unconfirmed["booked_for"] in unconfirmed["say"]

    confirmed = (await _post_test_chat("callback", ref, secret, {**ask, "confirmed": "yes"})).json()
    assert confirmed == {
        "status": TEST_CHAT_CALLBACK_STATUS,
        "say": (
            "It is booked. Never say the day or time again. If the call goes on, go on; if it "
            "is done, thank them and say goodbye once, in one short sentence, and say nothing "
            "after."
        ),
        "booked_for": unconfirmed["booked_for"],
    }

    async def _on_trial(*_a: Any, **_k: Any) -> object:
        return object()

    monkeypatch.setattr(in_call_tools, "restricting_trial", _on_trial)
    trial = (await _post_test_chat("callback", ref, secret, {**ask, "confirmed": "yes"})).json()
    assert trial == {"status": "not_booked", "say": TRIAL_CALLBACK_SAY}
    assert await _writes(tenant_id, agent_id) == before


async def test_a_marked_opt_out_that_names_a_live_call_is_recorded(vendor: FakeThinnest) -> None:
    """A caller's do-not-call request is never dropped on the strength of the test marker: an
    opt-out that names a live call of this agent is written like any other.

    FAILS IF: a request carrying `X-Test-Chat: true` and a real call id loses the opt-out."""
    tenant_id, _agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511121")
    vendor.live.append(row)
    answer = await _post_test_chat("opt-out", ref, secret, {"reason": "stop"}, call_id=call_id)
    assert answer.status_code == 200
    assert answer.json()["status"] == "recorded"
    async with tenant_session(tenant_id) as session:
        rows = (
            (
                await session.execute(
                    text("SELECT phone_e164 FROM dnc_list WHERE tenant_id = :t"), {"t": tenant_id}
                )
            )
            .scalars()
            .all()
        )
    assert rows == ["+919876511121"]


async def test_a_test_marker_other_than_true_is_not_a_test_chat(vendor: FakeThinnest) -> None:
    """Only the value "true" marks a test; anything else takes the ordinary path, and with
    no call named that is today's refusal, unchanged."""
    _t, _a, ref, secret = await _published(vendor)
    for value in ("false", "", "1"):
        transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
            answer = await raw.post(
                f"/v1/worker/engine-actions/{ENGINE}/callback?agent={ref}",
                content=json.dumps({"callback_date": "2026-10-13"}),
                headers={
                    SECRET_HEADER: secret,
                    TEST_CHAT_HEADER: value,
                    "Content-Type": "application/json",
                },
            )
        assert answer.json() == {"status": "caller_not_matched", "say": NOT_MATCHED_SAY}


async def test_without_a_marker_or_a_call_every_tool_keeps_todays_refusal(
    vendor: FakeThinnest,
) -> None:
    """No `X-Test-Chat` and no `X-Call-Id`: opt-out, call-back and cancel are answered as not
    matched (no test window open), exactly as before F6, and nothing is written."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    before = await _writes(tenant_id, agent_id)
    for tool in ("opt-out", "callback", "callback-cancel"):
        answer = await _post(tool, ref, secret, {})
        assert answer.json() == {"status": "caller_not_matched", "say": NOT_MATCHED_SAY}
    assert await _writes(tenant_id, agent_id) == before
    assert is_test_chat("TRUE") and is_test_chat(" true ") and not is_test_chat(None)


async def test_a_call_that_has_ended_is_not_acted_on(vendor: FakeThinnest) -> None:
    _t, _a, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511104")
    vendor.live.append({**row, "status": "completed"})
    answer = await _post("callback-cancel", ref, secret, {}, call_id=call_id)
    assert answer.json()["status"] == "caller_not_matched"


async def test_another_agents_call_is_not_reachable(vendor: FakeThinnest) -> None:
    _ta, _aa, ref_a, secret_a = await _published(vendor)
    _tb, _ab, ref_b, _sb = await _published(vendor)
    call_id, row = _live(ref_b, phone="919876511105")
    vendor.live.append(row)
    answer = await _post("opt-out", ref_a, secret_a, {}, call_id=call_id)
    assert answer.json()["status"] == "caller_not_matched"


async def test_a_vendor_outage_is_an_honest_unavailable(vendor: FakeThinnest) -> None:
    _t, _a, ref, secret = await _published(vendor)
    vendor.calls_fail = True
    answer = await _post("opt-out", ref, secret, {}, call_id=f"in_{uuid.uuid4()}")
    assert answer.status_code == 200
    assert answer.json() == {"status": "unavailable", "say": UNAVAILABLE_SAY}


async def test_a_slow_live_call_read_answers_unavailable_inside_the_platforms_wait(
    vendor: FakeThinnest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The platform gives an action ten seconds; a vendor read that hangs must not spend
    them all. The agent is told plainly nothing was done, and nothing is written."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511199")
    vendor.live.append(row)

    async def slow(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/calls/{call_id}"):
            await asyncio.sleep(5)
        return vendor.handler(request)

    set_thinnest_actions(
        ThinnestActions(
            api_key="ta_live_test",
            client=httpx.AsyncClient(
                transport=httpx.MockTransport(slow),
                base_url="https://app.thinnest.ai/api/v1",
                headers={"Authorization": "Bearer ta_live_test"},
            ),
        )
    )
    monkeypatch.setattr(action_route, "LIVE_CALL_BUDGET_S", 0.2)
    started = time.perf_counter()
    answer = await _post("opt-out", ref, secret, {}, call_id=call_id)
    assert time.perf_counter() - started < 2
    assert answer.json() == {"status": "unavailable", "say": UNAVAILABLE_SAY}
    assert await _writes(tenant_id, agent_id) == (0, 0, 0, 0)


# --- the endpoint: the tools ---------------------------------------------------------


async def test_a_callback_on_an_outbound_call_confirms_then_books_our_dialled_number(
    vendor: FakeThinnest,
) -> None:
    tenant_id, agent_id, ref, secret = await _published(vendor)
    ours = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                "to_e164, status, created_at, updated_at) VALUES (:id, :tid, :aid, :local, "
                "'outbound', '+919876511107', 'in_progress', now(), now())"
            ),
            {"id": ours, "tid": tenant_id, "aid": agent_id, "local": f"local-{ours}"},
        )
    vendor_call, row = _live(ref, phone="919876511107", direction="outbound", reference=str(ours))
    vendor.live.append(row)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    ask = {"callback_date": day, "callback_time": "11:00"}
    first = await _post("callback", ref, secret, {**ask, "confirmed": "no"}, call_id=vendor_call)
    assert first.json()["status"] == "needs_confirmation" and first.json()["booked_for"]
    second = await _post(
        "callback", ref, secret, {**ask, "confirmed": "yes", "note": "price"}, call_id=vendor_call
    )
    assert second.json()["status"] == "booked"
    async with tenant_session(tenant_id) as session:
        booked = (
            await session.execute(
                text(
                    "SELECT phone_e164, source_call_id, source_execution_id "
                    "FROM scheduled_callbacks WHERE agent_id = :a"
                ),
                {"a": agent_id},
            )
        ).all()
    assert booked == [("+919876511107", ours, vendor_call)]


async def test_a_callback_the_backup_model_asks_for_again_is_booked_once(
    vendor: FakeThinnest,
) -> None:
    """ThinnestAI re-runs a failed turn on its backup model, which can call the same action
    again (email of 11 Oct 2026): the repeat answers as the first did and books nothing."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    vendor_call, row = _live(ref, phone="919876511109")
    vendor.live.append(row)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    ask = {"callback_date": day, "callback_time": "11:00", "confirmed": "yes"}
    first = await _post("callback", ref, secret, {**ask, "note": "price"}, call_id=vendor_call)
    again = await _post(
        "callback", ref, secret, {**ask, "note": "the price list"}, call_id=vendor_call
    )
    assert first.json()["status"] == "booked"
    assert again.json() == first.json()
    async with tenant_session(tenant_id) as session:
        booked = (
            await session.execute(
                text("SELECT count(*) FROM scheduled_callbacks WHERE agent_id = :a"),
                {"a": agent_id},
            )
        ).scalar_one()
    assert booked == 1


async def test_a_time_that_could_not_be_saved_promises_no_follow_up(
    vendor: FakeThinnest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the booking loses to what is already on file, nothing reaches a person, so the
    agent is told not to promise that anyone will confirm.

    FAILS IF: the answer tells the agent a person will follow up."""
    _t, _a, ref, secret = await _published(vendor)
    vendor_call, row = _live(ref, phone="919876511131")
    vendor.live.append(row)

    async def _lost(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(callbacks_service, "book", _lost)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    answer = await _post(
        "callback",
        ref,
        secret,
        {"callback_date": day, "callback_time": "11:00", "confirmed": "yes"},
        call_id=vendor_call,
    )
    assert answer.json() == {"status": "not_booked", "say": CALLBACK_NOT_BOOKABLE_SAY}
    assert "a person will" not in CALLBACK_NOT_BOOKABLE_SAY


async def test_cancel_with_nothing_booked_says_so(vendor: FakeThinnest) -> None:
    _t, _a, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511108")
    vendor.live.append(row)
    answer = await _post("callback-cancel", ref, secret, {}, call_id=call_id)
    assert answer.json()["status"] == "cancelled"


async def _callback_rows(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> list[tuple[str, str]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT status, to_char(requested_at AT TIME ZONE 'Asia/Kolkata', "
                    "'HH24:MI') FROM scheduled_callbacks WHERE agent_id = :a"
                ),
                {"a": agent_id},
            )
        ).all()
    return [(str(r[0]), str(r[1])) for r in rows]


async def _book(ref: str, secret: str, call_id: str, day: str, at: str) -> dict[str, Any]:
    ask = {"callback_date": day, "callback_time": at}
    await _post("callback", ref, secret, {**ask, "confirmed": "no"}, call_id=call_id)
    booked = await _post("callback", ref, secret, {**ask, "confirmed": "yes"}, call_id=call_id)
    return dict(booked.json())


async def test_a_time_changed_and_changed_back_on_one_call_is_booked_as_last_said(
    vendor: FakeThinnest,
) -> None:
    """Four, then five, then four again: the promise is four. FAILS IF: the third booking
    answers from the first one's kept answer and the row stays at five."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511141")
    vendor.live.append(row)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    assert (await _book(ref, secret, call_id, day, "16:00"))["status"] == "booked"
    assert (await _book(ref, secret, call_id, day, "17:00"))["status"] == "booked"
    assert (await _book(ref, secret, call_id, day, "16:00"))["status"] == "booked"
    assert await _callback_rows(tenant_id, agent_id) == [("scheduled", "16:00")]


async def test_a_cancel_after_a_later_booking_cancels_it(vendor: FakeThinnest) -> None:
    """No call-back yet, "don't ring me back"; then a booking; then "don't ring me back"
    again. FAILS IF: the second cancel answers from the first one's kept answer and the
    booking is still dialled."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511142")
    vendor.live.append(row)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    await _post("callback-cancel", ref, secret, {}, call_id=call_id)
    assert (await _book(ref, secret, call_id, day, "11:00"))["status"] == "booked"
    await _post("callback-cancel", ref, secret, {}, call_id=call_id)
    assert await _callback_rows(tenant_id, agent_id) == [("cancelled", "11:00")]


async def test_a_booking_after_the_callers_own_cancel_on_the_call_is_kept(
    vendor: FakeThinnest,
) -> None:
    """Booked, "actually, don't ring me back", then "no, call me at five": the later word
    wins. FAILS IF: the booking is refused as not saved because the row was cancelled."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511143")
    vendor.live.append(row)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    assert (await _book(ref, secret, call_id, day, "11:00"))["status"] == "booked"
    await _post("callback-cancel", ref, secret, {}, call_id=call_id)
    assert await _callback_rows(tenant_id, agent_id) == [("cancelled", "11:00")]
    assert (await _book(ref, secret, call_id, day, "17:00"))["status"] == "booked"
    assert await _callback_rows(tenant_id, agent_id) == [("scheduled", "17:00")]


async def test_a_clients_cancel_is_not_undone_by_a_late_booking(vendor: FakeThinnest) -> None:
    """Only the caller's own cancel re-opens a promise; a cancel for any other reason stays.
    FAILS IF: a booking re-opens a call-back the business called off."""
    tenant_id, agent_id, ref, secret = await _published(vendor)
    call_id, row = _live(ref, phone="919876511144")
    vendor.live.append(row)
    day = (datetime.now(UTC).astimezone(IST) + timedelta(days=2)).date().isoformat()
    assert (await _book(ref, secret, call_id, day, "11:00"))["status"] == "booked"
    async with tenant_session(tenant_id) as session:
        await callbacks_service.cancel_for_phones(
            session, phones=["+919876511144"], reason="Called off by the business."
        )
    assert (await _book(ref, secret, call_id, day, "17:00"))["status"] == "not_booked"
    assert await _callback_rows(tenant_id, agent_id) == [("cancelled", "11:00")]


async def test_handoff_tells_the_truth_without_asking_for_the_number(
    vendor: FakeThinnest,
) -> None:
    _t, _a, ref, secret = await _published(vendor)
    answer = await _post("handoff", ref, secret, {"reason": "wants a person"})
    assert answer.status_code == 200
    assert answer.json()["status"] == "not_available"
    assert not any(p.startswith("/calls") for _m, p, _b in vendor.requests)


async def test_an_unknown_tool_and_an_unreadable_body_are_refused_after_auth(
    vendor: FakeThinnest,
) -> None:
    _t, _a, ref, secret = await _published(vendor)
    assert (await _post("transfer", ref, secret, {})).status_code == 404
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        bad = await raw.post(
            f"/v1/worker/engine-actions/{ENGINE}/opt-out?agent={ref}",
            content=b"[1, 2]",
            headers={SECRET_HEADER: secret},
        )
    assert bad.status_code == 422


# --- the sweeps and the lifecycle -------------------------------------------------------


async def test_the_drift_sweep_alarms_on_repaired_and_unreachable_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from apps.api.agents.reconciliation import DriftCandidate
    from apps.workers import engine_reconciliation as sweep

    async def _drift(**_kw: Any) -> Any:
        return SimpleNamespace(
            state="applied",
            truthful_answer_applied=True,
            own_voice_key_applied=True,
            own_voice_key_expected=None,
        )

    async def _record(*_a: Any, **_kw: Any) -> bool:
        return True

    async def _inbound(*_a: Any, **_kw: Any) -> str:
        return "unchanged"

    raised: list[str] = []
    monkeypatch.setattr(sweep, "engine_drift_for", _drift)
    monkeypatch.setattr(sweep, "record_drift", _record)
    monkeypatch.setattr(sweep, "reconcile_inbound_truthful_answer", _inbound)

    async def _no_settings(**_kw: Any) -> None:
        return None

    monkeypatch.setattr(sweep, "check_agent_settings", _no_settings)
    monkeypatch.setattr(sweep, "alert", lambda _stage, code, **_kw: raised.append(code))
    candidate = DriftCandidate(
        tenant_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        engine_agent_ref="ag_x",
        drift_checked_at=None,
    )
    for verdict, code in (
        ("repaired", "engine_actions_repaired"),
        ("probe_failed", "engine_actions_unreachable"),
        ("in_sync", None),
        (None, None),
    ):
        raised.clear()

        async def _check(_v: Any = verdict, **_kw: Any) -> Any:
            return _v

        monkeypatch.setattr(sweep, "check_agent_actions", _check)
        assert await sweep._reconcile_one(ENGINE, candidate) == "applied"
        assert raised == ([code] if code else [])


async def test_switching_an_agent_off_keeps_its_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-981: a switched-off agent with an engine agent is ready (D-838/D-876), and the live
    apply and the drift sweep keep a ready agent's actions, so switch-off keeps them too."""
    from apps.api.agents import lifecycle
    from apps.api.agents.models import is_published

    tenant_id, agent_id = await _seed_tenant(f"ag_{uuid.uuid4()}")
    retired: list[tuple[uuid.UUID, str | None]] = []

    async def _retire(*, agent_id: uuid.UUID, ref: str | None) -> int:
        retired.append((agent_id, ref))
        return 4

    monkeypatch.setattr(lifecycle, "retire_in_call_actions", _retire)
    async with tenant_session(tenant_id) as session:
        result = await lifecycle.deactivate_agent(session, tenant_id=tenant_id, agent_id=agent_id)
        status, ref = (
            await session.execute(
                text("SELECT status, engine_agent_ref FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).one()
    assert result.changed and status == "paused"
    assert retired == []
    assert ref is not None, "switching off keeps the engine agent"
    assert is_published(status), "switched off, it reads as ready"


# --- live transfer (D-690) -------------------------------------------------------------


async def test_no_agent_holds_a_handover_action_of_ours(vendor: FakeThinnest) -> None:
    """Founder decision 9 (10 Oct 2026): with nobody on duty there is no hand-over tool at
    all, and with somebody on duty the platform's own `escalate_to_human` puts the caller
    through. One held from before is removed by the publish and by the drift sweep."""
    tenant_id, _agent, ref = await _route()
    handoff = ACTION_NAMES["handoff"]
    vendor.actions.setdefault(ref, {})["act_handoff"] = {
        "id": "act_handoff",
        "agent": ref,
        "name": handoff,
        "description": "the old record-only hand-over",
        "method": "POST",
        "url": "https://api.calevate.tech/v1/worker/engine-actions/thinnest/handoff",
        "parameters": [],
        "bodyTemplate": None,
        "headerNames": [],
        "enabled": True,
    }
    result = await _ensure(tenant_id, ref)
    names = {a["name"] for a in vendor.actions[ref].values()}
    assert handoff not in names and len(names) == 3 and result.removed == 1
    assert handoff not in {d.name for d in definitions(ENGINE, ref)}
    vendor.actions[ref]["act_handoff_again"] = {
        **vendor.actions[ref].get("act_handoff", {}),
        "id": "act_handoff_again",
        "agent": ref,
        "name": handoff,
        "description": "re-added in the console",
        "method": "POST",
        "url": "https://api.calevate.tech/v1/worker/engine-actions/thinnest/handoff",
        "parameters": [],
        "bodyTemplate": None,
        "headerNames": [],
        "enabled": True,
    }
    verdict = await check_agent_actions(tenant_id=tenant_id, engine=ENGINE, engine_agent_ref=ref)
    assert verdict == "repaired"
    assert handoff not in {a["name"] for a in vendor.actions[ref].values()}


async def test_the_drift_probe_identifies_no_call_and_writes_nothing(vendor: FakeThinnest) -> None:
    """The probe is the call-back cancel action: a vendor test sends no call id
    (agent/custom-api.md:111-114), so our endpoint finds no call and changes nothing."""
    _t, _a, ref, secret = await _published(vendor)
    tested = [p for m, p, _b in vendor.requests if p.endswith("/test")]
    assert tested == []
    await check_agent_actions(tenant_id=_t, engine=ENGINE, engine_agent_ref=ref)
    probe_id = next(
        i for i, a in vendor.actions[ref].items() if a["name"] == ACTION_NAMES["callback-cancel"]
    )
    assert any(p.endswith(f"/actions/{probe_id}/test") for _m, p, _b in vendor.requests)
    answer = await _post("callback-cancel", ref, secret, {})
    assert answer.json()["status"] == "caller_not_matched"
