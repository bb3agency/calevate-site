"""Each client's own ThinnestAI customer workspace: provision, keep, offboard (D-693).

Every job here is reached through the outbox or a cron, and every one is idempotent.

* `provision_engine_workspace` finds the customer carrying our reference before it creates
  one (`GET /customers?externalId=`, then `POST /customers` with an `Idempotency-Key`,
  `thinnest-findings/mirror/snapshots/2026-10-08/pages/api-reference/customers.md:18-102`),
  so a retry, a lost response or a second worker never makes a second workspace. A
  workspace the vendor still holds after a deletion is restored rather than replaced
  (`:136-161`). At the plan's customer cap (3 on pay-as-you-go, 100 on Pro, 1,000 on Scale,
  `:191-200`) the vendor answers 402 (`plan_limit` / `plan_required`, `errors.md:156-157`):
  the tenant is left in `plan_limit`, an operator is alarmed, and the client is told its
  account is being set up. Activation owes the move of the tenant's agents into it (D-859,
  `go_live/moves.py`).
* `retry_engine_workspaces` is the daily sweep: every live tenant that has paid and has no
  workspace row (D-697: owed from the first payment) and every tenant whose provisioning is still
  owed is queued through the same job.
* `submit_engine_business_details` sends the client's verified details to its workspace.
* `sweep_engine_workspaces` walks every client workspace each day, bounded and resumable:
  its business-details application read back (an expired one sent again), and whether the
  pre-D-797 clone copies we recorded for it are still there.
* `offboard_engine_workspace` runs when an account closes: numbers released
  (`?confirm=release`), agents deleted, the customer deleted (refused by the vendor while it
  still holds a rented number, so the numbers go first). While a rented number there is
  held (D-860, `workers/number_holds.py`) it does nothing and waits to be queued again.
* `retire_moved_engine_agent` deletes the vendor agent an agent was recreated FROM, after the
  publish that recreated it in the client's workspace committed: never before, so a live
  agent is never stranded.

Ids and counts in every log line and alarm (hard rule 6).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import jittered_delay_s, ladder_delay_s
from calevate_shared.engine_scope import scope_of
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.engine_moves import LEAVE_GRACE, answers_a_number
from apps.api.agents.service import retire_in_call_actions
from apps.api.billing.first_payment import PAID_TENANT_SQL
from apps.api.campaigns.engine_business_details import (
    queue_waiting_moves,
    refresh_business_details,
    submit_business_details,
)
from apps.api.campaigns.engine_numbers import (
    LAPSED_BUSINESS_STATUSES,
    alarm_lapsed_business_details,
    engine_number_provider,
)
from apps.api.campaigns.number_holds import open_holds
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.result import rowcount_of
from apps.api.db.session import admin_session, tenant_session
from apps.api.engine import engine_for, get_engine, on_engine, reachable_among
from apps.api.engine.catalogue import HostsVoices
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON
from apps.api.engine.thinnest_customers import PLAN_CUSTOMER_CAPS, thinnest_customers
from apps.api.engine.thinnest_numbers import thinnest_numbers
from apps.api.engine.thinnest_workspace import in_workspace
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.go_live.moves import queue_agent_move
from apps.api.kb.service import release_test_copy_claims
from apps.api.reliability.agent_calls import call_not_kept
from apps.api.reliability.engine_actions import call_connected_on
from apps.api.reliability.engine_webhooks import retire_agent_webhook
from apps.api.reliability.service import enqueue_outbox
from apps.api.tenancy.call_lines import (
    queue_call_lines_sync,
    read_call_lines,
    record_engine_call_lines,
)
from apps.api.tenancy.engine_retention import queue_retention_sync
from apps.api.tenancy.engine_workspace import (
    OWED_STATES,
    WORKSPACE_ENGINES,
    engine_has_workspaces,
    external_ref_for,
    is_own_workspace,
    queue_workspace_provisioning,
    read_workspace_state,
    resume_workspace_offboarding,
    workspace_directory,
    workspaces_in_review,
)
from apps.workers.fleet_walk import WalkCursor
from apps.workers.workspace_walk import WalkReport, walk_workspaces

log = get_logger(__name__)

SUBMIT_JOB: Final = "submit_engine_business_details"
RETIRE_JOB: Final = "retire_moved_engine_agent"
#: `compliance/engine_dnc.ENGINE_DNC_PUSH_JOB`, spelled here so the enqueue below is checkable.
DNC_PUSH_JOB: Final = "push_engine_dnc"

#: The customer's time zone (customers.md:57). Every client is in India.
CUSTOMER_TIMEZONE: Final = "Asia/Kolkata"

#: The vendor's codes for "your plan does not allow another customer" (errors.md:156-158).
PLAN_CODES: Final = frozenset({"plan_limit", "plan_required", "payment_required"})

#: Tenants queued per sweep tick, so a backfill of a long tenant list is spread over days
#: rather than spent against the vendor's rate limit in one minute.
PROVISION_SWEEP_BUDGET: Final = 50

#: Suppressions per do-not-call push job when a new workspace is filled from our list.
DNC_BACKFILL_CHUNK: Final = 200

_RETRY_AFTER_S: Final = (60.0, 600.0)
_LIVE_CALL_RETRY_S: Final = 300.0
#: How long a deletion waits for our copies of the agent's calls before an operator is told:
#: the time `recording_watch.COPY_GRACE` gives a recording to arrive.
_CALLS_KEPT_WITHIN: Final = timedelta(hours=2)
#: The first wait outlasts an ordinary settlement; the two together, `_CALLS_KEPT_WITHIN`.
_CALLS_KEPT_RETRY_S: Final = (900.0, 6600.0)


def _retry_or_give_up(exc: Exception, attempt: int) -> None:
    permanent = isinstance(exc, ProblemError) and exc.kind in ("validation", "business_rule")
    if not permanent and attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc


def _is_plan_refusal(exc: EngineRejectedError) -> bool:
    return exc.vendor_status == 402 or (exc.vendor_code or "") in PLAN_CODES


#: The states a provisioning pass may move a workspace out of. A closure that lands while
#: the pass is at the vendor sets `offboarding`, and nothing the pass learns may undo it.
_PROVISIONING_OWNS: Final = "status NOT IN ('offboarding', 'deleted')"


async def _set_state(tenant_id: UUID, *, status: str, code: str | None, attempt: bool) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET status = :status, last_error_code = :code, "
                "attempts = attempts + :inc, updated_at = now() "
                f"WHERE tenant_id = :tid AND {_PROVISIONING_OWNS}"
            ),
            {"status": status, "code": code, "inc": 1 if attempt else 0, "tid": tenant_id},
        )


def _plan_cap() -> int:
    return PLAN_CUSTOMER_CAPS[get_settings().thinnest_customer_plan]


# --- provisioning ---------------------------------------------------------------------


async def _org(tenant_id: UUID) -> tuple[str, bool] | None:
    """`(name, open)` for the tenant, or None when it does not exist."""
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT name, status, deleted_at FROM organizations WHERE id = :tid"),
                {"tid": tenant_id},
            )
        ).first()
    if row is None:
        return None
    return str(row[0]), row[2] is None and row[1] != "churned"


async def _activate(tenant_id: UUID, workspace: str) -> bool:
    """Record the workspace as the tenant's, and owe it the follow-ups, in one transaction:
    the business details (sent once the KYC record is verified), its calls at once, and the
    tenant's existing do-not-call list, pushed in chunks. False when the account closed
    while the workspace was being made: it is then recorded for its offboarding instead."""
    from apps.api.campaigns.engine_business_details import queue_business_details_submission

    async with tenant_session(tenant_id) as session:
        activated = await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET status = 'active', workspace_id = :ws, "
                "provisioned_at = COALESCE(provisioned_at, now()), last_error_code = NULL, "
                "deleted_at = NULL, updated_at = now() "
                f"WHERE tenant_id = :tid AND {_PROVISIONING_OWNS}"
            ),
            {"ws": workspace, "tid": tenant_id},
        )
        if rowcount_of(activated) == 0:
            # The offboarding job needs the workspace's id to delete it and found none when
            # it ran, so the id is recorded under `offboarding` and the job queued again.
            owed = await session.execute(
                text(
                    "UPDATE tenant_engine_workspaces SET workspace_id = :ws, "
                    "provisioned_at = COALESCE(provisioned_at, now()), updated_at = now() "
                    "WHERE tenant_id = :tid AND status = 'offboarding'"
                ),
                {"ws": workspace, "tid": tenant_id},
            )
            if rowcount_of(owed):
                await resume_workspace_offboarding(session, tenant_id=tenant_id)
            else:
                log.error(
                    "engine_workspace_made_after_delete",
                    extra={"tenant_id": str(tenant_id), "workspace_id": workspace},
                )
            return False
        await queue_business_details_submission(session, tenant_id=tenant_id)
        # How many calls at once the client may have there (F7), owed from the start.
        await queue_call_lines_sync(session, tenant_id=tenant_id)
        # How long the platform keeps its calls, from the client's own policy (D-798).
        await queue_retention_sync(session, tenant_id=tenant_id)
        # The agents a trial or a pre-D-693 account left in our developer workspace move in
        # (D-859), keeping their state.
        await queue_agent_move(session, tenant_id=tenant_id, workspace=workspace)
        ids = [
            str(row)
            for row in (
                await session.execute(
                    text("SELECT id FROM dnc_list WHERE tenant_id = :tid ORDER BY id"),
                    {"tid": tenant_id},
                )
            ).scalars()
        ]
        for start in range(0, len(ids), DNC_BACKFILL_CHUNK):
            await enqueue_outbox(
                session,
                job=DNC_PUSH_JOB,
                payload={
                    "tenant_id": str(tenant_id),
                    "dnc_ids": ids[start : start + DNC_BACKFILL_CHUNK],
                },
            )
    log.info("engine_workspace_active", extra={"tenant_id": str(tenant_id)})
    return True


async def provision_engine_workspace(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Find or create the tenant's customer workspace; never two."""
    tenant_id = UUID(str(payload["tenant_id"]))
    if not engine_has_workspaces():
        return "not_applicable"
    org = await _org(tenant_id)
    if org is None:
        return "no_tenant"
    name, is_open = org
    async with tenant_session(tenant_id) as session:
        state = await read_workspace_state(session, tenant_id)
    if state.active:
        return "already_active"
    if not is_open or state.status in ("offboarding", "deleted"):
        return "not_owed"
    ref = external_ref_for(tenant_id)
    customers = thinnest_customers()
    try:
        # Our own id first, so it can never be recorded as this client's: both are `org_…`.
        developer = await customers.developer_workspace_id()
        found = await customers.find(ref)
        if found is None:
            archived = await customers.find(ref, archived=True)
            if archived is not None:
                found = await customers.restore(archived.workspace_id)
        if found is None:
            try:
                found = await customers.create(
                    name=name, external_id=ref, timezone=CUSTOMER_TIMEZONE
                )
            except EngineRejectedError as exc:
                if exc.vendor_status != 409:
                    raise
                # Our reference is taken: a create that raced this one, or one whose answer
                # was lost. Either way the workspace exists; read it.
                found = await customers.find(ref)
                if found is None:
                    raise
    except EngineRejectedError as exc:
        if _is_plan_refusal(exc):
            await _set_state(
                tenant_id, status="plan_limit", code=exc.vendor_code or "plan_limit", attempt=True
            )
            alert(
                "CORE_LOGIC",
                "engine_workspace_plan_limit",
                detail=(
                    "a client could not be given its own voice workspace because the voice "
                    "platform plan's customer limit is reached (the plan is set as "
                    f"{get_settings().thinnest_customer_plan}, which allows {_plan_cap()}; a "
                    "deleted workspace counts until it is erased). Until it has one, the client "
                    "cannot publish an agent or buy a number. Upgrade the plan in the voice "
                    "platform's console and update the ThinnestAI plan setting; the daily sweep "
                    "then provisions it, or use Retry on the client's admin page."
                ),
                tenant_id=str(tenant_id),
            )
            return "plan_limit"
        await _provision_failed(ctx, tenant_id, exc)
        raise
    except Exception as exc:
        await _provision_failed(ctx, tenant_id, exc)
        raise
    if found.workspace_id == developer or not is_own_workspace(found.workspace_id):
        await _set_state(
            tenant_id, status="failed", code="engine_workspace_is_developer", attempt=True
        )
        alert(
            "WORKER_TERMINAL",
            "engine_workspace_provisioning_failed",
            detail=(
                "the voice platform answered a client's own workspace with our developer "
                "workspace's id; it was not recorded, because a client's writes there would "
                "reach every legacy client. Check the customer list in the voice platform."
            ),
            tenant_id=str(tenant_id),
        )
        return "refused_developer_workspace"
    return "active" if await _activate(tenant_id, found.workspace_id) else "closed_meanwhile"


