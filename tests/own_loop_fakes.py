"""What `ENGINE=pipecat` is proved against (D-1097): a phone company that accepts every dial, a
deployment with every key it needs, and what the loop says about one ordinary call."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl
from uuid import UUID

from apps.api.core import settings as settings_module
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import carriers, pipecat
from apps.api.engine import voice_records as records
from apps.api.reliability.loop_reading import LoopReading, LoopStanding
from calevate_shared.engine import AvailableNumber, NumberSearch, NumberSpec, ProvisionedNumber
from calevate_shared.plivo_signature import MAIN_SIGNATURE_HEADER, NONCE_HEADER, SIGNATURE_HEADER
from calevate_shared.plivo_signature import signature as plivo_signature
from calevate_shared.voice_session import CallReport, CallSpend, ReportedTurn, TurnTiming
from sqlalchemy import text

LOOP_SETTINGS: dict[str, Any] = {
    "carrier": "plivo",
    "plivo_auth_id": "MATEST",
    "plivo_auth_token": "t" * 40,
    "sarvam_voice_api_key": "sk_sarvam_test",
    "gemini_api_key": "gemini-test",
    "cartesia_api_key": "sk_car_test",
    "voice_worker_api_token": "w" * 40,
    "voice_worker_stream_url": "wss://loop.example.test",
    "webhook_base_url": "https://hooks.example.test",
}


async def plivo_holds_the_test_token() -> tuple[str, ...]:
    """What `carrier_routes.plivo_tokens` is replaced by where a test is not about how the token
    reaches voice-runtime (`tests/plivo_callback_signature_test.py` is)."""
    return (LOOP_SETTINGS["plivo_auth_token"],)


def plivo_headers(
    url: str,
    *,
    method: str = "POST",
    params: dict[str, str] | None = None,
    token: str | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Plivo's headers on a request to `url`, the address as we wrote it."""
    nonce = nonce or uuid.uuid4().hex
    made = plivo_signature(
        token or LOOP_SETTINGS["plivo_auth_token"], method, url, nonce, params or None
    )
    return {SIGNATURE_HEADER: made, MAIN_SIGNATURE_HEADER: made, NONCE_HEADER: nonce}


async def sign_as_plivo(request: Any) -> None:
    """An `httpx` request hook: sign every request to a Plivo route as Plivo does, over the address
    `webhook_base_url` names rather than the test client's own."""
    path = request.url.raw_path.decode()
    if "/plivo/" not in request.url.path or NONCE_HEADER in request.headers:
        return
    url = get_settings().webhook_base_url.rstrip("/") + path
    params = None
    if request.method != "GET":
        params = {}
        for name, value in parse_qsl(request.content.decode(), keep_blank_values=True):
            params.setdefault(name, value)
    request.headers.update(plivo_headers(url, method=request.method, params=params))


def loop_says(
    standing: LoopStanding, *, calls: int = 0, max_calls: int = 10
) -> Callable[[Any], Awaitable[LoopReading]]:
    """What `pipecat.loop_reading` is replaced by: no test has a loop to ask."""

    async def said(_cfg: Any) -> LoopReading:
        return LoopReading(standing, calls=calls, max_calls=max_calls)

    return said


