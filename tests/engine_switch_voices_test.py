"""Voices and typed rehearsals across engines, and the switch's own surface (D-1097).

1. A Clear voice an engine cannot speak is replaced by the nearest one on offer there, the pair
   is kept, and moving back gives the agent its own voice, unless somebody chose another.
2. One engine's voice listing never withdraws another's, and only voices the engine in use can
   speak are offered.
3. An agent on our own keys is tried by typing: its own prompt, our own model, no action run.
4. The API refuses an engine that is not ready, and the settings screen sends the operator here.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from apps.api.agents import engine_voices, own_stack_chat, voice_pick
from apps.api.agents import service as agents_service
from apps.api.agents.hosted_voices import (
    list_hosted_voices,
    offered_hosted_voices,
    speaks_here,
    sync_hosted_voices,
)
from apps.api.agents.llm_models import NO_ATTESTED_PRICE_REASON, NO_CREDENTIAL_REASON
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import on_engine
from apps.api.engine.acting import moving_to
from apps.api.engine.catalogue import HostedVoice, HostedVoiceListing
from apps.api.engine.fake import FakeEngine
from apps.api.ops import engine_switch
from apps.api.ops.config_service import set_value
from apps.workers.chat import ChatOutcome, ToolCall
from calevate_shared.engine import AgentConfig, ModelConfig
from sqlalchemy import text
from tests.agent_lifecycle_test import _tenant
from tests.hosted_voice_fakes import CatalogueRows

pytestmark = pytest.mark.rls


@pytest_asyncio.fixture
async def voices() -> AsyncIterator[CatalogueRows]:
    rows = CatalogueRows()
    yield rows
    await rows.cleanup()


@pytest.fixture(autouse=True)
def _priced(monkeypatch: pytest.MonkeyPatch) -> None:
    async def every_key(*_a: Any, **_kw: Any) -> frozenset[str]:
        return frozenset({"studio", "premium", "standard", "byok_voice"})

    monkeypatch.setattr(engine_voices, "attested_rate_keys", every_key)
    # The billing map's own subject (`own_key_engine_money_test`).
    monkeypatch.setattr(
        voice_pick, "rung_of_source", lambda _e, source: "studio" if source == "byok" else "clear"
    )


async def _add(
    rows: CatalogueRows, vendor: str, *, gender: str, tones: tuple[str, ...] = (), accent: str
) -> str:
    voice_id = await rows.add("engine", vendor_id=vendor, label=vendor[-12:], accent=accent)
    async with admin_session() as session:
        await session.execute(
            text(
                "UPDATE platform_voice_catalog SET gender = :g, tone_tags = :t WHERE voice_id = :v"
            ),
            {"g": gender, "t": list(tones), "v": voice_id},
        )
    return voice_id


def _sarvam(name: str) -> str:
    return f"sarvam-v4-{name}{uuid.uuid4().hex[:8]}"


# --- 1. the voice --------------------------------------------------------------------------


async def test_the_nearest_voice_stands_in_and_the_agents_own_comes_back(
    voices: CatalogueRows,
) -> None:
    tenant_id, agent_id, _ = await _tenant()
    mine = f"t{uuid.uuid4().hex[:8]}"
    own = await _add(voices, mine, gender="female", tones=("warm",), accent="hi")
    await _add(voices, _sarvam("man"), gender="male", tones=("warm",), accent="te")
    plain = await _add(voices, _sarvam("plain"), gender="female", accent="te")
    warm = await _add(voices, _sarvam("warm"), gender="female", tones=("warm",), accent="te")

    async def settle(engine: str, voice: str) -> str | None:
        with on_engine(engine):  # type: ignore[arg-type]
            async with tenant_session(tenant_id) as session:
                return await engine_voices.settle_voice(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    voice_id=voice,
                    language="te-IN",
                )

    async def here(engine: str, voice: str) -> str | None:
        with on_engine(engine):  # type: ignore[arg-type]
            async with tenant_session(tenant_id) as session:
                return await engine_voices.voice_here(session, agent_id=agent_id, voice_id=voice)

    assert await settle("bolna", own) == warm, "not the same gender and tone"
    assert await here("bolna", own) == warm
    # What a publish there composes is the agent in that voice, and nothing else of it changed.
    with on_engine("bolna"):
        async with tenant_session(tenant_id) as session:
            agent = await agents_service._load_agent(session, tenant_id, agent_id)
            speaks = {**agent, "engine_voice_id": own, "language_primary": "te-IN"}
            moved = await agents_service._voiced_here(session, tenant_id=tenant_id, agent=speaks)  # type: ignore[arg-type]
    assert moved == {**speaks, "engine_voice_id": warm}
    # Our own loop speaks the same voices, so nothing changes between the two new engines.
    assert await settle("pipecat", warm) == warm
    # Back: its own voice again, and forward again: the same stand-in.
    assert await settle("thinnest", warm) == own
    assert await settle("bolna", own) == warm
    # Somebody chose another voice meanwhile: the old pairing does not undo that choice.
    assert await here("thinnest", plain) == plain

    # An agent whose language no voice on offer speaks is refused by name, and moves nowhere.
    with pytest.raises(ProblemError) as none_speaks_it, on_engine("bolna"):
        async with tenant_session(tenant_id) as session:
            await engine_voices.settle_voice(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                voice_id=f"engine:t{uuid.uuid4().hex[:8]}",
                language="xx-IN",
            )
    assert none_speaks_it.value.code == engine_voices.NO_VOICE_HERE


async def test_a_voice_of_the_agents_own_language_comes_before_a_matching_tone(
    voices: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every Sarvam voice speaks every language with its own accent, so a Hindi agent given a
    Telugu voice is a change a person has to be shown."""
    tenant_id, agent_id, _ = await _tenant()
    own = await _add(
        voices, f"t{uuid.uuid4().hex[:8]}", gender="male", tones=("warm",), accent="hi"
    )
    telugu = await _add(voices, _sarvam("te"), gender="male", tones=("warm",), accent="te")
    on_offer = {telugu}

    async def offered(session: Any) -> list[Any]:
        rows = await list_hosted_voices(session, scope="all")
        return [row for row in rows if row.voice_id in on_offer]

    monkeypatch.setattr(engine_voices, "offered_hosted_voices", offered)

    async def change() -> tuple[str | None, str | None, str | None]:
        async with untenanted_session() as session:
            names = {r.voice_id: r for r in await list_hosted_voices(session, scope="all")}
        with on_engine("bolna"):
            async with tenant_session(tenant_id) as session:
                found = await engine_switch._voice_change(
                    session,
                    to="bolna",
                    agent_id=agent_id,
                    voice_id=own,
                    language="hi-IN",
                    names=names,
                )
        return found.now, found.now_language, found.language

    assert await change() == (telugu[-12:], "Telugu", "Hindi")
    on_offer.add(hindi := await _add(voices, _sarvam("hi"), gender="male", accent="hi"))
    assert await change() == (hindi[-12:], None, None)


