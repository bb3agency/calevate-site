"""The healer's `own_call_service` playbook: each thing only our own call loop can fail at, from
broken to handed over or repaired to closed. The loop, Pipecat Cloud, the key checks and the
balance are fakes; the alarms, incidents, ledger and outbox are the real tables.

SHARED DATABASE DISCIPLINE: these incidents and alarms are platform-wide, so each test starts and
ends with none open.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import untenanted_session
from apps.api.engine.loop_health import LoopHealth, missing_loop_keys
from apps.api.healer import board, incidents, ledger
from apps.api.healer.incidents import Incident
from apps.api.healer.playbooks import OWN_CALL_SERVICE
from apps.api.main import app
from apps.api.ops.carrier_balance import BalanceReading
from apps.api.ops.secret_probes import ProbeResult
from apps.api.reliability import loop_reading
from apps.workers import healer, own_loop_heal, voice_loop_watch
from sqlalchemy import text
from tests.own_loop_fakes import FakeCarrier, configured
from whyb_shared.voice_session import SESSIONS_PATH

_CLOUD: dict[str, Any] = {
    "voice_worker_runs_on": "pipecat_cloud",
    "voice_worker_service_host": "whyb-voice.whyb",
    "pipecat_cloud_private_key": "pk_test",
}


class Service:
    """Our own call service as it stands now."""

    def __init__(self) -> None:
        self.health = LoopHealth("running", calls=1, max_calls=10, api="ok")
        self.refused: set[str] = set()
        self.balance: str | None = "9000"
        self.probed: list[str] = []


@pytest.fixture
def loop_service(monkeypatch: pytest.MonkeyPatch) -> Service:
    now = Service()

    async def health(_cfg: Any) -> LoopHealth:
        return now.health

    async def probe(key: str, _candidate: str) -> ProbeResult:
        now.probed.append(key)
        refused = key in now.refused
        return ProbeResult("rejected" if refused else "accepted", 401, "", True, None)

    async def balance() -> BalanceReading:
        return BalanceReading(balance=now.balance)

    monkeypatch.setattr(own_loop_heal, "read_loop_health", health)
    monkeypatch.setattr(voice_loop_watch, "read_loop_health", health)
    monkeypatch.setattr(voice_loop_watch, "SECOND_LOOK_S", 0)
    monkeypatch.setattr(own_loop_heal, "probe_credential", probe)
    monkeypatch.setattr(own_loop_heal, "kept_balance", balance)
    return now


@pytest.fixture(autouse=True)
async def _nothing_open() -> AsyncIterator[None]:
    async def clean() -> None:
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "UPDATE heal_incidents SET state = 'resolved', resolved_at = now() "
                    "WHERE resolved_at IS NULL AND playbook = :p"
                ),
                {"p": OWN_CALL_SERVICE},
            )
            await session.execute(
                text(
                    "UPDATE platform_alerts SET cleared_at = now() WHERE cleared_at IS NULL "
                    "AND code = ANY(:codes)"
                ),
                {"codes": list(own_loop_heal._WATCHED)},
            )
        await get_redis().delete(loop_reading.REFUSED_KEY)

    await clean()
    yield
    await clean()


@pytest.fixture(autouse=True)
def _switches(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "healer_shadow_playbooks", "")
    with configured(FakeCarrier(), engine="pipecat", healer_shadow_playbooks=""):
        yield


async def _alarm(code: str) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_alerts (id, service, stage, code, severity, fingerprint, "
                "first_seen_at, last_seen_at) VALUES (:i, 'workers', 'WORKER_STALL', :c, 'page', "
                ":f, now(), now())"
            ),
            {"i": uuid7(), "c": code, "f": f"test:{uuid7()}"},
        )


async def _quiet(code: str) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE platform_alerts SET cleared_at = now() WHERE code = :c"), {"c": code}
        )


async def _open() -> dict[str, Incident]:
    async with untenanted_session() as session:
        return await own_loop_heal._open_incidents(session)


async def _steps(incident: Incident) -> list[tuple[str, str, str | None]]:
    async with untenanted_session() as session:
        rows = await ledger.list_actions(session, incident_id=incident.id, limit=20)
    return [(r.step, r.outcome, r.detail) for r in reversed(rows)]


async def _tick() -> str:
    return await own_loop_heal.watch_own_call_service({})


async def test_nothing_wrong_opens_nothing(loop_service: Service) -> None:
    assert await _tick() == "nothing to fix"
    assert await _open() == {} and loop_service.probed == []


async def test_keys_not_saved_are_named_waited_for_and_closed_when_saved(
    loop_service: Service,
) -> None:
    with configured(FakeCarrier(), engine="pipecat", plivo_auth_token=None, gemini_api_key=" "):
        assert missing_loop_keys(get_settings()) == ["gemini_api_key", "plivo_auth_token"]
        await _tick()
        found = await _open()
        assert {c: i.waiting_for for c, i in found.items()} == {
            "carrier_not_configured": "carrier_keys",
            "voice_worker_not_configured": "engine_keys",
        }
        # It waits, and it is a person's: nobody else can save a key.
        assert all(i.state == "escalated" and i.escalated_at for i in found.values())
        told = await _steps(found["carrier_not_configured"])
        assert sorted(told) == [
            ("act", "skipped", "waiting for the phone carrier's keys to be saved"),
            ("escalate", "ok", "not saved: PLIVO_AUTH_TOKEN"),
        ]
        shown = await _shown(found["carrier_not_configured"])
        assert shown == (
            "needs_person",
            "The phone company's keys are not saved.",
            ("open_credential", "plivo_auth_token"),
        )
        # Looked at again and again, it is one problem and one row.
        await _tick()
        assert (await _open()).keys() == found.keys()
        assert await _steps(found["carrier_not_configured"]) == told
    await _tick()
    assert await _open() == {}
    closed = await _steps(found["carrier_not_configured"])
    assert closed[-1][:2] == ("verify", "ok")


async def _shown(incident: Incident) -> tuple[str, str, tuple[str, str | None] | None]:
    """The bucket, the reason and the button the healer's page gives it."""
    async with untenanted_session() as session:
        facts = (await board.facts_of(session, [incident]))[incident.id]
    waits = board.waiting_for(incident, facts)
    action = board.main_action(incident, facts, waits=waits)
    return (
        board.bucket(incident, waits),
        board.why(incident, facts, waits=waits),
        (action.kind, action.target) if action else None,
    )


