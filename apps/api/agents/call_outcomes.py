"""Each agent's own call outcomes (D-836): read, written by the owner, drafted once by AI.

The outcomes live on the agent (`agents.business_outcomes`) rather than in a table of their
own: they are read whole every time (the extraction prompt, the editor), there are at most
`MAX_BUSINESS_OUTCOMES`, and a call keeps the label it was given
(`calls.business_outcome_label`), so an edit here never needs to reach back into history.

The AI draft happens once per agent (`business_outcomes_draft`, compare-and-swap from NULL),
queued when the agent is published and, for an agent published before D-836, by its first
call after it (`workers/pipeline`). A person's list always wins: the draft writes only
where `business_outcomes` is still NULL.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from calevate_shared.business_outcomes import (
    PAST_STARTING_OUTCOMES,
    STARTING_OUTCOMES,
    BusinessOutcome,
    LeadMove,
    outcome_key,
    outcome_problems,
)
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.lead_fields import MAX_AGENTS
from apps.api.copilot.consent import account_content_may_reach_models
from apps.api.core.errors import ProblemError
from apps.api.reliability.service import enqueue_outbox

#: The ARQ job that drafts them (`apps/workers/business_outcomes_draft.JOB_NAME`).
DRAFT_JOB: Final = "draft_business_outcomes"


def stored_outcomes(raw: object) -> list[BusinessOutcome] | None:
    """`agents.business_outcomes` as outcomes; None when the agent has none of its own.

    An item that no longer validates is dropped rather than failing every call of the agent:
    the CHECK bounds the array, not each item's shape.
    """
    if not isinstance(raw, list):
        return None
    out: list[BusinessOutcome] = []
    for item in raw:
        try:
            out.append(BusinessOutcome.model_validate(item))
        except ValidationError:
            continue
    return out


def digest_of(raw: object) -> str:
    """The list as stored, as an editor sends it back with a save. No list yet (None) and an
    owner's empty one are two states: calls read the starting set only in the first."""
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def outcomes_in_use(raw: object) -> tuple[list[BusinessOutcome], bool]:
    """What the extraction offers for this agent, and whether it is the starting set."""
    own = stored_outcomes(raw)
    if own is None:
        return list(STARTING_OUTCOMES), True
    return own, False


def outcome_lead_move(raw: object, key: str | None) -> LeadMove | None:
    """How far the business outcome a call was read as moves a lead; None when it has none.

    Read from the agent's list as it stands, not stored on the call: the call keeps only the
    key and the label it was given. A key the list no longer has is looked up in
    `STARTING_OUTCOMES` (and the earlier starting set), because a call read before the
    agent's draft landed carries one of those keys and the draft replaced the list under it.
    A key on none of the lists is None, never a guess.
    """
    if not key:
        return None
    for outcome in (*outcomes_in_use(raw)[0], *STARTING_OUTCOMES, *PAST_STARTING_OUTCOMES):
        if outcome.key == key:
            return outcome.lead_status
    return None


@dataclass(frozen=True, slots=True)
class OutcomeDraft:
    """One outcome as an owner sends it: `key` names one already on the agent, or None."""

    key: str | None
    label: str
    meaning: str
    lead_status: LeadMove
    counts_when: str = ""
    not_when: str = ""


def _invalid(code: str, detail: str) -> ProblemError:
    return ProblemError(
        kind="validation",
        code=code,
        title="These outcomes cannot be saved",
        detail=detail,
        remediation=(
            "Give each outcome a short, different name and choose how far it moves the lead."
        ),
    )


def with_keys(
    items: Sequence[OutcomeDraft], *, current: Sequence[BusinessOutcome]
) -> list[BusinessOutcome]:
    """The owner's list as outcomes. A known key is kept, so past calls still name it; a new
    or unknown one gets a key from its label. Raises a 422 the owner can act on."""
    known = {o.key for o in current}
    taken = {i.key for i in items if i.key in known}
    out: list[BusinessOutcome] = []
    for item in items:
        key = item.key if item.key in known else outcome_key(item.label, taken)
        if key is None:
            raise _invalid(
                "call_outcome_label_invalid",
                "Each outcome needs a name with at least one letter.",
            )
        taken.add(key)
        try:
            out.append(
                BusinessOutcome(
                    key=key,
                    label=item.label,
                    meaning=item.meaning,
                    counts_when=item.counts_when,
                    not_when=item.not_when,
                    lead_status=item.lead_status,
                )
            )
        except ValidationError as exc:
            raise _invalid(
                "call_outcome_invalid",
                "One of the outcomes could not be saved: check its name and meaning.",
            ) from exc
    problems = outcome_problems(out)
    if problems:
        raise _invalid("call_outcomes_invalid", " ".join(problems))
    return out


#: How long a draft may say `running` before it is taken for dead. One run is one model call
#: under `business_outcomes_draft.DRAFT_TIMEOUT_S` inside the worker's five-minute job limit;
#: a worker killed or timed out mid-run (`asyncio` cancellation is not an `Exception`, so the
#: run's own `failed` write never happens) leaves the state at `running` with nothing left to
#: finish it. Read from `agents.updated_at`, which the claim stamps. `queued` ages out the
#: same way: a run that died before its claim (a failed first statement, its tries spent)
#: left the state at `queued`, which "Write them for me" refused for good. The worker's
#: claim is a compare-and-swap from `queued`, so a late first run and a re-asked one cannot
#: both draft.
DRAFT_STALE_MINUTES: Final = 15

#: A draft whose run died: reported as `failed` and may be asked for again.
_DRAFT_DEAD_SQL: Final = (
    "(business_outcomes_draft IN ('queued', 'running') "
    "AND updated_at < now() - make_interval(mins => :stale_minutes))"
)

