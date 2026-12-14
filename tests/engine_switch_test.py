"""Changing the voice engine at any moment (D-1097): nothing in progress breaks, either way.

Two in-memory engines whose handles are named like the real new ones (`bolna:…`, `pipecat:…`)
stand in for them, so every rule about "whose handle is this" is the production one. Between
them an account's agent, its live line and its running campaign are moved, moved back, moved
while calls are up, while numbers stay behind, and while the new engine fails.

SHARED DATABASE DISCIPLINE: every organisation is minted here. A run walks every agent not on
the chosen engine, so each test's walk is started after this account's own place in the order.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import apps.api.engine as engine_module
import pytest
import pytest_asyncio
from apps.api.agents import service as agents_service
from apps.api.agents.engine_moves import kept_ref
from apps.api.agents.where_it_works import engine_in_reach
from apps.api.campaigns import engine_agent, new_numbers
from apps.api.campaigns.service import campaign_progress, dispatch_blockers, not_calling_reasons
from apps.api.compliance import autodialer
from apps.api.compliance.tenant_erasure import request_tenant_erasure
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import acting_engine_name, engine_for, on_every_engine
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON
from apps.api.engine.fake import FakeEngine
from apps.api.inbound import lines
from apps.api.inbound.publish import put_line_live
from apps.api.ops import engine_gone, engine_switch
from apps.api.tenancy import closure
from apps.workers import engine_switch as walk
from apps.workers import moved_engine_agents as jobs
from apps.workers import pipeline
from apps.workers.retention import execute_tenant_erasure
from arq import Retry
from calevate_shared.call_script import CallScript
from calevate_shared.engine import AgentConfig, EngineAgentRef, ProvisionedNumber
from sqlalchemy import text
from tests.agent_lifecycle_test import _move, _tenant, _write_script

SCRIPT = CallScript(opening_line="Namaste. How can I help you today?")


class NamedEngine(FakeEngine):
    """An engine whose handles say whose they are, and which can be made to fail."""

    def __init__(self, name: str) -> None:
        super().__init__(name=name)
        self.down = False
        self.created: list[str] = []
        self.deleted: list[str] = []
        self.ended: list[str] = []

    def _mine(self, ref: str) -> None:
        assert ref.startswith(f"{self.name}:"), f"{self.name} was handed {ref}"

    def _answer(self) -> None:
        if self.down:
            raise ProblemError(
                kind="dependency",
                code="engine_unreachable",
                title="No answer",
                detail="The voice platform did not answer.",
            )

    async def create_agent(self, cfg: AgentConfig) -> EngineAgentRef:
        self._answer()
        raw = await super().create_agent(cfg)
        self.created.append(raw)
        return raw

    def _stable_id(self, prefix: str, *parts: str) -> str:  # type: ignore[override]
        return f"{self.name}:{FakeEngine._stable_id(prefix, *parts)}"

    async def update_agent(self, ref: EngineAgentRef, cfg: AgentConfig) -> None:
        self._mine(ref)
        self._answer()
        await super().update_agent(ref, cfg)

    async def get_agent(self, ref: EngineAgentRef) -> Any:
        self._mine(ref)
        return await super().get_agent(ref)

    async def delete_agent(self, ref: EngineAgentRef) -> None:
        self._mine(ref)
        self._answer()
        self.deleted.append(ref)
        await super().delete_agent(ref)

    async def start_outbound_call(self, ref: EngineAgentRef, to: str, ctx: Any) -> str:
        self._mine(ref)
        return await super().start_outbound_call(ref, to, ctx)

    async def get_execution(self, call_id: str) -> Any:
        self._mine(call_id)
        return await super().get_execution(call_id)

    async def end_call(self, call_id: str) -> Any:
        self._mine(call_id)
        self.ended.append(call_id)
        return await super().end_call(call_id)

    async def bind_inbound_number(self, ref: EngineAgentRef, number: ProvisionedNumber) -> None:
        self._mine(ref)
        await super().bind_inbound_number(ref, number)


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, NamedEngine]]:
    """Both engines in memory and in reach, `bolna` selected; nothing else is."""
    held = {name: NamedEngine(name) for name in ("bolna", "pipecat")}
    previous = dict(engine_module._instances)
    engine_module._instances.update(held)
    engine_module._built_with.clear()
    monkeypatch.setattr(
        engine_module,
        "engines_holding_credentials",
        lambda: [held[get_settings().engine], *(e for n, e in held.items() if n != _selected())],
    )

    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    async def none_connected(**_kw: Any) -> bool:
        return False

    async def no_actions(**_kw: Any) -> int:
        return 0

    # The vendors' in-call actions and prices: other modules' subject, and each would reach a
    # network or an attested price this test has none of.
    for name in ("ensure_agent_actions", "refuse_unpriced_engine"):
        monkeypatch.setattr(agents_service, name, nothing)
    monkeypatch.setattr(jobs, "call_connected_on", none_connected)
    monkeypatch.setattr(jobs, "retire_in_call_actions", no_actions)
    monkeypatch.setattr(walk, "read_what_was_saved", nothing)
    _select(monkeypatch, "bolna")
    yield held
    engine_module._instances.clear()
    engine_module._instances.update(previous)


def _selected() -> str:
    return get_settings().engine


def _select(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(get_settings(), "engine", name)


class Account:
    def __init__(self, tenant_id: UUID, agent_id: UUID, line_id: UUID, campaign_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.agent_id = agent_id
        self.line_id = line_id
        self.campaign_id = campaign_id

    async def refs(self) -> dict[str, str]:
        async with tenant_session(self.tenant_id) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT a.engine_agent_ref, l.engine_agent_ref, c.engine_agent_ref "
                        "FROM agents a, inbound_lines l, campaigns c "
                        "WHERE a.id = :a AND l.id = :l AND c.id = :c"
                    ),
                    {"a": self.agent_id, "l": self.line_id, "c": self.campaign_id},
                )
            ).one()
        return {"agent": str(row[0]), "line": str(row[1]), "campaign": str(row[2])}

    async def move(self, to: str) -> None:
        assert await engine_switch.move_one(
            tenant_id=self.tenant_id,
            agent_id=self.agent_id,
            to=to,  # type: ignore[arg-type]
        )

    async def dial(self, *, through_campaign: bool = True) -> str:
        via = (
            await engine_agent.dial_for(tenant_id=self.tenant_id, campaign_id=self.campaign_id)
            if through_campaign
            else None
        )
        async with tenant_session(self.tenant_id) as session:
            return await agents_service.dispatch_call(
                session,
                tenant_id=self.tenant_id,
                agent_id=self.agent_id,
                lead_id=None,
                phone_e164=f"+9190{uuid.uuid4().int % 10**8:08d}",
                campaign=via,
            )


async def _number_on(account: Account, engine: str, *, line: bool, attached: bool = True) -> str:
    ref = f"{engine}:num{uuid.uuid4().hex[:10]}"
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, agent_id, inbound_line_id, e164, "
                "series, dlt_status, provider, direction, engine_number_ref, created_at, "
                "updated_at) VALUES (:id, :t, :a, :l, :e, 'standard', 'registered', :p, 'both', "
                ":r, now(), now())"
            ),
            {
                "id": uuid7(),
                "t": account.tenant_id,
                "a": account.agent_id if attached else None,
                "l": account.line_id if line else None,
                "e": f"+9180{uuid.uuid4().int % 10**8:08d}",
                "p": engine,
                "r": ref,
            },
        )
    return ref


@pytest_asyncio.fixture
async def account(engines: dict[str, NamedEngine]) -> AsyncIterator[Account]:
    """An agent live on `bolna`, with a live line and a running campaign of its own."""
    tenant_id, agent_id, token = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = 'both' WHERE id = :a"), {"a": agent_id}
        )
        # More calls at once than any test here places: the account's own cap is not its subject.
        await session.execute(
            text("UPDATE organizations SET call_lines = 20 WHERE id = :t"), {"t": tenant_id}
        )
    # An engine of ours speaks an opening line on every call it places.
    await _write_script(tenant_id, agent_id, opening=SCRIPT.opening_line)
    code, body = await _move(token, agent_id, "activate")
    assert code == 200, body
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session, tenant_id=tenant_id, agent_id=agent_id, name="Front desk", created_by=None
        )
        await lines.save_script(session, line_id, SCRIPT, author="owner")
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, script, "
                "status) VALUES (:id, :t, :a, 'Renewals', 'service', CAST(:s AS jsonb), 'running')"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id, "s": SCRIPT.model_dump_json()},
        )
    made = Account(tenant_id, agent_id, line_id, campaign_id)
    # A call from an engine whose one account holds every client's numbers must name one.
    for name in engines:
        await _number_on(made, name, line=False, attached=False)
    await put_line_live(tenant_id=tenant_id, line_id=line_id)
    async with tenant_session(tenant_id) as session:
        await agents_service.publish_campaign_agent(
            session, tenant_id=tenant_id, campaign_id=campaign_id
        )
    yield made
    async with tenant_session(tenant_id) as session:
        # The walk and the line count read every client's routes; this account's are done.
        await session.execute(
            text("UPDATE engine_agent_routes SET active = false WHERE tenant_id = :t"),
            {"t": tenant_id},
        )
        await session.execute(text("UPDATE calls SET status = 'completed'"))


async def _retire(account: Account, ref: str, *, after_grace: bool = True) -> str:
    """The owed deletion of what was left behind, as the outbox would run it."""
    if after_grace:
        async with tenant_session(account.tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE engine_agent_routes SET left_at = now() - interval '10 minutes' "
                    "WHERE engine_agent_ref = :r AND left_at IS NOT NULL"
                ),
                {"r": ref},
            )
    payload = {
        "tenant_id": str(account.tenant_id),
        "agent_id": str(account.agent_id),
        "old_ref": ref,
        "left": True,
    }
    return await jobs.retire_moved_engine_agent({"job_try": 3}, payload)


def _all_on(refs: dict[str, str], engine: str) -> bool:
    return all(ref.startswith(f"{engine}:") for ref in refs.values())


async def test_an_agent_moves_with_its_line_and_campaign_and_back_again(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await account.refs()
    assert _all_on(before, "bolna")

    async with tenant_session(account.tenant_id) as session:
        # A model of the old engine's own list must not refuse the new one (`_engine_choice`).
        await session.execute(
            text("UPDATE agents SET engine_model_id = 'gpt-5.4-nano' WHERE id = :a"),
            {"a": account.agent_id},
        )
    monkeypatch.setattr(
        engines["pipecat"],
        "capabilities",
        engines["pipecat"].capabilities.model_copy(update={"llm": "engine"}),
    )
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    moved = await account.refs()
    assert _all_on(moved, "pipecat")
    assert engines["pipecat"]._agents[moved["line"]].name.endswith("Front desk")
    assert engines["bolna"].deleted == [], "an engine agent was deleted before its time"
    # The address its results go to names the engine that will send them.
    assert engines["pipecat"]._agents[moved["agent"]].webhook_url.endswith("/engine/pipecat")

    # Back before anything was cleared up: the same engine agents, not a second set.
    _select(monkeypatch, "bolna")
    await account.move("bolna")
    assert (await account.refs())["agent"] == before["agent"]
    assert (await account.refs())["line"] == before["line"]
    # The deletion owed by the first move finds them back in use, and leaves them.
    for ref in (before["agent"], before["line"]):
        assert await _retire(account, ref) == "held_again"
    assert engines["bolna"].deleted == []
    # What the second move left goes.
    assert await _retire(account, moved["agent"]) == "retired"
    assert moved["agent"] in engines["pipecat"].deleted


async def test_the_old_engine_agent_waits_for_a_call_and_for_a_dial_about_to_start(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = await account.dial(through_campaign=False)
    before = await account.refs()
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    with pytest.raises(Retry):
        await _retire(account, before["agent"], after_grace=False)
    assert await _retire(account, before["agent"]) == "left_live"
    assert engines["bolna"].deleted == []

    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET status = 'completed' WHERE engine_call_id = :h"), {"h": handle}
        )
    assert await _retire(account, before["agent"]) == "retired"


async def test_an_engine_that_deletes_calls_keeps_its_agent_until_every_call_is_ours(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`completed` is written at the hang-up, before the call is metered or its recording is
    copied; deleting the agent then would lose both."""
    old = engines["bolna"]
    monkeypatch.setattr(
        old,
        "capabilities",
        old.capabilities.model_copy(update={"agent_delete_removes_calls": True}),
    )
    alarms: list[str] = []
    monkeypatch.setattr(jobs, "alert", lambda _stage, code, **_: alarms.append(code))
    handle = await account.dial(through_campaign=False)
    before = await account.refs()
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    async def call(**columns: Any) -> None:
        sets = ", ".join(f"{name} = :{name}" for name in columns)
        async with tenant_session(account.tenant_id) as session:
            await session.execute(
                text(f"UPDATE calls SET {sets} WHERE engine_call_id = :h"),
                {"h": handle, **columns},
            )

    offered: list[str | None] = ["https://recordings.example/1"]
    told = await old.get_execution(handle)

    async def record(_call: str) -> Any:
        return told.model_copy(
            update={"engine_agent_ref": before["agent"], "recording_url": offered[0]}
        )

    monkeypatch.setattr(old, "get_execution", record)

    # Just ended, and an inbound call names no engine agent on its row.
    await call(status="completed", ended_at=datetime.now(UTC), engine_agent_ref=None)
    assert await _retire(account, before["agent"]) == "calls_not_kept"
    assert alarms == []

    # Two hours on and still not metered: an operator is told, and the agent stays.
    await call(ended_at=datetime.now(UTC) - timedelta(hours=3))
    assert await _retire(account, before["agent"]) == "calls_not_kept"
    assert alarms == ["engine_agent_calls_not_kept"]

    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO usage_events (id, tenant_id, call_id, unit_type, qty, occurred_at, "
                "created_at) SELECT :i, tenant_id, id, 'platform_min', 1, now(), now() "
                "FROM calls WHERE engine_call_id = :h"
            ),
            {"i": uuid7(), "h": handle},
        )
    # Metered, with a recording we have not copied.
    assert await _retire(account, before["agent"]) == "calls_not_kept"
    assert old.deleted == []

    # A call the engine never recorded has nothing to copy.
    offered[0] = None
    assert await _retire(account, before["agent"]) == "retired"
    assert old.deleted == [before["agent"]]


