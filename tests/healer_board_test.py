"""What the operator's healer screen says about each problem (`healer/board`): who, where, how
often, why it stopped and the one button; and what came of the healer's work.

SHARED DATABASE DISCIPLINE: every client, incident and ledger row is minted here and every
assertion reads its own ids.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents.call_mistakes import LESSONS
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.healer import board, incidents, ledger, wording
from apps.api.healer.board import Facts, LifeCycle
from apps.api.healer.incidents import Incident
from apps.api.healer.playbooks import CALL_MISTAKE_FIX, STATUS_POST
from sqlalchemy import text
from tests.healer_call_mistake_fix_2026_11_12_test import (
    KIND,
    _agent,
    _campaign,
    _fix,
    _incident,
    _line,
    _seen,
)
from tests.healer_flow_test import _admin, _client

NOW = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _healer_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "healer_enabled", True)
    monkeypatch.setattr(get_settings(), "healer_paused_playbooks", "")


def _problem(**over: Any) -> Incident:
    base = Incident(
        id=uuid.uuid4(),
        dedupe_key="line_protection:x",
        playbook="line_protection",
        trigger_code="agent_line_broken",
        scope="agent",
        tenant_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        state="escalated",
        attempts=2,
        next_attempt_at=None,
        component=None,
        public=False,
        public_title=None,
        last_outcome="escalated",
        opened_at=NOW,
        mitigated_at=None,
        escalated_at=NOW,
        resolved_at=None,
    )
    return replace(base, **over)


async def _set(incident_id: UUID, sets: str, **values: Any) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(f"UPDATE heal_incidents SET {sets} WHERE id = :id"), {"id": incident_id, **values}
        )


async def _handed_over(tenant_id: UUID, agent_id: UUID, ended: str) -> Incident:
    fix = await _fix(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agent_mistake_fixes SET state = 'needs_person', settled_at = now(), "
                "ended_because = :e, attempts = 2 WHERE id = :id"
            ),
            {"e": ended, "id": fix.id},
        )
    assert fix.incident_id is not None
    await _set(
        fix.incident_id,
        "state = 'escalated', escalated_at = now(), last_outcome = 'escalated'",
    )
    return await _incident(fix)


async def _facts(incident: Incident) -> Facts:
    async with untenanted_session() as session:
        return (await board.facts_of(session, [incident]))[incident.id]


# --- who, where, how often -------------------------------------------------------------------


async def test_a_handed_over_mistake_names_the_client_agent_line_calls_and_words() -> None:
    tenant_id, agent_id = await _agent("board-line")
    line_id = await _line(tenant_id, agent_id)
    await _seen(tenant_id, agent_id, line_id=line_id)
    await _seen(tenant_id, agent_id, line_id=line_id)
    incident = await _handed_over(tenant_id, agent_id, "attempts_spent")
    async with untenanted_session() as session:
        await ledger.record(
            session,
            playbook=CALL_MISTAKE_FIX,
            step="escalate",
            outcome="ok",
            incident_id=incident.id,
            detail="attempts_spent: 2 repair(s) left 3 line(s): "
            "stages.0.examples.en-IN.turns.0, stages.1.instruction, ending",
        )
    facts = await _facts(incident)
    assert facts.client is not None and facts.client.name == "Fix Homes"
    assert facts.agent_name and not facts.agent_gone
    assert facts.calls == 2 and facts.last_call_at is not None
    assert facts.place is not None
    assert (facts.place.kind, facts.place.id, facts.place.name) == (
        "inbound_line",
        line_id,
        "Front desk",
    )
    assert len(facts.place.script_lines) == 2 and facts.place.more_lines == 1
    assert facts.place.script_lines[0].startswith("Step 1: ")
    assert facts.place.script_lines[1] == "Step 2: Thank them and end the call."
    assert board.problem(incident, facts) == LESSONS[KIND].label
    assert "2 tries" in board.why(incident, facts, waits=None)
    action = board.main_action(incident, facts, waits=None)
    assert action is not None and (action.kind, action.label) == ("open_script", "Open the line")


async def test_a_mistake_on_a_campaign_and_one_on_an_archived_campaign() -> None:
    tenant_id, agent_id = await _agent("board-camp")
    campaign_id = await _campaign(tenant_id, agent_id)
    await _seen(tenant_id, agent_id, campaign_id=campaign_id)
    incident = await _handed_over(tenant_id, agent_id, "waited_too_long")
    facts = await _facts(incident)
    assert facts.place is not None and facts.place.kind == "campaign"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET archived_at = now() WHERE id = :c"), {"c": campaign_id}
        )
    facts = await _facts(incident)
    assert facts.place is not None and facts.place.archived
    action = board.main_action(incident, facts, waits=None)
    assert action is not None and action.kind == "close"


async def test_a_mistake_on_no_line_has_no_place_and_an_agent_removed_is_closed() -> None:
    tenant_id, agent_id = await _agent("board-none")
    await _seen(tenant_id, agent_id)
    incident = await _handed_over(tenant_id, agent_id, "no_job")
    facts = await _facts(incident)
    assert facts.place is None and facts.calls == 1
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :a"),
            {"a": agent_id},
        )
    facts = await _facts(incident)
    assert facts.agent_gone
    action = board.main_action(incident, facts, waits=None)
    assert action is not None and (action.kind, action.label) == ("close", "Close")


async def test_a_broken_line_counts_the_failed_and_cut_short_calls() -> None:
    tenant_id, agent_id = await _agent("board-broken")
    call_id = await _seen(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET status = 'failed' WHERE id = :c"), {"c": call_id}
        )
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key("line_protection", uuid.uuid4()),
            playbook="line_protection",
            trigger_code="agent_line_broken",
            scope="agent",
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
        incident = await incidents.read_incident(session, incident_id)
    assert incident is not None
    facts = await _facts(incident)
    assert facts.calls == 1 and facts.last_call_at is not None


@pytest.mark.rls
async def test_facts_are_read_in_the_clients_own_session() -> None:
    """An incident naming another client's agent reads nothing of that agent."""
    ours, _ = await _agent("board-ours")
    _, theirs = await _agent("board-theirs")
    facts = await _facts(_problem(tenant_id=ours, agent_id=theirs))
    assert facts.agent_name is None and facts.calls is None


