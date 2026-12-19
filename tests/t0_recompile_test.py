"""T0 regeneration on knowledge change (TRD §6, FLOWS §7) — the behaviour, not the fact.

`kb_tiers_test` asserts the one sentence that used to be doc-only: publishing knowledge
mints a prompt version carrying the newly approved facts. That is the headline, and it
is the least of what has to be true. This file pins the four properties that decide
whether the recompile is safe to leave running unattended on a client's live agent:

1. **It adds knowledge without losing intake.** The block has two halves with two
   owners (`agents/t0.py`), and a recompile that rebuilt the whole thing would drop the
   client's opening hours the first time they pasted an FAQ.
2. **Escalation phone numbers stay out.** `tests/business_profile_test.py` asserts that the profile
   never compiles a staff mobile into a prompt the agent can read aloud. A second writer
   of the same block is exactly how that assertion becomes true-but-irrelevant, so it is
   re-asserted here from the other path — end to end, at the engine's copy.
3. **It never promotes an agent.** `publish_agent` writes `status = 'live'`, and FLOWS
   §1 step 7 makes going live a human gate (test call + regression mini-suite). A client
   publishing knowledge onto a PAUSED agent must not be how it comes back.
4. **It is versioning, not editing.** FLOWS §7's rollback republishes an earlier version
   and depends on the earlier rows still saying what they said. Every recompile is an
   INSERT; nothing rewrites history, and an unchanged block writes nothing at all.

Concurrency: every case creates its own run-unique tenant. Nothing counts global rows.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.agents import t0
from apps.api.agents.lifecycle import create_agent, first_body_from_facts
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine
from apps.api.kb import service as kb_service
from apps.api.teach.pinned import add_pinned, recompile_agent
from apps.api.tenancy.profile_service import ProfilePatch, save_profile
from apps.workers.hot_facts import recompute_hot_facts
from sqlalchemy import text
from tests.business_profile_test import PROFILE
from tests.kb_workflow_test import _tenant_with_published_agent
from whyb_shared.call_script import KNOWN_FACTS_HEADER, KNOWN_FACTS_LEAD, splice_known_facts

ESCALATION_NUMBER = "+919000000123"


async def _publish_knowledge(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, name: str, body: str
) -> uuid.UUID:
    async with tenant_session(tenant_id) as session:
        submitted = await kb_service.submit_source(
            session, tenant_id=tenant_id, name=name, body=body
        )
        await kb_service.approve_source(session, source_id=submitted["id"], approved_by=None)
        await kb_service.publish_source(
            session, tenant_id=tenant_id, source_id=uuid.UUID(str(submitted["id"]))
        )
    return uuid.UUID(str(submitted["id"]))


async def _versions(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> list[dict[str, Any]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT pv.version, pv.body, coalesce(pv.compiled_t0_context, ''), pv.notes, "
                    "(pv.id = a.system_prompt_id) FROM prompt_versions pv "
                    "JOIN agents a ON a.id = pv.agent_id WHERE pv.agent_id = :aid "
                    "ORDER BY pv.version"
                ),
                {"aid": agent_id},
            )
        ).all()
    return [
        {"version": int(r[0]), "body": r[1], "compiled": r[2], "notes": r[3], "active": bool(r[4])}
        for r in rows
    ]


async def _engine_prompt(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str | None:
    async with tenant_session(tenant_id) as session:
        ref = (
            await session.execute(
                text("SELECT engine_agent_ref FROM agents WHERE id = :aid"), {"aid": agent_id}
            )
        ).scalar()
    agents = get_engine()._agents  # type: ignore[attr-defined]
    config = agents.get(str(ref))
    return None if config is None else str(config.system_prompt)


async def _known(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    """What the agent knows by heart of the published knowledge, as its engine was sent it."""
    prompt = await _engine_prompt(tenant_id, agent_id) or ""
    return prompt.partition(KNOWN_FACTS_HEADER)[2].partition("\n[")[0]


async def _pinned_after(tenant_id: uuid.UUID, answer: str) -> None:
    """A pinned fact whose own recompile has been and gone."""
    async with tenant_session(tenant_id) as session:
        await add_pinned(
            session,
            tenant_id=tenant_id,
            question="Do you deliver?",
            answer=answer,
            origin="quick_fact",
            created_by=None,
        )


async def test_an_agent_made_after_facts_were_pinned_starts_with_them() -> None:
    """Pinned facts reach an agent when they change, so an agent made later was never given
    them, and neither was any line or campaign of its, which take theirs from it."""
    tenant_id, _agent_id = await _tenant_with_published_agent()
    await _pinned_after(tenant_id, "Yes, within five kilometres.")
    async with tenant_session(tenant_id) as session:
        made = await create_agent(
            session,
            tenant_id=tenant_id,
            name="Priya",
            direction="inbound",
            language_primary="te-IN",
        )
        await first_body_from_facts(session, tenant_id=tenant_id, agent_id=made, created_by=None)
    versions = await _versions(tenant_id, made)
    assert len(versions) == 1
    assert "Yes, within five kilometres." in versions[0]["body"]


async def test_an_agent_with_nothing_to_say_is_given_nothing_until_a_fact_is_pinned() -> None:
    tenant_id, _agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        made = await create_agent(
            session,
            tenant_id=tenant_id,
            name="Priya",
            direction="inbound",
            language_primary="te-IN",
        )
        assert await recompile_agent(session, tenant_id=tenant_id, agent_id=made) is None
    await _pinned_after(tenant_id, "Yes, within five kilometres.")
    async with tenant_session(tenant_id) as session:
        assert await recompile_agent(session, tenant_id=tenant_id, agent_id=made) == 1
    assert "Yes, within five kilometres." in (await _versions(tenant_id, made))[0]["body"]


async def test_the_sweep_gives_an_agent_the_pinned_facts_it_never_got_and_then_rests() -> None:
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _pinned_after(tenant_id, "Yes, within five kilometres.")
    for minted in (True, False):
        async with tenant_session(tenant_id) as session:
            assert (
                await kb_service.catch_up_agent(session, tenant_id=tenant_id, agent_id=agent_id)
                is minted
            )
    assert "Yes, within five kilometres." in str(await _engine_prompt(tenant_id, agent_id))


async def _record_intake(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> None:
    """The client saves their business profile (D-695); every agent recompiles."""
    del agent_id  # the profile is the business's, not one agent's
    async with tenant_session(tenant_id) as session:
        await save_profile(
            session, tenant_id=tenant_id, patch=ProfilePatch.model_validate(PROFILE), user_id=None
        )


# --- 1. the two halves ----------------------------------------------------------------


async def test_publishing_knowledge_keeps_the_facts_the_intake_step_compiled() -> None:
    """The business's hours, address and prices, and its published knowledge, are two sections
    with an owner each: a publish of one leaves the other as it was."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _record_intake(tenant_id, agent_id)

    await _publish_knowledge(
        tenant_id, agent_id, "Fees", "A consultation costs 500 rupees, payable at reception."
    )

    latest = (await _versions(tenant_id, agent_id))[-1]
    assert latest["compiled"].startswith(t0.T0_HEADER)
    assert "Root canal" in latest["compiled"] and "12 MG Road" in latest["compiled"]
    assert "500 rupees" not in latest["compiled"]
    assert "500 rupees" in await _known(tenant_id, agent_id)
    assert latest["compiled"] in str(await _engine_prompt(tenant_id, agent_id))


