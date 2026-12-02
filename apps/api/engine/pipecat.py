"""Our own call loop's adapter (D-1097). Being built: lane B replaces this file."""

from __future__ import annotations


class PipecatEngine:
    name: str = "pipecat"
    credential_env_keys: tuple[str, ...] = ()

    def holds_credentials(self) -> bool:
        return False
