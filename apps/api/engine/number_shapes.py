"""Numbers an engine's account could buy, in our terms, and how two spellings of one number are
compared."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Final, get_args

from calevate_shared.engine_scope import ENGINE_SEPARATOR, named_handle, vendor_id
from calevate_shared.extraction import ascii_digits
from calevate_shared.voice_session import CarrierName


@dataclass(frozen=True, slots=True)
class AvailableEngineNumber:
    """One number the account could buy. `vendor_monthly_inr` is OUR cost, never shown to a
    client as their price."""

    number: str
    e164: str
    city: str | None
    vendor_monthly_inr: Decimal | None


@dataclass(frozen=True, slots=True)
class AvailablePage:
    numbers: list[AvailableEngineNumber]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class AvailableCity:
    name: str
    available: int


def digits(number: str) -> str:
    """The digits of a number, which is how two spellings of it are compared."""
    return ascii_digits(number)


# --- who rents a number, told by its handle ---------------------------------------------------
#
# `phone_numbers.provider` says which engine answers a number, not who pays for it. On our own loop
# every number is on a carrier account of ours. Bolna answers two kinds: ones it rents us itself,
# and ones on a carrier account connected to it. The second kind is ours when OUR carrier account
# holds it, and its handle then names the carrier: `bolna:plivo:<Bolna's id>`. So what it costs, who
# gives it back and what a release must do can be read from the row, without asking anybody.

_CARRIERS: Final[frozenset[str]] = frozenset(get_args(CarrierName))


def on_our_carrier(handle: str, carrier: CarrierName) -> str:
    """`handle` of a number that `carrier`, on our own account, rents to us."""
    engine = handle.partition(ENGINE_SEPARATOR)[0]
    raw = listed_handle(handle).partition(ENGINE_SEPARATOR)[2]
    return named_handle(engine, f"{carrier}{ENGINE_SEPARATOR}{raw}")  # type: ignore[arg-type]


def renting_carrier(handle: str | None) -> CarrierName | None:
    """The carrier account of ours that rents this number, or None: the engine rents it, or a
    client brought it."""
    head, separator, _rest = vendor_id(handle or "").partition(ENGINE_SEPARATOR)
    return head if separator and head in _CARRIERS else None  # type: ignore[return-value]


def listed_handle(handle: str) -> str:
    """The handle as the engine's own list gives it, which names no carrier on Bolna."""
    if handle.startswith("bolna:") and (held := renting_carrier(handle)) is not None:
        return handle.replace(f"{held}{ENGINE_SEPARATOR}", "", 1)
    return handle


#: Of a `phone_numbers` row under this alias: Bolna answers it, on a carrier account and not rented
#: from Bolna, whoever pays for it.
def brought_to_bolna_sql(alias: str) -> str:
    return f"(NOT {alias}.engine_owned OR {alias}.engine_number_ref ~ '^bolna:(plivo|exotel):')"


__all__ = [
    "AvailableCity",
    "AvailableEngineNumber",
    "AvailablePage",
    "brought_to_bolna_sql",
    "digits",
    "listed_handle",
    "on_our_carrier",
    "renting_carrier",
]