async def test_a_block_that_still_holds_published_knowledge_loses_it() -> None:
    """A prompt compiled before D-1142 carries a knowledge half the known facts now hold."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _record_intake(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE prompt_versions SET body = replace(body, :h, :h || :old), "
                "compiled_t0_context = compiled_t0_context || :old WHERE id = "
                "(SELECT system_prompt_id FROM agents WHERE id = :a)"
            ),
            {
                "h": "Booking",
                "old": f"\n{t0.T0_KNOWLEDGE_MARKER}\n- Old: 111 rupees.",
                "a": agent_id,
            },
        )
        await session.execute(
            text(
                "UPDATE prompt_versions SET body = split_part(body, '[T0 FACTS]', 1) || "
                "compiled_t0_context || E'\\n' WHERE id = "
                "(SELECT system_prompt_id FROM agents WHERE id = :a)"
            ),
            {"a": agent_id},
        )
        assert await kb_service.catch_up_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    latest = (await _versions(tenant_id, agent_id))[-1]
    assert "Root canal" in latest["body"]
    assert "111 rupees" not in latest["body"] and t0.T0_KNOWLEDGE_MARKER not in latest["body"]


async def test_a_second_knowledge_publish_does_not_duplicate_the_first() -> None:
    """Regenerating means REPLACING the section: one that appended would leave the agent
    holding two price lists and quoting either."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_knowledge(tenant_id, agent_id, "Parking", "Parking is free for patients.")
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")

    prompt = str(await _engine_prompt(tenant_id, agent_id))
    assert prompt.count(t0.T0_HEADER) == 1 and prompt.count(KNOWN_FACTS_HEADER) == 1
    assert prompt.count("Parking is free") == 1 and prompt.count("500 rupees") == 1


