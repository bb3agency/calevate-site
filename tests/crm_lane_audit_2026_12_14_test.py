"""People and connections, 14 Dec 2026: callers whose number was withheld, requests whose answer
was lost, our own LeadSquared write coming back, and numbers and dials reported as they were."""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.actions import credentials as creds
from apps.api.actions import execution, in_call, oauth, payment_links
from apps.api.actions import routes as action_routes
from apps.api.actions import service as actions_service
from apps.api.actions.execution import CallFacts, ExecutionResult, may_have_acted
from apps.api.actions.schema import PreparedRequest
from apps.api.actions.service import LoadedTool
from apps.api.analytics import service as analytics
from apps.api.compliance.dnc import add_numbers
from apps.api.compliance.optout import (
    DETECTED_POST_CALL,
    OptOutSignal,
    detect_opt_out,
    record_call_optout,
)
from apps.api.core.alerting import alert_scope
from apps.api.core.context import Principal
from apps.api.crm import service as crm
from apps.api.crm.lens import CallFilters
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.ingest import lead_policy
from apps.api.integrations import egress_guard
from apps.api.integrations import service as integrations_service
from apps.api.main import app
from apps.api.notifications import sources as bell
from apps.api.tenancy.caller_words import CallerWords
from apps.api.whatsapp import routes as whatsapp_routes
from apps.api.whatsapp import signup
from apps.workers import after_call_callbacks, client_actions, pipeline
from arq import Retry
from calevate_shared.engine import ExecutionSnapshot
from calevate_shared.events import TranscriptTurn
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests import after_call_actions_retry_test, bolna_in_call_test
from tests.api_security_test import _make_tenant
from tests.bolna_in_call_test import _on_the_line, _post, _published
from tests.engine_subjects.bolna import BolnaDouble
from tests.lead_source_portals_test import _leads, _leadsquared, _push, _tenant_with_source

pytestmark = [pytest.mark.rls]

vendor = bolna_in_call_test.vendor
wired = after_call_actions_retry_test.wired
_payload = after_call_actions_retry_test._payload


# --- a caller whose number was withheld ---------------------------------------------------


@pytest.mark.parametrize("shown", ["", "anonymous", "+266696687"])
async def test_a_withheld_caller_still_has_the_agents_tools(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch, shown: str
) -> None:
    """The call is known by its own id. Without a number an opt-out is put to a person and a
    call-back asks for one, and the business's own action still runs."""
    tenant_id, _agent, ref, secret = await _published(vendor)
    call = _on_the_line(vendor, ref, shown)

    with alert_scope() as raised:
        opted = await _post("opt-out", ref, secret, {"call_id": call, "reason": "stop"})
    assert opted.json()["status"] == "not_recorded"
    assert "in_call_optout_unattributable" in raised

    day = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    booked = await _post(
        "callback",
        ref,
        secret,
        {"call_id": call, "callback_date": day, "callback_time": "16:00", "confirmed": "yes"},
    )
    assert booked.json()["status"] == "not_booked"

    seen: list[CallFacts] = []

    async def _run(*, call: CallFacts, **_kw: Any) -> in_call.InCallAnswer:
        seen.append(call)
        return in_call.InCallAnswer("checked", "ok")

    monkeypatch.setattr("apps.api.worker.engine_actions.run_in_call_action", _run)
    answer = await _post("client/check_slots", ref, secret, {"call_id": call})
    assert answer.json()["status"] == "checked"
    assert seen[0].caller_e164 is None and seen[0].call_id is not None

    async with tenant_session(tenant_id) as session:
        stored, waiting = (
            await session.execute(
                text(
                    "SELECT (SELECT from_e164 FROM calls WHERE engine_call_id = :c), "
                    "(SELECT count(*) FROM scheduled_callbacks)"
                ),
                {"c": f"bolna:{call}"},
            )
        ).one()
    assert stored is None and waiting == 0


async def _finished_call(tenant_id: UUID, agent_id: UUID, shown: str | None) -> UUID:
    call_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, from_e164, "
                "status, started_at, created_at, updated_at) VALUES (:id, :t, :a, :e, 'inbound', "
                ":f, 'completed', now(), now(), now())"
            ),
            {"id": call_id, "t": tenant_id, "a": agent_id, "e": f"w_{call_id}", "f": shown},
        )
    return call_id