# --- whose it is, why, and the button --------------------------------------------------------


def test_only_an_escalated_problem_is_the_persons() -> None:
    assert board.bucket(_problem(), "owner_draft") == "needs_person"
    assert board.bucket(_problem(state="mitigated"), "agent_not_live") == "waiting"
    assert board.bucket(_problem(state="open"), None) == "working"
    assert board.bucket(_problem(state="resolved", resolved_at=NOW), None) == "closed"


@pytest.mark.parametrize(
    ("outcome", "note", "expected"),
    [
        ("fix_proposed", None, "owner_draft"),
        ("waiting", "waiting: a Pip draft is open on the campaign", "owner_draft"),
        ("waiting", "waiting: the client's AI allowance is used up", "client_allowance"),
        ("waiting", "waiting: Pip is off for this account", "pip_off"),
        ("waiting", "waiting: the script is hand-written", "hand_written"),
        ("waiting", None, "script_turn"),
        ("voice_waiting", None, "line_held"),
        ("acted", None, None),
    ],
)
def test_a_problem_opened_before_the_column_still_says_what_it_waits_for(
    outcome: str, note: str | None, expected: str | None
) -> None:
    found = board.waiting_for(_problem(state="open", last_outcome=outcome), Facts(note=note))
    assert found == expected
    if expected:
        assert wording.waiting_words(expected).endswith(".")


def test_the_recorded_wait_wins_and_a_closed_problem_waits_for_nothing() -> None:
    facts = Facts(life=LifeCycle(waiting_for="carrier_keys"))
    assert board.waiting_for(_problem(last_outcome="waiting"), facts) == "carrier_keys"
    assert board.waiting_for(_problem(state="resolved", resolved_at=NOW), facts) is None


def test_a_repair_switched_off_waits_and_its_button_opens_the_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = _problem(state="open", last_outcome=None)
    monkeypatch.setattr(get_settings(), "healer_paused_playbooks", "line_protection")
    assert board.waiting_for(held, Facts()) == "switched_off"
    action = board.main_action(held, Facts(), waits="switched_off")
    assert action is not None and action.target == "healer_paused_playbooks"
    monkeypatch.setattr(get_settings(), "healer_enabled", False)
    action = board.main_action(held, Facts(), waits="switched_off")
    assert action is not None and action.target == "healer_enabled"


_PLACE = board.Place("campaign", uuid.uuid4(), "Visits", archived=False, has_script=True)


