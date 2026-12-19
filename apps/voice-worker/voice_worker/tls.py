"""The process's one certificate store."""

from __future__ import annotations

import ssl
from functools import cache


@cache
def shared_tls() -> ssl.SSLContext:
    """One for the process: reading the certificate store takes tens of milliseconds, and a
    Sarvam voice reopens its socket every time the caller cuts in."""
    return ssl.create_default_context()


__all__ = ["shared_tls"]
