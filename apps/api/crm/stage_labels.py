"""A business's own names for its lead stages: the reader every owner-facing text uses, the
save, and the names its own goals and outcomes suggest.

The ladder (`new … hot … won`, `crm.schemas.LeadStatus`) is the platform's: the after-call
rules, the counts and the filters all read the key. What the owner and their staff READ is
the business's: an app that calls its users to help them install it reads its `hot` stage
as "App installed", a property business as "Site visit booked". Until the owner names a
stage it reads by the platform's name (`lead_definition.default_stage_name`).

Suggestions come from what the business already wrote: its campaigns' goals and its agents'
own call outcomes (D-836), each offered for the stage that outcome moves a lead to. Nothing
is applied without the owner choosing it, because a campaign goal is an aim ("Install the
app") and a stage name is a state, and only the owner can say which wording fits.
"""

from __future__ import annotations

import json
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.call_outcomes import outcomes_in_use
from apps.api.crm.lead_definition import STAGE_LABEL_MAX_CHARS, clean_stage_labels

#: Names offered per stage, newest source first.
MAX_SUGGESTIONS: Final = 6
#: Agents read for their outcomes, most recently changed first.
MAX_AGENTS: Final = 50
#: Campaigns read for their goals; the newest are the ones an owner is working on.
MAX_GOAL_CAMPAIGNS: Final = 20


async def stage_labels(session: AsyncSession, *, tenant_id: UUID | None = None) -> dict[str, str]:
    """The names for `tenant_id`, or for the tenant the session is scoped to when omitted;
    `{}` (the platform's names) when there is no such account."""
    if tenant_id is None:
        statement = (
            "SELECT lead_stage_labels FROM organizations "
            "WHERE id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
        )
        params: dict[str, object] = {}
    else:
        statement = "SELECT lead_stage_labels FROM organizations WHERE id = :tid"
        params = {"tid": tenant_id}
    raw = (await session.execute(text(statement), params)).scalar()
    return clean_stage_labels(raw if isinstance(raw, dict) else None)


async def save_stage_labels(
    session: AsyncSession, *, tenant_id: UUID, labels: dict[str, str]
) -> dict[str, str]:
    """Replace the business's stage names; a blank or default name is the platform's again."""
    named = clean_stage_labels(labels)
    await session.execute(
        text(
            "UPDATE organizations SET lead_stage_labels = CAST(:labels AS jsonb), "
            "updated_at = now() WHERE id = :tid"
        ),
        {"tid": tenant_id, "labels": json.dumps(named)},
    )
    return named


def _add(out: dict[str, list[str]], stage: str, label: str | None) -> None:
    line = " ".join((label or "").split())
    if not line or len(line) > STAGE_LABEL_MAX_CHARS:
        return
    offered = out.setdefault(stage, [])
    if len(offered) < MAX_SUGGESTIONS and line.casefold() not in {o.casefold() for o in offered}:
        offered.append(line)


async def stage_suggestions(session: AsyncSession) -> dict[str, list[str]]:
    """Names the business's own words offer, stage key to names: each agent's own outcomes
    under the stage they move a lead to, then each open campaign's goal under `hot`, the
    stage a call that reached its goal puts a lead at. The neutral starting outcomes an agent
    has before its own are written are not offered: they are the platform's words."""
    out: dict[str, list[str]] = {}
    agents = (
        await session.execute(
            text(
                "SELECT business_outcomes FROM agents WHERE deleted_at IS NULL "
                "AND status <> 'archived' AND business_outcomes IS NOT NULL "
                "ORDER BY updated_at DESC, id LIMIT :n"
            ),
            {"n": MAX_AGENTS},
        )
    ).scalars()
    for raw in agents:
        outcomes, starting = outcomes_in_use(raw)
        if starting:
            continue
        for outcome in outcomes:
            _add(out, outcome.lead_status, outcome.label)
    goals = (
        await session.execute(
            text(
                "SELECT goal FROM campaigns WHERE goal IS NOT NULL AND archived_at IS NULL "
                "ORDER BY created_at DESC, id LIMIT :n"
            ),
            {"n": MAX_GOAL_CAMPAIGNS},
        )
    ).scalars()
    for goal in goals:
        _add(out, "hot", str(goal))
    return out


__all__ = [
    "MAX_AGENTS",
    "MAX_GOAL_CAMPAIGNS",
    "MAX_SUGGESTIONS",
    "save_stage_labels",
    "stage_labels",
    "stage_suggestions",
]
