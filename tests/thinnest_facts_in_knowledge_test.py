"""On ThinnestAI the business facts live in the agent's knowledge, not its prompt (D-678).

The founder's decision (6 Oct 2026): the `instructions` field (20,000 characters, re-sent
on every turn: `snapshots/2026-10-07/pages/api-reference/agents/update-agent.md:426-431`) holds
our platform rules and
the client's script; the script's [T0 FACTS] block is pushed as one knowledge document,
replaced on republish and removed when the facts go. Every other engine composes exactly as
before, which the pinned digests below hold byte for byte.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from apps.api.agents import prompts
from apps.api.agents.engine_facts import FACTS_TITLE
from apps.api.agents.engine_limits import refuse_over_engine_limits
from apps.api.agents.service import _load_agent, _to_config, publish_agent
from apps.api.agents.t0_block import T0_HEADER, block_of, without_block
from apps.api.db.session import tenant_session
from apps.api.engine import reset_engine_cache
from apps.api.engine.fake import FakeEngine
from apps.api.engine.thinnest import THINNEST_CAPABILITIES
from apps.api.kb.service import recorded_handles_of_agent
from calevate_shared.engine import (
    CONFIDENTIALITY_MARKER,
    FACTS_IN_KNOWLEDGE_GUIDANCE,
    TRUTHFUL_ANSWER_MARKER,
    AgentConfig,
    EngineAgentRef,
    EngineKBRef,
    KBSourceRef,
    compose_engine_prompt,
)
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.workspace_support import give_own_workspace

FACTS = f"{T0_HEADER}\nHours: mon 09:30-18:00; sun closed\nService: Root canal - Rs 8000"
SCRIPT = f"[IDENTITY] Sunrise Clinic receptionist\n{FACTS}\n[TASK FLOW]\nGreet, then book.\n"


# --- every other engine: byte-identical -------------------------------------------

#: sha256 of `compose_engine_prompt` for the two configs below. A change here is a change to
#: every other engine's prompt, so it is re-pinned only by a decision that changes the
#: platform layers on purpose (last: D-965, 2 Nov 2026: a no to the opening's question is no
#: yes, a bare "OK" re-asks only after a question, the name waits for a use, not knowing an
#: answer gets help; before it D-961: a claim about the person needs THIS CALL, answer from
#: knowledge before a call back).
#: The screen switch, off here, adds nothing.
#: D-969: numbers digit by digit, one step a turn, the call-back time rule, the placed-call
#: permission rule and the memory notice in the agent's own words.
#: 5 Nov 2026: HOW TO SPEAK says "hesitant to go ahead", not "unsure about buying", and the
#: approved spoken examples carry no delivery or purchase turn, since every business's prompt
#: carries them.
#: D-971: the memory goodbye rule is gone; nothing about memory is said on a call.
#: 5 Nov 2026: speech written as native speakers write it (F-5); a later hello never
#: restarts, "forgot us?" gets who and why, "what do you hold?" gets THIS CALL's details.
#: 6 Nov 2026: no greeting in any later turn, a line spoken over comes back in new words, and
#: a question is answered rather than the last point repeated.
#: 8 Nov 2026 (D-973): our own caller-memory section is gone; memory is the engine's alone.
#: 9 Nov 2026: a suffix joins its word where the language's print does, and a placed call
#: takes nothing the person has or uses from a step's line; a step that says to greet or
#: introduce is told that is done; a reaction is never the same twice in a call.
#: D-979, D-986, D-988 (10-14 Nov 2026): an earlier call is brought up only when the caller
#: does or it is why we call, and says what was talked about, not what is true now; a reply
#: opens with a full stop; the language guides carry no brackets; two full sentences in
#: another language switch it, a few words never do.
#: D-1022 (19 Nov 2026): never a reaction alone, adapt to the answer, "anything else?" once and
#: "that is all" closes, a name THIS CALL has is never asked or invented.
#: D-1024 (20 Nov 2026): whole sentences, commas only where needed, English loanwords in
#: English letters; a few words in English letters never switch the language; the Telugu
#: register is how friends talk on the phone, one honorific a reply at most; a reply opens
#: with the point itself, never a reaction; registers name no trade; the agent's own language in
#: English letters never switches it (21 Nov 2026).
#: 23 Nov 2026: one point a turn, only what was asked is answered, an off-the-point reply is
#: asked about, no two replies open or end alike, a check is asked for, no reassurance
#: without a fact.
#: 24 Nov 2026: fillers once a call each, said at the list; no reaction twice a call; the word
#: list as arrows led by "never the left, even scripted".
#: 24 Nov 2026 (12:15): a step's turn invites the person to say when it is done.
#: 25 Nov 2026 (01:37): the invitation in new words, an unclear reply never counted done, no
#: "OK after one" clause; a per-call value in the quoted first words is quoted as a mark.
#: 26 Nov 2026 (Varsha, 16:03): a step's turn ends on the action, never "say when done";
#: "what?" after a step gets it again, shorter; no filler list in the register line; a yes
#: to the opening goes on to the first step, and a step that offers help is done.
#: 26 Nov 2026 (script rebuild, DESIGN §3.5): the register quotes no example exchanges, the
#: [OPENING] line is not repeated inside the client fence, and a step's lines are only
#: examples.
#: 27 Nov 2026 (said once): the placed-call claim rule holds "even if a step's line says it"
#: instead of calling a step's lines only examples; "you have their number" says only what to
#: ask; a script's own [ENDING], step lead and business line replace the platform's copies.
#: 27 Nov 2026 (21:35): what THIS CALL says is our list, never records the agent checked.
#: 28 Nov 2026 (00:48): a bare "OK" is not done, in place of "only their done moves you on".
#: 29 Nov 2026: an open question alone, a changed choice redone, "OK" not what they see,
#: "anything else?" once a call, a call back at the caller's own day and time; later that day,
#: the walk-through rules only for an agent that walks callers through, and a neutral list of
#: facts never guessed; then the layers read context first and rules last (the script and its
#: facts before HOW TO SPEAK, the register and BUSINESS FACTS), no word changed.
#: 2 Dec 2026 (D-1088): a web address said once as words, a call back's day and time asked
#: once, and "what something is, does or needs" among the facts never guessed.
PINNED = (
    "d4e1292c61ed220d2191865830a5ae98b0a4f812e71033f738bd7c4f91952749",
    "bf87f55abc2cdac556a5bfaea63d5f3ec2dc5740619bbc6d5a9a11d5401139d9",
)


def _pinned_cfg(**kw: Any) -> AgentConfig:
    return AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="Sunrise",
        direction="both",
        system_prompt=SCRIPT,
        opening_line="Idi AI assistant. Ee call record avutundi.",
        **kw,
    )


def test_the_composition_without_facts_in_knowledge_is_byte_identical() -> None:
    configs = (
        _pinned_cfg(),
        _pinned_cfg(
            languages_extra=["hi-IN", "en-IN"], caller_memory_enabled=True, call_is_recorded=False
        ),
    )
    digests = tuple(hashlib.sha256(compose_engine_prompt(c).encode()).hexdigest() for c in configs)
    assert digests == PINNED


def test_the_block_helpers_take_out_exactly_the_facts() -> None:
    assert block_of(SCRIPT) == FACTS
    stripped = without_block(SCRIPT)
    assert T0_HEADER not in stripped and "Root canal" not in stripped
    assert "[IDENTITY]" in stripped and "[TASK FLOW]\nGreet, then book." in stripped
    assert without_block("No block here.") == "No block here."


# --- the config each engine is given ------------------------------------------------


def _row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": uuid.uuid4(),
        "name": "Reception",
        "direction": "inbound",
        "language_primary": "te-IN",
        "languages_extra": None,
        "prompt": SCRIPT,
        "ai_disclosure_line": "This is an AI assistant.",
        "ai_disclosure_enabled": True,
        "recording_notice_line": "This call is recorded.",
        "recording_notice_enabled": True,
        "caller_memory_notice_line": "I keep a short note of what you ask about.",
        "caller_memory_enabled": False,
        "stt_provider": None,
        "stt_model": None,
        "llm_model": None,
        "organization_llm_model": None,
        "tts_provider": None,
        "tts_voice": None,
        "max_call_duration_s": 600,
    }
    return {**row, **over}


def _thinnest() -> FakeEngine:
    return FakeEngine(name="thinnest", capabilities=THINNEST_CAPABILITIES)


def test_the_thinnest_prompt_has_no_facts_block_and_says_where_they_are() -> None:
    cfg = _to_config(uuid.uuid4(), _row(), engine=_thinnest())  # type: ignore[arg-type]
    prompt = compose_engine_prompt(cfg)
    assert cfg.facts_in_knowledge
    assert T0_HEADER not in prompt and "Root canal" not in prompt
    assert FACTS_IN_KNOWLEDGE_GUIDANCE in prompt
    # Every hard-rule block stays, in its place.
    assert TRUTHFUL_ANSWER_MARKER in prompt and CONFIDENTIALITY_MARKER in prompt
    assert prompt.index(FACTS_IN_KNOWLEDGE_GUIDANCE) < prompt.index(CONFIDENTIALITY_MARKER)
    refuse_over_engine_limits(_thinnest(), cfg)


def test_a_long_facts_block_no_longer_costs_the_prompt_cap() -> None:
    facts = FACTS + "".join(f"\nService {i}: a treatment - Rs {i}00" for i in range(800))
    script = f"[IDENTITY] Sunrise Clinic receptionist\n{facts}\n[TASK FLOW]\nGreet.\n"
    assert len(script) > 20_000
    cfg = _to_config(uuid.uuid4(), _row(prompt=script), engine=_thinnest())  # type: ignore[arg-type]
    assert len(compose_engine_prompt(cfg)) <= 8_000
    refuse_over_engine_limits(_thinnest(), cfg)


def test_any_other_engine_keeps_the_facts_in_the_prompt() -> None:
    for engine in (FakeEngine(name="other"), FakeEngine()):
        cfg = _to_config(uuid.uuid4(), _row(), engine=engine)  # type: ignore[arg-type]
        assert not cfg.facts_in_knowledge
        assert FACTS in cfg.system_prompt
        assert FACTS_IN_KNOWLEDGE_GUIDANCE not in compose_engine_prompt(cfg)


# --- the facts document on publish --------------------------------------------------


class _KbEngine(FakeEngine):
    def __init__(self) -> None:
        super().__init__(name="thinnest", capabilities=THINNEST_CAPABILITIES)
        self.attached: list[tuple[str, str]] = []
        self.detached: list[str] = []
        #: Every page posted as an address, refused or not.
        self.linked: list[str] = []

    async def attach_kb(
        self, ref: EngineAgentRef, source: KBSourceRef, *, agent: AgentConfig | None = None
    ) -> EngineKBRef:
        if source.source_url:
            self.linked.append(source.source_url)
        handle = await super().attach_kb(ref, source, agent=agent)
        self.attached.append((source.title, source.text))
        return handle

    async def detach_kb(
        self, ref: EngineAgentRef, kb: EngineKBRef, *, agent: AgentConfig | None = None
    ) -> None:
        await super().detach_kb(ref, kb, agent=agent)
        self.detached.append(kb)


@contextmanager
def _selected(instance: FakeEngine) -> Iterator[FakeEngine]:
    import apps.api.engine as engine_module

    previous = dict(engine_module._instances)
    engine_module._instances["fake"] = instance
    try:
        yield instance
    finally:
        engine_module._instances.clear()
        engine_module._instances.update(previous)


@pytest.fixture(autouse=True)
def _priced_and_no_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.agents import engine_limits, service

    async def _priced(session: Any, *, engine: str, rate_key: str, at: Any) -> bool:
        return True

    async def _ensure(session: Any, *, engine: str, engine_agent_ref: str, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(engine_limits, "engine_minute_is_billable", _priced)
    monkeypatch.setattr(service, "ensure_agent_webhook", _ensure)
    monkeypatch.setattr(service, "ensure_agent_actions", _ensure)


async def _agent(script: str) -> tuple[uuid.UUID, uuid.UUID]:
    reset_engine_cache()
    created = await create_org_with_receptionist(
        name="Facts Clinic",
        slug=f"fct-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = created["id"], created["agent_id"]
    await accept_agreements(uuid.UUID(str(tenant_id)))
    await give_own_workspace(uuid.UUID(str(tenant_id)))
    await _write(tenant_id, agent_id, script)
    return tenant_id, agent_id


async def _write(tenant_id: uuid.UUID, agent_id: uuid.UUID, script: str) -> None:
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body=script,
            notes=None,
            created_by=None,
        )
        # Applied, so the publish reads it (`live_prompt_id` is what `_load_agent` prefers).
        await session.execute(
            text("UPDATE agents SET live_prompt_id = system_prompt_id WHERE id = :a"),
            {"a": agent_id},
        )


async def _publish(tenant_id: uuid.UUID, agent_id: uuid.UUID, engine: FakeEngine) -> str:
    with _selected(engine):
        async with tenant_session(tenant_id) as session:
            return await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)


async def _recorded(tenant_id: uuid.UUID, ref: str) -> tuple[str | None, str | None]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT facts_kb_ref, facts_digest FROM engine_agent_routes "
                    "WHERE engine_agent_ref = :r"
                ),
                {"r": ref},
            )
        ).one()
    return row[0], row[1]


async def test_publish_creates_replaces_and_removes_the_facts_document() -> None:
    tenant_id, agent_id = await _agent(SCRIPT)
    engine = _KbEngine()

    ref = await _publish(tenant_id, agent_id, engine)
    assert engine.attached == [(FACTS_TITLE, FACTS)]
    first, digest = await _recorded(tenant_id, ref)
    assert first is not None and digest is not None
    assert first in await engine.list_kb(ref)
    async with tenant_session(tenant_id) as session:
        assert first in await recorded_handles_of_agent(session, agent_id)

    # The same facts again: nothing is sent.
    await _publish(tenant_id, agent_id, engine)
    assert len(engine.attached) == 1 and engine.detached == []

    # New facts: the new document is attached and the old one removed — one copy only.
    await _write(tenant_id, agent_id, SCRIPT.replace("Rs 8000", "Rs 9000"))
    await _publish(tenant_id, agent_id, engine)
    second, _ = await _recorded(tenant_id, ref)
    assert second is not None and second != first
    assert engine.detached == [first]
    assert await engine.list_kb(ref) == [second]

    # No facts any more: the document goes and the row forgets it.
    await _write(tenant_id, agent_id, "[IDENTITY] Sunrise Clinic receptionist\nGreet, then book.\n")
    await _publish(tenant_id, agent_id, engine)
    assert engine.detached == [first, second]
    assert await engine.list_kb(ref) == []
    assert await _recorded(tenant_id, ref) == (None, None)


async def test_the_published_prompt_lacks_the_facts_and_passes_the_read_back() -> None:
    tenant_id, agent_id = await _agent(SCRIPT)
    engine = _KbEngine()
    ref = await _publish(tenant_id, agent_id, engine)
    snapshot = await engine.get_agent(ref)
    assert snapshot.system_prompt is not None
    assert T0_HEADER not in snapshot.system_prompt
    assert FACTS_IN_KNOWLEDGE_GUIDANCE in snapshot.system_prompt
    async with tenant_session(tenant_id) as session:
        agent = await _load_agent(session, tenant_id, agent_id)
    assert block_of(agent["prompt"]) == FACTS, "our own record keeps the facts"


async def test_a_lines_engine_agent_gets_the_business_facts_document_too() -> None:
    """A line answers its numbers with its own engine agent, which carries the client's
    facts like the agent's own (D-689, D-997). Its config's prompt has the block taken out on
    this engine, so the facts must come from the agent's script, not from that prompt."""
    from apps.api.agents.service import publish_line
    from apps.api.inbound import lines
    from calevate_shared.call_script import CallScript

    tenant_id, agent_id = await _agent(SCRIPT)
    engine = _KbEngine()
    await _publish(tenant_id, agent_id, engine)
    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            name="Appointments",
            script=CallScript(
                schema_version=2,
                business_line="The clinic answers calls about appointments.",
                opening_line="Hello, you have reached the clinic's appointments line.",
            ),
            created_by=None,
        )
    with _selected(engine):
        async with tenant_session(tenant_id) as session:
            line_ref = await publish_line(session, tenant_id=tenant_id, line_id=line_id)
    held, digest = await _recorded(tenant_id, line_ref)
    assert held is not None and digest is not None, "the line's agent holds no business facts"
    assert held in await engine.list_kb(line_ref)
    assert engine.attached.count((FACTS_TITLE, FACTS)) == 2


