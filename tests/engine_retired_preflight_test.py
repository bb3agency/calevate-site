"""`scripts/check_engine_retired`: the deploy stops while the database still uses the retired
engine."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from scripts import check_engine_retired as preflight
from scripts.check_engine_retired import Left, counts_records, refusals

ROOT = Path(__file__).resolve().parents[1]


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


async def test_a_database_no_migration_has_reached_deploys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A first deploy asks before the first migration, when there is no table to read."""

    async def not_yet() -> bool:
        return False

    async def no_table() -> dict[str, str]:
        raise AssertionError("read platform_settings before it exists")

    monkeypatch.setattr(preflight, "is_migrated", not_yet)
    monkeypatch.setattr(preflight, "saved_settings", no_table)
    assert await preflight.main_async() == 0
    assert "an empty database" in capsys.readouterr().out


async def test_a_migrated_database_is_read() -> None:
    assert await preflight.is_migrated() is True


def test_the_check_runs_from_the_compose_file_before_the_first_migration() -> None:
    """The release that removed the engine is deployed by the previous release's copy of
    `vps-deploy.sh`, which names no such check: only what that copy reads after the pull can
    run it."""
    compose = yaml.safe_load((ROOT / "compose.prod.yml").read_text(encoding="utf-8"))
    command = " ".join(compose["services"]["migrate"]["command"])
    assert re.search(r"scripts\.check_engine_retired && exec alembic upgrade head$", command)


def test_a_rollback_never_asks_an_older_image_for_it() -> None:
    """`--checkout` runs this script against the older release's image, which has no such
    module, so naming it here would refuse every rollback past the release that added it."""
    script = (ROOT / "scripts" / "vps-deploy.sh").read_text(encoding="utf-8")
    code = [line for line in script.splitlines() if not line.lstrip().startswith("#")]
    assert not [line for line in code if "check_engine_retired" in line]
