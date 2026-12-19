"""Calls on a Gnani voice, seen from the API: the session each is given, the places our account
has, what the operator is told, and what a call costs us and its client."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.agents import gnani_offer
from apps.api.billing import own_stack_costs
from apps.api.billing.attribution import period_attribution
from apps.api.billing.cost_attestations import GNANI_VOICE_SUBJECT, attest_cost
from apps.api.billing.engine_minutes import attested_rate_keys
from apps.api.core.alerting import alert_scope
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import on_engine
from apps.api.engine import voice_records as records
from apps.api.engine.own_stack import ran_on
from apps.api.engine.pipecat import PipecatEngine, _voices_apart
from apps.api.ops.engine_minute_routes import _cost_row
from apps.api.reliability.call_claims import inbound_claim
from apps.api.worker import gnani_places
from apps.workers import pipeline
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.call_fixtures import operator
from tests.call_fixtures import usage_rows as _usage
from tests.gnani_voices_test import MAN, WOMAN, gnani_row, rows, switched_on
from tests.hosted_voice_fakes import CatalogueRows
from tests.model_pricing_test import _purge_table
from tests.own_call_loop_test import CALLER, Place, _signed, carrier, loop, make_place
from tests.own_key_engine_money_test import _attest, _call_on, _debits, _snapshot, clean_prices
from tests.own_loop_fakes import FakeCarrier, a_report
from whyb_shared import voice_lines
from whyb_shared.config import Settings
from whyb_shared.events import CallBilling
from whyb_shared.voice_session import SESSIONS_PATH, CallReport, CallSpend

#: Fixtures of other files, used here by name.
__all__ = ["carrier", "clean_prices", "loop", "rows", "switched_on"]

pytestmark = pytest.mark.rls

_NOTE = "gnani calls test"
ALL_VOICES = ["sarvam", "cartesia", "gnani"]


@pytest.fixture(autouse=True)
async def _no_places_taken() -> AsyncIterator[None]:
    async def clear() -> None:
        redis = get_redis()
        for key in await redis.keys("whyb:voice:gnani:*"):
            await redis.delete(key)

    await clear()
    yield
    await clear()


@pytest.fixture
async def gnani_price() -> AsyncIterator[Decimal]:
    price = Decimal("1.80")
    async with untenanted_session() as session:
        await attest_cost(
            session,
            subject=GNANI_VOICE_SUBJECT,
            value=price,
            effective_from=datetime.now(UTC) - timedelta(hours=1),
            source_note=_NOTE,
            actor_id=await operator(),
        )
    yield price
    owner_url = Settings().alembic_database_url
    assert owner_url, "ALEMBIC_DATABASE_URL required: the table is append-only"
    owner = create_async_engine(owner_url)
    try:
        async with owner.begin() as conn:
            await _purge_table(conn, "platform_cost_attestations", "source_note", [_NOTE])
    finally:
        await owner.dispose()


async def _open(
    loop: httpx.AsyncClient, place: Place, *, call: str | None = None, voices: Any = ALL_VOICES
) -> dict[str, Any]:
    call = call or f"in-{uuid.uuid4()}"
    claim = inbound_claim(call, from_number=CALLER, to_number=place.e164)
    body = _signed(claim, call) | ({"voices": voices} if voices is not None else {})
    answer = await loop.post(f"{SESSIONS_PATH}/open", json=body)
    assert answer.status_code == 200, answer.text
    return {**answer.json(), "_call": call}


async def _told(loop: httpx.AsyncClient, ref: str, path: str = "end", **more: Any) -> None:
    body = a_report(await records.read_call(ref), **more)
    answer = await loop.post(f"{SESSIONS_PATH}/{ref}/{path}", json=body.model_dump(mode="json"))
    assert answer.status_code == 200, answer.text


# --- the session a call is given ------------------------------------------------------------


async def test_a_call_gets_the_voice_its_key_and_a_stand_in_of_the_same_gender(
    carrier: FakeCarrier, loop: httpx.AsyncClient, switched_on: None
) -> None:
    for voice, gender in ((WOMAN, "female"), (MAN, "male")):
        place = await make_place(
            engine_voice_id=voice, engine_speaking_speed=Decimal("1.1"), languages_extra=["en-IN"]
        )
        session = await _open(loop, place)
        speaking = session["speaking"]
        assert speaking["provider"] == "gnani" and speaking["model"] == "timbre-v3.0"
        assert speaking["voice"] == voice.rsplit("-", 1)[1].capitalize()
        model, speaker = voice_lines.stand_in_voice(gender)
        assert speaking["stand_in"] == {"model": model, "voice": speaker}
        assert session["keys"]["gnani"] == "gn-test" and session["keys"]["cartesia"] is None
        assert session["loop"]["first_sound_ms"] == 1200
        # Asked again, as a slow network does, it is the same call in the same voice.
        again = await _open(loop, place, call=session["_call"])
        assert again["speaking"] == speaking and await gnani_places.live() == 1
        await gnani_places.give_back(session["engine_call_id"])
    assert voice_lines.stand_in_voice("male") != voice_lines.stand_in_voice("female")


@pytest.mark.parametrize("why", ["switched off", "no key", "an older loop"])
async def test_a_call_that_cannot_have_gnani_speaks_in_the_stand_in_from_its_first_word(
    carrier: FakeCarrier,
    loop: httpx.AsyncClient,
    switched_on: None,
    monkeypatch: pytest.MonkeyPatch,
    why: str,
) -> None:
    place = await make_place(engine_voice_id=MAN)
    if why == "switched off":
        monkeypatch.setattr(get_settings(), "gnani_voices_enabled", False)
    elif why == "no key":
        monkeypatch.setattr(get_settings(), "gnani_api_key", "")
    session = await _open(loop, place, voices=None if why == "an older loop" else ALL_VOICES)
    model, speaker = voice_lines.stand_in_voice("male")
    assert session["speaking"]["provider"] == "sarvam"
    assert (session["speaking"]["model"], session["speaking"]["voice"]) == (model, speaker)
    assert session["keys"]["gnani"] is None and await gnani_places.live() == 0
    await _told(loop, session["engine_call_id"])
    call = await PipecatEngine().get_execution(session["engine_call_id"])
    assert call.billing is not None and not call.billing.voice_apart, "a Sarvam call, costed so"
    assert call.backup_usage == []


async def test_a_calls_gnani_characters_are_on_its_record(
    carrier: FakeCarrier, loop: httpx.AsyncClient, switched_on: None
) -> None:
    session = await _open(loop, await make_place(engine_voice_id=WOMAN))
    await _told(loop, session["engine_call_id"])
    call = await PipecatEngine().get_execution(session["engine_call_id"])
    assert call.billing is not None and call.billing.voice_apart
    (used,) = call.backup_usage
    assert (used.component, used.provider, used.model) == ("voice", "gnani", "timbre-v3.0")
    assert used.characters == call.tts_characters == 80


# --- the places our account has -------------------------------------------------------------


async def test_the_call_past_the_accounts_limit_is_given_the_stand_in(
    carrier: FakeCarrier,
    loop: httpx.AsyncClient,
    switched_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "gnani_connection_limit", 2)
    monkeypatch.setattr(get_settings(), "gnani_connections_spare", 1)
    place = await make_place(engine_voice_id=WOMAN)
    with alert_scope() as raised:
        first = await _open(loop, place)
        second = await _open(loop, place)
        third = await _open(loop, place)
    assert first["speaking"]["provider"] == "gnani"
    assert [s["speaking"]["provider"] for s in (second, third)] == ["sarvam", "sarvam"]
    # Once for being nearly full and once for being full, however many calls meet it today.
    assert raised == ["gnani_places_short", "gnani_places_short"]
    # A call that opened on the stand-in stays on it, whatever has come free since.
    await _told(loop, first["engine_call_id"])
    assert await gnani_places.live() == 0
    again = await _open(loop, place, call=second["_call"])
    assert again["speaking"]["provider"] == "sarvam"
    assert (await _open(loop, place))["speaking"]["provider"] == "gnani"


async def test_a_call_gives_its_place_back_when_it_ends_or_moves_to_the_stand_in(
    carrier: FakeCarrier, loop: httpx.AsyncClient, switched_on: None
) -> None:
    place = await make_place(engine_voice_id=WOMAN)
    ref = (await _open(loop, place))["engine_call_id"]
    await _told(loop, ref, "so-far")
    assert await gnani_places.live() == 1, "it goes on"
    await _told(loop, ref, "so-far", stand_in_why="slow")
    assert await gnani_places.live() == 0, "its socket is closed"
    with alert_scope() as raised:
        await _told(loop, ref, stand_in_why="slow")
    assert raised == ["gnani_voice_stood_in"]
    other = await _open(loop, place)
    with alert_scope() as raised:
        await _told(loop, other["engine_call_id"], stand_in_why="slow")
    assert raised == [], "told once a day for each reason"


async def test_a_call_that_dies_without_a_word_loses_its_place_by_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "gnani_connection_limit", 1)
    monkeypatch.setattr(get_settings(), "gnani_connections_spare", 0)
    monkeypatch.setattr(gnani_places, "_lapses", lambda _s: datetime.now(UTC).timestamp() + 1)
    assert await gnani_places.take("pipecat:a:1", time_limit_s=600)
    assert not await gnani_places.take("pipecat:a:2", time_limit_s=600)
    await asyncio.sleep(1.1)
    assert await gnani_places.take("pipecat:a:2", time_limit_s=600)
    # A late word from the dead one gives it no place.
    await gnani_places.still_on("pipecat:a:1", time_limit_s=600)
    assert await gnani_places.live() == 1


async def test_calls_opening_at_once_never_take_more_places_than_there_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "gnani_connection_limit", 5)
    monkeypatch.setattr(get_settings(), "gnani_connections_spare", 0)
    given = await asyncio.gather(
        *(gnani_places.take(f"pipecat:a:{n}", time_limit_s=600) for n in range(20))
    )
    assert sum(given) == 5


def test_a_place_outlasts_the_longest_quiet_and_no_longer_than_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def left(time_limit_s: int) -> int:
        return round(gnani_places._lapses(time_limit_s) - datetime.now(UTC).timestamp())

    monkeypatch.setattr(get_settings(), "own_loop_idle_seconds", 300)
    assert (left(600), left(120)) == (360, 180)
    monkeypatch.setattr(get_settings(), "own_loop_idle_seconds", 0)
    assert left(600) == 660


async def test_with_redis_not_answering_every_call_may_try_and_nothing_breaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Down:
        def __getattr__(self, _name: str) -> Any:
            async def refuse(*_a: Any, **_kw: Any) -> None:
                raise RedisError("down")

            return refuse

    monkeypatch.setattr(gnani_places, "get_redis", Down)
    assert await gnani_places.take("pipecat:a:1", time_limit_s=600)
    await gnani_places.still_on("pipecat:a:1", time_limit_s=600)
    await gnani_places.give_back("pipecat:a:1")
    assert await gnani_places.live() is None
    with alert_scope() as raised:
        await gnani_places.note_stand_in(_a_report(stand_in_why="key"))
    assert raised == ["gnani_voice_stood_in"], "told twice rather than never"


# --- money ----------------------------------------------------------------------------------


def _a_report(**more: Any) -> CallReport:
    ended = datetime.now(UTC)
    return CallReport(
        **{
            "engine_call_id": "pipecat:x",
            "carrier_call_id": "c",
            "end_reason": "caller_hung_up",
            "answered_at": ended - timedelta(seconds=65),
            "ended_at": ended,
            "prompt_sha256": "x",
            **more,
        }
    )


async def _metered(characters: int, stand_in: int = 0) -> tuple[UUID, UUID]:
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    report = _a_report(spend=CallSpend(spoken_characters=characters, stand_in_characters=stand_in))
    snapshot = _snapshot("pipecat", ref, call_id, 65).model_copy(
        update={
            "billing": ran_on("gnani"),
            "tts_characters": characters,
            "backup_usage": _voices_apart(
                {"spokenBy": "gnani", "spokenModel": "timbre-v3.0"}, report
            ),
        }
    )
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    assert await pipeline._meter(tenant_id, call_id, snapshot) == 0, "and once"
    return tenant_id, call_id


async def _apart(tenant_id: UUID, call_id: UUID) -> list[tuple[Any, ...]]:
    async with tenant_session(tenant_id) as session:
        found = await session.execute(
            text(
                "SELECT meta->>'backup_provider', meta->>'unit', qty, unit_cost_paid "
                "FROM usage_events WHERE call_id = :c AND unit_type = 'other' ORDER BY 1"
            ),
            {"c": call_id},
        )
        return [tuple(row) for row in found.all()]


async def test_a_call_costs_a_minute_without_a_voice_and_gnanis_characters(
    clean_prices: None, gnani_price: Decimal
) -> None:
    """The client pays the Clear price for the Clear minute; our cost has no Sarvam voice in it."""
    await _attest("pipecat", "studio", "3.90")
    await _attest("pipecat", "byok_llm_voice", "2.90")
    tenant_id, call_id = await _metered(600)
    metered = await _usage(tenant_id, call_id)
    qty, unit, meta = metered["platform_min"]
    assert unit is not None
    assert (qty * unit).quantize(Decimal("0.01")) == Decimal("4.35"), "1.5 minutes at 2.90"
    assert meta["voice_tier"] == "clear"
    assert "tts_kchars" not in metered, "which is how the spend page knows Cartesia's plan"
    assert await _apart(tenant_id, call_id) == [("gnani", "kchars", Decimal("0.6"), gnani_price)]
    on_gnani = await _debits(tenant_id)
    other, call, ref = await _call_on("pipecat", "studio")
    await pipeline._meter(other, call, _snapshot("pipecat", ref, call, 65))
    assert await _debits(other) == on_gnani, "Clear's price to the client does not change"


@pytest.mark.parametrize(
    "billing",
    [ran_on("sarvam"), CallBilling.model_validate({"keys": "llm", "voice_plan": "studio"}), None],
    ids=["a new call", "a call recorded before Gnani", "a call that says nothing of its voice"],
)
async def test_a_sarvam_call_costs_the_clear_minute_recorded_for_it_as_before(
    clean_prices: None, gnani_price: Decimal, switched_on: None, billing: CallBilling | None
) -> None:
    """The figures recorded in production: Clear's minute holds Sarvam's voice, Studio's none. With
    Gnani priced and on, a call Sarvam speaks is still one row at Clear's whole minute."""
    await _attest("pipecat", "studio", "3.15")
    await _attest("pipecat", "byok_llm_voice", "1.98")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    snapshot = _snapshot("pipecat", ref, call_id, 60).model_copy(update={"billing": billing})
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    qty, unit, meta = (await _usage(tenant_id, call_id))["platform_min"]
    assert unit is not None and (qty, unit) == (1, Decimal("3.15"))
    assert meta["voice_tier"] == "clear"
    assert await _apart(tenant_id, call_id) == []

    studio, call, ref = await _call_on("pipecat", "byok_llm_voice")
    spoken = _snapshot("pipecat", ref, call, 60).model_copy(update={"billing": ran_on("cartesia")})
    await pipeline._meter(studio, call, spoken)
    qty, unit, meta = (await _usage(studio, call))["platform_min"]
    assert (qty, unit, meta["voice_tier"]) == (1, Decimal("1.98"), "studio")


