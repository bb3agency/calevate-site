"""The walk `scripts/walk_own_loop.py` runs: whole phone calls on our own loop, from the route a
client or an operator presses to the rows and the money it leaves.

Nothing of ours is called in this process but the fixtures that give a client its paperwork. A
call is made by asking the running API, or by a phone at the phone company ringing a number; what
came of it is read from the API as the client sees it and from the ledger as it was written.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import sys
import traceback
import uuid
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from apps.api.admin.routes import provision_number_confirmation
from apps.api.billing.plans import IST
from apps.api.billing.trial_routes import start_trial_confirmation
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ops.config_routes import config_confirmation
from apps.api.ops.engine_minute_routes import engine_minute_confirmation
from apps.api.ops.in_call_data_use_routes import attest_confirmation as data_use_confirmation
from apps.api.ops.model_price_routes import attest_confirmation as model_confirmation
from apps.api.ops.model_price_routes import tts_attest_confirmation
from apps.api.ops.secret_routes import secret_confirmation
from apps.api.reliability.loop_reading import kept_reading
from calevate_shared import voice_lines
from calevate_shared.call_script import CallScript
from calevate_shared.carrier import NOT_TAKEN_MESSAGE
from calevate_shared.engine import CONFIDENTIALITY_MARKER, TRUTHFUL_ANSWER_MARKER
from sqlalchemy import text
from tests.conftest import (
    accept_agreements,
    create_org_with_receptionist,
    fund_wallet,
    verify_kyc_and_pledge_for_tests,
)

ENGINE = "pipecat"
API, OUTSIDE = os.environ["API"], os.environ["OUTSIDE"]
#: What the walk attests (`set_up_platform`) and the price list charges.
CLEAR_COST, LINE_COST, CLEAR_PRICE = Decimal("3.90"), Decimal("0.38"), Decimal("4.50")


class WalkError(AssertionError):
    """Something the walk expected did not happen."""


def must(held: object, said: str) -> None:
    if not held:
        raise WalkError(said)


@dataclass
class Person:
    """Somebody signed in, at the API's public address."""

    token: str
    http: httpx.AsyncClient

    async def ask(
        self, method: str, path: str, body: Any = None, *, confirm: str = "", replaces: str = ""
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Idempotency-Key": uuid.uuid4().hex,
        }
        if confirm:
            headers["X-Confirm-Action"] = confirm
        if replaces:
            headers["If-Match"] = replaces
        answered = await self.http.request(method, f"{API}{path}", json=body, headers=headers)
        if not answered.is_success:
            raise WalkError(f"{method} {path}: {answered.status_code} {answered.text[:600]}")
        return answered.json() if answered.content else None


@dataclass
class Outside:
    """The controls of `voice_worker_tests/outside.py`."""

    http: httpx.AsyncClient

    async def post(self, path: str, **body: Any) -> dict[str, Any]:
        answered = await self.http.post(f"{OUTSIDE}/control/{path}", json=body, timeout=120)
        said: dict[str, Any] = answered.json()
        if not answered.is_success:
            raise WalkError(f"{path}: {said}")
        return said

    async def seen(self) -> dict[str, Any]:
        return dict((await self.http.get(f"{OUTSIDE}/control/seen")).json())

    async def lines(self) -> list[dict[str, Any]]:
        return list((await self.http.get(f"{OUTSIDE}/control/lines")).json())

    async def line(self, call: str) -> dict[str, Any]:
        return next(line for line in await self.lines() if line["id"] == call)


@dataclass
class Phone:
    """One phone on one call."""

    outside: Outside
    call: str

    async def do(self, act: str, **body: Any) -> dict[str, Any]:
        return await self.outside.post(f"lines/{self.call}/{act}", **body)

    async def says(self, words: str, *, seconds: float = 1.0, heard: int = 1) -> None:
        """Speak, and listen to the answer until the agent has finished."""
        await self.do("say", text=words, seconds=seconds, heard=heard)
        await asyncio.sleep(seconds)
        await self.do("stops")


@dataclass
class World:
    operator: Person
    outside: Outside
    http: httpx.AsyncClient

    def ok(self, said: str) -> None:
        print(f"    ok  {said}", flush=True)


@dataclass
class Client:
    tenant: UUID
    agent: UUID
    owner: Person
    #: Its number, and the inbound line the number is on.
    e164: str = ""
    number: str = ""
    line: str = ""


async def until[T](what: str, look: Callable[[], Awaitable[T | None]], limit_s: float = 60) -> T:
    """`look` until it finds something."""
    for _ in range(int(limit_s * 2)):
        found = await look()
        if found is not None:
            return found
        await asyncio.sleep(0.5)
    raise WalkError(f"never happened: {what}")


async def rows(tenant: UUID, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(tenant) as session:
        return list((await session.execute(text(sql), params)).all())


def host(act: str, *names: str) -> None:
    """Have the host do something to a container (`scripts/walk_own_loop.walk`)."""
    for name in names:
        print(f"@docker {act} {name}", flush=True)
        sys.stdin.readline()


# --- a deployment ready to take calls -----------------------------------------------------------

VOICES = {"te-IN": "", "en-IN": ""}


async def set_up_platform(world: World) -> None:
    """What an operator does once, on the screens `runbooks/engine-switch.md` walks through."""
    ops, note = world.operator, "walk: the quote in the drawer"
    an_hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    for key in ("gemini_api_key", "cartesia_api_key"):
        await ops.ask(
            "PUT",
            f"/v1/ops/secrets/{key}",
            {"value": "walk-" + key.replace("_", "-"), "reason": note},
            confirm=secret_confirmation(key),
        )
    for rate_key, inr in (
        ("studio", str(CLEAR_COST)),
        ("byok_llm_voice", "2.10"),
        ("carrier", str(LINE_COST)),
    ):
        await ops.ask(
            "POST",
            f"/v1/ops/engine-minute-prices/{ENGINE}/{rate_key}",
            # From before the walk: `settled_unreported` moves a call's clock back past its start.
            {"inr_per_min": inr, "source_note": note, "effective_from": an_hour_ago},
            confirm=engine_minute_confirmation(ENGINE, rate_key),
        )
    model = get_settings().in_call_model_default
    await ops.ask(
        "POST",
        f"/v1/ops/model-prices/{model}",
        {
            "input_usd_per_mtok": "0.10",
            "cached_input_usd_per_mtok": "0.025",
            "output_usd_per_mtok": "0.40",
            "source_note": note,
        },
        confirm=model_confirmation(model),
    )
    await ops.ask(
        "POST",
        "/v1/ops/tts-prices/cartesia",
        {"inr_per_1k_chars": "3.50", "source_note": note},
        confirm=tts_attest_confirmation("cartesia"),
    )
    await ops.ask(
        "POST",
        "/v1/ops/in-call-data-use/google",
        {
            "vendor_account_ref": "walk",
            "paid_tier_confirmed": True,
            "no_training_opt_in_confirmed": True,
            "source_note": note,
        },
        confirm=data_use_confirmation("google"),
    )
    await set_config(world, "carrier", "plivo")
    found = await ops.ask("POST", f"/v1/ops/engine-setup/{ENGINE}/voices/refresh")
    for language in VOICES:
        voice = next(v for v in found["voices"] if v["language"] in (language, None))
        VOICES[language] = voice["voice_id"]
        await ops.ask(
            "PUT",
            f"/v1/ops/engine-setup/{ENGINE}/voices",
            {"voice_id": voice["voice_id"], "offered": True},
        )
    # The loops started before the API, and ask it again within seconds.
    for _ in range(10):
        checked = await ops.ask("POST", f"/v1/ops/engine-setup/{ENGINE}/check")
        if all(result["ok"] for result in checked["results"]):
            break
        await asyncio.sleep(3)
    for result in checked["results"]:
        must(result["ok"], f"Check now: {result}")
        world.ok(f"{result['label']}: {result['said']}")


async def new_client(world: World, name: str, *, funded: str = "10000.00") -> Client:
    """A client with its paperwork done, a receptionist to dress, and its owner signed in."""
    created = await create_org_with_receptionist(
        name=name,
        slug=f"walk-{uuid.uuid4().hex[:10]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
        language="en-IN",
    )
    tenant, agent, owner = UUID(str(created["id"])), UUID(str(created["agent_id"])), uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, name, created_at, updated_at) "
                "VALUES (:id, :email, 'Owner', now(), now())"
            ),
            {"id": owner, "email": f"{owner}@example.com"},
        )
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant, "uid": owner},
        )
    await accept_agreements(tenant, owner)
    if funded:
        await fund_wallet(tenant, funded)
    return Client(tenant, agent, Person(f"dev:client:{owner}", world.http))