async def test_a_stand_in_the_next_engine_lacks_is_replaced_and_its_own_voice_comes_back(
    voices: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ThinnestAI, our loop, Bolna, ThinnestAI. Bolna's list leaves out the stand-in our loop
    gave: the move is not refused, the preview says so, and two stand-ins later the agent has
    the voice it began with."""
    tenant_id, agent_id, _ = await _tenant()
    own = await _add(voices, f"t{uuid.uuid4().hex[:8]}", gender="female", accent="te")
    on_loop = await _add(voices, _sarvam("loop"), gender="female", accent="te")
    on_bolna = await _add(voices, _sarvam("bolna"), gender="female", accent="te")
    async with admin_session() as session:
        await session.execute(
            text(
                "UPDATE platform_voice_catalog SET withdrawn_from = "
                "jsonb_build_object(CAST(:e AS text), now()) WHERE voice_id = :v"
            ),
            [{"v": on_loop, "e": "bolna"}, {"v": on_bolna, "e": "pipecat"}],
        )

    async def offered(session: Any) -> list[Any]:
        rows = await list_hosted_voices(session, scope="all")
        return [r for r in rows if r.voice_id in {on_loop, on_bolna} and r.withdrawn_at is None]

    monkeypatch.setattr(engine_voices, "offered_hosted_voices", offered)

    async def move(to: Any, voice: str | None) -> str | None:
        with moving_to(to):
            async with tenant_session(tenant_id) as session:
                held = await engine_voices.voice_here(session, agent_id=agent_id, voice_id=voice)
                return await engine_voices.settle_voice(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    voice_id=held,
                    language="te-IN",
                )

    assert await move("pipecat", own) == on_loop
    with on_engine("bolna"):
        async with tenant_session(tenant_id) as session:
            assert not await engine_voices.keeps_voice(session, voice_id=on_loop)
            # Not a move: a saved setting never changes a voice by itself.
            assert on_loop == await engine_voices.settle_voice(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                voice_id=on_loop,
                language="te-IN",
            )
    assert await move("bolna", on_loop) == on_bolna
    assert await move("thinnest", on_bolna) == own


async def test_the_client_is_shown_the_voice_its_callers_hear_after_a_move(
    voices: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Moved to Bolna, the agent speaks the stand-in while its own ThinnestAI voice stays on
    file for the way back: its page and its voice panel name the stand-in, not the voice nobody
    hears any more. An agent still on ThinnestAI is shown its own."""
    from apps.api.agents import publishing, roster

    tenant_id, agent_id, _ = await _tenant()
    own = await _add(voices, f"t{uuid.uuid4().hex[:8]}", gender="female", accent="te")
    stand_in = await _add(voices, _sarvam("heard"), gender="female", accent="te")
    async with tenant_session(tenant_id) as session:
        await engine_voices.record_voice_move(
            session, tenant_id=tenant_id, agent_id=agent_id, from_voice=own, to_voice=stand_in
        )
        await session.execute(
            text(
                "UPDATE agents SET status = 'live', engine_voice_id = :v, tts_voice = NULL, "
                "engine_agent_ref = :ref WHERE id = :aid"
            ),
            {"v": own, "ref": f"bolna:{uuid.uuid4()}", "aid": agent_id},
        )
    monkeypatch.setattr(get_settings(), "engine", "bolna")

    async def shown() -> tuple[str | None, str | None, str]:
        async with tenant_session(tenant_id) as session:
            out = await roster.agent_by_id(session, agent_id)
            listed = {a.id: a for a in await roster.list_agents(session)}[agent_id]
        assert out is not None and listed.engine_voice_id == out.engine_voice_id
        state = await publishing.pending_state_for(tenant_id=tenant_id, agent_id=agent_id)
        assert state.voice.configured is not None
        return out.engine_voice_id, state.voice.configured.voice_id, state.voice.headline

    labels = {r.voice_id: r.label for r in await _catalogue_rows()}
    page, panel, headline = await shown()
    assert (page, panel) == (stand_in, stand_in)
    assert str(labels[stand_in]) in headline

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = :ref WHERE id = :aid"),
            {"ref": f"agent_{uuid.uuid4().hex[:12]}", "aid": agent_id},
        )
    monkeypatch.setattr(get_settings(), "engine", "thinnest")
    page, panel, _ = await shown()
    assert (page, panel) == (own, own)


