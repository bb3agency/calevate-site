"""The devices a step's actions can depend on, read from `device_paths.json`.

A step that has the person do something on their own device (install an app, add a website to
the home screen, open a portal) is done one way on an Android phone and another on an iPhone
or a computer. The script writer splits such a step into one path per device the call names
(`apps/api/agents/owner_plan_shapes.device_split`), and tells each path's writer the platform's own
way of doing a common task where the owner's facts give none. The data is the platforms', never
one business's: a business's own screens come from its facts.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any


@dataclass(frozen=True, slots=True)
class Platform:
    id: str
    label: str
    words: re.Pattern[str]
    #: A phone, so a screen on it may be the phone the call is on (`engine.screen_on_phone`).
    is_phone: bool = False


@dataclass(frozen=True, slots=True)
class DeviceTask:
    """A common on-screen task (`words` finds it in a step) and each platform's way to do it,
    with the evidence class of those ways."""

    id: str
    words: re.Pattern[str]
    ways: dict[str, str]
    evidence: str


@cache
def _raw() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath("device_paths.json").read_text(encoding="utf-8")
    )
    return raw


@cache
def platforms() -> tuple[Platform, ...]:
    return tuple(
        Platform(
            p["id"], p["label"], re.compile(p["words"], re.IGNORECASE), bool(p.get("is_phone"))
        )
        for p in _raw()["platforms"]
    )


@cache
def tasks() -> tuple[DeviceTask, ...]:
    return tuple(
        DeviceTask(t["id"], re.compile(t["words"], re.IGNORECASE), dict(t["ways"]), t["evidence"])
        for t in _raw()["tasks"]
    )


@cache
def _depends() -> re.Pattern[str]:
    return re.compile(str(_raw()["depends"]), re.IGNORECASE)


@cache
def _browsers() -> re.Pattern[str]:
    return re.compile(str(_raw()["browsers"]), re.IGNORECASE)


@cache
def _setup_place() -> re.Pattern[str]:
    return re.compile(str(_raw()["setup_place"]), re.IGNORECASE)


def named_browsers(text: str) -> frozenset[str]:
    """The browsers `text` names, each by its words case-folded (`device_paths.json`
    `browsers`)."""
    return frozenset(m.group(0).casefold() for m in _browsers().finditer(text))


def names_setup_place(text: str) -> bool:
    """Whether `text` names where a device's set-up begins: a browser, an app store or a web
    address (`device_paths.json` `setup_place`)."""
    return bool(_setup_place().search(text))


def depends_on_device(text: str) -> bool:
    """Whether `text` (a step) has the person act on their own device: install, open an app,
    a website or a portal, log in, change a setting (`device_paths.json` `depends`)."""
    return bool(_depends().search(text)) or task_in(text) is not None


def named_platforms(text: str) -> tuple[Platform, ...]:
    """The platforms `text` names, in the file's order."""
    return tuple(p for p in platforms() if p.words.search(text))


def task_in(text: str) -> DeviceTask | None:
    """The first common device task `text` describes, or None."""
    return next((t for t in tasks() if t.words.search(text)), None)


def way_for(text: str, platform_id: str) -> str:
    """How the task `text` describes is done on `platform_id`, or "" where the file holds no
    way for it."""
    task = task_in(text)
    return task.ways.get(platform_id, "") if task is not None else ""


__all__ = [
    "DeviceTask",
    "Platform",
    "depends_on_device",
    "named_browsers",
    "named_platforms",
    "names_setup_place",
    "platforms",
    "task_in",
    "tasks",
    "way_for",
]