async def test_a_saved_key_closes_its_problem_on_the_healers_tick(loop_service: Service) -> None:
    with configured(FakeCarrier(), engine="pipecat", plivo_auth_token=None):
        await _tick()
        [held] = (await _open()).values()
    await healer._STEPS[OWN_CALL_SERVICE](held)
    assert await _open() == {}


async def test_the_healers_own_tick_leaves_these_to_their_job(loop_service: Service) -> None:
    await _alarm("carrier_lines_busy")
    await _tick()
    assert await _open() != {}
    async with untenanted_session() as session:
        due = await incidents.claim_due(session, limit=500)
    assert OWN_CALL_SERVICE not in {i.playbook for i in due}


@pytest.mark.parametrize(
    "health,alarm",
    [
        (LoopHealth("unreachable"), "voice_loop_down"),
        (LoopHealth("stopping"), "voice_loop_down"),
        (LoopHealth("running", api="refused"), "voice_loop_secret_refused"),
        (LoopHealth("running", calls=10, max_calls=10, full=True), "voice_loop_full"),
        (LoopHealth("running", max_calls=10, api="ok"), "voice_loop_did_not_answer"),
        (LoopHealth("hosted"), voice_loop_watch.PIPECAT_CLOUD_UNREAD),
    ],
)
async def test_each_fault_of_the_service_is_one_problem_until_it_is_right(
    loop_service: Service, health: LoopHealth, alarm: str
) -> None:
    loop_service.health = health
    # A blip the watch has not believed yet is nobody's problem.
    await _tick()
    assert await _open() == {}
    await _alarm(alarm)
    await _tick()
    found = await _open()
    assert [(c, i.state) for c, i in found.items()] == [(alarm, "escalated")]
    loop_service.health = LoopHealth("running", max_calls=10, api="ok")
    if alarm == "voice_loop_did_not_answer":
        await _quiet(alarm)
    await _tick()
    assert await _open() == {}, "closed by the service itself, its alarm still ringing"


