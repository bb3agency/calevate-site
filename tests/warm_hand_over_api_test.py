"""Which hand-over our API asks the phone company for: the plain transfer unless an operator named
the business, and then the warm one carrying who is calling and why (`worker/voice_service`)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from apps.api.agents.handoff import whisper_words
from apps.api.core.settings import get_settings
from apps.api.engine import plivo_mpc
from apps.api.engine.vendor_http import EngineRejectedError
from calevate_shared import spoken_lines
from calevate_shared.voice_session import SESSIONS_PATH
from tests.own_call_loop_test import STAFF, Place, _somebody_on_duty, make_place, rings
from tests.own_call_loop_test import carrier as carrier
from tests.own_call_loop_test import loop as loop
from tests.own_loop_fakes import FakeCarrier


@pytest.fixture
async def place(carrier: FakeCarrier) -> Place:
    return await make_place()


@pytest.fixture
def warm_asked(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def put_through(line: Any, carrier_call_id: str, **asked: Any) -> None:
        seen.append({"carrier_call_id": carrier_call_id, **asked})

    monkeypatch.setattr(plivo_mpc, "put_through", put_through)
    return seen


async def test_a_business_nobody_named_gets_the_plain_transfer(
    place: Place,
    loop: httpx.AsyncClient,
    carrier: FakeCarrier,
    warm_asked: list[dict[str, Any]],
) -> None:
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    answer = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over", json={"reason": "A refund."})
    assert answer.status_code == 200, answer.text
    assert carrier.handed_over == [
        {"id": opened["_carrier_call_id"], "ref": handle, "to": STAFF, "from": place.e164}
    ]
    assert warm_asked == []


async def test_a_named_business_gets_the_warm_one_with_the_agents_reason(
    place: Place,
    loop: httpx.AsyncClient,
    carrier: FakeCarrier,
    warm_asked: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "warm_hand_over_tenant_ids", str(place.tenant))
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    reason = "Wants to move the delivery to Friday"
    answer = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over", json={"reason": reason})
    assert answer.status_code == 200, answer.text
    assert carrier.handed_over == []
    [asked] = warm_asked
    assert asked["carrier_call_id"] == opened["_carrier_call_id"]
    assert (asked["ref"], asked["to"], asked["caller_id"], asked["number"]) == (
        handle,
        STAFF,
        place.e164,
        1,
    )
    assert f"{reason}." in asked["whisper"] and "Press 1" in asked["whisper"]
    # Asked again while it is under way: the same hand-over, not a second.
    again = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    assert again.status_code == 200 and len(warm_asked) == 1


async def test_a_loop_that_sends_no_reason_is_still_put_through(
    place: Place,
    loop: httpx.AsyncClient,
    carrier: FakeCarrier,
    warm_asked: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "warm_hand_over_tenant_ids", str(place.tenant))
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    answer = await loop.post(f"{SESSIONS_PATH}/{opened['engine_call_id']}/hand-over")
    assert answer.status_code == 200, answer.text
    [asked] = warm_asked
    template = spoken_lines.lines("whisper")["en-IN"]
    assert asked["whisper"] == template.format(about="", key="1")


async def test_a_caller_moved_by_a_request_nobody_answered_still_has_the_person_rung(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They are in the room already. Told "connecting" with nobody rung, they would wait there in
    silence with nothing to end it."""
    monkeypatch.setattr(get_settings(), "warm_hand_over_tenant_ids", str(place.tenant))
    rung: list[dict[str, Any]] = []

    async def unanswered(*args: Any, **kwargs: Any) -> None:
        raise EngineRejectedError(status=502)

    async def ring(line: Any, carrier_call_id: str, **asked: Any) -> None:
        rung.append({"carrier_call_id": carrier_call_id, **asked})

    monkeypatch.setattr(plivo_mpc, "put_through", unanswered)
    monkeypatch.setattr(plivo_mpc, "ring_person", ring)
    carrier.off_stream = True
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")).status_code == 200
    [asked] = rung
    assert asked["carrier_call_id"] == opened["_carrier_call_id"]
    assert (asked["ref"], asked["to"], asked["caller_id"], asked["number"]) == (
        handle,
        STAFF,
        place.e164,
        1,
    )


def test_the_whisper_names_the_caller_and_keeps_what_they_said_out_of_it() -> None:
    said = whisper_words(
        name="Ravi Kumar",
        reason="Wants a refund, my card is 4111 1111 1111 1111",
        accept_key="5",
    )
    assert "The caller is Ravi Kumar." in said
    assert "Wants a refund" in said and "4111" not in said
    assert said.endswith("Press 5 to take the call.")
    assert whisper_words(name="", reason="Needs a plumber today!", accept_key="1").count("!") == 1