class FakeCarrier(carriers.PlivoCarrier):
    """Accepts everything and remembers it."""

    def __init__(self) -> None:
        super().__init__()
        self.dials: list[dict[str, Any]] = []
        self.hung_up: list[str] = []
        self.handed_over: list[dict[str, Any]] = []
        self.answering: dict[str, bool] = {}
        self.said: dict[str, carriers.CarrierEvent] = {}
        self.refuse: Exception | None = None
        #: What it says of a transfer it did not answer for.
        self.off_stream = False

    def ready(self) -> bool:
        return True

    async def dial(
        self, *, to: str, caller_id: str, ref: str, time_limit_s: int, movable: bool
    ) -> str:
        if self.refuse is not None:
            raise self.refuse
        self.dials.append(
            {"to": to, "caller_id": caller_id, "ref": ref, "time_limit_s": time_limit_s}
        )
        return f"plivo-{uuid.uuid4()}"

    async def hang_up(self, carrier_call_id: str) -> bool:
        self.hung_up.append(carrier_call_id)
        return True

    async def hand_over(
        self, carrier_call_id: str, *, ref: str, to: str, caller_id: str, number: int
    ) -> None:
        if self.refuse is not None:
            raise self.refuse
        self.handed_over.append({"id": carrier_call_id, "ref": ref, "to": to, "from": caller_id})

    async def left_our_stream(self, carrier_call_id: str) -> bool:
        return self.off_stream

    async def number_record(self, e164: str) -> tuple[str | None, str | None]:
        """Every number here is on our main account, so calls are never moved to a sub-account."""
        return None, None

    async def call(self, carrier_call_id: str) -> carriers.CarrierEvent | None:
        return self.said.get(carrier_call_id)

    async def ping(self) -> None:
        if self.refuse is not None:
            raise self.refuse

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        return [AvailableNumber(e164="+918000000001", provider="plivo")]

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber:
        assert spec.e164 is not None
        return ProvisionedNumber(
            e164=spec.e164, provider="plivo", engine_number_ref=spec.e164.lstrip("+")
        )

    async def release(self, e164: str, ref: str) -> None:
        self.answering.pop(e164, None)

    async def numbers(self) -> Sequence[ProvisionedNumber]:
        return [
            ProvisionedNumber(e164=e164, provider="plivo", engine_number_ref=e164.lstrip("+"))
            for e164 in self.answering
        ]

    async def answer_here(self, e164: str, ref: str, *, on: bool) -> None:
        self.answering[e164] = on


@contextmanager
def configured(carrier: carriers.Carrier, **more: Any) -> Iterator[None]:
    """This deployment, for the length of the block: settings and phone company both."""
    cfg = get_settings().model_copy(update={**LOOP_SETTINGS, **more})
    token = settings_module._pinned.set(cfg)
    before = dict(carriers._CARRIERS)
    carriers.install_carrier(carrier)
    asked, pipecat.loop_reading = pipecat.loop_reading, loop_says("takes_calls")
    try:
        yield
    finally:
        pipecat.loop_reading = asked
        carriers._CARRIERS.clear()
        carriers._CARRIERS.update(before)
        settings_module._pinned.reset(token)


def a_report(row: records.CallRow, *, prompt_sha256: str = "", **more: Any) -> CallReport:
    """What the loop says about one ordinary call."""
    ended = datetime.now(UTC)
    return CallReport(
        **{
            "engine_call_id": row.ref,
            "carrier_call_id": row.carrier_call_id or "",
            "end_reason": "caller_hung_up",
            "answered_at": ended - timedelta(seconds=42),
            "ended_at": ended,
            "prompt_sha256": prompt_sha256 or row.prompt_sha256 or "",
            "turns": [
                ReportedTurn(speaker="agent", text="Namaskaram.", start_ms=0, end_ms=900),
                ReportedTurn(speaker="caller", text="Appointment kavali.", start_ms=1200),
            ],
            "timings": [
                TurnTiming(turn=0, first_token_ms=420, first_audio_ms=900),
                TurnTiming(turn=1, first_token_ms=500, first_audio_ms=600, filler_first=True),
            ],
            "spend": CallSpend(
                heard_seconds=20, spoken_characters=80, input_tokens=900, output_tokens=40
            ),
            "interruptions": 1,
            "recorded": True,
            **more,
        }
    )


async def ensure_tenant(tenant_id: UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (:id, 'Conformance', :slug, 'active', now(), now()) ON CONFLICT DO NOTHING"
            ),
            {"id": tenant_id, "slug": f"conf-{tenant_id.hex[-12:]}"},
        )