async def test_superseding_a_source_replaces_its_facts_rather_than_stacking_them() -> None:
    """The client approved v2. An agent that can still say the v1 price out of its T0
    block is the divergence the approval gate exists to prevent — the same argument
    `publish_source` makes about the engine's copy, applied to the prompt's copy."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 800 rupees.")

    prompt = str(await _engine_prompt(tenant_id, agent_id))
    assert "800 rupees" in prompt
    assert "500 rupees" not in prompt, "the superseded price is still in the prompt"


# --- 2. escalation numbers stay out ---------------------------------------------------


async def test_a_knowledge_publish_never_lets_an_escalation_number_into_the_prompt() -> None:
    """`tests/intake_test.py` asserts this of the wizard's path. Asserted here of the
    OTHER writer of the same block, because a second writer is precisely how a rule
    that is enforced in one compiler becomes untrue of the artifact.

    A staff mobile compiled into a system prompt is a number the agent can read out to
    whoever asks for it. It used to live in `agents.escalation_config`; D-533 moved the
    same ordered list to `agent_handoff_members`, where it is now DIALLED rather than
    merely stored, and this guard is re-aimed at that table. The move is exactly the
    moment a leak is most likely, and the premise assertion below is what keeps the
    guard from going vacuous a second time: it fails loudly if the intake stops storing
    a number at all, instead of passing because there is nothing to leak.

    Checked at the engine's copy, which is the only place that decides what the agent
    can say. The number reaching the engine as a TRANSFER DESTINATION is intended and is
    not what this asserts — `handoff_applied`'s read-back owns that; what must never
    happen is the number landing in prose the model can read aloud.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _record_intake(tenant_id, agent_id)
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")

    async with tenant_session(tenant_id) as session:
        roster = (
            (
                await session.execute(
                    text("SELECT phone_e164 FROM business_contacts ORDER BY position"),
                )
            )
            .scalars()
            .all()
        )
    assert list(roster)[:1] == [ESCALATION_NUMBER], (
        "premise: the profile stored an escalation number on the business roster"
    )

    for version in await _versions(tenant_id, agent_id):
        assert ESCALATION_NUMBER not in version["compiled"], f"v{version['version']} block"
        assert ESCALATION_NUMBER not in version["body"], f"v{version['version']} body"
    published = await _engine_prompt(tenant_id, agent_id)
    assert published is not None and ESCALATION_NUMBER not in published


# --- 3. it never promotes an agent ----------------------------------------------------


