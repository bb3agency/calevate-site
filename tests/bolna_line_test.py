"""What Bolna cannot do to a live line by itself, done through the phone company or the agent
(D-1097, D-1098): ending a connected call, and holding a broken agent's line.

Bolna is `tests/engine_subjects/bolna.BolnaDouble`; Plivo is a stand-in that keeps numbers and
applications the way `own-loop-findings/2026-12-02/plivo/` describes them.
"""

from __future__ import annotations

import json
import re
import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import carrier_routes
import httpx
import pytest
from apps.api.agents import service as agents_service
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import carrier_hold, carriers
from apps.api.engine.bolna import receiver_address
from apps.api.engine.bolna_actions import BolnaActions
from apps.api.engine.carriers import PlivoCarrier
from apps.api.engine.hang_up import can_end
from apps.api.engine.in_call_actions import ActionDefinition, ActionParam
from apps.api.healer import carrier_forwards
from apps.api.reliability.call_claims import CARRIER_PATH, read_claim
from calevate_shared.engine import AgentConfig, HandoffSpec
from calevate_shared.engine_scope import vendor_id
from main import app as voice_app
from sqlalchemy import text
from tests.engine_subjects.bolna import BolnaDouble, completed_call, over
from tests.own_loop_fakes import LOOP_SETTINGS, plivo_holds_the_test_token, sign_as_plivo
from tests.smoke_pipeline_test import _seed_tenant

OWNER = "+919876500099"
NUMBER = "+918040000001"
BOLNAS_APP = "/v1/Account/MATEST/Application/29986316244302815/"


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    for name in ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        monkeypatch.setattr(get_settings(), name, f"{name}-value")
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", "https://api.calevate.example")
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "plivo")
    yield
    carriers.install_carrier(None)


class PlivoAccount:
    """Numbers and applications on one Plivo account, over HTTP."""

    def __init__(self) -> None:
        self.numbers: dict[str, dict[str, Any]] = {
            NUMBER[1:]: {"number": NUMBER[1:], "application": BOLNAS_APP}
        }
        self.apps: dict[str, dict[str, Any]] = {}
        self.sent: list[tuple[str, str, Any]] = []
        #: Refuse the next request whose method and path end like this.
        self.refuse: tuple[str, str] | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/v1/Account/MATEST", 1)[1]
        body = json.loads(request.content) if request.content else None
        self.sent.append((request.method, path, body))
        if self.refuse and request.method == self.refuse[0] and path.endswith(self.refuse[1]):
            self.refuse = None
            return httpx.Response(500, json={"error": "unavailable"})
        if found := re.fullmatch(r"/Number/(\d+)/", path):
            row = self.numbers.get(found.group(1))
            if row is None:
                return httpx.Response(404, json={"error": "not found"})
            if request.method == "POST":
                app = body["app_id"]
                row["application"] = f"/v1/Account/MATEST/Application/{app}/" if app else None
                return httpx.Response(202, json={"message": "changed"})
            return httpx.Response(200, json=row)
        if path == "/Application/" and request.method == "GET":
            name = request.url.params.get("app_name")
            rows = [a for a in self.apps.values() if a["app_name"] == name]
            return httpx.Response(200, json={"objects": rows, "meta": {"total_count": len(rows)}})
        if path == "/Application/" and request.method == "POST":
            app_id = str(uuid.uuid4().int)[:17]
            self.apps[app_id] = {"app_id": app_id, **body}
            return httpx.Response(201, json={"app_id": app_id, "message": "created"})
        if found := re.fullmatch(r"/Application/(\w+)/", path):
            if request.method == "DELETE":
                self.apps.pop(found.group(1), None)
                return httpx.Response(204)
            self.apps[found.group(1)].update(body)
            return httpx.Response(202, json={"message": "changed"})
        if found := re.fullmatch(r"/(Call|Request)/([\w-]+)/", path):
            return httpx.Response(204)
        return httpx.Response(404, json={"error": f"no route {path}"})

    def install(self) -> None:
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(self), base_url="https://api.plivo.com"
        )
        carriers.install_carrier(PlivoCarrier(client))

    def held_app(self) -> dict[str, Any]:
        (only,) = self.apps.values()
        return only