async def _asked_for_the_secret() -> int:
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM outbox_messages WHERE job = "
                        "'push_pipecat_cloud_secrets' AND payload ->> 'reason' = 'healer' "
                        "AND created_at > now() - interval '1 minute'"
                    )
                )
            ).scalar_one()
        )


async def test_a_wrong_secret_on_pipecat_cloud_is_sent_again_twice_then_handed_over(
    loop_service: Service,
) -> None:
    code = "voice_loop_secret_refused"
    before = await _asked_for_the_secret()
    with configured(FakeCarrier(), engine="pipecat", **_CLOUD):
        await _alarm("voice_loop_did_not_answer")
        # Somebody else's wrong secret proves nothing; with calls not taken it is the loop's.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://api"
        ) as client:
            assert (await client.get(SESSIONS_PATH)).status_code == 401
            assert not await loop_reading.secret_was_refused()
            wrong = {"Authorization": "Bearer wrong"}
            assert (await client.get(SESSIONS_PATH, headers=wrong)).status_code == 401
        assert await loop_reading.secret_was_refused()
        for attempt in (1, 2):
            assert "repairing=1" in await _tick()
            assert await _asked_for_the_secret() == before + attempt
            held = (await _open())[code]
            assert (held.state, held.attempts) == ("mitigated", attempt)
            # Given time to show before it is tried again.
            assert "repairing=1" in await _tick()
            assert await _asked_for_the_secret() == before + attempt
            async with untenanted_session() as session:
                await session.execute(
                    text(
                        "UPDATE heal_incidents SET mitigated_at = mitigated_at - :by WHERE id = :i"
                    ),
                    {"by": timedelta(minutes=31), "i": held.id},
                )
        await _tick()
        held = (await _open())[code]
        assert (held.state, held.attempts) == ("escalated", 2)
        assert await _asked_for_the_secret() == before + 2
        # No call missed since, and it closes.
        await _quiet("voice_loop_did_not_answer")
        await _tick()
        assert await _open() == {}


async def test_the_repair_in_dry_run_sends_nothing(loop_service: Service) -> None:
    before = await _asked_for_the_secret()
    with configured(
        FakeCarrier(), engine="pipecat", healer_shadow_playbooks=OWN_CALL_SERVICE, **_CLOUD
    ):
        await _alarm("voice_loop_did_not_answer")
        await loop_reading.note_secret_refused()
        await _tick()
        held = (await _open())["voice_loop_secret_refused"]
    assert held.state == "escalated" and ("act", "shadow", "would send secret") in await _steps(
        held
    )
    assert await _asked_for_the_secret() == before


async def test_a_failing_company_is_asked_whether_it_takes_our_key(loop_service: Service) -> None:
    await _alarm("voice_provider_failed")
    await _alarm("carrier_balance_unread")
    loop_service.refused = {"sarvam_voice_api_key", "plivo_auth_token"}
    with configured(FakeCarrier(), engine="pipecat", cartesia_api_key=None):
        await _tick()
    found = await _open()
    assert found["voice_provider_failed"].waiting_for == "engine_keys"
    assert found["carrier_balance_unread"].waiting_for == "carrier_keys"
    assert await _shown(found["voice_provider_failed"]) == (
        "needs_person",
        "A key saved for it is refused. Save a working one.",
        ("open_credential", "sarvam_voice_api_key"),
    )
    assert "cartesia_api_key" not in loop_service.probed, "a key not saved is not asked about"
    # The key is right again and calls still fail: the company's fault, said once more.
    loop_service.refused = set()
    await _tick()
    found = await _open()
    assert found["voice_provider_failed"].waiting_for is None
    handed = [s for s in await _steps(found["voice_provider_failed"]) if s[0] == "escalate"]
    assert len(handed) == 2
    assert await _shown(found["voice_provider_failed"]) == (
        "needs_person",
        "The keys are accepted; the company itself or its balance is failing calls.",
        ("open_engine", "pipecat"),
    )
    assert found["carrier_balance_unread"].waiting_for is None


async def test_a_gnani_key_that_is_refused_waits_for_a_key_and_a_slow_moment_for_nobody(
    loop_service: Service,
) -> None:
    await _alarm("gnani_voice_stood_in")
    with configured(FakeCarrier(), engine="pipecat", gnani_api_key="gn-test"):
        await _tick()
        assert "gnani_voice_stood_in" not in await _open(), "callers heard every word"
        loop_service.refused = {"gnani_api_key"}
        await _tick()
        found = (await _open())["gnani_voice_stood_in"]
        assert (found.state, found.waiting_for) == ("escalated", "engine_keys")
        assert (await _shown(found))[2] == ("open_credential", "gnani_api_key")
        loop_service.refused = set()
        await _tick()
        assert "gnani_voice_stood_in" not in await _open()


