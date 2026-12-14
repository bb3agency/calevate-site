"""Defects of the leads lane audit: a person rung, messaged or reported wrongly.

Run: uv run pytest -q tests/leads_lane_audit_2026_12_13_test.py
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from apps.api.actions import credentials as creds
from apps.api.actions import execution, oauth
from apps.api.actions import routes as action_routes
from apps.api.actions.execution import CallFacts, ExecutionResult
from apps.api.api_keys import service as api_keys
from apps.api.copilot.actions import ToolActor
from apps.api.copilot.coverage_actions import CONNECTION_DISCONNECT
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.crm import lead_message, swipe
from apps.api.crm.attention import failed_calls
from apps.api.crm.service import LINES_FULL_CAMPAIGN_WORDS, NOT_PLACED_WORDS, get_call
from apps.api.db.session import tenant_session
from apps.api.follow_ups import runner, service
from apps.api.ingest.service import without_nul
from apps.api.integrations import events
from apps.api.public_api import routes as public_routes
from apps.api.public_api.deps import calls_placed_today
from sqlalchemy import text
from starlette.requests import Request
from tests.actions_db_test import _tenant
from tests.client_actions_unit_test import _tool, public_dns  # noqa: F401 - fixture
from tests.follow_ups_runs_test import (
    _call,
    _daytime,  # noqa: F401 - autouse clock
    _lead,
    _published_raw,
    _run,
    _start,
)
from tests.follow_ups_support import publish
from tests.lead_dial_routes_test import _client, _dialable_tenant, _finished_call, _outbound_calls
from tests.lead_dial_routes_test import _lead as _button_lead
from tests.lead_ingest_test import SECRET, _tenant_with_ingest
from tests.public_api_test import _keyed, _number


async def _not_placed(tenant_id: uuid.UUID, call_id: uuid.UUID, reason: str) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET status = 'failed', not_placed_reason = :r WHERE id = :c"),
            {"c": call_id, "r": reason},
        )


# --- follow-ups -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reason", "at_most"),
    [("lines_full", runner.LINES_FULL_RETRY), ("dial_lost", runner.NOT_RUNG_RETRY)],
)
async def test_a_follow_up_call_nobody_was_rung_for_does_not_read_as_not_reached(
    reason: str, at_most: timedelta
) -> None:
    """A dial dropped for busy lines, or lost before it left, moved the lead on to "we tried
    to reach you" without anybody being rung."""
    tenant_id, agent_id, *_ = await _dialable_tenant()
    follow_up_id = await publish(
        tenant_id, steps=[{"id": "s1", "kind": "call", "agent_id": str(agent_id)}]
    )
    lead_id, phone = await _lead(tenant_id, agent_id)
    run_id = await _start(tenant_id, follow_up_id, lead_id)
    call_id = await _call(
        tenant_id, agent_id, lead_id=lead_id, phone=phone, status="failed", direction="outbound"
    )
    await _not_placed(tenant_id, call_id, reason)
    async with tenant_session(tenant_id) as session:
        await runner.wait_on_call(session, run_id, call_id=call_id)
        assert await runner.on_call_ended(session, call_id=call_id) == []
    run = await _run(tenant_id, follow_up_id)
    assert (run["status"], run["step_id"], run["attempt"]) == ("waiting", "s1", 0)
    assert timedelta() < run["wake_at"] - datetime.now(UTC) <= at_most


