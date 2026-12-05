"""Which ThinnestAI workspace holds a client's data: the one resolver (D-691, D-693).

Every client has its own ThinnestAI customer workspace (`POST /customers`; every request
about it carries `Thinnest-Workspace: <org_ id>`, `thinnest-findings/mirror/snapshots/
2026-10-08/pages/api-reference/customers.md:18-91`). Its agents, calls, numbers, contacts and
do-not-call list live there, and its numbers are rented in its own business name.

`resolve_workspace` is THE resolver: the one read of `tenant_engine_workspaces`. It answers
the tenant's `org_` id while the workspace is `active`, and None — "not provisioned" — in
every other state. NOTHING falls back to our developer workspace for a client resource:
a caller that gets None refuses (`engine/thinnest_workspace.workspace_not_provisioned`) or
records that nothing was sent. `workspace_for_tenant` is the same read in a session of its
own, for callers that hold none.

Provisioning goes through the outbox (`queue_workspace_provisioning`, job
`provision_engine_workspace` in `apps/workers/engine_workspaces.py`). It is owed from the
account's FIRST PAYMENT (D-697): `billing/first_payment.on_payment_credited` queues it in
the crediting transaction, the daily sweep backfills paid tenants, and an operator may ask
for it by hand. A free-trial account has none; its agents live in the developer workspace.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from calevate_shared.engine_scope import WORKSPACE_PREFIX, is_customer_workspace
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import joined_tenant_session, untenanted_session
from apps.api.engine import acting_engine_name, reachable_among
from apps.api.engine.thinnest_workspace import is_developer_workspace
from apps.api.reliability.service import enqueue_outbox

#: Engines that run each client in a customer workspace of its own.
WORKSPACE_ENGINES: Final = frozenset({"thinnest"})

PROVISION_JOB: Final = "provision_engine_workspace"
OFFBOARD_JOB: Final = "offboard_engine_workspace"

WorkspaceStatus = Literal[
    "not_provisioned", "pending", "active", "plan_limit", "failed", "offboarding", "deleted"
]

#: States provisioning is still owed in; the retry sweep picks these up.
OWED_STATES: Final = frozenset({"pending", "failed", "plan_limit"})


def engine_has_workspaces(engine: str | None = None) -> bool:
    """Does `engine` (the one being acted on by default) run each client in its own
    workspace?"""
    return (engine or acting_engine_name()) in WORKSPACE_ENGINES


def workspaces_in_reach() -> bool:
    """May a client still hold a workspace we must close, whichever engine is selected? A
    client that leaves after an engine switch still has its workspace, and the numbers rented
    in it, on the engine it was made on (D-1097)."""
    return reachable_among(WORKSPACE_ENGINES) is not None


def external_ref_for(tenant_id: UUID) -> str:
    """Our reference for a tenant's workspace, sent as the customer's `externalId` (1-128 of
    letters, digits, `.`, `_`, `:`, `-`; customers.md:55). Derived, so provisioning can find
    a workspace it already made from the tenant id alone."""
    return f"calevate-{tenant_id}"


def is_own_workspace(workspace: str | None) -> bool:
    """True only for a client's customer workspace id. Our developer workspace's id is
    also `org_…` (`api-reference/workspace/get-workspace.md:347`), so the prefix is not
    enough: its id, once known (`engine/thinnest_workspace.is_developer_workspace`), is
    refused too. Provisioning never records it as a client's."""
    return is_customer_workspace(workspace) and not is_developer_workspace(workspace)


@dataclass(frozen=True, slots=True)
class WorkspaceState:
    status: WorkspaceStatus
    workspace_id: str | None = None
    last_error_code: str | None = None
    attempts: int = 0
    provisioned_at: datetime | None = None
    business_status: str | None = None
    business_can_rent: bool = False
    business_review_note: str | None = None
    business_submitted_at: datetime | None = None
    business_checked_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.status == "active" and is_own_workspace(self.workspace_id)