async def give_number(
    world: World, client: Client, *, direction: str = "inbound", agent: str | None = None
) -> tuple[str, str]:
    """A number our phone company already rents us, recorded for the client. (id, e164)"""
    e164 = f"+9180{uuid.uuid4().int % 10**8:08d}"
    await world.outside.post("numbers", numbers=[e164])
    held = await world.operator.ask(
        "POST",
        f"/v1/admin/tenants/{client.tenant}/numbers",
        {
            "e164": e164,
            "series": "standard",
            "provider": ENGINE,
            "direction": direction,
            "agent_id": agent,
        },
        confirm=provision_number_confirmation(client.tenant),
    )
    return str(held["id"]), e164


NOTES = [
    {"name": "Hours", "body": "The shop is open from 10 in the morning to 9 at night, every day."},
    {"name": "Warranty", "body": "Every sofa has a warranty of three years on its frame."},
]
SCRIPT = CallScript(
    opening_line="Namaste, Walk Stores. How can I help you today?",
    raw_override=None,
    schema_version=2,
    business_line="A furniture shop in Hyderabad.",
    identity="Asha, who answers the phone at the shop.",
    goal="Answer questions about the shop and note who wants a visit.",
)


async def new_shop(world: World, **client: Any) -> Client:
    """A client whose inbound line is published on our loop, with a number on it."""
    shop = await new_client(world, "Walk Stores", **client)
    me = shop.owner
    made = await me.ask("POST", "/v1/inbound-lines", {"agent_id": str(shop.agent), "name": "Desk"})
    await me.ask("PATCH", f"/v1/agents/{shop.agent}", {"engine_voice_id": VOICES["en-IN"]})
    for note in NOTES:
        await me.ask("POST", "/v1/kb/sources", note)

    async def known() -> bool | None:
        held = (await me.ask("GET", "/v1/kb/notes"))["notes"]
        return True if all(note["state"] == "in_use" for note in held) else None

    await until("the business's notes were read in", known)
    script = {"script": SCRIPT.model_dump(mode="json"), "expected_version": made["version"]}
    saved = await me.ask("PUT", f"/v1/inbound-lines/{made['id']}/script", script)
    must(saved["live"], f"the line is not live: {saved}")
    await me.ask("POST", f"/v1/agents/{shop.agent}/activate")
    number, e164 = await give_number(world, shop)
    return replace(shop, e164=e164, number=number, line=str(made["id"]))


async def line_takes(shop: Client, setting: str, value: str) -> None:
    """What was changed on the agent has reached the record its line's calls run on."""

    async def look() -> bool | None:
        found = await rows(
            shop.tenant,
            "SELECT 1 FROM pipecat_agents p JOIN inbound_lines l "
            "ON l.engine_agent_ref = p.engine_agent_ref WHERE l.id = :line "
            "AND p.resolved_config->>:setting = :value",
            line=shop.line,
            setting=setting,
            value=value,
        )
        return True if found else None

    await until(f"the line's calls have {setting} at {value}", look)


# --- one call, from outside and from inside -----------------------------------------------------


def somebody() -> str:
    return f"+9198{uuid.uuid4().int % 10**8:08d}"


async def ring(world: World, shop: Client, caller: str, carrier: str = "plivo", **at: str) -> Phone:
    """Somebody rings the shop and hears its greeting out."""
    line = await world.outside.post("ring", carrier=carrier, to=shop.e164, **{"from": caller}, **at)
    phone = Phone(world.outside, line["id"])
    await phone.do("stops")
    return phone


async def rung(world: World, person: str) -> Phone:
    """The call that rings this person's phone, picked up."""

    async def look() -> str | None:
        mine = [line for line in await world.outside.lines() if line["person"] == person]
        return str(mine[-1]["id"]) if mine else None

    return Phone(world.outside, await until(f"the phone of {person[-4:]} rang", look))


async def settled(shop: Client, person: str, *, limit_s: float = 90) -> dict[str, Any]:
    """The newest call with this person, as the client's screen shows it, once the work after a
    call is done: its summary is written and its minutes are charged."""

    async def look() -> str | None:
        found = await rows(
            shop.tenant,
            "SELECT id FROM calls c "
            "WHERE :p IN (from_e164, to_e164) AND ended_at IS NOT NULL "
            "AND summary_state IS DISTINCT FROM 'pending' AND EXISTS "
            "(SELECT 1 FROM usage_events u WHERE u.call_id = c.id) "
            "ORDER BY created_at DESC LIMIT 1",
            p=person,
        )
        return str(found[0][0]) if found else None

    call = await until(f"the call with {person[-4:]} was settled and read", look, limit_s)
    return dict(await shop.owner.ask("GET", f"/v1/calls/{call}"))


async def over(world: World, phone: Phone, limit_s: float) -> None:
    async def look() -> bool | None:
        return (await world.outside.line(phone.call))["over"] or None

    await until("the call ended", look, limit_s)


async def outcome_of(shop: Client, call: str) -> dict[str, Any]:
    async def look() -> dict[str, Any] | None:
        held = await rows(shop.tenant, "SELECT ended_at FROM calls WHERE id = :c", c=call)
        ended = held and held[0][0]
        return dict(await shop.owner.ask("GET", f"/v1/calls/{call}")) if ended else None

    return await until("the call was settled", look)


async def set_config(world: World, key: str, value: str) -> None:
    held = (await world.operator.ask("GET", "/v1/ops/config"))["fields"]
    await world.operator.ask(
        "PUT",
        f"/v1/ops/config/{key}",
        {"value": value, "reason": "walk"},
        confirm=config_confirmation(key),
        replaces=next(field["etag"] for field in held if field["key"] == key),
    )
    # Every process reads a changed setting within 8 s (`core/platform_config`).
    await asyncio.sleep(9)


def replace_opening(opening: str) -> dict[str, Any]:
    return SCRIPT.model_copy(update={"opening_line": opening}).model_dump(mode="json")


LOOPS = ("loop-a", "loop-b")


async def loop_facts(world: World, name: str) -> dict[str, Any]:
    ours = {"Authorization": f"Bearer {get_settings().voice_worker_api_token}"}
    return dict((await world.http.get(f"http://{name}:8080/healthz", headers=ours)).json())


def said(call: dict[str, Any], speaker: str) -> list[str]:
    return [turn["text"] for turn in call["transcript"] if turn["speaker"] == speaker]


