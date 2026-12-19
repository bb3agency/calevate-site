"""The Call mistakes board and its healer item, worked out from calls (founder, 19 Dec 2026:
"this also doesnt seem to be doing anything at all").

Every kind read "Not fixed yet" for ever, because only a button moved a state, and the calls of
an engine that had been removed counted as today's problem.

The board covers every client of the database, so each test that reads it judges calls on
`pipecat` handles in a fleet it has emptied of them, or asserts only about its own agent."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.agents import call_mistakes, mistake_board, mistake_fixes, mistake_states
from apps.api.agents.mistake_board import BoardRow, board_state, read_board
from apps.api.agents.mistake_states import KindRun, kind_run
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.workers import call_mistake_watch
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.a2p_declaration_test import _org_headers
from tests.call_mistakes_flow_test import BOARD, _operator, _tenant

pytestmark = pytest.mark.rls

NOW = datetime.now(UTC)
KIND = "restated"


@pytest.fixture
async def loop_in_use(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Our own loop in use, five calls deciding, and no call of it or item left by another test."""
    settings = get_settings()
    monkeypatch.setattr(settings, "engine", "pipecat")
    monkeypatch.setattr(settings, "call_mistake_enough_calls", 5)
    monkeypatch.setattr(settings, "call_mistake_item_min_calls", 3)
    await _forget()
    yield
    await _forget()


async def _forget() -> None:
    async with admin_session() as session:
        tenants = (await session.execute(text("SELECT id FROM organizations"))).scalars().all()
    for tenant_id in tenants:
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "DELETE FROM transcript_turns WHERE call_id IN "
                    "(SELECT id FROM calls WHERE engine_call_id LIKE 'pipecat:%board-test%')"
                )
            )
            await session.execute(
                text(
                    "DELETE FROM call_mistakes WHERE call_id IN "
                    "(SELECT id FROM calls WHERE engine_call_id LIKE '%board-test%')"
                )
            )
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE heal_incidents SET state = 'resolved', resolved_at = now() - "
                "interval '60 days' WHERE playbook = :p"
            ),
            {"p": mistake_board.ITEM_PLAYBOOK},
        )


async def _call(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    ago: timedelta,
    kinds: Sequence[str] = (),
    handle: str = "pipecat",
    transcript: bool = True,
) -> uuid.UUID:
    """One finished call, checked when it has a transcript, showing `kinds` on line 3."""
    call_id = uuid7()
    raw = f"board-test-{uuid.uuid4().hex}"
    at = NOW - ago
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "started_at, created_at, updated_at) VALUES (:id, :t, :a, :e, 'inbound', "
                "'completed', :s, now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"{handle}:{raw}" if handle else raw,
                "s": at,
            },
        )
        if transcript:
            await session.execute(
                text(
                    "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text) "
                    "VALUES (:id, :t, :c, 0, 'agent', 'Hello')"
                ),
                {"id": uuid7(), "t": tenant_id, "c": call_id},
            )
        for kind in kinds:
            await session.execute(
                text(
                    "INSERT INTO call_mistakes (id, tenant_id, agent_id, call_id, kind, turn_idx, "
                    "call_started_at) VALUES (:id, :t, :a, :c, :k, 3, :s)"
                ),
                {"id": uuid7(), "t": tenant_id, "a": agent_id, "c": call_id, "k": kind, "s": at},
            )
    return call_id


async def _row(kind: str = KIND) -> tuple[BoardRow, mistake_board.Board]:
    async with admin_session() as session:
        board = await read_board(session)
    return next(r for r in board.rows if r.kind == kind), board


# --- the rule ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seqs", "total", "before", "expected"),
    [
        ([1], 1, False, KindRun(clean=0, back=False)),
        ([1], 6, False, KindRun(clean=5, back=False)),
        # The first sighting of a mistake nobody had seen is new, however late it comes.
        ([7], 7, False, KindRun(clean=0, back=False)),
        ([7], 7, True, KindRun(clean=0, back=True)),
        ([1, 7], 7, False, KindRun(clean=0, back=True)),
        # Four clean calls are not enough for it to have been gone.
        ([1, 6], 6, False, KindRun(clean=0, back=False)),
        # Seen again two calls after it came back: still back.
        ([1, 7, 9], 9, False, KindRun(clean=0, back=True)),
    ],
)
def test_a_mistake_is_gone_only_after_enough_calls(
    seqs: list[int], total: int, before: bool, expected: KindRun
) -> None:
    assert kind_run(seqs, total=total, seen_before=before, enough=5) == expected


