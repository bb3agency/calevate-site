"""`scripts/check_engine_retired`: the deploy stops while the database still uses the retired
engine."""

from __future__ import annotations

import pytest
from scripts.check_engine_retired import Left, counts_records, refusals


def test_a_database_that_never_used_it_deploys() -> None:
    assert refusals({}, Left()) == []


def test_everything_moved_closed_and_settled_deploys() -> None:
    saved = {"engine": "bolna", "closed_engines": "thinnest"}
    assert refusals(saved, Left(calls=40, uncopied_recordings=3)) == []


def test_the_engine_saved_on_switch_engine_stops_it() -> None:
    (only,) = refusals({"engine": "thinnest", "closed_engines": "thinnest"}, Left())
    assert "Switch to our own loop or Bolna" in only


@pytest.mark.parametrize("left", [Left(working=1), Left(calls=1)])
def test_records_left_with_nobody_saying_it_is_gone_stop_it(left: Left) -> None:
    (only,) = refusals({"engine": "bolna", "closed_engines": "bolna"}, left)
    assert "This engine is gone" in only


def test_a_call_still_open_stops_it_even_once_closed() -> None:
    (only,) = refusals(
        {"engine": "bolna", "closed_engines": "thinnest"}, Left(calls=2, open_calls=1)
    )
    assert "not settled" in only


def test_unnamed_handles_are_the_test_doubles_where_it_runs() -> None:
    assert counts_records({}, "fake") is False
    assert counts_records({"engine": "pipecat"}, "fake") is True
    assert counts_records({}, "bolna") is True