def half_minutes(seconds: int) -> Decimal:
    return Decimal(-(-seconds // 30)) / 2


async def check_money(
    world: World,
    shop: Client,
    call: dict[str, Any],
    *,
    agent_s: int = 0,
    line: Decimal = Decimal(0),
) -> None:
    """Our cost and the client's charge, worked out here from the call's length."""
    found = await rows(
        shop.tenant,
        "SELECT unit_type, qty, unit_cost_paid FROM usage_events WHERE call_id = :c",
        c=call["id"],
    )
    ledger = {kind: (qty, paid) for kind, qty, paid in found}
    must(len(ledger) == len(found), f"a unit is recorded twice: {found}")
    qty, paid = ledger["platform_min"]
    ours = half_minutes(agent_s or call["duration_s"]) * CLEAR_COST + line * LINE_COST
    must(abs(qty * paid - ours) < Decimal("0.005"), f"we paid {qty * paid}, not {ours}: {ledger}")
    must(ledger["telephony_s"][0] == call["duration_s"], f"seconds: {ledger}")
    theirs = half_minutes(call["duration_s"]) * CLEAR_PRICE
    wallet = await shop.owner.ask("GET", "/v1/billing/wallet/ledger")
    charged = -sum(Decimal(e["delta_inr"]) for e in wallet["entries"] if e["ref"] == call["id"])
    must(charged == theirs, f"charged {charged}, not {theirs}")
    world.ok(f"{call['duration_s']} s cost us Rs {ours:.2f} and the client Rs {theirs:.2f}")


async def check_recording(world: World, shop: Client, call: dict[str, Any]) -> None:
    link = await shop.owner.ask("GET", f"/v1/calls/{call['id']}/recording")
    sound = await world.http.get(link["url"])
    must(sound.content[:4] == b"RIFF" and len(sound.content) > 16_000, f"recording: {link}")
    with wave.open(io.BytesIO(sound.content)) as held:
        seconds = held.getnframes() / held.getframerate()
    must(abs(seconds - call["duration_s"]) <= 3, f"{seconds} s of sound, {call['duration_s']} s")
    world.ok(f"the recording plays from the client's page: {seconds:.0f} s")


SHOPS: list[Client] = []


async def the_shop(world: World) -> Client:
    """One client for every part that changes nothing lasting about it."""
    if not SHOPS:
        SHOPS.append(await new_shop(world))
    return SHOPS[0]


CALLERS: dict[UUID, tuple[str, str]] = {}


async def calling_agent(world: World, shop: Client) -> tuple[str, str]:
    """An agent of the shop's that places calls, with a number to call from. (id, number id)"""
    if shop.tenant not in CALLERS:
        me = shop.owner
        opening = "Hello, this is Asha from Walk Stores. Is this a good time?"
        made = await me.ask(
            "POST",
            "/v1/agents",
            {
                "name": "Asha",
                "starter": "call_leads",
                "reply_languages": ["en-IN"],
                "opening_line": opening,
            },
        )
        agent = str(made["id"])
        await me.ask("PATCH", f"/v1/agents/{agent}", {"engine_voice_id": VOICES["en-IN"]})
        number, _e164 = await give_number(world, shop, direction="outbound", agent=agent)
        await me.ask("POST", f"/v1/agents/{agent}/activate")
        await verify_kyc_and_pledge_for_tests(shop.tenant)
        numbers = await me.ask("GET", "/v1/compliance/autodialer-notice")
        confirmed = {
            "declared_clis": numbers["undeclared_clis"],
            "attestation_version": numbers["attestation_version"],
            "attestation_sha256": numbers["attestation_sha256"],
        }
        await me.ask("POST", "/v1/compliance/autodialer-notice", confirmed)
        CALLERS[shop.tenant] = (agent, number)
    return CALLERS[shop.tenant]


# --- the walk -----------------------------------------------------------------------------------


async def inbound(world: World) -> None:
    """A line is rung, talks, and leaves a call, a lead, a recording and a charge."""
    shop, caller = await new_shop(world), somebody()
    world.ok("published, and the number is pointed at us")
    blank: dict[str, list[Any]] = {
        name: [] for name in ("preferred_time", "other_number", "language", "notes")
    }
    await world.outside.post(
        "script",
        replies=["We are open from ten in the morning to nine at night.", "See you then, Lakshmi."],
        fields={
            "name": "Lakshmi",
            "need": "to see sofas",
            "evidence": {**blank, "name": [4], "need": [4]},
            "summary": "Lakshmi asked when the shop opens and will come tomorrow to see sofas.",
        },
    )
    phone = await ring(world, shop, caller)
    await phone.says("what time do you open")
    await phone.says("my name is Lakshmi, I want to see sofas, I will come tomorrow")
    await phone.do("hang-up")
    call = await settled(shop, caller)
    must(len(call["transcript"]) == 5 and call["status"] == "completed", str(call["transcript"]))
    must(call["caller_e164"] == caller and "sofas" in call["summary"], str(call))
    must(call["extraction"].get("name") == "Lakshmi", f"captured: {call['extraction']}")
    world.ok("five turns, the summary and what she wants are on the call's page")
    asked = (await world.outside.seen())["asked"]
    told = asked[-1]["systemInstruction"]["parts"][0]["text"]
    must(TRUTHFUL_ANSWER_MARKER in told and CONFIDENTIALITY_MARKER in told, "the fixed rules")
    leads = (await shop.owner.ask("GET", "/v1/leads"))["items"]
    must([(x["phone_e164"], x["name"]) for x in leads] == [(caller, "Lakshmi")], str(leads))
    world.ok("she is a lead, by name")
    await check_recording(world, shop, call)
    await check_money(world, shop, call)


async def interruption(world: World) -> None:
    """The caller speaks over a long answer: it stops, and what was not said is not written."""
    shop, caller = await the_shop(world), somebody()
    long = [f"Sentence number {n} of a very long answer about our sofas. " for n in range(1, 13)]
    await world.outside.post("script", replies=[{"pieces": long}, "Of course. Three years."])
    phone = await ring(world, shop, caller)
    await phone.do("say", text="tell me about your sofas", seconds=1)
    await phone.do("speaks")
    await asyncio.sleep(3)
    await phone.says("wait, only the warranty please", seconds=1.5)
    await phone.do("hang-up")
    call = await settled(shop, caller)
    answers = said(call, "agent")
    must("number 1 " in answers[1] and "number 12" not in answers[1], f"not cut: {answers}")
    must(answers[2] == "Of course. Three years.", f"the next answer: {answers}")
    must(call["quality"]["interruptions"] == 1, str(call["quality"]))
    world.ok(f"stopped after {len(answers[1])} of {len(''.join(long))} characters")


async def in_call_tools(world: World) -> None:
    """A question looked up in the business's notes, and a call back booked."""
    shop, caller = await the_shop(world), somebody()
    day = (datetime.now(IST) + timedelta(days=1)).date().isoformat()
    booking = {"callback_date": day, "callback_time": "16:00", "note": "about sofas"}
    await world.outside.post(
        "script",
        replies=[
            {"calls": [["search_knowledge", {"question": "How long is the sofa warranty?"}]]},
            "The frame has a warranty of three years.",
            {"calls": [["arrange_return_call", {**booking, "confirmed": "no"}]]},
            "Tomorrow at four in the afternoon, is that right?",
            {"calls": [["arrange_return_call", {**booking, "confirmed": "yes"}]]},
            "Done. We will call you tomorrow at four.",
        ],
    )
    phone = await ring(world, shop, caller)
    await phone.says("how long is the warranty")
    await phone.says("please call me tomorrow at four")
    await phone.says("yes")
    await phone.do("hang-up")
    asked = (await world.outside.seen())["asked"]
    answers = [
        part["functionResponse"]["response"]
        for turn in asked[-1]["contents"]
        for part in turn["parts"]
        if "functionResponse" in part
    ]
    must("three years" in str(answers[0]), f"the search found: {answers[0]}")
    world.ok("the note on warranty reached the agent")
    await settled(shop, caller)
    due = await shop.owner.ask("GET", "/v1/callbacks")
    due = due if isinstance(due, list) else due["items"]
    mine = [row for row in due if row["phone_e164"] == caller]
    at = datetime.fromisoformat(mine[0]["requested_at"]).astimezone(IST)
    must(len(mine) == 1 and at.strftime("%Y-%m-%d %H:%M") == f"{day} 16:00", str(mine))
    world.ok("the call back is on the client's list for the time agreed")


async def opting_out(world: World) -> None:
    """ "Do not call me again" reaches the do-not-call list, and the next dial is refused."""
    shop, caller = await the_shop(world), somebody()
    await world.outside.post(
        "script",
        replies=[
            {"calls": [["add_number_to_do_not_call", {"reason": "do not call me again"}]]},
            {"pieces": ["You are off our list. Goodbye."], "calls": [["end_call", {}]]},
        ],
    )
    phone = await ring(world, shop, caller)
    await phone.do("say", text="do not call me again", seconds=1)
    await phone.do("closes")
    listed = await shop.owner.ask("GET", "/v1/dnc")
    must(caller in str(listed), f"the list: {listed}")
    world.ok("on the list before the call was over, and the agent hung up after its goodbye")
    call = await settled(shop, caller)
    must(said(call, "agent")[-1].endswith("Goodbye."), str(call["transcript"]))
    _agent, _number = await calling_agent(world, shop)
    blocked = await shop.owner.ask(
        "POST", "/v1/one-calls", {"phone": caller, "agent_id": _agent, "reason": "a sofa"}
    )
    must(blocked["blocked_rule"] == "dnc", str(blocked))
    world.ok("a call to them is refused: " + blocked["blocked_reason"])


async def silence(world: World) -> None:
    """A caller who says nothing is asked once, then the line is closed."""
    shop, caller = await the_shop(world), somebody()
    manners = f"/v1/agents/{shop.agent}/call-handling"
    await shop.owner.ask(
        "PATCH",
        manners,
        {"nudge_after_seconds": 10, "nudge_count": 1, "end_after_silence_seconds": 15},
    )
    await line_takes(shop, "nudge_after_seconds", "10")
    await world.outside.post("script")
    phone = await ring(world, shop, caller)
    await phone.do("closes", limit_s=40)
    call = await settled(shop, caller)
    must(len(said(call, "agent")) == 2 and not said(call, "caller"), str(call["transcript"]))
    world.ok(f"asked {said(call, 'agent')[1]!r}, closed after {call['duration_s']} s")
    await shop.owner.ask("PATCH", manners, {"nudge_after_seconds": 0})


async def time_limit(world: World) -> None:
    """A call that reaches its longest is told goodbye and closed."""
    shop, caller = await new_shop(world), somebody()
    cap = {"max_call_duration_s": 60}
    await shop.owner.ask("PATCH", f"/v1/agents/{shop.agent}/call-cap", cap)
    await line_takes(shop, "max_call_duration_s", "60")
    await world.outside.post("script", replies=["Tell me more."] * 12)
    phone = await ring(world, shop, caller)
    for _ in range(12):
        if (await world.outside.line(phone.call))["over"]:
            break
        with contextlib.suppress(WalkError):
            await phone.says("I have a long story to tell you")
        await asyncio.sleep(2)
    await phone.do("closes", limit_s=70)
    call = await settled(shop, caller)
    must(50 <= call["duration_s"] <= 63, f"{call['duration_s']} s")
    must("end this call" in said(call, "agent")[-1], str(said(call, "agent")[-2:]))
    world.ok(f"closed at {call['duration_s']} s: {said(call, 'agent')[-1]}")
    await check_money(world, shop, call)


async def failures(world: World) -> None:
    """Each provider fails in turn: the caller always hears why, and the call is kept."""
    shop = await the_shop(world)
    opens = "We open at ten."
    sorry = "Sorry, there is a problem with our line. We have to end this call here."
    for name, script, last in (
        ("thinking fails once", {"replies": [{"status": 503}, opens]}, opens),
        ("thinking stays down", {"replies": [{"status": 503}] * 12}, sorry),
        ("hearing drops and comes back", {"drop_hearing": 1, "replies": [opens]}, opens),
        ("hearing stays down", {"refuse_hearing": True}, sorry),
        ("the voice stays down, the stand-in says goodbye", {"refuse_speech": True}, sorry),
    ):
        caller, ends = somebody(), last == sorry
        await world.outside.post("script", **script)
        line = await world.outside.post("ring", carrier="plivo", to=shop.e164, **{"from": caller})
        phone = Phone(world.outside, line["id"])
        with contextlib.suppress(WalkError):
            await phone.do("stops")
        for _ in range(3 if ends else 1):
            if (await world.outside.line(phone.call))["over"]:
                break
            with contextlib.suppress(WalkError):
                await phone.says(
                    "what time do you open", seconds=1.2, heard=2 if "drop_hearing" in script else 1
                )
        await phone.do("closes" if ends else "hang-up", limit_s=40)
        call = await settled(shop, caller)
        must(said(call, "agent")[-1].endswith(last), f"{name}: {call['transcript']}")
        heard = (await world.outside.line(phone.call))["heard_s"]
        world.ok(f"{name}: {heard} s of sound reached the caller")


async def hand_over(world: World) -> None:
    """The caller is put through to a person; then nobody picks up; each leg is paid for."""
    shop, staff = await new_shop(world), somebody()
    await on_duty(shop, staff, shop.agent)
    await person_takes_the_call(world, shop, staff)
    await caller_comes_back(world, shop, staff)


async def on_duty(shop: Client, staff: str, *agents: object) -> None:
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    saved = await shop.owner.ask(
        "PATCH",
        "/v1/business-profile",
        {
            "contacts": [{"label": "Ravi", "phone_e164": staff}],
            "hours": [{"day": day, "opens": "00:00", "closes": "23:59"} for day in days],
        },
    )
    members = [{"contact_id": saved["contacts"][0]["id"]}]
    for agent in agents:
        asked = {"enabled": True, "members": members}
        await shop.owner.ask("PUT", f"/v1/agents/{agent}/handoff", asked)


async def ask_for_a_person(
    world: World, shop: Client, staff: str, how: dict[str, Any], carrier: str, **at: str
) -> tuple[Phone, str]:
    await world.outside.post("people", **{staff: how})
    caller = somebody()
    sorry = "I am sorry, nobody is free. Shall we call you back?"
    put_through = {"calls": [["transfer_call_to_team", {}]]}
    await world.outside.post("script", replies=[put_through, sorry, "Okay, we will."])
    phone = await ring(world, shop, caller, carrier, **at)
    await phone.do("say", text="let me talk to a person")
    return phone, caller


async def person_takes_the_call(
    world: World, shop: Client, staff: str, carrier: str = "plivo", **at: str
) -> None:
    how = {"answers": "yes", "talks_s": 35}
    phone, caller = await ask_for_a_person(world, shop, staff, how, carrier, **at)
    await over(world, phone, 80)
    call = await settled(shop, caller)
    must(call["outcome_tag"] == "transferred", str(call["outcome_tag"]))
    await check_parts(world, shop, call, phone, person_s=35)


async def caller_comes_back(
    world: World,
    shop: Client,
    staff: str,
    carrier: str = "plivo",
    *,
    loop_stops: bool = False,
    **at: str,
) -> None:
    """Nobody picks up: the caller is with the agent again, on the same call. `loop_stops`: the
    loop they were on is told to leave while the person's phone rings."""
    how = {"answers": "busy", "rings_s": 12 if loop_stops else 3}
    phone, caller = await ask_for_a_person(world, shop, staff, how, carrier, **at)
    if loop_stops:
        was_on = [name for name in LOOPS if (await loop_facts(world, name))["calls"]]
        await phone.do("closes")
        host("kill -s TERM", *was_on)

    async def back() -> bool | None:
        return (await world.outside.line(phone.call))["streams"] == 2 or None

    await until("the caller came back", back, 30)
    # Their audio starts a new stream, so what they hear is counted from here.
    await phone.do("stops")
    asked = (await world.outside.seen())["asked"][-1]["contents"]
    told = [part["text"] for turn in asked for part in turn["parts"] if "text" in part]
    must("let me talk to a person" in told and "nobody picked up" in told[-1], str(told))
    await phone.says("yes, tomorrow at five")
    await phone.do("hang-up")
    call = await settled(shop, caller)
    agent = said(call, "agent")
    must(
        agent[-2:] == ["I am sorry, nobody is free. Shall we call you back?", "Okay, we will."],
        str(agent),
    )
    must(agent.count(agent[0]) == 1, f"the opening was said again: {agent}")
    must(said(call, "caller") == ["let me talk to a person", "yes, tomorrow at five"], str(call))
    times = [turn["start_ms"] for turn in call["transcript"]]
    must(times == sorted(times) and times[-1] < call["duration_s"] * 1000, str(times))
    made = await rows(shop.tenant, "SELECT count(*) FROM calls WHERE from_e164 = :p", p=caller)
    must(made[0][0] == 1, f"{made[0][0]} calls")
    booked = await rows(
        shop.tenant, "SELECT count(*) FROM scheduled_callbacks WHERE phone_e164 = :p", p=caller
    )
    must(booked[0][0] == 0, "a call-back nobody agreed was booked")
    if loop_stops:
        host("start", *was_on)
    world.ok("nobody picked up: back with the agent, one call and one transcript")
    await check_recording(world, shop, call)
    await check_parts(world, shop, call, phone, person_s=0)


async def check_parts(
    world: World, shop: Client, call: dict[str, Any], phone: Phone, *, person_s: int
) -> None:
    """The money of a call that was put through. The agent's minute has the caller's line in it;
    the line alone is what is left of the caller's leg while the agent is off it, and the person's
    own leg."""
    agent_s = round((await world.outside.line(phone.call))["with_agent_s"])
    whole = half_minutes(call["duration_s"])
    alone = whole - half_minutes(agent_s) + half_minutes(person_s)
    world.ok(f"the agent had {agent_s} s of {call['duration_s']}, the person {person_s}")
    await check_money(world, shop, call, agent_s=agent_s, line=alone)


async def one_call(world: World) -> None:
    """The client has one person called; another does not pick up and costs nothing."""
    shop = await the_shop(world)
    agent, _number = await calling_agent(world, shop)
    person = somebody()
    await world.outside.post("script", replies=["Thank you. See you on Saturday."])
    asked = {"agent_id": agent, "reason": "to confirm Saturday's delivery"}
    placed = await shop.owner.ask("POST", "/v1/one-calls", {"phone": person, **asked})
    must(placed["status"] == "queued", str(placed))
    phone = await rung(world, person)
    await phone.do("stops")
    await phone.says("yes, Saturday is fine")
    told = json.dumps((await world.outside.seen())["asked"][-1])
    must("to confirm Saturday's delivery" in told, "the agent is not told why it is calling")
    await phone.do("hang-up")
    call = await settled(shop, person)
    must(call["id"] == placed["call_id"], f"another call: {call['id']}")
    must(call["direction"] == "outbound" and call["status"] == "completed", str(call["status"]))
    must(said(call, "caller") == ["yes, Saturday is fine"], str(call["transcript"]))
    await check_money(world, shop, call)
    await check_recording(world, shop, call)

    absent = somebody()
    await world.outside.post("people", **{absent: {"answers": "no-answer", "rings_s": 3}})
    placed = await shop.owner.ask("POST", "/v1/one-calls", {"phone": absent, **asked})
    missed = await outcome_of(shop, placed["call_id"])
    must(missed["status"] == "no_answer", str(missed["status"]))
    spent = await rows(
        shop.tenant, "SELECT 1 FROM usage_events WHERE call_id = :c", c=placed["call_id"]
    )
    must(not spent, f"an unanswered call has usage: {spent}")
    world.ok("not picked up: no_answer, nothing charged")


async def campaign(world: World) -> None:
    """A campaign rings its list and finishes; who spoke and who did not is on its page."""
    shop = await new_shop(world)
    me, (agent, number) = shop.owner, await calling_agent(world, shop)
    await world.operator.ask(
        "POST",
        "/v1/ops/platform/tm-registration",
        {
            "status": "active",
            "tm_id": "WALK-TM",
            "registered_at": datetime.now(UTC).isoformat(),
            "reason": "walk",
        },
        confirm="record_tm_registration",
    )
    made = await me.ask(
        "POST",
        "/v1/campaigns",
        {
            "agent_id": agent,
            "name": "Sofa offer",
            "classification": "service",
            "number_id": number,
            "consent_provenance": {
                "source": "web_form_optin",
                "collected_at": (datetime.now(UTC) - timedelta(days=3)).isoformat(),
            },
            "main_task": "Tell them their sofa is ready to collect.",
        },
    )
    path = f"/v1/campaigns/{made['id']}"
    script = replace_opening("Hello, Asha from Walk Stores. Your sofa is ready to collect.")
    opened = (await me.ask("GET", f"{path}/workspace"))["script_digest"]
    await me.ask("PUT", f"{path}/script", {"script": script, "expected_digest": opened})
    here, absent = somebody(), somebody()
    await world.outside.post("people", **{absent: {"answers": "busy"}})
    listed = [{"phone": here, "name": "Ravi"}, {"phone": absent, "name": "Sita"}]
    await me.ask("POST", f"{path}/contacts", {"contacts": listed})
    check = await me.ask("GET", f"{path}/launch-check")
    must(check["ready"], f"launch-check: {check['blockers']}")
    await world.outside.post("script", replies=["Thank you. Come any time before nine."])
    await me.ask("POST", f"{path}/launch")
    phone = await rung(world, here)
    await phone.do("stops")
    await phone.says("I will come tomorrow")
    await phone.do("hang-up")
    call = await settled(shop, here)
    must("Ravi" in said(call, "agent")[0], str(call["transcript"]))
    await check_money(world, shop, call)

    async def both() -> dict[str, Any] | None:
        held = await me.ask("GET", path)
        return held if held["retries_waiting"] else None

    page = await until("the one who was busy waits for another try", both)
    must(page["contacts"] == {"connected": 1, "pending": 1}, str(page["contacts"]))
    world.ok("one was reached; the one who was busy is to be rung again")
    await me.ask("POST", f"{path}/stop")


async def trial(world: World) -> None:
    """A free-trial account tests its agent on a phone until its minutes are used up."""
    key, shared = "trial_caller_number", f"+9180{uuid.uuid4().int % 10**8:08d}"
    await world.outside.post("numbers", numbers=[shared])
    await set_config(world, key, shared)
    shop = await new_shop(world, funded="")
    await world.operator.ask(
        "POST",
        f"/v1/admin/tenants/{shop.tenant}/trial",
        {"days": 7, "reason": "walk", "free_minutes": 1},
        confirm=start_trial_confirmation(shop.tenant, 7),
    )
    mine, seconds = somebody(), 0
    ask = {"agent_id": str(shop.agent), "number": mine, "number_is_mine": True}
    for calls in range(1, 5):
        placed = await shop.owner.ask("POST", "/v1/trial/calls", ask)
        if placed["status"] == "blocked":
            break
        must(placed["caller_number"] == shared, f"rung from {placed['caller_number']}")
        phone = await rung(world, mine)
        await phone.do("stops")
        await asyncio.sleep(25)
        await phone.do("hang-up")
        seconds += (await outcome_of(shop, placed["call_id"]))["duration_s"]
        panel = await shop.owner.ask("GET", "/v1/trial")
        must(panel["calls_today"] == calls, f"{panel['calls_today']} calls today")
    must(placed["blocked_rule"] == "trial_minutes_used" and seconds >= 60, str(placed))
    entries = (await shop.owner.ask("GET", "/v1/billing/wallet/ledger"))["entries"]
    must(not entries, f"a trial call was charged: {entries}")
    world.ok(f"after {seconds} s of one free minute: {placed['blocked_reason']}")


async def exotel(world: World) -> None:
    """The same calls over the other phone company we are built for."""
    await set_config(world, "carrier", "exotel")
    try:
        shown = await world.operator.ask(
            "POST",
            f"/v1/ops/engine-setup/{ENGINE}/answer-address",
            confirm=f"show_answer_address:{ENGINE}",
        )
        shop, caller = await new_shop(world), somebody()
        await world.outside.post("script", replies=["We open at ten."])
        phone = await ring(world, shop, caller, "exotel", address=shown["address"])
        await phone.says("what time do you open")
        await phone.do("hang-up")
        call = await settled(shop, caller)
        must(said(call, "caller") == ["what time do you open"], str(call["transcript"]))
        world.ok("somebody rang in")
        await check_money(world, shop, call)
        await check_recording(world, shop, call)

        staff = somebody()
        await set_config(world, "exotel_flow_transfers", "true")
        agent, _number = await calling_agent(world, shop)
        await on_duty(shop, staff, shop.agent, agent)
        steps = {"address": shown["address"], "connect": shown["hand_over_address"]}
        await person_takes_the_call(world, shop, staff, "exotel", **steps)
        await caller_comes_back(world, shop, staff, "exotel", **steps)

        person = somebody()
        await world.outside.post("script", replies=["Thank you."])
        await shop.owner.ask(
            "POST", "/v1/one-calls", {"phone": person, "agent_id": agent, "reason": "a delivery"}
        )
        phone = await rung(world, person)
        await phone.do("stops")
        await phone.says("thank you")
        await phone.do("hang-up")
        call = await settled(shop, person)
        must(said(call, "caller") == ["thank you"], str(call["transcript"]))
        world.ok("somebody was rung, through the flow that can put them through")
        await check_money(world, shop, call)
    finally:
        await set_config(world, "exotel_flow_transfers", "false")
        await set_config(world, "carrier", "plivo")


def both_loops(world: World) -> Callable[[], Awaitable[bool | None]]:
    async def look() -> bool | None:
        with contextlib.suppress(httpx.HTTPError):
            return all([(await loop_facts(world, n))["status"] == "ok" for n in LOOPS]) or None
        return None

    return look


async def drain(world: World) -> None:
    """The loop is told to stop during a call: the call goes on, and the next one goes elsewhere."""
    shop, first, second = await the_shop(world), somebody(), somebody()
    await world.outside.post("script", replies=["We open at ten.", "Ten.", "Until nine."])
    phone = await ring(world, shop, first)
    on = [name for name in LOOPS if (await loop_facts(world, name))["calls"]]
    must(len(on) == 1, f"the call is on {on}")
    host("kill -s TERM", on[0])
    other = await ring(world, shop, second)
    await phone.says("what time do you open")
    await other.says("what time do you open")
    await other.do("hang-up")
    await phone.do("hang-up")
    for caller in (first, second):
        call = await settled(shop, caller)
        must(said(call, "caller") == ["what time do you open"], str(call["transcript"]))
        await check_recording(world, shop, call)
    host("start", on[0])
    world.ok(f"{on[0]} finished its call and left; the next call was on the other")
    await until("both loops are back", both_loops(world))
    shop, staff = await new_shop(world), somebody()
    await on_duty(shop, staff, shop.agent)
    await caller_comes_back(world, shop, staff, loop_stops=True)


#: Longer than the loop takes to have our API hold what was last said (`call._SO_FAR_EVERY_S`), and
#: shorter than the quiet after which the agent asks whether they are still there.
KEPT_S = 11
#: The stack's `DRAIN_SECONDS` (`scripts/walk_own_loop._loop_env`).
DRAIN_S = 60


async def is_on(world: World) -> str:
    """The loop process that has the one call there is."""
    on = [name for name in LOOPS if (await loop_facts(world, name))["calls"]]
    must(len(on) == 1, f"the call is on {on}")
    return on[0]


async def dies(world: World) -> str:
    """The process that has the call is killed, without a moment to say so."""
    await asyncio.sleep(KEPT_S)
    name = await is_on(world)
    host("kill -s KILL", name)
    return name


async def comes_round(world: World, *names: str) -> None:
    for name in names:
        host("start", name)
    await until("both loops are back", both_loops(world))


async def connected_again(world: World, phone: Phone, *words: str) -> None:
    """They are on a second stream, and the agent is told what happened and what was said."""

    async def again() -> bool | None:
        return (await world.outside.line(phone.call))["streams"] == 2 or None

    await until("the caller was connected again", again, 40)
    await phone.do("stops")
    asked = (await world.outside.seen())["asked"][-1]["contents"]
    told = [part["text"] for turn in asked for part in turn["parts"] if "text" in part]
    must("The line to this person broke" in told[-1], f"not told why: {told[-1]}")
    must(all(word in told for word in words), f"not told what was said: {told}")


async def is_one_call(shop: Client, call: dict[str, Any], person: str, words: list[str]) -> None:
    """One row, one transcript in order, and nothing begun again."""
    must(said(call, "caller") == words, f"the caller said: {said(call, 'caller')}")
    agent = said(call, "agent")
    must(agent.count(agent[0]) == 1, f"the opening was said again: {agent}")
    times = [turn["start_ms"] for turn in call["transcript"]]
    must(times == sorted(times) and times[-1] < call["duration_s"] * 1000, str(times))
    held = await rows(
        shop.tenant, "SELECT count(*) FROM calls WHERE :p IN (from_e164, to_e164)", p=person
    )
    must(held[0][0] == 1, f"{held[0][0]} calls")


async def settled_unreported(
    world: World, shop: Client, phone: Phone, person: str
) -> dict[str, Any]:
    """A call whose loop is never heard of again is left 15 minutes for its report. The walk does
    not wait for them: it moves the call's clock back, and the sweep does the rest."""

    async def told() -> bool | None:
        ended = await rows(
            shop.tenant,
            "UPDATE voice_calls SET carrier_over_at = carrier_over_at - interval '16 minutes', "
            "created_at = created_at - interval '20 minutes' "
            "WHERE carrier_call_id = :call AND carrier_over_at > now() - interval '5 minutes' "
            "RETURNING id",
            call=phone.call,
        )
        return True if ended else None

    await until("the phone company said the call is over", told)
    return await settled(shop, person, limit_s=240)


async def lost_caller(world: World) -> None:
    """The loop dies during a call on Plivo: the caller has the agent again, once, on one call."""
    shop, caller = await new_shop(world), somebody()
    blank: dict[str, list[Any]] = {
        name: [] for name in ("preferred_time", "other_number", "language", "notes")
    }
    sorry = "I am sorry, the line broke. We are open until nine."
    await world.outside.post(
        "script",
        replies=["We open at ten in the morning.", sorry, "See you on Saturday, Lakshmi."],
        fields={
            "name": "Lakshmi",
            "need": "to see sofas",
            "evidence": {**blank, "name": [5], "need": [5]},
            "summary": "Lakshmi asked when the shop opens and will come on Saturday.",
        },
    )
    phone = await ring(world, shop, caller)
    words = ["what time do you open", "my name is Lakshmi, I will come on Saturday to see sofas"]
    await phone.says(words[0])
    died = await dies(world)
    await connected_again(world, phone, words[0], "We open at ten in the morning.")
    await phone.says(words[1])
    await phone.do("hang-up")
    call = await settled(shop, caller)
    await is_one_call(shop, call, caller, words)
    must(sorry in said(call, "agent"), str(call["transcript"]))
    leads = (await shop.owner.ask("GET", "/v1/leads"))["items"]
    must([(x["phone_e164"], x["name"]) for x in leads] == [(caller, "Lakshmi")], str(leads))
    world.ok(f"{died} died: on with the other, one call, one transcript and one lead")
    await check_money(world, shop, call)
    await check_recording(world, shop, call)
    await comes_round(world, died)

    again = somebody()
    await world.outside.post("script", replies=["We open at ten.", sorry, "On Sunday too."])
    phone = await ring(world, shop, again)
    await phone.says(words[0])
    died = await dies(world)
    await connected_again(world, phone, words[0])
    # There is a loop with room, so what follows is our own rule and not for want of one.
    await comes_round(world, died)
    await phone.says("and on Sunday")
    second = await dies(world)
    await over(world, phone, 40)
    line = await world.outside.line(phone.call)
    must(line["streams"] == 2 and line["heard"] == [NOT_TAKEN_MESSAGE], str(line))
    await comes_round(world, second)
    call = await settled_unreported(world, shop, phone, again)
    await is_one_call(shop, call, again, [words[0], "and on Sunday"])
    must("On Sunday too." in said(call, "agent"), f"lost with it: {call['transcript']}")
    world.ok("lost a second time, they heard our sentence, and what had been said is kept")
    await check_money(world, shop, call)


async def lost_on_exotel(world: World) -> None:
    """The loop dies during a call on Exotel: the business's phone rings, else the agent is back."""
    await set_config(world, "carrier", "exotel")
    try:
        shown = await world.operator.ask(
            "POST",
            f"/v1/ops/engine-setup/{ENGINE}/answer-address",
            confirm=f"show_answer_address:{ENGINE}",
        )
        steps = {"address": shown["address"], "connect": shown["hand_over_address"]}
        shop, mine, caller = await new_shop(world), somebody(), somebody()
        await shop.owner.ask("PUT", "/v1/healer/fallback-phone", {"phone_e164": mine})
        words = ["what time do you open", "at five please"]

        await world.outside.post("people", **{mine: {"answers": "yes", "talks_s": 45}})
        await world.outside.post("script", replies=["We open at ten."])
        phone = await ring(world, shop, caller, "exotel", **steps)
        await phone.says(words[0])
        died = await dies(world)
        await over(world, phone, 80)
        line = await world.outside.line(phone.call)
        must(line["rung"] == [mine.lstrip("+")] and line["streams"] == 1, str(line))
        await comes_round(world, died)
        call = await settled_unreported(world, shop, phone, caller)
        await is_one_call(shop, call, caller, words[:1])
        with_agent = line["with_agent_s"]
        must(abs(call["duration_s"] - with_agent) <= 5, f"{call['duration_s']} s, {with_agent}")
        world.ok(f"their own phone took the caller; {call['duration_s']} of {line['seconds']} s")
        # Both phones after our loop: what was left of the caller's line, and the business's own.
        ours = half_minutes(round(with_agent))
        alone = half_minutes(round(line["seconds"])) - ours + half_minutes(45)
        await check_money(world, shop, call, line=alone)

        back = somebody()
        sorry = "I am sorry, the line broke. Shall we call you?"
        await world.outside.post("people", **{mine: {"answers": "busy", "rings_s": 5}})
        await world.outside.post("script", replies=["We open at ten.", sorry, "Okay, at five."])
        phone = await ring(world, shop, back, "exotel", **steps)
        await phone.says(words[0])
        died = await dies(world)
        await connected_again(world, phone, words[0])
        await phone.says(words[1])
        await phone.do("hang-up")
        call = await settled(shop, back)
        await is_one_call(shop, call, back, words)
        world.ok("nobody there: back with the agent on the same call")
        await check_money(world, shop, call)
        await comes_round(world, died)
    finally:
        await set_config(world, "carrier", "plivo")


async def long_drain(world: World) -> None:
    """The loop is told to stop, and a call outlasts its patience: the other loop has the caller."""
    shop, caller = await the_shop(world), somebody()
    await world.outside.post("script", replies=["Yes, we have that one."] * 30)
    phone = await ring(world, shop, caller)
    name = await is_on(world)
    host("kill -s TERM", name)
    told = asyncio.get_running_loop().time()
    words: list[str] = []
    # Enough of a pause at the end to be moved in, and never so much that the agent asks after them.
    while asyncio.get_running_loop().time() - told < DRAIN_S - 12:
        words.append(f"do you have number {len(words) + 1}")
        await phone.says(words[-1])
        await asyncio.sleep(3)
    must((await world.outside.line(phone.call))["streams"] == 1, "cut off before its time")
    await connected_again(world, phone, *words)
    words.append("thank you, that is all")
    await phone.says(words[-1])
    await phone.do("hang-up")
    call = await settled(shop, caller)
    await is_one_call(shop, call, caller, words)
    goodbye = voice_lines.said("trouble", "en-IN").text
    must(all(goodbye not in line for line in said(call, "agent")), "a goodbye was said")
    world.ok(f"{name} stopped with the caller on: they went on with the other")
    await check_money(world, shop, call)
    await check_recording(world, shop, call)
    await comes_round(world, name)


async def lost_person(world: World) -> None:
    """The loop dies while it talks to somebody we rang: connected again, and not rung again."""
    shop, person, mine = await new_shop(world), somebody(), somebody()
    agent, _number = await calling_agent(world, shop)
    await shop.owner.ask("PUT", "/v1/healer/fallback-phone", {"phone_e164": mine})
    words = ["yes, this is a good time", "Saturday is fine"]
    sorry = "I am sorry, the line broke. We can deliver on Saturday."
    await world.outside.post(
        "script", replies=["It is about your delivery.", sorry, "Thank you. Goodbye."]
    )
    placed = await shop.owner.ask(
        "POST", "/v1/one-calls", {"phone": person, "agent_id": agent, "reason": "a delivery"}
    )
    phone = await rung(world, person)
    await phone.do("stops")
    await phone.says(words[0])
    died = await dies(world)
    await connected_again(world, phone, words[0])
    await phone.says(words[1])
    await phone.do("hang-up")
    call = await settled(shop, person)
    must(call["id"] == placed["call_id"] and call["direction"] == "outbound", str(call["id"]))
    await is_one_call(shop, call, person, words)
    mine_rung = [line for line in await world.outside.lines() if mine.lstrip("+") in line["rung"]]
    dialled = [line for line in await world.outside.lines() if line["person"] == person]
    must(not mine_rung and len(dialled) == 1, f"rung: {mine_rung} {dialled}")
    world.ok("on with the other loop: one dial, one call")
    await check_money(world, shop, call)
    await check_recording(world, shop, call)
    await comes_round(world, died)


async def api_down(world: World) -> None:
    """Our API is away when a call starts, and when one ends: nothing is lost."""
    shop, early, late = await the_shop(world), somebody(), somebody()
    await world.outside.post("script", replies=["We open at ten."])
    phone = await ring(world, shop, late)
    await phone.says("what time do you open")
    host("stop", "api")
    try:
        await phone.do("hang-up")
        line = await world.outside.post("ring", carrier="plivo", to=shop.e164, **{"from": early})
        started = Phone(world.outside, line["id"])
        await over(world, started, 40)
    finally:
        host("start", "api")
    call = await settled(shop, late, limit_s=200)
    must(said(call, "caller") == ["what time do you open"], str(call["transcript"]))
    world.ok("the call that ended while it was away is whole")
    await check_money(world, shop, call)
    await check_recording(world, shop, call)

    async def missed() -> str | None:
        found = await rows(
            shop.tenant, "SELECT id, status FROM calls WHERE from_e164 = :p", p=early
        )
        return str(found[0][0]) if found and found[0][1] == "failed" else None

    page = await shop.owner.ask(
        "GET", f"/v1/calls/{await until('the missed call is kept', missed)}"
    )
    must(page["caller_e164"] == early and page["lead_id"] is not None, str(page))
    world.ok("the one that could not start is on the client's list, with the caller's number")


async def reading_is(standing: str) -> None:
    """What ringing phones go by has been read since the loops changed."""

    async def look() -> bool | None:
        kept = await kept_reading()
        return True if kept is not None and kept.standing == standing else None

    await until(f"our loop is read as {standing}", look, 45)


async def not_taken(world: World, shop: Client, why: str | None) -> dict[str, Any]:
    """Somebody rings while our loop takes nobody. What their phone company did with them."""
    caller = somebody()
    line = await world.outside.post("ring", carrier="plivo", to=shop.e164, **{"from": caller})

    async def ended() -> dict[str, Any] | None:
        held = next(one for one in await world.outside.lines() if one["id"] == line["id"])
        return dict(held) if held["over"] else None

    done = await until("the call was over", ended, 60)

    async def missed() -> str | None:
        found = await rows(
            shop.tenant,
            "SELECT c.id FROM calls c JOIN voice_calls v ON v.id = c.id "
            "WHERE c.from_e164 = :p AND c.status = ANY(:missed) "
            "AND (CAST(:why AS text) IS NULL OR v.cause = :why)",
            p=caller,
            missed=["failed", "busy", "no_answer"],
            why=why,
        )
        return str(found[0][0]) if found else None

    call = await until("the caller is on the client's list", missed)
    page = await shop.owner.ask("GET", f"/v1/calls/{call}")
    must(page["caller_e164"] == caller, str(page))
    billed = await rows(
        shop.tenant,
        "SELECT count(*) FROM usage_events WHERE call_id = :c AND qty > 0",
        c=call,
    )
    must(int(billed[0][0]) == 0, f"charged for a call nobody of ours took: {billed}")
    return dict(done)


async def loop_down(world: World) -> None:
    """Our loop is gone: callers hear a busy line or ring the business's phone, and nobody is
    rung by us."""
    shop = await new_shop(world)
    for name in LOOPS:
        host("stop", name)
    try:
        await reading_is("down")
        line = await not_taken(world, shop, "loop_down")
        must(line["heard"] == ["busy"] and not line["streams"], str(line))
        world.ok("a busy line at once, and the caller is on the client's list, uncharged")
        mine = somebody()
        await shop.owner.ask("PUT", "/v1/healer/fallback-phone", {"phone_e164": mine})
        line = await not_taken(world, shop, "loop_down")
        must(line["rung"] == [mine.lstrip("+")], str(line))
        world.ok("with a phone of their own, it rang there")
    finally:
        for name in LOOPS:
            host("start", name)
    await until("both loops are back", both_loops(world))
    await reading_is("takes_calls")


async def loop_full(world: World) -> None:
    """Our loop has no room: one caller is refused after the phone company answered, the next hears
    a busy line, and the calls that are on go on."""
    shop = await new_shop(world)
    host("stop", LOOPS[1])
    try:
        most = int((await loop_facts(world, LOOPS[0]))["max_calls"])
        on = [await ring(world, shop, somebody()) for _ in range(most)]
        line = await not_taken(world, shop, None)
        must(line["heard"] in ([NOT_TAKEN_MESSAGE], ["busy"]), f"they heard {line['heard']}")
        world.ok(f"the caller after the last place heard: {line['heard'][0]}")
        await reading_is("full")
        line = await not_taken(world, shop, "loop_full")
        must(line["heard"] == ["busy"], str(line))
        world.ok("the next one heard a busy line")
        for phone in on:
            await phone.do("hang-up")
        await reading_is("takes_calls")
    finally:
        host("start", LOOPS[1])
    await until("both loops are back", both_loops(world))


PARTS: dict[str, Callable[[World], Awaitable[None]]] = {
    "inbound": inbound,
    "interruption": interruption,
    "tools": in_call_tools,
    "opt-out": opting_out,
    "silence": silence,
    "time-limit": time_limit,
    "failures": failures,
    "hand-over": hand_over,
    "one-call": one_call,
    "campaign": campaign,
    "trial": trial,
    "exotel": exotel,
    "drain": drain,
    "lost-caller": lost_caller,
    "lost-exotel": lost_on_exotel,
    "long-drain": long_drain,
    "lost-person": lost_person,
    "loop-down": loop_down,
    "loop-full": loop_full,
    "api-down": api_down,
}


#: Parts that have somebody rung, which a client may do only between these IST hours.
PLACES_CALLS = frozenset({"opt-out", "one-call", "campaign", "trial", "exotel", "lost-person"})
CALLING_HOURS = range(9, 21)


async def main(wanted: list[str]) -> int:
    async with httpx.AsyncClient(timeout=60) as http:
        operator = uuid.uuid4()
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                    "VALUES (:id, 'Walk', 'superadmin', now(), now())"
                ),
                {"id": operator},
            )
        world = World(Person(f"dev:admin:{operator}", http), Outside(http), http)
        failed: list[str] = []
        skipped: list[str] = []
        for name, part in {"set-up": set_up_platform, **PARTS}.items():
            if wanted and name not in ("set-up", *wanted):
                continue
            print(f"{name}: {(part.__doc__ or '').splitlines()[0]}", flush=True)
            if name in PLACES_CALLS and datetime.now(IST).hour not in CALLING_HOURS:
                skipped.append(name)
                continue
            try:
                await part(world)
            except Exception as exc:
                failed.append(name)
                print(f"    FAILED  {exc}", flush=True)
                if not isinstance(exc, WalkError):
                    traceback.print_exc(limit=3, file=sys.stdout)
                if name == "set-up":
                    break
        strangers = (await world.outside.seen())["strangers"]
        if strangers:
            failed.append("strangers")
            print(f"requests nobody answers: {sorted(set(strangers))}")
        if skipped:
            print(f"\nNOT WALKED, calls are placed from 09:00 to 21:00 IST: {', '.join(skipped)}")
        print(f"\nfailed: {', '.join(failed)}" if failed else "\nevery part walked passed")
        return len(failed)


if __name__ == "__main__":
    if "--list" in sys.argv:
        for part_name, part_of_walk in PARTS.items():
            print(f"{part_name}: {(part_of_walk.__doc__ or '').splitlines()[0]}")
        sys.exit(0)
    sys.exit(1 if asyncio.run(main(sys.argv[1:])) else 0)