@pytest.fixture
def plivo() -> PlivoAccount:
    account = PlivoAccount()
    account.install()
    return account


# --- ending a connected call ------------------------------------------------------------------


def _live(vendor: BolnaDouble, status: str, **telephony: Any) -> str:
    execution = str(uuid.uuid4())
    call = completed_call(execution, agent="a", to=OWNER, frm=NUMBER, status=status)
    call["telephony_data"] |= telephony
    vendor.executions[execution] = call
    return f"bolna:{execution}"


async def test_a_connected_call_on_our_own_plivo_account_is_ended_by_plivo(
    plivo: PlivoAccount,
) -> None:
    vendor = BolnaDouble()
    handle = _live(
        vendor, "in-progress", hosted_telephony=False, provider="plivo", provider_call_id="pc-1"
    )
    await over(vendor).hang_up_call(handle)
    assert ("DELETE", "/Call/pc-1/", None) in plivo.sent
    # Bolna's own stop only reaches a waiting call, so it is not asked.
    assert vendor.sent("POST", f"/call/{vendor_id(handle)}/stop") == []


@pytest.mark.parametrize(
    "telephony",
    [
        {"hosted_telephony": True, "provider": "plivo", "provider_call_id": "pc-1"},
        {"provider": "plivo", "provider_call_id": "pc-1"},
        {"hosted_telephony": False, "provider": "exotel", "provider_call_id": "ex-1"},
        {"hosted_telephony": False, "provider": "trunk", "provider_call_id": "t-1"},
    ],
)
async def test_a_call_on_a_line_we_cannot_reach_is_refused_and_nobody_is_asked(
    plivo: PlivoAccount, telephony: dict[str, Any]
) -> None:
    vendor = BolnaDouble()
    handle = _live(vendor, "in-progress", **telephony)
    with pytest.raises(ProblemError) as refused:
        await over(vendor).hang_up_call(handle)
    assert refused.value.code == "call_not_endable"
    assert plivo.sent == []


async def test_a_call_that_does_not_name_its_line_yet_says_try_again(plivo: PlivoAccount) -> None:
    vendor = BolnaDouble()
    handle = _live(vendor, "ringing", hosted_telephony=False, provider="plivo")
    with pytest.raises(ProblemError) as refused:
        await over(vendor).hang_up_call(handle)
    assert refused.value.code == "call_not_endable_yet"
    assert plivo.sent == []


async def test_a_waiting_call_is_stopped_by_bolna_and_an_ended_one_is_left(
    plivo: PlivoAccount,
) -> None:
    vendor = BolnaDouble()
    waiting = _live(vendor, "queued", hosted_telephony=False, provider="plivo")
    await over(vendor).hang_up_call(waiting)
    assert vendor.executions[vendor_id(waiting)]["status"] == "stopped"
    ended = _live(vendor, "completed", hosted_telephony=False, provider="plivo")
    await over(vendor).hang_up_call(ended)
    assert plivo.sent == []


