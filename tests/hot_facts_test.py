"""Known facts (D-896, D-1142): the published knowledge an agent knows by heart. All of it when it
fits; otherwise chosen per agent by what its callers ask. Whole facts only, never cut."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.agents import hot_facts
from apps.api.agents.hot_facts import (
    ITEM_MAX_CHARS,
    Candidate,
    Evidence,
    block_chars,
    candidates_of,
    choose,
    rank,
    with_known_facts,
)
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.kb.service import LiveChunk
from sqlalchemy import text
from tests.lead_columns_test import _tenant
from whyb_shared.call_script import (
    KNOWN_FACTS_HEADER,
    KNOWN_FACTS_LEAD,
    QUICK_FACTS_LEAD,
    splice_known_facts,
)
from whyb_shared.engine import AgentConfig, compose_engine_prompt

NOW = datetime(2026, 10, 27, 6, 0, tzinfo=UTC)


def _cand(value: str) -> Candidate:
    return Candidate(key=hot_facts.key_of(value), text=value)


PRICE = "Dried red chilli costs 450 rupees a kilo."
DELIVERY = "We deliver anywhere in Guntur within two days."
HOURS = "Open every day from 9 in the morning to 8 at night."
ABOUT = "Raghava Organics was started in 2019 by a farming family."


# ------------------------------------------------------------------- the splice


def test_known_facts_go_after_the_quick_facts_and_before_a_per_call_section() -> None:
    body = "\n".join(
        [
            "[IDENTITY]",
            "You are Asha.",
            QUICK_FACTS_LEAD,
            "- Free delivery over 500 rupees.",
            "[ENDING]",
            "Thank {{lead_name}} and say goodbye.",
        ]
    )
    spliced = splice_known_facts(body, [PRICE, "  two\n lines  "])
    lines = spliced.splitlines()
    at = lines.index(KNOWN_FACTS_LEAD)
    assert lines.index(QUICK_FACTS_LEAD) < at < lines.index("[ENDING]")
    assert f"- {PRICE}" in lines and "- two lines" in lines
    # Spliced again with a different list, the old section is replaced, not stacked.
    again = splice_known_facts(spliced, [HOURS])
    assert again.count(KNOWN_FACTS_HEADER) == 1 and PRICE not in again and HOURS in again


def test_with_no_facts_the_body_is_left_byte_identical() -> None:
    body = "[IDENTITY]\nYou are Asha.\n"
    assert splice_known_facts(body, []) == body
    withdrawn = splice_known_facts(splice_known_facts(body, [PRICE]), [])
    assert KNOWN_FACTS_HEADER not in withdrawn and "You are Asha." in withdrawn


# ------------------------------------------------------------------- choosing


def _cfg(**more: object) -> AgentConfig:
    fields: dict[str, object] = {
        "tenant_id": "t",
        "agent_id": "a",
        "name": "Asha",
        "direction": "inbound",
        "language_primary": "te-IN",
        "system_prompt": "[IDENTITY]\nYou are Asha.",
        "opening_line": "Hello.",
        "knowledge_tool": "search_knowledge",
    }
    return AgentConfig.model_validate({**fields, **more})


def test_candidates_are_whole_deduplicated_items() -> None:
    chunk = LiveChunk(
        source="Facts you taught",
        content=f"{PRICE}\n\n{DELIVERY}\n\n{PRICE}\n\nThere are no short facts.",
        gloss=None,
        written_at=NOW,
    )
    out = candidates_of([chunk], excluded=["There are no short facts."])
    assert [c.text for c in out] == [PRICE, DELIVERY]


def test_everything_goes_in_when_it_fits_and_a_long_paragraph_with_it() -> None:
    long = "The warranty covers " + "parts and labour, " * 40
    candidates = [_cand(PRICE), _cand(long)]
    room = block_chars([PRICE, long])
    chosen = hot_facts.everything(candidates, budget_chars=room)
    assert chosen is not None and [c.text for c in chosen] == [PRICE, long]
    assert hot_facts.everything(candidates, budget_chars=room - 1) is None
    # Ranked, a paragraph that long is left to the search.
    assert len(long) > ITEM_MAX_CHARS
    assert [c.text for c in choose(rank(candidates, []), budget_chars=room)] == [PRICE]


def test_what_callers_ask_comes_first_and_what_nobody_asks_takes_the_room_left() -> None:
    candidates = [_cand(ABOUT), _cand(HOURS), _cand(PRICE), _cand(DELIVERY)]
    call = uuid.uuid4()
    evidence = [
        Evidence(words="how much is the chilli per kilo", weight=1.0, call_id=call),
        Evidence(words="what is the price of chilli", weight=1.0, call_id=uuid.uuid4()),
        Evidence(words="do you deliver to guntur", weight=0.5, call_id=uuid.uuid4()),
    ]
    ranked = rank(candidates, evidence)
    tight = choose(ranked, budget_chars=block_chars([PRICE, DELIVERY]))
    assert [c.text for c in tight] == [PRICE, DELIVERY]
    assert tight[0].asks == 2
    roomy = choose(ranked, budget_chars=10_000)
    assert [c.text for c in roomy][:2] == [PRICE, DELIVERY]
    assert {c.text for c in roomy} == {ABOUT, HOURS, PRICE, DELIVERY}


def test_an_item_that_does_not_fit_is_skipped_whole_and_a_smaller_one_still_goes_in() -> None:
    big = "Chilli powder, turmeric and coriander prices: " + "chilli " * 60
    candidates = [_cand(big), _cand(PRICE)]
    evidence = [Evidence(words="chilli chilli price", weight=1.0, call_id=uuid.uuid4())]
    budget = block_chars([PRICE])
    picked = choose(rank(candidates, evidence), budget_chars=budget)
    assert [c.text for c in picked] == [PRICE]
    assert all(c.text in (big, PRICE) for c in picked)


def test_a_fact_already_known_keeps_its_place_against_a_near_equal_one() -> None:
    a = _cand("Chilli costs 450 rupees a kilo.")
    b = _cand("Chilli costs 450 rupees per kilo.")
    evidence = [Evidence(words="chilli kilo", weight=1.0)]
    room = block_chars([b.text])  # the longer one: room for either, not both
    assert choose(rank([a, b], evidence, known=[b.key]), budget_chars=room)[0].key == b.key
    assert choose(rank([a, b], evidence, known=[a.key]), budget_chars=room)[0].key == a.key


def test_recent_demand_outweighs_old_demand() -> None:
    assert hot_facts.decay(NOW, now=NOW) == 1.0
    assert hot_facts.decay(NOW - timedelta(days=14), now=NOW) == pytest.approx(0.5)
    assert hot_facts.decay(NOW + timedelta(days=1), now=NOW) == 1.0


# ------------------------------------------------------------------- publish time


def test_known_facts_reach_the_prompt_ahead_of_everything_that_changes_per_call() -> None:
    body = "[IDENTITY]\nYou are Asha.\n[ENDING]\nThank {{lead_name}} and say goodbye."
    prompt = compose_engine_prompt(with_known_facts(_cfg(system_prompt=body), [PRICE, DELIVERY]))
    assert f"- {PRICE}" in prompt and KNOWN_FACTS_LEAD in prompt
    assert prompt.index(DELIVERY) < prompt.index("{{")


def test_the_console_ceiling_cuts_whole_facts_from_the_least_asked_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "hot_facts_max_chars", block_chars([PRICE, DELIVERY]))
    script = with_known_facts(_cfg(), [PRICE, DELIVERY, HOURS]).system_prompt or ""
    assert f"- {DELIVERY}" in script and HOURS not in script
    monkeypatch.setattr(get_settings(), "hot_facts_enabled", False)
    cfg = _cfg()
    assert with_known_facts(cfg, [PRICE]) is cfg


def test_an_agent_with_nothing_to_search_is_not_told_to_search() -> None:
    told = compose_engine_prompt(_cfg())
    bare = compose_engine_prompt(_cfg(knowledge_tool=None))
    assert "search_knowledge" in told and "after searching" in told
    assert "Search with" not in bare and "after searching" not in bare


# ------------------------------------------------------------------- the store


async def _agent_with_script(tenant_id: uuid.UUID, agent_id: uuid.UUID, body: str) -> None:
    async with tenant_session(tenant_id) as session:
        pv = uuid7()
        await session.execute(
            text(
                "INSERT INTO prompt_versions (id, tenant_id, agent_id, version, body, "
                "created_at, updated_at) VALUES (:id, :tid, :aid, 1, :body, now(), now())"
            ),
            {"id": pv, "tid": tenant_id, "aid": agent_id, "body": body},
        )
        await session.execute(
            text(
                "UPDATE agents SET system_prompt_id = :pv, live_prompt_id = :pv, "
                "status = 'draft' WHERE id = :aid"
            ),
            {"pv": pv, "aid": agent_id},
        )
        source = uuid7()
        await session.execute(
            text(
                "INSERT INTO kb_sources (id, tenant_id, kind, name, status, version, is_active, "
                "created_at, updated_at) VALUES (:i, :t, 'text', 'Facts you taught', "
                "'approved', 1, true, now(), now())"
            ),
            {"i": source, "t": tenant_id},
        )
        await session.execute(
            text(
                "INSERT INTO kb_documents (id, tenant_id, source_id, idx, content, created_at, "
                "updated_at) VALUES (:id, :tid, :sid, 0, :c, now(), now())"
            ),
            {"id": uuid7(), "tid": tenant_id, "sid": source, "c": f"{PRICE}\n\n{ABOUT}"},
        )
        call = uuid7()
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "started_at, created_at, updated_at) VALUES (:id, :tid, :aid, :e, 'inbound', "
                "'completed', now(), now(), now())"
            ),
            {"id": call, "tid": tenant_id, "aid": agent_id, "e": f"hf-{call.hex}"},
        )
        await session.execute(
            text(
                "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                "text_redacted, created_at, updated_at) VALUES (:id, :tid, :cid, 0, 'caller', "
                "'chilli price enta', 'chilli price enta', now(), now())"
            ),
            {"id": uuid7(), "tid": tenant_id, "cid": call},
        )


async def _refresh(t: object, **more: object) -> hot_facts.Refreshed:
    async with tenant_session(t.tenant_id) as session:  # type: ignore[attr-defined]
        return await hot_facts.refresh_agent(
            session,
            tenant_id=t.tenant_id,  # type: ignore[attr-defined]
            agent_id=t.agent_id,  # type: ignore[attr-defined]
            **more,  # type: ignore[arg-type]
        )


async def test_a_choice_is_stored_per_agent_and_a_second_run_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Room for one of the two, so they are ranked.
    monkeypatch.setattr(get_settings(), "hot_facts_max_chars", block_chars([PRICE]) + 5)
    t = await _tenant()
    await _agent_with_script(t.tenant_id, t.agent_id, "[IDENTITY]\nYou sell chilli.")
    first, second = await _refresh(t), await _refresh(t)
    async with tenant_session(t.tenant_id) as session:
        stored = await hot_facts.load(session, agent_id=t.agent_id)
        seen = await hot_facts.view(session, tenant_id=t.tenant_id, agent_id=t.agent_id)
    assert first.outcome == "changed" and second.outcome == "unchanged"
    assert stored is not None and [i.text for i in stored.items] == [PRICE]
    assert stored.items[0].asks == 1 and stored.calls_read == 1
    assert [i.text for i in seen.by_heart] == [PRICE]
    assert seen.looked_up == (ABOUT,) and seen.looked_up_total == 1

    # Another client sees none of it (hard rule 1).
    other = await _tenant()
    async with tenant_session(other.tenant_id) as session:
        rows = (await session.execute(text("SELECT count(*) FROM agent_hot_facts"))).scalar()
    assert rows == 0


async def test_a_new_agent_carries_everything_before_anybody_has_chosen() -> None:
    t = await _tenant()
    await _agent_with_script(t.tenant_id, t.agent_id, "[IDENTITY]\nYou sell chilli.")
    async with tenant_session(t.tenant_id) as session:
        carried = await hot_facts.carried_texts(session, tenant_id=t.tenant_id, agent_id=t.agent_id)
    assert carried == (PRICE, ABOUT)


async def test_a_change_somebody_waits_on_drops_what_is_gone_and_leaves_the_ranking_owed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t = await _tenant()
    await _agent_with_script(t.tenant_id, t.agent_id, "[IDENTITY]\nYou sell chilli.")
    await _refresh(t)
    monkeypatch.setattr(get_settings(), "hot_facts_max_chars", block_chars([PRICE]) + 5)
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text("UPDATE kb_documents SET content = :c"), {"c": f"{DELIVERY}\n\n{ABOUT}"}
        )
    refreshed = await _refresh(t, by_demand=False)
    assert refreshed.ranking_owed and refreshed.outcome == "changed"
    async with tenant_session(t.tenant_id) as session:
        carried = await hot_facts.carried_texts(session, tenant_id=t.tenant_id, agent_id=t.agent_id)
    assert PRICE not in carried


async def test_a_published_agent_is_republished_once_per_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.agents import t0

    published: list[uuid.UUID] = []

    async def _publish(_session: object, *, agent_id: uuid.UUID, **_: object) -> None:
        published.append(agent_id)

    monkeypatch.setattr(t0, "publish_agent", _publish)
    t = await _tenant()
    await _agent_with_script(t.tenant_id, t.agent_id, "[IDENTITY]\nYou sell chilli.")
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'live', engine_agent_ref = 'ref-hf' WHERE id = :a"),
            {"a": t.agent_id},
        )
    await _refresh(t)
    published.clear()
    assert (await _refresh(t)).outcome == "unchanged" and published == []
    async with tenant_session(t.tenant_id) as session:
        await session.execute(text("UPDATE kb_documents SET content = :c"), {"c": DELIVERY})
    assert (await _refresh(t)).outcome == "republished"
    assert published == [t.agent_id]


async def test_pip_and_the_training_tab_read_what_an_agent_knows_by_heart() -> None:
    import httpx
    from apps.api.copilot.console_reads import CONSOLE_READ_TOOLS, _agent_known_facts
    from apps.api.copilot.tools import ToolContext
    from apps.api.main import app

    tool = next(t for t in CONSOLE_READ_TOOLS if t.name == "agent_known_facts")
    assert tool.permission == "agents:read"
    t, stranger = await _tenant(), await _tenant()
    await _agent_with_script(t.tenant_id, t.agent_id, "[IDENTITY]\nYou sell chilli.")
    context = ToolContext(tenant_id=t.tenant_id, role="owner")
    async with tenant_session(t.tenant_id) as session:
        answer = await _agent_known_facts(session, context, {"agent_id": str(t.agent_id)})
        missing = await _agent_known_facts(session, context, {"agent_id": "nope"})
    assert "Knows 2 fact(s) by heart and looks up 0 other(s)" in answer
    assert PRICE in answer and "missing" in missing
    path = f"/v1/agents/{t.agent_id}/known-facts"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        body = (await client.get(path, headers=t.headers)).json()
        refused = await client.get(path, headers=stranger.headers)
    assert [f["text"] for f in body["by_heart"]] == [PRICE, ABOUT]
    assert body["computed_at"] is None and body["looked_up_total"] == 0
    assert refused.status_code == 404


def test_the_voice_stamp_records_what_the_config_carried() -> None:
    from apps.api.agents.voice_stamp import stamp_of
    from apps.api.engine import get_engine

    stamp = stamp_of(with_known_facts(_cfg(), [PRICE]), get_engine())
    assert stamp["known_facts"] is True and stamp["known_facts_chars"] > len(PRICE)
    assert stamp_of(_cfg(), get_engine())["known_facts"] is False