@pytest.mark.parametrize(
    ("over", "facts", "waits", "kind"),
    [
        ({}, Facts(), None, "open_agent"),
        ({}, Facts(agent_gone=True), None, "close"),
        ({"state": "mitigated"}, Facts(), None, None),
        ({"state": "mitigated"}, Facts(), "agent_not_live", "open_agent"),
        ({"state": "mitigated"}, Facts(), "client_allowance", "open_client_ai"),
        ({"resolved_at": NOW, "state": "resolved"}, Facts(), None, None),
        ({"playbook": STATUS_POST}, Facts(), None, "close"),
        ({"playbook": "outbox_replay", "agent_id": None}, Facts(), None, "open_jobs"),
        ({"playbook": "engine_outage", "agent_id": None}, Facts(), None, "open_engine"),
        ({"playbook": "voice_domain_outage", "agent_id": None}, Facts(), None, "open_voices"),
        ({"playbook": "something_new", "agent_id": None}, Facts(), None, "close"),
        (
            {"playbook": CALL_MISTAKE_FIX},
            Facts(mistake="said_again", ended_because="no_script_cause", place=_PLACE),
            None,
            "open_mistakes",
        ),
        (
            {"playbook": CALL_MISTAKE_FIX, "state": "mitigated"},
            Facts(mistake="said_again", place=_PLACE),
            "owner_draft",
            "open_script",
        ),
        (
            {"playbook": CALL_MISTAKE_FIX, "state": "open"},
            Facts(mistake="said_again"),
            "script_turn",
            None,
        ),
    ],
)
def test_the_one_button(
    over: dict[str, Any], facts: Facts, waits: str | None, kind: str | None
) -> None:
    action = board.main_action(_problem(**over), facts, waits=waits)
    assert (action.kind if action else None) == kind


def test_a_missing_key_opens_the_first_one_not_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = get_settings()
    held = _problem(state="mitigated")
    monkeypatch.setattr(cfg, "carrier", "plivo")
    monkeypatch.setattr(cfg, "plivo_auth_token", None)
    action = board.main_action(held, Facts(), waits="carrier_keys")
    assert action is not None and action.target == "plivo_auth_token"
    monkeypatch.setattr(cfg, "plivo_auth_token", "saved")
    action = board.main_action(held, Facts(), waits="carrier_keys")
    assert action is not None and action.target is None
    monkeypatch.setattr(cfg, "sarvam_voice_api_key", "saved")
    monkeypatch.setattr(cfg, "gemini_api_key", None)
    action = board.main_action(held, Facts(), waits="engine_keys")
    assert action is not None and action.target == "gemini_api_key"
    monkeypatch.setattr(cfg, "engine", "bolna")
    monkeypatch.setattr(cfg, "bolna_api_key", None)
    action = board.main_action(held, Facts(), waits="engine_keys")
    assert action is not None and action.target == "bolna_api_key"


def test_a_mistake_that_still_reaches_callers_reads_well_with_no_client() -> None:
    reaching = _problem(
        playbook="call_mistake_reaching",
        trigger_code="call_mistake_reaching",
        dedupe_key="call_mistake_reaching:said_again",
        tenant_id=None,
        agent_id=None,
    )
    assert board.problem(reaching, Facts()) == (
        "A speaking mistake still reaches callers: Said the same line again"
    )
    assert board.why(reaching, Facts(), waits=None) == (
        "Our own call rule has to change, not a client's script."
    )
    action = board.main_action(reaching, Facts(), waits=None)
    assert action is not None
    assert (action.kind, action.target) == ("open_mistakes", "said_again")


def test_why_an_escalated_wait_and_a_plain_escalation() -> None:
    assert board.why(_problem(), Facts(), waits="agent_not_live").endswith(
        "It has waited too long."
    )
    assert board.why(_problem(), Facts(), waits=None) == (
        "Automatic fix tried 2 tries without clearing it; handed to you."
    )


# --- closed, and the words -------------------------------------------------------------------


@pytest.mark.parametrize("reason", [*wording.CLOSED, "a_reason_added_later"])
def test_every_closed_reason_reads_plainly(reason: str) -> None:
    said = wording.closed_words(reason)
    assert said.endswith(".") and "_" not in said
    assert wording.closed_reason_of(f"closed:{reason}") == reason
    progress = wording.progress(
        playbook=CALL_MISTAKE_FIX,
        automatic=True,
        state="resolved",
        attempts=0,
        last_outcome=f"closed:{reason}",
    )
    assert progress == said.removesuffix(".")


