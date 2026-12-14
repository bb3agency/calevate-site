"""A number on our own loop follows its own carrier, whatever `Settings.carrier` says now (D-1097).

The setting names where NEW numbers are rented. A number already rented stays on the carrier that
rents it, so after the setting changes its calls are still dialled, put through and ended there, it
is still listed and reconciled there, and it is still given back there.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import carriers, pipecat, reset_engine_cache
from apps.api.engine import voice_records as records
from apps.api.engine.capabilities import DIAL_PRECONDITION_FAILED
from apps.api.engine.carriers import number_at, number_handle, stranded_carrier
from apps.api.engine.pipecat import PipecatEngine
from apps.api.main import app
from apps.api.worker import voice_service as service
from apps.workers import number_rental
from calevate_shared.engine import CallContext, ProvisionedNumber
from sqlalchemy import text
from tests.conftest import FakeS3
from tests.own_call_loop_test import CALLER, Place, make_place, rings
from tests.own_loop_fakes import LOOP_SETTINGS, FakeCarrier, loop_says


class Line(FakeCarrier):
    """One carrier account: what it holds, what it was asked."""

    def __init__(self, name: str, *, keys: bool = True) -> None:
        super().__init__()
        self.name = name  # type: ignore[assignment]
        self.keys = keys
        self.held: dict[str, str] = {}
        self.released: list[str] = []

    def ready(self) -> bool:
        return self.keys

    async def numbers(self) -> Sequence[ProvisionedNumber]:
        return [
            ProvisionedNumber(e164=e164, provider=self.name, engine_number_ref=ref)
            for e164, ref in self.held.items()
        ]

    async def release(self, e164: str, ref: str) -> None:
        self.released.append(ref)
        self.held.pop(e164, None)


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch, s3: FakeS3) -> Iterator[dict[str, Line]]:
    cfg = get_settings()
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(cfg, name, value)
    # Every dial asks the loop first (D-1120); here it takes calls.
    monkeypatch.setattr(pipecat, "loop_reading", loop_says("takes_calls"))
    monkeypatch.setattr(service, "OPEN_BUDGET_S", 60.0)
    before = dict(carriers._CARRIERS)
    both = {"plivo": Line("plivo"), "exotel": Line("exotel")}
    carriers._CARRIERS.clear()
    carriers._CARRIERS.update(both)  # type: ignore[arg-type]
    yield both
    carriers._CARRIERS.clear()
    carriers._CARRIERS.update(before)


@pytest.fixture
async def loop(lines: dict[str, Line]) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api",
        headers={"Authorization": f"Bearer {LOOP_SETTINGS['voice_worker_api_token']}"},
    ) as client:
        yield client


async def _on(place: Place, carrier: str, ref: str, *, owned: bool = True) -> str:
    """Record the place's number as rented on `carrier`, as recording it from the list does."""
    handle = number_handle(carrier, ref)  # type: ignore[arg-type]
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "UPDATE phone_numbers SET provider = 'pipecat', engine_number_ref = :ref, "
                "engine_owned = :owned, direction = 'both' WHERE id = :id"
            ),
            {"ref": handle, "owned": owned, "id": place.number_id},
        )
    return handle


async def test_a_call_from_an_old_carriers_number_is_dialled_and_ended_there(
    lines: dict[str, Line], monkeypatch: pytest.MonkeyPatch
) -> None:
    place = await make_place()
    await _on(place, "plivo", place.e164.lstrip("+"))
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    handle = await PipecatEngine().start_outbound_call(
        place.ref, CALLER, CallContext(from_e164=place.e164)
    )
    (rung,) = lines["plivo"].dials
    assert rung["caller_id"] == place.e164 and lines["exotel"].dials == []
    row = await records.read_call(handle)
    assert row.carrier == "plivo"
    await PipecatEngine().hang_up_call(handle)
    assert lines["plivo"].hung_up == [row.carrier_call_id] and lines["exotel"].hung_up == []


async def test_a_dial_from_a_number_whose_carrier_lost_its_keys_names_that_carriers_keys(
    lines: dict[str, Line], monkeypatch: pytest.MonkeyPatch
) -> None:
    place = await make_place()
    await _on(place, "exotel", f"SID{uuid.uuid4().hex[:8]}")
    lines["exotel"].keys = False
    said: list[dict[str, Any]] = []
    monkeypatch.setattr(pipecat.log, "warning", lambda _event, extra: said.append(extra))
    with pytest.raises(ProblemError) as refused:
        await PipecatEngine().start_outbound_call(
            place.ref, CALLER, CallContext(from_e164=place.e164)
        )
    assert refused.value.code == DIAL_PRECONDITION_FAILED
    assert "EXOTEL_API_KEY" in said[0]["missing"] and "PLIVO" not in said[0]["missing"]
    assert lines["plivo"].dials == [] and lines["exotel"].dials == []


