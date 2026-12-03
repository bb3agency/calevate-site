"""FastAPI dependencies that hand a route its database session.

There is exactly ONE way for a tenant-facing route to reach the database: a session
whose transaction has `app.tenant_id` set, so RLS is doing the isolation rather than
a WHERE clause someone might forget (hard rule 1). Services receive the session by
`Depends()` — no globals, no singletons, one `AsyncSession` per request
(BACKEND-PATTERNS §1).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.auth import current_admin, tenant_of
from apps.api.core.context import Principal
from apps.api.db.session import (
    admin_session,
    tenant_session,
    untenanted_session,
)


async def db(tenant_id: UUID = Depends(tenant_of)) -> AsyncIterator[AsyncSession]:
    """Tenant-scoped session. Commits on clean exit, rolls back on any exception."""
    async with tenant_session(tenant_id) as session:
        yield session


async def global_db() -> AsyncIterator[AsyncSession]:
    """No GUC: tenant tables yield ZERO rows. Only for genuinely global tables
    (users, admin_users, reserved_slugs, outbox/inbox/idempotency, platform_state).
    Never use this to 'see all tenants' — that is what the audited admin surface is
    for, and it goes through its own explicit queries."""
    async with untenanted_session() as session:
        yield session


#: `global_db` for a route whose write has to be seen at once. A dependency with `yield` exits
#: after the response AND its background tasks (FastAPI 0.118 onwards), so a task that re-reads
#: the saved value into this process would read the one before it, and a screen that reads again
#: on the answer would too. Function scope commits before either, and a commit that fails is the
#: error the caller sees.
GLOBAL_DB_COMMITTED_FIRST = Depends(global_db, scope="function")


async def admin_db(principal: Principal = Depends(current_admin)) -> AsyncIterator[AsyncSession]:
    """Tenant-directory session for the admin realm. Taking the admin principal as a
    DEPENDENCY rather than trusting the caller is the whole safety argument: the widened
    policy cannot be reached without a verified admin-realm token."""
    del principal
    async with admin_session() as session:
        yield session


__all__ = ["GLOBAL_DB_COMMITTED_FIRST", "admin_db", "db", "global_db"]
