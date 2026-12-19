"""The T0 compiler: the business profile, compiled into every agent's instructions.

TRD §6's T0 tier is what an agent answers from with no search. It has three parts, and each has
one owner: this block, [T0 FACTS], is the client's one business profile
(`tenancy/business_profile.fact_lines`, D-695); [QUICK FACTS] is what the owner pinned
(`teach/pinned.py`); [KNOWN FACTS] is the published knowledge (`agents/hot_facts.py`, D-1142).

Until D-1142 this block also held a "Published knowledge:" half of 1,500 characters, which left a
source out whole when it did not fit. A block that still carries one is recompiled without it by
the next change or the half-hourly catch-up. Escalation numbers never reach the block:
`fact_lines` does not read contacts.

**A recompile is a NEW version, never an edit of the live one.** Same doctrine as
`agents/prompts.py` and FLOWS §7's own rollback: `prompt_versions` is immutable
history, the agent's pointer only ever moves forward, and the artifact
(`compiled_t0_context`, reserved by D-39) is stamped at INSERT rather than updated onto
a row a previous publish already described.

**A recompile does not publish an agent.** It re-publishes one that is ALREADY live,
which is a different sentence. `agents.service.publish_agent` writes `status = 'live'`,
so calling it for a draft or a PAUSED agent would promote an agent no operator signed
off on — FLOWS §1 step 7 makes that promotion a human gate (test call + regression
mini-suite), and a client pasting an FAQ is not that gate. The predicate is therefore
the same one `agents/prompts.py` uses: live agents are pushed, everything else keeps
the new version on our side until someone deliberately publishes it.

"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.models import is_published
from apps.api.agents.prompts import insert_prompt_version
from apps.api.agents.service import publish_agent
from apps.api.agents.t0_block import (
    T0_HEADER,
    T0_KNOWLEDGE_MARKER,
    block_of,
    intake_lines,
    splice_t0_block,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.tenancy.business_profile import profile_fact_lines

log = get_logger(__name__)

_NOTES = "Business facts recompiled (FLOWS §7)"
_NOTES_APPLIED = "Business facts recompiled onto the applied script while a script edit is staged"


def intake_half(block: str | None) -> list[str]:
    """The business lines of a block, header excluded (`t0_block.intake_lines`)."""
    return intake_lines(block)


def compile_block(facts: Sequence[str]) -> str:
    """The business profile's lines as the block an agent carries. Deterministic, which is what
    lets `recompile_t0` mint nothing when nothing changed."""
    return "\n".join([T0_HEADER, *facts])


@dataclass(frozen=True, slots=True)
class _AgentState:
    name: str
    status: str
    body: str | None
    compiled: str | None
    #: The authored structure of the draft, or None for a freeform one.
    structured: dict[str, Any] | None
    # SURFACES §2b: is a hand-written script edit staged behind "Apply to live calls"?
    script_staged: bool


async def _agent_state(session: AsyncSession, agent_id: UUID) -> _AgentState:
    """The agent and the version it points at, in one read.

    Under a tenant-scoped session RLS is the isolation, so another tenant's agent is a
    clean 404 rather than a write that lands nowhere.
    """
    row = (
        await session.execute(
            text(
                "SELECT a.name, a.status, pv.body, pv.compiled_t0_context, "
                "(a.system_prompt_id IS DISTINCT FROM a.live_prompt_id), pv.structured_script "
                "FROM agents a LEFT JOIN prompt_versions pv ON pv.id = a.system_prompt_id "
                "WHERE a.id = :aid AND a.deleted_at IS NULL FOR UPDATE OF a"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    return _AgentState(
        name=str(row[0]),
        status=str(row[1]),
        body=row[2],
        compiled=row[3],
        structured=row[5],
        script_staged=bool(row[4]),
    )


_APPLIED_SQL = (
    "SELECT pv.body, pv.structured_script FROM agents a "
    "JOIN prompt_versions pv ON pv.id = a.live_prompt_id WHERE a.id = :aid"
)


async def _applied_script(
    session: AsyncSession, agent_id: UUID
) -> tuple[str | None, dict[str, Any] | None] | None:
    """The body and structure of the version callers hear now, while a draft is staged."""
    row = (await session.execute(text(_APPLIED_SQL), {"aid": agent_id})).first()
    return None if row is None else (row[0], row[1])


def _carries(body: str | None, block: str) -> bool:
    return bool(body) and block_of(body) == block and block in str(body)


def _structure_to_carry(structured: dict[str, Any] | None) -> dict[str, Any] | None:
    if structured is None or structured.get("raw_override") is not None:
        return None
    return structured


async def recompile_t0(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    facts_changed: bool = False,
    created_by: UUID | None = None,
) -> int | None:
    """Rebuild [T0 FACTS] from the business profile. Returns the new version, or None.

    `facts_changed`: the known facts this agent is published with changed
    (`hot_facts.refresh_agent`), so a published agent is republished even when its block is
    the one it has.

    None means "nothing changed": the compiled block is byte-identical to the one the
    agent's active version already carries, and it carries the business's pinned facts, so no
    version is minted and a live agent is not disturbed. Re-publishing the same source — a
    double-clicked button, a retry, FLOWS §7's rollback onto the version already live — is
    therefore free.

    The previous block is read from the BODY first and from `compiled_t0_context` only
    as a fallback: the body is what the engine was actually sent, and a version written
    by hand through `agents/prompts.py` carries no artifact at all. Taking the artifact
    first would let a hand-edited prompt and its recorded block disagree, with the
    recompile choosing the copy the caller never heard.

    A LIVE agent is re-published in the SAME transaction, for the reason `agents/prompts.py`
    gives: facts that only land in our database are a lie on the admin screen, and an engine
    failure must roll the new version back with it.
    """
    # Imported here: `teach/pinned` reaches this package through the script builder.
    from apps.api.teach.pinned import missing_from, spliced_body

    agent = await _agent_state(session, agent_id)
    previous = block_of(agent.body) or agent.compiled
    facts = await profile_fact_lines(session, tenant_id=tenant_id)
    block = compile_block(facts)
    applied = (
        await _applied_script(session, agent_id)
        if agent.script_staged and is_published(agent.status)
        else None
    )
    applied_behind = applied is not None and not _carries(applied[0], block)
    # The pinned facts reach an agent when they change (`teach/pinned.recompile_agent`), so one
    # whose first prompt is written here, after they were pinned, has to be given them here.
    lacks_pinned = await missing_from(session, agent.body)

    if (
        block == previous
        and agent.body
        and block in agent.body
        and not applied_behind
        and not lacks_pinned
    ):
        if facts_changed and is_published(agent.status):
            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)
        log.info("t0_unchanged", extra={"agent_id": str(agent_id)})
        return None

    # Training is a FAST-lane change (SURFACES §2b:101: "voice, extraction fields and
    # training apply immediately"), so a recompile applies itself. A hand-written script edit
    # staged behind Apply shares the column the block is spliced into, so the draft cannot be
    # applied without publishing that script (the blast-radius accident §2b:101 exists to
    # prevent). What the agent knows still reaches its callers: the prompt is the only place
    # the facts are, so the APPLIED script is given the new block as a version of its own,
    # published, and the staged draft is put back on top with the block too, so Apply later
    # publishes both and nothing is lost.
    applies_now = not agent.script_staged
    body = splice_t0_block(agent.body, block, identity=f"{agent.name}.")
    if lacks_pinned:
        body = await spliced_body(session, body)
    if applied is not None and applied_behind:
        await insert_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body=splice_t0_block(applied[0], block, identity=f"{agent.name}."),
            notes=_NOTES_APPLIED,
            created_by=created_by,
            compiled_t0_context=block,
            structured_script=_structure_to_carry(applied[1]),
            apply_live=True,
        )
    version = await insert_prompt_version(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        # The agent's own name is the identity line for an agent that has never had a
        # prompt (a client whose first act is uploading knowledge, before the wizard's
        # step 4). `admin/service.py` names it "<business> receptionist", which is the
        # same sentence the intake step compiles — so the two paths produce the same
        # first prompt instead of two houses styles.
        body=body,
        notes=_NOTES,
        created_by=created_by,
        compiled_t0_context=block,
        # The client's script is unchanged by a recompile, so its authored structure is
        # carried forward; dropping it reopened every structured script in the builder as
        # raw text holding the platform's facts block. A raw-mode script is the exception:
        # its text would still hold the OLD block, so it is reloaded from the new body.
        structured_script=_structure_to_carry(agent.structured),
        apply_live=applies_now,
    )

    live = is_published(agent.status) and (applies_now or applied_behind or facts_changed)
    if live:
        # Where the agent is: what it knows changed, not its engine (D-1097).
        await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)

    # Ids and counts only: the block is the client's own prices, staff names and FAQ
    # answers (hard rule 6).
    log.info(
        "t0_recompiled",
        extra={
            "agent_id": str(agent_id),
            "prompt_version": version,
            "chars": len(block),
            "live": live,
            "staged_behind_script": agent.script_staged,
        },
    )
    return version


__all__ = [
    "T0_HEADER",
    "T0_KNOWLEDGE_MARKER",
    "block_of",
    "compile_block",
    "intake_half",
    "recompile_t0",
    "splice_t0_block",
]
