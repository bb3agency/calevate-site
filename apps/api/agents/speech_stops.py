"""Mistakes the call loop stopped before the caller heard them, by kind.

A placeholder with the shape the board reads, until the call loop stores what it stopped
(`speech_stops` on the call report): nothing is stored yet, so nothing is counted.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession


async def speech_stops_by_kind(session: AsyncSession, since: datetime) -> dict[str, int]:
    """Times each kind was dropped or asked for again before it was spoken, on every client's
    calls that started since `since`. A note given to the model (`noted`) is not a stop.
    Called from an `admin_session()`."""
    return {}
