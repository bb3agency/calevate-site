"""Numbers an engine's account could buy, in our terms, and how two spellings of one number are
compared."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from calevate_shared.extraction import ascii_digits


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


__all__ = ["AvailableCity", "AvailableEngineNumber", "AvailablePage", "digits"]
