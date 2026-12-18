"""D-1092: Pip's campaign read answers the owner's three questions from the campaign's own
data: why calls did not connect (how each unanswered call ended), what callers asked (only
questions detected on its calls), and who to follow up (its own calls, never a test call),
with stages under the business's own names."""

from __future__ import annotations

import json
import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import text
from tests.api_security_test import _make_tenant

from apps.api.copilot import service, tools
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session


async def _read(name: str, tenant_id: UUID, **args: Any) -> str:
    return await tools.run_read_tool(
        name,
        json.dumps(args),
        context=tools.ToolContext(tenant_id=tenant_id, role="owner"),
        registry=service._read_tool_registry("client"),
    )


async def _seed(tenant_id: UUID) -> UUID:
    """28 on the list, 3 tried; 6 calls: 1 answered, 2 no answer, 1 busy, 1 failed, 1 never
    placed. The answered person is at `hot`; the owner's own test call is a second `hot`
    lead with no campaign."""
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar()
        await session.execute(
            text("UPDATE organizations SET lead_stage_labels = CAST(:l AS jsonb) WHERE id = :t"),
            {"l": json.dumps({"hot": "App installed"}), "t": tenant_id},
        )
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
                "concurrency, created_at, updated_at) VALUES (:i, :t, :a, 'RytuKhata', "
                "'service', 'paused', 3, now(), now())"
            ),
            {"i": campaign_id, "t": tenant_id, "a": agent_id},
        )

        async def lead(name: str, phone: str, source: str) -> UUID:
            lead_id = uuid7()
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, "
                    "status, created_at, updated_at) VALUES (:i, :t, :a, :p, :n, :s, 'hot', "
                    "now(), now())"
                ),
                {"i": lead_id, "t": tenant_id, "a": agent_id, "p": phone, "n": name, "s": source},
            )
            return lead_id

        async def call(
            status: str,
            phone: str,
            *,
            lead_id: UUID | None = None,
            campaign: bool = True,
            reason: str | None = None,
            trial: bool = False,
        ) -> UUID:
            call_id = uuid7()
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, lead_id, engine_call_id, "
                    "direction, to_e164, status, not_placed_reason, campaign_id, trial_call, "
                    "started_at, created_at, updated_at) VALUES (:i, :t, :a, :l, :e, "
                    "'outbound', :p, :s, :r, :c, :tr, now(), now(), now())"
                ),
                {
                    "i": call_id,
                    "t": tenant_id,
                    "a": agent_id,
                    "l": lead_id,
                    "e": f"ci_{uuid.uuid4().hex[:12]}",
                    "p": phone,
                    "s": status,
                    "r": reason,
                    "c": campaign_id if campaign else None,
                    "tr": trial,
                },
            )
            return call_id

        suresh = await lead("Koneru Suresh", "+919876511101", "campaign")
        owner = await lead("Umesh", "+919876511199", "test_call")
        answered = await call("completed", "+919876511101", lead_id=suresh)
        await call("completed", "+919876511199", lead_id=owner, campaign=False, trial=True)
        missed_a = await call("no_answer", "+919876511102")
        await call("no_answer", "+919876511102")
        missed_b = await call("busy", "+919876511103")
        await call("failed", "+919876511103")
        await call("failed", "+919876511103", reason="lines_full")
        await session.execute(
            text(
                "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                "text_redacted, created_at, updated_at) VALUES (:i, :t, :c, 0, 'caller', "
                "'How do I add a farm?', 'How do I add a farm?', now(), now())"
            ),
            {"i": uuid7(), "t": tenant_id, "c": answered},
        )
        await session.execute(
            text(
                "INSERT INTO knowledge_gap_occurrences (id, tenant_id, agent_id, call_id, "
                "topic_key, topic_label, question_redacted, answer_redacted, signal, "
                "hit_count, created_at, updated_at) VALUES (:i, :t, :a, :c, 'farm', "
                "'Adding a farm', 'How do I add a farm?', 'not sure', 'dont_know', 1, "
                "now(), now())"
            ),
            {"i": uuid7(), "t": tenant_id, "a": agent_id, "c": answered},
        )
        contacts = [
            ("+919876511101", "connected", 1, answered),
            ("+919876511102", "pending", 2, missed_a),
            ("+919876511103", "failed", 3, missed_b),
        ] + [(f"+91987652{n:04d}", "pending", 0, None) for n in range(25)]
        for phone, status, attempts, last in contacts:
            await session.execute(
                text(
                    "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, "
                    "status, attempts, last_call_id, created_at, updated_at) VALUES (:i, :t, "
                    ":c, :p, :s, :n, :l, now(), now())"
                ),
                {
                    "i": uuid7(),
                    "t": tenant_id,
                    "c": campaign_id,
                    "p": phone,
                    "s": status,
                    "n": attempts,
                    "l": last,
                },
            )
    return campaign_id


async def test_the_campaign_read_answers_why_what_and_who() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    campaign_id = await _seed(tenant_id)
    result = await _read("campaign_detail", tenant_id, campaign_id=str(campaign_id))

    # The numbers agree with each other: 28 = 25 not called + 3 tried; 5 = 1 + 4.
    assert "On the list: 28 people. Not called yet 25; being called now 0; tried 3" in result
    assert "Spoke to the agent 1" in result and "No answer 1" in result
    assert "Calls placed: 5 in all" in result and "answered 1" in result
    assert "not answered 4: " in result
    # Why: each unanswered call by how it ended, in words.
    for words in ("No answer 2", "Busy 1", "Did not connect 1", "nobody was rung: 1 ("):
        assert words in result, words
    # What callers asked: only what was detected on the calls.
    assert "Adding a farm, on 1 call(s)" in result
    # Who: the campaign's own lead, by the business's stage name; never the test call.
    assert "Koneru Suresh · App installed" in result
    assert "Umesh" not in result
    for key in ("no_answer", "not_called", " hot ", "lines_full"):
        assert key not in result, key


async def test_a_campaign_with_no_detected_question_says_so() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    campaign_id = await _seed(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(text("DELETE FROM knowledge_gap_occurrences"))
    result = await _read("campaign_detail", tenant_id, campaign_id=str(campaign_id))
    assert "No unanswered caller question has been detected on these calls." in result


async def test_the_leads_read_names_stages_and_marks_the_owners_test_call() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    await _seed(tenant_id)
    result = await _read("leads_search", tenant_id, detail="full")
    assert "Umesh · App installed · from the owner's own test call" in result
    assert "App installed" in result