async def test_what_the_stand_in_said_is_sarvams_beside_gnanis_own(
    clean_prices: None, gnani_price: Decimal
) -> None:
    await _attest("pipecat", "byok_llm_voice", "2.90")
    tenant_id, call_id = await _metered(200, stand_in=400)
    assert [(row[0], row[2]) for row in await _apart(tenant_id, call_id)] == [
        ("gnani", Decimal("0.2")),
        ("sarvam", Decimal("0.4")),
    ]
    # The spend page counts each company's characters, not a sum of unlike "other" rows.
    async with tenant_session(tenant_id) as session:
        month = await period_attribution(session, tenant_id=tenant_id)
    units = {unit.unit_type: unit.qty for unit in month.by_unit}
    assert units["gnani_voice_kchars"] == Decimal("0.2")
    assert units["sarvam_voice_kchars"] == Decimal("0.4") and "other" not in units


async def test_an_unattested_price_is_no_cost_and_an_alarm_never_a_zero(
    clean_prices: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nobody(*_a: Any, **_kw: Any) -> None:
        return None

    alarms: list[str] = []
    monkeypatch.setattr(pipeline, "attested_cost", nobody)
    monkeypatch.setattr(pipeline, "alert", lambda _stage, code, **_: alarms.append(code))
    await _attest("pipecat", "studio", "3.90")
    tenant_id, call_id = await _metered(600)
    assert await _apart(tenant_id, call_id) == [("gnani", "kchars", Decimal("0.6"), None)]
    assert "backup_voice_unpriced" in alarms
    # The minute without a voice was not attested either, and is not quietly costed at Clear's.
    assert "engine_minute_rate_unattested" in alarms


async def test_the_published_price_is_shown_beside_the_attested_one_and_never_metered(
    gnani_price: Decimal,
) -> None:
    row = _cost_row(GNANI_VOICE_SUBJECT, None)
    assert (row.value, row.published, row.unit) == (None, "1.80", "inr_per_kchar")
    assert row.published_read_on == "2026-12-19" and row.published_source
    assert _cost_row("sarvam_voice_inr_kchar", None).published is None
    async with untenanted_session() as session:
        keys = await attested_rate_keys(session, engine="pipecat", at=datetime.now(UTC))
    assert GNANI_VOICE_SUBJECT in keys
    # The Clear floor is struck on Sarvam's voice, so it holds only while Gnani's is no dearer.
    sarvam = min(own_stack_costs.SARVAM_SPEECH_INR_PER_KCHAR.values())
    assert sarvam >= own_stack_costs.GNANI_SPEECH_INR_PER_KCHAR


async def test_what_is_still_missing_is_read_from_what_is_really_there(
    rows: CatalogueRows, switched_on: None, gnani_price: Decimal, clean_prices: None
) -> None:
    await _attest("pipecat", "studio", "3.90")
    await _attest("pipecat", "byok_llm_voice", "2.90")
    await gnani_row(rows, WOMAN)
    await gnani_row(rows, MAN, state="disabled")
    with on_engine("pipecat"):
        async with untenanted_session() as session:
            found = await gnani_offer.gnani_readiness(session)
    assert found.price_inr_per_kchar == gnani_price and found.minutes_attested
    assert found.voices_on == 1 and found.enabled
    assert found.missing == ["Tell clients about Gnani, then record it in Platform configuration."]