async def test_a_low_balance_waits_for_money_and_full_lines_for_nobody(
    loop_service: Service,
) -> None:
    cfg = {
        "plivo_balance_warning": 2000,
        "plivo_balance_critical": 500,
        "plivo_balance_currency": "USD",
    }
    with configured(FakeCarrier(), engine="pipecat", **cfg):
        # A figure nobody can turn into rupees yet is neither low nor enough.
        loop_service.balance = "1"
        await _tick()
        assert await _open() == {}
    cfg["plivo_inr_per_usd"] = Decimal(80)
    with configured(FakeCarrier(), engine="pipecat", **cfg):
        loop_service.balance = "18.75"
        await _alarm("carrier_lines_busy")
        await _tick()
        found = await _open()
        assert {c: i.state for c, i in found.items()} == {
            "carrier_balance_low": "escalated",
            "carrier_lines_busy": "mitigated",
        }
        assert await _shown(found["carrier_lines_busy"]) == (
            "working",
            "Clears by itself; nothing for you to do.",
            None,
        )
        loop_service.balance = "1.25"
        await _quiet("carrier_lines_busy")
        await _tick()
        assert set(await _open()) == {"carrier_balance_critical"}
        loop_service.balance = "9000"
        await _tick()
        assert await _open() == {}


async def test_an_address_not_saved_is_not_asked_and_an_unused_loop_owes_nothing(
    loop_service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop_service.health = LoopHealth("unreachable")
    await _alarm("voice_loop_down")
    with configured(FakeCarrier(), engine="pipecat", voice_worker_stream_url=None):
        await _tick()
        assert set(await _open()) == {"voice_worker_not_configured"}

    async def unused() -> bool:
        return False

    monkeypatch.setattr(own_loop_heal, "loop_in_use", unused)
    await _tick()
    assert await _open() == {}


async def test_pipecat_cloud_that_does_not_answer_is_alarmed_once_its_key_is_saved(
    loop_service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(voice_loop_watch, "alert", lambda _stage, code, **_: raised.append(code))
    loop_service.health = LoopHealth("hosted")
    with configured(FakeCarrier(), engine="pipecat", **{**_CLOUD, "pipecat_cloud_private_key": ""}):
        assert await voice_loop_watch.watch_voice_loop({}) == "ok"
        assert missing_loop_keys(get_settings()) == ["pipecat_cloud_private_key"]
    with configured(FakeCarrier(), engine="pipecat", **_CLOUD):
        assert await voice_loop_watch.watch_voice_loop({}) == "unread"
    assert raised == [voice_loop_watch.PIPECAT_CLOUD_UNREAD]


async def test_a_service_not_made_yet_is_one_thing_to_do_and_alarms_only_a_live_client(
    loop_service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(voice_loop_watch, "alert", lambda _stage, code, **_: raised.append(code))
    carries = False

    async def agents() -> bool:
        return carries

    monkeypatch.setattr(voice_loop_watch, "_carries_agents", agents)
    loop_service.health = LoopHealth("absent")
    with configured(FakeCarrier(), engine="pipecat", **_CLOUD):
        assert await voice_loop_watch.watch_voice_loop({}) == "not_made"
        await _tick()
        found = await _open()
        assert [(c, i.waiting_for) for c, i in found.items()] == [
            ("voice_worker_not_configured", "engine_keys")
        ]
        assert (await _shown(found["voice_worker_not_configured"]))[1:] == (
            "The call service is not made yet.",
            ("open_engine", "pipecat"),
        )
        assert raised == []
        carries = True
        assert await voice_loop_watch.watch_voice_loop({}) == "down"
    assert raised == ["voice_loop_down"]


async def test_redis_being_away_neither_keeps_nor_claims_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def gone() -> Any:
        raise ConnectionError

    monkeypatch.setattr(loop_reading, "get_redis", gone)
    await loop_reading.note_secret_refused()
    assert await loop_reading.secret_was_refused() is False