async def test_publishing_knowledge_does_not_promote_a_paused_agent() -> None:
    """`publish_agent` used to write `status = 'live'` on every republish. FLOWS §1 step 7
    makes going live a human gate — a test call plus the regression mini-suite — and a
    client pasting an FAQ is not that gate, so a paused agent stays paused.

    It is still republished, as it stands (D-876): a paused agent with an engine agent is
    "Ready, not taking calls" (D-838), and its Try it chat and trial test calls answer from
    what the engine holds, so the new facts must reach it.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'paused' WHERE id = :aid"), {"aid": agent_id}
        )

    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")

    async with tenant_session(tenant_id) as session:
        status = (
            await session.execute(
                text("SELECT status FROM agents WHERE id = :aid"), {"aid": agent_id}
            )
        ).scalar()
    assert status == "paused", "a knowledge publish promoted a paused agent to live"
    assert "500 rupees" in (await _engine_prompt(tenant_id, agent_id) or ""), (
        "the ready agent's engine kept the old facts"
    )


async def test_a_live_agent_answers_from_the_newly_approved_facts() -> None:
    """The counterpart, asserted where it matters: the ENGINE's copy of the prompt.

    Not "a row was written". The whole point of T0 is that the agent can answer without
    retrieving, and that is only true once the compiled block has reached the engine.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_knowledge(
        tenant_id, agent_id, "Fees", "A consultation costs 500 rupees, payable at reception."
    )

    published = await _engine_prompt(tenant_id, agent_id)
    assert published is not None, "the live agent was never pushed to the engine"
    assert "500 rupees" in published


# --- 4. versioning, not editing -------------------------------------------------------


async def test_a_recompile_is_a_new_version_and_never_rewrites_an_old_one() -> None:
    """FLOWS §7's rollback republishes an earlier version, which only works while the
    earlier rows still say what they said. Immutability is asserted by comparing every
    prior row across a second change, not by trusting the INSERT."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    before = await _versions(tenant_id, agent_id)
    await _record_intake(tenant_id, agent_id)
    after = await _versions(tenant_id, agent_id)

    assert len(after) == len(before) + 1
    assert after[: len(before)] == [{**v, "active": False} for v in before], (
        "an existing prompt version was rewritten by the recompile"
    )
    assert after[-1]["active"] and after[-1]["notes"]


async def test_a_knowledge_publish_adds_no_script_version() -> None:
    """The knowledge is not part of the script, so a client adding ten facts does not bury
    their own edits under ten versions."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")
    before = await _versions(tenant_id, agent_id)
    await _publish_knowledge(tenant_id, agent_id, "Parking", "Parking is free for patients.")
    assert await _versions(tenant_id, agent_id) == before
    assert "Parking is free" in await _known(tenant_id, agent_id)


async def test_republishing_the_same_knowledge_mints_nothing() -> None:
    """Idempotence, for the same reason the intake step has it: a double-clicked Publish
    button, a retry after a timeout and FLOWS §7's rollback onto the version already
    live must not each mint a version and re-push a live agent. The compiled block is
    deterministic, so "changed nothing" is decidable rather than guessed."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    source_id = await _publish_knowledge(
        tenant_id, agent_id, "Fees", "A consultation costs 500 rupees."
    )
    before = await _versions(tenant_id, agent_id)

    async with tenant_session(tenant_id) as session:
        await kb_service.publish_source(session, tenant_id=tenant_id, source_id=source_id)

    assert await _versions(tenant_id, agent_id) == before, (
        "re-publishing an unchanged source minted a prompt version"
    )


async def test_a_rollback_to_the_earlier_knowledge_puts_the_earlier_facts_back() -> None:
    """FLOWS §7's rollback is republishing the archived row, and T0 has to follow it —
    a rollback that restored the engine's KB while leaving the superseded price in the
    prompt would leave the agent quoting the version the client just withdrew."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    v1 = await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 800 rupees.")

    async with tenant_session(tenant_id) as session:
        await kb_service.publish_source(session, tenant_id=tenant_id, source_id=v1)

    known = await _known(tenant_id, agent_id)
    assert "500 rupees" in known and "800 rupees" not in known


# --- the budget (PROMPT-GUIDE §2) -----------------------------------------------------