def test_words_for_codes_this_build_does_not_know() -> None:
    assert wording.closed_reason_of("verified") is None
    assert wording.waiting_words("later") == "Waiting for something outside the healer."
    assert wording.stopped_words("later", attempts=1, note=None) == "Pip could not fix this one."
    assert "Pip switched off" in wording.stopped_words(
        "waited_too_long", attempts=0, note="waited 3 times (Pip is off for this account)"
    )
    assert wording.repaired_words("later") and wording.undone_words("later")
    assert board.mistake_words("a_new_kind") == "A new kind"


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        (
            "ProblemError",
            "A service this check depends on refused it. The run recorded no more than that.",
        ),
        (
            "ProblemError: engine_bad_response: The phone company is down.",
            "The phone company is down.",
        ),
        ("engine_bad_response: The phone company is down.", "The phone company is down."),
        ("ReadTimeout", "The other side did not answer. The next run tries again."),
        ("KeyError", "It stopped on an error of ours. The server log has the details."),
        (None, "It stopped on an error of ours. The server log has the details."),
    ],
)
def test_a_failed_run_says_why_in_words(detail: str | None, expected: str) -> None:
    assert wording.failure_words(detail) == expected


def test_a_checks_window_is_one_line() -> None:
    line = wording.check_line
    assert line(runs=48, failed=0, changed=0, looked=True) == "48 runs, nothing to fix"
    assert line(runs=1, failed=0, changed=0, looked=False) == "1 run, nothing to check yet"
    assert line(runs=7, failed=7, changed=0, looked=False) == "7 runs, 7 failed"
    assert line(runs=48, failed=1, changed=2, looked=True) == (
        "48 runs, 1 failed, found something to fix 2 times"
    )
    assert wording.check_found("bolna: checked=4 drifted=0; pipecat: checked=1 drifted=2")
    assert wording.check_found("{'vendor': 1, 'ours': 2, 'missing_at_vendor': 1}")
    assert not wording.check_found("checked=4 drifted=0")
    assert not wording.check_looked("bolna: checked=0 drifted=0; pipecat: checked=0 drifted=0")
    assert wording.check_looked("bolna: checked=0 drifted=0; pipecat: checked=3 drifted=0")
    assert wording.check_looked("{'vendor': 0}")


# --- what came of it -------------------------------------------------------------------------


async def _closed(
    tenant_id: UUID, agent_id: UUID, outcome: str, *, acted: bool, key: str | None = None
) -> UUID:
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=key or incidents.dedupe_key("agent_repair", uuid.uuid4()),
            playbook="agent_repair",
            trigger_code="agent_health_degraded",
            scope="agent",
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
        if acted:
            await ledger.record(
                session,
                playbook="agent_repair",
                step="act",
                outcome="ok",
                incident_id=incident_id,
                tenant_id=tenant_id,
                agent_id=agent_id,
            )
    await _set(incident_id, "state = 'resolved', resolved_at = now(), last_outcome = :o", o=outcome)
    return incident_id


async def _results(tenant_id: UUID) -> list[board.Result]:
    async with untenanted_session() as session:
        found = await board.results(session, days=7, limit=1000)
    return [r for r in found if r.client is not None and r.client.id == tenant_id]


