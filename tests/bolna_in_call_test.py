"""A call on Bolna reaching us: its tools, its caller lookup, its knowledge and its webhooks
(D-1097).

The vendor is `tests/engine_subjects/bolna.BolnaDouble`. Every row is minted here and every
assertion is scoped to it, because the database is shared.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.core.alerting import alert_scope
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.bolna_actions import BolnaActions, set_bolna_actions
from apps.api.engine.thinnest_actions import SECRET_HEADER
from apps.api.kb import service as kb_service
from apps.api.main import app as api_app
from apps.api.reliability.engine_actions import (
    ACTION_NAMES,
    HANDOFF,
    KNOWLEDGE_ACTION_NAME,
    check_agent_actions,
    ensure_agent_actions,
    retire_agent_actions,
)
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from apps.api.worker import in_call_knowledge
from calevate_shared.engine import PLATFORM_CALL_VARIABLES, AgentConfig
from calevate_shared.engine_scope import vendor_id
from main import app as voice_app
from sqlalchemy import text
from tests.engine_subjects.bolna import BolnaDouble, completed_call, over
from tests.smoke_pipeline_test import _seed_tenant

pytestmark = [pytest.mark.rls]

BOLNA_IP = "13.203.39.153"
EDGE = "127.0.0.1"
PLATFORM_ACTIONS = set(ACTION_NAMES.values()) - {ACTION_NAMES[HANDOFF]}


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[BolnaDouble]:
    """The account, and our door answering the probe the drift check makes of it."""
    double = BolnaDouble()
    door = httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app, client=("127.0.0.1", 1)))
    set_bolna_actions(BolnaActions(over(double), probe=door))
    settings = get_settings()
    monkeypatch.setattr(settings, "engine_actions_base_url", "https://api.calevate.example")
    monkeypatch.setattr(settings, "engine", "bolna")

    async def _no_republish(*_args: object, **_kwargs: object) -> int:
        # Republishing the agents themselves is the publish path's own test; here the agent has
        # no priced voice to be published with.
        return 0

    monkeypatch.setattr(kb_service, "_refresh_agents", _no_republish)
    yield double
    set_bolna_actions(None)


async def _published(vendor: BolnaDouble) -> tuple[UUID, UUID, str, str]:
    """A live agent on Bolna with its tools: `(tenant, agent, our handle, its secret)`."""
    tenant_id, agent_id = await _seed_tenant(f"fakeagent_{uuid.uuid4().hex[:10]}")
    ref = await over(vendor).create_agent(
        AgentConfig(
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            name="Varsha",
            direction="both",
            system_prompt="Answer.",
            opening_line="",
            engine_voice_id="sarvam-v3-priya",
        )
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('bolna', :ref, :tid, :aid, true, "
                "now(), now())"
            ),
            {"ref": ref, "tid": tenant_id, "aid": agent_id},
        )
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = :ref WHERE id = :aid"),
            {"ref": ref, "aid": agent_id},
        )
        await ensure_agent_actions(session, engine="bolna", engine_agent_ref=ref)
    params = vendor.tools(vendor_id(ref))["tools_params"]
    secret = next(iter(params.values()))["headers"][SECRET_HEADER]
    return tenant_id, agent_id, ref, secret


def _on_the_line(vendor: BolnaDouble, ref: str, phone: str, **changes: Any) -> str:
    call = str(uuid.uuid4())
    vendor.executions[call] = completed_call(
        call,
        agent=vendor_id(ref),
        to=phone,
        frm=None,
        **{
            "status": "in-progress",
            "termination_reason": None,
            "telephony_data": {"call_type": "inbound"},
            **changes,
        },
    )
    return call


async def _post(tool: str, ref: str, secret: str, body: dict[str, Any]) -> httpx.Response:
    """A tool request as Bolna makes it: our header, and the call in the body alone."""
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        return await raw.post(
            f"/v1/worker/engine-actions/bolna/{tool}",
            params={"agent": ref},
            json=body,
            headers={SECRET_HEADER: secret},
        )


async def _teach(tenant_id: UUID, name: str, body: str) -> None:
    async with tenant_session(tenant_id) as session:
        made = await kb_service.submit_source(
            session, tenant_id=tenant_id, name=name, body=body, auto_approve=True
        )
    async with tenant_session(tenant_id) as session:
        await kb_service.publish_source(
            session, tenant_id=tenant_id, source_id=UUID(str(made["id"]))
        )


# --- registering ----------------------------------------------------------------------


async def test_a_publish_puts_our_tools_on_the_agent_in_one_write(vendor: BolnaDouble) -> None:
    tenant_id, _agent, ref, _secret = await _published(vendor)
    raw = vendor_id(ref)
    assert {tool["name"] for tool in vendor.tools(raw)["tools"]} == PLATFORM_ACTIONS
    writes = [(m, p) for m, p, _b in vendor.requests if m == "PUT"]
    assert len(writes) == 2, "one write of the answering version and one of the placing one"
    before = len(vendor.requests)
    async with tenant_session(tenant_id) as session:
        again = await ensure_agent_actions(session, engine="bolna", engine_agent_ref=ref)
    assert not (again.created or again.changed_live_agent)
    assert [m for m, _p, _b in vendor.requests[before:]] == ["GET"]


async def test_the_drift_check_restores_a_removed_tool_and_a_changed_secret(
    vendor: BolnaDouble,
) -> None:
    tenant_id, _agent, ref, secret = await _published(vendor)
    tools = vendor.tools(vendor_id(ref))
    gone = tools["tools"].pop()["name"]
    del tools["tools_params"][gone]
    kept = tools["tools"][0]["name"]
    tools["tools_params"][kept]["headers"][SECRET_HEADER] = "changed in the dashboard"
    checked = await check_agent_actions(tenant_id=tenant_id, engine="bolna", engine_agent_ref=ref)
    assert checked == "repaired"
    params = vendor.tools(vendor_id(ref))["tools_params"]
    assert {p["headers"][SECRET_HEADER] for p in params.values()} == {secret}
    assert set(params) == PLATFORM_ACTIONS
    checked = await check_agent_actions(tenant_id=tenant_id, engine="bolna", engine_agent_ref=ref)
    assert checked == "in_sync"


async def test_our_own_hourly_check_is_not_taken_for_a_stranger_with_the_secret(
    vendor: BolnaDouble,
) -> None:
    """Bolna has no test of a tool, so the check asks our door itself, from our own server."""
    tenant_id, _agent, ref, secret = await _published(vendor)
    with alert_scope() as raised:
        checked = await check_agent_actions(
            tenant_id=tenant_id, engine="bolna", engine_agent_ref=ref
        )
    assert checked == "in_sync" and "engine_action_source_unexpected" not in raised
    with alert_scope() as raised:
        await _post("knowledge", ref, secret, {"question": "Where are you?"})
    assert "engine_action_source_unexpected" in raised


async def test_retiring_takes_our_tools_off_both_versions(vendor: BolnaDouble) -> None:
    _tenant, _agent, ref, _secret = await _published(vendor)
    removed = await retire_agent_actions(engine="bolna", engine_agent_ref=ref)
    assert removed == len(PLATFORM_ACTIONS)
    assert vendor.tools(vendor_id(ref))["tools"] == []


# --- the door -------------------------------------------------------------------------


async def test_a_caller_on_bolna_is_taken_off_the_list_by_their_own_number(
    vendor: BolnaDouble,
) -> None:
    tenant_id, _agent, ref, secret = await _published(vendor)
    call = _on_the_line(vendor, ref, "+919876512201")
    # An optional value the model left out arrives as the marker it would have filled.
    body = {"call_id": call, "reason": 'He said "stop"', "language": {"$var": "language"}}
    first, again = await asyncio.gather(
        _post("opt-out", ref, secret, body), _post("opt-out", ref, secret, body)
    )
    assert {first.json()["status"], again.json()["status"]} == {"recorded"}
    async with tenant_session(tenant_id) as session:
        numbers = (
            await session.execute(
                text("SELECT phone_e164 FROM dnc_list WHERE tenant_id = :t"), {"t": tenant_id}
            )
        ).scalars()
        assert list(numbers) == ["+919876512201"]
        # The row intake completes after the call is filed under the handle that names Bolna.
        held = (
            await session.execute(
                text("SELECT direction FROM calls WHERE engine_call_id = :c"),
                {"c": f"bolna:{call}"},
            )
        ).scalar_one()
        assert held == "inbound"


async def test_an_opt_out_names_the_caller_when_the_account_masks_numbers(
    vendor: BolnaDouble,
) -> None:
    """With phone number masking on, `user_number` is `+919*******10` (`agnost.md`); the phone
    company's own number is the caller's."""
    tenant_id, _agent, ref, secret = await _published(vendor)
    call = _on_the_line(
        vendor,
        ref,
        "+919*******04",
        telephony_data={"call_type": "inbound", "from_number": "+919876512204"},
    )
    answer = await _post("opt-out", ref, secret, {"call_id": call})
    assert answer.json()["status"] == "recorded"
    async with tenant_session(tenant_id) as session:
        numbers = (
            await session.execute(
                text("SELECT phone_e164 FROM dnc_list WHERE tenant_id = :t"), {"t": tenant_id}
            )
        ).scalars()
        assert list(numbers) == ["+919876512204"]


async def test_one_agents_secret_cannot_act_on_another_agents_call(vendor: BolnaDouble) -> None:
    _ta, _aa, ref_a, secret_a = await _published(vendor)
    _tb, _ab, ref_b, _secret_b = await _published(vendor)
    theirs = _on_the_line(vendor, ref_b, "+919876512202")
    answer = await _post("opt-out", ref_a, secret_a, {"call_id": theirs})
    assert answer.json()["status"] == "caller_not_matched"
    assert (await _post("opt-out", ref_b, secret_a, {"call_id": theirs})).status_code == 401


async def test_a_call_that_ended_is_not_acted_on(vendor: BolnaDouble) -> None:
    _t, _a, ref, secret = await _published(vendor)
    over_now = _on_the_line(vendor, ref, "+919876512203", status="completed")
    answer = await _post("opt-out", ref, secret, {"call_id": over_now})
    assert answer.json()["status"] == "caller_not_matched"


async def test_a_platform_that_stops_naming_the_call_is_an_alarm(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(
        "apps.api.worker.engine_actions.alert", lambda _stage, code, **_kw: raised.append(code)
    )
    _t, _a, ref, secret = await _published(vendor)
    answer = await _post(
        "opt-out", ref, secret, {"call_id": {"$var": "execution_id"}, "reason": "stop"}
    )
    assert answer.json()["status"] == "caller_not_matched"
    assert "engine_action_call_unnamed" in raised


# --- knowledge --------------------------------------------------------------------------


async def test_a_first_document_puts_the_search_on_the_agent_and_answers_from_it(
    vendor: BolnaDouble,
) -> None:
    """Publishing works on an engine that keeps no knowledge, and the agent can then find it."""
    tenant_id, _agent, ref, secret = await _published(vendor)
    raw = vendor_id(ref)
    assert KNOWLEDGE_ACTION_NAME not in {tool["name"] for tool in vendor.tools(raw)["tools"]}
    await _teach(
        tenant_id, "Delivery", "We deliver to Guntur on Tuesdays. Delivery costs 40 rupees."
    )
    assert KNOWLEDGE_ACTION_NAME in {tool["name"] for tool in vendor.tools(raw)["tools"]}
    call = _on_the_line(vendor, ref, "+919876512204")
    answer = await _post(
        "knowledge", ref, secret, {"call_id": call, "question": "delivery cost in Guntur"}
    )
    assert answer.json()["status"] == "found"
    assert "40 rupees" in answer.json()["facts"]


async def test_one_business_never_hears_anothers_knowledge(vendor: BolnaDouble) -> None:
    theirs, _a, _ref, _secret = await _published(vendor)
    _tenant, _agent, ref, secret = await _published(vendor)
    await _teach(theirs, "Prices", "The zebrawood table costs 91000 rupees.")
    call = _on_the_line(vendor, ref, "+919876512205")
    answer = await _post(
        "knowledge", ref, secret, {"call_id": call, "question": "zebrawood table cost"}
    )
    assert "facts" not in answer.json()


async def test_a_slow_meaning_search_is_answered_by_the_words_in_about_a_second(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, _agent, _ref, _secret = await _published(vendor)
    await _teach(tenant_id, "Hours", "The showroom opens at ten on Sundays.")

    async def stuck(*_args: object, **_kwargs: object) -> Any:
        await asyncio.sleep(30)

    monkeypatch.setattr(in_call_knowledge, "look_up", stuck)
    monkeypatch.setattr(in_call_knowledge, "ABANDON_S", 1.5)
    started = asyncio.get_running_loop().time()
    answer = await in_call_knowledge.search_knowledge(
        tenant_id=tenant_id, question="showroom opens Sundays"
    )
    assert answer["status"] == "found" and "ten on Sundays" in answer["facts"]
    assert asyncio.get_running_loop().time() - started < 2.5


async def test_a_meaning_search_that_fails_after_the_caller_was_answered_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The caller hears the words' answer; the meaning search that broke later is not lost."""
    from calevate_shared.retrieval import RetrievalResult

    released = asyncio.Event()

    async def late_failure(*_args: object, **_kwargs: object) -> Any:
        await released.wait()
        raise RuntimeError("store went away")

    async def words(*_args: object, **_kwargs: object) -> RetrievalResult:
        return RetrievalResult(
            passages=(), requested_tier="t3", served_tier="t3", provider="pgvector"
        )

    monkeypatch.setattr(in_call_knowledge, "_full", late_failure)
    monkeypatch.setattr(in_call_knowledge, "_words", words)
    monkeypatch.setattr(in_call_knowledge, "FULL_SEARCH_S", 0.05)
    caplog.set_level("WARNING", logger=in_call_knowledge.__name__)
    answer = await in_call_knowledge.search_knowledge(tenant_id=uuid.uuid4(), question="hours")
    assert answer["status"] == "nothing_found"

    released.set()
    loop = asyncio.get_running_loop()
    ours = [t for t in in_call_knowledge._finishing if t.get_loop() is loop]
    await asyncio.gather(*ours, return_exceptions=True)
    # Other tests' abandoned searches may finish inside this one: only ours is counted.
    failed = [
        r
        for r in caplog.records
        if r.getMessage() == "in_call_knowledge_failed"
        and r.__dict__.get("error") == "RuntimeError"
    ]
    assert [r.__dict__.get("search") for r in failed] == ["full"]