@pytest.mark.parametrize(
    ("runs", "ever", "stopped", "checked", "expected"),
    [
        ([], False, 0, 0, "never_seen"),
        ([], False, 0, 50, "never_seen"),
        ([], True, 0, 0, "no_calls"),
        ([], True, 0, 4, "no_calls"),
        ([], True, 0, 5, "quiet"),
        ([], False, 2, 1, "stopped"),
        ([KindRun(0, False)], False, 9, 5, "reaching"),
        ([KindRun(0, True)], True, 0, 5, "back"),
        ([KindRun(5, False)], False, 0, 6, "quiet"),
        ([KindRun(5, False)], False, 1, 6, "stopped"),
        # One client's clean calls do not clear another client's agent.
        ([KindRun(90, False), KindRun(1, False)], False, 0, 99, "reaching"),
    ],
)
def test_each_state_is_read_from_calls(
    runs: list[KindRun], ever: bool, stopped: int, checked: int, expected: str
) -> None:
    assert (
        board_state(runs, ever_seen=ever, stopped=stopped, checked_calls=checked, enough=5)
        == expected
    )


def test_every_kind_has_somebody_who_fixes_it() -> None:
    assert {mistake_board.fixed_in(k) for k in call_mistakes.LESSONS} == {
        "script",
        "agent",
        "platform",
    }
    assert mistake_board.fixed_in("too_long") == "agent"
    assert mistake_board.fixed_in("restated") == "platform"
    assert mistake_board.fixed_in("several_actions") == "script"


# --- the board -----------------------------------------------------------------------------


async def test_calls_of_the_removed_engine_are_history(loop_in_use: None) -> None:
    tenant_id, agent_id = await _tenant()
    old = await _call(tenant_id, agent_id, ago=timedelta(days=15), kinds=[KIND], handle="")
    row, board = await _row()
    assert board.checked_calls == 0 and board.first_call_at is None
    assert board.last_call_at is not None
    assert (row.state, row.calls, row.examples) == ("no_calls", 0, ())
    assert row.earlier is not None and row.earlier.calls >= 1
    assert not [r for r in board.rows if r.state in mistake_board.REACHING_STATES]

    # Once enough calls on our own loop do not show it, it is gone; one fewer says nothing.
    for n in range(4):
        await _call(tenant_id, agent_id, ago=timedelta(hours=9 - n))
    assert (await _row())[0].state == "no_calls"
    # A call with no transcript was never checked.
    await _call(tenant_id, agent_id, ago=timedelta(hours=4), transcript=False)
    assert (await _row())[0].state == "no_calls"
    await _call(tenant_id, agent_id, ago=timedelta(hours=3))
    row, board = await _row()
    assert (row.state, row.clean_calls, board.checked_calls) == ("quiet", 5, 5)

    # Seen again after it was gone: it came back.
    again = await _call(tenant_id, agent_id, ago=timedelta(hours=1), kinds=[KIND])
    row, _board = await _row()
    assert (row.state, row.calls, row.accounts) == ("back", 1, 1)
    assert (row.examples[0].call_id, row.examples[0].turn_idx) == (again, 3)
    assert old != again