@pytest.mark.parametrize(
    "refusal",
    [
        httpx.Response(400, json={"error": 400, "message": "unexpected error"}),
        httpx.Response(200, json={"message": "done", "status": "queued"}),
    ],
)
async def test_a_waiting_call_bolna_would_not_stop_is_never_reported_ended(
    plivo: PlivoAccount, refusal: httpx.Response
) -> None:
    """FAILS IF: a stop Bolna refused, or answered without `stopped`, on a call that is still
    waiting returns as if the call were ended: the owner is told it is over and their phone
    rings anyway."""
    vendor = BolnaDouble()
    waiting = _live(vendor, "queued", hosted_telephony=False, provider="plivo")

    def refusing(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/stop"):
            return refusal
        return vendor(request)

    with pytest.raises(ProblemError) as refused:
        await over(refusing).hang_up_call(waiting)
    assert refused.value.code == "call_not_endable_yet"
    assert vendor.executions[vendor_id(waiting)]["status"] == "queued"
    assert plivo.sent == []


@pytest.mark.parametrize(
    ("provider", "own_line", "keys", "offered"),
    [
        ("plivo", "plivo", True, True),
        ("plivo", None, True, False),
        ("plivo", "plivo", False, False),
        ("plivo", "bolna", True, False),
        # The number's own carrier decides, not the one Bolna now dials new calls through.
        ("exotel", "plivo", True, True),
        ("trunk", "plivo", True, True),
    ],
)
def test_end_call_is_offered_only_on_our_own_plivo_line(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    own_line: str | None,
    keys: bool,
    offered: bool,
) -> None:
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", provider)
    if not keys:
        monkeypatch.setattr(get_settings(), "plivo_auth_token", None)
    engine = over(BolnaDouble())
    assert can_end(engine, live=True, own_line=own_line) is offered
    assert can_end(engine, live=False, own_line=own_line) is False


# --- the agent told to hand every caller over ----------------------------------------------------


def _cfg(**changes: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "tenant_id": "0199a0b0-0000-7000-8000-000000000001",
        "agent_id": "0199a0b0-0000-7000-8000-000000000002",
        "name": "Varsha",
        "business": "Sunrise",
        "direction": "both",
        "language_primary": "te-IN",
        "system_prompt": "Greet the caller.",
        "opening_line": "Namaskaram.",
        "engine_voice_id": "sarvam-v3-priya",
        "webhook_url": receiver_address(),
        "handoff": HandoffSpec(
            trigger="when asked", destination_e164="+919876500001", spoken_line="One moment."
        ),
    }
    return AgentConfig(**{**values, **changes})


async def test_a_held_agent_hands_every_caller_over_and_a_publish_gives_back_what_it_was() -> None:
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _cfg()
    ref = await engine.create_agent(cfg)
    raw = vendor_id(ref)
    tool = ActionDefinition(
        name="arrange_return_call",
        description="Book a call back.",
        url="https://api.calevate.example/v1/worker/engine-actions/bolna/arrange_return_call",
        parameters=(ActionParam("callback_date", "The day.", True),),
    )
    await BolnaActions(engine).apply(ref, remove=(), write=(tool,), secret="s" * 32)
    before = json.loads(json.dumps(vendor.agents[raw]))
    placed_before = json.loads(json.dumps(vendor.placed(raw)["body"]))

    await engine.forward_line(
        ref,
        phone_e164=OWNER,
        line="Putting you through.",
        opening_line="Hello, this is an AI assistant.",
        system_prompt="Hand the caller over straight away.",
    )
    held = vendor.agents[raw]
    tools = held["tasks"][0]["tools_config"]["api_tools"]
    transfers = [t for t in tools["tools"] if t["key"] == "transfer_call"]
    assert len(transfers) == 1 and transfers[0]["pre_call_message"] == "Putting you through."
    assert tools["tools_params"][transfers[0]["name"]]["param"]["call_transfer_number"] == OWNER
    assert {t["name"] for t in tools["tools"]} >= {"arrange_return_call"}
    assert held["agent_welcome_message"] == "Hello, this is an AI assistant."
    assert held["agent_prompts"]["task_1"]["system_prompt"] == "Hand the caller over straight away."
    # Placed calls run on their own version, which the hold leaves alone.
    assert vendor.placed(raw)["body"] == placed_before

    await engine.update_agent(ref, cfg)
    after = vendor.agents[raw]
    for key in ("agent_welcome_message", "agent_prompts", "webhook_url"):
        assert after[key] == before[key], key
    # Every publish lists the hand-over after the actions; the order means nothing to Bolna.
    for document in (before, after):
        held = document["tasks"][0]["tools_config"]["api_tools"]
        held["tools"].sort(key=lambda tool: tool["name"])
    assert after["tasks"] == before["tasks"]
    assert await engine.settings_drift(ref, cfg) == []


# --- the phone company forwards a number on our own account ---------------------------------------


def _was(app: dict[str, Any]) -> str:
    return parse_qs(urlsplit(app["answer_url"]).query)["was"][0]


async def test_a_held_number_rings_the_owner_and_is_given_back_exactly(plivo: PlivoAccount) -> None:
    assert await carrier_hold.hold_number(NUMBER, to=OWNER)
    app = plivo.held_app()
    assert app["app_name"] == carrier_hold.hold_name(NUMBER)
    assert _was(app) == "29986316244302815"
    assert plivo.numbers[NUMBER[1:]]["application"].endswith(f"/{app['app_id']}/")
    # The owner's phone is sealed in the address, never written in it.
    assert OWNER[3:] not in app["answer_url"]

    assert await carrier_hold.release_number(NUMBER)
    assert plivo.numbers[NUMBER[1:]]["application"] == BOLNAS_APP
    assert plivo.apps == {}
    assert not await carrier_hold.release_number(NUMBER)


async def test_a_hold_repeated_after_a_crash_keeps_what_the_number_had(
    plivo: PlivoAccount,
) -> None:
    # The first attempt made the hold and died before moving the number.
    plivo.refuse = ("POST", f"/Number/{NUMBER[1:]}/")
    with pytest.raises(ProblemError):
        await carrier_hold.hold_number(NUMBER, to=OWNER)
    assert plivo.numbers[NUMBER[1:]]["application"] == BOLNAS_APP
    assert await carrier_hold.hold_number(NUMBER, to=OWNER)
    # And again once the number already points at the hold: what it had is not overwritten.
    assert await carrier_hold.hold_number(NUMBER, to="+919876500088")
    app = plivo.held_app()
    assert _was(app) == "29986316244302815"
    await carrier_hold.release_number(NUMBER)
    assert plivo.numbers[NUMBER[1:]]["application"] == BOLNAS_APP


async def test_a_release_that_died_halfway_finishes_on_the_next_try(plivo: PlivoAccount) -> None:
    await carrier_hold.hold_number(NUMBER, to=OWNER)
    plivo.refuse = ("DELETE", "/")
    with pytest.raises(ProblemError):
        await carrier_hold.release_number(NUMBER)
    assert plivo.numbers[NUMBER[1:]]["application"] == BOLNAS_APP
    assert await carrier_hold.release_number(NUMBER)
    assert plivo.apps == {} and plivo.numbers[NUMBER[1:]]["application"] == BOLNAS_APP


async def test_a_number_with_no_application_is_given_back_with_none(plivo: PlivoAccount) -> None:
    plivo.numbers[NUMBER[1:]]["application"] = None
    await carrier_hold.hold_number(NUMBER, to=OWNER)
    await carrier_hold.release_number(NUMBER)
    assert plivo.numbers[NUMBER[1:]]["application"] is None


async def test_a_number_somebody_repointed_during_the_hold_keeps_their_choice(
    plivo: PlivoAccount,
) -> None:
    await carrier_hold.hold_number(NUMBER, to=OWNER)
    plivo.numbers[NUMBER[1:]]["application"] = "/v1/Account/MATEST/Application/777/"
    await carrier_hold.release_number(NUMBER)
    assert plivo.numbers[NUMBER[1:]]["application"].endswith("/777/") and plivo.apps == {}


@pytest.mark.parametrize("answering", ["/v1/Account/MATEST/Trunk/abc/", "missing"])
async def test_a_number_we_could_not_put_back_or_do_not_hold_is_left_alone(
    plivo: PlivoAccount, answering: str
) -> None:
    if answering == "missing":
        plivo.numbers.clear()
    else:
        plivo.numbers[NUMBER[1:]]["application"] = answering
    assert not await carrier_hold.hold_number(NUMBER, to=OWNER)
    assert plivo.apps == {} and all(method == "GET" for method, _, _ in plivo.sent)


async def test_a_held_numbers_record_lost_in_the_console_is_said_and_not_guessed(
    plivo: PlivoAccount,
) -> None:
    await carrier_hold.hold_number(NUMBER, to=OWNER)
    plivo.held_app()["answer_url"] = "https://elsewhere.example/answer"
    with pytest.raises(ProblemError) as lost:
        await carrier_hold.release_number(NUMBER)
    assert lost.value.code == "carrier_hold_record_lost"


@pytest.fixture
async def hooks(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client


async def test_the_held_numbers_document_rings_only_the_person_we_signed_for(
    plivo: PlivoAccount, hooks: httpx.AsyncClient
) -> None:
    await carrier_hold.hold_number(NUMBER, to=OWNER)
    address = plivo.held_app()["answer_url"].replace(get_settings().webhook_base_url, "")
    assert address.startswith(f"{CARRIER_PATH}/plivo/forward?")
    document = (await hooks.post(address, data={"CallUUID": "c-1", "From": "919876500011"})).text
    assert f"<Number>{OWNER[1:]}</Number>" in document and "callerId" not in document
    unsigned = re.sub(r"signature=[^&]+", "signature=0", address)
    assert "<Dial" not in (await hooks.post(unsigned)).text
    # The claim opens no stream: it is a document's, not a call's.
    query = parse_qs(urlsplit(address).query)
    claim = read_claim(query["claim"][0], query["signature"][0])
    assert claim is not None and claim.forwards and not claim.hands_over


# --- the healer's hold, end to end on one agent ---------------------------------------------


async def _bolna_agent_with_own_number(
    engine: Any, plivo: PlivoAccount
) -> tuple[uuid.UUID, uuid.UUID, str, str]:
    tenant_id, agent_id = await _seed_tenant(f"bln_{uuid.uuid4().hex[:10]}")
    # Its own number: the database is shared and a live number belongs to one account. Recorded
    # under Bolna, as `agents.service.number_holder` records every number Bolna's list names.
    number = f"+9180{secrets.randbelow(10**8):08d}"
    plivo.numbers = {number[1:]: {"number": number[1:], "application": BOLNAS_APP}}
    ref = await engine.create_agent(_cfg())
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET engine = 'bolna', engine_agent_ref = :r, status = 'live', "
                "direction = 'inbound' WHERE id = :a"
            ),
            {"r": ref, "a": agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, agent_id, provider, "
                "direction, engine_number_ref, engine_owned, created_at, updated_at) VALUES "
                "(:id, :tid, :e164, 'standard', :aid, 'bolna', 'inbound', :ref, false, "
                "now(), now())"
            ),
            {
                "id": uuid.uuid4(),
                "tid": tenant_id,
                "e164": number,
                "aid": agent_id,
                "ref": f"bolna:{uuid.uuid4()}",
            },
        )
    return tenant_id, agent_id, ref, number