async def _tenant_and_agent() -> tuple[UUID, UUID]:
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
    return tenant_id, UUID(str(agent))


def _snapshot(call_id: UUID, shown: str | None, turns: list[TranscriptTurn]) -> ExecutionSnapshot:
    return ExecutionSnapshot(
        engine_call_id=f"w_{call_id}",
        direction="inbound",
        status="completed",
        raw_status="ended",
        terminal=True,
        billable_ready=True,
        from_e164=shown,
        transcript=turns,
    )


@pytest.mark.parametrize("shown", ["anonymous", "+266696687"])
async def test_an_opt_out_from_a_number_nobody_can_ring_does_not_lose_the_call(shown: str) -> None:
    """The refusal used to end the pipeline for good: no lead, no minutes, no CRM event."""
    tenant_id, agent_id = await _tenant_and_agent()
    call_id = await _finished_call(tenant_id, agent_id, shown)
    turns = [TranscriptTurn(call_id=str(call_id), idx=0, speaker="caller", text="Stop calling me.")]
    signal = detect_opt_out(turns)
    assert signal is not None
    with alert_scope() as raised:
        outcome = await pipeline._maybe_record_opt_out(
            tenant_id, call_id, _snapshot(call_id, shown, turns), signal
        )
    assert outcome == "unattributable" and "opt_out_unattributable" in raised
    async with tenant_session(tenant_id) as session:
        rings = await after_call_callbacks.number_to_ring(session, call_id, shown, {})
        nobody = await after_call_callbacks.number_to_ring(session, call_id, None, {})
        person = await after_call_callbacks.number_to_ring(session, call_id, "+91 98765 12345", {})
    assert (rings, nobody, person) == (None, None, "+919876512345")


async def test_withheld_callers_are_not_made_one_lead() -> None:
    tenant_id, agent_id = await _tenant_and_agent()
    for _ in range(2):
        call_id = await _finished_call(tenant_id, agent_id, None)
        filed = await pipeline._upsert_lead(
            tenant_id,
            agent_id,
            call_id,
            _snapshot(call_id, "anonymous", []),
            direction="inbound",
            data={"name": "Ravi"},
            schema_version=1,
        )
        assert filed is None


# --- a request whose answer was lost --------------------------------------------------------


def _tool(kind: str, **config: Any) -> LoadedTool:
    return LoadedTool(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        kind=kind,
        provider=None,
        name="do_it",
        description="Does the thing for the caller.",
        pre_call_message=None,
        trigger="during_call",
        enabled=True,
        credential_id=None,
        config=config,
        params=[],
    )


@pytest.mark.parametrize(
    ("tool", "status", "unsure"),
    [
        (_tool("whatsapp"), "ReadTimeout", True),
        (_tool("payment_link"), "timeout", True),
        (_tool("calendar", operation="book"), "RemoteProtocolError", True),
        (_tool("calendar", operation="check"), "timeout", False),
        (_tool("custom_api", method="POST"), "ReadTimeout", True),
        (_tool("custom_api", method="GET"), "ReadTimeout", False),
        (_tool("crm"), "ReadTimeout", False),
        (_tool("whatsapp"), "ConnectError", False),
        (_tool("whatsapp"), "http_400", False),
    ],
)
async def test_the_agent_never_says_nothing_happened_when_nobody_knows(
    monkeypatch: pytest.MonkeyPatch, tool: LoadedTool, status: str, unsure: bool
) -> None:
    assert may_have_acted(tool, status) is unsure
    if tool.kind == "crm":
        return  # saved in the background, never answered from its outcome

    async def _held(_s: Any, **_kw: Any) -> LoadedTool:
        return tool

    async def _execute(_s: Any, **_kw: Any) -> ExecutionResult:
        return ExecutionResult(ok=False, payload={"error": "unreachable"}, status=status)

    monkeypatch.setattr(in_call, "in_call_tool", _held)
    monkeypatch.setattr(in_call, "execute_action", _execute)
    answer = await in_call.run_in_call_action(
        tenant_id=tool.tenant_id,
        agent_id=tool.agent_id,
        name=tool.name,
        args={},
        call=CallFacts(call_ref=f"c_{uuid.uuid4()}", caller_e164="+919876512345"),
    )
    assert (answer.say == in_call.UNCONFIRMED_SAY) is unsure


