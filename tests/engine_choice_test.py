"""An agent's own choice of an engine-hosted voice (D-687, D-880): checked and priced by
`agents/engine_choice.py` before anything reaches the engine, and sent in the slot its rung
takes by the publish.

Also the home of the fixtures other agent-publish tests build on: `_agent`, `_set_columns`,
`attested` and `no_webhook`.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.agents import engine_choice, lifecycle, prompts
from apps.api.agents.service import publish_agent
from apps.api.billing.engine_minutes import BYOK_LLM_VOICE_RATE_KEY, CLEAR_RATE_KEY
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine import reset_engine_cache
from apps.api.engine.fake import DICTATED_SPEECH_CAPABILITIES, FakeEngine
from calevate_shared.engine import AgentConfig, EngineAgentRef
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.hosted_voice_fakes import CatalogueRows, HostingEngine, selected

pytestmark = [pytest.mark.rls]

CLEAR = CLEAR_RATE_KEY
STUDIO = BYOK_LLM_VOICE_RATE_KEY
#: Words a client-facing refusal never says (D-679).
_VENDORS = ("Bolna", "Cartesia", "Sarvam")


@pytest.fixture
def attested(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """The attested rate keys, as a set a test edits: the Clear minute and the Studio one; and
    the console's in-call model offerable on our key, as a publish on a voice-hosting engine
    needs."""
    keys = {CLEAR, STUDIO}

    async def _keys(session: Any, *, engine: str, at: Any) -> frozenset[str]:
        return frozenset(keys)

    async def _billable(session: Any, *, engine: str, rate_key: str, at: Any) -> bool:
        return rate_key in keys

    from apps.api.agents import engine_limits, own_model
    from apps.api.core.settings import get_settings

    monkeypatch.setattr(
        own_model, "offerable_own_models", lambda: (get_settings().in_call_model_default,)
    )

    monkeypatch.setattr(engine_choice, "attested_rate_keys", _keys)
    monkeypatch.setattr(engine_choice, "tts_price_is_billable", lambda provider: True)
    monkeypatch.setattr(engine_limits, "engine_minute_is_billable", _billable)
    return keys


@pytest.fixture
def no_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    """A publish's in-call actions are their own suite's subject."""
    from apps.api.agents import service

    async def _ensure(session: Any, *, engine: str, engine_agent_ref: str, **_kw: Any) -> None:
        return None

    async def _retire(*, agent_id: Any, ref: Any) -> int:
        return 0

    monkeypatch.setattr(service, "ensure_agent_actions", _ensure)
    monkeypatch.setattr(service, "retire_in_call_actions", _retire)


async def _agent() -> tuple[uuid.UUID, uuid.UUID]:
    reset_engine_cache()
    created = await create_org_with_receptionist(
        name="Choice Clinic",
        slug=f"chc-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = created["id"], created["agent_id"]
    await accept_agreements(uuid.UUID(str(tenant_id)))
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body="Greet in Telugu, then book.",
            notes=None,
            created_by=None,
        )
    return tenant_id, agent_id


async def _set_columns(tenant_id: uuid.UUID, agent_id: uuid.UUID, voice: Any, model: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v, engine_model_id = :m WHERE id = :a"),
            {"v": voice, "m": model, "a": agent_id},
        )


async def _route(tenant_id: uuid.UUID, ref: str) -> tuple[str, bool]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT engine_rate_key, active FROM engine_agent_routes "
                    "WHERE engine_agent_ref = :r"
                ),
                {"r": ref},
            )
        ).one()
    return str(row[0]), bool(row[1])


async def _publish(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)


async def _clear(rows: CatalogueRows, **kw: Any) -> str:
    """A Clear voice as we sell it: a Sarvam one."""
    return await rows.add("engine", vendor_id=f"sarvam-v3-{uuid.uuid4().hex[:8]}", **kw)


async def _choose(engine: FakeEngine | None = None, *, for_publish: bool = False, **kw: Any) -> str:
    async with tenant_session(uuid.uuid4()) as session:
        return await engine_choice.require_engine_choice(
            session, engine or HostingEngine(), for_publish=for_publish, **kw
        )


# --- the choice --------------------------------------------------------------------


async def test_no_voice_yet_is_priced_as_the_clear_minute(attested: set[str]) -> None:
    assert await _choose(voice_id=None, model_id=None) == CLEAR


async def test_a_clear_voice_meters_at_the_clear_minute_and_a_studio_voice_at_its_own(
    attested: set[str], hosted_rows: CatalogueRows
) -> None:
    clear = await _clear(hosted_rows)
    studio = await hosted_rows.add("byok")
    assert await _choose(voice_id=clear, model_id=None) == CLEAR
    assert await _choose(voice_id=studio, model_id=None, for_publish=True) == STUDIO


@pytest.mark.parametrize(
    ("case", "model_id", "code"),
    [
        ("raw", None, engine_choice.VOICE_NOT_IN_CATALOGUE),
        ("missing", None, engine_choice.VOICE_NOT_IN_CATALOGUE),
        ("disabled", None, engine_choice.VOICE_NOT_ON_OFFER),
        ("not_added", None, engine_choice.VOICE_NOT_ON_OFFER),
        ("withdrawn", None, engine_choice.VOICE_NOT_ON_OFFER),
        (None, "gpt-x", engine_choice.MODEL_CHOICE_NOT_OFFERED),
    ],
)
async def test_a_choice_that_is_not_allowed_is_refused_by_name(
    attested: set[str],
    hosted_rows: CatalogueRows,
    case: str | None,
    model_id: str | None,
    code: str,
) -> None:
    voice: str | None = None
    if case == "raw":
        voice = "priya"
    elif case == "missing":
        voice = "engine:not-in-the-table"
    elif case == "disabled":
        voice = await _clear(hosted_rows, state="disabled")
    elif case == "not_added":
        voice = await _clear(hosted_rows, origin="synced")
    elif case == "withdrawn":
        voice = await _clear(hosted_rows, withdrawn=True)
    with pytest.raises(ProblemError) as caught:
        await _choose(voice_id=voice, model_id=model_id)
    assert caught.value.code == code
    assert not any(name in (caught.value.detail or "") for name in _VENDORS)


async def test_our_own_model_is_not_a_choice_of_the_engines(attested: set[str]) -> None:
    """`byok:<model>` is checked by `own_model`, not here."""
    assert await _choose(voice_id=None, model_id="byok:gemini-2.5-flash") == CLEAR


async def test_a_held_voice_is_kept_while_usable_and_priced(
    attested: set[str], hosted_rows: CatalogueRows
) -> None:
    disabled = await _clear(hosted_rows, state="disabled")
    archived = await _clear(hosted_rows, state="archived")
    withdrawn = await _clear(hosted_rows, withdrawn=True)
    for voice in (disabled, archived):
        assert await _choose(voice_id=voice, model_id=None, held_voice_id=voice) == CLEAR
    with pytest.raises(ProblemError) as gone:
        await _choose(voice_id=withdrawn, model_id=None, held_voice_id=withdrawn)
    assert gone.value.code == engine_choice.VOICE_NOT_ON_OFFER
    attested.discard(CLEAR)
    with pytest.raises(ProblemError) as unpriced:
        await _choose(voice_id=disabled, model_id=None, held_voice_id=disabled)
    assert unpriced.value.code == engine_choice.VOICE_TIER_UNPRICED


async def test_an_unpriced_rung_is_refused_as_unpriced(
    attested: set[str], hosted_rows: CatalogueRows
) -> None:
    attested.discard(CLEAR)
    voice = await _clear(hosted_rows)
    with pytest.raises(ProblemError) as caught:
        await _choose(voice_id=voice, model_id=None)
    assert caught.value.code == engine_choice.VOICE_TIER_UNPRICED


async def test_a_studio_voice_is_refused_while_our_voice_keys_synthesis_is_unpriced(
    attested: set[str],
    hosted_rows: CatalogueRows,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(engine_choice, "tts_price_is_billable", lambda provider: False)
    voice = await hosted_rows.add("byok")
    with pytest.raises(ProblemError) as caught:
        await _choose(voice_id=voice, model_id=None)
    assert caught.value.code == engine_choice.VOICE_TIER_UNPRICED
    assert not any(name in (caught.value.detail or "") for name in _VENDORS)


@pytest.mark.parametrize(
    "engine",
    [FakeEngine(), FakeEngine(capabilities=DICTATED_SPEECH_CAPABILITIES)],
    ids=["runs-our-voices", "dictated-hosting-nothing"],
)
async def test_a_choice_is_refused_where_the_engine_hosts_no_voices(engine: FakeEngine) -> None:
    for kw, code in (
        ({"voice_id": "engine:x", "model_id": None}, engine_choice.VOICE_CHOICE_NOT_OFFERED),
        ({"voice_id": None, "model_id": "gpt-x"}, engine_choice.MODEL_CHOICE_NOT_OFFERED),
    ):
        with pytest.raises(ProblemError) as caught:
            await _choose(engine, **kw)
        assert caught.value.code == code


# --- the publish path --------------------------------------------------------------


async def test_publish_sends_a_clear_voice_kept_off_our_key_and_meters_the_clear_minute(
    attested: set[str], no_webhook: None, hosted_rows: CatalogueRows
) -> None:
    tenant_id, agent_id = await _agent()
    voice = await _clear(hosted_rows)
    await _set_columns(tenant_id, agent_id, voice, None)
    with selected(HostingEngine()) as engine:
        ref = await _publish(tenant_id, agent_id)
    assert isinstance(engine, HostingEngine)
    sent = engine.sent[-1]
    assert sent.engine_voice_id == voice.removeprefix("engine:")
    assert (sent.engine_byok_voice_id, sent.engine_own_voice_key) == (None, False)
    assert engine.own_voice_key[ref] is False
    assert await _route(tenant_id, ref) == (CLEAR, True)


async def test_publish_puts_a_studio_voice_on_our_key(
    attested: set[str], no_webhook: None, hosted_rows: CatalogueRows
) -> None:
    tenant_id, agent_id = await _agent()
    voice = await hosted_rows.add("byok")
    await _set_columns(tenant_id, agent_id, voice, None)
    with selected(HostingEngine()) as engine:
        ref = await _publish(tenant_id, agent_id)
    assert isinstance(engine, HostingEngine)
    sent = engine.sent[-1]
    assert (sent.engine_voice_id, sent.engine_byok_voice_id) == (None, voice.removeprefix("byok:"))
    assert sent.engine_own_voice_key is True and engine.own_voice_key[ref] is True
    assert await _route(tenant_id, ref) == (STUDIO, True)


async def test_a_rung_switch_is_a_field_change_on_the_same_agent(
    attested: set[str], no_webhook: None, hosted_rows: CatalogueRows
) -> None:
    """D-688: switching Clear to Studio updates the engine's agent in place; its number and
    knowledge stay where they are."""
    tenant_id, agent_id = await _agent()
    clear = await _clear(hosted_rows)
    studio = await hosted_rows.add("byok")
    await _set_columns(tenant_id, agent_id, clear, None)
    with selected(HostingEngine()) as engine:
        first = await _publish(tenant_id, agent_id)
        await _set_columns(tenant_id, agent_id, studio, None)
        second = await _publish(tenant_id, agent_id)
    assert isinstance(engine, HostingEngine)
    assert engine.deleted == [] and second == first
    assert engine.own_voice_key[first] is True
    assert await _route(tenant_id, first) == (STUDIO, True)


async def test_a_publish_the_platform_holds_on_the_wrong_key_is_not_applied(
    attested: set[str], no_webhook: None, hosted_rows: CatalogueRows
) -> None:
    """A Clear agent the platform still holds on our Cartesia key would bill at the Studio
    rate: the read-back refuses it."""
    tenant_id, agent_id = await _agent()
    voice = await _clear(hosted_rows)
    await _set_columns(tenant_id, agent_id, voice, None)
    engine = HostingEngine()
    real_create = engine.create_agent

    async def _create_stuck_on(cfg: AgentConfig) -> EngineAgentRef:
        ref = await real_create(cfg)
        engine.own_voice_key[ref] = True
        return ref

    engine.create_agent = _create_stuck_on  # type: ignore[method-assign]
    with selected(engine), pytest.raises(ProblemError):
        await _publish(tenant_id, agent_id)


@pytest.mark.parametrize(
    ("withdrawn", "code"),
    [(None, engine_choice.VOICE_REQUIRED), (True, engine_choice.VOICE_NOT_ON_OFFER)],
)
async def test_publish_refuses_no_voice_and_a_withdrawn_voice_before_any_vendor_write(
    attested: set[str],
    no_webhook: None,
    hosted_rows: CatalogueRows,
    withdrawn: bool | None,
    code: str,
) -> None:
    tenant_id, agent_id = await _agent()
    voice = None if withdrawn is None else await _clear(hosted_rows, withdrawn=True)
    await _set_columns(tenant_id, agent_id, voice, None)
    with selected(HostingEngine()) as engine, pytest.raises(ProblemError) as caught:
        await _publish(tenant_id, agent_id)
    assert caught.value.code == code
    assert isinstance(engine, HostingEngine) and engine.sent == []


@pytest.mark.parametrize("state", ["disabled", "archived"])
async def test_an_agent_keeps_a_voice_no_longer_offered_and_is_republished_on_it(
    attested: set[str], no_webhook: None, hosted_rows: CatalogueRows, state: str
) -> None:
    """D-880: an operator stopping a voice stops new choices, not the agents already on it."""
    tenant_id, agent_id = await _agent()
    voice = await _clear(hosted_rows, state=state)
    await _set_columns(tenant_id, agent_id, voice, None)
    with selected(HostingEngine()) as engine:
        ref = await _publish(tenant_id, agent_id)
        again = await _publish(tenant_id, agent_id)
    assert isinstance(engine, HostingEngine) and again == ref
    assert engine.sent[-1].engine_voice_id == voice.removeprefix("engine:")


@pytest.mark.parametrize("status", ["draft", "paused"])
async def test_a_voice_no_longer_offered_cannot_be_chosen_anew_but_can_be_kept(
    attested: set[str], hosted_rows: CatalogueRows, status: str
) -> None:
    """On a draft and on a ready agent (republished by the edit, D-876) alike: switching to a
    disabled voice is refused before the write, and re-sending the voice it holds is not."""
    tenant_id, agent_id = await _agent()
    held = await _clear(hosted_rows, state="disabled")
    other = await _clear(hosted_rows, state="disabled")
    await _set_columns(tenant_id, agent_id, held, None)
    if status == "paused":
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE agents SET engine_agent_ref = 'ag_kept', status = 'paused' "
                    "WHERE id = :a"
                ),
                {"a": agent_id},
            )
    with selected(HostingEngine()):
        with pytest.raises(ProblemError) as caught:
            async with tenant_session(tenant_id) as session:
                await lifecycle.update_agent(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    engine_voice_id=other,
                    set_engine_voice_id=True,
                )
        if status == "draft":
            async with tenant_session(tenant_id) as session:
                await lifecycle.update_agent(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    engine_voice_id=held,
                    set_engine_voice_id=True,
                )
    assert caught.value.code == engine_choice.VOICE_NOT_ON_OFFER
    async with tenant_session(tenant_id) as session:
        kept = (
            await session.execute(
                text("SELECT engine_voice_id FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).scalar_one()
    assert kept == held


async def test_an_engine_running_our_voices_never_sees_a_stored_choice(no_webhook: None) -> None:
    tenant_id, agent_id = await _agent()
    await _set_columns(tenant_id, agent_id, "engine:priya", None)
    sent: list[AgentConfig] = []

    class _Recording(FakeEngine):
        async def create_agent(self, cfg: AgentConfig) -> EngineAgentRef:
            sent.append(cfg)
            return await super().create_agent(cfg)

    with selected(_Recording()):
        await _publish(tenant_id, agent_id)
    last = sent[-1]
    assert (last.engine_voice_id, last.engine_byok_voice_id, last.engine_own_voice_key) == (
        None,
        None,
        None,
    )


async def test_a_dictated_leg_without_hosted_voices_refuses_a_stored_choice(
    no_webhook: None,
) -> None:
    tenant_id, agent_id = await _agent()
    await _set_columns(tenant_id, agent_id, "priya", None)
    engine = FakeEngine(capabilities=DICTATED_SPEECH_CAPABILITIES)
    with selected(engine), pytest.raises(ProblemError) as caught:
        await _publish(tenant_id, agent_id)
    assert caught.value.code == engine_choice.VOICE_CHOICE_NOT_OFFERED


# --- the update route's seam -------------------------------------------------------


async def test_a_draft_stores_a_valid_choice_and_refuses_an_invalid_one(
    attested: set[str], hosted_rows: CatalogueRows
) -> None:
    tenant_id, agent_id = await _agent()
    voice = await _clear(hosted_rows)
    with selected(HostingEngine()):
        async with tenant_session(tenant_id) as session:
            await lifecycle.update_agent(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                engine_voice_id=voice,
                set_engine_voice_id=True,
            )
        with pytest.raises(ProblemError) as caught:
            async with tenant_session(tenant_id) as session:
                await lifecycle.update_agent(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    engine_model_id="gpt-x",
                    set_engine_model_id=True,
                )
    assert caught.value.code == engine_choice.MODEL_CHOICE_NOT_OFFERED
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT engine_voice_id, engine_model_id FROM agents WHERE id = :a"),
                {"a": agent_id},
            )
        ).one()
    assert tuple(row) == (voice, None)


async def test_a_voice_is_cleared_on_a_draft_and_refused_on_a_published_agent(
    attested: set[str],
) -> None:
    """A ready agent is republished by the edit itself (D-876), and a publish refuses a
    cleared voice (`engine_voice_required`), so the edit is refused whole and the voice stays.
    A draft the engine does not hold stores the clearing."""
    tenant_id, agent_id = await _agent()
    await _set_columns(tenant_id, agent_id, "engine:anjali", None)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = 'ag_x', status = 'paused' WHERE id = :a"),
            {"a": agent_id},
        )
    with selected(HostingEngine()), pytest.raises(ProblemError) as caught:
        async with tenant_session(tenant_id) as session:
            await lifecycle.update_agent(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                engine_voice_id=None,
                set_engine_voice_id=True,
            )
    assert caught.value.code == engine_choice.VOICE_REQUIRED

    async with tenant_session(tenant_id) as session:
        kept = (
            await session.execute(
                text("SELECT engine_voice_id FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).scalar_one()
        assert kept == "engine:anjali"
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = NULL, status = 'draft' WHERE id = :a"),
            {"a": agent_id},
        )
    with selected(HostingEngine()):
        async with tenant_session(tenant_id) as session:
            await lifecycle.update_agent(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                engine_voice_id=None,
                set_engine_voice_id=True,
            )
    async with tenant_session(tenant_id) as session:
        held = (
            await session.execute(
                text("SELECT engine_voice_id FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).scalar_one()
    assert held is None
