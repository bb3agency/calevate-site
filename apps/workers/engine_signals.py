"""A problem a finished call's own record names, filed on that call.

The adapters read a call's problem (a failed voice, a slow reply) from the call record itself
(`CallSnapshot.problem`), and the post-call pipeline files it here once per call however often
the call is read again. The healer counts the filed signals against the agent
(`healer/health.py`), and the first voice failure callers heard opens the voice fallback
(D-987, `workers/voice_fallback.py`).

Ids and kinds only in logs (hard rule 6).
"""

from __future__ import annotations

from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import text

from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import acting_engine_name
from apps.api.engine.health import count_engine_failure
from apps.api.healer.playbooks import AGENT_VOICE_FAILED
from apps.workers.voice_fallback import on_caller_heard_failure

#: A failed voice is not among them: one voice failing has a backup (`voice_fallback`).
_PROVIDER_FAILED: Final = frozenset({"own_key_failed", "no_answer_from_model"})

_SIGNAL_SQL: Final = (
    "INSERT INTO call_engine_signals (id, tenant_id, agent_id, engine_call_id, kind, "
    "occurred_at, created_at, updated_at) VALUES (:id, :tid, :aid, :ecid, :kind, :at, "
    "now(), now()) ON CONFLICT (tenant_id, engine_call_id, kind) DO NOTHING RETURNING id"
)


async def _file_signal(
    tenant_id: UUID,
    agent_id: UUID,
    *,
    engine_call_id: str,
    kind: str,
    occurred_at: datetime | None,
) -> bool:
    """Record one signal on its call. True the first time; a repeat of the same kind on the
    same call (a second read of the call) changes nothing."""
    async with tenant_session(tenant_id) as session:
        inserted = (
            await session.execute(
                text(_SIGNAL_SQL),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "aid": agent_id,
                    "ecid": engine_call_id,
                    "kind": kind,
                    "at": occurred_at,
                },
            )
        ).scalar()
    return inserted is not None


async def record_call_problem(
    tenant_id: UUID, agent_id: UUID, *, engine_call_id: str, kind: str, at: datetime | None
) -> None:
    """File a problem the finished call's record names. Filed once however often the call is
    read again; the operator's alarm about the failed provider is the adapter's."""
    first = await _file_signal(
        tenant_id, agent_id, engine_call_id=engine_call_id, kind=kind, occurred_at=at
    )
    if first and kind in _PROVIDER_FAILED:
        # On our own keys the company that hears or answers failing fails every agent alike, so
        # it counts towards that engine's outage and against giving a held line back to it.
        await count_engine_failure(acting_engine_name(), kind="server_error")
    if first and kind == "voice_failed":
        await on_caller_heard_failure(tenant_id, agent_id, trigger=AGENT_VOICE_FAILED, at=at)


__all__ = ["record_call_problem"]