NOT_PROVISIONED: Final = WorkspaceState(status="not_provisioned")

_STATE_SQL: Final = (
    "SELECT status, workspace_id, last_error_code, attempts, provisioned_at, business_status, "
    "business_can_rent, business_review_note, business_submitted_at, business_checked_at "
    "FROM tenant_engine_workspaces WHERE tenant_id = :tid"
)


async def read_workspace_state(session: AsyncSession, tenant_id: UUID) -> WorkspaceState:
    """The tenant's workspace and business-details state, in the caller's tenant session."""
    row = (await session.execute(text(_STATE_SQL), {"tid": tenant_id})).first()
    if row is None:
        return NOT_PROVISIONED
    return WorkspaceState(
        status=row[0],
        workspace_id=row[1],
        last_error_code=row[2],
        attempts=int(row[3] or 0),
        provisioned_at=row[4],
        business_status=row[5],
        business_can_rent=bool(row[6]),
        business_review_note=row[7],
        business_submitted_at=row[8],
        business_checked_at=row[9],
    )


async def resolve_workspace(session: AsyncSession, tenant_id: UUID) -> str | None:
    """THE RESOLVER: the tenant's own workspace id while it is active, else None."""
    state = await read_workspace_state(session, tenant_id)
    return state.workspace_id if state.active else None


async def workspace_for_tenant(tenant_id: UUID) -> str | None:
    """`resolve_workspace` for a caller holding no session (or joining this tenant's)."""
    async with joined_tenant_session(tenant_id) as session:
        return await resolve_workspace(session, tenant_id)


async def own_workspace(tenant_id: UUID) -> str | None:
    """The tenant's own workspace when it is provisioned, else None — the question both
    person-level writes ask before anything leaves this system."""
    workspace = await workspace_for_tenant(tenant_id)
    return workspace if is_own_workspace(workspace) else None


async def queue_workspace_provisioning(
    session: AsyncSession, *, tenant_id: UUID, reopen: bool = False
) -> bool:
    """Owe this tenant a workspace, in the caller's transaction: the row in `pending` and the
    provisioning job through the outbox. False, and nothing written, on an engine without
    workspaces or for a tenant whose workspace is already active. Idempotent.

    A workspace being or already deleted (a closed account) is provisioned again only with
    `reopen`, which the account restore passes: the job then finds the deleted customer by
    our reference and restores it while the vendor still holds it."""
    if not engine_has_workspaces():
        return False
    state = await read_workspace_state(session, tenant_id)
    if state.active:
        return False
    if state.status in ("offboarding", "deleted"):
        if not reopen:
            return False
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET status = 'pending', last_error_code = NULL, "
                "updated_at = now() WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
    await session.execute(
        text(
            "INSERT INTO tenant_engine_workspaces (id, tenant_id, engine, external_ref, status, "
            "created_at, updated_at) VALUES (:id, :tid, :engine, :ref, "
            "'pending', now(), now()) ON CONFLICT (tenant_id) DO NOTHING"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "engine": get_settings().engine,
            "ref": external_ref_for(tenant_id),
        },
    )
    await enqueue_outbox(session, job=PROVISION_JOB, payload={"tenant_id": str(tenant_id)})
    return True


