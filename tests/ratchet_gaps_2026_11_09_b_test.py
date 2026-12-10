"""Dial and dispatcher branches the coverage ratchet measured uncovered.

FAILS IF: a refusal raised before the dial does not read as not placed; an unreachable Redis
does not hold every candidate bulk job; or a bulk job held for less than the alarm age raises
an alert.
"""

from __future__ import annotations

import uuid

import pytest
from apps.api.agents import service as agents_service
from apps.api.core.errors import ProblemError
from apps.api.db.session import untenanted_session
from apps.workers import dispatcher
from redis.exceptions import RedisError

pytestmark = pytest.mark.rls


@pytest.mark.parametrize(
    "code",
    [
        agents_service.CLIENT_NUMBER_UNAVAILABLE_RULE,
        agents_service.TRIAL_LINE_BUSY_RULE,
        agents_service.PAID_TEST_DAILY_CAP_RULE,
        agents_service.TRIAL_STUDIO_MINUTES_USED_RULE,
    ],
)
def test_a_refusal_raised_before_the_dial_reads_as_not_placed(code: str) -> None:
    refused = ProblemError.business_rule(code, "Not now.", remediation="Try again.")
    assert agents_service.dial_was_not_placed(refused)


# --- dispatcher._bulk_jobs_held ----------------------------------------------------------

_PROBE_BULK_JOB = f"ratchet_gaps_bulk_probe_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def probe_alerts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A bulk job no outbox row names, so the held count is this module's alone."""
    monkeypatch.setattr(dispatcher, "BULK_JOBS", frozenset({_PROBE_BULK_JOB}))
    raised: list[str] = []
    monkeypatch.setattr(dispatcher, "alert", lambda _stage, code, **_k: raised.append(code))
    return raised


async def test_an_unreachable_redis_holds_every_candidate_bulk_job(
    probe_alerts: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _down(_queue: object) -> frozenset[str]:
        raise RedisError("connection refused")

    monkeypatch.setattr(dispatcher, "bulk_jobs_served", _down)
    async with untenanted_session() as session:
        held = await dispatcher._bulk_jobs_held(session, None)
    assert held == {_PROBE_BULK_JOB}
    assert probe_alerts == []


async def test_a_bulk_job_held_inside_the_alarm_age_raises_no_alert(
    probe_alerts: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _none_served(_queue: object) -> frozenset[str]:
        return frozenset()

    monkeypatch.setattr(dispatcher, "bulk_jobs_served", _none_served)
    async with untenanted_session() as session:
        held = await dispatcher._bulk_jobs_held(session, frozenset({_PROBE_BULK_JOB}))
    assert held == {_PROBE_BULK_JOB}
    assert probe_alerts == []
