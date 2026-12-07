"""The Bolna adapter against what Bolna's reference says of each route it uses (D-1097).

Pages are under `bolna-findings/snapshots/2026-12-02/pages/docs/`. `bolna_adapter_test.py` is
the adapter's behaviour; this file is where it once read a route differently from the page.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine import bolna
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.worker import engine_lookups
from calevate_shared.engine import AgentConfig, CallContext, RecallOutcome
from calevate_shared.engine_scope import named_handle, vendor_id
from tests.engine_subjects.bolna import BolnaDouble, over

CALL_REF = "0199a0b0-0000-7000-8000-0000000000aa"


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        monkeypatch.setattr(get_settings(), name, f"{name}-value")
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", "https://api.calevate.example")
    yield


def _cfg(**changes: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "tenant_id": "0199a0b0-0000-7000-8000-000000000001",
        "agent_id": "0199a0b0-0000-7000-8000-000000000002",
        "name": "Varsha",
        "business": "Sunrise",
        "direction": "both",
        "language_primary": "te-IN",
        "system_prompt": "Greet {{lead_name}}.",
        "opening_line": "",
        "engine_voice_id": "sarvam-v3-priya",
        "webhook_url": "https://hooks.calevate.example/hooks/v1/engine/bolna",
    }
    return AgentConfig(**{**values, **changes})


def _seen(
    vendor: BolnaDouble, before: Callable[[httpx.Request], httpx.Response | None]
) -> Callable[[httpx.Request], httpx.Response]:
    """The double, behind a hand that may answer a request first."""

    def handler(request: httpx.Request) -> httpx.Response:
        return before(request) or vendor(request)

    return handler


# --- stopping a call: `calls/stop_call.md` ---------------------------------------------


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        ("queued", RecallOutcome.PREVENTED),
        ("scheduled", RecallOutcome.PREVENTED),
        ("initiated", RecallOutcome.ALREADY_RUNNING),
        ("ringing", RecallOutcome.ALREADY_RUNNING),
        ("no-answer", RecallOutcome.ALREADY_RUNNING),
        ("balance-low", RecallOutcome.UNKNOWN),
        ("canceled", RecallOutcome.UNKNOWN),
    ],
)
async def test_only_a_call_still_waiting_to_be_dialled_is_asked_to_stop(
    status: str, outcome: RecallOutcome
) -> None:
    """The route cancels "pending calls before they are executed". A ringing call asked
    anyway is refused, and the DNC recall then reports a dial it could have named as rung
    as one it could not ask about."""
    vendor = BolnaDouble()
    vendor.live = True
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    ours = CallContext(call_id=CALL_REF, from_e164="+918035739222", opening="Hello.")
    handle = await engine.start_outbound_call(ref, "+919876543210", ours)
    vendor.executions[vendor_id(handle)]["status"] = status
    assert await engine.end_call(handle) is outcome
    asked = vendor.sent("POST", f"/call/{vendor_id(handle)}/stop")
    assert len(asked) == (1 if outcome is RecallOutcome.PREVENTED else 0)


# --- what a dial carries: `prompting/using-context.md` --------------------------------


async def test_a_list_column_named_as_a_variable_bolna_fills_is_not_sent() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    columns = {"Execution ID": "row-7", "Agent ID": "a-9", "To Number": "+910", "Village": "Kodur"}
    await engine.start_outbound_call(
        ref,
        "+919876543210",
        CallContext(
            call_id=CALL_REF, from_e164="+918035739222", opening="Hello.", contact_details=columns
        ),
    )
    (body,) = vendor.sent("POST", "/call")
    sent = body["user_data"]
    assert not {"execution_id", "agent_id", "to_number"} & set(sent)
    assert sent["village"] == "Kodur"
    assert sent["timezone"] == "Asia/Kolkata"


def test_a_caller_lookup_answers_no_variable_bolna_fills() -> None:
    answered = engine_lookups._bolna_body({"execution_id": "row-7", "village": "Kodur"})
    told = answered.body.decode()
    assert '"execution_id"' not in told and '"village":"Kodur"' in told


# --- listing a call: `executions/get_executions.md` ------------------------------------


async def test_a_listing_is_bounded_in_the_form_the_page_gives() -> None:
    """The page: "Dates must be in UTC ISO 8601 format (e.g. `2026-06-07T00:00:00.000Z`)"."""
    vendor = BolnaDouble()
    bounds: list[str] = []

    def note(request: httpx.Request) -> None:
        if request.url.path.endswith("/executions"):
            bounds.extend(request.url.params[name] for name in ("from", "to"))

    engine = over(_seen(vendor, note))
    await engine.create_agent(_cfg())
    since = datetime(2026, 12, 1, 5, 30, 1, 123456, tzinfo=UTC) - timedelta(days=9)
    listing = await engine.list_executions(since=since)
    assert listing.complete
    assert bounds[0] == "2026-11-22T05:30:01.123Z"
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", one) for one in bounds)
    # No gap between one window and the next, and none longer than seven days.
    pairs = list(zip(bounds[::2], bounds[1::2], strict=True))
    for (_start, end), (start, _end) in pairwise(pairs):
        assert start <= end
    for start, end in pairs:
        gap = datetime.fromisoformat(end) - datetime.fromisoformat(start)
        assert gap <= timedelta(days=7)


async def test_a_call_made_in_the_last_millisecond_of_a_listing_is_in_it() -> None:
    """The page's bounds hold milliseconds and a call's `created_at` microseconds, so a bound
    cut down would leave out a dial made just before the search for it, which then reads as
    a call nobody placed."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    handle = await engine.start_outbound_call(
        ref, "+919876543210", CallContext(call_id=CALL_REF, from_e164="+918035739222", opening="Hi")
    )
    made = datetime(2026, 12, 2, 10, 0, 0, 123456, tzinfo=UTC)
    vendor.executions[vendor_id(handle)]["created_at"] = made.isoformat()
    listed = await engine._executions(vendor_id(ref), made - timedelta(minutes=1), made)
    assert [row["id"] for row in listed.rows] == [vendor_id(handle)]