async def test_an_agent_replaced_on_one_engine_waits_on_its_own_job_for_its_calls(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing asks again about an agent that was not left by a switch, so its job waits."""
    old = engines["bolna"]
    monkeypatch.setattr(
        old,
        "capabilities",
        old.capabilities.model_copy(update={"agent_delete_removes_calls": True}),
    )
    alarms: list[str] = []
    monkeypatch.setattr(jobs, "alert", lambda _stage, code, **_: alarms.append(code))
    await account.dial(through_campaign=False)
    before = await account.refs()
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    payload = {
        "tenant_id": str(account.tenant_id),
        "agent_id": str(account.agent_id),
        "old_ref": before["agent"],
    }
    for attempt in (1, 2):
        with pytest.raises(Retry):
            await jobs.retire_moved_engine_agent({"job_try": attempt}, payload)
    assert alarms == []
    assert await jobs.retire_moved_engine_agent({"job_try": 3}, payload) == "calls_not_kept"
    assert alarms == ["engine_agent_calls_not_kept"]
    assert old.deleted == []


async def test_an_erased_accounts_engine_agents_are_deleted_and_a_closed_ones_are_kept(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A closing can be undone, and its numbers go back on the same engine agents. An erasure
    cannot: our rows still name the agents, its calls have no copy here, and both must go."""
    old = engines["bolna"]
    monkeypatch.setattr(
        old,
        "capabilities",
        old.capabilities.model_copy(update={"agent_delete_removes_calls": True}),
    )
    handle = await account.dial(through_campaign=False)
    before = await account.refs()

    async def owed() -> list[dict[str, Any]]:
        async with untenanted_session() as session:
            rows = await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = 'retire_moved_engine_agent' "
                    "AND payload->>'tenant_id' = :t ORDER BY created_at, id"
                ),
                {"t": str(account.tenant_id)},
            )
            return list(rows.scalars())

    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET status = 'completed', ended_at = now() WHERE engine_call_id = :h"
            ),
            {"h": handle},
        )
        await closure.close_account(
            session, tenant_id=account.tenant_id, reason="Left us", closed_by=None, grace_days=0
        )
    assert await owed() == []
    async with tenant_session(account.tenant_id) as session:
        filed = await request_tenant_erasure(session, tenant_id=account.tenant_id, reason="Left us")
    done = await execute_tenant_erasure(
        {}, {"tenant_id": str(account.tenant_id), "request_id": str(filed.id)}
    )
    assert done.startswith("tenant erased")

    payloads = await owed()
    assert {p["old_ref"] for p in payloads} == set(before.values())
    # A call just over is given its time to be charged, and no longer than that.
    (rang,) = [p for p in payloads if p["old_ref"] == before["agent"]]
    with pytest.raises(Retry):
        await jobs.retire_moved_engine_agent({"job_try": 1}, rang)
    for payload in payloads:
        assert await jobs.retire_moved_engine_agent({"job_try": 3}, payload) == "retired"
    assert set(before.values()) <= set(old.deleted)