async def queue_workspace_offboarding(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Owe this tenant's workspace its offboarding, in the caller's (closing) transaction:
    numbers released, agents deleted, the customer deleted. The job waits while a number
    there is held (D-860); the hold job queues it again when the last hold ends in a release
    (`resume_workspace_offboarding`). From this instant the resolver answers "not
    provisioned", so nothing new is sent there. False when there is nothing to offboard."""
    if not workspaces_in_reach():
        return False
    state = await read_workspace_state(session, tenant_id)
    if state.status in ("not_provisioned", "deleted"):
        return False
    await session.execute(
        text(
            "UPDATE tenant_engine_workspaces SET status = 'offboarding', updated_at = now() "
            "WHERE tenant_id = :tid"
        ),
        {"tid": tenant_id},
    )
    await enqueue_outbox(session, job=OFFBOARD_JOB, payload={"tenant_id": str(tenant_id)})
    return True


async def resume_workspace_offboarding(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Queue the offboarding again for a workspace that waited on held numbers, in the
    caller's transaction. False, and nothing queued, unless it is still offboarding: a
    reopened account's workspace is being provisioned again instead."""
    if not workspaces_in_reach():
        return False
    if (await read_workspace_state(session, tenant_id)).status != "offboarding":
        return False
    await enqueue_outbox(session, job=OFFBOARD_JOB, payload={"tenant_id": str(tenant_id)})
    return True


@dataclass(frozen=True, slots=True)
class WorkspaceRow:
    tenant_id: UUID
    status: str
    workspace_id: str | None


async def workspace_directory(
    *, statuses: frozenset[str] | None = None, limit: int = 1000
) -> list[WorkspaceRow]:
    """Every tenant's workspace row, ordered by tenant, from the untenanted directory read
    the table's `directory_read` policy allows. Bounded by `limit`."""
    wanted = sorted(statuses) if statuses is not None else None
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT tenant_id, status, workspace_id FROM tenant_engine_workspaces "
                    "WHERE CAST(:statuses AS text[]) IS NULL OR status = ANY(:statuses) "
                    "ORDER BY tenant_id LIMIT :limit"
                ),
                {"statuses": wanted, "limit": limit},
            )
        ).all()
    return [
        WorkspaceRow(tenant_id=UUID(str(r[0])), status=str(r[1]), workspace_id=r[2]) for r in rows
    ]


async def active_workspaces(*, limit: int = 1000) -> list[WorkspaceRow]:
    """The tenants whose own workspace is active, ordered by tenant."""
    return [
        row
        for row in await workspace_directory(statuses=frozenset({"active"}), limit=limit)
        if is_own_workspace(row.workspace_id)
    ]


async def active_workspaces_of(tenant_ids: list[UUID]) -> list[WorkspaceRow]:
    """Of the named tenants, those whose own workspace is active, ordered by tenant."""
    if not tenant_ids:
        return []
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT tenant_id, status, workspace_id FROM tenant_engine_workspaces "
                    "WHERE status = 'active' AND tenant_id = ANY(:ids) ORDER BY tenant_id"
                ),
                {"ids": tenant_ids},
            )
        ).all()
    return [
        WorkspaceRow(tenant_id=UUID(str(r[0])), status=str(r[1]), workspace_id=r[2])
        for r in rows
        if is_own_workspace(r[2])
    ]


@dataclass(frozen=True, slots=True)
class StudioWorkspace:
    """A client workspace where one of our keys was confirmed on: Cartesia (D-717) or our
    Google model key (D-764)."""

    tenant_id: UUID
    workspace_id: str
    enabled_at: datetime
    checked_at: datetime | None
    error_code: str | None


async def studio_workspaces(*, limit: int = 1000) -> list[StudioWorkspace]:
    """Every ACTIVE client workspace that runs Studio, the earliest switched on first, from
    the untenanted directory read. A rotation reaches each, the hourly check verifies each,
    and the first one that answers is where Studio voices are listed and previewed."""
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT tenant_id, workspace_id, studio_enabled_at, studio_checked_at, "
                    "studio_error_code FROM tenant_engine_workspaces WHERE status = 'active' "
                    "AND studio_enabled_at IS NOT NULL ORDER BY studio_enabled_at, tenant_id "
                    "LIMIT :limit"
                ),
                {"limit": limit},
            )
        ).all()
    return [
        StudioWorkspace(
            tenant_id=UUID(str(r[0])),
            workspace_id=str(r[1]),
            enabled_at=r[2],
            checked_at=r[3],
            error_code=r[4],
        )
        for r in rows
        if is_own_workspace(r[1])
    ]


