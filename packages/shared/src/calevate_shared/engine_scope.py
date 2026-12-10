"""Which engine issued a handle we hold, read off the handle itself.

Bolna's and our own loop's handles carry their engine's name (`bolna:<id>`, `pipecat:<id>`), so
an engine switch leaves running calls and published agents alone: each still reaches the engine
that made it. A handle with no name is the fake engine's in a deployment that runs the fake, and
otherwise one the retired ThinnestAI issued before it closed (31 Dec 2026): nothing can reach it.

It lives in `calevate_shared` because voice-runtime matches a delivery against the handle its url
carries, and voice-runtime may not import the API's engine package (hard rule 3).
"""

from __future__ import annotations

from typing import Final, cast, get_args

from calevate_shared.config import OWN_KEY_ENGINES, SELECTABLE_ENGINES, EngineName

#: Engines whose handles carry no name of their own: the fake mints whatever a test needs.
UNNAMED_HANDLES: Final[frozenset[str]] = SELECTABLE_ENGINES - OWN_KEY_ENGINES
ENGINE_SEPARATOR: Final = ":"

#: The pattern (PostgreSQL's and Python's alike) of a handle no engine's name begins: the fake's
#: where it runs, else a retired ThinnestAI one (`is_retired_handle`).
UNNAMED_HANDLE_PATTERN: Final = "^(?!({}):)".format(
    "|".join(sorted(n for n in get_args(EngineName) if n not in UNNAMED_HANDLES))
)


def named_handle(engine: EngineName, raw: str) -> str:
    """A vendor id as we hold it on an engine whose handles say whose they are:
    `<engine>:<raw>`. The name is what lets an engine switch leave running calls and
    published agents alone, because each still reaches the engine that made it."""
    if not raw or raw.startswith(f"{engine}{ENGINE_SEPARATOR}"):
        raise ValueError("a handle is named once")
    return f"{engine}{ENGINE_SEPARATOR}{raw}"


def _named_engine(handle: str) -> EngineName | None:
    head, separator, _rest = handle.partition(ENGINE_SEPARATOR)
    if separator and head in get_args(EngineName) and head not in UNNAMED_HANDLES:
        return cast("EngineName", head)
    return None


def is_retired_handle(handle: str, *, selected: EngineName) -> bool:
    """True when `handle` was issued by the retired ThinnestAI, which nothing can reach any more.

    THE one test of it; every other module calls this rather than reading the handle itself.

    Contract:
    * `handle` is any engine handle we stored (an agent, call, number, document or test copy).
    * `selected` is the deployment's selected engine (`Settings.engine`).
    * True exactly when the handle carries no live engine's name (`bolna:`, `pipecat:`) and the
      selected engine is not `fake`. Under `fake` an unnamed handle is the fake's own, so tests
      keep minting bare ids.
    * A retired handle resolves to no adapter (`engine_of_handle` returns None). Whatever would
      ask a vendor about it (hang up, read the call, publish over it, release a number, delete a
      document) is skipped, and the record is left or closed in our records exactly as for an
      engine on `closed_engines`; nothing is raised at a user. Reading the row from our own
      database (calls, transcripts, copied recordings, bills, leads) is unaffected.
    """
    return selected != "fake" and _named_engine(handle) is None


def engine_of_handle(handle: str, *, selected: EngineName) -> EngineName | None:
    """The engine that issued `handle`, or None for a retired ThinnestAI one
    (`is_retired_handle`). An unnamed handle is the fake's while the fake is selected."""
    named = _named_engine(handle)
    if named is not None:
        return named
    return None if is_retired_handle(handle, selected=selected) else "fake"


def vendor_id(handle: str) -> str:
    """The id as the vendor of a named handle spells it."""
    head, separator, rest = handle.partition(ENGINE_SEPARATOR)
    if separator and head in get_args(EngineName) and head not in UNNAMED_HANDLES:
        return rest
    return handle


__all__ = [
    "ENGINE_SEPARATOR",
    "UNNAMED_HANDLES",
    "UNNAMED_HANDLE_PATTERN",
    "engine_of_handle",
    "is_retired_handle",
    "named_handle",
    "vendor_id",
]