async def test_a_call_started_before_the_switch_is_read_and_ended_where_it_runs(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = await account.dial()
    assert handle.startswith("bolna:")
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    assert (await engine_for(handle).get_execution(handle)).engine_call_id == handle
    ran_on: list[str] = []

    async def stages(engine: str, *_a: Any) -> str:
        ran_on.append(f"{engine}/{acting_engine_name()}")
        return "done"

    monkeypatch.setattr(pipeline, "_ingest_stages", stages)
    await pipeline.ingest_engine_event({}, {"engine": "bolna", "execution_id": handle})
    assert ran_on == ["bolna/bolna"], "the old engine's call was settled on the new engine"

    async def after(_tenant: UUID, _call: UUID, execution_id: str, **_kw: Any) -> str:
        ran_on.append(f"{execution_id}/{acting_engine_name()}")
        return "done"

    monkeypatch.setattr(pipeline, "_post_call_stages", after)
    await pipeline.run_post_call_pipeline(
        {},
        {"tenant_id": str(uuid7()), "call_id": str(uuid7()), "execution_id": handle},
    )
    assert ran_on[1:] == [f"{handle}/bolna"], "its recording was looked for on the new engine"


def test_a_number_our_own_loop_holds_is_its_own_whatever_carrier_it_is_on() -> None:
    ref = "pipecat:plivo:+914012345678"
    assert agents_service.number_holder("plivo", ref) == "pipecat"
    assert agents_service.number_holder(None, ref) == "pipecat"


async def test_a_dial_goes_out_on_the_engine_its_campaign_is_on(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Selected, not moved yet: the campaign goes on calling from the old engine, on its own
    lines. A handle read just before the move still reaches the agent it was read for."""
    via = await engine_agent.dial_for(tenant_id=account.tenant_id, campaign_id=account.campaign_id)
    _select(monkeypatch, "pipecat")
    assert (await account.dial()).startswith("bolna:")

    await account.move("pipecat")
    assert (await account.dial()).startswith("pipecat:")
    async with tenant_session(account.tenant_id) as session:
        late = await agents_service.dispatch_call(
            session,
            tenant_id=account.tenant_id,
            agent_id=account.agent_id,
            lead_id=None,
            phone_e164="+919000000777",
            campaign=via,
        )
    assert late.startswith("bolna:")


async def test_lines_are_counted_per_engine(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calls still running on the old engine take no line from the new one."""
    for name in ("bolna", "pipecat"):
        async with untenanted_session() as session:
            # One line free on each, whatever other tests' calls still hold.
            held = await session.execute(
                text("SELECT outbound_lines_on_engine(:h, :horizon)"),
                {"h": f"^{name}:", "horizon": ENGINE_LINE_HORIZON},
            )
        monkeypatch.setattr(get_settings(), f"{name}_max_concurrent_calls", held.scalar_one() + 2)
    monkeypatch.setattr(get_settings(), "inbound_reserved_lines", 1)
    await account.dial()
    with pytest.raises(ProblemError) as full:
        await account.dial()
    assert full.value.code == agents_service.LINES_BUSY_RULE
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    assert (await account.dial()).startswith("pipecat:")


async def test_a_failing_new_engine_leaves_everything_working_where_it_was(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await account.refs()
    engines["pipecat"].down = True
    _select(monkeypatch, "pipecat")
    with pytest.raises(ProblemError):
        await account.move("pipecat")
    assert await account.refs() == before
    assert (await account.dial()).startswith("bolna:")
    async with tenant_session(account.tenant_id) as session:
        left = await session.execute(
            text(
                "SELECT count(*) FROM engine_agent_routes WHERE tenant_id = :t "
                "AND left_at IS NOT NULL"
            ),
            {"t": account.tenant_id},
        )
        assert left.scalar() == 0
    # And it moves as if nothing had happened once the engine answers.
    engines["pipecat"].down = False
    await account.move("pipecat")
    assert _all_on(await account.refs(), "pipecat")


async def test_a_number_goes_on_being_answered_by_the_engine_that_holds_it(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    own = await _number_on(account, "bolna", line=False)
    theirs = await _number_on(account, "bolna", line=True)
    await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)
    async with tenant_session(account.tenant_id) as session:
        await agents_service.publish_agent(
            session, tenant_id=account.tenant_id, agent_id=account.agent_id
        )
    before = await account.refs()
    assert engines["bolna"].inbound_agent_for(own) == before["agent"]
    assert engines["bolna"].inbound_agent_for(theirs) == before["line"]

    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    # Still answered, by what stayed behind for exactly that, and it is not cleared up.
    assert engines["bolna"].inbound_agent_for(own) == before["agent"]
    assert engines["bolna"].inbound_agent_for(theirs) == before["line"]
    assert await _retire(account, before["line"]) == "answers_a_number"

    # A change made after the move reaches the callers of that number too.
    async with tenant_session(account.tenant_id) as session:
        changed = SCRIPT.model_copy(update={"opening_line": "Good evening, we are open late."})
        await lines.save_script(session, account.line_id, changed, author="owner")
    await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)
    assert (
        await walk.refresh_left_engine_agent(
            {"job_try": 3},
            {
                "tenant_id": str(account.tenant_id),
                "agent_id": str(account.agent_id),
                "line_id": str(account.line_id),
                "engine": "bolna",
                "engine_agent_ref": before["line"],
            },
        )
        == "refreshed"
    )
    assert "open late" in engines["bolna"]._agents[before["line"]].system_prompt

    # A silence reaches it as well.
    async with tenant_session(account.tenant_id) as session:
        refs = await agents_service.answering_refs(
            session,
            row=(
                await session.execute(
                    text(agents_service._ONE_ANSWERING_AGENT_SQL), {"aid": account.agent_id}
                )
            ).one(),
        )
        assert before["line"] in refs and before["agent"] in refs

    # The number given up, what answered it goes.
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET released_at = now() WHERE engine_number_ref = :r"),
            {"r": theirs},
        )
    assert await _retire(account, before["line"]) == "retired"
    async with tenant_session(account.tenant_id) as session:
        assert await kept_ref(session, engine="bolna", like=(await account.refs())["line"]) is None


async def test_a_number_on_the_new_engine_is_answered_there_once_moved(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = await _number_on(account, "pipecat", line=True)
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    assert engines["pipecat"].inbound_agent_for(ref) == (await account.refs())["line"]


async def test_a_background_job_republishes_an_agent_where_it_is(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between selecting an engine and moving this agent, a saved setting must reach its calls
    and must not move it: a paused switch stays paused."""
    from apps.api.agents.live_apply import converge_agent

    before = await account.refs()
    _select(monkeypatch, "pipecat")
    assert (await converge_agent(tenant_id=account.tenant_id, agent_id=account.agent_id))[0] == (
        "applied"
    )
    assert await account.refs() == before


async def test_one_engines_failing_sweep_does_not_stop_the_other(
    engines: dict[str, NamedEngine],
) -> None:
    seen: list[str] = []

    async def sweep() -> str:
        seen.append(acting_engine_name())
        if acting_engine_name() == "bolna":
            raise RuntimeError("down")
        return "ok"

    with pytest.raises(RuntimeError):
        await on_every_engine(sweep)
    assert sorted(seen) == ["bolna", "pipecat"]


async def test_the_hourly_pass_reaches_every_left_engine_agent_past_its_budget(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An engine agent kept because it still answers a number stays active, so a pass that
    always asked about the oldest few would never reach the ones behind them."""
    mine = sorted(f"pipecat:{uuid.uuid4()}" for _ in range(3))
    async with tenant_session(account.tenant_id) as session:
        for ref in mine:
            await session.execute(
                text(
                    "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, "
                    "agent_id, active, left_at, created_at, updated_at) VALUES ('pipecat', :r, "
                    ":t, :a, true, now() - interval '2 hours', now(), now())"
                ),
                {"r": ref, "t": account.tenant_id, "a": account.agent_id},
            )
    async with untenanted_session() as session:
        waiting = (
            await session.execute(
                text(
                    "SELECT count(*) FROM engine_agent_routes "
                    "WHERE active AND left_at < now() - interval '1 hour'"
                )
            )
        ).scalar_one()
    queued: set[str] = set()

    async def enqueue(_job: str, payload: dict[str, Any], **_kw: Any) -> None:
        queued.add(str(payload["old_ref"]))

    monkeypatch.setattr(walk, "enqueue", enqueue)
    monkeypatch.setattr(walk, "LEFT_SWEEP_BUDGET", 2)
    for _ in range(waiting // 2 + 1):
        await walk.settle_left_engine_agents({})
    assert set(mine) <= queued


# --- the walk ------------------------------------------------------------------------------


async def _run_from_here(account: Account, to: str) -> UUID:
    """An open run whose cursor stands just before this account's agent, so the walk meets it
    and nothing other tests left."""
    async with untenanted_session() as session:
        run = await engine_switch.open_run(
            session,
            from_engine="bolna" if to == "pipecat" else "pipecat",  # type: ignore[arg-type]
            to=to,  # type: ignore[arg-type]
            requested_by=uuid.uuid4(),
        )
        await session.execute(
            text(
                "UPDATE engine_switch_runs SET cursor_tenant_id = :t, "
                "cursor_agent_id = '00000000-0000-0000-0000-000000000000' WHERE id = :id"
            ),
            {"t": account.tenant_id, "id": run.id},
        )
    return run.id


async def _only_this_account(monkeypatch: pytest.MonkeyPatch, account: Account) -> None:
    monkeypatch.setattr(
        walk,
        "_NEXT",
        text(
            "SELECT DISTINCT tenant_id, agent_id FROM engine_agent_routes "
            f"WHERE {engine_switch.AGENT_ON_ENGINE_SQL} AND engine <> :to "
            f"AND tenant_id = '{account.tenant_id}' "
            "AND (CAST(:ct AS uuid) IS NULL OR (tenant_id, agent_id) > "
            "(CAST(:ct AS uuid), CAST(:ca AS uuid))) ORDER BY tenant_id, agent_id LIMIT :n"
        ),
    )


async def _run(run_id: UUID) -> engine_switch.Run:
    async with untenanted_session() as session:
        row = (
            await session.execute(
                text(f"SELECT {engine_switch._RUN_COLUMNS} FROM engine_switch_runs WHERE id = :i"),
                {"i": run_id},
            )
        ).one()
    return engine_switch._run(row)


async def test_a_campaigns_old_engine_agent_is_not_walked_or_counted_again(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A campaign's old engine agent is kept, unmarked, until its calls settle. The walk read
    it as an agent still to move, revisiting one already moved and counting it twice."""
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "campaign_id, active, created_at, updated_at) VALUES ('bolna', :ref, :t, :a, "
                ":c, true, now(), now())"
            ),
            {
                "ref": f"bolna:kept-{uuid.uuid4().hex[:8]}",
                "t": account.tenant_id,
                "a": account.agent_id,
                "c": account.campaign_id,
            },
        )
    async with untenanted_session() as session:
        walked = (
            await session.execute(
                walk._NEXT, {"to": "pipecat", "ct": account.tenant_id, "ca": None, "n": 1000}
            )
        ).all()
        to_move = (await session.execute(engine_switch._TO_MOVE_SQL, {"to": "pipecat"})).all()
    assert all(UUID(str(row[1])) != account.agent_id for row in walked)
    assert all(UUID(str(row[1])) != account.agent_id for row in to_move)
    assert all(a.agent_id != account.agent_id for a in await engine_switch.agents_on("bolna"))


async def test_the_walk_moves_records_a_failure_and_tries_it_again(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _only_this_account(monkeypatch, account)
    _select(monkeypatch, "pipecat")
    run_id = await _run_from_here(account, "pipecat")
    engines["pipecat"].down = True
    assert (await walk.move_agents_to_engine({}, {"run_id": str(run_id)})).startswith("done")
    run = await _run(run_id)
    assert [f.agent_id for f in run.failures] == [account.agent_id]
    assert run.failures[0].code == "engine_unreachable" and run.moved == 0
    assert run.failures[0].agent and run.failures[0].client, "a hundred clients have a Front desk"
    assert _all_on(await account.refs(), "bolna")

    engines["pipecat"].down = False
    payload = {
        "run_id": str(run_id),
        "tenant_id": str(account.tenant_id),
        "agent_id": str(account.agent_id),
    }
    assert await walk.move_agent_to_engine({"job_try": 1}, payload) == "moved"
    run = await _run(run_id)
    assert run.failures == () and run.moved == 1
    assert _all_on(await account.refs(), "pipecat")

    # An earlier Try again that was waiting to ask later finds it done: one agent, counted once.
    await walk.move_agent_to_engine({"job_try": 2}, payload)
    assert (await _run(run_id)).moved == 1


async def test_a_try_again_is_shown_until_it_is_answered(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _only_this_account(monkeypatch, account)
    _select(monkeypatch, "pipecat")
    run_id = await _run_from_here(account, "pipecat")
    engines["pipecat"].down = True
    await walk.move_agents_to_engine({}, {"run_id": str(run_id)})
    async with untenanted_session() as session:
        assert await engine_switch.retry_failed(session, agent_id=account.agent_id) == 1
    assert (await _run(run_id)).failures[0].trying
    async with untenanted_session() as session:
        assert await engine_switch.retry_failed(session, agent_id=None) == 0, "queued twice"

    # It failed in a way worth trying later: the person who pressed is told now.
    payload = {
        "run_id": str(run_id),
        "tenant_id": str(account.tenant_id),
        "agent_id": str(account.agent_id),
    }
    with pytest.raises(Retry):
        await walk.move_agent_to_engine({"job_try": 1}, payload)
    assert [f.trying for f in (await _run(run_id)).failures] == [False]


async def test_an_agent_a_resumed_walk_moves_is_no_longer_listed_as_not_moved(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _only_this_account(monkeypatch, account)
    monkeypatch.setattr(walk, "STOP_AFTER_UNAVAILABLE", 1)
    monkeypatch.setattr(walk, "alert", lambda *_a, **_kw: None)
    _select(monkeypatch, "pipecat")
    run_id = await _run_from_here(account, "pipecat")
    engines["pipecat"].down = True
    assert (await walk.move_agents_to_engine({}, {"run_id": str(run_id)})).startswith("paused")
    assert len((await _run(run_id)).failures) == 1
    engines["pipecat"].down = False
    async with untenanted_session() as session:
        await engine_switch.set_paused(session, paused=False)
    assert (await walk.move_agents_to_engine({}, {"run_id": str(run_id)})).startswith("done")
    run = await _run(run_id)
    assert run.failures == () and run.moved == 1


async def test_a_paused_or_reversed_run_moves_nobody(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _only_this_account(monkeypatch, account)
    _select(monkeypatch, "pipecat")
    run_id = await _run_from_here(account, "pipecat")
    async with untenanted_session() as session:
        await engine_switch.set_paused(session, paused=True)
    assert await walk.move_agents_to_engine({}, {"run_id": str(run_id)}) == "not_claimed"
    assert _all_on(await account.refs(), "bolna")
    async with untenanted_session() as session:
        await engine_switch.set_paused(session, paused=False)

    # Changing one's mind half way: the first run is called off, its job does nothing more.
    _select(monkeypatch, "bolna")
    back = await _run_from_here(account, "bolna")
    assert (await _run(run_id)).status == "cancelled"
    assert await walk.move_agents_to_engine({}, {"run_id": str(run_id)}) == "not_claimed"
    assert (await walk.move_agents_to_engine({}, {"run_id": str(back)})).startswith("done")
    assert _all_on(await account.refs(), "bolna")


async def _lease_of(run_id: UUID) -> object:
    async with untenanted_session() as session:
        return (
            await session.execute(
                text("SELECT lease_until FROM engine_switch_runs WHERE id = :i"), {"i": run_id}
            )
        ).scalar()


async def test_a_walk_that_meets_the_old_selection_lets_go_and_asks_again_soon(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch commits the selection with the run; a worker that has not read it yet must
    not keep the run claimed for the whole lease, or moving starts minutes late."""
    await _only_this_account(monkeypatch, account)
    queued: list[tuple[str, dict[str, Any]]] = []

    async def enqueue(job: str, *args: Any, **kwargs: Any) -> str:
        queued.append((job, kwargs))
        return "queued"

    monkeypatch.setattr(walk, "enqueue", enqueue)
    _select(monkeypatch, "pipecat")
    run_id = await _run_from_here(account, "pipecat")
    _select(monkeypatch, "bolna")
    assert await walk.move_agents_to_engine({}, {"run_id": str(run_id)}) == "not_selected"
    assert await _lease_of(run_id) is None
    assert [job for job, _ in queued] == ["move_agents_to_engine"]
    assert queued[0][1]["_defer_by"] == walk.SELECTION_WAIT_S

    _select(monkeypatch, "pipecat")
    assert (await walk.move_agents_to_engine({}, {"run_id": str(run_id)})).startswith("done")
    assert _all_on(await account.refs(), "pipecat")


async def test_a_pause_and_resume_mid_batch_leaves_one_walker_and_one_count(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pause and Resume pressed while an agent is being moved: the walk queued by Resume finds
    the run still held and does nothing, and the agent is counted once."""
    await _only_this_account(monkeypatch, account)
    monkeypatch.setattr(walk, "BATCH_SIZE", 1)
    _select(monkeypatch, "pipecat")
    run_id = await _run_from_here(account, "pipecat")
    real_move = walk.move_one
    second: list[str] = []

    async def move_one(**kwargs: Any) -> bool:
        if not second:
            second.append("asked")
            async with untenanted_session() as session:
                await engine_switch.set_paused(session, paused=True)
            async with untenanted_session() as session:
                await engine_switch.set_paused(session, paused=False)
            second[0] = await walk.move_agents_to_engine({}, {"run_id": str(run_id)})
        return await real_move(**kwargs)

    monkeypatch.setattr(walk, "move_one", move_one)
    assert (await walk.move_agents_to_engine({}, {"run_id": str(run_id)})).startswith("continued")
    assert second == ["not_claimed"]
    run = await _run(run_id)
    assert run.status == "running" and run.moved == 1
    assert _all_on(await account.refs(), "pipecat")


async def test_the_walk_stops_itself_when_the_new_engine_does_not_answer(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _only_this_account(monkeypatch, account)
    raised: list[str] = []
    monkeypatch.setattr(walk, "alert", lambda _stage, code, **_kw: raised.append(code))
    monkeypatch.setattr(walk, "STOP_AFTER_UNAVAILABLE", 1)
    _select(monkeypatch, "pipecat")
    engines["pipecat"].down = True
    run_id = await _run_from_here(account, "pipecat")
    assert (await walk.move_agents_to_engine({}, {"run_id": str(run_id)})).startswith("paused")
    assert (await _run(run_id)).status == "paused" and raised == ["engine_switch_paused"]
    assert (await account.dial()).startswith("bolna:")


async def test_the_preview_names_the_agents_and_the_numbers_that_stay_behind(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every other test's agents are listed too.
    await _number_on(account, "bolna", line=True)
    found = await engine_switch.preview("pipecat")
    mine = next(a for a in found.agents if a.agent_id == account.agent_id)
    assert (mine.lines, mine.campaigns) == (1, 1)
    # Who it is and what is next is the New numbers list's; the switch says how many.
    assert found.to_move.clients >= 1
    assert _all_on(await account.refs(), "bolna"), "a preview moved something"


async def test_a_number_left_behind_is_listed_until_the_client_has_another(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch is finished and the campaign rings nobody: the operator still sees the number
    to replace, and the client is told, until a number of the new engine makes its calls."""
    from apps.api.crm.attention import stalled_campaigns

    async def told() -> list[str]:
        async with tenant_session(account.tenant_id) as session:
            found = await stalled_campaigns(session)
            assert found.total == len(found.items)
            return [str(item.rule) for item in found.items]

    async def to_replace() -> int:
        async with tenant_session(account.tenant_id) as session:
            held = await new_numbers.held_numbers(session)
        return sum(n.engine not in (None, "pipecat") and n.in_use for n in held)

    ref = await _number_on(account, "bolna", line=True)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET released_at = now() WHERE provider = 'pipecat'")
        )
        await session.execute(
            text(
                "UPDATE campaigns SET number_id = (SELECT id FROM phone_numbers WHERE "
                "engine_number_ref = :r) WHERE id = :c"
            ),
            {"r": ref, "c": account.campaign_id},
        )
        await session.execute(
            text(
                "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, status) "
                "VALUES (:i, :t, :c, '+919000000123', 'pending')"
            ),
            {"i": uuid7(), "t": account.tenant_id, "c": account.campaign_id},
        )
    _select(monkeypatch, "pipecat")
    # Not moved yet: the campaign still calls from the engine its number is on.
    assert await told() == []
    await account.move("pipecat")
    assert await told() == [agents_service.NUMBER_NOT_ON_CARRIER_RULE]
    async with tenant_session(account.tenant_id) as session:
        reasons = await dispatch_blockers(
            session, tenant_id=account.tenant_id, campaign_id=account.campaign_id
        )
    numbered = [b.rule for b in reasons if b.rule.startswith("number_")]
    assert numbered == [agents_service.NUMBER_NOT_ON_CARRIER_RULE], "one reason for one number"
    assert await to_replace() == 1

    given = await _number_on(account, "pipecat", line=False)
    assert await told() == []
    # Every call from a number the client has not confirmed is refused (D-941), and each
    # contact's refusal alone left the campaign reading "Calling".
    with monkeypatch.context() as rule:
        rule.setattr(autodialer, "enforced_from", lambda: date(2026, 10, 1))
        assert await told() == [autodialer.A2P_DECLARATION_MISSING_RULE]
        async with tenant_session(account.tenant_id) as session:
            why = await not_calling_reasons(
                session,
                tenant_id=account.tenant_id,
                campaign_id=account.campaign_id,
                agent_status="live",
            )
        assert autodialer.A2P_DECLARATION_MISSING_RULE in {b.rule for b in why}
        async with tenant_session(account.tenant_id) as session:
            lines_out = await agents_service.caller_lines(session, agent_id=account.agent_id)
            await autodialer.record_declaration(
                session,
                tenant_id=account.tenant_id,
                notified_on=date(2026, 10, 1),
                recorded_by=await session.scalar(
                    text("SELECT user_id FROM memberships WHERE role = 'owner' LIMIT 1")
                ),
                attestation_version=autodialer.DECLARATION_VERSION,
                attestation_sha256=autodialer.DECLARATION_TEXT_SHA256,
                declared_clis=[line.e164 for line in lines_out],
            )
        assert await told() == []
    async with tenant_session(account.tenant_id) as session:
        shown = await campaign_progress(session, account.campaign_id)
        assert shown["number_e164"] == await session.scalar(
            text("SELECT e164 FROM phone_numbers WHERE engine_number_ref = :r"), {"r": given}
        ), "the campaign page names the number that calls, not the one it lost"


async def test_each_recording_is_fetched_as_its_engine_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The leg a person took is fetched with our key where the engine asks for it, and from
    the call's own link where it does not."""

    def described(leg: str) -> Any:
        return lambda _snapshot: SimpleNamespace(url=f"https://engine.example/{leg}")

    fetched: list[tuple[str, str | None, bool]] = []

    async def copied(
        _tenant: UUID,
        _call: UUID,
        *,
        source_url: str | None,
        leg: str,
        column: str,
        engine_source: Any = None,
    ) -> str:
        fetched.append((leg, source_url, engine_source is not None))
        return "copied"

    snapshot: Any = SimpleNamespace(
        recording_url="https://link.example/call",
        handoff=SimpleNamespace(recording_url="https://link.example/transfer"),
    )
    monkeypatch.setattr(pipeline, "_copy_recording_once", copied)
    engine = SimpleNamespace(recording_source=described("call"))
    monkeypatch.setattr(pipeline, "get_engine", lambda: engine)
    await pipeline._copy_recordings(uuid7(), uuid7(), snapshot)
    engine.transfer_recording_source = described("transfer")
    await pipeline._copy_recordings(uuid7(), uuid7(), snapshot)
    assert fetched == [
        ("call", "https://engine.example/call", True),
        ("transfer", "https://link.example/transfer", False),
        ("call", "https://engine.example/call", True),
        ("transfer", "https://engine.example/transfer", True),
    ]


async def test_every_agent_that_could_not_be_moved_is_kept_and_tried_again() -> None:
    """One left out of the list stays on the engine being left with nobody told."""
    run_id = uuid7()
    many = 205
    failures = [
        {
            "tenant_id": str(uuid.uuid4()),
            "agent_id": str(uuid.uuid4()),
            "code": "x",
            "at": datetime.now(UTC).isoformat(),
        }
        for _ in range(many)
    ]
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE engine_switch_runs SET status = 'cancelled', finished_at = now() "
                "WHERE status IN ('running', 'paused')"
            )
        )
        await session.execute(
            text(
                "INSERT INTO engine_switch_runs (id, from_engine, to_engine, status, failures, "
                "finished_at, created_at) VALUES (:id, 'pipecat', 'bolna', 'done', "
                "CAST(:f AS jsonb), now(), now() + interval '1 hour')"
            ),
            {"id": run_id, "f": json.dumps(failures[:-1])},
        )
        await session.execute(
            walk._ADD_FAILURE, {"id": run_id, "failure": json.dumps(failures[-1:])}
        )
        run = await engine_switch.latest_run(session)
        assert run is not None and run.id == run_id and len(run.failures) == many
        assert await engine_switch.retry_failed(session, agent_id=None) == many
        await session.rollback()


async def test_an_engine_said_to_be_gone_is_not_asked_though_a_key_is_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = get_settings()
    monkeypatch.setattr(cfg, "engine", "pipecat")
    monkeypatch.setattr(cfg, "bolna_api_key", "bn_test")
    engine_module.reset_engine_cache()
    try:

        def asked() -> set[str]:
            return {engine.name for engine in engine_module.engines_holding_credentials()}

        assert "bolna" in asked()
        assert engine_module.number_holder_in_reach("bolna")
        assert engine_in_reach("bolna:ag_1") == "bolna"
        monkeypatch.setattr(cfg, "closed_engines", "bolna")
        assert "bolna" not in asked()
        assert not engine_module.number_holder_in_reach("bolna")
        assert engine_in_reach("bolna:ag_1") is None
        # The one selected is always asked, whatever the list says.
        monkeypatch.setattr(cfg, "engine", "bolna")
        assert "bolna" in asked()
    finally:
        engine_module.reset_engine_cache()


async def test_gone_is_written_down_and_taken_back_when_the_engine_is_used_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = uuid.uuid4()

    async def stored(session: Any) -> Any:
        return await session.scalar(
            text("SELECT value FROM platform_settings WHERE key = 'closed_engines'")
        )

    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin},
        )
        await engine_gone.stop_asking(session, "pipecat", actor_id=admin)
        assert await stored(session) == "pipecat"
        assert not await engine_gone.ask_again(session, "bolna", actor_id=admin)
        # This process has not read either save back yet: the list is the committed one, so
        # saying a second engine is gone keeps the first, and using it again finds it.
        monkeypatch.setattr(get_settings(), "closed_engines", "")
        await engine_gone.stop_asking(session, "bolna", actor_id=admin)
        assert await stored(session) == "bolna,pipecat"
        assert await engine_gone.ask_again(session, "bolna", actor_id=admin)
        assert await stored(session) == "pipecat"
        # Nor is an engine used again put back from a list read before that save.
        monkeypatch.setattr(get_settings(), "closed_engines", "bolna,pipecat")
        await engine_gone.stop_asking(session, "pipecat", actor_id=admin)
        assert await stored(session) == "pipecat"
        owed = await session.scalar(
            text("SELECT count(*) FROM outbox_messages WHERE job = 'push_bolna_keys'")
        )
        assert owed >= 1, "Bolna was sent no key saved meanwhile"
        await session.rollback()
