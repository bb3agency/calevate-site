"""How long a client's own retention policy keeps a call's content (recording and transcript).

The shorter of the two periods is the one that applies to a call's content as a whole: content
held anywhere is deleted at once for both, and the shorter promise is the one the client was
made. Our own copies follow our own policy (`workers/retention.py`), recordings never under the
90-day floor.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

#: The policy categories a call's content falls under.
CALL_CONTENT_CATEGORIES: Final = ("recording", "transcript")


def call_content_days(policies: Iterable[tuple[str, int]]) -> int | None:
    """The shorter of the recording and transcript periods among `policies`, or None when
    neither is set."""
    periods = [int(ttl) for category, ttl in policies if category in CALL_CONTENT_CATEGORIES]
    return min(periods) if periods else None


__all__ = ["CALL_CONTENT_CATEGORIES", "call_content_days"]