async def studio_enabled(session: AsyncSession, tenant_id: UUID) -> bool:
    """Was our Cartesia key confirmed on in this tenant's workspace, in its tenant session?"""
    row = (
        await session.execute(
            text("SELECT studio_enabled_at FROM tenant_engine_workspaces WHERE tenant_id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    return row is not None and row[0] is not None


async def record_studio_check(
    session: AsyncSession, tenant_id: UUID, *, error_code: str | None
) -> None:
    """Record one install-and-verify or check of this tenant's Studio state, in the caller's
    tenant session. A pass stamps `studio_checked_at` (and `studio_enabled_at` the first
    time) and clears the error; a failure records only the error, so a workspace never
    switched on stays unrecorded."""
    if error_code is None:
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET studio_enabled_at = "
                "COALESCE(studio_enabled_at, now()), studio_checked_at = now(), "
                "studio_error_code = NULL, updated_at = now() WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
        return
    await session.execute(
        text(
            "UPDATE tenant_engine_workspaces SET studio_error_code = :code, updated_at = now() "
            "WHERE tenant_id = :tid"
        ),
        {"tid": tenant_id, "code": error_code[:64]},
    )


async def studio_on_in_workspace(session: AsyncSession, tenant_id: UUID) -> bool:
    """Did the last check of this tenant's workspace find our Cartesia key on, in its tenant
    session? Switched on once and no error recorded since."""
    row = (
        await session.execute(
            text(
                "SELECT studio_enabled_at IS NOT NULL AND studio_error_code IS NULL "
                "FROM tenant_engine_workspaces WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
    ).first()
    return row is not None and bool(row[0])


async def record_developer_studio_check(session: AsyncSession, *, ready: bool) -> None:
    """Record what our developer workspace answered about our Cartesia key (D-806): the
    same test a trial's Studio publish makes (`studio_voices.require_developer_studio`)."""
    await session.execute(
        text(
            "UPDATE platform_state SET studio_developer_ready = :ready, updated_at = now() "
            "WHERE id = 1"
        ),
        {"ready": ready},
    )


async def developer_studio_ready(session: AsyncSession) -> bool:
    """Did the last check find our developer workspace on our Cartesia key? Never checked
    reads as not ready."""
    value = (
        await session.execute(
            text("SELECT studio_developer_ready FROM platform_state WHERE id = 1")
        )
    ).scalar()
    return bool(value)


@dataclass(frozen=True, slots=True)
class DeveloperOwnModelRecord:
    """What our developer workspace last answered about our Google key (D-834)."""

    enabled_at: datetime | None
    checked_at: datetime | None
    error_code: str | None

    @property
    def ready(self) -> bool:
        """Confirmed on at least once, and the last check did not fail."""
        return self.enabled_at is not None and self.error_code is None


async def record_developer_own_model_check(
    session: AsyncSession, *, error_code: str | None
) -> None:
    """`record_own_model_check` for our developer workspace, on `platform_state`: a pass
    stamps `checked_at` (and `enabled_at` the first time) and clears the error; a failure
    records only the error."""
    if error_code is None:
        await session.execute(
            text(
                "UPDATE platform_state SET own_model_developer_enabled_at = "
                "COALESCE(own_model_developer_enabled_at, now()), "
                "own_model_developer_checked_at = now(), own_model_developer_error_code = NULL, "
                "updated_at = now() WHERE id = 1"
            )
        )
        return
    await session.execute(
        text(
            "UPDATE platform_state SET own_model_developer_error_code = :code, "
            "updated_at = now() WHERE id = 1"
        ),
        {"code": error_code[:64]},
    )


async def read_developer_own_model(session: AsyncSession) -> DeveloperOwnModelRecord:
    """The developer workspace's last own-model answer; all None until the first."""
    row = (
        await session.execute(
            text(
                "SELECT own_model_developer_enabled_at, own_model_developer_checked_at, "
                "own_model_developer_error_code FROM platform_state WHERE id = 1"
            )
        )
    ).first()
    if row is None:
        return DeveloperOwnModelRecord(enabled_at=None, checked_at=None, error_code=None)
    return DeveloperOwnModelRecord(enabled_at=row[0], checked_at=row[1], error_code=row[2])


async def own_model_workspaces(*, limit: int = 1000) -> list[StudioWorkspace]:
    """Every ACTIVE client workspace where our Google (model) key was confirmed on (D-764),
    the earliest first. A rotation of the key reaches each and the hourly check verifies
    each, as for Studio."""
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT tenant_id, workspace_id, own_model_enabled_at, own_model_checked_at, "
                    "own_model_error_code FROM tenant_engine_workspaces WHERE status = 'active' "
                    "AND own_model_enabled_at IS NOT NULL ORDER BY own_model_enabled_at, "
                    "tenant_id LIMIT :limit"
                ),
                {"limit": limit},
            )
        ).all()
    return [
        StudioWorkspace(
            tenant_id=UUID(str(r[0])),
            workspace_id=str(r[1]),
            enabled_at=r[2],
            checked_at=r[3],
            error_code=r[4],
        )
        for r in rows
        if is_own_workspace(r[1])
    ]


async def record_own_model_check(
    session: AsyncSession, tenant_id: UUID, *, error_code: str | None
) -> None:
    """`record_studio_check` for our Google key: a pass stamps `own_model_checked_at` (and
    `own_model_enabled_at` the first time) and clears the error; a failure records only the
    error."""
    if error_code is None:
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET own_model_enabled_at = "
                "COALESCE(own_model_enabled_at, now()), own_model_checked_at = now(), "
                "own_model_error_code = NULL, updated_at = now() WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
        return
    await session.execute(
        text(
            "UPDATE tenant_engine_workspaces SET own_model_error_code = :code, "
            "updated_at = now() WHERE tenant_id = :tid"
        ),
        {"tid": tenant_id, "code": error_code[:64]},
    )


async def own_model_enabled(session: AsyncSession, tenant_id: UUID) -> bool:
    """Was our Google key confirmed on in this tenant's workspace, in its tenant session?"""
    row = (
        await session.execute(
            text(
                "SELECT own_model_enabled_at FROM tenant_engine_workspaces WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
    ).first()
    return row is not None and row[0] is not None


async def tenant_for_workspace(workspace: str) -> UUID | None:
    """The tenant whose customer workspace this is, whatever its state, from the untenanted
    directory read; None for an id no tenant holds (and for our developer workspace, which
    no tenant row ever records). `workspace_id` is unique, so one id maps to one tenant: this
    is how a delivery naming a workspace finds the one client it may touch."""
    if not is_own_workspace(workspace):
        return None
    async with untenanted_session() as session:
        tenant = (
            await session.execute(
                text("SELECT tenant_id FROM tenant_engine_workspaces WHERE workspace_id = :ws"),
                {"ws": workspace},
            )
        ).scalar()
    return UUID(str(tenant)) if tenant is not None else None


@dataclass(frozen=True, slots=True)
class RetentionRecord:
    """The call retention last confirmed on a client's workspace."""

    days: int | None
    plan_days: int | None
    checked_at: datetime | None
    error_code: str | None


async def record_retention_check(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    days: int | None = None,
    plan_days: int | None = None,
    error_code: str | None = None,
) -> None:
    """Record one push or check of the tenant's call retention, in its tenant session: a
    pass stamps the days confirmed, the plan's ceiling and the time, and clears the error; a
    failure records only the error."""
    if error_code is None:
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET retention_days = :days, "
                "retention_plan_days = :plan, retention_checked_at = now(), "
                "retention_error_code = NULL, updated_at = now() WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id, "days": days, "plan": plan_days},
        )
        return
    await session.execute(
        text(
            "UPDATE tenant_engine_workspaces SET retention_error_code = :code, "
            "updated_at = now() WHERE tenant_id = :tid"
        ),
        {"tid": tenant_id, "code": error_code[:64]},
    )


async def read_retention_record(session: AsyncSession, tenant_id: UUID) -> RetentionRecord:
    row = (
        await session.execute(
            text(
                "SELECT retention_days, retention_plan_days, retention_checked_at, "
                "retention_error_code FROM tenant_engine_workspaces WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
    ).first()
    if row is None:
        return RetentionRecord(days=None, plan_days=None, checked_at=None, error_code=None)
    return RetentionRecord(days=row[0], plan_days=row[1], checked_at=row[2], error_code=row[3])


async def record_developer_retention(session: AsyncSession, *, days: int, plan_days: int) -> None:
    """Record our developer workspace's confirmed `callRetentionDays` and `planRetentionDays`
    (D-809) on `platform_state`, as `record_retention_check` does for a client workspace. A
    failed read records nothing, so the last confirmed answer stands."""
    await session.execute(
        text(
            "UPDATE platform_state SET developer_retention_days = :days, "
            "developer_retention_plan_days = :plan, developer_retention_checked_at = now(), "
            "updated_at = now() WHERE id = 1"
        ),
        {"days": days, "plan": plan_days},
    )


async def read_developer_retention(session: AsyncSession) -> RetentionRecord:
    """What our developer workspace last confirmed; all None until the first read."""
    row = (
        await session.execute(
            text(
                "SELECT developer_retention_days, developer_retention_plan_days, "
                "developer_retention_checked_at FROM platform_state WHERE id = 1"
            )
        )
    ).one()
    return RetentionRecord(days=row[0], plan_days=row[1], checked_at=row[2], error_code=None)


async def workspaces_in_review(*, limit: int = 1000) -> list[WorkspaceRow]:
    """Active client workspaces whose business-details application is being checked, by the
    status last read from the voice platform, ordered by tenant."""
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT tenant_id, status, workspace_id FROM tenant_engine_workspaces "
                    "WHERE status = 'active' AND business_status = 'submitted' "
                    "ORDER BY tenant_id LIMIT :limit"
                ),
                {"limit": limit},
            )
        ).all()
    return [
        WorkspaceRow(tenant_id=UUID(str(r[0])), status=str(r[1]), workspace_id=r[2])
        for r in rows
        if is_own_workspace(r[2])
    ]


__all__ = [
    "NOT_PROVISIONED",
    "OFFBOARD_JOB",
    "OWED_STATES",
    "PROVISION_JOB",
    "WORKSPACE_ENGINES",
    "WORKSPACE_PREFIX",
    "DeveloperOwnModelRecord",
    "RetentionRecord",
    "StudioWorkspace",
    "WorkspaceRow",
    "WorkspaceState",
    "WorkspaceStatus",
    "active_workspaces",
    "active_workspaces_of",
    "developer_studio_ready",
    "engine_has_workspaces",
    "external_ref_for",
    "is_own_workspace",
    "own_model_enabled",
    "own_model_workspaces",
    "own_workspace",
    "queue_workspace_offboarding",
    "queue_workspace_provisioning",
    "read_developer_own_model",
    "read_developer_retention",
    "read_retention_record",
    "read_workspace_state",
    "record_developer_own_model_check",
    "record_developer_retention",
    "record_developer_studio_check",
    "record_own_model_check",
    "record_retention_check",
    "record_studio_check",
    "resolve_workspace",
    "resume_workspace_offboarding",
    "studio_enabled",
    "studio_on_in_workspace",
    "studio_workspaces",
    "tenant_for_workspace",
    "workspace_directory",
    "workspace_for_tenant",
    "workspaces_in_review",
]