async def test_what_callers_hear_comes_first_and_the_stopped_next(
    loop_in_use: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stops(_session: Any, _since: datetime) -> dict[str, int]:
        return {"brackets": 12, KIND: 4}

    monkeypatch.setattr(mistake_board, "speech_stops_by_kind", stops)
    tenant_id, agent_id = await _tenant()
    for hours in (3, 2, 1):
        kinds = [KIND, "spelled_out"] if hours > 1 else [KIND]
        await _call(tenant_id, agent_id, ago=timedelta(hours=hours), kinds=kinds)
    _found, board = await _row()
    assert [(r.kind, r.state, r.stopped) for r in board.rows[:3]] == [
        # Stopped four times and still heard on three calls: still a mistake callers hear.
        (KIND, "reaching", 4),
        ("spelled_out", "reaching", 0),
        ("brackets", "stopped", 12),
    ]


async def test_the_page_reads_the_states_and_a_note_moves_none(loop_in_use: None) -> None:
    tenant_id, agent_id = await _tenant()
    call_id = await _call(tenant_id, agent_id, ago=timedelta(hours=2), kinds=[KIND])
    await _call(tenant_id, agent_id, ago=timedelta(hours=1))
    _admin_id, admin = await _operator()
    async with _http() as http:
        noted = await http.post(f"{BOARD}/{KIND}/fixed", headers=admin, json={"note": "Reworded"})
        body = (await http.get(BOARD, headers=admin)).json()
    assert noted.status_code == 200, noted.text
    assert (body["engine"], body["checked_calls"], body["enough_calls"]) == ("pipecat", 2, 5)
    row = next(i for i in body["items"] if i["kind"] == KIND)
    assert (row["state"], row["note"], row["noted_by"]) == ("reaching", "Reworded", "Ops Mistakes")
    assert (row["calls"], row["per_100_calls"], row["clean_calls"]) == (1, 50.0, 1)
    assert row["example"]["call_id"] == str(call_id) and row["example"]["turn_idx"] == 3
    assert row["fixed_in"] == "platform"
    assert {i["kind"] for i in body["items"]} == set(call_mistakes.LESSONS)


def _http() -> AsyncClient:
    from apps.api.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


# --- the alarm -----------------------------------------------------------------------------


async def _record(
    monkeypatch: pytest.MonkeyPatch, tenant_id: uuid.UUID, agent_id: uuid.UUID, call_id: uuid.UUID
) -> tuple[list[str], list[str]]:
    raised: list[str] = []
    monkeypatch.setattr(call_mistakes, "alert", lambda _stage, code, **_kw: raised.append(code))
    back = await call_mistakes.record_call_mistakes(
        tenant_id=tenant_id,
        agent_id=agent_id,
        call_id=call_id,
        call_started_at=NOW,
        found={KIND: 1},
    )
    return back, raised


async def test_the_alarm_says_it_came_back_when_the_board_does(
    loop_in_use: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, agent_id = await _tenant()
    await _call(tenant_id, agent_id, ago=timedelta(days=9), kinds=[KIND], handle="")
    for n in range(4):
        await _call(tenant_id, agent_id, ago=timedelta(hours=9 - n))
    early = await _call(tenant_id, agent_id, ago=timedelta(0))
    assert (await _record(monkeypatch, tenant_id, agent_id, early))[0] == []
    async with tenant_session(tenant_id) as session:
        await session.execute(text("DELETE FROM call_mistakes WHERE call_id = :c"), {"c": early})
        await session.execute(
            text("UPDATE calls SET started_at = :s WHERE id = :c"),
            {"c": early, "s": NOW - timedelta(hours=1)},
        )
    back_call = await _call(tenant_id, agent_id, ago=timedelta(0))
    back, raised = await _record(monkeypatch, tenant_id, agent_id, back_call)
    assert back == [KIND] and "call_mistake_back" in raised and "call_mistake_new" not in raised
    assert (await _row())[0].state == "back"


async def test_a_late_call_of_the_removed_engine_raises_nothing(
    loop_in_use: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, agent_id = await _tenant()
    old = await _call(tenant_id, agent_id, ago=timedelta(0), handle="")
    assert await _record(monkeypatch, tenant_id, agent_id, old) == ([], [])
    async with tenant_session(tenant_id) as session:
        kept = (
            await session.execute(
                text("SELECT count(*) FROM call_mistakes WHERE call_id = :c"), {"c": old}
            )
        ).scalar_one()
    assert kept == 1


# --- the one healer item -------------------------------------------------------------------


async def _items() -> list[tuple[str, str, str | None]]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT dedupe_key, state, last_outcome FROM heal_incidents WHERE playbook = :p "
                "AND (resolved_at IS NULL OR resolved_at > now() - interval '1 day') "
                "ORDER BY opened_at"
            ),
            {"p": mistake_board.ITEM_PLAYBOOK},
        )
        return [(str(r[0]), str(r[1]), r[2]) for r in rows]


async def test_one_item_per_mistake_however_many_calls_show_it(loop_in_use: None) -> None:
    first, first_agent = await _tenant()
    second, second_agent = await _tenant()
    await _call(first, first_agent, ago=timedelta(hours=9), kinds=[KIND])
    await _call(second, second_agent, ago=timedelta(hours=8), kinds=[KIND])
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=0 closed=0"
    newest = await _call(second, second_agent, ago=timedelta(hours=7), kinds=[KIND])
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=1 closed=0"
    await _call(first, first_agent, ago=timedelta(hours=6), kinds=[KIND])
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=0 closed=0"
    key = f"call_mistake_reaching:{KIND}"
    assert await _items() == [(key, "escalated", None)]
    async with untenanted_session() as session:
        due = await session.execute(
            text(
                "SELECT count(*) FROM heal_incidents WHERE dedupe_key = :k AND resolved_at IS NULL "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= now())"
            ),
            {"k": key},
        )
        assert due.scalar_one() == 0
    assert (await _row())[0].item_opened_at is not None
    async with untenanted_session() as session:
        detail = (
            await session.execute(
                text(
                    "SELECT a.detail FROM heal_actions a JOIN heal_incidents i "
                    "ON i.id = a.incident_id WHERE i.dedupe_key = :k AND i.resolved_at IS NULL"
                ),
                {"k": key},
            )
        ).scalar_one()
    assert f"kind={KIND} calls=3 of 3" in detail and str(newest) in detail

    # Gone on one client only: the item stays. Gone on both: it closes by itself.
    for n in range(5):
        await _call(first, first_agent, ago=timedelta(minutes=50 - n))
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=0 closed=0"
    for n in range(5):
        await _call(second, second_agent, ago=timedelta(minutes=40 - n))
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=0 closed=1"
    assert await _items() == [(key, "resolved", "verified")]