async def test_a_follow_up_action_is_about_the_lead_and_carries_what_the_call_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A forwarded call shows the business's own number: the action messaged the business.
    And an action that collects a captured detail was sent without it."""
    seen: list[dict[str, Any]] = []

    async def _execute(session: Any, **kwargs: Any) -> ExecutionResult:
        seen.append(kwargs)
        return ExecutionResult(ok=True, payload={}, status="ok")

    async def _get_tool(session: Any, *, tool_id: uuid.UUID) -> Any:
        return _tool(enabled=True)

    monkeypatch.setattr("apps.api.actions.execution.execute_action", _execute)
    monkeypatch.setattr("apps.api.actions.service.get_tool", _get_tool)
    tenant_id, agent_id, *_ = await _dialable_tenant()
    follow_up_id = await _published_raw(
        tenant_id, [{"id": "s1", "kind": "action", "action_id": str(uuid.uuid4())}]
    )
    lead_id, phone = await _lead(tenant_id, agent_id)
    run_id = await _start(tenant_id, follow_up_id, lead_id)
    call_id = await _call(tenant_id, agent_id, lead_id=lead_id, phone="+914000000001")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET caller_id_hidden = true WHERE id = :c"), {"c": call_id}
        )
        await session.execute(
            text(
                "INSERT INTO call_extractions (id, tenant_id, call_id, schema_version, data, "
                "created_at, updated_at) VALUES (:i, :t, :c, 1, CAST(:d AS jsonb), now(), now())"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "c": call_id,
                "d": json.dumps({"city": "Guntur", "tags": ["a"], "budget": None}),
            },
        )
        await session.execute(
            text("UPDATE follow_up_runs SET last_call_id = :c WHERE id = :r"),
            {"c": call_id, "r": run_id},
        )
    await runner.drive(tenant_id, run_id)
    (sent,) = seen
    assert sent["call"].caller_e164 == phone
    assert sent["received"] == {"city": "Guntur"}


async def test_two_starts_at_once_share_an_hourly_cap() -> None:
    tenant_id, agent_id, *_ = await _dialable_tenant()
    follow_up_id = await publish(
        tenant_id,
        steps=[{"id": "s1", "kind": "wait", "minutes": 5}],
        settings={"starts_per_hour": 1},
    )
    leads = [(await _lead(tenant_id, agent_id))[0] for _ in range(2)]
    barrier = asyncio.Barrier(2)

    async def _one(lead_id: uuid.UUID) -> None:
        async with tenant_session(tenant_id) as session:
            await session.execute(text("SELECT 1"))
            await barrier.wait()
            await service.start_leads(
                session, follow_up_id, tenant_id=tenant_id, lead_ids=[lead_id]
            )

    await asyncio.gather(*(_one(lead) for lead in leads))
    async with tenant_session(tenant_id) as session:
        later = (
            await session.execute(
                text(
                    "SELECT count(*) FROM follow_up_runs "
                    "WHERE wake_at > now() + interval '50 minutes'"
                )
            )
        ).scalar_one()
    assert later == 1


# --- what the CRM and the owner are told -------------------------------------------------


async def test_a_dial_never_placed_is_not_reported_as_not_connected() -> None:
    tenant_id, agent_id, *_ = await _dialable_tenant()
    _lead_id, phone = await _lead(tenant_id, agent_id)
    call_id = await _call(
        tenant_id, agent_id, lead_id=None, phone=phone, status="failed", direction="outbound"
    )
    await _not_placed(tenant_id, call_id, "lines_full")
    async with tenant_session(tenant_id) as session:
        await events.emit_call_ended_unreached(
            session, tenant_id=tenant_id, call_id=call_id, lead_id=None
        )
        told = (
            await session.execute(
                text("SELECT count(*) FROM integration_events WHERE call_id = :c"), {"c": call_id}
            )
        ).scalar_one()
    assert told == 0


async def test_only_a_campaigns_call_says_the_campaign_tries_again() -> None:
    """A call a person placed by hand is not retried: it says so, and it needs their attention."""
    tenant_id, agent_id, *_ = await _dialable_tenant()
    lead_id, phone = await _lead(tenant_id, agent_id)
    call_id = await _call(
        tenant_id, agent_id, lead_id=lead_id, phone=phone, status="failed", direction="outbound"
    )
    await _not_placed(tenant_id, call_id, "lines_full")
    async with tenant_session(tenant_id) as session:
        by_hand = await get_call(session, call_id)
        assert by_hand.not_placed_reason == NOT_PLACED_WORDS["lines_full"]
        assert (await failed_calls(session)).total == 0
        await session.execute(
            text("UPDATE calls SET placed_by_person = true WHERE id = :c"), {"c": call_id}
        )
        assert (await failed_calls(session)).total == 1
        campaign_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status) "
                "VALUES (:id, :t, :a, 'Check-ups', 'service', 'draft')"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id},
        )
        await session.execute(
            text("UPDATE calls SET campaign_id = :g WHERE id = :c"),
            {"c": call_id, "g": campaign_id},
        )
        words = (await get_call(session, call_id)).not_placed_reason
    assert words is not None and words.endswith(LINES_FULL_CAMPAIGN_WORDS)


async def test_call_back_now_rings_again_after_one_that_was_never_placed() -> None:
    """The button answered "queued" from the record of the dial the carrier had dropped, so the
    customer could not be rung from it for a day."""
    tenant_id, agent_id, _slug, headers = await _dialable_tenant()
    lead_id, phone = await _button_lead(tenant_id, agent_id)
    parent = await _finished_call(tenant_id, agent_id, lead_id, phone)
    async with _client() as http:
        first = await http.post(f"/v1/calls/{parent}/callback", headers=headers)
        assert first.json()["status"] == "queued", first.text
        await _not_placed(tenant_id, uuid.UUID(first.json()["call_id"]), "lines_full")
        second = await http.post(f"/v1/calls/{parent}/callback", headers=headers)
        third = await http.post(f"/v1/calls/{parent}/callback", headers=headers)
    assert second.json()["status"] == "queued", second.text
    assert second.json()["call_id"] != first.json()["call_id"]
    assert third.json()["call_id"] == second.json()["call_id"]
    assert len(await _outbound_calls(tenant_id)) == 3  # the parent, the dropped one, this one


# --- WhatsApp -----------------------------------------------------------------------------


async def test_a_whatsapp_send_that_died_midway_is_never_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, *_ = await _dialable_tenant()
    lead_id, _phone = await _lead(tenant_id, agent_id)
    sends: list[int] = []

    async def _dies(session: Any, **kwargs: Any) -> Any:
        sends.append(1)
        raise asyncio.CancelledError

    monkeypatch.setattr(swipe, "send_whatsapp_follow_up", _dies)

    async def _press() -> None:
        async with tenant_session(tenant_id) as session:
            await lead_message.send_lead_whatsapp(
                session,
                principal=Principal(
                    realm="client", user_id=None, tenant_id=tenant_id, role="owner"
                ),
                lead_id=lead_id,
                payload=swipe.WhatsAppSendIn(template_id=uuid.UUID(int=7)),
                idempotency_key="one-press",
            )

    with pytest.raises(asyncio.CancelledError):
        await _press()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE idempotency_records SET updated_at = now() - interval '1 day' "
                "WHERE idempotency_key = 'one-press'"
            )
        )
    with pytest.raises(ProblemError) as refused:
        await _press()
    assert refused.value.code == "idempotent_request_in_doubt"
    assert len(sends) == 1


# --- actions and connections ----------------------------------------------------------------


async def test_an_address_with_its_own_query_keeps_it(public_dns: None) -> None:  # noqa: F811
    asked: list[httpx.URL] = []

    def _answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url)
        return httpx.Response(200, json={"ok": True})

    params = [{"name": "order", "source": "ai", "type": "string", "description": "the order"}]
    url = "https://api.example.com/find?store=12"
    custom = _tool(
        params=params,
        config={"method": "GET", "url": url, "query": [{"key": "o", "param": "order"}]},
    )
    plain = _tool(params=params, config={"method": "GET", "url": url})
    lookup = _tool(kind="caller_lookup", provider="api", config={"url": url})
    async with httpx.AsyncClient(transport=httpx.MockTransport(_answer)) as http:
        for tool in (custom, plain, lookup):
            result = await execution.execute_action(
                None,  # type: ignore[arg-type]
                tool=tool,
                received={"order": "A 1"},
                source="test",
                client=http,
                audit=False,
                call=CallFacts(None, "+919876500011", "inbound") if tool is lookup else None,
            )
            assert result.ok, result
    assert [dict(u.params) for u in asked] == [
        {"store": "12", "o": "A 1"},
        {"store": "12"},
        {"store": "12", "phone": "+919876500011"},
    ]


@pytest.mark.parametrize("door", ["the Integrations screen", "Pip"])
async def test_disconnecting_one_google_connection_leaves_the_other_working(
    monkeypatch: pytest.MonkeyPatch, door: str
) -> None:
    """Google revokes the person's whole grant, so the calendar's revocation would also stop
    the rows going to their sheet. The last Google connection is revoked."""
    revoked: list[str] = []

    def _revoke(kind: str, **_kw: object) -> None:
        revoked.append(kind)

    monkeypatch.setattr(oauth, "revoke_request", _revoke)
    tenant_id = await _tenant("google-two")
    kinds: tuple[oauth.OAuthKind, ...] = ("google_calendar", "google_sheets")
    async with tenant_session(tenant_id) as session:
        ids = [
            (
                await creds.create_credential(
                    session, tenant_id=tenant_id, kind=kind, label=kind, secret=f"refresh-{kind}"
                )
            ).id
            for kind in kinds
        ]
    principal = Principal(realm="client", user_id=uuid.uuid4(), tenant_id=tenant_id, role="owner")
    request = Request(
        {"type": "http", "method": "DELETE", "path": "/", "headers": [], "client": None}
    )
    for credential_id in ids:
        async with tenant_session(tenant_id) as session:
            if door == "Pip":
                actor = ToolActor(tenant_id, uuid.uuid4(), "owner", False)
                args = {"connection_id": str(credential_id)}
                await CONNECTION_DISCONNECT.execute(session, actor, args)
            else:
                await action_routes.delete_credential(credential_id, session, request, principal)
    assert revoked == ["google_sheets"]


# --- the public API ---------------------------------------------------------------------------


async def test_two_keys_made_at_once_keep_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _agent, _headers, _key = await _keyed()
    monkeypatch.setattr(api_keys, "MAX_LIVE_KEYS", 2)
    async with tenant_session(tenant_id) as session:
        creator = (await session.execute(text("SELECT created_by FROM api_keys"))).scalar_one()
    barrier = asyncio.Barrier(2)

    async def _make(name: str) -> bool:
        try:
            async with tenant_session(tenant_id) as session:
                await session.execute(text("SELECT 1"))
                await barrier.wait()
                await api_keys.create_key(
                    session,
                    tenant_id=tenant_id,
                    created_by=creator,
                    creator_role="owner",
                    name=name,
                    scopes=["leads:read"],
                    agent_ids=None,
                    ip_cidrs=None,
                    rate_per_minute=None,
                    api_version="2026-12-01",
                )
        except ProblemError:
            return False
        return True

    assert sorted(await asyncio.gather(_make("left"), _make("right"))) == [False, True]


async def test_an_unconfirmed_call_stays_counted_and_a_refused_one_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "api_daily_calls_paid", 5)
    monkeypatch.setattr(get_settings(), "api_daily_calls_trial", 5)
    tenant_id, agent_id, _headers, key = await _keyed()
    codes = iter(["dial_unconfirmed", "agent_not_published"])

    async def _fails(session: Any, **kwargs: Any) -> Any:
        raise ProblemError.conflict(next(codes), "It did not work.")

    monkeypatch.setattr(public_routes, "place_one_call", _fails)
    async with _client() as http:
        for attempt in ("a", "b"):
            await http.post(
                "/api/v1/calls",
                json={"phone": _number(), "agent_id": str(agent_id), "reason": "Hi"},
                headers={**key, "Idempotency-Key": f"unsure-{attempt}"},
            )
            assert await calls_placed_today(tenant_id) == 1


async def test_a_lead_whose_call_is_unconfirmed_is_not_answered_as_nobody_rung(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tenant_id, _agent, _headers, key = await _keyed()

    async def _ingest(session: Any, **kwargs: Any) -> dict[str, Any]:
        return {"lead_id": uuid.uuid4(), "dispatched": None}

    async def _config(session: Any, source_id: uuid.UUID) -> Any:
        return type("Config", (), {"source": "website_form"})()

    monkeypatch.setattr(public_routes, "ingest_lead", _ingest)
    monkeypatch.setattr(public_routes, "load_config", _config)
    async with _client() as http:
        answer = await http.post(
            "/api/v1/leads",
            json={"source_id": str(uuid.uuid4()), "lead": {"phone": _number()}},
            headers={**key, "Idempotency-Key": "lead-unsure"},
        )
    assert answer.status_code == 202, answer.text
    assert answer.json()["blocked_rule"] == public_routes.CALL_UNCONFIRMED_RULE


# --- lead intake --------------------------------------------------------------------------------


async def test_a_nul_character_in_a_form_does_not_lose_the_lead() -> None:
    tenant_id, _agent, webhook_id = await _tenant_with_ingest()
    async with _client() as http:
        answer = await http.post(
            f"/hooks/v1/ingest/{webhook_id}",
            json={"phone_number": "9876512399", "full_name": "As\x00ha", "budget_lakhs": "4\x000"},
            headers={"X-Ingest-Secret": SECRET},
        )
    assert answer.status_code == 202, answer.text
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text("SELECT name, data->>'budget' FROM leads"))).one()
    assert tuple(row) == ("Asha", "40")
    assert without_nul({"a\x00": ["b\x00", {"c": 1}]}) == {"a": ["b", {"c": 1}]}