async def test_a_store_that_is_down_is_said_plainly(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(*_args: object, **_kwargs: object) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(in_call_knowledge, "_full", down)
    monkeypatch.setattr(in_call_knowledge, "_words", down)
    answer = await in_call_knowledge.search_knowledge(tenant_id=uuid.uuid4(), question="hours")
    assert answer["status"] == "unavailable"


# --- who is calling -----------------------------------------------------------------------


async def _ask(ref: str, number: str, *, token: str | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    bearer = engine_callback_secret("bolna") if token is None else token
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        # The plus unescaped, as Bolna's page prints it.
        return await raw.get(
            f"/v1/worker/engine-lookups/bolna?contact_number={number}&agent_id={vendor_id(ref)}"
            f"&execution_id={uuid.uuid4()}",
            headers={"Authorization": f"Bearer {bearer}"},
        )


async def test_a_known_caller_is_named_and_every_field_is_there_for_a_stranger(
    vendor: BolnaDouble,
) -> None:
    tenant_id, agent_id, ref, _secret = await _published(vendor)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, created_at, "
                "updated_at) VALUES (:id, :t, :a, '+919876512206', 'Asha', 'manual', now(), now())"
            ),
            {"id": uuid.uuid4(), "t": tenant_id, "a": agent_id},
        )
    known = (await _ask(ref, "+919876512206")).json()
    assert known["lead_name"] == "Asha" and known["today"] and known["timezone"] == "Asia/Kolkata"
    stranger = (await _ask(ref, "+919876512207")).json()
    assert set(stranger) >= PLATFORM_CALL_VARIABLES
    assert stranger["lead_name"] == "" and stranger["today"]