async def test_an_item_a_person_closed_opens_again_only_for_newer_calls(
    loop_in_use: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, agent_id = await _tenant()
    for hours in (9, 8, 7):
        await _call(tenant_id, agent_id, ago=timedelta(hours=hours), kinds=[KIND])
    await call_mistake_watch.watch_call_mistakes({})
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE heal_incidents SET state = 'resolved', resolved_at = :at "
                "WHERE playbook = :p AND resolved_at IS NULL"
            ),
            {"p": mistake_board.ITEM_PLAYBOOK, "at": NOW - timedelta(hours=6)},
        )
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=0 closed=0"
    for hours in (5, 4, 3):
        await _call(tenant_id, agent_id, ago=timedelta(hours=hours), kinds=[KIND])
    assert await call_mistake_watch.watch_call_mistakes({}) == "opened=1 closed=0"

    # The engine is switched: those calls are history, and nothing says the mistake is gone.
    # Other tests leave calls on that engine, so only this kind's item is read and no number of
    # them is enough.
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    monkeypatch.setattr(get_settings(), "call_mistake_enough_calls", 1_000_000)
    await call_mistake_watch.watch_call_mistakes({})
    key = f"call_mistake_reaching:{KIND}"
    assert (key, "resolved", "no_longer_judged") in await _items()
    assert (key, "escalated", None) not in await _items()


async def test_the_watch_stops_with_the_healers_switch(
    loop_in_use: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "healer_enabled", False)
    assert await call_mistake_watch.watch_call_mistakes({}) == "skipped:healer_paused"


# --- what the owner reads ------------------------------------------------------------------


