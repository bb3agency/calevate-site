"""Which engine the code running now is acting on (D-1097).

New work goes to the selected engine (`ENGINE`). A job about something that already exists
(a call, a published agent, a number) acts on the engine that made it, and everything it
calls has to ask that same engine: the limits a prompt is measured against, the numbers a
dial may present, the account a hold-off belongs to. `on_engine` states it once for the whole
block, as `thinnest_workspace.in_workspace` states a workspace, instead of every helper on the
way down taking one more argument that a new helper could forget.

Outside such a block the selected engine answers, which is the state of every request.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import get_args

from calevate_shared.config import EngineName
from calevate_shared.engine_scope import UNNAMED_HANDLES

from apps.api.core.settings import get_settings

_ACTING: ContextVar[EngineName | None] = ContextVar("calevate_acting_engine", default=None)


def acting_engine_name() -> EngineName:
    """The engine this code acts on: the one a block named, else the selected one."""
    return _ACTING.get() or get_settings().engine


def named_acting_engine() -> EngineName | None:
    """The engine a block named, or None outside one."""
    return _ACTING.get()


@contextmanager
def on_engine(name: EngineName) -> Iterator[None]:
    """Act on `name` until the block ends, in this task and the ones it starts."""
    token = _ACTING.set(name)
    try:
        yield
    finally:
        _ACTING.reset(token)


#: Set only while something is deliberately moved to another engine.
_MOVING: ContextVar[EngineName | None] = ContextVar("calevate_moving_engine", default=None)


@contextmanager
def moving_to(name: EngineName) -> Iterator[None]:
    """Publish onto `name` until the block ends, whatever engine each thing published is on.

    Only the switch and the operator's one-agent trial say this. Every other publish goes
    where the thing it publishes already works (`agents.service.publishes_where_it_works`),
    so a saved setting or a repair never moves an agent."""
    token = _MOVING.set(name)
    try:
        with on_engine(name):
            yield
    finally:
        _MOVING.reset(token)


def moving_engine() -> EngineName | None:
    """The engine a `moving_to` block moves to, or None outside one."""
    return _MOVING.get()


def handle_pattern(name: EngineName) -> str:
    """The pattern (PostgreSQL's and Python's alike) of a handle `name` issued. ThinnestAI and
    the fake name none of theirs, so they are told by every other engine's name being absent."""
    if name in UNNAMED_HANDLES:
        named = "|".join(n for n in get_args(EngineName) if n not in UNNAMED_HANDLES)
        return f"^(?!({named}):)"
    return f"^{name}:"


__all__ = [
    "acting_engine_name",
    "handle_pattern",
    "moving_engine",
    "moving_to",
    "named_acting_engine",
    "on_engine",
]
