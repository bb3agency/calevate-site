"""A deployed server never runs on a test double nobody chose (D-1121).

It is the code default, so it is what is left when nothing says which engine is in use: no saved
choice and no `ENGINE` in `.env`, a saved one this release does not know, or a database that did not
answer when the process started. Each must stop calls and say so, and never report calls that rang
nobody.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from apps.api.core import platform_config as pc
from apps.api.core.errors import ProblemError
from apps.api.core.settings import (
    apply_platform_overrides,
    get_settings,
    runtime_config_missing_keys,
    webhook_receiver_missing_keys,
)
from apps.api.engine import engine_named, get_engine, reset_engine_cache
from apps.api.ops.engine_switch import switchable_engines


@pytest_asyncio.fixture(autouse=True)
async def _production(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("ENGINE", "pipecat")
    pc.reset_for_test()
    reset_engine_cache()
    yield
    monkeypatch.undo()
    pc.reset_for_test()
    reset_engine_cache()


def _saved(value: str) -> None:
    """What every process does with the row it read."""
    apply_platform_overrides(pc._resolve({"engine": value}, pc.effective_env()))


def _refused() -> None:
    with pytest.raises(ProblemError) as caught:
        get_engine()
    assert caught.value.code == "engine_not_chosen"
    assert "ENGINE" in runtime_config_missing_keys()
    assert "ENGINE" in webhook_receiver_missing_keys()


def test_a_saved_engine_this_release_does_not_know_leaves_the_servers_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _saved("an-engine-of-a-later-release")
    assert get_settings().engine == "pipecat"
    monkeypatch.delenv("ENGINE")
    _saved("an-engine-of-a-later-release")
    _refused()


async def test_a_database_that_does_not_answer_at_start_leaves_the_servers_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def down() -> dict[str, object]:
        raise ConnectionError("no database")

    monkeypatch.setattr(pc, "_read_rows", down)
    assert (await pc.refresh(force=True)).loaded_at is None
    assert get_settings().engine == "pipecat"
    monkeypatch.delenv("ENGINE")
    apply_platform_overrides({})
    _refused()


def test_the_test_double_is_refused_by_name_and_the_screen_offers_the_real_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ProblemError):
        engine_named("fake")
    monkeypatch.setenv("ENGINE", "fake")
    apply_platform_overrides({})
    _refused()
    assert set(switchable_engines()) == {"bolna", "pipecat"}


def test_a_staging_server_may_run_on_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("ENGINE", "fake")
    apply_platform_overrides({})
    assert get_engine().name == "fake"


def test_a_staging_server_that_names_no_engine_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.delenv("ENGINE")
    apply_platform_overrides({})
    _refused()
    _saved("fake")
    assert get_engine().name == "fake"