async def _provision_failed(job_ctx: dict[str, Any], tenant_id: UUID, exc: Exception) -> None:
    code = exc.code if isinstance(exc, ProblemError) else type(exc).__name__
    await _set_state(tenant_id, status="failed", code=str(code)[:64], attempt=True)
    _retry_or_give_up(exc, job_try(job_ctx))
    alert(
        "WORKER_TERMINAL",
        "engine_workspace_provisioning_failed",
        detail=(
            "a client's own voice workspace could not be created or found, so it cannot "
            f"publish an agent or buy a number ({code}). The daily sweep tries again; use "
            "Retry on the client's admin page once the cause is fixed."
        ),
        tenant_id=str(tenant_id),
    )


#: Live tenants, each with whether it has made its first payment (`PAID_TENANT_SQL`, the
#: one definition of "owed a workspace" since D-697).
_LIVE_TENANTS: Final = (
    f"SELECT o.id, {PAID_TENANT_SQL} FROM organizations o "
    "WHERE o.deleted_at IS NULL AND o.status <> 'churned' ORDER BY o.id"
)


async def retry_engine_workspaces(ctx: dict[str, Any]) -> str:
    """Daily. Queue provisioning for every live tenant that has PAID and has no workspace
    yet (D-697: a workspace is owed from the first payment, which queues it at once; this is
    the backfill if that job was lost), and for every tenant whose provisioning is still
    owed — including one an operator asked for by hand. Bounded per tick; the rows it
    writes are its progress."""
    if not engine_has_workspaces():
        return "not_applicable"
    async with admin_session() as directory:
        paid = {
            UUID(str(row[0])): bool(row[1])
            for row in (await directory.execute(text(_LIVE_TENANTS))).all()
        }
    tenants = list(paid)
    rows = {row.tenant_id: row for row in await workspace_directory()}
    owed = [
        tenant_id
        for tenant_id in tenants
        if (tenant_id not in rows and paid[tenant_id])
        or (tenant_id in rows and rows[tenant_id].status in OWED_STATES)
    ]
    # Rotated from the last tenant queued: a `failed` or `plan_limit` row stays owed until it
    # succeeds, so in id order more than a budget's worth of them would take every tick and
    # the tenants behind them would never be queued.
    cursor = WalkCursor("engine_workspace_sweep")
    queued = 0
    for tenant_id in (await cursor.order(owed))[:PROVISION_SWEEP_BUDGET]:
        try:
            async with tenant_session(tenant_id) as session:
                queued += await queue_workspace_provisioning(session, tenant_id=tenant_id)
        except Exception as exc:
            log.warning(
                "engine_workspace_sweep_tenant_failed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
        await cursor.reached(tenant_id)
    deferred = max(len(owed) - PROVISION_SWEEP_BUDGET, 0)
    log.info(
        "engine_workspace_sweep",
        extra={"tenants": len(tenants), "owed": len(owed), "queued": queued, "deferred": deferred},
    )
    return f"owed={len(owed)} queued={queued} deferred={deferred}"


# --- business details -----------------------------------------------------------------


async def submit_engine_business_details(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Send the client's verified business details to its own workspace. A no-op until both
    the workspace is active and the KYC record is verified; whichever comes second queues
    this again."""
    tenant_id = UUID(str(payload["tenant_id"]))
    if not engine_has_workspaces():
        return "not_applicable"
    try:
        details = await submit_business_details(tenant_id)
    except ProblemError as exc:
        if exc.code in (
            "engine_workspace_not_provisioned",
            "business_details_kyc_not_verified",
        ):
            log.info(
                "engine_business_details_not_ready",
                extra={"tenant_id": str(tenant_id), "reason": exc.code},
            )
            return exc.code
        _retry_or_give_up(exc, job_try(ctx))
        _submit_failed(tenant_id, exc.code)
        raise
    except Exception as exc:
        _retry_or_give_up(exc, job_try(ctx))
        _submit_failed(tenant_id, type(exc).__name__)
        raise
    return details.status


def _submit_failed(tenant_id: UUID, code: str) -> None:
    alert(
        "WORKER_TERMINAL",
        "engine_business_details_submit_failed",
        detail=(
            "a verified client's business details could not be sent to its own voice "
            f"workspace ({code}), so it cannot buy a number yet. Check the business "
            "certificate on its KYC page, then use Send again on its admin page."
        ),
        tenant_id=str(tenant_id),
    )


async def _business_details_leg(tenant_id: UUID, tally: dict[str, int]) -> None:
    """Read one workspace's application back; send an expired one again; alarm when one
    becomes rejected or suspended (an alarm per change, not per day)."""
    async with tenant_session(tenant_id) as session:
        before = (await read_workspace_state(session, tenant_id)).business_status
    details = await refresh_business_details(tenant_id)
    if details.status != before:
        tally["changed"] += 1
        # Ids and statuses only (hard rule 6): the review note is about the client's papers.
        log.info(
            "engine_business_details_changed",
            extra={"tenant_id": str(tenant_id), "from": before, "to": details.status},
        )
        if details.status in LAPSED_BUSINESS_STATUSES - {"expired"}:
            alarm_lapsed_business_details(details, tenant_id=tenant_id)
    if details.status == "expired":
        async with tenant_session(tenant_id) as session:
            await enqueue_outbox(session, job=SUBMIT_JOB, payload={"tenant_id": str(tenant_id)})
        tally["resent"] += 1
    if details.status == "accepted":
        # A Calevate number recorded for an already-approved client and never moved (the
        # record step's move refused or predates it): the reading that turns `accepted`
        # queues these too, but only once, so the daily walk catches any left behind.
        async with tenant_session(tenant_id) as session:
            tally["moves_queued"] += await queue_waiting_moves(session, tenant_id=tenant_id)


async def _clone_leg(
    engine: object, tenant_id: UUID, workspace: str, tally: dict[str, int]
) -> None:
    """Every pre-D-797 clone copy we recorded for this workspace is still there; a copy the
    vendor no longer holds is forgotten, so deleting our clone (`shared_clones.forget_clone`)
    does not try to delete it again. Nothing records a new copy: client agents speak our
    clones as shared (D-797)."""
    if not isinstance(engine, HostsVoices):
        return
    async with tenant_session(tenant_id) as session:
        copies = (
            await session.execute(
                text(
                    "SELECT id, vendor_voice_id FROM engine_voice_clone_copies "
                    "WHERE tenant_id = :tid AND workspace_id = :ws ORDER BY id"
                ),
                {"tid": tenant_id, "ws": workspace},
            )
        ).all()
    for copy_id, vendor_voice_id in copies:
        with in_workspace(workspace):
            held = await engine.find_voice_clone(str(vendor_voice_id))
        if held is None:
            async with tenant_session(tenant_id) as session:
                await session.execute(
                    text("DELETE FROM engine_voice_clone_copies WHERE id = :id"), {"id": copy_id}
                )
            tally["clones_forgotten"] += 1


async def _call_lines_leg(tenant_id: UUID, workspace: str, *, repair: bool) -> str:
    """Send the client's calls at once to its workspace (F7). `repair` reads the vendor's
    value first and writes only when it differs. The write reads the value back itself
    (`set_customer_call_lines` refuses an answer naming another cap)."""
    async with tenant_session(tenant_id) as session:
        wanted = (await read_call_lines(session, tenant_id=tenant_id)).lines
    customers = thinnest_customers()
    if repair:
        held = await customers.read_customer_call_lines(workspace)
        if held == wanted:
            # Recorded here too, so a value set before the read-back was stored, or one whose
            # sync was lost, is confirmed by the next sweep.
            await _record_call_lines(tenant_id, held)
            return "in_step"
        # Only our key reaches a customer workspace, so a different cap there was changed in
        # the vendor's console or by a sync that never landed. It is set back below; the
        # alarm is so someone finds out which.
        alert(
            "CORE_LOGIC",
            "engine_call_lines_drift",
            detail=(
                f"a client's own voice workspace held {held} calls at once while we had "
                f"{wanted}; it was set back. Find out who changed it on the voice platform."
            ),
            tenant_id=str(tenant_id),
        )
    held = await customers.set_customer_call_lines(workspace, wanted)
    await _record_call_lines(tenant_id, held)
    return "repaired" if repair else "set"


async def _record_call_lines(tenant_id: UUID, held: int) -> None:
    """The workspace read `held` back: record it, closing a request it answers."""
    async with tenant_session(tenant_id) as session:
        await record_engine_call_lines(session, tenant_id=tenant_id, held=held)


async def sync_engine_call_lines(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """From the outbox: the client's calls at once sent to its own workspace, at provisioning
    and whenever an operator changes it (`tenancy/call_lines`). A client without an active
    workspace of its own has nothing to send: a trial's cap is the dial gate's."""
    tenant_id = UUID(str(payload["tenant_id"]))
    if not engine_has_workspaces():
        return "not_applicable"
    async with tenant_session(tenant_id) as session:
        state = await read_workspace_state(session, tenant_id)
    if not state.active or state.workspace_id is None or not is_own_workspace(state.workspace_id):
        return "no_workspace"
    try:
        return await _call_lines_leg(tenant_id, state.workspace_id, repair=False)
    except Exception as exc:
        _retry_or_give_up(exc, job_try(ctx))
        raise


async def sweep_engine_workspaces(ctx: dict[str, Any]) -> str:
    """Daily. For each active client workspace, bounded and resumable: its business-details
    application, and whether the pre-D-797 clone copies we recorded for it are still there.
    Its calls at once are read back and a value changed in the vendor's console is set again
    (F7). Whether a Studio workspace is still on our Cartesia key is the hourly
    `studio_voice_key.sweep_studio_workspaces` (D-717). One workspace's failure is logged and
    the walk goes on."""
    if not engine_has_workspaces():
        return "not_applicable"
    engine = get_engine()
    tally = dict.fromkeys(
        (
            "changed",
            "resent",
            "unreadable",
            "clones_forgotten",
            "call_lines_repaired",
            "moves_queued",
        ),
        0,
    )
    report = WalkReport()
    async for visit in walk_workspaces("engine_workspaces", include_developer=False, report=report):
        assert visit.tenant_id is not None and visit.workspace is not None
        try:
            if engine_number_provider() is not None:
                await _business_details_leg(visit.tenant_id, tally)
            await _clone_leg(engine, visit.tenant_id, visit.workspace, tally)
            if await _call_lines_leg(visit.tenant_id, visit.workspace, repair=True) == "repaired":
                tally["call_lines_repaired"] += 1
        except ProblemError as exc:
            tally["unreadable"] += 1
            log.warning(
                "engine_workspace_sweep_leg_failed",
                extra={"tenant_id": str(visit.tenant_id), "code": exc.code},
            )
        except Exception as exc:
            # A database error or a timeout is this workspace's alone; the walk goes on.
            tally["unreadable"] += 1
            log.error(
                "engine_workspace_sweep_leg_crashed",
                extra={"tenant_id": str(visit.tenant_id), "error": type(exc).__name__},
            )
    summary = " ".join(f"{key}={value}" for key, value in tally.items())
    return f"visited={report.visited} deferred={report.deferred} {summary}"


#: Applications re-read per tick of the in-review poll. One GET each; the estate is at most
#: the plan's customer cap (PAYG 3, Pro 100, Scale 1,000).
IN_REVIEW_POLL_BUDGET: Final = 100


async def poll_business_details_in_review(ctx: dict[str, Any]) -> str:
    """Every few minutes, re-read the business-details applications still being checked.

    The voice platform documents no webhook for this (the events `api-reference/webhooks/
    create-webhook.md` lists are calls, leads, conversations, campaigns and opt-outs) and
    says "Checks usually finish in minutes" (`api-reference/phone-numbers/
    get-business-details.md`, docs.thinnest.ai read 10 Oct 2026). Left to the daily sweep, a
    client approved in five minutes waited up to a day to buy a number. Only `submitted`
    rows are read, so a settled estate costs one directory query a tick.
    """
    del ctx
    if not engine_has_workspaces() or engine_number_provider() is None:
        return "not_applicable"
    rows = await workspaces_in_review(limit=IN_REVIEW_POLL_BUDGET)
    tally = dict.fromkeys(("changed", "resent", "unreadable"), 0)
    for row in rows:
        try:
            await _business_details_leg(row.tenant_id, tally)
        except ProblemError as exc:
            tally["unreadable"] += 1
            log.warning(
                "engine_business_details_poll_failed",
                extra={"tenant_id": str(row.tenant_id), "code": exc.code},
            )
        except Exception as exc:
            # Rows are read in tenant order, so one that crashes and ends the poll would
            # stop every application after it on every tick.
            tally["unreadable"] += 1
            log.error(
                "engine_business_details_poll_crashed",
                extra={"tenant_id": str(row.tenant_id), "error": type(exc).__name__},
            )
    summary = " ".join(f"{key}={value}" for key, value in tally.items())
    return f"in_review={len(rows)} {summary}"


# --- offboarding ----------------------------------------------------------------------


_NUMBERS_SQL: Final = (
    "SELECT id, engine_number_ref FROM phone_numbers WHERE provider = :provider "
    "AND released_at IS NULL AND engine_number_ref IS NOT NULL ORDER BY created_at, id"
)
_ROUTES_SQL: Final = (
    "SELECT r.engine_agent_ref, r.agent_id FROM engine_agent_routes r "
    "WHERE r.tenant_id = :tid AND r.engine = :engine AND r.active ORDER BY r.engine_agent_ref"
)


async def offboard_engine_workspace(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Release the closed account's numbers, delete its agents, delete its customer, on the
    engine that has workspaces, whether or not it is still the selected one."""
    engine = reachable_among(WORKSPACE_ENGINES)
    if engine is None:
        return "not_applicable"
    with on_engine(engine):
        return await _offboard(ctx, payload)


async def _offboard(job_ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, workspace_id FROM tenant_engine_workspaces "
                    "WHERE tenant_id = :tid"
                ),
                {"tid": tenant_id},
            )
        ).first()
    if row is None or row[0] != "offboarding" or not row[1]:
        return "not_owed"
    async with tenant_session(tenant_id) as session:
        held = len(await open_holds(session))
    if held:
        # The closed account's rented numbers are held (D-860). Its agents stay so that a
        # reopening inside the hold gives each number back to the agent it answered for, and
        # the customer stays because the platform will not delete one that rents a number.
        # The hold job queues this again when the last hold ends in a release.
        log.info(
            "engine_workspace_offboarding_waits", extra={"tenant_id": str(tenant_id), "held": held}
        )
        return f"waiting_for_holds={held}"
    workspace = str(row[1])
    engine = get_engine()
    released = deleted = 0
    try:
        provider = engine_number_provider()
        async with tenant_session(tenant_id) as session:
            numbers = (
                (await session.execute(text(_NUMBERS_SQL), {"provider": provider})).all()
                if provider
                else []
            )
        for number_id, ref in numbers:
            if scope_of(str(ref)) != workspace:
                continue
            # No refund of the current month (release-phone-number.md:7); the account is
            # closed, so ours stopped with it.
            await thinnest_numbers().release(str(ref))
            async with tenant_session(tenant_id) as session:
                await session.execute(
                    text(
                        "UPDATE phone_numbers SET released_at = now(), agent_id = NULL, "
                        "updated_at = now() WHERE id = :id AND released_at IS NULL"
                    ),
                    {"id": number_id},
                )
            released += 1
        async with tenant_session(tenant_id) as session:
            routes = (
                await session.execute(text(_ROUTES_SQL), {"tid": tenant_id, "engine": engine.name})
            ).all()
        for ref, agent_id in routes:
            if scope_of(str(ref)) != workspace:
                continue
            await retire_in_call_actions(agent_id=UUID(str(agent_id)), ref=str(ref))
            await engine.delete_agent(str(ref))
            async with tenant_session(tenant_id) as session:
                await session.execute(
                    text(
                        "UPDATE engine_agent_routes SET active = false, updated_at = now() "
                        "WHERE engine = :engine AND engine_agent_ref = :ref"
                    ),
                    {"engine": engine.name, "ref": str(ref)},
                )
            deleted += 1
        await thinnest_customers().delete(workspace)
    except Exception as exc:
        _retry_or_give_up(exc, job_try(job_ctx))
        alert(
            "WORKER_TERMINAL",
            "engine_workspace_offboarding_failed",
            detail=(
                "a closed client's own voice workspace could not be fully offboarded "
                f"({type(exc).__name__}; {released} number(s) released, {deleted} agent(s) "
                "deleted so far). A rented number left there is still charged to us monthly. "
                "Use Offboard again on the client's admin page, or release it in the voice "
                "platform's console."
            ),
            tenant_id=str(tenant_id),
        )
        raise
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET status = 'deleted', deleted_at = now(), "
                "updated_at = now() WHERE tenant_id = :tid AND status = 'offboarding'"
            ),
            {"tid": tenant_id},
        )
    log.info(
        "engine_workspace_offboarded",
        extra={"tenant_id": str(tenant_id), "released": released, "agents_deleted": deleted},
    )
    return f"released={released} agents_deleted={deleted}"