async def test_a_repair_a_close_and_a_return_are_told_apart() -> None:
    tenant_id, agent_id = await _agent("board-results")
    repaired = await _closed(tenant_id, agent_id, "verified", acted=True)
    cleared = await _closed(tenant_id, agent_id, "verified", acted=False)
    not_script = await _closed(tenant_id, agent_id, "closed:not_in_script", acted=True)
    await _closed(tenant_id, agent_id, "shadow", acted=False)
    key = incidents.dedupe_key("agent_repair", uuid.uuid4())
    await _closed(tenant_id, agent_id, "undone", acted=True, key=key)
    async with untenanted_session() as session:
        back, _ = await incidents.open_incident(
            session,
            key=key,
            playbook="agent_repair",
            trigger_code="agent_health_degraded",
            scope="agent",
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
    found = await _results(tenant_id)
    by_id = {r.incident_id: r for r in found}
    assert by_id[repaired].kind == "repaired"
    assert by_id[repaired].outcome == "Put the agent's settings back."
    assert by_id[cleared].kind == "closed"
    assert by_id[not_script].kind == "closed"
    assert by_id[not_script].outcome == "Not caused by the script; handled by the speech rules."
    assert by_id[back].kind == "came_back" and "open again" in by_id[back].outcome
    assert sorted(r.kind for r in found) == [
        "came_back",
        "closed",
        "closed",
        "repaired",
        "undone",
    ]
    assert all(r.agent_name for r in found)
    await _set(back, "state = 'resolved', resolved_at = now(), last_outcome = 'verified'")
    again = [r for r in await _results(tenant_id) if r.kind == "came_back"]
    assert "closed again" in again[0].outcome


async def test_a_speech_rule_and_its_undo_are_results_with_no_incident() -> None:
    tenant_id, agent_id = await _agent("board-speech")
    async with untenanted_session() as session:
        await ledger.record(
            session,
            playbook="speech_habit_fix",
            step="act",
            outcome="ok",
            tenant_id=tenant_id,
            agent_id=agent_id,
            detail="kinds=same_opening,too_long chars=210",
        )
        await ledger.record(
            session,
            playbook="speech_habit_fix",
            step="undo",
            outcome="ok",
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
    undone, made = sorted(await _results(tenant_id), key=lambda r: r.kind, reverse=True)
    assert (made.kind, undone.kind) == ("repaired", "undone")
    assert made.problem == f"{LESSONS['same_opening'].label}; {LESSONS['too_long'].label}"
    assert undone.outcome == "Took the rule out of the agent's call rules again."


async def test_the_ops_routes_carry_the_board() -> None:
    tenant_id, agent_id = await _agent("board-route")
    campaign_id = await _campaign(tenant_id, agent_id)
    await _seen(tenant_id, agent_id, campaign_id=campaign_id)
    incident = await _handed_over(tenant_id, agent_id, "attempts_spent")
    async with untenanted_session() as session:
        for _ in range(3):
            await ledger.record(
                session,
                playbook="engine_drift",
                step="schedule",
                outcome="ok",
                detail="checked=0 drifted=0",
            )
        await ledger.record(
            session,
            playbook="number_reconcile",
            step="schedule",
            outcome="failed",
            detail="ReadTimeout",
        )
        await ledger.record(
            session, playbook="speech_habit_fix", step="schedule", outcome="skipped"
        )
    headers = {"Authorization": f"Bearer {await _admin()}"}
    async with _client() as client:
        listed = await client.get(
            "/v1/ops/healer/incidents?open_only=true&limit=100", headers=headers
        )
        overview = await client.get("/v1/ops/healer", headers=headers)
        came = await client.get("/v1/ops/healer/results", headers=headers)
    assert listed.status_code == 200, listed.text
    item = next(i for i in listed.json()["items"] if i["id"] == str(incident.id))
    assert item["bucket"] == "needs_person"
    assert item["client"]["name"] == "Fix Homes"
    assert item["place"]["id"] == str(campaign_id)
    assert item["action"] == {"kind": "open_script", "label": "Open the campaign", "target": None}
    assert all(i["bucket"] != "closed" for i in listed.json()["items"])
    body = overview.json()
    assert body["open_incidents"] >= body["escalated_incidents"] + body["waiting_incidents"]
    assert body["escalated_incidents"] >= 1
    assert came.status_code == 200, came.text
    checks = {c["playbook"]: c for c in came.json()["checks"]}
    assert checks["engine_drift"]["state"] == "ok"
    assert checks["number_reconcile"]["state"] == "failed"
    assert checks["number_reconcile"]["reason"].startswith("The other side did not answer")
    assert checks["speech_habit_fix"]["action"]["target"] == "healer_paused_playbooks"
    assert came.json()["checks"][0]["state"] == "failed"


async def test_a_check_refused_for_a_missing_key_names_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = get_settings()
    monkeypatch.setattr(cfg, "engine", "pipecat")
    monkeypatch.setattr(cfg, "carrier", "plivo")
    monkeypatch.setattr(cfg, "plivo_auth_id", None)
    monkeypatch.setattr(cfg, "plivo_auth_token", None)
    async with untenanted_session() as session:
        reason, action = await board._failure(session, "ProblemError")
        assert reason == ("Phone carrier: Missing the Plivo account id and the Plivo token.")
        assert action is not None
        assert (action.kind, action.target) == ("open_credential", "plivo_auth_token")
        monkeypatch.setattr(cfg, "plivo_auth_token", "saved")
        _, action = await board._failure(session, "ProblemError")
    assert action is not None and action.kind == "open_engine"


async def test_the_life_cycle_columns_are_read_where_they_exist() -> None:
    """A temporary table stands in for `heal_incidents` with the columns D-1135 adds."""
    full, bare = uuid.uuid4(), uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "CREATE TEMP TABLE heal_incidents (id uuid, waiting_for text, closed_reason "
                "text, seen_count integer, last_seen_at timestamptz, last_outcome varchar(64)) "
                "ON COMMIT DROP"
            )
        )
        await session.execute(
            text(
                "INSERT INTO heal_incidents VALUES (:full, 'owner_draft', NULL, 4, :at, NULL), "
                "(:bare, NULL, NULL, NULL, NULL, 'closed:duplicate')"
            ),
            {"full": full, "bare": bare, "at": NOW},
        )
        read = await board.life_cycles(session, [full, bare])
        assert await board.life_cycles(session, []) == {}
    assert read[full] == LifeCycle("owner_draft", None, 4, NOW)
    assert read[bare] == LifeCycle(None, "duplicate", 1, None)
