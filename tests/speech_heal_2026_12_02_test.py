"""The healer fixes an agent's speech habits in its own call rules (D-1089).

Founder, 2 Dec 2026, on an agent's "Mistakes on real calls": the habits stacked as "Our team
is fixing this" and nothing fixed them. These tests hold the loop that does: the words of
each habit read off the agent's own calls (English, Telugu and Hindi, invented businesses),
the block composed within its budget and carried last in the call rules, applied, watched,
kept or put back, and the words the owner reads at each step. The database tests mint their
own organisations and assert only on their own ids.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from apps.api.agents import call_mistakes, speech_habits, speech_heal
from apps.api.agents.call_mistakes import StoredTurn
from apps.api.agents.service import _load_agent
from apps.api.agents.speech_habits import CallTurns, habits_in
from apps.api.agents.speech_heal import Habits, Heal, Phrase, Swap, Tally
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine.thinnest import CALL_INSTRUCTIONS_MAX_CHARS
from apps.workers import speech_heal as worker
from calevate_shared.config import Settings
from calevate_shared.engine import (
    COMPUTER_SCREEN_CALL_INSTRUCTIONS,
    SCREEN_CALL_INSTRUCTIONS,
    AgentConfig,
    call_instructions,
)
from calevate_shared.spoken_style import style_for
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist


def _call(*replies: str, names: Sequence[str] = ()) -> CallTurns:
    """A call whose agent opens, then answers each caller line with one of `replies`."""
    turns = [StoredTurn(0, "agent", "Welcome, this is the front desk.")]
    for reply in replies:
        turns.append(StoredTurn(len(turns), "caller", "Okay, go on."))
        turns.append(StoredTurn(len(turns), "agent", reply))
    return CallTurns(turns=turns, names=tuple(names))


ALL = speech_heal.HABIT_KINDS

# --- reading the words ---------------------------------------------------------------------


def test_english_habits_are_read_off_the_agents_own_calls() -> None:
    first = _call(
        "Sure, we can start next Monday, is that okay with you?",
        "Our designer can visit your home this week.",
        "Hello sir, open the Gallery (Photos) app on your phone now please.",
        "Sure, the paint samples come with the designer.",
        "Our designer can visit your home this week.",
        names=["Ravi Kumar"],
    )
    second = _call(
        "Sure, the first visit costs nothing at all, is that okay with you?",
        "Hello sir, tap the Gallery (Photos) app and pick the room please.",
        "Our designer can visit your home this week.",
        "Ravi, the colours are ready for your hall, is that okay with you?",
        names=["Asha"],
    )
    found = habits_in([first, second], language="en-IN", kinds=ALL)
    assert found.openers[0] == Phrase("sure", 3)
    assert Phrase("okay with you", 3) in found.closers
    assert found.lines == (Phrase("Our designer can visit your home this week", 1),)
    assert [p.text for p in found.brackets] == ["(Photos)"]
    assert found.greetings and found.greetings[0].text.lower().startswith("hello")
    assert found.too_long
    # The name on a call's lead is never quoted, even as the words a reply opened with.
    assert all("ravi" not in p.text.lower() for p in (*found.openers, *found.lines))


def test_a_phrase_said_on_one_call_is_never_the_agents_habit() -> None:
    once = _call(
        "Sure, our designer can visit your home this week.",
        "Sure, our designer can visit your home this week.",
        "Sure, we start Monday.",
    )
    found = habits_in([once], language="en-IN", kinds=ALL)
    assert found.openers == () and found.lines == ()


def test_ai_recording_and_redacted_phrases_never_reach_the_block() -> None:
    calls = [
        _call(
            "I am an AI assistant from Bluebird Travels, here to help.",
            "This call is recorded so we can serve you better today.",
            "Your number [phone ••42] is noted with us for the booking.",
            "I am an AI assistant from Bluebird Travels, here to help.",
            "This call is recorded so we can serve you better today.",
            "Your number [phone ••42] is noted with us for the booking.",
        )
        for _ in range(2)
    ]
    found = habits_in(calls, language="en-IN", kinds=ALL)
    assert found.lines == ()


def test_telugu_openers_and_textbook_words() -> None:
    style = style_for("te-IN")
    assert style is not None and style.word_swaps, "the Telugu spoken-style list is empty"
    formal, spoken = style.word_swaps[0]
    calls = [
        _call(
            "సరే అండి, మీ ఇంటికి మా డిజైనర్ వస్తారు.",
            f"సరే అండి, {formal} చెప్పండి.",
            "సరే అండి, సోమవారం మొదలుపెడదాం.",
        ),
        _call("సరే అండి, ధర చెప్తాను.", f"{formal} ఇప్పుడు చెప్పండి."),
    ]
    found = habits_in(calls, language="te-IN", kinds=ALL)
    assert found.openers[0].text == "సరే అండి"
    assert Swap(formal, spoken, 2) in found.words


def test_hindi_openers_and_repeated_lines() -> None:
    calls = [
        _call(
            "ठीक है जी, हमारे शिक्षक कल आएंगे।",
            "ठीक है जी, कक्षा सोमवार से शुरू होगी।",
            "हमारे शिक्षक कल आपके घर आएंगे।",
            "हमारे शिक्षक कल आपके घर आएंगे।",
        ),
        _call("ठीक है जी, फीस मैं बताता हूं।", "हमारे शिक्षक कल आपके घर आएंगे।"),
    ]
    found = habits_in(calls, language="hi-IN", kinds=ALL)
    assert found.openers[0] == Phrase("ठीक है जी", 3)
    assert found.lines == (Phrase("हमारे शिक्षक कल आपके घर आएंगे", 1),)


def test_only_the_kinds_asked_for_are_read() -> None:
    calls = [_call("Sure, yes.", "Sure, fine.", "Sure, done."), _call("Sure, okay.")]
    found = habits_in(calls, language="en-IN", kinds={"brackets"})
    assert found == Habits()


# --- the block -----------------------------------------------------------------------------

HABITS = Habits(
    openers=(Phrase("sure", 9), Phrase("very good", 4), Phrase("okay sir", 2)),
    closers=(Phrase("okay with you", 5),),
    lines=(Phrase("Our designer can visit your home this week.", 3),),
    words=(Swap("kindly", "please", 2),),
    brackets=(Phrase("(Photos)", 2),),
    greetings=(Phrase("Hello sir", 2),),
    too_long=True,
)


def test_the_block_names_each_habit_once_in_plain_rules() -> None:
    block, kept = speech_heal.compose_block(HABITS, 2000)
    assert kept == HABITS
    assert block.startswith(speech_heal.BLOCK_LEAD)
    assert "Never start a reply with “sure”, “very good”, “okay sir”." in block
    assert "“kindly” (say “please”)" in block
    assert block.endswith("Keep every reply to one or two short sentences.")
    assert kept.kinds() == ALL


def test_over_budget_the_least_used_words_go_first() -> None:
    full, _ = speech_heal.compose_block(HABITS, 2000)
    block, kept = speech_heal.compose_block(HABITS, len(full) - 10)
    assert len(block) <= len(full) - 10
    assert kept.openers == HABITS.openers[:2]
    tight, kept = speech_heal.compose_block(HABITS, 120)
    assert len(tight) <= 120 and tight
    assert speech_heal.compose_block(Habits(), 600) == ("", Habits())


def test_a_new_block_keeps_the_habits_the_last_one_fixed() -> None:
    older = Habits(openers=(Phrase("sure", 4),), words=(Swap("kindly", "please", 2),))
    newer = Habits(openers=(Phrase("sure", 6), Phrase("great", 3)))
    merged = newer.merged(older)
    assert merged.openers == (Phrase("sure", 6), Phrase("great", 3))
    assert merged.words == older.words
    assert Habits.from_json(merged.as_json()) == merged


def _cfg(**kw: object) -> AgentConfig:
    return AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="Front desk",
        direction="inbound",
        system_prompt="Help.",
        opening_line="",
        **kw,
    )  # type: ignore[arg-type]


def test_the_block_rides_last_in_the_call_rules_and_nowhere_else() -> None:
    plain = call_instructions(_cfg())
    block, _ = speech_heal.compose_block(HABITS, 600)
    with_block = call_instructions(_cfg(speech_habits=block))
    assert with_block == f"{plain} {block}"
    assert "speech_habits" not in _cfg(speech_habits=block).model_dump()


def test_the_longest_block_fits_the_engines_call_rules() -> None:
    longest = Settings.model_fields["speech_heal_block_max_chars"].metadata
    ceiling = max(m.le for m in longest if hasattr(m, "le"))
    frames = (SCREEN_CALL_INSTRUCTIONS, COMPUTER_SCREEN_CALL_INSTRUCTIONS)
    assert max(len(f) for f in frames) + 1 + ceiling <= CALL_INSTRUCTIONS_MAX_CHARS


# --- the watch -----------------------------------------------------------------------------

KINDS = ("same_opening", "said_again")


def test_tally_counts_calls_per_kind_and_other_rows() -> None:
    found = speech_heal.tally(
        [["same_opening", "stalled"], [], ["said_again", "same_opening"]], KINDS
    )
    assert found == Tally(calls=3, kinds={"same_opening": 2, "said_again": 1}, other=1)


def _verdict(after: Tally, before: Tally | None = None) -> speech_heal.Verdict:
    return speech_heal.verdict(
        KINDS,
        before or Tally(calls=8, kinds={"same_opening": 6, "said_again": 3}, other=4),
        after,
        fixed_max_calls=1,
        worse_per_100_calls=50,
    )


def test_habits_that_fell_keep_the_block() -> None:
    found = _verdict(Tally(calls=8, kinds={"same_opening": 1}, other=4))
    assert (found.state, found.ended_because) == ("fixed", None)


def test_a_habit_still_there_puts_the_block_back() -> None:
    found = _verdict(Tally(calls=8, kinds={"same_opening": 1, "said_again": 3}, other=4))
    assert (found.state, found.ended_because) == ("rolled_back", "came_back")
    assert found.held == {"same_opening": True, "said_again": False}


def test_other_mistakes_rising_puts_the_block_back() -> None:
    found = _verdict(Tally(calls=8, kinds={}, other=9))
    assert (found.state, found.ended_because) == ("rolled_back", "worse")


def _heal(
    state: str,
    kinds: Sequence[str],
    *,
    ended: str | None = None,
    held: dict[str, bool] | None = None,
    at: int = 0,
) -> Heal:
    return Heal(
        id=uuid7(),
        agent_id=uuid7(),
        kinds=frozenset(kinds),
        block="x",
        habits=Habits(),
        state=state,
        ended_because=ended,
        baseline=Tally(),  # type: ignore[arg-type]
        outcome={"held": held or {}},
        previous_id=None,
        applied_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(hours=at),
        settled_at=None,
    )


def test_a_block_put_back_over_another_kind_leaves_the_older_fix_standing() -> None:
    older = _heal("fixed", ["same_opening"], at=0)
    newer = _heal(
        "rolled_back",
        ["same_opening", "said_again"],
        ended="came_back",
        held={"same_opening": True, "said_again": False},
        at=1,
    )
    heals = [newer, older]
    assert speech_heal.heal_for_kind(heals, "same_opening") is older
    assert speech_heal.heal_for_kind(heals, "said_again") is newer
    assert speech_heal.with_team(heals) == {"said_again"}
    assert speech_heal.in_force(heals) is older


# --- against the database ------------------------------------------------------------------


@pytest.fixture
def _on(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "engine", "thinnest")
    monkeypatch.setattr(settings, "thinnest_call_instructions", True)
    monkeypatch.setattr(settings, "healer_enabled", True)
    monkeypatch.setattr(settings, "healer_paused_playbooks", "")
    monkeypatch.setattr(settings, "healer_shadow_playbooks", "")
    monkeypatch.setattr(settings, "speech_heal_min_calls", 2)
    monkeypatch.setattr(settings, "speech_heal_watch_calls", 3)
    monkeypatch.setattr(settings, "speech_heal_fixed_max_calls", 0)
    monkeypatch.setattr(settings, "speech_heal_worse_per_100_calls", 50)
    monkeypatch.setattr(settings, "speech_heal_block_max_chars", 600)
    monkeypatch.setattr(settings, "speech_heal_calls_read", 20)


async def _agent() -> tuple[UUID, UUID]:
    created = await create_org_with_receptionist(
        name="Meghna Interiors",
        slug=f"speech-{uuid.uuid4().hex[:10]}",
        vertical_template="local_services",
        billing_email=None,
        language="en-IN",
        created_by=None,
    )
    return UUID(str(created["id"])), UUID(str(created["agent_id"]))


async def _real_call(
    tenant_id: UUID,
    agent_id: UUID,
    started: datetime,
    replies: Sequence[str],
    kinds: Sequence[str],
) -> UUID:
    call_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "started_at, created_at, updated_at) VALUES (:id, :t, :a, :e, 'inbound', "
                "'completed', :s, now(), now())"
            ),
            {"id": call_id, "t": tenant_id, "a": agent_id, "e": f"sh_{call_id.hex}", "s": started},
        )
        for turn in _call(*replies).turns:
            await session.execute(
                text(
                    "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                    "text_redacted, created_at, updated_at) VALUES (:id, :t, :c, :i, :sp, :x, "
                    ":x, now(), now())"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "c": call_id,
                    "i": turn.idx,
                    "sp": turn.speaker,
                    "x": turn.text,
                },
            )
    await call_mistakes.record_call_mistakes(
        tenant_id=tenant_id,
        agent_id=agent_id,
        call_id=call_id,
        call_started_at=started,
        found=dict.fromkeys(kinds, 2),
    )
    return call_id


HABIT_REPLIES = (
    "Sure, our designer can visit your home this week.",
    "Sure, we can start next Monday at ten.",
    "Sure, the first visit costs nothing at all.",
)


async def _states(tenant_id: UUID, agent_id: UUID) -> dict[str, str]:
    async with tenant_session(tenant_id) as session:
        return {m.kind: m.state for m in await call_mistakes.agent_mistakes(session, agent_id)}


async def _block(tenant_id: UUID, agent_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return await speech_heal.live_block(session, agent_id=agent_id)


async def _seed_habit(tenant_id: UUID, agent_id: UUID) -> None:
    now = datetime.now(UTC)
    for minutes in (40, 30):
        await _real_call(
            tenant_id, agent_id, now - timedelta(minutes=minutes), HABIT_REPLIES, ["same_opening"]
        )


@pytest.mark.rls
async def test_apply_watch_and_keep(_on: None) -> None:
    tenant_id, agent_id = await _agent()
    await _real_call(
        tenant_id, agent_id, datetime.now(UTC) - timedelta(hours=1), HABIT_REPLIES, ["same_opening"]
    )
    assert (await _states(tenant_id, agent_id))["same_opening"] == "agent_pending"
    await _real_call(
        tenant_id,
        agent_id,
        datetime.now(UTC) - timedelta(minutes=30),
        HABIT_REPLIES,
        ["same_opening"],
    )
    assert (await _states(tenant_id, agent_id))["same_opening"] == "agent_fixing"

    assert await worker.heal_agent(tenant_id, agent_id) == "applied"
    block = await _block(tenant_id, agent_id)
    assert "“sure”" in block
    assert (await _states(tenant_id, agent_id))["same_opening"] == "agent_watching"
    async with tenant_session(tenant_id) as session:
        row = await session.execute(
            text("SELECT live_apply_run_id FROM agent_speech_heals WHERE agent_id = :a"),
            {"a": agent_id},
        )
        assert row.scalar_one() is not None
        loaded = await _load_agent(session, tenant_id, agent_id)
    assert loaded["speech_habits"] == block
    # A second step while it is watched changes nothing.
    assert await worker.heal_agent(tenant_id, agent_id) == "watching"

    later = datetime.now(UTC) + timedelta(minutes=1)
    for n in range(3):
        await _real_call(
            tenant_id,
            agent_id,
            later + timedelta(minutes=n),
            ["Our designer comes on Monday at ten."],
            [],
        )
    assert await worker.heal_agent(tenant_id, agent_id) == "fixed"
    assert await _block(tenant_id, agent_id) == block
    assert (await _states(tenant_id, agent_id))["same_opening"] == "agent_fixed"


@pytest.mark.rls
async def test_apply_then_worse_puts_the_block_back(
    _on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(worker, "alert", lambda _stage, code, **kw: raised.append((code, kw)))
    tenant_id, agent_id = await _agent()
    await _seed_habit(tenant_id, agent_id)
    assert await worker.heal_agent(tenant_id, agent_id) == "applied"
    later = datetime.now(UTC) + timedelta(minutes=1)
    for n in range(3):
        await _real_call(
            tenant_id,
            agent_id,
            later + timedelta(minutes=n),
            ["We will call you back."],
            ["stalled", "caller_line"],
        )
    assert await worker.heal_agent(tenant_id, agent_id) == "rolled_back"
    assert await _block(tenant_id, agent_id) == ""
    assert (await _states(tenant_id, agent_id))["same_opening"] == "agent_rolled_back"
    assert [code for code, _ in raised] == [worker.ROLLED_BACK]
    # Put back over making the agent worse: the loop leaves the kind to our team.
    assert await worker.heal_agent(tenant_id, agent_id) == "nothing_due"


@pytest.mark.rls
async def test_the_sweep_queues_each_due_agent_once_an_hour(
    _on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "AGENTS_PER_TICK", 1_000_000)
    tenant_id, agent_id = await _agent()
    await _seed_habit(tenant_id, agent_id)
    now = datetime.now(UTC)
    await worker._sweep(now)
    await worker._sweep(now)
    async with tenant_session(tenant_id) as session:
        queued = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages WHERE job = :j "
                    "AND payload->>'agent_id' = :a"
                ),
                {"j": worker.AGENT_JOB, "a": str(agent_id)},
            )
        ).scalar_one()
    assert queued == 1


@pytest.mark.rls
@pytest.mark.parametrize("engine", ["bolna", "pipecat"])
async def test_an_agent_on_our_own_keys_is_healed_whatever_the_old_switch_says(
    _on: None, monkeypatch: pytest.MonkeyPatch, engine: str
) -> None:
    monkeypatch.setattr(get_settings(), "engine", engine)
    monkeypatch.setattr(get_settings(), "thinnest_call_instructions", False)
    assert (await worker._sweep(datetime.now(UTC))).startswith("due=")


@pytest.mark.rls
async def test_off_with_our_call_rules_off(_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "thinnest_call_instructions", False)
    assert await worker._sweep(datetime.now(UTC)) == "skipped:call_rules_off"


@pytest.mark.rls
async def test_another_client_reads_no_block(_on: None) -> None:
    tenant_id, agent_id = await _agent()
    other_tenant, _other_agent = await _agent()
    await _seed_habit(tenant_id, agent_id)
    assert await worker.heal_agent(tenant_id, agent_id) == "applied"
    async with tenant_session(other_tenant) as session:
        rows = (await session.execute(text("SELECT count(*) FROM agent_speech_heals"))).scalar_one()
        assert rows == 0
        assert await speech_heal.live_block(session, agent_id=agent_id) == ""
    async with tenant_session(tenant_id) as session:
        assert (
            await session.execute(text("SELECT count(*) FROM agent_speech_heals"))
        ).scalar_one() == 1


@pytest.mark.rls
async def test_the_call_page_says_fixed_in_your_agent(_on: None) -> None:
    from apps.api.crm import service as crm

    tenant_id, agent_id = await _agent()
    await _seed_habit(tenant_id, agent_id)
    call_id = await _real_call(
        tenant_id,
        agent_id,
        datetime.now(UTC) - timedelta(minutes=10),
        HABIT_REPLIES,
        ["same_opening"],
    )
    assert await worker.heal_agent(tenant_id, agent_id) == "applied"
    async with tenant_session(tenant_id) as session:
        started = (
            await session.execute(
                text("SELECT started_at FROM calls WHERE id = :c"), {"c": call_id}
            )
        ).scalar_one()
        found, _script = await crm._call_mistakes_out(
            session,
            call_id,
            agent_id=agent_id,
            campaign_id=None,
            inbound_line_id=None,
            started_at=started,
        )
    assert [(m.kind, m.fix) for m in found] == [("same_opening", "agent_repaired")]
    async with tenant_session(tenant_id) as session:
        kinds = await speech_habits.kind_calls_since(
            session, agent_id, since=datetime.now(UTC) - timedelta(days=1), kinds=["same_opening"]
        )
    assert kinds == {"same_opening": 3}
