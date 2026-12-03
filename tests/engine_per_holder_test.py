"""While two engines are in use, everything acts on the engine that holds it (D-1097).

`engine_switch_test` moves agents. This is the time in between: one agent tried on the next
engine while the rest stay, agents not moved yet, numbers that stayed behind, and an engine that
is gone for good. The selected engine answers for none of them.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import service as agents_service
from apps.api.agents.live_apply import converge_agent
from apps.api.campaigns import notes_live, number_accounts, number_supply
from apps.api.campaigns.engine_number_purchase import release_engine_number
from apps.api.campaigns.service import dispatch_blockers
from apps.api.compliance import service as compliance_service
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import acting_engine_name, acting_on, get_engine, number_holder_in_reach
from apps.api.inbound.publish import put_line_live
from apps.api.kb import service as kb_service
from apps.api.ops import engine_gone, engine_switch
from apps.api.reliability import engine_webhooks
from apps.workers import campaign_dispatch, healer, number_holds, number_rental
from apps.workers.engine_delivery import can_still_say
from sqlalchemy import text
from tests.engine_switch_test import (  # noqa: F401  (pytest fixtures)
    Account,
    NamedEngine,
    _all_on,
    _number_on,
    _select,
    account,
    engines,
)


async def _number_id(account: Account, ref: str) -> UUID:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        found = await session.scalar(
            text("SELECT id FROM phone_numbers WHERE engine_number_ref = :r"), {"r": ref}
        )
    return UUID(str(found))


async def _e164(account: Account, ref: str) -> str:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        return str(
            await session.scalar(
                text("SELECT e164 FROM phone_numbers WHERE engine_number_ref = :r"), {"r": ref}
            )
        )


async def _forget_spare_numbers(account: Account) -> None:  # noqa: F811
    """The fixture's own outbound numbers, for a test that counts the client's numbers."""
    async with tenant_session(account.tenant_id) as session:
        await session.execute(text("UPDATE phone_numbers SET released_at = now()"))


async def _campaign_calls_from(account: Account, ref: str) -> None:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET number_id = :n WHERE id = :c"),
            {"n": await _number_id(account, ref), "c": account.campaign_id},
        )


async def _blocked_by(account: Account) -> list[str]:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        found = await dispatch_blockers(
            session, tenant_id=account.tenant_id, campaign_id=account.campaign_id
        )
    return [blocker.rule for blocker in found if blocker.rule.startswith("number")]


async def _presented(account: Account) -> str | None:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        number_id = await session.scalar(
            text("SELECT number_id FROM campaigns WHERE id = :c"), {"c": account.campaign_id}
        )
        ref = (await account.refs())["campaign"]
        numbers = await agents_service.presented_caller_ids(
            session, agent_id=account.agent_id, number_id=number_id, campaign_ref=ref
        )
    return numbers[0] if numbers else None


# --- a campaign's number (1, 2) ---------------------------------------------------------


async def test_selecting_another_engine_does_not_stop_a_campaign_not_moved_yet(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = await _number_on(account, "bolna", line=False)
    await _campaign_calls_from(account, ref)
    _select(monkeypatch, "pipecat")
    assert await _blocked_by(account) == []
    assert await _presented(account) == await _e164(account, ref)


async def test_a_campaign_whose_number_stayed_behind_uses_another_or_says_why_it_stopped(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _forget_spare_numbers(account)
    await _campaign_calls_from(account, await _number_on(account, "bolna", line=False))
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    assert await _blocked_by(account) == [agents_service.NUMBER_NOT_ON_CARRIER_RULE]
    with pytest.raises(ProblemError):
        await account.dial()

    there = await _number_on(account, "pipecat", line=False)
    assert await _blocked_by(account) == []
    assert await _presented(account) == await _e164(account, there)

    # Back on its own engine it calls from the number it chose.
    _select(monkeypatch, "bolna")
    await account.move("bolna")
    assert await _presented(account) != await _e164(account, there)


async def test_the_preview_lists_the_number_a_campaign_calls_from(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(engine_switch, "PREVIEW_LIST_MAX", 100_000)
    ref = await _number_on(account, "bolna", line=False)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET agent_id = NULL WHERE engine_number_ref = :r"),
            {"r": ref},
        )
    await _campaign_calls_from(account, ref)
    found = await engine_switch.preview("pipecat")
    [number] = [n for n in found.numbers if n.tenant_id == account.tenant_id]
    assert (number.answered_by, number.calls_for) == (None, "Renewals")


async def test_a_call_in_a_shared_account_always_names_one_of_the_clients_numbers(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    await _forget_spare_numbers(account)
    with pytest.raises(ProblemError) as none_held:
        await account.dial(through_campaign=False)
    assert none_held.value.code == agents_service.CLIENT_NUMBER_UNAVAILABLE_RULE

    first = await _number_on(account, "bolna", line=False)
    await _number_on(account, "bolna", line=False)
    async with tenant_session(account.tenant_id) as session:
        line = await agents_service.choose_caller_line(session, agent_id=account.agent_id)
    assert line is not None and line.e164 == await _e164(account, first)


# --- nothing moves an agent but a move (3) ----------------------------------------------


async def test_a_tried_agent_stays_where_it_is_tried_whoever_publishes_it(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    """`bolna` stays selected; one agent is tried on `pipecat`."""
    await account.move("pipecat")
    tried = await account.refs()
    assert _all_on(tried, "pipecat")

    async def its_owner() -> None:
        async with tenant_session(account.tenant_id) as session:
            await agents_service.publish_agent(
                session, tenant_id=account.tenant_id, agent_id=account.agent_id
            )

    async def a_test_call_on_its_live_line() -> None:
        await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)

    async def a_queued_save() -> None:
        await notes_live.put_live(account.tenant_id, "campaign", account.campaign_id)
        await notes_live.put_live(account.tenant_id, "line", account.line_id)

    async def a_saved_setting() -> None:
        await converge_agent(tenant_id=account.tenant_id, agent_id=account.agent_id)

    async def a_job_about_a_call_on_the_other_engine() -> None:
        with acting_on("bolna"):
            await its_owner()

    for publish in (
        its_owner,
        a_test_call_on_its_live_line,
        a_queued_save,
        a_saved_setting,
        a_job_about_a_call_on_the_other_engine,
    ):
        await publish()
        assert await account.refs() == tried, f"{publish.__name__} moved it"

    await account.move("bolna")
    assert _all_on(await account.refs(), "bolna")


async def test_the_healer_repairs_each_engine_agent_on_its_own_engine(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await account.move("pipecat")
    acted: set[tuple[str, str]] = set()

    async def settings(**_kw: Any) -> None:
        acted.add(("settings", acting_engine_name()))

    async def webhook(_session: Any, *, engine: str, **_kw: Any) -> Any:
        acted.add(("webhook", engine))
        return type("Checked", (), {"outcome": "kept"})()

    async def actions(*, engine: str, **_kw: Any) -> str:
        acted.add(("actions", engine))
        return "kept"

    monkeypatch.setattr(healer, "check_agent_settings", settings)
    monkeypatch.setattr(healer, "ensure_agent_webhook", webhook)
    monkeypatch.setattr(healer, "check_agent_actions", actions)
    await healer.repair_agent_plumbing(account.tenant_id, account.agent_id)
    assert acted == {(what, "pipecat") for what in ("settings", "webhook", "actions")}


# --- an engine that stopped answering (4) -----------------------------------------------


async def _silenced(account: Account) -> str | None:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        return await session.scalar(
            text("SELECT inbound_silence_reason FROM agents WHERE id = :a"),
            {"a": account.agent_id},
        )


async def _credit(account: Account, *, exhausted: bool) -> None:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        await agents_service.reconcile_inbound_answering(
            session, get_engine(), tenant_id=account.tenant_id, exhausted=exhausted
        )


@pytest.mark.parametrize("gone", ["dead", "no_key"])
async def test_the_credit_stop_works_while_a_left_engine_does_not(
    gone: str,
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _number_on(account, "bolna", line=True)
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    own = (await account.refs())["line"]
    script = engines["pipecat"]._agents[own].system_prompt

    async def dead(*_a: Any, **_kw: Any) -> None:
        raise ProblemError(kind="dependency", code="engine_unreachable", title="x", detail="x")

    monkeypatch.setattr(engines["bolna"], "override_call_script", dead)
    monkeypatch.setattr(engines["bolna"], "update_agent", dead)
    if gone == "no_key":
        monkeypatch.setattr(engines["bolna"], "holds_credentials", lambda: False)

    broke = [True]

    async def wallet(*_a: Any, **_kw: Any) -> bool:
        return broke[0]

    monkeypatch.setattr(compliance_service, "credits_exhausted", wallet)
    await _credit(account, exhausted=True)
    assert await _silenced(account) == agents_service.INBOUND_SILENCE_CREDITS
    assert engines["pipecat"]._agents[own].system_prompt != script
    broke[0] = False
    await _credit(account, exhausted=False)
    assert await _silenced(account) is None
    assert engines["pipecat"]._agents[own].system_prompt == script


async def test_a_document_is_not_looked_for_on_an_engine_we_cannot_reach(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    left = (await account.refs())["line"]
    without = engines["pipecat"].capabilities.model_copy(update={"knowledge_base": False})
    monkeypatch.setattr(engines["pipecat"], "capabilities", without)
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    now = (await account.refs())["line"]
    async with tenant_session(account.tenant_id) as session:
        assert await kb_service._ref_holding_copies(session, now) == left
        monkeypatch.setattr(engines["bolna"], "holds_credentials", lambda: False)
        assert await kb_service._ref_holding_copies(session, now) is None


async def test_an_engine_that_is_gone_is_closed_in_our_records_only(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operator = Principal(
        realm="admin",
        user_id=uuid.uuid4(),
        tenant_id=None,
        role="superadmin",  # type: ignore[call-arg]
    )

    async def mine() -> list[UUID]:
        return [account.tenant_id]

    monkeypatch.setattr(engine_gone, "_accounts", mine)
    number = await _number_on(account, "bolna", line=True)

    async def close() -> engine_gone.Left:
        return await engine_gone.close_records("bolna", label="Bolna", actor=operator, ip=None)

    with pytest.raises(ProblemError) as in_use:
        await close()
    assert in_use.value.code == "engine_in_use"
    _select(monkeypatch, "pipecat")
    with pytest.raises(ProblemError) as working:
        await close()
    assert working.value.code == "engine_still_works"
    await account.move("pipecat")
    moved = await account.refs()

    def refuse(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("the engine that is gone was asked something")

    for call in ("unbind_inbound_number", "release_number", "delete_agent", "detach_kb"):
        monkeypatch.setattr(engines["bolna"], call, refuse)
    assert (await engine_gone.what_is_left("bolna")).numbers_in_use == 1, (
        "the line's, not the spare"
    )
    closed = await close()
    # The agent's, the line's and the campaign's; the client's spare number as well.
    assert (closed.routes, closed.numbers) == (3, 2)
    assert await engine_gone.what_is_left("bolna") == engine_gone.Left()
    assert await account.refs() == moved
    async with tenant_session(account.tenant_id) as session:
        assert await session.scalar(
            text("SELECT released_at IS NOT NULL FROM phone_numbers WHERE engine_number_ref = :r"),
            {"r": number},
        )
    assert await close() == engine_gone.Left()


# --- numbers on an engine not in use (5, 6, 7) ------------------------------------------


async def _thinnest_number(account: Account) -> UUID:  # noqa: F811
    """A number of ThinnestAI's, whose handle names no engine, and which a client pays for."""
    number_id = uuid7()
    digits = f"9180{uuid.uuid4().int % 10**8:08d}"
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, dlt_status, provider, "
                "direction, engine_number_ref, engine_owned, client_inr_per_month, created_at, "
                "updated_at) VALUES (:id, :t, :e, 'standard', 'pending', 'thinnest', 'both', :r, "
                "true, 499, now() - interval '40 days', now())"
            ),
            {"id": number_id, "t": account.tenant_id, "e": f"+{digits}", "r": digits},
        )
    return number_id


