"""Logging that cannot carry what anybody said (hard rule 6).

Pipecat and the provider SDKs log spoken text, stream addresses and whole provider messages at
every level, warnings and errors included, so a level is no protection. A record that did not
come from this package keeps only where it was logged, at what level and the kind of
exception; its message is dropped. Our own records carry the fields we name.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import TYPE_CHECKING, Any, Final

from loguru import logger

if TYPE_CHECKING:
    from loguru import Message, Record

#: `__main__` is not here: on Pipecat Cloud it is their program, which logs a failed call's
#: exception text. `serve.py` names itself instead.
_OURS: Final = ("voice_worker", "bot", "serve")


def _is_ours(name: str | None) -> bool:
    return (name or "").split(".")[0] in _OURS


def line(record: Record) -> str:
    """One record as one JSON line."""
    out: dict[str, Any] = {
        "at": record["time"].isoformat(timespec="milliseconds"),
        "level": record["level"].name.lower(),
    }
    if _is_ours(record["name"]):
        out["event"] = record["message"]
        out.update(record["extra"])
    else:
        out["event"] = "library_record"
        out["where"] = f"{record['name']}:{record['line']}"
    failure = record["exception"]
    if failure is not None and failure.type is not None:
        # The class only: a provider's exception text can quote the request that failed.
        out["exception"] = failure.type.__name__
    return json.dumps(out, ensure_ascii=False, default=str)


def _write(message: Message) -> None:
    print(line(message.record), file=sys.stderr, flush=True)


def _wanted(record: Record) -> bool:
    return _is_ours(record["name"]) or record["level"].no >= logging.WARNING


class _ToLoguru(logging.Handler):
    """The standard library's records, through the same rule."""

    def emit(self, record: logging.LogRecord) -> None:
        def place(target: Record) -> None:
            target["name"] = record.name
            target["line"] = record.lineno

        logger.patch(place).log(record.levelname, "library_record")


def set_up_logging(level: str) -> None:
    logger.remove()
    logger.add(_write, level=level, filter=_wanted, backtrace=False, diagnose=False)
    logging.basicConfig(handlers=[_ToLoguru()], level=logging.WARNING, force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        # Uvicorn's own handlers print the stream address, which holds the call's claim.
        theirs = logging.getLogger(name)
        theirs.handlers.clear()
        theirs.propagate = True
        theirs.setLevel(logging.WARNING)


__all__ = ["line", "set_up_logging"]