async def test_the_owner_reads_the_calls_too(loop_in_use: None) -> None:
    tenant_id, agent_id = await _tenant()

    async def state() -> tuple[str, int, int]:
        async with tenant_session(tenant_id) as session:
            [found] = await call_mistakes.agent_mistakes(session, agent_id)
        return found.state, found.calls, found.clean_calls

    await _call(tenant_id, agent_id, ago=timedelta(days=9), kinds=[KIND], handle="")
    await _call(tenant_id, agent_id, ago=timedelta(days=8), kinds=[KIND], handle="")
    assert await state() == ("earlier", 2, 0)
    await _call(tenant_id, agent_id, ago=timedelta(hours=20), kinds=[KIND])
    assert await state() == ("fixing", 1, 0)
    for n in range(5):
        await _call(tenant_id, agent_id, ago=timedelta(hours=10 - n))
    assert await state() == ("fixed", 1, 5)
    await _call(tenant_id, agent_id, ago=timedelta(hours=1), kinds=[KIND])
    assert await state() == ("back", 2, 0)


async def test_our_team_is_not_at_work_on_what_only_old_calls_showed(
    loop_in_use: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The founder's 19 "handed to us" rows: a fix no script line could make, on an agent whose
    calls all ran on the engine that was removed."""
    tenant_id, agent_id = await _tenant()
    for days in (9, 8):
        await _call(
            tenant_id, agent_id, ago=timedelta(days=days), kinds=["several_actions"], handle=""
        )
    async with tenant_session(tenant_id) as session:
        for days in (9, 8):
            await session.execute(
                text(
                    "INSERT INTO agent_mistake_fixes (id, tenant_id, agent_id, kind, found_by, "
                    "state, ended_because, attempts, waits, settled_at, created_at, updated_at) "
                    "VALUES (:id, :t, :a, 'several_actions', 'call', 'needs_person', "
                    "'no_script_cause', 0, 0, now(), :at, now())"
                ),
                {"id": uuid7(), "t": tenant_id, "a": agent_id, "at": NOW - timedelta(days=days)},
            )

    # The list is cut at its limit, and another test's fixes must not push this agent's off it.
    async def of_this_agent(session: Any, *, since: datetime, limit: int) -> Any:
        every = await fleet_fixes(session, since=since, limit=1_000_000)
        return [f for f in every if f.agent_id == agent_id]

    fleet_fixes = mistake_fixes.fleet_fixes
    monkeypatch.setattr(mistake_fixes, "fleet_fixes", of_this_agent)
    headers = await _org_headers(tenant_id)
    _admin_id, admin = await _operator()
    async with _http() as http:
        mine = (await http.get(f"/v1/agents/{agent_id}/call-mistakes", headers=headers)).json()
        fixes = (await http.get(f"{BOARD}/fixes", headers=admin)).json()["items"]
    assert [m["state"] for m in mine["items"]] == ["earlier"]
    # One row for the two tries, and it says no call shows the mistake now.
    [row] = [f for f in fixes if f["agent_id"] == str(agent_id)]
    assert (row["times"], row["still_heard"]) == (2, False)
    assert row["first_opened_at"] < row["created_at"]


async def test_a_rule_being_watched_says_how_many_calls_it_has_had(loop_in_use: None) -> None:
    tenant_id, agent_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO agent_speech_heals (id, tenant_id, agent_id, kinds, block, habits, "
                "state, baseline, applied_at, created_at, updated_at) VALUES (:id, :t, :a, "
                "ARRAY['too_long'], 'Keep it short.', '{}'::jsonb, 'watching', '{}'::jsonb, :at, "
                "now(), now())"
            ),
            {"id": uuid7(), "t": tenant_id, "a": agent_id, "at": NOW - timedelta(hours=5)},
        )
    await _call(tenant_id, agent_id, ago=timedelta(hours=9))
    _admin_id, admin = await _operator()

    async def watched() -> tuple[int, int]:
        async with _http() as http:
            items = (await http.get(f"{BOARD}/speech-heals", headers=admin)).json()["items"]
        [mine] = [i for i in items if i["agent_id"] == str(agent_id)]
        return mine["calls_watched"], mine["calls_needed"]

    assert await watched() == (0, get_settings().speech_heal_watch_calls)
    await _call(tenant_id, agent_id, ago=timedelta(hours=2))
    assert (await watched())[0] == 1


async def test_a_call_with_nothing_found_asks_the_database_nothing() -> None:
    async with untenanted_session() as session:
        assert (
            await mistake_states.returned_kinds(
                session, call_id=uuid7(), call_started_at=NOW, kinds=[], since=NOW
            )
            == []
        )