async def test_knowledge_that_does_not_fit_stays_searchable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PROMPT-GUIDE §2: facts past the budget move to the search, whole. Half a source in the
    prompt is an agent reading out half a price, and a source too long must not take the ones
    that fit down with it."""
    monkeypatch.setattr(get_settings(), "hot_facts_max_chars", 400)
    tenant_id, agent_id = await _tenant_with_published_agent()
    long_body = "Our returns policy is explained at length. " * 80

    await _publish_knowledge(tenant_id, agent_id, "Policy", long_body)
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")
    # The ranked choice is the worker's, queued by the publish.
    await recompute_hot_facts({}, {"tenant_id": str(tenant_id)})

    known = await _known(tenant_id, agent_id)
    assert "500 rupees" in known, "a source that fits was dropped with the one that did not"
    assert "returns policy" not in known
    async with tenant_session(tenant_id) as session:
        queued = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages WHERE job = 'recompute_hot_facts' "
                    "AND payload->>'tenant_id' = :t"
                ),
                {"t": str(tenant_id)},
            )
        ).scalar()
        searchable = (
            await session.execute(
                text("SELECT count(DISTINCT source_id) FROM kb_chunks WHERE is_active")
            )
        ).scalar()
    assert queued and searchable == 2


# --- hard rule 6 ----------------------------------------------------------------------


async def test_the_recompile_logs_ids_and_counts_only(caplog: pytest.LogCaptureFixture) -> None:
    """The recompile handles the one text a client types deliberately — their own staff
    names, prices and phone numbers — and it runs on every publish, so it is the newest
    exit for that text. `kb_publish_atomicity_test` makes this check of the KB logger;
    this makes it of the compiler's own."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    secret = "Dr Rao on 9876543210 handles the emergency line after 8pm."

    with caplog.at_level("DEBUG", logger="apps.api.agents.t0"):
        await _publish_knowledge(tenant_id, agent_id, "Escalation", secret)

    records = [r for r in caplog.records if r.name == "apps.api.agents.t0"]
    assert records, "premise: the recompile logs something"
    for record in records:
        rendered = record.getMessage() + repr(record.__dict__)
        assert "9876543210" not in rendered
        assert "Dr Rao" not in rendered
        assert "emergency line" not in rendered


# --- the block format has exactly ONE implementation ---------------------------------


def test_a_clients_own_words_can_never_end_the_section() -> None:
    """Every splicer ends a section at the next line starting with `[`, so a fact that began
    with one would strand every fact after it in the prompt body."""
    body = splice_known_facts(
        "[IDENTITY]\nAsha.\n[T0 FACTS]\nHours: mon 09:30-18:00",
        ["[URGENT] Fees: 500 rupees.\n[T0 FACTS]\nPayable at reception.", "Parking is free."],
    )
    assert [line for line in body.splitlines() if line.startswith("[")] == [
        "[IDENTITY]",
        KNOWN_FACTS_LEAD,
        "[T0 FACTS]",
    ]
    assert t0.intake_half(t0.compile_block(["Hours: mon 09:30-18:00"])) == [
        "Hours: mon 09:30-18:00"
    ]


# --- the other writer of the block ----------------------------------------------------
#
# Two modules write [T0 FACTS] and each owns one half, so the interesting cases are the
# ones where they meet. This was a strict xfail: the intake step compiled from the answer
# sheet ALONE, so a submit after a knowledge publish silently dropped every fact a client
# had already approved, until the next publish happened to put them back.


async def test_an_intake_submit_keeps_the_published_knowledge() -> None:
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")

    await _record_intake(tenant_id, agent_id)

    prompt = str(await _engine_prompt(tenant_id, agent_id))
    assert "Root canal" in prompt and "500 rupees" in prompt


async def test_an_intake_submit_with_no_published_knowledge_writes_no_heading() -> None:
    """An empty section spends prompt budget telling the model it exists."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _record_intake(tenant_id, agent_id)
    prompt = str(await _engine_prompt(tenant_id, agent_id))
    assert "Root canal" in prompt and KNOWN_FACTS_HEADER not in prompt


async def test_a_second_identical_submit_still_mints_nothing() -> None:
    """Composing through the compiler must not cost idempotence. `record_intake` returns
    early only when the block it would write is byte-identical to the live one — if the
    knowledge half were ordered or formatted differently on each pass, every save would
    mint a prompt version and re-publish a live agent for no change at all."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    await _publish_knowledge(tenant_id, agent_id, "Fees", "A consultation costs 500 rupees.")
    await _record_intake(tenant_id, agent_id)
    before = await _versions(tenant_id, agent_id)

    await _record_intake(tenant_id, agent_id)

    assert await _versions(tenant_id, agent_id) == before
