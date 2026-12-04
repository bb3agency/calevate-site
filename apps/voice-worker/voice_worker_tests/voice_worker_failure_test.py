"""What a caller hears when something behind the call breaks: never nothing, and the line always
closes with its reason."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
import websockets
from calevate_shared import voice_lines

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, start_stand
from voice_worker_tests.doubles import Reply

OUR_SECRET = {"Authorization": f"Bearer {'t' * 32}"}
SAY_AGAIN = voice_lines.said("say_again", "te-IN").text
TROUBLE = voice_lines.said("trouble", "te-IN").text


async def test_a_stalled_answer_is_asked_for_again(stand: Stand) -> None:
    key, call = stand.call(
        Reply(["Never heard."], wait_s=30), "We are open.", words=("are you open",)
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    asked = time.monotonic()
    await phone.until_agent_speaks(8.0)
    assert 3.0 < time.monotonic() - asked < 5.5
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "We are open."]
    assert report["failed_provider"] == "", "the caller was answered"


async def test_a_model_that_errors_or_says_nothing_is_tried_twice_and_owned_up_to(
    stand: Stand,
) -> None:
    key, call = stand.call(
        Reply(status=503),
        Reply([""]),
        "It is open now.",
        words=("are you open", "are you open"),
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops()
    assert len(call.asked) == 2
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, SAY_AGAIN, "It is open now."]
    assert report["failed_provider"] == "thinking"
    assert report["end_reason"] == "caller_hung_up"


async def test_a_model_that_stays_down_ends_the_call(stand: Stand) -> None:
    key, call = stand.call(*[Reply(status=503)] * 4, words=("are you open", "are you open"))
    phone = await stand.phone(key)
    for _ in range(2):
        await phone.until_agent_stops()
        phone.say(0.6)
    await asyncio.wait_for(phone.closed.wait(), 15)
    report = await report_of(call)
    assert report["end_reason"] == "provider_failed"
    assert report["failed_provider"] == "thinking"
    assert said_by(report, "agent") == [OPENING, SAY_AGAIN, TROUBLE]


async def test_what_is_said_while_the_hearing_reconnects_is_heard(stand: Stand) -> None:
    key, call = stand.call("Nine to six.", words=("lost", "when are you open"))
    call.drop_hearing = 1
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(1.2)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert call.hearing_sockets == 2
    assert said_by(report, "caller") == ["when are you open"]
    assert said_by(report, "agent")[-1] == "Nine to six."


async def test_a_caller_who_cannot_be_heard_is_told_and_let_go(stand: Stand) -> None:
    key, call = stand.call()
    call.refuse_hearing = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert (report["end_reason"], report["failed_provider"]) == ("provider_failed", "hearing")
    assert said_by(report, "agent")[-1].endswith(TROUBLE)


@pytest.mark.parametrize(("voice", "how"), [("sarvam", "drop"), ("cartesia", "silent")])
async def test_speech_the_voice_lost_is_said_again(stand: Stand, voice: str, how: str) -> None:
    key, call = stand.call("Nine to six.", words=("when are you open",), voice=voice)
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    call.drop_speech, call.silent_speech = (1, 0) if how == "drop" else (0, 1)
    phone.say(0.6)
    await phone.until_agent_speaks(8.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "Nine to six."]
    assert len(call.spoken) == 3, "both tries are billed"
    assert report["spend"]["spoken_characters"] == sum(map(len, call.spoken))


@pytest.mark.parametrize("voice", ["sarvam", "cartesia"])
async def test_a_dead_voice_still_gets_its_last_line_said(stand: Stand, voice: str) -> None:
    key, call = stand.call(voice=voice)
    call.refuse_speech = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert (report["end_reason"], report["failed_provider"]) == ("provider_failed", "speaking")
    assert call.spoken_http == [TROUBLE]
    assert said_by(report, "agent") == [TROUBLE]
    assert phone.heard_seconds > 1


async def test_nothing_can_speak_and_the_line_still_closes(stand: Stand) -> None:
    key, call = stand.call()
    call.refuse_speech = call.refuse_speech_http = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert report["failed_provider"] == "speaking" and not phone.received


async def test_a_call_that_breaks_leaves_the_others_alone(stand: Stand) -> None:
    good, well = stand.call("Still here.", words=("are you there",))
    phone = await stand.phone(good)
    # A voice this build cannot make: the second call fails while it is being put together.
    bad, broken = stand.call(voice="cartesia", keys={"cartesia": None})
    # It is let go at once, and not when our API has taken the report.
    broken.report_failures = 4
    other = await stand.phone(bad)
    await asyncio.wait_for(other.closed.wait(), 10)
    assert not broken.reports
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert said_by(await report_of(well), "agent")[-1] == "Still here."
    assert (await report_of(broken))["end_reason"] == "provider_failed"


async def test_exotels_stop_ends_the_call_with_the_socket_open(stand: Stand) -> None:
    key, call = stand.call()
    phone = await stand.phone(key, "exotel")
    await phone.until_agent_stops()
    await phone.stop_message()
    await asyncio.wait_for(phone.closed.wait(), 5)
    assert (await report_of(call))["end_reason"] == "caller_hung_up"


async def test_the_report_is_tried_until_the_api_takes_it(stand: Stand) -> None:
    key, call = stand.call()
    call.report_failures = 2
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert (await report_of(call))["end_reason"] == "caller_hung_up"


async def test_a_stranger_and_a_refused_call_are_let_go(stand: Stand) -> None:
    key, call = stand.call()
    forged = await stand.phone(key, query="body=bm90LWpzb24")
    await asyncio.wait_for(forged.closed.wait(), 5)
    unknown = await stand.phone("nobody")
    await asyncio.wait_for(unknown.closed.wait(), 5)
    refused, world = stand.call()
    world.session = {"refused": True, "reason": "no_credit"}
    phone = await stand.phone(refused)
    await asyncio.wait_for(phone.closed.wait(), 5)
    assert not phone.received and not call.reports and not world.reports
    assert stand.board.sockets == 0


async def test_a_full_process_refuses_the_next_call_and_says_so() -> None:
    stand, running = await start_stand(max_calls=1)
    health = stand.address.replace("ws", "http") + "/healthz"
    try:
        key, _ = stand.call()
        phone = await stand.phone(key)
        await phone.until_agent_speaks()
        async with httpx.AsyncClient() as http:
            # How many are on is nobody's business but ours.
            assert (await http.get(health)).json() == {"status": "ok", "api": "ok"}
            wrong = {"Authorization": "Bearer guess"}
            assert "calls" not in (await http.get(health, headers=wrong)).json()
            facts = (await http.get(health, headers=OUR_SECRET)).json()
        assert (facts["calls"], facts["full"], facts["status"]) == (1, True, "ok")
        second, world = stand.call()
        with pytest.raises(Exception, match="403"):
            await stand.phone(second)
        assert not world.opened
        await phone.hang_up()
        await asyncio.sleep(1)
        third, _ = stand.call()
        await (await stand.phone(third)).until_agent_speaks()
    finally:
        for phone in stand.phones[:1] + stand.phones[2:]:
            await phone.hang_up()
        for server, task in reversed(running):
            server.should_exit = True
            await task


async def test_strangers_on_the_address_take_no_callers_place() -> None:
    stand, running = await start_stand(max_calls=1)
    strangers = []
    try:
        for _ in range(3):
            strangers.append(await websockets.connect(f"{stand.address}/ws/plivo"))
        assert not stand.board.full
        key, _ = stand.call()
        await (await stand.phone(key)).until_agent_speaks()
        assert stand.board.full
    finally:
        for stranger in strangers:
            await stranger.close()
        for phone in stand.phones:
            await phone.hang_up()
        for server, task in reversed(running):
            server.should_exit = True
            await task


async def test_stopping_lets_calls_finish_and_delivers_their_reports() -> None:
    stand, running = await start_stand(drain_seconds=3)
    (behind, behind_task), (server, server_task) = running
    ending, one = stand.call()
    staying, two = stand.call()
    first, second = await stand.phone(ending), await stand.phone(staying)
    await asyncio.gather(first.until_agent_stops(), second.until_agent_stops())
    server.handle_exit(15, None)
    await asyncio.sleep(0.1)
    async with httpx.AsyncClient() as http:
        assert (await http.get(stand.address.replace("ws", "http") + "/healthz")).status_code == 503
    with pytest.raises(Exception, match="403"):
        await stand.phone(stand.call()[0])
    assert not second.closed.is_set(), "a call is not cut off by a deploy"
    await first.hang_up()
    await asyncio.wait_for(server_task, 25)
    assert (await report_of(one))["end_reason"] == "caller_hung_up"
    report = await report_of(two)
    assert report["end_reason"] == "shut_down"
    assert said_by(report, "agent")[-1].endswith(TROUBLE)
    behind.should_exit = True
    await behind_task