# --- a recreated agent's old vendor agent -----------------------------------------------


#: Something still naming the vendor agent this job was told to delete: a publish after the
#: retirement made a holder again and the platform's `create_agent` found this same agent
#: by its name tag (D-1003, D-1018). A line or campaign not archived; and, only in a client's
#: own workspace, an agent or a test copy. Every path giving back a copy there removes the
#: copy row before owing this job (the idle sweep, a Start's give-back, a document a copy
#: would not let go of), so a row naming it is a test call that made it again. In our
#: developer workspace neither counts: closing an account owes every agent it still names
#: there (`service.retire_developer_workspace_agents`), and the copy sweep
#: (`workers/agent_moves`) owes a copy with its row still in place, which the job deletes
#: itself below.
_HELD_AGAIN_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM inbound_lines WHERE engine_agent_ref = :ref "
    "AND archived_at IS NULL) "
    "OR EXISTS (SELECT 1 FROM campaigns WHERE engine_agent_ref = :ref AND archived_at IS NULL) "
    "OR (CAST(:scoped AS boolean) AND (EXISTS (SELECT 1 FROM agents "
    "WHERE engine_agent_ref = :ref AND deleted_at IS NULL) "
    "OR EXISTS (SELECT 1 FROM agent_test_copies WHERE engine_agent_ref = :ref)))"
)


