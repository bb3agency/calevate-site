"""One wall-clock budget for the fleet-wide walks, so none of them is killed mid-pass.

WHY A BUDGET AT ALL (D-369, generalised). Several crons walk the whole client directory
one `tenant_session` at a time, because the tables they ask about are FORCE-RLS'd and a
cross-tenant probe would need an exemption. That cost grows with the client list rather
than with the data: `retention._due_tenants` records the measurement for exactly this
shape on the development database — ~16k organizations, ~3 minutes of round-trips.

`WorkerSettings.job_timeout` is 300 seconds, and what happens past it is the part that
matters. READ OFF THE INSTALLED SOURCE (arq 0.28.0, `arq/worker.py:594-634`), because the
obvious guess is wrong in the direction that matters: `run_job` awaits the job as
`asyncio.wait_for(task, timeout_s)`, so a job that overruns is cancelled and the WORKER
sees `TimeoutError` — which is none of `Retry`, `RetryJob` or `CancelledError`, the three
`retry_jobs` honours. The job is therefore FINISHED ON ITS FIRST ATTEMPT, whatever
`max_tries` says, and the only trace is `logger.exception('%6.2fs ! %s failed, ...')` —
a template `settings.ARQ_TERMINAL_MESSAGES` does not carry, so no alert fires either.

Three consequences, and the third is the one that made this a shared instrument rather
than one job's constant:

* the tail of the walk is never reached, and grows worse as the fleet grows — the failure
  repairs in the wrong direction;
* nothing says so. A weekly job whose pass is cut in half looks exactly like a quiet week,
  and the ladder its `cron()` registration carries is not even walked;
* a walk with a SIDE EFFECT per tenant re-does the side effect whenever the tick IS
  retried, which is the other half of the same story: a worker cancelled by a deploy past
  `job_completion_wait` raises `CancelledError`, which arq DOES retry, and the pass then
  restarts from the top of the same ordering. `kb_aggregation` is that case — the head of
  the ordering is re-mailed while the tail has still never been reached.

So a walk stops itself, deliberately and while it can still say so, rather than being
stopped by arq. A truncated pass ALERTS — silence would read exactly like a healthy fleet
— and the next pass resumes after the last tenant reached (`WalkCursor`), so truncated
passes rotate through the whole fleet rather than skipping the same tail every time.

A TIME budget, not a tenant COUNT, for the reason `dispatcher.ERASURE_PROBE_DEADLINE`
already gives: the per-item cost is a database session under whatever load the box is
carrying, and the thing that must not happen is arq killing the job, which is a
wall-clock condition. A count tuned for a healthy night is the wrong count on a slow one,
which is when this matters most.

`time.monotonic` and not `datetime.now`: this measures an ELAPSED interval, and a clock
that stepped backwards under NTP would extend the budget past the job timeout it exists
to stay under — the one outcome a deadline may not have.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

#: The default budget for one fleet-wide walk.
#:
#: 180s leaves two full minutes under `WorkerSettings.job_timeout` (300s) for the alert,
#: the last tenant session to close and the pool to settle — the same "strictly under,
#: with headroom" reasoning `job_completion_wait` uses against the compose grace.
#: `tests/worker_fleet_walk_test.py` pins the relationship by reading `WorkerSettings`
#: rather than trusting this comment.
FLEET_WALK_DEADLINE = timedelta(seconds=180)


class WalkBudget:
    """A monotonic deadline for one pass over the fleet.

    Usage is deliberately two lines at the call site — construct before the loop, ask
    `spent()` at the top of each iteration — because the alternative shapes both hide
    the thing that has to stay visible. A decorator cannot report how MUCH of the fleet
    was reached, and an `asyncio.timeout` cancels mid-tenant, which is the arq behaviour
    this exists to replace rather than relocate.

    `exhausted` latches, so the caller reports truncation once after the loop rather than
    re-reading a clock that has moved on.
    """

    __slots__ = ("_deadline", "budget", "exhausted")

    def __init__(self, budget: timedelta = FLEET_WALK_DEADLINE) -> None:
        self.budget = budget
        self.exhausted = False
        self._deadline = time.monotonic() + budget.total_seconds()

    def spent(self) -> bool:
        """True once the budget is gone. Latches — see the class docstring."""
        if not self.exhausted and time.monotonic() >= self._deadline:
            self.exhausted = True
        return self.exhausted


# --- what shape of fan-out a cron is ------------------------------------------------
#
# WHY A DECLARATION AND NOT A DERIVATION. `tests/job_registration_test.py` needs the set
# of crons that fan out across the whole client directory, because two of them in one
# minute compete for the worker and the connection pool — and a walk under a `WalkBudget`
# that loses that race latches `exhausted` and starves its own tail. That set used to be
# a dict of names hand-written in the test file, checked in ONE direction: a listed name
# had to still exist, but a NEW fan-out was never required to appear. Four collisions
# accumulated behind that hole.
#
# Three derivable signals were measured against this tree before the declaration below
# was chosen, and each one is recorded here so the next reader does not re-run them:
#
#   * `WalkBudget` construction in the job's module — 6 of the 13 fan-outs. It is the
#     wrong way round by construction: the guard exists to catch a fan-out that has NOT
#     adopted the instrument yet, and `apply_retention` — the walk `WalkBudget` was
#     measured from — was invisible to it until this change.
#   * A `_due_tenants`-shaped directory query — there is no shared seam to key on. Six
#     modules write their own (`_ERASURE_DIRECTORY`, three separate `_DIRECTORY`s,
#     `_ALL_TENANTS`, a `UNION` in `retention`), and three more fan out over a worklist
#     table instead of the directory.
#   * An AST call-graph scan for `tenant_session` opened inside a loop — measured at 22
#     of 31 crons, including per-ROW jobs bounded by an explicit `limit` (`sweep_kb_uploads`,
#     a since-retired setup-fee job), and still missing a vendor-listing sweep. A signal
#     with that error rate buys a hand-maintained EXEMPTION list, which is the same defect
#     with the sign flipped.
#
# So the shape is declared where the schedule is chosen, and `settings.py` cannot register
# a cron without one — omission is a `TypeError` at import rather than a hole in a test.
# The classification is a human judgement; that it EXISTS is not.


@dataclass(frozen=True, slots=True)
class WalkShape:
    """How much of the fleet one tick of a cron touches, and whether it can be spaced."""

    #: True when the tick opens roughly one database session per TENANT, so its cost grows
    #: with the client list. These may not share a firing minute with each other.
    fleet_wide: bool
    #: True when the job runs on every tick by design (arq's `minute=None` wildcard), so
    #: there is no minute to move it to. Recorded rather than silently excluded.
    every_tick: bool
    #: What one tick costs, in one line. The fact that makes sharing a minute a problem.
    cost: str


def fleet_wide(cost: str) -> WalkShape:
    """One session per tenant, on a schedule that can be moved."""
    return WalkShape(fleet_wide=True, every_tick=False, cost=cost)


def every_tick(cost: str) -> WalkShape:
    """O(tenants), but running continuously — spacing it against a neighbour is
    meaningless, so it carries its own `WalkBudget` instead."""
    return WalkShape(fleet_wide=False, every_tick=True, cost=cost)


def bounded(cost: str) -> WalkShape:
    """Not O(tenants): one untenanted session, a vendor listing, or a fan-out over a
    worklist with an explicit per-tick `limit`. The `cost` says which."""
    return WalkShape(fleet_wide=False, every_tick=False, cost=cost)


# --- where the next pass starts ------------------------------------------------------
#
# A budget alone starves a STABLE tail: every pass walks the directory in id order and
# stops at the same place, so the clients past the cut are never reached however often the
# job runs. `WalkCursor` keeps, per walk, the last tenant a pass reached, and the next pass
# starts after it and wraps round, so consecutive truncated passes cover the whole fleet.
# `workspace_walk` keeps its vendor-workspace cursor the same way, through this class.
#
# In Redis, as a hint rather than a record: a lost cursor restarts the rotation at the
# first tenant and skips nothing, and an unreachable Redis degrades to the id order these
# walks always had rather than failing the pass.

#: One key per walk. Thirty days outlives the slowest schedule (weekly) several times over.
FLEET_CURSOR_KEY = "calevate:fleet-walk:{walk}"
CURSOR_TTL_S = 30 * 24 * 3600


def rotate_after[T](items: Sequence[T], after: str | None, *, key: Callable[[T], str]) -> list[T]:
    """`items` (in their order) starting after the one whose key is `after`, wrapping round.

    Compares keys rather than looking `after` up, so a tenant deleted since the last pass
    still places the start correctly. Unchanged with no cursor.
    """
    if after is None:
        return list(items)
    later = [item for item in items if key(item) > after]
    return later + [item for item in items if key(item) <= after]


class WalkCursor:
    """The resume point of one named walk. `order` the directory, then `reached` each id."""

    __slots__ = ("_key",)

    def __init__(self, walk: str, *, key_template: str = FLEET_CURSOR_KEY) -> None:
        self._key = key_template.format(walk=walk, sweep=walk)

    async def last(self) -> str | None:
        try:
            value = await get_redis().get(self._key)
        except Exception as exc:
            log.warning("fleet_walk_cursor_unreadable", extra={"error": type(exc).__name__})
            return None
        return value if isinstance(value, str) and value else None

    async def order(self, tenant_ids: Sequence[UUID]) -> list[UUID]:
        """The directory in the order this pass walks it: after the last one reached."""
        return rotate_after(sorted(tenant_ids, key=str), await self.last(), key=str)

    async def reached(self, tenant_id: UUID) -> None:
        await self.reached_key(str(tenant_id))

    async def reached_key(self, key: str) -> None:
        try:
            await get_redis().set(self._key, key, ex=CURSOR_TTL_S)
        except Exception as exc:
            log.warning("fleet_walk_cursor_unwritable", extra={"error": type(exc).__name__})


async def rotating_page[T](
    walk: str,
    fetch: Callable[[str | None, int], Awaitable[list[T]]],
    *,
    limit: int,
    key: Callable[[T], str] = str,
) -> list[T]:
    """Up to `limit` items for a tick that reads its worklist a page at a time, starting after
    the last item a previous tick of `walk` reached and wrapping round. `fetch(after, n)` returns
    at most `n` items whose key is greater than `after` (all, from the first, for None), in key
    order. The caller marks each item it finishes with `WalkCursor(walk).reached_key`.

    A plain `ORDER BY id LIMIT n` serves the same first `n` accounts every tick whenever more
    than `n` stay on the worklist (an account still inside its quiet hours, one whose message
    could not go out), and the accounts past them are never reached at all.
    """
    after = await WalkCursor(walk).last()
    page = await fetch(after, limit)
    if after is None or len(page) >= limit:
        return page
    taken = {key(item) for item in page}
    wrapped = [
        item
        for item in await fetch(None, limit - len(page))
        if key(item) <= after and key(item) not in taken
    ]
    return page + wrapped


async def resumed_walk[T](
    walk: str,
    items: Sequence[T],
    budget: WalkBudget,
    *,
    key: Callable[[T], str] = str,
) -> AsyncIterator[T]:
    """`items` in key order from where the last pass of `walk` stopped, until `budget` is
    spent. An item counts as reached once the caller's loop body for it has finished (the
    cursor moves when the next one is asked for), so one whose body raised is walked again
    next pass. Replaces `for x in items: if budget.spent(): break`.
    """
    cursor = WalkCursor(walk)
    ordered = rotate_after(sorted(items, key=key), await cursor.last(), key=key)
    for item in ordered:
        if budget.spent():
            return
        yield item
        await cursor.reached_key(key(item))


__all__ = [
    "CURSOR_TTL_S",
    "FLEET_CURSOR_KEY",
    "FLEET_WALK_DEADLINE",
    "WalkBudget",
    "WalkCursor",
    "WalkShape",
    "bounded",
    "every_tick",
    "fleet_wide",
    "resumed_walk",
    "rotate_after",
    "rotating_page",
]
