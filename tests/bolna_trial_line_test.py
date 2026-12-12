"""Someone ringing WHYB Voice's test numbers back on Bolna hears what they are, only while the
console says so, and the call is nobody's (`apps/api/campaigns/platform_line_answer.py`).

Bolna is `tests/engine_subjects/bolna.BolnaDouble`, its documented REST surface in memory.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import httpx
import pytest
from apps.api import engine as engine_module
from apps.api.campaigns import platform_line_answer
from apps.api.campaigns.platform_line_answer import (
    AGENT_NAME,
    MAX_CALL_SECONDS,
    SWITCH_KEY,
    answered_by_platform_line,
    converge_platform_line_answer,
    line_message,
)
from apps.api.core.alerting import alert_scope
from apps.api.core.brand import SPOKEN_PRODUCT
from apps.api.core.errors import ProblemError
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.ops import config_service
from apps.workers import bolna_trial_line, pipeline
from arq import Retry
from sqlalchemy import text
from tests.engine_subjects.bolna import BolnaDouble, completed_call, over
from whyb_shared.engine import CONFIDENTIALITY_MARKER, TRUTHFUL_ANSWER_MARKER
from whyb_shared.engine_scope import named_handle, vendor_id
from whyb_shared.opening_notices import says_ai

TRIAL = "+918035739222"
SECOND = "+918035739223"
CLIENTS = "+918035739224"

Store = Callable[[str, Any], Awaitable[None]]


@pytest.fixture
def bolna(monkeypatch: pytest.MonkeyPatch) -> Iterator[BolnaDouble]:
    cfg = get_settings()
    for name in ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        monkeypatch.setattr(cfg, name, f"{name}-value")
    monkeypatch.setattr(cfg, "engine_actions_base_url", "https://api.whyb.example")
    monkeypatch.setattr(cfg, "engine", "bolna")
    vendor = BolnaDouble()
    for e164 in (SECOND, CLIENTS):
        number = str(uuid.uuid4())
        vendor.numbers[number] = {
            "id": number,
            "phone_number": e164,
            "agent_id": None,
            "price": "$5.0",
            "telephony_provider": "plivo",
            "rented": True,
        }
    previous = dict(engine_module._instances)
    engine_module._instances["bolna"] = over(vendor)
    engine_module._built_with.clear()
    platform_line_answer._KNOWN.clear()
    yield vendor
    engine_module._instances.clear()
    engine_module._instances.update(previous)
    platform_line_answer._KNOWN.clear()


@pytest.fixture
async def lines(platform_line: Store) -> AsyncIterator[Store]:
    """The console rows the convergence reads, the switch among them, put back afterwards."""
    yield platform_line


def _answering(vendor: BolnaDouble) -> dict[str, str | None]:
    return {row["phone_number"]: row["agent_id"] for row in vendor.numbers.values()}


async def _on_both(lines: Store) -> None:
    await lines("trial_caller_number", TRIAL)
    await lines("forwarding_test_second_number", SECOND)
    await lines(SWITCH_KEY, True)


async def test_switched_off_nothing_is_made_on_bolna(bolna: BolnaDouble, lines: Store) -> None:
    await lines("trial_caller_number", TRIAL)
    done = await converge_platform_line_answer()
    assert done.state == "off"
    assert bolna.sent("POST", "/v2/agent") == []
    assert bolna.sent("POST", "/inbound/setup") == []
    assert set(_answering(bolna).values()) == {None}


async def test_switched_on_the_agent_carries_the_floor_and_answers_every_test_number(
    bolna: BolnaDouble, lines: Store
) -> None:
    await _on_both(lines)
    done = await converge_platform_line_answer()
    assert (done.state, done.answered, done.released) == ("answering", 2, 0)
    assert done.agent_ref is not None
    raw = vendor_id(done.agent_ref)
    agent = bolna.agents[raw]
    assert agent["agent_name"].startswith(AGENT_NAME)
    prompt = agent["agent_prompts"]["task_1"]["system_prompt"]
    assert TRUTHFUL_ANSWER_MARKER in prompt and CONFIDENTIALITY_MARKER in prompt
    assert agent["agent_welcome_message"] == line_message()
    assert says_ai(line_message()), "the line says it is an AI before anything else"
    assert SPOKEN_PRODUCT in line_message() and "Bolna" not in line_message()
    # It asks us nothing and reports nothing: its calls are no client's.
    assert "ingest_source_config" not in agent and "webhook_url" not in agent
    rules = agent["tasks"][0]["task_config"]
    assert rules["hangup_after_LLMCall"] is True
    assert rules["call_terminate"] == MAX_CALL_SECONDS
    assert 0 < rules["hangup_after_silence"] < MAX_CALL_SECONDS
    assert rules["check_if_user_online"] is False
    assert _answering(bolna) == {TRIAL: raw, SECOND: raw, CLIENTS: None}

    again = await converge_platform_line_answer()
    assert again.agent_ref == done.agent_ref
    assert len(bolna.sent("POST", "/v2/agent")) == 1, "found by its name, never made twice"
    assert len(bolna.sent("POST", "/inbound/setup")) == 2, "a number already answered is left"


async def test_a_number_that_stops_being_a_test_number_is_unmapped(
    bolna: BolnaDouble, lines: Store
) -> None:
    await _on_both(lines)
    raw = vendor_id(str((await converge_platform_line_answer()).agent_ref))

    await lines("forwarding_test_second_number", None)
    done = await converge_platform_line_answer()
    assert (done.state, done.answered, done.released) == ("answering", 1, 1)
    assert _answering(bolna) == {TRIAL: raw, SECOND: None, CLIENTS: None}

    await lines("trial_caller_number", None)
    done = await converge_platform_line_answer()
    assert done.state == "removed"
    assert raw not in bolna.agents
    assert set(_answering(bolna).values()) == {None}


async def test_switching_it_off_again_unmaps_and_removes_the_agent(
    bolna: BolnaDouble, lines: Store
) -> None:
    await _on_both(lines)
    raw = vendor_id(str((await converge_platform_line_answer()).agent_ref))
    await lines(SWITCH_KEY, False)
    done = await bolna_trial_line.check_bolna_trial_line({})
    assert done.startswith("removed")
    assert raw not in bolna.agents
    assert set(_answering(bolna).values()) == {None}
    assert (await converge_platform_line_answer()).state == "off"


async def test_without_a_bolna_key_the_job_does_nothing(
    monkeypatch: pytest.MonkeyPatch, lines: Store
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "fake")
    monkeypatch.setattr(platform_line_answer, "known_engine", lambda _name: None)
    await lines(SWITCH_KEY, True)
    assert (await bolna_trial_line.converge_bolna_trial_line({}, {})).startswith("not_configured")


async def test_a_call_it_answers_is_billed_to_nobody_and_filed_nowhere(
    bolna: BolnaDouble, lines: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _on_both(lines)
    raw = vendor_id(str((await converge_platform_line_answer()).agent_ref))
    queued: list[str] = []

    async def enqueue(job: str, *_: Any, **__: Any) -> str:
        queued.append(job)
        return job

    monkeypatch.setattr(pipeline, "enqueue", enqueue)
    ours, stranger = str(uuid.uuid4()), str(uuid.uuid4())
    bolna.executions[ours] = completed_call(ours, agent=raw, to=TRIAL, frm="+919876543210")
    bolna.executions[stranger] = completed_call(
        stranger, agent=str(uuid.uuid4()), to=TRIAL, frm="+919876543210"
    )
    # Recognised from Bolna itself, not from this process's memory of making it.
    platform_line_answer._KNOWN.clear()
    payload = {"engine": "bolna", "execution_id": named_handle("bolna", ours)}
    assert await pipeline.ingest_engine_event({}, payload) == "platform_line_call"
    assert queued == [], "no post-call pipeline, so no call row, usage or bill"
    unknown = {"engine": "bolna", "execution_id": named_handle("bolna", stranger)}
    assert await pipeline.ingest_engine_event({}, unknown) == "unmapped"


async def test_saving_the_switch_queues_the_convergence_with_the_row() -> None:
    admin = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Line', 'superadmin', now(), now())"
            ),
            {"id": admin},
        )
        revision = await config_service.current_revision(session, SWITCH_KEY)
        await config_service.set_value(
            session,
            key=SWITCH_KEY,
            value=True,
            note="test",
            actor_id=admin,
            expected_revision=revision,
        )
        queued = (
            await session.execute(
                text("SELECT payload FROM outbox_messages WHERE job = :job"),
                {"job": config_service.CONVERGE_LINE_ANSWER_JOB},
            )
        ).scalars()
        payloads = [p if isinstance(p, dict) else json.loads(p) for p in queued]
        await session.rollback()
    assert {"key": SWITCH_KEY} in payloads


async def test_a_test_number_another_agent_answers_is_taken_back(
    bolna: BolnaDouble, lines: Store
) -> None:
    other = str(uuid.uuid4())
    bolna.agents[other] = {"id": other, "agent_name": "Made in the console"}
    bolna.numbers[bolna.number]["agent_id"] = other
    await _on_both(lines)
    raw = vendor_id(str((await converge_platform_line_answer()).agent_ref))
    assert _answering(bolna)[TRIAL] == raw


async def test_an_agent_bolna_made_without_an_id_is_refused(
    bolna: BolnaDouble, lines: Store
) -> None:
    await _on_both(lines)
    bolna.next_answers["/v2/agent"] = [httpx.Response(201, json={"state": "created"})]
    with pytest.raises(ProblemError):
        await converge_platform_line_answer()
    assert set(_answering(bolna).values()) == {None}


async def test_a_call_is_judged_ours_only_on_bolna_and_only_when_bolna_says_so(
    bolna: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not await answered_by_platform_line("pipecat", "bolna:x")
    assert not await answered_by_platform_line("bolna", None)
    bolna.next_answers["/v2/agent/all"] = [httpx.Response(500, json={"message": "down"})]
    assert not await answered_by_platform_line("bolna", "bolna:x")
    monkeypatch.setattr(platform_line_answer, "known_engine", lambda _name: None)
    assert not await answered_by_platform_line("bolna", "bolna:x")


async def test_a_failed_save_is_retried_then_alarmed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def down() -> Any:
        raise ProblemError(kind="dependency", code="engine_unavailable", title="down", detail="x")

    monkeypatch.setattr(bolna_trial_line, "converge_platform_line_answer", down)
    with pytest.raises(Retry):
        await bolna_trial_line.converge_bolna_trial_line({"job_try": 1}, {})
    with alert_scope() as raised:
        last = await bolna_trial_line.converge_bolna_trial_line({"job_try": WORKER_MAX_TRIES}, {})
        hourly = await bolna_trial_line.check_bolna_trial_line({})
    assert (last, hourly) == ("failed", "failed")
    assert raised == ["bolna_trial_line_failed", "bolna_trial_line_failed"]