async def _catalogue_rows() -> list[Any]:
    async with untenanted_session() as session:
        return list(await list_hosted_voices(session, scope="all"))


async def test_the_preview_reads_the_engines_own_list_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.agents import hosted_voices

    read: list[str] = []

    async def sync(_session: Any, _engine: Any, *, engine_name: str, **_kw: Any) -> None:
        read.append(engine_name)
        raise ProblemError.business_rule("down", "It did not answer.")

    monkeypatch.setattr(hosted_voices, "sync_hosted_voices", sync)
    # A list that cannot be read stops nothing.
    assert (await engine_switch.preview("pipecat")).to == "pipecat"
    assert read == ["pipecat"]


async def test_voice_moves_are_invisible_across_tenants(voices: CatalogueRows) -> None:
    mine, agent_id, _ = await _tenant()
    theirs, _, _ = await _tenant()
    async with tenant_session(mine) as session:
        await engine_voices.record_voice_move(
            session, tenant_id=mine, agent_id=agent_id, from_voice="engine:a", to_voice="engine:b"
        )
    async with tenant_session(theirs) as session:
        seen = (await session.execute(text("SELECT count(*) FROM agent_voice_moves"))).scalar()
    assert seen == 0
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(theirs) as session:
            await engine_voices.record_voice_move(
                session, tenant_id=mine, agent_id=agent_id, from_voice="x", to_voice="y"
            )


