"""What Plivo says ended a call, read in the order its fields mean most: its own cause name, the
name its code stands for, then the raw telephony cause (`engine/carriers._plivo_cause`).

Field names: the hangup URL's `HangupCauseName`, `HangupCauseCode`
(`own-loop-findings/2026-12-02/plivo/account_api_application.md`, "Hangup URL Parameters") and
the raw `HangupCause` with values such as `USER_BUSY` (https://www.plivo.com/docs/voice/xml/
overview.md, read 18 Dec 2026); codes from `voice_troubleshooting_hangup-causes.md`."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from apps.api.core.settings import get_settings
from apps.api.engine.carriers import (
    PlivoCarrier,
    lines_were_full,
    read_event,
    refused_for_our_account,
)
from tests.own_loop_fakes import LOOP_SETTINGS
from whyb_shared.events import CallStatus


@pytest.fixture(autouse=True)
def _plivo_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)


def _hung_up(**fields: str) -> dict[str, str]:
    return {"CallUUID": "c-1", "CallStatus": "completed", **fields}


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        # A code beside a raw cause: the code says what happened.
        ({"HangupCause": "NORMAL_CLEARING", "HangupCauseCode": "3010"}, "busy"),
        ({"HangupCause": "NORMAL_CLEARING", "HangupCauseCode": "2070"}, "failed"),
        ({"HangupCause": "NORMAL_CLEARING", "HangupCauseCode": "6010"}, "no_answer"),
        # The raw cause alone.
        ({"HangupCause": "USER_BUSY"}, "busy"),
        ({"HangupCause": "CALL_REJECTED"}, "busy"),
        ({"HangupCause": "UNALLOCATED_NUMBER"}, "failed"),
        ({"HangupCause": "NETWORK_OUT_OF_ORDER"}, "failed"),
        ({"HangupCause": "NO_ANSWER"}, "no_answer"),
        # The name wins over both.
        (
            {"HangupCauseName": "Busy Line", "HangupCauseCode": "3010", "HangupCause": "X"},
            "busy",
        ),
    ],
)
def test_an_unanswered_calls_cause_is_read_name_then_code_then_raw(
    fields: dict[str, str], status: CallStatus
) -> None:
    event = read_event("plivo", _hung_up(**fields))
    assert event is not None and event.status == status


def test_lines_full_and_our_account_are_told_by_the_code_beside_a_raw_cause() -> None:
    full = read_event("plivo", _hung_up(HangupCause="NORMAL_CLEARING", HangupCauseCode="5030"))
    assert full is not None and lines_were_full("plivo", full.cause)
    broke = read_event("plivo", _hung_up(HangupCause="CALL_REJECTED", HangupCauseCode="1010"))
    assert broke is not None and refused_for_our_account("plivo", broke.cause)


async def test_a_call_record_with_only_a_cause_code_is_read_by_it() -> None:
    record: dict[str, Any] = {
        "call_uuid": "c-1",
        "call_duration": 0,
        "answer_time": None,
        "end_time": "2026-12-18 10:00:05+05:30",
        "hangup_cause_code": 3010,
    }
    plivo = PlivoCarrier(
        httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=record)),
            base_url="https://carrier.test",
        )
    )
    stated = await plivo.call("c-1")
    assert stated is not None
    assert stated.status == "busy"
    assert stated.cause == "Busy Line"