_AGENT_COLUMNS: Final = (
    "SELECT id, name, direction, status, business_outcomes, "
    f"CASE WHEN {_DRAFT_DEAD_SQL} THEN 'failed' ELSE business_outcomes_draft END "
    "FROM agents "
)


def _agent_row(r: Sequence[Any]) -> dict[str, Any]:
    outcomes, starting = outcomes_in_use(r[4])
    return {
        "id": UUID(str(r[0])),
        "name": str(r[1]),
        "direction": str(r[2]),
        "status": str(r[3]),
        "outcomes": outcomes,
        "starting": starting,
        "draft": None if r[5] is None else str(r[5]),
        "digest": digest_of(r[4]),
    }


async def agents_with_outcomes(session: AsyncSession) -> list[dict[str, Any]]:
    """Every agent that is not deleted, with the outcomes its calls are read against."""
    rows = (
        await session.execute(
            text(_AGENT_COLUMNS + "WHERE deleted_at IS NULL ORDER BY created_at, id LIMIT :limit"),
            {"limit": MAX_AGENTS, "stale_minutes": DRAFT_STALE_MINUTES},
        )
    ).all()
    return [_agent_row(r) for r in rows]


async def agent_with_outcomes(session: AsyncSession, agent_id: UUID) -> dict[str, Any]:
    """One agent's row, as `agents_with_outcomes` renders it; 404 when not in reach."""
    row = (
        await session.execute(
            text(_AGENT_COLUMNS + "WHERE id = :aid AND deleted_at IS NULL"),
            {"aid": agent_id, "stale_minutes": DRAFT_STALE_MINUTES},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    return _agent_row(row)


async def save_outcomes(
    session: AsyncSession,
    *,
    agent_id: UUID,
    items: Sequence[OutcomeDraft],
    expected_digest: str | None,
) -> list[BusinessOutcome]:
    """Replace one agent's outcomes with the owner's list. 404 for an agent not in reach;
    refused when the list changed since the editor read it (`expected_digest`), the AI draft
    landing on it included (`campaigns/notes.save_notes`' rule)."""
    row = (
        await session.execute(
            text(
                "SELECT business_outcomes FROM agents "
                "WHERE id = :aid AND deleted_at IS NULL FOR UPDATE"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    outcomes = with_keys(items, current=stored_outcomes(row[0]) or list(STARTING_OUTCOMES))
    # Asked before the compare-and-set: a list that already holds exactly what is sent loses
    # nobody's change, and it is what a retry after a lost answer sends.
    if [o.model_dump() for o in outcomes] == row[0]:
        return outcomes
    if expected_digest is not None and digest_of(row[0]) != expected_digest:
        raise ProblemError.conflict(
            "call_outcomes_changed_elsewhere",
            "Someone else changed how this agent's calls end while you were editing.",
            remediation="Load the latest list, then save your change again.",
        )
    await session.execute(
        text(
            "UPDATE agents SET business_outcomes = CAST(:outcomes AS jsonb), updated_at = now() "
            "WHERE id = :aid"
        ),
        {"aid": agent_id, "outcomes": dump_outcomes(outcomes)},
    )
    return outcomes


def dump_outcomes(outcomes: Sequence[BusinessOutcome]) -> str:
    return json.dumps([o.model_dump() for o in outcomes])


async def queue_draft(session: AsyncSession, *, tenant_id: UUID, agent_id: UUID) -> bool:
    """Queue the agent's one AI draft in the caller's transaction; False when it was queued
    before or the agent already has outcomes of its own. Compare-and-swap from NULL, so two
    callers racing queue it once.

    Its callers are a first publish and a call, neither of which asks for a draft, and the
    draft sends the agent's business and script to a model. So it is queued only once the
    owner has turned Pip on; until then the starting outcomes serve, the column stays NULL,
    and the first call after Pip is on queues it. "Write them for me" (`request_draft`) is
    the owner asking, and is not gated here."""
    if not await account_content_may_reach_models(session, tenant_id=tenant_id):
        return False
    return await _queue(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        states_sql="business_outcomes_draft IS NULL",
    )


async def request_draft(session: AsyncSession, *, tenant_id: UUID, agent_id: UUID) -> bool:
    """The owner's "Write them for me": queue the draft again for an agent with no outcomes of
    its own whose draft never ran, failed, was skipped, or died running. False when one is
    already queued or running, or the agent has its own list."""
    return await _queue(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        states_sql=(
            "(business_outcomes_draft IS NULL "
            "OR business_outcomes_draft IN ('failed', 'skipped') "
            f"OR {_DRAFT_DEAD_SQL})"
        ),
    )


async def _queue(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, states_sql: str
) -> bool:
    claimed = (
        await session.execute(
            text(
                "UPDATE agents SET business_outcomes_draft = 'queued', updated_at = now() "
                f"WHERE id = :aid AND {states_sql} "
                "AND business_outcomes IS NULL AND deleted_at IS NULL RETURNING id"
            ),
            {"aid": agent_id, "stale_minutes": DRAFT_STALE_MINUTES},
        )
    ).first()
    if claimed is None:
        return False
    await enqueue_outbox(
        session,
        job=DRAFT_JOB,
        payload={"tenant_id": str(tenant_id), "agent_id": str(agent_id)},
    )
    return True


__all__ = [
    "DRAFT_JOB",
    "DRAFT_STALE_MINUTES",
    "OutcomeDraft",
    "agent_with_outcomes",
    "agents_with_outcomes",
    "digest_of",
    "dump_outcomes",
    "outcomes_in_use",
    "queue_draft",
    "request_draft",
    "save_outcomes",
    "stored_outcomes",
    "with_keys",
]