async def test_a_number_whose_engine_we_cannot_reach_is_released_and_not_charged(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    number_id = await _thinnest_number(account)
    assert not number_holder_in_reach("thinnest")

    async def mine() -> list[UUID]:
        return [account.tenant_id]

    charged: list[UUID] = []

    async def collect(_session: Any, *, number_id: UUID, **_kw: Any) -> str:
        charged.append(number_id)
        return "charged"

    monkeypatch.setattr(number_rental, "_directory", mine)
    monkeypatch.setattr(number_rental, "collect_number_rental", collect)
    assert "holder_out_of_reach" in await number_rental.renew_number_rentals({})
    assert charged == []

    def refuse(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("another engine was asked to release ThinnestAI's number")

    for engine in engines.values():
        monkeypatch.setattr(engine, "release_number", refuse)
        monkeypatch.setattr(engine, "unbind_inbound_number", refuse)
    async with tenant_session(account.tenant_id) as session:
        await number_supply.release_number(session, get_engine(), number_id=number_id)
        assert await session.scalar(
            text("SELECT released_at IS NOT NULL FROM phone_numbers WHERE id = :n"),
            {"n": number_id},
        )


async def test_the_clients_own_release_works_after_the_switch_too(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    number_id = await _thinnest_number(account)
    async with tenant_session(account.tenant_id) as session:
        assert await release_engine_number(
            session, tenant_id=account.tenant_id, number_id=number_id, by_admin=True
        )


async def test_a_number_on_the_engine_being_tried_is_answered_by_what_is_tried(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    await account.move("pipecat")
    line_ref = (await account.refs())["line"]
    theirs = await _number_on(account, "pipecat", line=True)
    await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)
    assert engines["pipecat"].inbound_agent_for(theirs) == line_ref

    # Given from the admin console while the trial is on.
    given = await _number_on(account, "pipecat", line=False)
    assert await number_accounts.put_on_first_line(
        tenant_id=account.tenant_id,
        number_id=await _number_id(account, given),
        engine="pipecat",
        direction="both",
    )
    assert engines["pipecat"].inbound_agent_for(given) == line_ref


async def test_a_stopped_clients_numbers_are_held_and_released_on_their_own_engine(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`bolna` is selected; the client rents one number there and one on our own loop."""
    await _forget_spare_numbers(account)
    await account.move("pipecat")
    refs = {name: await _number_on(account, name, line=True) for name in ("bolna", "pipecat")}
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET engine_owned = true WHERE released_at IS NULL")
        )
    await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)
    assert engines["pipecat"].inbound_agent_for(refs["pipecat"])
    stopped: list[str | None] = ["account_closed"]

    async def reason(*_a: Any, **_kw: Any) -> Any:
        return stopped[0]

    given_back: list[str] = []
    for name, engine in engines.items():

        async def release(number: Any, name: str = name) -> None:
            assert number.engine_number_ref == refs[name]
            given_back.append(name)

        monkeypatch.setattr(engine, "release_number", release)
    monkeypatch.setattr(number_holds, "stopped_reason", reason)

    await number_holds.settle_tenant(account.tenant_id)
    assert engines["pipecat"].inbound_agent_for(refs["pipecat"]) is None
    # A publish while it is held must not put it back on the phone.
    await put_line_live(tenant_id=account.tenant_id, line_id=account.line_id)
    assert engines["pipecat"].inbound_agent_for(refs["pipecat"]) is None

    stopped[0] = None
    await number_holds.settle_tenant(account.tenant_id)
    assert engines["pipecat"].inbound_agent_for(refs["pipecat"]) == (await account.refs())["line"]

    stopped[0] = "account_closed"
    await number_holds.settle_tenant(account.tenant_id)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE phone_number_holds SET held_at = now() - interval '40 days', "
                "remind_at = NULL, release_at = now() - interval '1 hour' WHERE ended_at IS NULL"
            )
        )
    await number_holds.settle_tenant(account.tenant_id)
    assert sorted(given_back) == ["bolna", "pipecat"]


# --- a dial whose answer was lost (8) ---------------------------------------------------


async def test_a_lost_dial_is_settled_by_what_its_own_engine_can_say(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One engine here can never say whether it placed a dial, the other can, and a campaign has a
    lost dial on each."""
    assert get_settings().engine == "bolna"
    asked: list[str] = []

    async def none_placed(reference: str, *, agent_ref: str | None = None) -> None:
        asked.append(reference)

    engines["pipecat"].find_placed_call = none_placed  # type: ignore[attr-defined]
    old = datetime.now(UTC) - timedelta(hours=3)
    contacts: dict[str, UUID] = {}
    calls: dict[str, UUID] = {}
    async with tenant_session(account.tenant_id) as session:
        for name in ("bolna", "pipecat"):
            contacts[name], calls[name] = uuid7(), uuid7()
            phone = f"+9190{uuid.uuid4().int % 10**8:08d}"
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, campaign_id, direction, status, "
                    "engine_call_id, engine_agent_ref, to_e164, created_at, updated_at) VALUES "
                    "(:id, :t, :a, :c, 'outbound', 'queued', :h, :r, :p, :at, :at)"
                ),
                {
                    "id": calls[name],
                    "t": account.tenant_id,
                    "a": account.agent_id,
                    "c": account.campaign_id,
                    "h": agents_service.unconfirmed_engine_call_id(calls[name]),
                    "r": f"{name}:agent_lost",
                    "p": phone,
                    "at": old,
                },
            )
            await session.execute(
                text(
                    "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, "
                    "status, attempts, last_attempt_at, last_call_id) VALUES "
                    "(:id, :t, :c, :p, 'dialing', 1, :at, :call)"
                ),
                {
                    "id": contacts[name],
                    "t": account.tenant_id,
                    "c": account.campaign_id,
                    "p": phone,
                    "at": old,
                    "call": calls[name],
                },
            )
        assert await can_still_say(session, calls["pipecat"])
        assert not await can_still_say(session, calls["bolna"])

    await campaign_dispatch._settle_out_of_hours(account.tenant_id, account.campaign_id, {})
    async with tenant_session(account.tenant_id) as session:
        states = {
            UUID(str(row[0])): str(row[1])
            for row in (
                await session.execute(
                    text("SELECT id, status FROM campaign_contacts WHERE campaign_id = :c"),
                    {"c": account.campaign_id},
                )
            ).all()
        }
    assert asked and set(asked) == {str(calls["pipecat"])}
    assert states[contacts["pipecat"]] == "pending", "nobody was rung, so they are called again"
    assert states[contacts["bolna"]] == "failed", "the campaign waits for ever"


# --- giving a test holder back at once --------------------------------------------------


@pytest.mark.parametrize("takes_calls", [True, False])
async def test_an_agent_whose_calls_go_with_it_is_not_deleted_before_they_are_ours(
    takes_calls: bool,
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only where deleting the agent deletes its calls: elsewhere the record stays to be read."""
    old = engines["bolna"]
    monkeypatch.setattr(
        old,
        "capabilities",
        old.capabilities.model_copy(update={"agent_delete_removes_calls": takes_calls}),
    )

    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(agents_service, "call_connected_on", nothing)
    monkeypatch.setattr(agents_service, "retire_in_call_actions", nothing)
    monkeypatch.setattr(engine_webhooks, "retire_agent_webhook", nothing)
    ref = (await account.refs())["campaign"]
    handle = await account.dial()
    async with tenant_session(account.tenant_id) as session:
        # Over, and not charged yet.
        await session.execute(
            text(
                "UPDATE calls SET status = 'completed', ended_at = now(), duration_s = 30 "
                "WHERE engine_call_id = :h"
            ),
            {"h": handle},
        )
    async with tenant_session(account.tenant_id) as session:
        gone = await agents_service._delete_holder_now(
            session, old, tenant_id=account.tenant_id, agent_id=account.agent_id, ref=ref
        )
    assert gone is not takes_calls
    assert (ref in old.deleted) is not takes_calls