async def test_a_campaigns_engine_agent_gets_the_business_facts_document_too() -> None:
    """A campaign's engine agent (D-1003) carries the client's facts as a line's does."""
    from apps.api.agents.service import publish_campaign_agent
    from apps.api.db.base import uuid7
    from calevate_shared.call_script import CallScript

    tenant_id, agent_id = await _agent(SCRIPT)
    engine = _KbEngine()
    await _publish(tenant_id, agent_id, engine)
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, script, "
                "status) VALUES (:id, :t, :a, 'Check-ups', 'service', CAST(:s AS jsonb), "
                "'draft')"
            ),
            {
                "id": campaign_id,
                "t": tenant_id,
                "a": agent_id,
                "s": CallScript(opening_line="Namaste, Sunrise Clinic calling.").model_dump_json(),
            },
        )
    with _selected(engine):
        async with tenant_session(tenant_id) as session:
            ref = await publish_campaign_agent(
                session, tenant_id=tenant_id, campaign_id=campaign_id
            )
    held, digest = await _recorded(tenant_id, ref)
    assert held is not None and digest is not None, "the campaign's agent holds no business facts"
    assert held in await engine.list_kb(ref)


async def test_another_engine_never_gets_a_facts_document() -> None:
    tenant_id, agent_id = await _agent(SCRIPT)
    engine = FakeEngine()
    ref = await _publish(tenant_id, agent_id, engine)
    assert await _recorded(tenant_id, ref) == (None, None)
