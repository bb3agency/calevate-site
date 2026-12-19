"""The two places our own call loop can run, and which version of this package a process holds.

The loop runs on a server of ours or on Pipecat Cloud. The console names the place in use
(`Settings.voice_worker_runs_on`, `voice_worker_stream_url`) and keeps the other one's address ready
(`voice_worker_standby_url`), so a move is one action and Pipecat Cloud can stand in while our own
server takes no calls. Read here by the one who answers a ringing phone, by the dial gate and by the
console, so they cannot disagree about where a call goes.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from whyb_shared.config import Settings

LoopPlace = Literal["own_server", "pipecat_cloud"]

#: The gateway a phone carrier streams to on Pipecat Cloud: `wss://{region}.api.pipecat.daily.co`
#: (`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/guides/regions.md:77`).
PIPECAT_GATEWAY: Final = re.compile(r"^([a-z0-9-]+)\.api\.pipecat\.daily\.co$")


def place_at(address: str | None) -> LoopPlace | None:
    """Which place an address belongs to, told by its host. None for no address."""
    host = urlsplit(address or "").hostname
    if not host:
        return None
    return "pipecat_cloud" if PIPECAT_GATEWAY.fullmatch(host) else "own_server"


def address_of(cfg: Settings, place: LoopPlace) -> str | None:
    """Where calls reach the loop at `place`. The kept address of the place not in use is believed
    only when it is of that kind: a call sent to the wrong kind of address is silence."""
    if cfg.voice_worker_runs_on == place:
        return cfg.voice_worker_stream_url or None
    kept = cfg.voice_worker_standby_url
    return kept if place_at(kept) == place else None


def pipecat_cloud_reachable(cfg: Settings) -> bool:
    """Is everything saved that a call needs to reach the loop on Pipecat Cloud?"""
    return bool(address_of(cfg, "pipecat_cloud") and cfg.voice_worker_service_host)


def cloud_stands_in(cfg: Settings) -> bool:
    """Does Pipecat Cloud take the calls our own server does not?"""
    return (
        cfg.voice_worker_runs_on == "own_server"
        and cfg.voice_worker_stand_in
        and pipecat_cloud_reachable(cfg)
    )


@lru_cache(maxsize=1)
def shared_build() -> str:
    """A short name for this package's contents. The API and the loop each hold a copy, so equal
    names mean they speak of a call in the same words. Line endings are left out: the image for
    Pipecat Cloud may be built from a Windows checkout."""
    package = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*")):
        if path.suffix in (".py", ".json") and path.is_file():
            digest.update(path.relative_to(package).as_posix().encode() + b"\0")
            digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()[:12]


__all__ = [
    "PIPECAT_GATEWAY",
    "LoopPlace",
    "address_of",
    "cloud_stands_in",
    "pipecat_cloud_reachable",
    "place_at",
    "shared_build",
]