# --- saving while a save is in progress: `agent/v2/versions/create.md` -----------------


def _busy_first(times: int) -> Callable[[httpx.Request], httpx.Response | None]:
    left = [times]

    def answer(request: httpx.Request) -> httpx.Response | None:
        if request.method == "POST" and request.url.path.endswith("/versions") and left[0]:
            left[0] -= 1
            return httpx.Response(
                409, json={"message": "Agent is currently being updated. Please retry."}
            )
        return None

    return answer


async def test_a_version_saved_while_its_agent_is_still_being_saved_is_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bolna, "_BUSY_WAITS_S", (0.0, 0.0, 0.0))
    vendor = BolnaDouble()
    ref = await over(_seen(vendor, _busy_first(2))).create_agent(_cfg())
    assert vendor.placed(vendor_id(ref))


async def test_a_save_that_stays_busy_is_refused_and_leaves_no_agent_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bolna, "_BUSY_WAITS_S", (0.0, 0.0))
    vendor = BolnaDouble()
    with pytest.raises(EngineRejectedError) as refused:
        await over(_seen(vendor, _busy_first(3))).create_agent(_cfg())
    assert refused.value.vendor_status == 409
    assert vendor.agents == {}


# --- numbers: `phone-numbers/get_all.md`, `trunks/list.md` ------------------------------


async def test_a_whatsapp_number_is_not_taken_for_a_phone_line() -> None:
    vendor = BolnaDouble()
    vendor.numbers["0d1f6c7e-0000-4000-8000-0000000000bb"] = {
        "id": "0d1f6c7e-0000-4000-8000-0000000000bb",
        "phone_number": "+918035739333",
        "agent_id": None,
        "price": "$0.0",
        "telephony_provider": "whatsapp",
        "rented": False,
    }
    listed = await over(vendor).list_engine_numbers()
    assert [row.e164 for row in listed] == ["+918035739222"]


async def test_a_deleted_trunk_number_is_not_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "trunk")

    def vendor(request: httpx.Request) -> httpx.Response:
        numbers = [
            {"id": "n-1", "e164": "+918035739222", "agent_id": None, "is_deleted": False},
            {"id": "n-2", "e164": "+918035739223", "agent_id": None, "is_deleted": True},
        ]
        return httpx.Response(200, json={"trunks": [{"preset": "plivo", "numbers": numbers}]})

    listed = await over(vendor).list_engine_numbers()
    assert [row.engine_number_ref for row in listed] == [named_handle("bolna", "trunk-n-1")]


# --- voices: `voice/get_providers.md` ------------------------------------------------


async def test_a_provider_listed_as_not_speaking_the_language_offers_no_voice() -> None:
    """Every provider is listed whatever the language asked; `is_supported` says which speak
    it, and a voice of one that does not would fail on the call rather than at publish."""
    vendor = BolnaDouble()
    vendor.unspoken = {"te": ("sarvam",)}
    with pytest.raises(ProblemError) as refused:
        await over(vendor).create_agent(_cfg())
    assert refused.value.code == "engine_voice_not_in_catalogue"
    assert vendor.agents == {}