async def test_a_call_into_an_old_carriers_number_is_answered(
    lines: dict[str, Line], loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = await make_place()
    await _on(place, "plivo", place.e164.lstrip("+"))
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    session = await rings(loop, place.e164)
    assert session["engine_call_id"]
    row = await records.read_call(session["engine_call_id"])
    assert row.carrier == "plivo" and row.direction == "inbound"


async def test_a_number_is_given_back_and_unbound_on_its_own_carrier(
    lines: dict[str, Line], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "carrier", "plivo")
    number = ProvisionedNumber(
        e164="+918040001234",
        provider="pipecat",
        engine_number_ref=number_handle("exotel", "SID9"),
    )
    lines["exotel"].held[number.e164] = "SID9"
    await PipecatEngine().unbind_inbound_number(number)
    await PipecatEngine().release_number(number)
    assert lines["exotel"].released == ["SID9"] and lines["plivo"].released == []
    assert lines["exotel"].answering == {number.e164: False}


async def test_every_carrier_with_keys_is_listed_and_a_new_number_is_rented_on_the_setting(
    lines: dict[str, Line], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines["plivo"].held["+918040000001"] = "918040000001"
    lines["exotel"].held["+918040000002"] = "SID2"
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    listed = {n.engine_number_ref for n in await PipecatEngine().list_engine_numbers()}
    assert listed == {"pipecat:plivo:918040000001", "pipecat:exotel:SID2"}
    lines["plivo"].keys = False
    listed = {n.engine_number_ref for n in await PipecatEngine().list_engine_numbers()}
    assert listed == {"pipecat:exotel:SID2"}


def test_a_handle_names_its_carrier_and_nobody_elses() -> None:
    assert number_at("pipecat:exotel:SID1") == ("exotel", "SID1")
    assert number_at("pipecat:plivo:9180") == ("plivo", "9180")
    for other in (None, "", "bolna:abc", "pipecat:twilio:1", "pipecat:plivo:", "9180"):
        assert number_at(other) is None, other


# --- the daily reconciliation -------------------------------------------------------------------


@pytest.fixture
def reconciling(
    lines: dict[str, Line], monkeypatch: pytest.MonkeyPatch
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    monkeypatch.setattr(get_settings(), "engine", "pipecat")
    reset_engine_cache()
    raised: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        number_rental, "alert", lambda _stage, code, **kw: raised.append((code, kw))
    )
    yield raised
    reset_engine_cache()


async def _only(monkeypatch: pytest.MonkeyPatch, *tenants: UUID) -> None:
    async def directory() -> list[UUID]:
        return list(tenants)

    monkeypatch.setattr(number_rental, "_directory", directory)


async def test_numbers_on_both_carriers_after_a_change_raise_no_alarm(
    lines: dict[str, Line],
    reconciling: list[tuple[str, dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old, new = await make_place(), await make_place()
    await _on(old, "plivo", old.e164.lstrip("+"))
    await _on(new, "exotel", f"SID{uuid.uuid4().hex[:8]}")
    lines["plivo"].held[old.e164] = old.e164.lstrip("+")
    held = number_at(await _ref(new))
    assert held is not None
    lines["exotel"].held[new.e164] = held[1]
    await _only(monkeypatch, old.tenant, new.tenant)
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    summary = await number_rental.reconcile_engine_numbers({})
    assert reconciling == [], summary
    assert "'missing_at_vendor': 0" in summary and "'stranded': 0" in summary


async def test_a_number_brought_to_the_platform_is_not_called_unrecorded(
    lines: dict[str, Line],
    reconciling: list[tuple[str, dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The platform lists a number we rent elsewhere beside its own, and the alarm tells an
    operator to release what it names: never a number a client is answering on."""
    brought = await make_place()
    await _on(brought, "plivo", brought.e164.lstrip("+"), owned=False)
    lines["plivo"].held[brought.e164] = brought.e164.lstrip("+")
    await _only(monkeypatch, brought.tenant)
    await number_rental.reconcile_engine_numbers({})
    assert reconciling == []
    # One nobody recorded still is.
    stray = f"+9180{uuid.uuid4().int % 10**8:08d}"
    lines["plivo"].held[stray] = stray.lstrip("+")
    await number_rental.reconcile_engine_numbers({})
    assert [(code, said["count"]) for code, said in reconciling] == [
        ("number_rented_but_unrecorded", "1")
    ]


async def test_numbers_on_a_carrier_whose_keys_were_removed_say_so_and_not_missing(
    lines: dict[str, Line],
    reconciling: list[tuple[str, dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place = await make_place()
    handle = await _on(place, "exotel", f"SID{uuid.uuid4().hex[:8]}")
    lines["exotel"].keys = False
    assert stranded_carrier(handle) == "exotel"
    await _only(monkeypatch, place.tenant)
    summary = await number_rental.reconcile_engine_numbers({})
    assert [code for code, _ in reconciling] == ["carrier_numbers_without_credentials"]
    assert reconciling[0][1]["carriers"] == "exotel" and reconciling[0][1]["count"] == "1"
    assert "'stranded': 1" in summary


async def _ref(place: Place) -> str:
    async with tenant_session(place.tenant) as session:
        found = await session.scalar(
            text("SELECT engine_number_ref FROM phone_numbers WHERE id = :id"),
            {"id": place.number_id},
        )
    return str(found)