# --- 2. the catalogue ----------------------------------------------------------------------


async def test_only_voices_this_engine_speaks_are_offered(voices: CatalogueRows) -> None:
    thinnest = await _add(voices, f"t{uuid.uuid4().hex[:8]}", gender="female", accent="hi")
    sarvam = await _add(voices, _sarvam("on"), gender="female", accent="te")
    studio = await voices.add("byok")
    for engine, expected in (("thinnest", {thinnest, studio}), ("bolna", {sarvam, studio})):
        with on_engine(engine):  # type: ignore[arg-type]
            async with untenanted_session() as session:
                offered = {row.voice_id for row in await offered_hosted_voices(session)}
        assert offered & {thinnest, sarvam, studio} == expected
    assert speaks_here("pipecat", sarvam) and not speaks_here("pipecat", thinnest)


async def test_one_engines_listing_does_not_withdraw_anothers_voices(
    voices: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    thinnest = await _add(voices, f"t{uuid.uuid4().hex[:8]}", gender="female", accent="hi")
    listed = _sarvam("listed")
    voices.track(f"engine:{listed}")

    class _Lists(FakeEngine):
        async def list_hosted_voices(self) -> HostedVoiceListing:
            return HostedVoiceListing(
                voices=[
                    HostedVoice(voice_id=listed, label="Listed", source="engine", band="studio")
                ]
            )

        async def own_key_state(self) -> Any:
            raise ProblemError.business_rule("off", "off")

    async def none_ready(*_a: Any, **_kw: Any) -> None:
        return None

    from apps.api.agents import hosted_voices

    monkeypatch.setattr(hosted_voices, "_studio_listing", none_ready)
    # `sarvam` joins the catalogue's provider CHECK in the prices migration; any provider that
    # is not ThinnestAI proves the same thing here.
    monkeypatch.setattr(hosted_voices, "CLEAR_PROVIDER", "cartesia")
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    async with admin_session() as session:
        await sync_hosted_voices(session, _Lists(name="bolna"), engine_name="bolna")  # type: ignore[arg-type]
    async with untenanted_session() as session:
        held = {r.voice_id: r for r in await list_hosted_voices(session, scope="all")}
    assert held[thinnest].withdrawn_at is None
    assert f"engine:{listed}" in held


async def test_a_shared_voice_is_withdrawn_only_for_the_engine_whose_list_dropped_it(
    voices: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bolna, in use, listed four of our loop's Sarvam voices and took the rest off the loop."""
    from apps.api.agents import hosted_voices

    both, loop_only = _sarvam("both"), _sarvam("loop")
    for name in (both, loop_only):
        voices.track(f"engine:{name}")
    lists = {"pipecat": [both, loop_only], "bolna": [both]}

    class _Lists(FakeEngine):
        async def list_hosted_voices(self) -> HostedVoiceListing:
            return HostedVoiceListing(
                voices=[
                    HostedVoice(voice_id=name, label=name, source="engine", band="studio")
                    for name in lists[self.name]
                ]
            )

    async def none_ready(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(hosted_voices, "_studio_listing", none_ready)

    async def read(engine: Any) -> None:
        async with admin_session() as session:
            await sync_hosted_voices(session, _Lists(name=engine), engine_name=engine)  # type: ignore[arg-type]

    async def gone_from(engine: Any) -> set[str]:
        with on_engine(engine):
            async with untenanted_session() as session:
                rows = await list_hosted_voices(session, scope="all")
        mine = {f"engine:{both}", f"engine:{loop_only}"}
        return {r.voice_id for r in rows if r.voice_id in mine and r.withdrawn_at is not None}

    for selected in ("bolna", "pipecat"):
        monkeypatch.setattr(get_settings(), "engine", selected)
        await read("pipecat")
        await read("bolna")
        assert await gone_from("pipecat") == set()
        assert await gone_from("bolna") == {f"engine:{loop_only}"}
    # Named by its list again, it is back there.
    lists["bolna"].append(loop_only)
    await read("bolna")
    assert await gone_from("bolna") == set()


async def test_cartesia_not_answering_does_not_take_the_clear_voices_with_it(
    voices: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.agents import hosted_voices

    clear = _sarvam("alone")
    voices.track(f"engine:{clear}")

    class _Lists(FakeEngine):
        async def list_hosted_voices(self) -> HostedVoiceListing:
            return HostedVoiceListing(
                voices=[HostedVoice(voice_id=clear, label=clear, source="engine", band="studio")]
            )

    async def down(*_a: Any, **_kw: Any) -> None:
        raise ProblemError(kind="dependency", code="engine_unreachable", title="No", detail="No")

    monkeypatch.setattr(hosted_voices, "_studio_listing", down)
    async with admin_session() as session:
        read = await sync_hosted_voices(
            session,
            _Lists(name="pipecat"),  # type: ignore[arg-type]
            engine_name="pipecat",
        )
    assert read.studio_skipped_reason == hosted_voices.STUDIO_NOT_READ_REASON
    with on_engine("pipecat"):
        async with untenanted_session() as session:
            held = {r.voice_id for r in await list_hosted_voices(session, scope="all")}
    assert f"engine:{clear}" in held


# --- 3. typing to an agent on our own keys ----------------------------------------------------


def _config(tenant_id: UUID, agent_id: UUID) -> AgentConfig:
    return AgentConfig(
        tenant_id=str(tenant_id),
        agent_id=str(agent_id),
        name="Asha",
        direction="inbound",
        language_primary="te-IN",
        system_prompt="You are Asha. Open nine to six.",
        opening_line="Namaste, Asha here.",
        ai_disclosure_notice="",
        recording_notice="",
        models=ModelConfig(),
        webhook_url="https://hooks.example/engine",
        max_call_duration_s=300,
    )


async def test_an_agent_on_our_own_keys_answers_from_its_own_prompt_and_runs_no_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _ = await _tenant()
    engine = FakeEngine(name="bolna")
    ref = await engine.create_agent(_config(tenant_id, agent_id))
    asked: list[list[dict[str, Any]]] = []
    answers = iter(
        [
            ChatOutcome(
                content="",
                tool_calls=(
                    ToolCall(
                        id="1",
                        name="arrange_return_call",
                        arguments=json.dumps({"callback_time": "17:00", "name": "not kept"}),
                    ),
                ),
            ),
            ChatOutcome(content="I will call you at five."),
            ChatOutcome(content="Yes, at five."),
        ]
    )

    async def complete(_leg: Any, messages: Any, **_kw: Any) -> ChatOutcome:
        asked.append(list(messages))
        return next(answers)

    monkeypatch.setattr(own_stack_chat, "complete", complete)
    monkeypatch.setattr(get_settings(), "gemini_api_key", "test-key")
    chat = own_stack_chat.chat_engine(engine)
    assert chat is not None

    first = await chat.test_chat(ref, "Call me at five")
    assert first.reply == "I will call you at five."
    assert first.tool_results[0].arguments == (("callback_time", "17:00"),)
    assert "Open nine to six." in asked[0][0]["content"]
    assert asked[0][1]["role"] == "assistant", "the caller has heard the opening already"

    second = await chat.test_chat(ref, "Sure?", session=first.session)
    assert second.session == first.session and second.reply == "Yes, at five."
    assert [m["role"] for m in asked[-1]].count("user") == 2, "the conversation was not kept"
    # A session of another agent starts its own conversation.
    other = await engine.create_agent(_config(tenant_id, uuid.uuid4()))
    answers = iter([ChatOutcome(content="Hello.")])
    assert (await chat.test_chat(other, "Hi", session=first.session)).session != first.session


def test_an_engine_with_no_sandbox_and_not_on_our_keys_cannot_be_tried() -> None:
    assert own_stack_chat.chat_engine(FakeEngine()) is None


# --- 4. the surface ------------------------------------------------------------------------


async def test_each_missing_thing_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = get_settings()
    for field in ("plivo_auth_id", "plivo_auth_token", "voice_worker_stream_url", "gemini_api_key"):
        monkeypatch.setattr(cfg, field, None)
    async with untenanted_session() as session:
        ready = await engine_switch.readiness(session, "pipecat")
    missing = {check.code: check.missing for check in ready.checks if not check.ok}
    assert not ready.ready
    assert missing["carrier"] == "Missing the Plivo account id and the Plivo token."
    assert "the call loop's address" in (missing["stream_address"] or "")
    assert "the Gemini key" in (missing["own_keys"] or "")
    assert "Google" in (missing["speech_data_use"] or ""), "caller speech to an unattested account"
    assert all(
        check.credentials or check.settings or check.panel for check in ready.checks if not check.ok
    )


async def test_the_model_calls_answer_with_is_a_step_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Publishing refuses an unpriced model, so an engine called ready without one would leave
    every agent behind."""
    said: list[str | None] = [NO_ATTESTED_PRICE_REASON]
    monkeypatch.setattr(engine_switch, "unofferable_reason", lambda *_a, **_kw: said[0])
    monkeypatch.setattr(get_settings(), "gemini_api_key", "key")

    async def step() -> engine_switch.Check:
        async with untenanted_session() as session:
            found = await engine_switch.readiness(session, "pipecat")
        return next(check for check in found.checks if check.code == "language_model")

    unpriced = await step()
    assert not unpriced.ok and "price" in (unpriced.missing or "")
    assert unpriced.model == get_settings().thinnest_own_model_default
    said[0] = "this platform does not run it"
    assert "Choose another model" in ((await step()).missing or "")
    # A key only the server's own file holds is not read for the model, and the step says which.
    said[0] = NO_CREDENTIAL_REASON
    assert "saved in this console" in ((await step()).missing or "")
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    assert (await step()).missing == "Gemini 3.1 Flash-Lite needs the Gemini key."
    said[0] = None
    assert (await step()).ok


async def test_the_engine_is_not_saved_on_the_settings_screen() -> None:
    with pytest.raises(ProblemError) as refused:
        async with admin_session() as session:
            await set_value(
                session,
                key="engine",
                value="bolna",
                note="by hand",
                actor_id=uuid.uuid4(),
                expected_revision=0,
            )
    assert refused.value.code == "engine_changed_on_its_own_screen"


def test_the_per_call_deletion_reads_only_the_calls_of_the_engine_asked() -> None:
    from apps.api.compliance.engine_content import DELETED_PER_CALL
    from apps.api.engine.acting import handle_pattern

    assert re.compile(DELETED_PER_CALL).pattern in {
        handle_pattern("thinnest"),
        handle_pattern("thinnest").replace("pipecat|bolna", "bolna|pipecat"),
    }
    assert not re.match(DELETED_PER_CALL, "bolna:x") and re.match(DELETED_PER_CALL, "conv_1@org_2")
