"""What a stream address says about its call, and that it fits where it has to go.

FAILS IF: Exotel's address outgrows the 256 characters of parameters its Voicebot step carries,
a claim can be changed or made by anyone else, a key being rotated out stops opening calls, or
our API refuses a message from a newer call loop.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from apps.api.core.envelope import Kek, KekRing
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine.voice_records import call_ref
from apps.api.main import app
from apps.api.reliability import call_claims, engine_intake_keys
from apps.api.reliability.call_claims import (
    BODY_MAX,
    EXOTEL_QUERY_MAX,
    CallClaim,
    inbound_claim,
    placed_claim,
    read_claim,
    stream_address,
)
from apps.api.reliability.engine_intake_keys import sign_call_claim
from apps.api.worker import voice_service
from calevate_shared.config import Settings
from calevate_shared.voice_session import SESSIONS_PATH, CallReport, OpenSession, RefusedSession
from tests.own_loop_fakes import LOOP_SETTINGS

OURS = call_ref(uuid4(), uuid4())
#: A phone number at its longest: `+` and fifteen digits (E.164).
LONGEST_NUMBER = "+919876543210987"
EXOTEL_SID = "0123456789abcdef0123456789abcdef"
PLIVO_UUID = "78737f83-4660-490d-98e1-025dfe4b5c8f"


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)


def _longest_host() -> str:
    """The longest Pipecat Cloud name the setting takes, with nothing that needs escaping."""
    limit = next(
        m.max_length
        for m in Settings.model_fields["voice_worker_service_host"].metadata
        if hasattr(m, "max_length")
    )
    return "a" * (limit - 2) + ".b"


@pytest.mark.parametrize("host", ["", "longest"])
@pytest.mark.parametrize(
    "claim",
    [
        lambda: placed_claim(OURS),
        lambda: placed_claim(OURS, carrier_call_id=EXOTEL_SID),
        lambda: inbound_claim(EXOTEL_SID, from_number=LONGEST_NUMBER, to_number=LONGEST_NUMBER),
        lambda: inbound_claim(EXOTEL_SID, from_number="sip:" + "x" * 200, to_number="9" * 200),
    ],
    ids=["placed", "placed-named", "inbound", "inbound-with-a-strange-caller"],
)
def test_an_exotel_address_fits_the_parameters_exotel_carries(
    claim: Any, host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        get_settings(), "voice_worker_service_host", _longest_host() if host else ""
    )
    if host:
        monkeypatch.setattr(get_settings(), "voice_worker_runs_on", "pipecat_cloud")
    query = urlsplit(
        stream_address(get_settings(), "exotel", claim=claim(), sample_rate=8000)
    ).query
    assert len(query) < EXOTEL_QUERY_MAX, (len(query), query)
    assert len(parse_qs(query)) <= 3
    assert "%" not in query, "nothing a carrier's own decoding could change"


@pytest.mark.parametrize(
    "call", [EXOTEL_SID, PLIVO_UUID, PLIVO_UUID.upper(), "ex-9", "", "c" * 199]
)
def test_a_claim_comes_back_as_it_was_written(call: str) -> None:
    claim = placed_claim(OURS, carrier_call_id=call)
    held = read_claim(claim, sign_call_claim(claim))
    assert held is not None and held.fresh()
    assert (held.engine_call_id, held.carrier_call_id) == (OURS, call)
    claim = inbound_claim(call, from_number="09876500011", to_number=LONGEST_NUMBER)
    held = read_claim(claim, sign_call_claim(claim))
    assert held == CallClaim(
        held.written_at if held else 0, None, call, "09876500011", LONGEST_NUMBER
    )


def test_the_numbers_are_hidden_and_never_the_same_twice() -> None:
    one, two = (
        inbound_claim(EXOTEL_SID, from_number=LONGEST_NUMBER, to_number=LONGEST_NUMBER)
        for _ in range(2)
    )
    assert one != two
    assert LONGEST_NUMBER[1:].encode() not in base64.urlsafe_b64decode(one + "==")


def test_the_signature_is_at_least_128_bits_and_covers_every_byte() -> None:
    claim = inbound_claim(EXOTEL_SID, from_number="1", to_number="2")
    signature = sign_call_claim(claim)
    assert len(base64.urlsafe_b64decode(signature + "==")) * 8 >= 128
    for at in range(len(claim)):
        other = "A" if claim[at] != "A" else "B"
        assert read_claim(claim[:at] + other + claim[at + 1 :], signature) is None
    for wrong in ("", signature[:-1], signature[:10], "0" * 22):
        assert read_claim(claim, wrong) is None
    assert read_claim("", sign_call_claim("")) is None


@pytest.mark.parametrize("said", ["not a claim", "AQ", "", "Zm9vYmFy"])
def test_signed_nonsense_is_no_claim(said: str) -> None:
    """Our own signature over something this build cannot read, as after a rollback."""
    assert read_claim(said, sign_call_claim(said)) is None


def test_a_key_being_rotated_out_still_opens_the_calls_it_signed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old, new = Kek(1, b"o" * 32), Kek(2, b"n" * 32)

    def ring(active: Kek, *retired: Kek) -> None:
        held = KekRing(active=active, retired=retired)
        for module in (engine_intake_keys, call_claims):
            monkeypatch.setattr(module, "intake_ring", lambda: held)

    ring(old)
    claim = inbound_claim(EXOTEL_SID, from_number="+911", to_number="+912")
    signature = sign_call_claim(claim)
    ring(new, old)
    held = read_claim(claim, signature)
    assert held is not None and (held.from_number, held.to_number) == ("+911", "+912")
    ring(new)
    assert read_claim(claim, signature) is None


def _body(address: str) -> dict[str, str]:
    body = parse_qs(urlsplit(address).query)["body"][0]
    # Standard base64, as the generic endpoint documents it (`generic-websocket.md:64`), and
    # read back by the loop's own decoder too.
    assert base64.b64decode(body, validate=True) == base64.urlsafe_b64decode(body)
    return dict(json.loads(base64.b64decode(body)))


def test_on_our_own_server_plivo_streams_to_the_plivo_path_and_names_no_agent() -> None:
    address = stream_address(get_settings(), "plivo", claim=placed_claim(OURS))
    parts = urlsplit(address)
    assert (parts.netloc, parts.path) == ("loop.example.test", "/ws/plivo")
    assert "serviceHost" not in parse_qs(parts.query)
    claim = _body(address)
    assert read_claim(claim["c"], claim["s"]) is not None


def test_on_pipecat_cloud_plivo_streams_to_the_generic_endpoint_of_our_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "voice_worker_runs_on", "pipecat_cloud")
    monkeypatch.setattr(get_settings(), "voice_worker_service_host", "calevate-voice.org-1")
    monkeypatch.setattr(
        get_settings(), "voice_worker_stream_url", "wss://ap-south.api.pipecat.daily.co"
    )
    address = stream_address(get_settings(), "plivo", claim=placed_claim(OURS))
    parts = urlsplit(address)
    assert parts.netloc == "ap-south.api.pipecat.daily.co"
    assert parts.path == "/ws/generic/calevate-voice.org-1"
    assert set(parse_qs(parts.query)) == {"body"}
    assert set(_body(address)) == {"c", "s"}


def test_on_pipecat_cloud_exotel_streams_where_its_guide_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "voice_worker_runs_on", "pipecat_cloud")
    monkeypatch.setattr(get_settings(), "voice_worker_service_host", "calevate-voice.org-1")
    parts = urlsplit(stream_address(get_settings(), "exotel", claim=placed_claim(OURS)))
    assert parts.path == "/ws/exotel"
    assert parse_qs(parts.query)["serviceHost"] == ["calevate-voice.org-1"]


def test_pipecat_cloud_without_the_agents_name_streams_nowhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "voice_worker_runs_on", "pipecat_cloud")
    monkeypatch.setattr(get_settings(), "voice_worker_service_host", "")
    with pytest.raises(ProblemError) as raised:
        stream_address(get_settings(), "plivo", claim=placed_claim(OURS))
    assert raised.value.code == "voice_worker_not_configured"


def test_the_longest_claim_fits_the_documented_body() -> None:
    claim = inbound_claim(PLIVO_UUID, from_number=LONGEST_NUMBER, to_number=LONGEST_NUMBER)
    held = json.dumps({"c": claim, "s": sign_call_claim(claim)}, separators=(",", ":"))
    assert len(held.encode()) <= BODY_MAX


# --- a newer loop ------------------------------------------------------------------------------


@pytest.fixture
def taken(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    """The service behind the routes, answering with what it was given."""
    held: list[Any] = []

    async def open_session(request: OpenSession) -> RefusedSession:
        held.append(request)
        return RefusedSession(reason="call_unknown")

    async def record_report(ref: str, report: CallReport) -> None:
        held.append(report)

    monkeypatch.setattr(voice_service, "open_session", open_session)
    monkeypatch.setattr(voice_service, "record_report", record_report)
    yield held


async def _post(path: str, body: Any) -> httpx.Response:
    token = LOOP_SETTINGS["voice_worker_api_token"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as http:
        return await http.post(
            f"{SESSIONS_PATH}/{path}", json=body, headers={"Authorization": f"Bearer {token}"}
        )


async def test_what_a_newer_loop_adds_costs_no_call_and_no_report(taken: list[Any]) -> None:
    opening = {"carrier": "plivo", "carrier_call_id": "c", "codec": "opus"}
    assert (await _post("open", opening)).json()["reason"] == "call_unknown"
    moment = "2026-12-03T10:00:00+05:30"
    report = {
        "engine_call_id": OURS,
        "carrier_call_id": "c",
        "end_reason": "caller_hung_up",
        "answered_at": moment,
        "ended_at": moment,
        "prompt_sha256": "x",
        "mood": "kind",
        "turns": [{"speaker": "agent", "text": "Hello.", "start_ms": 0, "confidence": 0.9}],
        "spend": {"heard_seconds": 1.5, "spoken_characters": 6, "smiles": 2},
    }
    assert (await _post(f"{OURS}/end", report)).status_code == 200
    assert taken[0].carrier_call_id == "c"
    assert taken[1].turns[0].text == "Hello." and taken[1].spend.heard_seconds == 1.5


async def test_a_report_that_is_wrong_is_still_refused(taken: list[Any]) -> None:
    assert (await _post(f"{OURS}/end", {"engine_call_id": OURS})).status_code == 422
    assert (await _post("open", {"carrier": "pigeon", "carrier_call_id": "c"})).status_code == 422
    assert not taken
