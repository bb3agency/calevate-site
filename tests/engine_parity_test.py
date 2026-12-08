"""`docs/ENGINE-PARITY.md` against the code, and the one control that depends on the engine a
call is on rather than the engine in use."""

from __future__ import annotations

import importlib
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from apps.api.campaigns.workspace_routes import test_call_item as call_item
from apps.api.engine import hosted_platform
from apps.api.engine.bolna import BolnaEngine
from apps.api.engine.hosted_platform import settings_not_followed
from apps.api.engine.pipecat import PipecatEngine
from apps.api.engine.thinnest import ThinnestEngine

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "ENGINE-PARITY.md").read_text(encoding="utf-8")
ADAPTERS = (ThinnestEngine, BolnaEngine, PipecatEngine)


def _table(heading: str) -> dict[str, list[str]]:
    """The rows under `heading` whose first cell is one code name, by that name."""
    section = DOC.split(f"## {heading}", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| `(\w+)` \|(.*)\|$", section, re.M)
    return {name: [cell.strip() for cell in rest.split("|")] for name, rest in rows}


def _abilities() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for package in ("apps/api", "apps/workers"):
        for path in sorted((ROOT / package).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for name in re.findall(r"@runtime_checkable\nclass ([A-Z]\w+)\(", source):
                module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
                members = getattr(importlib.import_module(module), name).__protocol_attrs__
                has = [all(hasattr(adapter, m) for m in members) for adapter in ADAPTERS]
                if any(has):
                    found[name] = ["yes" if one else "no" for one in has]
    return found


def test_the_abilities_table_is_what_the_adapters_answer() -> None:
    written = _table("What each adapter can do beyond the common contract (checked)")
    assert {name: cells[:3] for name, cells in written.items()} == _abilities()


def test_the_ignored_settings_table_is_what_the_screens_hide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written = _table("Agent settings a call ignores (checked)")
    monkeypatch.setattr(hosted_platform, "plays_background_sound", lambda: False)
    elsewhere = settings_not_followed("bolna")
    monkeypatch.setattr(hosted_platform, "plays_background_sound", lambda: True)
    on_plivo = settings_not_followed("bolna")
    ours = settings_not_followed("pipecat")

    def bolna(setting: str) -> str:
        if setting not in elsewhere:
            return "followed"
        return "ignored" if setting in on_plivo else "only on Plivo"

    assert written == {
        name: [bolna(name), "ignored" if name in ours else "followed"]
        for name in sorted(elsewhere | ours)
    }


def test_every_file_the_list_points_at_exists() -> None:
    named = re.findall(r"`((?:apps|packages|tests|docs)/[^`]+)`", DOC)
    assert named and [path for path in named if not (ROOT / path).exists()] == []


@pytest.mark.parametrize(
    ("handle", "status", "own_line", "can_end"),
    [
        ("pipecat:a.b", "in_progress", None, True),
        ("thinnest-call", "ringing", None, True),
        # Bolna ends a connected call only on a number of our own Plivo account, whatever
        # carrier it is set to dial new calls through.
        ("bolna:e-1", "in_progress", None, False),
        ("bolna:e-1", "in_progress", "plivo", True),
        ("pipecat:a.b", "completed", None, False),
    ],
)
def test_end_call_is_offered_by_what_the_calls_own_engine_and_line_can_do(
    handle: str,
    status: str,
    own_line: str | None,
    can_end: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "engine", "thinnest")
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "exotel")
    monkeypatch.setattr(get_settings(), "plivo_auth_id", "MATEST")
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "t" * 40)
    row = (uuid4(), datetime.now(UTC), status, None, False, handle, own_line)
    assert call_item(row).can_end is can_end
