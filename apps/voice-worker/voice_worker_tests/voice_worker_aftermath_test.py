"""What a call that went wrong tells our API, and what its caller gets (D-1144)."""

from __future__ import annotations

import asyncio

import pytest
from voice_worker import call as call_module

from voice_worker_tests.conftest import OPENING, Stand, report_of


async def test_a_studio_voice_that_fails_leaves_why_the_stand_in_spoke(stand: Stand) -> None:
    key, call = stand.call(voice="cartesia", loop={"voice_failover": True})
    call.refuse_studio = True
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert report["spend"]["stand_in_characters"] >= len(OPENING)
    assert report["stand_in_why"] and report["failed_provider"] == ""
    assert report["agent_spoke"] is True and report["broke"] == ""


async def test_a_call_that_cannot_be_put_together_says_so_before_its_stream_closes(
    stand: Stand,
) -> None:
    bad, broken = stand.call(voice="cartesia", keys={"cartesia": None})
    phone = await stand.phone(bad)
    await asyncio.wait_for(phone.closed.wait(), 5)
    assert broken.unbegun == 1 and not broken.left
    report = await report_of(broken)
    assert report["broke"] and report["agent_spoke"] is False and report["cut_off"] is True


async def test_a_set_up_that_hangs_is_named(stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_module, "_SETUP_S", 0.3)

    async def hangs(_self: object, _setup: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(call_module.Mouth, "setup", hangs)
    key, call = stand.call()
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 20)
    report = await report_of(call)
    assert (report["end_reason"], report["broke"]) == ("provider_failed", "setup_timeout")


@pytest.mark.parametrize("names", [[], [["ప్రాబ్లమ్", "ప్రాబ్లెమ్"]]])
async def test_a_voice_that_only_apologised_has_not_spoken(
    stand: Stand, names: list[list[str]]
) -> None:
    """Also when the apology holds a name said another way than it is written (D-1143)."""
    key, call = stand.call(said_names=names)
    call.refuse_speech = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert report["turns"] and report["agent_spoke"] is False and not call.unbegun


async def test_a_call_says_whether_it_could_look_something_up(stand: Stand) -> None:
    key, call = stand.call()
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert (await report_of(call))["could_look_up"] in (True, False)