async def test_a_thank_you_message_with_a_lost_answer_is_not_sent_twice(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CRM record beside it is still retried, and that re-run leaves the message alone."""
    run = getattr(client_actions, "execute_action")  # noqa: B009 - the fixture's stand-in

    async def _lost(_s: Any, *, tool: Any, **kw: Any) -> ExecutionResult:
        done: ExecutionResult = await run(_s, tool=tool, **kw)
        if tool.kind != "whatsapp":
            return done
        return ExecutionResult(ok=False, payload={"error": "unreachable"}, status="ReadTimeout")

    monkeypatch.setattr(client_actions, "execute_action", _lost)
    payload = _payload()
    with pytest.raises(Retry):
        await client_actions.run_after_call_actions({"job_try": 1}, payload)
    assert wired["alarms"] == ["client_action_not_completed"]
    await client_actions.run_after_call_actions({"job_try": 2}, payload)
    assert wired["sent"] == ["whatsapp", "crm", "crm"]


# --- our own write to LeadSquared coming back -------------------------------------------------


async def test_a_call_result_leadsquared_turned_into_a_lead_is_our_own_echo() -> None:
    """Lead.Capture makes a lead of a caller LeadSquared did not hold, and its lead-create
    webhook then told us of the person we had just spoken to: they were rung again."""
    tenant_id, agent_id, webhook_id = await _tenant_with_source("leadsquared")
    lead_id, phone = uuid.uuid4(), "+919876507733"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, data, "
                "created_at, updated_at) VALUES (:id, :t, :a, :p, 'inbound_call', 'new', "
                "'{}'::jsonb, now(), now())"
            ),
            {"id": lead_id, "t": tenant_id, "a": agent_id, "p": phone},
        )
        await session.execute(
            text(
                "INSERT INTO outbound_webhooks (id, tenant_id, kind, url, secret_ref, events, "
                "mapping, active, created_at, updated_at) VALUES (:id, :t, 'leadsquared', "
                "'https://api-in21.leadsquared.com', 'x', ARRAY['call.completed'], "
                "'{}'::jsonb, true, now(), now())"
            ),
            {"id": uuid.uuid4(), "t": tenant_id},
        )
        written = await integrations_service.enqueue_event(
            session,
            tenant_id=tenant_id,
            event="call.completed",
            data={"call_id": str(uuid.uuid4()), "lead_id": str(lead_id), "outcome": "answered"},
        )
    assert written == 1
    echo = await _push(webhook_id, _leadsquared(phone="9876507733"))
    assert echo.json()["duplicate"] == 1, echo.text
    assert len(await _leads(tenant_id)) == 1


# --- what the screens and files say --------------------------------------------------------


async def test_the_businesss_own_number_is_never_shown_as_the_callers() -> None:
    tenant_id, agent_id = await _tenant_and_agent()
    known = await _finished_call(tenant_id, agent_id, "+919800000009")
    unknown = await _finished_call(tenant_id, agent_id, "+919800000009")
    async with tenant_session(tenant_id) as session:
        lead_id = uuid7()
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                "created_at, updated_at) VALUES (:id, :t, :a, '+919848012345', 'inbound_call', "
                "'new', now(), now())"
            ),
            {"id": lead_id, "t": tenant_id, "a": agent_id},
        )
        await session.execute(
            text("UPDATE calls SET caller_id_hidden = true WHERE id = ANY(:c)"),
            {"c": [known, unknown]},
        )
        await session.execute(
            text("UPDATE calls SET lead_id = :l WHERE id = :c"), {"l": lead_id, "c": known}
        )
        listed = {c.id: c.caller_e164 for c in await crm.list_calls(session)}
        page = await crm.get_call(session, known)
        export = await crm.export_calls_csv(session, CallFilters())
    assert (listed[known], listed[unknown]) == ("+919848012345", None)
    assert page.caller_e164 == "+919848012345" and page.caller_id_hidden
    numbers = [row[2].strip() for row in csv.reader(io.StringIO(export.csv))][1:]
    assert sorted(numbers) == ["", "+919848012345"]


@pytest.fixture
def campaign_day() -> Iterator[datetime]:
    yield datetime.now(UTC) - timedelta(days=1)


async def test_a_dial_that_was_never_placed_is_not_a_campaign_dial(campaign_day: datetime) -> None:
    tenant_id, agent_id = await _tenant_and_agent()
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
                "created_at, updated_at) VALUES (:id, :t, :a, 'Offer', 'service', 'running', "
                "now(), now())"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id},
        )
        for reason in (None, "lines_full", "refused"):
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "campaign_id, status, not_placed_reason, created_at, updated_at) VALUES "
                    "(:id, :t, :a, :e, 'outbound', :k, :s, :r, :at, now())"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "a": agent_id,
                    "e": f"d_{uuid.uuid4().hex}",
                    "k": campaign_id,
                    "s": "no_answer" if reason is None else "failed",
                    "r": reason,
                    "at": campaign_day,
                },
            )
        out = await analytics.campaign_timelines(
            session,
            window=analytics.resolve_window(days=7, to=None),
            campaign_id=None,
            limit=5,
        )
    assert [s.dials for s in out.campaigns] == [1]


# --- connecting an account again ------------------------------------------------------------


def _headers(slug: str, token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Org-Slug": slug,
        "X-Confirm-Action": f"create_credential:{slug}",
    }


async def _whatsapp_tool(session: Any, tenant_id: UUID, agent_id: UUID, credential: UUID) -> UUID:
    tool = await actions_service.create_tool(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        kind="whatsapp",
        provider="aisensy",
        name="send_price_list",
        description="Send the price list when they ask for it.",
        trigger="during_call",
        pre_call_message=None,
        credential_id=credential,
        params=[{"name": "to", "source": "lead_var", "lead_var": "caller_phone"}],
        config={"recipient_param": "to", "template": "price_list"},
    )
    return tool.id


async def _payment_tool(
    session: Any, tenant_id: UUID, agent_id: UUID, credential: UUID, razorpay: UUID
) -> UUID:
    tool = await actions_service.create_tool(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        kind="payment_link",
        provider="razorpay",
        name="take_advance",
        description="Send a payment link for the advance.",
        trigger="during_call",
        pre_call_message=None,
        credential_id=razorpay,
        params=[],
        config={
            "fixed_amount_inr": "499",
            "max_amount_inr": "5000",
            "description": "Advance",
            "message": {
                "provider": "aisensy",
                "credential_id": str(credential),
                "template": "payment_link",
                "body_values": ["link"],
            },
        },
    )
    return tool.id


async def test_two_payment_links_asked_for_in_one_second_are_two_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Razorpay refuses a `reference_id` it has seen, so the second caller got no link."""
    tenant_id, agent_id = await _tenant_and_agent()
    async with tenant_session(tenant_id) as session:
        message = await creds.create_credential(
            session, tenant_id=tenant_id, kind="aisensy", label="w", secret="key-w"
        )
        razorpay = await creds.create_credential(
            session,
            tenant_id=tenant_id,
            kind="razorpay",
            label="r",
            secret="key-r",
            non_secret={"key_id": "rzp_test_1"},
        )
        tool_id = await _payment_tool(session, tenant_id, agent_id, message.id, razorpay.id)

    async def _allowed(_s: Any, **_kw: Any) -> None:
        return None

    async def _sent(_s: Any, **_kw: Any) -> ExecutionResult:
        return ExecutionResult(ok=True, payload={}, status="sent")

    async def _public(host: str, port: int) -> tuple[str, ...]:
        return ("142.250.183.10",)

    monkeypatch.setattr(execution, "_messaging_gate", _allowed)
    monkeypatch.setattr(execution, "_send_template", _sent)
    monkeypatch.setattr(egress_guard, "resolve_addresses", _public)
    monkeypatch.setattr("time.time", lambda: 1_797_000_000.0)
    references: list[str] = []

    def _razorpay(request: httpx.Request) -> httpx.Response:
        references.append(json.loads(request.content)["reference_id"])
        return httpx.Response(200, json={"short_url": "https://rzp.io/i/abc"})

    async with (
        tenant_session(tenant_id) as session,
        httpx.AsyncClient(transport=httpx.MockTransport(_razorpay)) as client,
    ):
        tool = await actions_service.get_tool(session, tool_id=tool_id)
        assert tool is not None
        for _ in range(2):
            made = await execution._run_payment_link(
                session,
                tool=tool,
                values={},
                client=client,
                call=CallFacts(call_ref=f"c_{uuid.uuid4()}", caller_e164="+919876512345"),
            )
            assert made.ok, made
    assert len(set(references)) == 2
    assert all(len(reference) <= payment_links.REFERENCE_MAX for reference in references)


async def test_an_account_connected_again_mends_the_actions_that_lost_it() -> None:
    """Needs attention tells the owner to disconnect a lapsed account and connect it again. The
    new connection is a new row, and nothing used to point at it."""
    tenant_id, slug, token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent_id = UUID(
            str((await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one())
        )
        old, other, razorpay = [
            (
                await creds.create_credential(
                    session, tenant_id=tenant_id, kind=kind, label=kind, secret=f"key-{n}"
                )
            ).id
            for n, kind in enumerate(("aisensy", "interakt", "razorpay"))
        ]
        message = await _whatsapp_tool(session, tenant_id, agent_id, old)
        payment = await _payment_tool(session, tenant_id, agent_id, old, razorpay)
    async with tenant_session(tenant_id) as session:
        assert await creds.delete_credential(session, credential_id=old)
        assert await creds.delete_credential(session, credential_id=razorpay)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        made = await http.post(
            "/v1/integrations/credentials",
            headers=_headers(slug, token),
            json={"kind": "aisensy", "label": "Again", "secret": "key-new"},
        )
    assert made.status_code == 201, made.text
    new = UUID(made.json()["id"])
    async with tenant_session(tenant_id) as session:
        held = {
            row[0]: (row[1], row[2])
            for row in await session.execute(
                text(
                    "SELECT id, credential_id, config -> 'message' ->> 'credential_id' "
                    "FROM action_tools"
                )
            )
        }
        assert held[message] == (new, None)
        assert held[payment] == (None, str(new)), "its Razorpay keys are still missing"
        # A second account of the same kind takes nothing from the first.
        second = await creds.create_credential(
            session, tenant_id=tenant_id, kind="aisensy", label="Second", secret="key-2"
        )
        found = await actions_service.reconnect_lost(
            session, kind="aisensy", credential_id=second.id
        )
        assert found == actions_service.Reconnected()
        nothing = await actions_service.reconnect_lost(
            session, kind="custom_api", credential_id=other
        )
        assert nothing == actions_service.Reconnected()


async def test_google_connected_again_writes_to_the_sheets_it_wrote_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    endpoint, off = uuid.uuid4(), uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        for endpoint_id, active in ((endpoint, True), (off, False)):
            await session.execute(
                text(
                    "INSERT INTO outbound_webhooks (id, tenant_id, kind, url, secret_ref, events, "
                    "active, created_at, updated_at) VALUES (:id, :t, 'google_sheets', :u, :s, "
                    "ARRAY['lead.created'], :active, now(), now())"
                ),
                {
                    "id": endpoint_id,
                    "t": tenant_id,
                    "u": "a" * 44,
                    "s": str(uuid.uuid4()),
                    "active": active,
                },
            )

    def _google(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"refresh_token": "again", "scope": "drive.file"})

    monkeypatch.setattr(
        action_routes,
        "egress_client",
        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(_google)),
    )
    monkeypatch.setattr(
        oauth,
        "exchange_request",
        lambda *_a, **_kw: PreparedRequest(
            method="POST", url="https://oauth2.example/token", form_body={}
        ),
    )
    user_id = uuid.uuid4()
    principal = Principal(realm="client", user_id=user_id, tenant_id=tenant_id, role="owner")
    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": [], "client": None}
    )
    state = oauth.mint_state("google_sheets", tenant_id=tenant_id, user_id=user_id)
    async with tenant_session(tenant_id) as session:
        connected = await action_routes.complete_oauth(
            session,
            request,
            principal,
            kind="google_sheets",
            payload=action_routes.OAuthCallbackIn(code="c", state=state),
        )
        refs = dict(
            (
                await session.execute(
                    text("SELECT id, secret_ref FROM outbound_webhooks WHERE tenant_id = :t"),
                    {"t": tenant_id},
                )
            )
            .tuples()
            .all()
        )
    assert refs[endpoint] == str(connected.id)
    assert refs[off] != str(connected.id)