_LEFT_SQL: Final = text(
    "SELECT r.agent_id, r.inbound_line_id, r.left_at IS NULL OR NOT r.active, "
    "r.left_at > now() - make_interval(secs => :grace), "
    "EXISTS (SELECT 1 FROM calls c WHERE c.engine_agent_ref = r.engine_agent_ref "
    "AND c.status IN ('queued', 'ringing', 'in_progress') "
    "AND c.created_at > now() - make_interval(secs => :horizon)) "
    "FROM engine_agent_routes r WHERE r.engine = :engine AND r.engine_agent_ref = :ref"
)


async def _left_stays(session: AsyncSession, engine: str, ref: str) -> str | None:
    """Why an engine agent left on `engine` is not to be deleted now, or None when it is:
    back in use, left a moment ago, answering a number held there, or with a call on it."""
    row = (
        await session.execute(
            _LEFT_SQL,
            {
                "engine": engine,
                "ref": ref,
                "grace": LEAVE_GRACE.total_seconds(),
                "horizon": ENGINE_LINE_HORIZON.total_seconds(),
            },
        )
    ).first()
    if row is None or row[2]:
        return "not_left"
    if row[3]:
        return "too_soon"
    if await answers_a_number(
        session,
        engine=engine,
        agent_id=UUID(str(row[0])),
        line_id=None if row[1] is None else UUID(str(row[1])),
    ):
        return "answers_a_number"
    return "left_live" if row[4] else None


