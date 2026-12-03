"""Every write of an agent's configuration goes to the engine the agent works on (D-1097).

A publish that takes whichever engine is selected, or whichever its caller happened to be acting
on, moves an agent nobody asked to move: one being tried on the next engine comes back, one not
moved yet leaves early. `publishes_where_it_works` decides it in one place, so what has to hold
is that nothing writes an agent's configuration without it.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: The adapter calls that make or change what an engine agent says and is.
WRITES = {"create_agent", "update_agent"}
DECORATOR = "publishes_where_it_works"
#: Writes to one engine agent it is handed, on that agent's own engine, whatever is selected.
BY_HANDLE = {"refresh_left_agent"}
#: `moving_to` is how something is moved on purpose. Only the move itself says it.
MOVES = {"apps/api/agents/live_apply.py"}


def _modules() -> list[tuple[str, ast.Module]]:
    found = []
    for base in ("apps/api", "apps/workers"):
        for path in sorted((ROOT / base).rglob("*.py")):
            name = path.relative_to(ROOT).as_posix()
            if not name.startswith("apps/api/engine/"):
                found.append((name, ast.parse(path.read_text(encoding="utf-8"))))
    return found


def _writes_to_an_engine(function: ast.AsyncFunctionDef) -> bool:
    """Calls `engine.create_agent(...)` or the like. `lifecycle.create_agent` is our own row."""
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in WRITES
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id not in {"lifecycle", "agents_service", "service"}
        for node in ast.walk(function)
    )


def test_every_publish_is_decided_by_where_the_agent_works() -> None:
    publishers: set[str] = set()
    undecided: list[str] = []
    for name, module in _modules():
        for node in ast.walk(module):
            if not isinstance(node, ast.AsyncFunctionDef) or not _writes_to_an_engine(node):
                continue
            publishers.add(node.name)
            decided = any(
                isinstance(d, ast.Name) and d.id == DECORATOR for d in node.decorator_list
            )
            if not decided and node.name not in BY_HANDLE:
                undecided.append(f"{name}:{node.lineno} {node.name}")
    assert {"publish_agent", "publish_line", "publish_campaign_agent", "publish_variant"} <= (
        publishers
    ), "the scan no longer sees the publishes it is about"
    assert not undecided, (
        f"these write an agent's configuration without @{DECORATOR}, so they act on whichever "
        f"engine is selected and move an agent that works on another: {undecided}"
    )


def test_only_the_move_moves() -> None:
    movers = {
        name
        for name, module in _modules()
        for node in ast.walk(module)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "moving_to"
    }
    assert movers == MOVES
