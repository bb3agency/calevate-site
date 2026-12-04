"""What stays on the engine an agent moved off, and what its calls and numbers do meanwhile
(D-1098, over `engine_switch_test`'s two engines).

1. A number is pointed at whoever answers it now, or at nobody, on the engine that holds it.
2. Once an agent has moved, what its test calls rang through on the old engine is given back.
3. A change that the old engine accepts but does not run is never reported as reaching the
   callers of a number left there.
4. A campaign whose number stayed behind calls from another of the client's numbers, and waits
   on the holds of the engine its next dial would go out on.
5. The dial tick goes on for an engine being left, unless that one is held too.
6. Moving there and back leaves nothing behind, and every agent is listed where it works.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from apps.api.agents import lifecycle
from apps.api.agents import service as agents_service
from apps.api.agents.service import InboundRouting
from apps.api.agents.verification import PublishVerification
from apps.api.campaigns import engine_agent
from apps.api.campaigns import service as campaigns
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import dial_lines, get_engine, on_engine, outage
from apps.api.engine.dial_lines import DialOrigin
from apps.api.engine.vendor_http import EngineRejectedError, ThrottleScope
from apps.api.ops import engine_switch
from apps.workers import campaign_dispatch
from apps.workers import engine_switch as walk
from arq import Retry
from sqlalchemy import text
from tests.engine_switch_test import (  # noqa: F401 - pytest fixtures
    Account,
    NamedEngine,
    _number_on,
    _retire,
    _select,
    account,
    engines,
)
from tests.test_holder_give_back_test import _draft_line, _owed

pytestmark = pytest.mark.rls


@pytest_asyncio.fixture(autouse=True)
async def _no_hold_left_behind() -> AsyncIterator[None]:
    yield
    keys = [*outage.state_keys(), *[k async for k in get_redis().scan_iter("*dial_backoff*")]]
    await get_redis().delete(*keys)


async def _number_id(mine: Account, ref: str) -> UUID:
    async with tenant_session(mine.tenant_id) as session:
        found = await session.execute(
            text("SELECT id FROM phone_numbers WHERE engine_number_ref = :r"), {"r": ref}
        )
        return UUID(str(found.scalar_one()))


async def _route(mine: Account, number_id: UUID) -> InboundRouting:
    async with tenant_session(mine.tenant_id) as session:
        return await agents_service.route_number(session, number_id=number_id)


async def _exec(mine: Account, sql: str, **params: Any) -> None:
    async with tenant_session(mine.tenant_id) as session:
        await session.execute(text(sql), params)


async def test_what_cannot_go_never_keeps_the_rest_from_being_asked(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The oldest are the ones most likely to stay: their engine closed, or their number is kept.
    Asked first every hour, they used the whole allowance and a newer one was never asked."""
    asked: set[str] = set()

    async def queued(_job: str, payload: dict[str, Any], **_more: Any) -> None:
        asked.add(str(payload["old_ref"]))

    _select(monkeypatch, "pipecat")
    monkeypatch.setattr(walk, "enqueue", queued)
    monkeypatch.setattr(walk, "LEFT_SWEEP_BUDGET", 3)
    monkeypatch.setattr(walk, "engines_holding_credentials", lambda: list(engines.values()))
    mark = uuid.uuid4().hex[:8]
    kept = [f"bolna:kept{mark}{n}" for n in range(4)]
    closed = [f"gone{mark}{n}" for n in range(4)]
    newest = f"bolna:newest{mark}"
    for days, (engine, ref) in enumerate(
        [*(("thinnest", r) for r in closed), *(("bolna", r) for r in kept), ("bolna", newest)]
    ):
        await _exec(
            account,
            "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
            "active, left_at) VALUES (:e, :r, :t, :a, true, now() - make_interval(days => :d))",
            e=engine,
            r=ref,
            t=account.tenant_id,
            a=account.agent_id,
            d=60 - days,
        )
    try:
        # Enough hours to come round whatever other tests left waiting.
        async with untenanted_session() as session:
            waiting = await session.scalar(
                text(
                    "SELECT count(*) FROM engine_agent_routes WHERE active AND left_at IS NOT NULL"
                )
            )
        for hour in range(int(waiting or 0) // 3 + 1):
            monkeypatch.setattr(walk, "time", SimpleNamespace(time=lambda at=hour: at * 3600.0))
            await walk.settle_left_engine_agents({})
    finally:
        await _exec(
            account, "DELETE FROM engine_agent_routes WHERE engine_agent_ref LIKE :m", m=f"%{mark}%"
        )
    assert {newest, *kept} <= asked
    assert not asked & set(closed)


# --- 1. who answers a number ---------------------------------------------------------------


async def test_a_number_is_pointed_at_whoever_answers_it_now(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    ref = await _number_on(account, "bolna", line=False)
    number_id = await _number_id(account, ref)
    refs = await account.refs()
    bolna = engines["bolna"]

    assert (await _route(account, number_id)).bound == 1
    assert bolna.inbound_agent_for(ref) == refs["agent"]

    # Given to a line that is live, it is the line that answers; off the line's, nobody does.
    await _exec(
        account,
        "UPDATE phone_numbers SET inbound_line_id = :l WHERE id = :i",
        l=account.line_id,
        i=number_id,
    )
    assert (await _route(account, number_id)).bound == 1
    assert bolna.inbound_agent_for(ref) == refs["line"]
    draft = await _draft_line(account.tenant_id, account.agent_id)
    await _exec(
        account, "UPDATE phone_numbers SET inbound_line_id = :l WHERE id = :i", l=draft, i=number_id
    )
    assert (await _route(account, number_id)).released == 1
    assert bolna.inbound_agent_for(ref) is None

    # Its agent answers it again, until the agent takes no incoming calls.
    await _exec(
        account, "UPDATE phone_numbers SET inbound_line_id = NULL WHERE id = :i", i=number_id
    )
    assert (await _route(account, number_id)).bound == 1
    await _exec(
        account, "UPDATE agents SET direction = 'outbound' WHERE id = :a", a=account.agent_id
    )
    assert (await _route(account, number_id)).released == 1

    # Nobody's number, and one its client gave up.
    await _exec(account, "UPDATE phone_numbers SET agent_id = NULL WHERE id = :i", i=number_id)
    assert (await _route(account, number_id)).released == 1
    await _exec(account, "UPDATE phone_numbers SET released_at = now() WHERE id = :i", i=number_id)
    assert await _route(account, number_id) == InboundRouting(0, 0, 0, 0)


async def test_a_number_whose_agent_was_never_put_live_answers_nobody(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    ref = await _number_on(account, "bolna", line=False)
    number_id = await _number_id(account, ref)
    assert (await _route(account, number_id)).bound == 1
    await _exec(
        account, "UPDATE agents SET engine_agent_ref = NULL WHERE id = :a", a=account.agent_id
    )
    assert (await _route(account, number_id)).released == 1
    assert engines["bolna"].inbound_agent_for(ref) is None


async def test_a_number_on_an_engine_that_attaches_its_own_is_left_to_that_engine(
    account: Account,  # noqa: F811
) -> None:
    """ThinnestAI's numbers are attached by the attachment sync, never by this one."""
    ref = await _number_on(account, "thinnest", line=False)
    async with tenant_session(account.tenant_id) as session:
        routed = await agents_service.route_inbound_numbers(
            session,
            get_engine(),
            agent_id=account.agent_id,
            ref=(await account.refs())["agent"],
            answers=True,
        )
    # Counted, so a live agent whose only number is held there is not alarmed as answering none.
    assert routed == InboundRouting(bound=0, released=0, failed=0, unsupported=1)
    assert await _route(account, await _number_id(account, ref)) == InboundRouting(0, 0, 0, 0)


# --- 2. what test calls rang through -------------------------------------------------------


async def test_test_holders_on_the_old_engine_are_given_back_once_the_agent_has_moved(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = await _draft_line(account.tenant_id, account.agent_id)
    async with tenant_session(account.tenant_id) as session:
        line_ref = await agents_service.publish_line(
            session, tenant_id=account.tenant_id, line_id=draft, test=True
        )
    campaign_id, campaign_ref = uuid7(), f"bolna:draft{uuid.uuid4().hex[:8]}"
    copy_ref = f"bolna:copy{uuid.uuid4().hex[:8]}"
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
                "engine_agent_ref) VALUES (:i, :t, :a, 'Not started', 'service', 'draft', :r)"
            ),
            {"i": campaign_id, "t": account.tenant_id, "a": account.agent_id, "r": campaign_ref},
        )
        await agents_service._record_test_copy(
            session, None, tenant_id=account.tenant_id, agent_id=account.agent_id, ref=copy_ref
        )
    # One already made where the agent is going.
    kept_campaign, kept_campaign_ref = uuid7(), f"pipecat:kept{uuid.uuid4().hex[:8]}"
    await _exec(
        account,
        "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
        "engine_agent_ref) VALUES (:i, :t, :a, 'Not started either', 'service', 'draft', :r)",
        i=kept_campaign,
        t=account.tenant_id,
        a=account.agent_id,
        r=kept_campaign_ref,
    )
    kept_line = await _draft_line(account.tenant_id, account.agent_id)
    kept_ref = f"pipecat:kept{uuid.uuid4().hex[:8]}"
    await _exec(
        account,
        "UPDATE inbound_lines SET engine_agent_ref = :r WHERE id = :l",
        r=kept_ref,
        l=kept_line,
    )

    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    for ref in (line_ref, campaign_ref, copy_ref):
        assert await _owed(account.tenant_id, ref) == 1, f"{ref} was left on the old engine"
    assert await _owed(account.tenant_id, kept_ref) == 0
    assert await _owed(account.tenant_id, kept_campaign_ref) == 0
    async with tenant_session(account.tenant_id) as session:
        held = await session.execute(
            text(
                "SELECT (SELECT engine_agent_ref FROM inbound_lines WHERE id = :l), "
                "(SELECT engine_agent_ref FROM campaigns WHERE id = :c), "
                "(SELECT engine_agent_ref FROM inbound_lines WHERE id = :k)"
            ),
            {"l": draft, "c": campaign_id, "k": kept_line},
        )
        assert tuple(held.one()) == (None, None, kept_ref)
        assert await agents_service.test_copy_ref(session, account.agent_id) is None
        # Asked again, there is nothing left there to give back.
        again = await agents_service.give_back_test_holders_elsewhere(
            session, tenant_id=account.tenant_id, agent_id=account.agent_id, engine="pipecat"
        )
    assert again == 0


async def test_an_agent_coming_back_to_one_the_engine_has_deleted_is_made_again(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = await account.refs()
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    update = engines["bolna"].update_agent

    async def gone(ref: Any, cfg: Any) -> None:
        if ref == before["agent"]:
            raise EngineRejectedError(status=404)
        await update(ref, cfg)

    monkeypatch.setattr(engines["bolna"], "update_agent", gone)
    # The fake names an agent by its tag; the one deleted by hand is not handed out again.
    monkeypatch.setattr(
        engines["bolna"], "create_agent", _new_agent(engines["bolna"].create_agent, before["agent"])
    )
    _select(monkeypatch, "bolna")
    await account.move("bolna")
    back = (await account.refs())["agent"]
    assert back.startswith("bolna:") and back != before["agent"]
    assert (await account.dial(through_campaign=False)).startswith("bolna:")


def _new_agent(create: Any, taken: str) -> Any:
    async def made(cfg: Any) -> Any:
        ref = await create(cfg)
        return f"{ref}x" if ref == taken else ref

    return made


# --- 3. a change for callers of a number left behind ---------------------------------------


async def test_a_change_the_old_engine_does_not_run_is_tried_again_and_then_said(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _number_on(account, "bolna", line=False)
    before = await account.refs()
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")

    async def stale(*_a: Any, **_kw: Any) -> PublishVerification:
        return PublishVerification(
            state="not_applied",
            prompt_applied=False,
            disclosure_applied=True,
            prompt_disclosure_applied=True,
            truthful_answer_applied=True,
            confidentiality_applied=True,
            voice_applied=True,
            handoff_applied=True,
            detail="It still says the old opening.",
        )

    raised: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(walk, "alert", lambda _stage, code, **kw: raised.append((code, kw)))
    payload = {
        "tenant_id": str(account.tenant_id),
        "agent_id": str(account.agent_id),
        "line_id": None,
        "engine": "bolna",
        "engine_agent_ref": before["agent"],
    }
    with monkeypatch.context() as patched:
        patched.setattr(agents_service, "verify_publish", stale)
        with pytest.raises(Retry):
            await walk.refresh_left_engine_agent({"job_try": 1}, payload)
        assert raised == []
        assert await walk.refresh_left_engine_agent({"job_try": 99}, payload) == "not_refreshed"
        [(code, said)] = raised
        assert code == "left_engine_agent_not_refreshed"
        assert "engine_publish_not_applied" in said["detail"]
    assert await walk.refresh_left_engine_agent({"job_try": 1}, payload) == "refreshed"


async def test_a_line_held_to_forward_is_told_on_the_old_engine_in_the_way_it_can(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The engine in use hands callers to the owner's phone; the one a number was left on can
    only change what its agent says, so its callers are not left with the broken voice."""
    await _number_on(account, "bolna", line=False)
    before = await account.refs()
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    now = await account.refs()
    forwarded: list[str] = []

    async def forward_line(ref: str, **said: str) -> None:
        assert said["phone_e164"] == "+919000000071"
        forwarded.append(ref)

    here, left = engines["pipecat"], engines["bolna"]
    monkeypatch.setattr(here, "forward_line", forward_line, raising=False)

    async def hold(forward_to: str | None = "+919000000071") -> str:
        async with tenant_session(account.tenant_id) as session:
            return await agents_service.apply_healer_silence(
                session,
                here,
                tenant_id=account.tenant_id,
                agent_id=account.agent_id,
                forward_to=forward_to,
            )

    ordinary = left._agents[before["agent"]]
    monkeypatch.setattr(
        left, "capabilities", left.capabilities.model_copy(update={"script_override": False})
    )
    assert await hold() == "forwarded"
    assert await hold(None) == "paused"
    assert left._agents[before["agent"]] == ordinary, "told what it cannot be told"
    monkeypatch.setattr(
        left, "capabilities", left.capabilities.model_copy(update={"script_override": True})
    )
    assert await hold() == "forwarded"
    assert left._agents[before["agent"]].system_prompt != ordinary.system_prompt
    assert set(forwarded) == {now["agent"], now["line"]}


async def test_a_lines_config_is_composed_as_its_publish_sent_it(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    ref = (await account.refs())["line"]
    async with tenant_session(account.tenant_id) as session:
        agent = await agents_service._load_agent(session, account.tenant_id, account.agent_id)
        now = await agents_service.holder_config(
            session,
            tenant_id=account.tenant_id,
            agent=agent,
            kind="line",
            holder_id=account.line_id,
        )
    assert now is not None
    assert now.system_prompt == engines["bolna"]._agents[ref].system_prompt


async def test_a_line_deleted_since_is_worked_on_the_selected_engine(
    account: Account,  # noqa: F811
) -> None:
    async with tenant_session(account.tenant_id) as session:
        assert await agents_service.engine_of_holder(session, line_id=uuid7()) == "bolna"


# --- 4. the campaign's number, and its holds -----------------------------------------------


async def _e164(mine: Account, ref: str) -> str:
    async with tenant_session(mine.tenant_id) as session:
        found = await session.execute(
            text("SELECT e164 FROM phone_numbers WHERE engine_number_ref = :r"), {"r": ref}
        )
        return str(found.scalar_one())


async def test_another_of_the_clients_numbers_stands_in_for_one_that_stayed_behind(
    account: Account,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen = await _number_on(account, "bolna", line=False)
    there = await _number_on(account, "pipecat", line=False)
    number_id = await _number_id(account, chosen)

    async def rings_from(engine: str) -> str | None:
        with on_engine(engine):  # type: ignore[arg-type]
            async with tenant_session(account.tenant_id) as session:
                return await agents_service.resolve_caller_id(
                    session, agent_id=account.agent_id, number_id=number_id
                )

    assert await rings_from("bolna") == await _e164(account, chosen)
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    assert await rings_from("pipecat") == await _e164(account, there)

    # One the client gave up has no stand-in: the campaign says which number it calls from.
    await _exec(account, "UPDATE phone_numbers SET provider = NULL WHERE id = :i", i=number_id)
    with pytest.raises(ProblemError) as refused:
        await rings_from("pipecat")
    assert refused.value.code == agents_service.CAMPAIGN_NUMBER_UNAVAILABLE_CODE


async def test_a_running_campaign_whose_number_was_given_up_says_so_until_there_is_another(
    account: Account,  # noqa: F811
) -> None:
    """Nothing can change a running campaign's number: with none left it says so, rather than
    claiming and refunding its people for good, and with another it goes on by itself."""
    number_id = await _number_id(account, await _number_on(account, "bolna", line=False))
    await _exec(
        account,
        "UPDATE campaigns SET number_id = :n WHERE id = :c",
        n=number_id,
        c=account.campaign_id,
    )

    async def number_rules() -> set[str]:
        async with tenant_session(account.tenant_id) as session:
            found = await campaigns.dispatch_blockers(
                session, tenant_id=account.tenant_id, campaign_id=account.campaign_id
            )
        return {blocker.rule for blocker in found if blocker.rule.startswith("number")}

    assert await number_rules() == set()
    # The account's other numbers too, so nothing is left to call from.
    await _exec(account, "UPDATE phone_numbers SET released_at = now()")
    assert await number_rules() == {agents_service.NUMBER_NOT_ON_CARRIER_RULE}

    another = await _number_on(account, "bolna", line=False)
    assert await number_rules() == set()
    async with tenant_session(account.tenant_id) as session:
        with on_engine("bolna"):
            rings_from = await agents_service.resolve_caller_id(
                session, agent_id=account.agent_id, number_id=number_id
            )
    assert rings_from == await _e164(account, another)


async def test_a_campaign_with_no_number_at_all_is_told_to_get_one(
    account: Account,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check said to confirm the calling numbers of a client that has none to confirm."""
    for module in ("compliance.autodialer", "campaigns.service"):
        monkeypatch.setattr(f"apps.api.{module}.enforcement_active", lambda: True)
    await _exec(
        account, "UPDATE campaigns SET number_id = NULL WHERE id = :c", c=account.campaign_id
    )
    await _exec(account, "UPDATE phone_numbers SET released_at = now()")

    async def about_numbers() -> tuple[list[str], list[str], list[str]]:
        async with tenant_session(account.tenant_id) as session:
            asked = {"tenant_id": account.tenant_id, "campaign_id": account.campaign_id}
            before = await campaigns.launch_blockers(session, **asked)
            while_running = await campaigns.not_calling_reasons(
                session, **asked, agent_status="live"
            )
            listed = await campaigns.campaigns_stopped_by_their_number(
                session, tenant_id=account.tenant_id
            )
        return (
            [b.rule for b in before if b.rule.startswith(("number_", "a2p_"))],
            [b.rule for b in while_running if b.rule.startswith(("number_", "a2p_"))],
            [c.rule for c in listed],
        )

    await _exec(
        account,
        "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, status) "
        "VALUES (:i, :t, :c, '+919000000123', 'pending')",
        i=uuid7(),
        t=account.tenant_id,
        c=account.campaign_id,
    )
    missing = [agents_service.NUMBER_MISSING_RULE]
    assert await about_numbers() == (missing, missing, missing)

    await _number_on(account, "bolna", line=False)
    before, running, listed = await about_numbers()
    assert before == running == listed
    assert before and before[0].startswith("a2p_"), "now there is one to confirm"


async def test_a_campaign_waits_on_the_holds_of_the_engine_it_would_dial_on(
    account: Account,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = await _number_on(account, "bolna", line=False)
    number_id = await _number_id(account, ref)
    via = await engine_agent.dial_for(tenant_id=account.tenant_id, campaign_id=account.campaign_id)
    monkeypatch.setattr(outage, "alert", lambda *_a, **_kw: None)

    async def wait(chosen: UUID | None = number_id, *, through: Any = via) -> float:
        async with tenant_session(account.tenant_id) as session:
            return await agents_service.campaign_dial_backoff_s(
                session, agent_id=account.agent_id, number_id=chosen, via=through
            )

    # Selected but not moved: this campaign still dials on `bolna`.
    _select(monkeypatch, "pipecat")
    assert await wait() == 0.0
    with on_engine("bolna"):
        await dial_lines.start_dial_backoff(
            None,
            scope=ThrottleScope.NUMBER,
            origin=DialOrigin(workspace=None, number_key=str(number_id)),
        )
    numbers_wait = await wait()
    assert outage.PROBE_INTERVAL_S < numbers_wait <= dial_lines.ENGINE_BACKOFF_MAX_S
    assert 0.0 < await wait(through=None) <= numbers_wait
    # An agent holding no engine agent has nothing to wait for; the gate says why it cannot call.
    async with tenant_session(account.tenant_id) as session:
        assert (
            await agents_service.campaign_dial_backoff_s(
                session, agent_id=uuid7(), number_id=None, via=None
            )
            == 0.0
        )
    # A number the dial would refuse anyway is refused there, with what to fix.
    assert await wait(uuid7()) == 0.0

    for _ in range(outage.TRIP_AFTER_FAILURES):
        await outage.note_dial_failure()
    assert await wait() > outage.PROBE_INTERVAL_S, "another engine's outage held this campaign"
    with on_engine("bolna"):
        for _ in range(outage.TRIP_AFTER_FAILURES):
            await outage.note_dial_failure()
    assert await wait() == outage.PROBE_INTERVAL_S


# --- 5. the tick ---------------------------------------------------------------------------


async def test_the_tick_goes_on_for_an_engine_being_left_until_that_one_is_held_too(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(outage, "alert", lambda *_a, **_kw: None)
    _select(monkeypatch, "pipecat")
    unused = NamedEngine(f"none-{uuid.uuid4().hex[:6]}")
    in_reach = [engines["pipecat"], unused]
    monkeypatch.setattr(campaign_dispatch, "engines_holding_credentials", lambda: in_reach)
    assert not await campaign_dispatch._another_engine_dials(), "nothing of ours is there"
    in_reach.append(engines["bolna"])
    assert await campaign_dispatch._another_engine_dials()
    with on_engine("bolna"):
        for _ in range(outage.TRIP_AFTER_FAILURES):
            await outage.note_dial_failure()
    assert not await campaign_dispatch._another_engine_dials()


# --- 6. going there and back, and who is still there ---------------------------------------


async def _alone(account: Account, *holders: str) -> None:  # noqa: F811
    """Leave the account's agent only those of its engine agents named in `holders`."""
    refs = await account.refs()
    for holder, table, key in (
        ("agent", "agents", account.agent_id),
        ("line", "inbound_lines", account.line_id),
        ("campaign", "campaigns", account.campaign_id),
    ):
        if holder in holders:
            continue
        if holder != "agent":
            await _exec(account, f"UPDATE {table} SET archived_at = now() WHERE id = :i", i=key)
        await _exec(account, f"UPDATE {table} SET engine_agent_ref = NULL WHERE id = :i", i=key)
        await _exec(
            account,
            "UPDATE engine_agent_routes SET active = false WHERE engine_agent_ref = :r",
            r=refs[holder],
        )


async def _on(engine: str, account: Account) -> int:  # noqa: F811
    here = await engine_switch.agents_on(engine)  # type: ignore[arg-type]
    return sum(one.agent_id == account.agent_id for one in here)


async def _counted(engine: str) -> int:
    async with untenanted_session() as session:
        return sum(s.agents for s in await engine_switch.standing(session) if s.engine == engine)


async def test_a_campaigns_old_engine_agent_is_given_back_each_time_it_moves(
    account: Account,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An engine makes a holder's agent under the same handle again, so a deletion owed once per
    handle would leave the second one there for good."""
    first = (await account.refs())["campaign"]
    for engine in ("pipecat", "bolna"):
        _select(monkeypatch, engine)
        await account.move(engine)
    assert (await account.refs())["campaign"] == first
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    assert await _owed(account.tenant_id, first) == 2


async def test_an_agent_that_only_runs_a_campaign_is_listed_where_it_is_and_can_come_back(
    account: Account,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _alone(account, "campaign")
    before = {name: await _counted(name) for name in ("bolna", "pipecat")}
    assert await _on("bolna", account) == 1
    await account.move("pipecat")
    # Its old campaign agent waits there for its calls to settle, and does no work.
    assert (await _on("bolna", account), await _on("pipecat", account)) == (0, 1)
    assert await _counted("bolna") == before["bolna"] - 1
    assert await _counted("pipecat") == before["pipecat"] + 1
    await account.move("bolna")
    assert (await _on("bolna", account), await _on("pipecat", account)) == (1, 0)
    assert await _counted("bolna") == before["bolna"]


async def test_a_deleted_agent_does_not_stay_on_the_engine_that_was_left(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restored after the switch it would answer, and fail, on an engine nobody uses."""
    await _alone(account, "agent")
    ref = (await account.refs())["agent"]
    await _exec(
        account,
        "UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :a",
        a=account.agent_id,
    )
    before = await _counted("bolna")
    _select(monkeypatch, "pipecat")
    assert not await engine_switch.move_one(
        tenant_id=account.tenant_id, agent_id=account.agent_id, to="pipecat"
    )
    assert await _counted("bolna") == before - 1
    assert (await account.refs())["agent"] == "None"
    assert await _retire(account, ref) == "retired"
    assert engines["bolna"].deleted == [ref]
    async with tenant_session(account.tenant_id) as session:
        await lifecycle.restore_agent(
            session, tenant_id=account.tenant_id, agent_id=account.agent_id
        )
        assert await agents_service.engine_of_agent(session, agent_id=account.agent_id) == "pipecat"
