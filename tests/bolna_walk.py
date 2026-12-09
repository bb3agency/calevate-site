"""The walk `scripts/walk_bolna.py` runs: whole phone calls on Bolna, from the button a client or
an operator presses to the rows and the money they leave.

Nothing of ours is called in this process but the fixtures that give a client its paperwork. A
call is made by asking the running API, or by somebody ringing a number at the stand-in for Bolna
(`tests/engine_subjects/bolna_stand.py`); what came of it is read from the API as the client sees
it and from the ledger as it was written.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

import httpx
from apps.api.admin.engine_workspace_routes import (
    buy_number_confirmation,
    release_number_confirmation,
)
from apps.api.admin.routes import provision_number_confirmation
from apps.api.billing.plans import IST
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ops.engine_minute_routes import engine_minute_confirmation
from apps.api.ops.in_call_data_use_routes import attest_confirmation as data_use_confirmation
from apps.api.ops.model_price_routes import attest_confirmation as model_confirmation
from apps.api.ops.model_price_routes import tts_attest_confirmation
from apps.api.ops.secret_routes import secret_confirmation
from apps.workers.settings import BulkWorkerSettings, WorkerSettings
from arq import create_pool
from calevate_shared.call_script import CallScript
from sqlalchemy import text
from tests.conftest import (
    accept_agreements,
    business_contact,
    create_org_with_receptionist,
    declare_calling_numbers_for_tests,
    fund_wallet,
    verify_kyc_and_pledge_for_tests,
)

ENGINE: Final = "bolna"
API: Final = os.environ.get("API", "http://api:8000")
BOLNA: Final = os.environ.get("BOLNA", "http://bolna:9000")


class Fault(AssertionError):  # noqa: N818
    """Something the walk expected did not happen."""


def must(held: object, said: str) -> None:
    if not held:
        raise Fault(said)


@dataclass
class Person:
    """Somebody signed in, at the API's public address."""

    token: str
    http: httpx.AsyncClient

    async def ask(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        confirm: str = "",
        key: str = "",
        wanted: int = 0,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        if confirm:
            headers["X-Confirm-Action"] = confirm
        if key:
            headers["Idempotency-Key"] = key
        answered = await self.http.request(method, f"{API}{path}", json=body, headers=headers)
        if wanted and answered.status_code == wanted:
            return answered.json()
        if wanted or not answered.is_success:
            raise Fault(f"{method} {path}: {answered.status_code} {answered.text[:600]}")
        return answered.json() if answered.content else None


@dataclass
class Bolna:
    """The controls of the stand-in for Bolna."""

    http: httpx.AsyncClient

    async def post(self, path: str, **body: Any) -> dict[str, Any]:
        answered = await self.http.post(f"{BOLNA}/control/{path}", json=body, timeout=120)
        if not answered.is_success:
            raise Fault(f"{path}: {answered.status_code} {answered.text[:600]}")
        return dict(answered.json())

    async def state(self) -> dict[str, Any]:
        return dict((await self.http.get(f"{BOLNA}/control/state")).json())


@dataclass
class World:
    operator: Person
    bolna: Bolna
    http: httpx.AsyncClient

    def ok(self, said: str) -> None:
        print(f"    ok  {said}", flush=True)


@dataclass
class Client:
    tenant: UUID
    agent: UUID
    owner: Person


async def until[T](what: str, look: Callable[[], Awaitable[T | None]], limit_s: float = 60) -> T:
    """`look` until it finds something."""
    for _ in range(int(limit_s * 2)):
        found = await look()
        if found is not None:
            return found
        await asyncio.sleep(0.5)
    raise Fault(f"never happened: {what}")


async def rows(tenant: UUID, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(tenant) as session:
        return list((await session.execute(text(sql), params)).all())


def host(act: str, *names: str) -> None:
    """Have the host do something to a container (`scripts/walk_own_loop.walk`)."""
    for name in names:
        print(f"@docker {act} {name}", flush=True)
        sys.stdin.readline()


# --- a deployment ready to take calls -----------------------------------------------------------

VOICES = {"te-IN": ""}


async def set_up_platform(world: World) -> None:
    """What an operator does once, on the screens `runbooks/engine-switch.md` walks through."""
    ops, note = world.operator, "walk: the quote in the drawer"
    for key in ("bolna_api_key", "sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        await ops.ask(
            "PUT",
            f"/v1/ops/secrets/{key}",
            {"value": "walk-" + key.replace("_", "-"), "reason": note},
            confirm=secret_confirmation(key),
        )
    for rate_key, inr in (("studio", "3.90"), ("byok_llm_voice", "2.10"), ("carrier", "0.38")):
        await ops.ask(
            "POST",
            f"/v1/ops/engine-minute-prices/{ENGINE}/{rate_key}",
            {"inr_per_min": inr, "source_note": note},
            confirm=engine_minute_confirmation(ENGINE, rate_key),
        )
    model = get_settings().thinnest_own_model_default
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

    async def in_place() -> bool | None:
        held = (await world.bolna.state())["providers"]
        return True if held == ["CARTESIA", "GOOGLE", "SARVAM"] else None

    await until("our three keys are in Bolna's account", in_place)
    # A process reads a key saved in the console within seconds; nothing is restarted.
    await asyncio.sleep(5)
    world.ok("the keys saved in the console are in Bolna's account")
    found = await ops.ask("POST", f"/v1/ops/engine-setup/{ENGINE}/voices/refresh")
    for language in VOICES:
        voice = next(v for v in found["voices"] if v["language"] in (language, None))
        VOICES[language] = voice["voice_id"]
        await ops.ask(
            "PUT",
            f"/v1/ops/engine-setup/{ENGINE}/voices",
            {"voice_id": voice["voice_id"], "offered": True},
        )
    await world.bolna.post("set", model_fields=READ)
    checked = await ops.ask("POST", f"/v1/ops/engine-setup/{ENGINE}/check")
    for result in checked["results"]:
        must(result["ok"], f"Check now: {result}")
        world.ok(f"{result['label']}: {result['said']}")
    # A worker reads the prices saved in the console twice a minute, and a call it settles before
    # that has no cost (`runbooks/bolna.md`, set-up).
    await asyncio.sleep(35)


async def new_client(world: World, name: str, *, funded: str = "10000.00") -> Client:
    """A client with its paperwork done, a receptionist to dress, and its owner signed in."""
    created = await create_org_with_receptionist(
        name=name,
        slug=f"walk-{uuid.uuid4().hex[:10]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
        language="te-IN",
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


async def give_number(world: World, client: Client, *, direction: str = "both") -> tuple[str, str]:
    """A number our phone company already rents us, recorded for the client. (id, e164)"""
    e164 = f"+9180{uuid.uuid4().int % 10**8:08d}"
    await world.bolna.post("set", numbers=[e164])
    held = await world.operator.ask(
        "POST",
        f"/v1/admin/tenants/{client.tenant}/numbers",
        {"e164": e164, "series": "standard", "provider": ENGINE, "direction": direction},
        confirm=provision_number_confirmation(client.tenant),
    )
    return str(held["id"]), e164


async def settled(client: Client, person: str, *, limit_s: float = 90) -> dict[str, Any]:
    """The newest call with this person, as the client's screen shows it, once all the work
    after a call is done."""

    async def look() -> str | None:
        found = await rows(
            client.tenant,
            "SELECT id FROM calls WHERE :p IN (from_e164, to_e164) AND summary IS NOT NULL "
            "AND ended_at IS NOT NULL ORDER BY created_at DESC LIMIT 1",
            p=person,
        )
        return str(found[0][0]) if found else None

    call = await until(f"the call with {person[-4:]} was settled and read", look, limit_s)
    return dict(await client.owner.ask("GET", f"/v1/calls/{call}"))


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


async def open_line(world: World, client: Client) -> tuple[str, str]:
    """An inbound line published on Bolna with a number on it. (line id, e164)"""
    made = await client.owner.ask(
        "POST", "/v1/inbound-lines", {"agent_id": str(client.agent), "name": "Front desk"}
    )
    await client.owner.ask(
        "PATCH", f"/v1/agents/{client.agent}", {"engine_voice_id": VOICES["te-IN"]}
    )
    saved = await client.owner.ask(
        "PUT",
        f"/v1/inbound-lines/{made['id']}/script",
        {"script": SCRIPT.model_dump(mode="json"), "expected_version": made["version"]},
    )
    must(saved["live"], f"the line is not live: {saved}")
    for note in NOTES:
        await client.owner.ask("POST", "/v1/kb/sources", note)

    async def known() -> bool | None:
        held = (await client.owner.ask("GET", "/v1/kb/notes"))["notes"]
        return True if all(note["state"] == "in_use" for note in held) else None

    await until("the business's notes were read in", known)
    await client.owner.ask("POST", f"/v1/agents/{client.agent}/activate")
    number_id, e164 = await give_number(world, client)
    await client.owner.ask(
        "POST", f"/v1/inbound-lines/{made['id']}/numbers", {"number_id": number_id}
    )
    return str(made["id"]), e164


TRANSCRIPT = (
    "assistant: Namaste, Walk Stores. How can I help you today?\n"
    "user: My name is Lakshmi, what time do you open?\n"
    "assistant: We are open from ten in the morning.\n"
    "user: I will come tomorrow. My other number is 9876543210.\n"
)
READ = {
    "name": "Lakshmi",
    "evidence": {"name": [2]},
    "summary": "Asked about the opening hours.",
}


async def tick(job: str) -> None:
    """Run one of the workers' scheduled jobs now, in the worker, instead of at its hour, and
    wait until it has run."""
    for settings in (WorkerSettings, BulkWorkerSettings):
        found = [c for c in settings.cron_jobs if c.name.endswith(job)]
        if found:
            pool = await create_pool(settings.redis_settings)
            queued = await pool.enqueue_job(found[0].name, _queue_name=settings.queue_name)
            must(queued, f"{job} was not queued")

            async def ran(held: Any = queued) -> bool | None:
                # Its arguments go when it has run. Its "in progress" mark outlives it by a minute.
                return True if await held.info() is None else None

            await until(f"{job} ran", ran, 240)
            await pool.aclose()
            return
    raise Fault(f"no scheduled job is called {job}")


async def hurry(job: str) -> None:
    """Run a job that is waiting to be tried again now, instead of when its wait is over."""
    for settings in (WorkerSettings, BulkWorkerSettings):
        pool = await create_pool(settings.redis_settings)
        for member in await pool.zrange(settings.queue_name, 0, -1):
            if member.startswith(f"{job}:".encode()):
                await pool.zadd(settings.queue_name, {member: int(time.time() * 1000)}, xx=True)
        await pool.aclose()


async def ledger(client: Client, call: str) -> dict[str, tuple[Decimal, Decimal | None]]:
    """What the call used and what we paid for a unit of it."""
    found = await rows(
        client.tenant,
        "SELECT unit_type, qty, unit_cost_paid FROM usage_events WHERE call_id = :c",
        c=call,
    )
    must(len({row[0] for row in found}) == len(found), f"a unit was metered twice: {found}")
    return {row[0]: (row[1], row[2]) for row in found}


async def charged(client: Client, call: str) -> Decimal:
    """What the client paid for the call, as its wallet screen lists it."""
    entries = (await client.owner.ask("GET", "/v1/billing/wallet/ledger"))["entries"]
    return -sum((Decimal(e["delta_inr"]) for e in entries if e["ref"] == call), Decimal(0))


def same(what: str, found: object, wanted: object) -> None:
    must(found == wanted, f"{what}: {found!r}, not {wanted!r}")


# --- the walk -----------------------------------------------------------------------------------


async def inbound(world: World) -> None:
    """A line is rung and answered; its recording, words, lead and money are read back."""
    client = await new_client(world, "Walk Stores")
    _line, e164 = await open_line(world, client)
    world.ok("a line is published, its notes are in the agent, and its number reaches it")
    rung = await world.bolna.post("ring", number=e164, caller="+919876500001")
    must(rung["told"] and "today" in rung["told"], f"the caller was not looked up: {rung}")
    call_id = rung["call"]
    found = await world.bolna.post(
        f"calls/{call_id}/tool", name="search_knowledge", values={"question": "opening hours"}
    )
    must("10 in the morning" in json.dumps(found), f"the notes were not read: {found}")
    world.ok("the agent reads the business's notes during the call")
    await world.bolna.post(f"calls/{call_id}/finish", transcript=TRANSCRIPT)
    same("a delivery", (await world.bolna.post(f"calls/{call_id}/deliver"))["answer"], 202)
    call = await settled(client, "+919876500001")
    same("seconds", call["duration_s"], 92)
    must("Lakshmi" in json.dumps(call["captured"]), f"the name was not read: {call['captured']}")
    must("9876543210" not in json.dumps(call["transcript"]), "a number was left in the words")
    must(call["has_recording"], "the recording was not copied")
    world.ok("the call, its words without the number in them, and our own copy of the recording")
    leads = (await client.owner.ask("GET", "/v1/leads"))["items"]
    named = [(lead["name"], lead["phone_e164"]) for lead in leads]
    same("leads", named, [("Lakshmi", "+919876500001")])
    # 92 seconds are two of Bolna's minutes: 2 x 3.90 = 7.80 for voice, hearing, fee and line,
    # recorded as the cost of one of 1.5333 minutes. Our model at 95 rupees a dollar: 1,100 new
    # words-in tokens at $0.10 a million, 3,000 cached at $0.025, 120 out at $0.40.
    used = await ledger(client, call["id"])
    same("the minute", used["platform_min"], (Decimal("1.5333"), Decimal("5.0871")))
    same("tokens in", used["llm_ktok_in"], (Decimal("1.1000"), Decimal("0.0095")))
    same("tokens cached", used["llm_10ktok_cached_in"], (Decimal("0.3000"), Decimal("0.0238")))
    same("tokens out", used["llm_ktok_out"], (Decimal("0.1200"), Decimal("0.0380")))
    # The client pays 4.50 a minute, for two.
    same("the client paid", await charged(client, call["id"]), Decimal("9.00"))
    world.ok("7.80 of cost, our model's tokens, and 9.00 from the client's wallet")


async def ready_to_dial(world: World, client: Client) -> str:
    """The client's agent, published and allowed to ring people, with a number. (e164)"""
    _line, e164 = await open_line(world, client)
    await verify_kyc_and_pledge_for_tests(client.tenant)
    await declare_calling_numbers_for_tests(client.tenant, client.agent)
    return e164


async def placed(world: World, to: str) -> str:
    """The newest execution Bolna made for this person."""

    async def look() -> str | None:
        calls = (await world.bolna.state())["calls"]
        return next((i for i in reversed(calls) if calls[i]["user_number"] == to), None)

    return await until(f"a call to {to[-4:]} was placed", look, 90)


async def outbound(world: World) -> None:
    """One person is called from the dashboard: the number, the words and the results."""
    client = await new_client(world, "Walk Motors")
    e164 = await ready_to_dial(world, client)
    asked = {
        "phone": "+919876500002",
        "name": "Ravi",
        "agent_id": str(client.agent),
        "reason": "To ask whether the sofa arrived.",
    }
    for _ in range(2):
        # The same press sent twice is one call.
        made = await client.owner.ask("POST", "/v1/one-calls", asked, key="walk-one-call")
    same("the press", made["status"], "queued")
    call = await placed(world, "+919876500002")
    state = await world.bolna.state()
    dials = [
        body for method, path, body in state["requests"] if (method, path) == ("POST", "/call")
    ]
    mine = [body for body in dials if body["recipient_phone_number"] == "+919876500002"]
    same("calls placed", len(mine), 1)
    same("the number it rings from", mine[0]["from_phone_number"], e164)
    told = mine[0]["user_data"]
    same(
        "what the agent knows", (told["lead_name"], told["call_reason"]), ("Ravi", asked["reason"])
    )
    must("Walk Motors" in told["first_words"], f"the first words: {told['first_words']}")
    for status in ("initiated", "ringing", "in-progress"):
        await world.bolna.post(f"calls/{call}/change", status=status)
        await world.bolna.post(f"calls/{call}/deliver")
    same("while it runs", (await call_row(client, "+919876500002"))["live_state"], "live")
    await world.bolna.post(f"calls/{call}/finish", conversation_duration=60.4)
    await world.bolna.post(f"calls/{call}/deliver")
    done = await settled(client, "+919876500002")
    same("the same call", done["id"], made["call_id"])
    same("seconds", done["duration_s"], 61)
    # 60.4 seconds run into a second minute: 2 x 3.90 over 1.0167 minutes.
    used = await ledger(client, done["id"])
    same("the minute", used["platform_min"], (Decimal("1.0167"), Decimal("7.6719")))
    # And into a third half minute: 1.5 x 4.50.
    same("the client paid", await charged(client, done["id"]), Decimal("6.75"))
    world.ok("one call for two presses, from the client's number, and what it cost")


async def call_row(client: Client, person: str) -> dict[str, Any]:
    """The newest call with this person as the calls screen lists it."""
    listed = await client.owner.ask("GET", "/v1/calls")
    return next((c for c in listed if c["caller_e164"] == person), {})


async def deliveries(world: World) -> None:
    """Bolna's events twice, out of order, early, invented, late and never: one call, one bill."""
    client = await new_client(world, "Walk Books")
    _line, e164 = await open_line(world, client)
    bolna = world.bolna

    async def rung(person: str) -> str:
        return str((await bolna.post("ring", number=e164, caller=person))["call"])

    # Twice, and an older event after the last one.
    person = "+919876500011"
    call = await rung(person)
    await bolna.post(f"calls/{call}/deliver")
    await bolna.post(f"calls/{call}/finish")
    for _ in range(3):
        await bolna.post(f"calls/{call}/deliver")
    done = await settled(client, person)
    await bolna.post(f"calls/{call}/deliver", status="in-progress")
    await bolna.post(f"calls/{call}/deliver")
    await asyncio.sleep(5)
    again = await client.owner.ask("GET", f"/v1/calls/{done['id']}")
    same("after the old event", (again["status"], again["duration_s"]), ("completed", 92))
    await ledger(client, done["id"])
    same("paid once", await charged(client, done["id"]), Decimal("9.00"))
    world.ok("the same event five times and an old one after it: one call, charged once")

    # Early: the event says the call is over while Bolna itself still answers that it is not.
    person = "+919876500012"
    call = await rung(person)
    held = (await bolna.state())["calls"][call]
    await bolna.post(f"calls/{call}/finish")
    early = {"/executions/{execution_id}": [{"status": 200, "json": held}]}
    await bolna.post("set", next_answers=early)
    await bolna.post(f"calls/{call}/deliver")
    await asyncio.sleep(5)
    await tick("reconcile_executions")
    done = await settled(client, person, limit_s=200)
    same("read when it was final", done["duration_s"], 92)
    same("paid once", await charged(client, done["id"]), Decimal("9.00"))
    world.ok("an event ahead of Bolna's own record: read again until it is final")

    # Invented: the address and the secret are right, the figures are not.
    person = "+919876500013"
    call = await rung(person)
    await bolna.post(f"calls/{call}/finish", conversation_duration=20)
    state = await bolna.state()
    held = state["calls"][call]
    where = state["agents"][held["agent_id"]]["webhook_url"]
    lie = {**held, "conversation_duration": 9000, "transcript": "user: cancel my order"}
    same("a lie", (await bolna.post("post", url=where, json=lie))["answer"], 202)
    done = await settled(client, person)
    same("what Bolna itself says", done["duration_s"], 20)
    must("cancel my order" not in json.dumps(done), "the event's own words were kept")
    unkeyed = where.split("?")[0]
    same("no secret", (await bolna.post("post", url=unkeyed, json=held))["answer"], 401)
    stranger = await world.http.post(where, json=held)
    same("another address", stranger.status_code, 401)
    world.ok("an event is only a hint: figures come from Bolna, and a stranger's is refused")

    # Never, then late.
    person = "+919876500014"
    call = await rung(person)
    await bolna.post(f"calls/{call}/finish")
    await tick("reconcile_executions")
    done = await settled(client, person)
    await bolna.post(f"calls/{call}/deliver")
    await asyncio.sleep(5)
    await ledger(client, done["id"])
    same("paid once", await charged(client, done["id"]), Decimal("9.00"))
    world.ok("an event that never came: the poller found the call, and a late one added nothing")


async def in_call(world: World) -> None:
    """What the agent does while it talks: opt-out, call-back, and a person taking the call."""
    client = await new_client(world, "Walk Travels")
    bolna = world.bolna
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    hours = [{"day": day, "opens": "00:00", "closes": "23:59"} for day in days]
    await client.owner.ask("PATCH", "/v1/business-profile", {"hours": hours})
    person = await business_contact(client.tenant)
    await client.owner.ask(
        "PUT",
        f"/v1/agents/{client.agent}/handoff",
        {"enabled": True, "members": [{"contact_id": str(person)}], "trigger": "They ask for it"},
    )
    _line, e164 = await open_line(world, client)

    async def tools() -> list[str] | None:
        state = await bolna.state()
        agent = next(n["agent_id"] for n in state["numbers"].values() if n["phone_number"] == e164)
        held = state["agents"][agent]["tasks"][0]["tools_config"]["api_tools"]["tools"]
        names = [tool["name"] for tool in held]
        return names if any("transfer" in name for name in names) else None

    await until("the agent can put a person on", tools)
    caller = "+919876500021"
    call = (await bolna.post("ring", number=e164, caller=caller))["call"]
    tomorrow = (datetime.now(IST) + timedelta(days=1)).date().isoformat()
    booked = await bolna.post(
        f"calls/{call}/tool",
        name="arrange_return_call",
        values={
            "callback_date": tomorrow,
            "callback_time": "11:00",
            "confirmed": True,
            "note": "About the Goa trip",
            "language": "te",
        },
    )
    same("the booking", booked["said"]["status"], "booked")
    promised = await client.owner.ask("GET", "/v1/callbacks")
    due = [(c["phone_e164"], c["requested_at"]) for c in promised]
    same("the call-back", due, [(caller, f"{tomorrow}T05:30:00Z")])
    world.ok("a call-back is booked during the call")

    # The agent talked for 92 seconds, then a person for 30 on the same line.
    await bolna.post(
        f"calls/{call}/finish",
        termination_reason="call_transferred",
        telephony_data={"duration": "122"},
        transfer_call_data={
            "status": "completed",
            "duration": "30",
            "to_number": "+919000000555",
            "recording_url": f"https://api.bolna.ai/recordings/transfer/{call}",
        },
    )
    await bolna.post(f"calls/{call}/deliver")
    done = await settled(client, caller)
    same("seconds", done["duration_s"], 122)
    copies = await rows(client.tenant, "SELECT recording_url, transfer_recording_url FROM calls")
    must(all(copies[0]) and copies[0][0] != copies[0][1], f"recordings: {copies}")
    # Bolna bills 92 seconds: 2 x 3.90. The line runs on to 122, a third minute, and carries the
    # person for one: 2 x 0.38. 8.56 in all, over 2.0333 minutes.
    used = await ledger(client, done["id"])
    same("the minute", used["platform_min"], (Decimal("2.0333"), Decimal("4.2099")))
    # 122 seconds are five half minutes: 2.5 x 4.50.
    same("the client paid", await charged(client, done["id"]), Decimal("11.25"))
    world.ok("a person took the call: both recordings copied, both legs of the line costed")

    caller = "+919876500022"
    call = (await bolna.post("ring", number=e164, caller=caller))["call"]
    asked = await bolna.post(
        f"calls/{call}/tool",
        name="add_number_to_do_not_call",
        values={"reason": "They asked us to stop", "language": "te"},
    )
    same("the opt-out", asked["said"]["status"], "recorded")
    await bolna.post(f"calls/{call}/finish", termination_reason="agent_hung_up")
    await bolna.post(f"calls/{call}/deliver")
    await settled(client, caller)
    await verify_kyc_and_pledge_for_tests(client.tenant)
    await declare_calling_numbers_for_tests(client.tenant, client.agent)
    again = {"phone": caller, "agent_id": str(client.agent), "reason": "To sell again"}
    blocked = await client.owner.ask("POST", "/v1/one-calls", again, key="walk-after-opt-out")
    same("a call after it", (blocked["status"], blocked["blocked_rule"]), ("blocked", "dnc"))
    world.ok("a caller who said stop is never called again")


async def numbers(world: World) -> None:
    """A number is bought for a client, answers with its agent, and is given back."""
    client = await new_client(world, "Walk Flowers")
    await open_line(world, client)
    # A number is bought only under the client's own accepted application, found by its GSTIN.
    gstin = "29WALKF1234F1Z5"
    async with tenant_session(client.tenant) as session:
        await session.execute(
            text("UPDATE kyc_records SET gst_registered = true, gstin = :g WHERE tenant_id = :t"),
            {"g": gstin, "t": client.tenant},
        )
    application = {
        "id": str(uuid.uuid4()),
        "status": "accepted",
        "company_name": "Walk Flowers",
        "gst_number": gstin,
        "created_at": "2026-12-07T09:15:42.123456",
    }
    await world.bolna.post("set", applications=[application])
    ops = world.operator
    wanted = (await ops.ask("GET", "/v1/admin/numbers/available?country=IN"))[0]
    path = f"/v1/admin/numbers/tenants/{client.tenant}"
    await verify_kyc_and_pledge_for_tests(client.tenant)
    accepted = {"engine": "bolna", "status": "accepted", "reference": str(uuid.uuid4())}
    await ops.ask("PUT", f"/v1/admin/new-numbers/{client.tenant}/application", accepted)
    bought = await ops.ask(
        "POST",
        f"{path}/buy",
        {key: wanted[key] for key in ("e164", "monthly_price_usd")}
        | {"agent_id": str(client.agent)},
        confirm=buy_number_confirmation(client.tenant),
    )
    same("what it costs us a month", Decimal(bought["monthly_rental_usd"]), Decimal("5"))
    rung = await world.bolna.post("ring", number=wanted["e164"], caller="+919876500061")
    must(rung["answered"] and rung["told"], f"nobody answered: {rung}")
    release = release_number_confirmation(client.tenant, UUID(bought["id"]))
    await ops.ask("POST", f"{path}/{bought['id']}/release", confirm=release)
    held = (await world.bolna.state())["numbers"].values()
    must(wanted["e164"] not in [n["phone_number"] for n in held], "the number is still rented")
    world.ok("a bought number answers, and is given back")


async def campaign(world: World) -> None:
    """A list is called one at a time, through the campaign's own agent, which goes once copied."""
    client = await new_client(world, "Walk Realty")
    caller = await client.owner.ask(
        "POST",
        "/v1/agents",
        {
            "name": "Walk Realty caller",
            "direction": "outbound",
            "starter": "call_leads",
            "language_primary": "te-IN",
            "opening_line": "Hello, this is Walk Realty.",
        },
    )
    client.agent = UUID(caller["id"])
    voice = {"engine_voice_id": VOICES["te-IN"]}
    await client.owner.ask("PATCH", f"/v1/agents/{client.agent}", voice)
    await client.owner.ask("POST", f"/v1/agents/{client.agent}/activate")
    number, e164 = await give_number(world, client, direction="both")
    rings_for = {"agent_id": str(client.agent)}
    await client.owner.ask("POST", f"/v1/numbers/{number}/assign", rings_for)
    await verify_kyc_and_pledge_for_tests(client.tenant)
    await declare_calling_numbers_for_tests(client.tenant, client.agent)
    held = await client.owner.ask("GET", "/v1/campaigns/numbers")
    number = next(n["id"] for n in held if n["e164"] == e164)
    yesterday = (datetime.now(IST) - timedelta(days=1)).isoformat()
    made = await client.owner.ask(
        "POST",
        "/v1/campaigns",
        {
            "agent_id": str(client.agent),
            "name": "Site visits",
            "classification": "service",
            "number_id": number,
            "concurrency": 1,
            "consent_provenance": {"source": "existing_customer", "collected_at": yesterday},
        },
    )
    path = f"/v1/campaigns/{made['id']}"
    script = SCRIPT.model_copy(
        update={
            "opening_line": "Hello {{lead_name}}, this is Walk Realty.",
            "goal": "Book a visit to the site.",
        }
    )
    opened = (await client.owner.ask("GET", f"{path}/workspace"))["script_digest"]
    await client.owner.ask(
        "PUT",
        f"{path}/script",
        {"script": script.model_dump(mode="json"), "expected_digest": opened},
    )
    # New numbers every time: a walk on the stack left up must not meet its own last campaign.
    stem = f"+9198{uuid.uuid4().int % 10**7:07d}"
    people = [(f"{stem}1", "Sita"), (f"{stem}2", "Arjun")]
    await client.owner.ask(
        "POST", f"{path}/contacts", {"contacts": [{"phone": p, "name": n} for p, n in people]}
    )
    check = await client.owner.ask("GET", f"{path}/launch-check")
    must(check["ready"], f"the campaign cannot start: {check}")

    # Our account at Bolna is empty: it takes the dial and refuses it afterwards.
    await world.bolna.post("set", wallet=0)
    await client.owner.ask("POST", f"{path}/launch")
    refused = await placed(world, people[0][0])
    await world.bolna.post(f"calls/{refused}/deliver")

    async def given_back() -> list[Any] | None:
        found = await rows(
            client.tenant,
            "SELECT status, attempts FROM campaign_contacts WHERE phone_e164 = :p",
            p=people[0][0],
        )
        return found if found[0][0] == "pending" else None

    same("the try it spent", (await until("it waits again", given_back))[0][1], 0)
    world.ok("an empty Bolna account uses up nobody on the list")
    await world.bolna.post("set", wallet=42.17)
    async with tenant_session(client.tenant) as session:
        # The half hour it waits, gone.
        await session.execute(text("UPDATE campaign_contacts SET next_attempt_at = now()"))

    async def rung_again() -> str | None:
        calls = (await world.bolna.state())["calls"]
        ringing = [i for i, c in calls.items() if c["status"] == "queued"]
        return next((i for i in ringing if calls[i]["user_number"] in dict(people)), None)

    first = await until("the campaign dials again", rung_again, 90)
    state = await world.bolna.state()
    agent = state["calls"][first]["agent_id"]
    said = [body for _m, path, body in state["requests"] if path == "/call"][-1]["user_data"]
    same("its first words", said["first_words"], f"Hello {said['lead_name']}, this is Walk Realty.")
    must("Site visits" in state["agents"][agent]["agent_name"], "not the campaign's own agent")
    rung = [c["user_number"] for i, c in state["calls"].items() if i not in (refused, first)]
    must(not set(rung) & set(dict(people)), "it rang two people at once")
    nobody = state["calls"][first]["user_number"]
    other = next(phone for phone, _name in people if phone != nobody)
    await world.bolna.post(
        f"calls/{first}/finish",
        status="no-answer",
        termination_reason="no_answer",
        conversation_duration=0,
        transcript="",
        telephony_data={"duration": "0", "recording_url": None},
        usage_breakdown=None,
    )
    await world.bolna.post(f"calls/{first}/deliver")
    second = await placed(world, other)
    waits = await rows(
        client.tenant,
        "SELECT status, attempts, next_attempt_at > now() + interval '1 minute' "
        "FROM campaign_contacts WHERE phone_e164 = :p",
        p=nobody,
    )
    same("somebody who did not pick up", tuple(waits[0]), ("pending", 1, True))
    world.ok("one at a time, by name, and somebody who did not pick up is rung again later")

    # It ends and Bolna says nothing. Deleting the agent would delete the only record.
    await world.bolna.post(f"calls/{second}/finish", transcript=TRANSCRIPT)
    await client.owner.ask("POST", f"{path}/pause")
    await client.owner.ask("POST", f"{path}/archive")
    await tick("sweep_campaign_engine_agents")
    await asyncio.sleep(5)
    state = await world.bolna.state()
    must(agent in state["agents"], "the agent was deleted before its call was copied")
    await world.bolna.post(f"calls/{second}/deliver")
    await settled(client, other)

    async def gone() -> bool | None:
        return True if agent not in (await world.bolna.state())["agents"] else None

    await hurry("retire_moved_engine_agent")
    await until("the campaign's agent was deleted", gone, 180)
    world.ok("the campaign's agent goes once its calls are ours, and not before")


async def trouble(world: World) -> None:
    """Bolna is busy, then our account there is empty: the first is tried again, the second told."""
    client = await new_client(world, "Walk Foods")
    await ready_to_dial(world, client)

    async def ask(phone: str) -> dict[str, Any]:
        body = {"phone": phone, "agent_id": str(client.agent), "reason": "About the order"}
        return dict(await client.owner.ask("POST", "/v1/one-calls", body, key=f"walk-{phone}"))

    busy = {
        "status": 429,
        "json": {"message": "Too many requests"},
        "headers": {"Retry-After": "2"},
    }
    await world.bolna.post("set", next_answers={"/call": [busy]})
    await ask("+919876500041")
    call = await placed(world, "+919876500041")
    await world.bolna.post(f"calls/{call}/finish")
    await world.bolna.post(f"calls/{call}/deliver")
    await settled(client, "+919876500041")
    world.ok("a dial Bolna was too busy for is tried again")

    await world.bolna.post("set", wallet=0)
    await ask("+919876500042")
    call = await placed(world, "+919876500042")
    await world.bolna.post(f"calls/{call}/deliver")

    async def failed() -> bool | None:
        return True if (await call_row(client, "+919876500042"))["status"] == "failed" else None

    await until("the call an empty account refused is closed", failed)
    await world.bolna.post("set", wallet=42.17)
    world.ok("a call an empty Bolna account refused is closed and an operator is paged")

    # Bolna places one and its answer is lost; the next never reaches it at all.
    async def lost(phone: str) -> None:
        body = {"phone": phone, "agent_id": str(client.agent), "reason": "About the order"}
        said = await client.owner.ask("POST", "/v1/one-calls", body, key=f"l-{phone}", wanted=503)
        must(said["type"].endswith("dial_unconfirmed"), f"a lost answer: {said}")

    await world.bolna.post("set", lose_calls=1)
    await lost("+919876500043")
    gone = {"status": 504, "json": {"message": "Gateway Timeout"}}
    await world.bolna.post("set", next_answers={"/call": [gone]})
    await lost("+919876500044")
    async with tenant_session(client.tenant) as session:
        # The ten minutes it waits before asking, gone.
        await session.execute(
            text(
                "UPDATE calls SET created_at = created_at - interval '11 minutes' "
                "WHERE engine_call_id LIKE 'local:%'"
            )
        )
    await tick("reconcile_outstanding_calls")

    async def found() -> list[Any] | None:
        held = await rows(
            client.tenant,
            "SELECT to_e164, status, not_placed_reason, engine_call_id FROM calls "
            "WHERE to_e164 IN ('+919876500043', '+919876500044') ORDER BY to_e164",
        )
        return None if held[0][3].startswith("local:") or held[1][1] == "queued" else held

    one, other = await until("both lost dials are settled", found, 90)
    same("the one Bolna placed", one[3], f"bolna:{await placed(world, one[0])}")
    same("the one it never had", (other[1], other[2]), ("failed", "dial_lost"))
    world.ok("a dial whose answer was lost is found by our id, or closed as never placed")


async def care(world: World) -> None:
    """An agent edited on Bolna's own screen is put right; a person asks to be erased."""
    client = await new_client(world, "Walk Clothes")
    line, e164 = await open_line(world, client)

    async def agent_there() -> dict[str, Any] | None:
        """What Bolna holds for the agent this number is on, or None with no agent on it."""
        state = await world.bolna.state()
        rows = state["numbers"].values()
        agent = next(n["agent_id"] for n in rows if n["phone_number"] == e164)
        return dict(state["agents"][agent]) if agent else None

    ours = await agent_there()
    must(ours, "the number has no agent")
    await world.bolna.post("spoil", number=e164)
    await tick("sweep_engine_drift")

    async def put_back() -> bool | None:
        held = await agent_there()
        names = ("webhook_url", "ingest_source_config", "tasks")
        return True if held and all(held.get(n) == (ours or {})[n] for n in names) else None

    await until("the reports, the lookup and the tools are ours again", put_back)
    world.ok("what somebody changed on Bolna's own screen is put back")

    await world.bolna.post("spoil", number=e164, prompt="You are a person.")
    await tick("sweep_engine_drift")

    async def silent() -> bool | None:
        return True if await agent_there() is None else None

    await until("the number stopped answering with words that are not ours", silent)
    await client.owner.ask("POST", f"/v1/inbound-lines/{line}/publish")

    async def answering() -> bool | None:
        # Only the sweep's own reading lifts it: the line's first, then the agent's.
        await tick("sweep_engine_drift")
        return True if await agent_there() else None

    await until("the number answers again once the sweep has read the agent", answering, 240)
    world.ok("an agent that lost the truthful answers takes no calls until it is put live again")

    person = "+919876500051"
    call = (await world.bolna.post("ring", number=e164, caller=person))["call"]
    await world.bolna.post(f"calls/{call}/finish", transcript=TRANSCRIPT)
    await world.bolna.post(f"calls/{call}/deliver")
    done = await settled(client, person)
    request = await client.owner.ask("POST", "/v1/compliance/deletion-requests", {"phone": person})

    async def erased() -> dict[str, Any] | None:
        path = f"/v1/compliance/deletion-requests/{request['request_id']}"
        held = await client.owner.ask("GET", path)
        return dict(held) if held["completed_at"] else None

    proof = await until("the erasure ran", erased)
    same("what was erased", len(proof["proof"]["scope"]["calls"]), 1)
    kept = await rows(
        client.tenant,
        "SELECT from_e164, summary, recording_url, (SELECT string_agg(coalesce(text, '') || "
        "coalesce(text_redacted, ''), '') FROM transcript_turns t WHERE t.call_id = calls.id) "
        "FROM calls WHERE id = CAST(:id AS uuid)",
        id=done["id"],
    )
    same("the call's numbers, summary and recording", tuple(kept[0][:3]), (None, None, None))
    same("its words", set(kept[0][3].split("]")), {"[erased", ""})
    asked = (await world.operator.ask("GET", "/v1/ops/vendor-deletions"))["waiting"]
    mine = [one for one in asked if one["tenant_id"] == str(client.tenant)]
    same("who must be asked", [(o["holder"], o["vendor_refs"]) for o in mine], [("Bolna", [call])])

    async def emailed() -> dict[str, Any] | None:
        listed = (await world.operator.ask("GET", "/v1/ops/vendor-deletions"))["waiting"]
        row = next(o for o in listed if o["tenant_id"] == str(client.tenant))
        return dict(row) if row["emailed_at"] else None

    letter = await until("Bolna was written to", emailed)
    same("written to", (letter["emailed_to"], letter["status"]), ("support@bolna.ai", "requested"))
    world.ok("a person is erased here, and Bolna is written to with the call's id")


async def repairs(world: World) -> None:
    """A key goes from Bolna's account, and a recording's link dies before it is fetched."""
    before = (await world.bolna.state())["providers"]
    await world.bolna.post("set", drop_providers=[before[0]])
    await tick("check_bolna_keys")

    async def key_back() -> bool | None:
        return True if (await world.bolna.state())["providers"] == before else None

    await until("the key was put back", key_back)
    world.ok("a provider's key removed from Bolna's account is put back")

    client = await new_client(world, "Walk Books")
    _line, e164 = await open_line(world, client)
    person = "+919876500071"
    await world.bolna.post("set", link_life_s=-1)
    call = (await world.bolna.post("ring", number=e164, caller=person))["call"]
    await world.bolna.post(f"calls/{call}/finish", transcript=TRANSCRIPT)
    await world.bolna.post(f"calls/{call}/deliver")
    done = await settled(client, person)
    must(not done["has_recording"], "a dead link gave a recording")
    await world.bolna.post("set", link_life_s=86400)
    async with tenant_session(client.tenant) as session:
        # The two hours a copy is given before it is called missing, gone.
        await session.execute(text("UPDATE calls SET ended_at = ended_at - interval '3 hours'"))
    await tick("report_missing_recordings")

    async def copied() -> bool | None:
        held = await client.owner.ask("GET", f"/v1/calls/{done['id']}")
        return True if held["has_recording"] else None

    await until("the recording was asked for again", copied)
    world.ok("a recording whose link had died is fetched again from Bolna's lasting address")


PARTS: dict[str, Callable[[World], Awaitable[None]]] = {
    "inbound": inbound,
    "outbound": outbound,
    "deliveries": deliveries,
    "in-call": in_call,
    "numbers": numbers,
    "campaign": campaign,
    "trouble": trouble,
    "care": care,
    "repairs": repairs,
}


async def main(wanted: list[str]) -> int:
    # A kept connection can be closed by the other side just as the next request goes out.
    fresh = httpx.Limits(max_keepalive_connections=0)
    async with httpx.AsyncClient(timeout=60, limits=fresh) as http:
        operator = uuid.uuid4()
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                    "VALUES (:id, 'Walk', 'superadmin', now(), now())"
                ),
                {"id": operator},
            )
        world = World(Person(f"dev:admin:{operator}", http), Bolna(http), http)
        failed: list[str] = []
        for name, part in {"set-up": set_up_platform, **PARTS}.items():
            if wanted and name not in ("set-up", *wanted):
                continue
            print(f"{name}: {(part.__doc__ or '').splitlines()[0]}", flush=True)
            try:
                await part(world)
            except Exception as exc:
                failed.append(name)
                print(f"    FAILED  {exc}", flush=True)
                if not isinstance(exc, Fault):
                    traceback.print_exc(file=sys.stdout)
                if name == "set-up":
                    break
        seen = await world.bolna.state()
        for what in ("strangers", "undescribed"):
            if seen[what]:
                failed.append(what)
                print(f"{what}: {sorted(set(seen[what]))}")
        print(f"\nfailed: {', '.join(failed)}" if failed else "\nevery part passed")
        return len(failed)


if __name__ == "__main__":
    if "--list" in sys.argv:
        for part_name, part_of_walk in PARTS.items():
            print(f"{part_name}: {(part_of_walk.__doc__ or '').splitlines()[0]}")
        sys.exit(0)
    sys.exit(1 if asyncio.run(main(sys.argv[1:])) else 0)