async def test_the_lookup_answers_nobody_without_the_token(vendor: BolnaDouble) -> None:
    _t, _a, ref, _secret = await _published(vendor)
    assert (await _ask(ref, "+919876512208", token="guess")).status_code == 401
    assert (await _ask(ref, "+919876512208", token="")).status_code == 401


async def test_an_agent_we_do_not_hold_gets_blanks_and_the_call_goes_ahead(
    vendor: BolnaDouble,
) -> None:
    answer = await _ask("bolna:not-ours", "+919876512209")
    assert answer.status_code == 200 and answer.json()["lead_name"] == ""


async def test_an_id_already_carrying_our_prefix_gets_blanks_not_a_500(
    vendor: BolnaDouble,
) -> None:
    tenant_id, agent_id, ref, _secret = await _published(vendor)
    # `_ask` strips one prefix, so this sends `bolna:<id>` as the agent id.
    answer = await _ask(f"bolna:{ref}", "+919876512210")
    assert answer.status_code == 200 and answer.json()["lead_name"] == ""
    transport = httpx.ASGITransport(app=api_app, client=("127.0.0.1", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as raw:
        doubled_call = await raw.get(
            f"/v1/worker/engine-lookups/bolna?contact_number=+919876512210"
            f"&agent_id={vendor_id(ref)}&execution_id=bolna:x",
            headers={"Authorization": f"Bearer {engine_callback_secret('bolna')}"},
        )
    assert doubled_call.status_code == 200
    _ = (tenant_id, agent_id)


# --- what Bolna posts ----------------------------------------------------------------------


async def _deliver(payload: dict[str, Any], *, key: str | None, ip: str = BOLNA_IP) -> int:
    transport = httpx.ASGITransport(app=voice_app, client=(EDGE, 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://runtime") as raw:
        answer = await raw.post(
            "/hooks/v1/engine/bolna",
            params={"callback_key": key} if key is not None else {},
            json=payload,
            headers={"CF-Connecting-IP": ip},
        )
        return answer.status_code


async def test_a_delivery_needs_our_secret_and_bolnas_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An address alone proves one of Bolna's machines, which every other customer of theirs can
    point at us; the secret alone could have been read off the wire."""
    monkeypatch.setattr("webhook_routes.alert", lambda *_a, **_kw: None)
    payload = completed_call(str(uuid.uuid4()), agent="a", to="+919876512210", frm=None)
    secret = engine_callback_secret("bolna")
    assert await _deliver(payload, key=None) == 401
    assert await _deliver(payload, key="wrong") == 401
    assert await _deliver(payload, key=secret, ip="203.0.113.9") == 401
    assert await _deliver(payload, key=secret) == 202


async def test_a_delivery_from_the_engine_being_left_is_still_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Calls running when an operator switches engines end after it, and their results are the
    last thing the old engine owes us."""
    monkeypatch.setattr(get_settings(), "engine", "thinnest")
    call = str(uuid.uuid4())
    payload = completed_call(call, agent="a-1", to="+919876512211", frm=None)
    assert await _deliver(payload, key=engine_callback_secret("bolna")) == 202
    async with untenanted_session() as session:
        keys = (
            await session.execute(
                text("SELECT event_key FROM webhook_inbox_events WHERE event_key LIKE :k"),
                {"k": f"%{call}%"},
            )
        ).scalars()
        assert list(keys) == [f"bolna:{call}:completed"]


async def test_an_id_that_already_wears_our_name_is_not_a_crash() -> None:
    payload = {"id": "bolna:x", "status": "completed"}
    assert await _deliver(payload, key=engine_callback_secret("bolna")) == 202
