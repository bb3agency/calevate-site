"""One healer item per mistake that still reaches callers.

Hourly, off the board the operator reads (`agents/mistake_board`). A kind callers still hear on
`call_mistake_item_min_calls` calls, whatever was already done about it, opens ONE item for our
team naming the kind, the calls and what was tried: not one per call or per agent, because a
habit of the model has one cause wherever it shows. Nobody has to close it: it closes once enough
calls do not show the kind. An item a person closed opens again only for calls after that.

The item waits for a person, so there is nothing for the healer's minute tick to do with it.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.mistake_board import (
    ITEM_PLAYBOOK,
    ITEM_TRIGGER,
    REACHING_STATES,
    Board,
    BoardRow,
    Example,
    item_key,
    read_board,
)
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, untenanted_session
from apps.api.healer import incidents, ledger
from apps.api.healer.playbooks import may_run

log = get_logger(__name__)

SWEEP_MINUTE: Final = 47
#: When the healer's minute tick next claims an open item, only to leave it waiting. Never
#: null: a null is claimed first, ahead of repairs that can act.
NEXT_LOOK_S: Final = 24 * 60 * 60
#: Calls named in the ledger row, newest first: enough to read, and inside its length.
CALLS_NAMED: Final = 4


async def _last_closed(session: AsyncSession) -> dict[str, datetime]:
    rows = await session.execute(
        text(
            "SELECT dedupe_key, max(resolved_at) FROM heal_incidents WHERE playbook = :p "
            "AND resolved_at IS NOT NULL GROUP BY dedupe_key"
        ),
        {"p": ITEM_PLAYBOOK},
    )
    return {str(key): at for key, at in rows}


def item_detail(row: BoardRow, calls: list[Example], checked_calls: int) -> str:
    """What our team starts from: the kind, how often, what was tried, and the calls."""
    tried = row.tried
    return (
        f"kind={row.kind} calls={len(calls)} of {checked_calls}; tried: stopped {row.stopped} "
        f"times on calls, {tried.agent_rules} agent rules ({tried.agent_rules_out} taken out), "
        f"{tried.drafts} script drafts ({tried.drafts_waiting} waiting); newest calls: "
        + ", ".join(str(c.call_id) for c in calls[:CALLS_NAMED])
    )


async def _open_item(
    session: AsyncSession, row: BoardRow, calls: list[Example], checked_calls: int
) -> bool:
    incident_id, opened = await incidents.open_incident(
        session,
        key=item_key(row.kind),
        playbook=ITEM_PLAYBOOK,
        trigger_code=ITEM_TRIGGER,
        scope="platform",
    )
    if not opened:
        return False
    incident = await incidents.read_incident(session, incident_id)
    assert incident is not None
    await incidents.advance(session, incident, state="escalated", next_in_s=NEXT_LOOK_S)
    await ledger.record(
        session,
        playbook=ITEM_PLAYBOOK,
        step="escalate",
        outcome="ok",
        incident_id=incident_id,
        detail=item_detail(row, calls, checked_calls),
    )
    return True


async def _close_item(session: AsyncSession, row: BoardRow) -> bool:
    """`verified` where calls showed it gone; `no_longer_judged` where the engine in use has
    too few calls to say so, because the calls it was opened for are history then."""
    incident = await incidents.open_for(session, item_key(row.kind))
    if incident is None:
        return False
    gone = row.state in ("quiet", "stopped")
    closed = await incidents.advance(
        session,
        incident,
        state="resolved",
        next_in_s=None,
        outcome="verified" if gone else "no_longer_judged",
    )
    if closed:
        await ledger.record(
            session,
            playbook=ITEM_PLAYBOOK,
            step="verify",
            outcome="ok" if gone else "skipped",
            incident_id=incident.id,
            detail=f"kind={row.kind} state={row.state} clean_calls={row.clean_calls}",
        )
    return closed


async def sync_items(board: Board) -> Counter[str]:
    tally: Counter[str] = Counter()
    wanted = get_settings().call_mistake_item_min_calls
    async with untenanted_session() as session:
        last_closed = await _last_closed(session)
        for row in board.rows:
            if row.state not in REACHING_STATES:
                tally["closed"] += await _close_item(session, row)
                continue
            since = last_closed.get(item_key(row.kind))
            calls = [c for c in row.examples if since is None or c.started_at > since]
            if len(calls) >= wanted:
                tally["opened"] += await _open_item(session, row, calls, board.checked_calls)
    return tally


async def watch_call_mistakes(ctx: dict[str, Any]) -> str:
    """THE CRON. A failed hour is the next hour's work: the board is read afresh every time."""
    if not may_run(ITEM_PLAYBOOK):
        return "skipped:healer_paused"
    async with admin_session() as session:
        board = await read_board(session, now=datetime.now(UTC))
    tally = await sync_items(board)
    log.info("call_mistake_watch", extra={"opened": tally["opened"], "closed": tally["closed"]})
    return f"opened={tally['opened']} closed={tally['closed']}"


__all__ = ["SWEEP_MINUTE", "item_detail", "sync_items", "watch_call_mistakes"]