async def test_the_healer_holds_a_bolna_line_by_the_agent_and_the_carrier_and_gives_both_back(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    vendor = BolnaDouble()
    engine = over(vendor)
    tenant_id, agent_id, ref, number = await _bolna_agent_with_own_number(engine, plivo)
    assert agents_service.can_forward_line(engine)
    assert agents_service.line_forward_best_effort(engine)
    for _attempt in range(2):
        # The second is a retry, or the hold put back after a republish.
        async with tenant_session(tenant_id) as session:
            held = await agents_service.apply_healer_silence(
                session, engine, tenant_id=tenant_id, agent_id=agent_id, forward_to=OWNER
            )
            await session.execute(
                text(
                    "UPDATE agents SET inbound_silence_reason = NULL, inbound_silenced_at = NULL "
                    "WHERE id = :a"
                ),
                {"a": agent_id},
            )
        assert held == "forwarded"
    assert len(plivo.apps) == 1
    assert _was(plivo.held_app()) == "29986316244302815"
    tools = vendor.agents[vendor_id(ref)]["tasks"][0]["tools_config"]["api_tools"]
    assert [p["param"]["call_transfer_number"] for p in tools["tools_params"].values()] == [OWNER]

    published: list[uuid.UUID] = []

    async def publish(_session: Any, *, agent_id: uuid.UUID, **_: Any) -> None:
        published.append(agent_id)

    monkeypatch.setattr(agents_service, "publish_agent", publish)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET inbound_silence_reason = 'healer', inbound_silenced_at = now() "
                "WHERE id = :a"
            ),
            {"a": agent_id},
        )
        assert await agents_service.lift_healer_silence(
            session, tenant_id=tenant_id, agent_id=agent_id
        )
    assert published == [agent_id]
    assert plivo.numbers[number[1:]]["application"] == BOLNAS_APP and plivo.apps == {}