async def test_whatsapp_connected_again_mends_its_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disconnecting takes its actions off the live agents at once; connecting puts them back."""
    tenant_id, agent_id = await _tenant_and_agent()
    synced: list[UUID] = []

    async def _sync(_session: Any, *, agent_id: UUID) -> str:
        synced.append(agent_id)
        return "synced"

    monkeypatch.setattr(action_routes, "sync_client_actions_now", _sync)
    principal = Principal(realm="client", user_id=uuid.uuid4(), tenant_id=tenant_id, role="owner")
    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": [], "client": None}
    )

    async def _account(session: Any, waba: str) -> UUID:
        key = await creds.create_credential(
            session, tenant_id=tenant_id, kind="meta_cloud", label="WhatsApp", secret=f"t-{waba}"
        )
        account_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO whatsapp_accounts (id, tenant_id, credential_id, waba_id, "
                "phone_number_id, onboarding, status, created_at, updated_at) VALUES (:id, :t, "
                ":c, :w, '555000111', 'new', 'connected', now(), now())"
            ),
            {"id": account_id, "t": tenant_id, "c": key.id, "w": waba},
        )
        return account_id

    async with tenant_session(tenant_id) as session:
        first = await _account(session, str(10**14 + uuid.uuid4().int % 10**14))
        key = (
            await session.execute(
                text("SELECT credential_id FROM whatsapp_accounts WHERE id = :i"), {"i": first}
            )
        ).scalar_one()
        tool = await _whatsapp_tool(
            session, tenant_id, agent_id, await _aisensy(session, tenant_id)
        )
        await session.execute(
            text("UPDATE action_tools SET provider = 'meta_cloud', credential_id = :c"), {"c": key}
        )
    async with tenant_session(tenant_id) as session:
        await whatsapp_routes.disconnect(first, session, request, principal)
        # A second press finds the account already off and has no agent left to change.
        await whatsapp_routes.disconnect(first, session, request, principal)
    assert synced == [agent_id]

    async def _connect(session: Any, **_kw: Any) -> signup.ConnectOutcome:
        made = await _account(session, str(10**14 + uuid.uuid4().int % 10**14))
        return signup.ConnectOutcome(account_id=made, status="connected")

    monkeypatch.setattr(signup, "connect", _connect)
    async with tenant_session(tenant_id) as session:
        out = await whatsapp_routes.connect(
            whatsapp_routes.WhatsAppConnectIn(
                state="s" * 20, code="c", event="FINISH", waba_id="1"
            ),
            session,
            request,
            principal,
        )
        holds = (
            await session.execute(
                text(
                    "SELECT t.credential_id = a.credential_id FROM action_tools t, "
                    "whatsapp_accounts a WHERE t.id = :t AND a.id = :a"
                ),
                {"t": tool, "a": out.account.id},
            )
        ).scalar_one()
    assert holds is True and synced == [agent_id, agent_id]


async def _aisensy(session: Any, tenant_id: UUID) -> UUID:
    made = await creds.create_credential(
        session, tenant_id=tenant_id, kind="aisensy", label="AiSensy", secret="key"
    )
    return made.id


async def test_the_held_list_counts_only_people_it_can_still_show() -> None:
    """An erased person's hold kept the number on the screen up for good, with nobody in the
    list to release."""
    tenant_id, agent_id = await _tenant_and_agent()
    async with tenant_session(tenant_id) as session:
        for phone in ("+919848012301", "+919848012302"):
            lead_id = uuid7()
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, "
                    "created_at, updated_at) VALUES (:id, :t, :a, :p, 'webhook', 'new', now(), "
                    "now())"
                ),
                {"id": lead_id, "t": tenant_id, "a": agent_id, "p": phone},
            )
            await lead_policy.hold_lead(
                session, tenant_id=tenant_id, lead_id=lead_id, agent_id=agent_id, source="webhook"
            )
        await session.execute(
            text("UPDATE leads SET deleted_at = now() WHERE id = :i"), {"i": lead_id}
        )
        shown = await lead_policy.list_held(session)
        assert await lead_policy.count_held(session) == len(shown) == 1


# --- the bell ------------------------------------------------------------------------------


async def _hot_lead(session: Any, tenant_id: UUID, agent_id: UUID, name: str, phone: str) -> UUID:
    """A person who reached the goal two hours ago."""
    lead_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
            "status_set_at, created_at, updated_at) VALUES (:id, :t, :a, :p, :n, 'inbound_call', "
            "'hot', now() - interval '2 hours', now() - interval '2 hours', now())"
        ),
        {"id": lead_id, "t": tenant_id, "a": agent_id, "p": phone, "n": name},
    )
    return lead_id


async def _dial_after(
    session: Any,
    tenant_id: UUID,
    agent_id: UUID,
    lead_id: UUID,
    *,
    not_placed: str | None = None,
    test: bool = False,
) -> UUID:
    call_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO calls (id, tenant_id, agent_id, lead_id, engine_call_id, direction, "
            "status, not_placed_reason, paid_test_call, created_at, updated_at) VALUES (:id, :t, "
            ":a, :l, :e, 'outbound', 'failed', :why, :test, now(), now())"
        ),
        {
            "id": call_id,
            "t": tenant_id,
            "a": agent_id,
            "l": lead_id,
            "e": f"b_{call_id}",
            "why": not_placed,
            "test": test,
        },
    )
    return call_id


async def _moved_to_hot(session: Any, tenant_id: UUID, lead_id: UUID, call_id: UUID) -> None:
    await session.execute(
        text(
            "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, created_at, "
            "updated_at) VALUES (:id, :t, :l, 'status_change', jsonb_build_object('status', "
            "'hot', 'by', 'after_call_rules', 'call_id', CAST(:c AS text)), 'system', "
            "now(), now())"
        ),
        {"id": uuid7(), "t": tenant_id, "l": lead_id, "c": str(call_id)},
    )


async def test_a_call_back_reminder_names_whoever_is_still_to_be_called() -> None:
    """A dial that rang nobody is not a call to them; someone who asked not to be called, or
    whom only the owner's own test call moved, is nobody to call."""
    tenant_id, agent_id = await _tenant_and_agent()
    async with tenant_session(tenant_id) as session:
        leads = {
            name: await _hot_lead(session, tenant_id, agent_id, name, f"+9198765011{n:02d}")
            for n, name in enumerate(("Waiting", "Dropped", "Tried", "Asked", "Mine"))
        }
        await _dial_after(session, tenant_id, agent_id, leads["Dropped"], not_placed="refused")
        await _dial_after(session, tenant_id, agent_id, leads["Tried"])
        await add_numbers(
            session, tenant_id=tenant_id, raw_numbers=["+919876501103"], source="manual"
        )
        mine = await _dial_after(session, tenant_id, agent_id, leads["Mine"], test=True)
        await _moved_to_hot(session, tenant_id, leads["Mine"], mine)
        shown = await bell.reminders(session, words=CallerWords())
    assert sorted(item.title for item in shown) == ["Call Dropped back", "Call Waiting back"]


