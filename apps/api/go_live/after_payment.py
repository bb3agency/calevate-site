"""A paying account's agents brought up to its paid settings (D-720, D-859)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


async def refresh_agents_after_payment(
    session: AsyncSession, *, tenant_id: UUID, reason: str
) -> None:
    """Queue a republish of every agent of the account, in the caller's transaction, so what
    the free trial withheld (call-backs offered, D-720) reaches its live agents."""
    from apps.api.agents.live_apply import queue_live_apply

    await queue_live_apply(session, scope="tenant", tenant_id=tenant_id, reason=reason)


__all__ = ["refresh_agents_after_payment"]