async def test_a_number_not_given_back_keeps_the_line_held_and_says_so(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    tenant_id, agent_id, _ref, number = await _bolna_agent_with_own_number(
        over(BolnaDouble()), plivo
    )
    async with tenant_session(tenant_id) as session:
        await carrier_forwards.forward_own_numbers(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=OWNER
        )
    raised: list[str] = []
    monkeypatch.setattr(carrier_forwards, "alert", lambda _s, code, **_k: raised.append(code))
    plivo.refuse = ("POST", f"/Number/{number[1:]}/")
    with pytest.raises(ProblemError):
        async with tenant_session(tenant_id) as session:
            await carrier_forwards.restore_own_numbers(
                session, tenant_id=tenant_id, agent_id=agent_id
            )
    assert raised == ["healer_carrier_forward_not_restored"]
    assert len(plivo.apps) == 1
    async with tenant_session(tenant_id) as session:
        restored = await carrier_forwards.restore_own_numbers(
            session, tenant_id=tenant_id, agent_id=agent_id
        )
    assert restored == 1 and plivo.numbers[number[1:]]["application"] == BOLNAS_APP


async def test_a_number_moved_off_a_held_agent_is_given_back_with_the_line(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a number detached or moved while its agent was held keeps ringing the old
    fallback phone after the hold is lifted, because the restore read only the agent's numbers."""
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    tenant_id, agent_id, _ref, number = await _bolna_agent_with_own_number(
        over(BolnaDouble()), plivo
    )
    async with tenant_session(tenant_id) as session:
        await carrier_forwards.forward_own_numbers(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=OWNER
        )
        await session.execute(
            text("UPDATE phone_numbers SET agent_id = NULL WHERE e164 = :n"), {"n": number}
        )
    assert plivo.numbers[number[1:]]["application"] != BOLNAS_APP
    async with tenant_session(tenant_id) as session:
        restored = await carrier_forwards.restore_own_numbers(
            session, tenant_id=tenant_id, agent_id=agent_id
        )
    assert restored == 1 and plivo.numbers[number[1:]]["application"] == BOLNAS_APP
    assert plivo.apps == {}


async def test_a_plivo_line_is_still_held_after_bolna_moves_to_another_carrier(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The number stays on Plivo, which rings the owner, whatever Bolna dials new calls through."""
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    tenant_id, agent_id, _ref, number = await _bolna_agent_with_own_number(
        over(BolnaDouble()), plivo
    )
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "exotel")
    async with tenant_session(tenant_id) as session:
        held = await carrier_forwards.forward_own_numbers(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=OWNER
        )
    assert held == 1 and plivo.numbers[number[1:]]["application"] != BOLNAS_APP
    async with tenant_session(tenant_id) as session:
        restored = await carrier_forwards.restore_own_numbers(
            session, tenant_id=tenant_id, agent_id=agent_id
        )
    assert restored == 1 and plivo.numbers[number[1:]]["application"] == BOLNAS_APP