async def retire_moved_engine_agent(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Delete the vendor agent an agent was recreated FROM: in its client's own workspace
    (D-693), or on another engine (D-1097, `left`). Queued by the publish that recreated it, so
    it runs only once the new agent is verified and committed. Waits while the old agent still
    has a call connected, on the engine that made it, and, where deleting an agent
    deletes its calls, until every one of them is charged and its recording is ours.

    One left on another engine is also kept while it answers a number that engine holds, and
    its failures raise no alarm: `engine_switch.settle_left_engine_agents` asks again every
    hour and the switch screen counts what is still there, which matters because the usual
    reason to leave an engine is that it has stopped answering."""
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    old_ref = str(payload["old_ref"])
    left = bool(payload.get("left"))
    engine = engine_for(old_ref)
    attempt = job_try(ctx)
    async with tenant_session(tenant_id) as session:
        held = (
            await session.execute(
                text(_HELD_AGAIN_SQL),
                {"ref": old_ref, "scoped": left or scope_of(old_ref) is not None},
            )
        ).scalar()
        stays = await _left_stays(session, engine.name, old_ref) if left and not held else None
    if held:
        log.info("engine_agent_retire_skipped_held_again", extra={"agent_id": str(agent_id)})
        return "held_again"
    if stays == "too_soon":
        raise Retry(defer=LEAVE_GRACE.total_seconds())
    if stays is not None:
        return stays
    try:
        if await call_connected_on(engine=engine.name, engine_agent_ref=old_ref):
            if attempt < WORKER_MAX_TRIES:
                raise Retry(defer=jittered_delay_s(_LIVE_CALL_RETRY_S, floor_s=_LIVE_CALL_RETRY_S))
            if left:
                return "left_live"
            alert(
                "WORKER_TERMINAL",
                "engine_agent_retire_failed",
                detail=(
                    "an agent recreated in its client's own voice workspace still had a call "
                    "on its old copy after every retry, so the old copy was left standing. It "
                    "answers nothing new; delete it in the voice platform's console once the "
                    "call ends."
                ),
                agent_id=str(agent_id),
            )
            return "left_live"
        if engine.capabilities.agent_delete_removes_calls:
            owed = await call_not_kept(
                engine, tenant_id=tenant_id, agent_id=agent_id, engine_agent_ref=old_ref
            )
            if owed is not None:
                if datetime.now(UTC) - owed.since < _CALLS_KEPT_WITHIN:
                    if left:
                        return "calls_not_kept"
                    if attempt < WORKER_MAX_TRIES:
                        raise Retry(defer=ladder_delay_s(_CALLS_KEPT_RETRY_S, attempt))
                alert(
                    "WORKER_TERMINAL",
                    "engine_agent_calls_not_kept",
                    detail=(
                        f"an agent on {engine.name} is not in use any more and was not deleted: "
                        "deleting it there deletes its calls, and this call is not yet charged "
                        "or its recording is not yet copied."
                    ),
                    agent_id=str(agent_id),
                    call_id=str(owed.call_id),
                )
                return "calls_not_kept"
        await retire_in_call_actions(agent_id=agent_id, ref=old_ref)
        async with tenant_session(tenant_id) as session:
            await retire_agent_webhook(session, engine=engine.name, engine_agent_ref=old_ref)
        await engine.delete_agent(old_ref)
    except Retry:
        raise
    except Exception as exc:
        # A call that connected after the check above: ThinnestAI refuses the delete with
        # `409 agent_on_live_call` (docs.thinnest.ai api-reference/errors, read 11 Oct
        # 2026), so it is waited out like the connected call it is.
        if (
            isinstance(exc, EngineRejectedError)
            and exc.vendor_code == "agent_on_live_call"
            and attempt < WORKER_MAX_TRIES
        ):
            raise Retry(
                defer=jittered_delay_s(_LIVE_CALL_RETRY_S, floor_s=_LIVE_CALL_RETRY_S)
            ) from exc
        if left:
            log.warning(
                "left_engine_agent_not_retired",
                extra={
                    "agent_id": str(agent_id),
                    "engine": engine.name,
                    "reason": exc.code if isinstance(exc, ProblemError) else type(exc).__name__,
                },
            )
            return "left_refused"
        _retry_or_give_up(exc, attempt)
        alert(
            "WORKER_TERMINAL",
            "engine_agent_retire_failed",
            detail=(
                "the old copy of an agent recreated in its client's own voice workspace could "
                f"not be deleted ({type(exc).__name__}). It answers nothing new; delete it in "
                "the voice platform's console."
            ),
            agent_id=str(agent_id),
        )
        raise
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE engine_agent_routes SET active = false, updated_at = now() "
                "WHERE engine = :engine AND engine_agent_ref = :ref"
            ),
            {"engine": engine.name, "ref": old_ref},
        )
        if left:
            # Its knowledge copies went with it.
            await session.execute(
                text(
                    "DELETE FROM engine_kb_routes k USING engine_agent_routes r "
                    "WHERE r.engine_agent_ref = :ref AND k.tenant_id = r.tenant_id "
                    "AND k.agent_id = r.agent_id AND k.engine = :engine "
                    "AND k.variant_id IS NULL AND NOT k.test_copy AND k.campaign_id IS NULL "
                    "AND k.inbound_line_id IS NOT DISTINCT FROM r.inbound_line_id"
                ),
                {"engine": engine.name, "ref": old_ref},
            )
        # A retired test copy (D-859, option A) is gone, and its knowledge with it (D-964);
        # the next test call makes another, given every live source again.
        retired_copy = await session.execute(
            text("DELETE FROM agent_test_copies WHERE engine_agent_ref = :ref"), {"ref": old_ref}
        )
        if rowcount_of(retired_copy):
            await release_test_copy_claims(session, tenant_id=tenant_id, agent_id=agent_id)
    log.info("engine_agent_retired_after_move", extra={"agent_id": str(agent_id)})
    return "retired"


__all__ = [
    "PLAN_CODES",
    "RETIRE_JOB",
    "SUBMIT_JOB",
    "offboard_engine_workspace",
    "poll_business_details_in_review",
    "provision_engine_workspace",
    "retire_moved_engine_agent",
    "retry_engine_workspaces",
    "submit_engine_business_details",
    "sweep_engine_workspaces",
    "sync_engine_call_lines",
]