async def test_the_owners_own_test_call_is_not_the_first_goal_reached() -> None:
    tenant_id, agent_id = await _tenant_and_agent()

    async def _goal_shown(session: Any) -> bool:
        items = await bell.milestones(session, words=CallerWords(), now=datetime.now(UTC))
        return "milestone:first_goal" in {item.id for item in items}

    async with tenant_session(tenant_id) as session:
        lead = await _hot_lead(session, tenant_id, agent_id, "Ravi", "+919876501200")
        mine = await _dial_after(session, tenant_id, agent_id, lead, test=True)
        await _moved_to_hot(session, tenant_id, lead, mine)
        assert not await _goal_shown(session)
        real = await _dial_after(session, tenant_id, agent_id, lead)
        await _moved_to_hot(session, tenant_id, lead, real)
        assert await _goal_shown(session)


async def test_one_person_asking_twice_is_one_person_on_the_bell() -> None:
    tenant_id, agent_id = await _tenant_and_agent()
    signal = OptOutSignal(
        rule="stop_calling", language="en", turn_idx=None, matched="stop calling me"
    )
    for _ in range(2):
        call_id = await _finished_call(tenant_id, agent_id, "+919876501300")
        async with tenant_session(tenant_id) as session:
            await record_call_optout(
                session,
                tenant_id=tenant_id,
                call_id=call_id,
                raw_phone="+919876501300",
                detected_by=DETECTED_POST_CALL,
                signal=signal,
            )
    async with tenant_session(tenant_id) as session:
        (item,) = await bell.opt_outs(session)
    assert item.title == "1 person asked not to be called."
