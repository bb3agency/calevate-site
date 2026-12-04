"""Pip writes a campaign's script (D-992) and an inbound line's (D-997): one job for both
holders, so a line and a campaign are written and checked alike.

Queued by `campaigns/workspace.request_proposal` and `inbound/lines.request_proposal`. The
job reads the holder's context once (`workers/script_context.holder_context`: main task,
sources, settings, details, language, direction, the owner's request) and hands one request
to THE script writer (`workers/script_writer.write_script`), which plans the steps in code
and writes each step by its own small request. Which request:

- a first script, a request that lays out the steps itself (`owner_plan`), and the rewrite
  under the current rules (`workers/script_heal._ask_rewrite`) are written `whole`;
- "Generate again" with nothing typed is `whole` from the saved script: its shape is kept
  unless the ask changes it, which a checked outline does;
- an owner's free-form ask on an existing script (typed on the page, sent by Pip, or a
  rehearsal's "Fix this in the script") is `edit`: only the places it names are written
  again, and a change that reshapes the call goes `whole` from there;
- the flow ask ("Let Pip map the scenarios") is `whole` from a fresh outline;
- a one-part ask is `steps` for a step, `opening` for the opening, `lines` for any other part.

Every write back is a compare-and-set on the proposal id, so a draft the owner stopped or
replaced is never resurrected; every request is metered, refusals included (hard rule 7).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from calevate_shared.call_script import (
    MAX_SCRIPT_STAGES,
    CallScript,
    ConversationStage,
    StepExamples,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import script_proposals
from apps.api.agents.prompt_size import SCRIPT_TARGET_CHARS, PromptSize
from apps.api.agents.script_plan import EXAMPLE_LIMITS
from apps.api.campaigns import script_history, workspace
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import job_try
from apps.api.db.session import tenant_session
from apps.workers.call_language import is_english
from apps.workers.campaign_script_ask import FLOW_PART, TOO_LONG_RULE, task_steps_note
from apps.workers.script_assist import ANSWER_UNUSABLE_CODE, LeftOut
from apps.workers.script_context import HolderKind, ScriptContext, holder_context, measured
from apps.workers.script_sim_gate import queue_try
from apps.workers.script_writer import (
    WriteRefusedError,
    WriteRequest,
    WriteResult,
    meter,
    write_script,
)

log = get_logger(__name__)

#: The stage fields an examples-only ask takes from the step writer's answer.
EXAMPLES_ONLY: Final = frozenset({"examples"})

UNUSABLE_NOTE: Final = (
    "Pip could not write a clean script this time. Your script is unchanged. "
    "Try again, or add a note saying what the calls should say."
)


@dataclass(frozen=True)
class _Holder:
    """Where a draft lives: the table whose `script_proposal` it is written into, and the
    row. `table` is one of our two constants, never input."""

    table: str
    holder_id: UUID
    tenant_id: UUID
    proposal_id: UUID
    log_key: str


def _table_of(holder: _Holder) -> str:
    """The holder's table as a literal, so the SQL it is spliced into is built only from text
    written here (`scripts/check_raw_sql.py`)."""
    return "inbound_lines" if holder.table == "inbound_lines" else "campaigns"


def _campaign(tenant_id: UUID, campaign_id: UUID, proposal_id: UUID) -> _Holder:
    return _Holder("campaigns", campaign_id, tenant_id, proposal_id, "campaign_id")


def _line(tenant_id: UUID, line_id: UUID, proposal_id: UUID) -> _Holder:
    return _Holder("inbound_lines", line_id, tenant_id, proposal_id, "line_id")


async def _claim(holder: _Holder, ctx: Mapping[str, Any]) -> bool:
    """Take the request once: the outbox delivers at least once. arq's own retry takes back a
    draft the last attempt held: it runs one attempt of a job at a time, so that attempt was
    cut off (a deploy, a timeout) and nobody else will finish it."""
    async with tenant_session(holder.tenant_id) as session:
        claimed = (
            await session.execute(
                text(
                    f"UPDATE {_table_of(holder)} SET script_proposal = script_proposal || "
                    "jsonb_build_object('claimed', true, 'phase', 'reading') WHERE id = :hid "
                    "AND script_proposal->>'id' = :pid "
                    "AND script_proposal->>'status' = 'drafting' "
                    "AND (script_proposal->>'claimed' IS NULL OR CAST(:retry AS boolean)) "
                    "RETURNING id"
                ),
                {
                    "hid": holder.holder_id,
                    "pid": str(holder.proposal_id),
                    "retry": job_try(ctx) > 1,
                },
            )
        ).first()
    return claimed is not None


async def _store(session: AsyncSession, holder: _Holder, update: dict[str, Any]) -> bool:
    """Write into the draft by compare-and-set on its id: a stopped draft stays stopped."""
    stored = (
        await session.execute(
            text(
                f"UPDATE {_table_of(holder)} SET script_proposal = script_proposal || "
                "CAST(:u AS jsonb) WHERE id = :hid AND script_proposal->>'id' = :pid "
                "RETURNING id"
            ),
            {"hid": holder.holder_id, "pid": str(holder.proposal_id), "u": json.dumps(update)},
        )
    ).first()
    return stored is not None


class _DraftStoppedError(Exception):
    """The draft was stopped or replaced while this job wrote it (`script_draft.cancel_draft`,
    the page's Stop): the job ends at the next phase instead of spending on further passes."""


async def _phase(holder: _Holder, phase: str) -> None:
    """Tell the draft stream where the writer is, and stop if the draft is gone.

    The cancel is cooperative, checked here between the writer's passes, rather than an arq
    `Job.abort()`: an abort raises `CancelledError` inside a model request whose answer is
    then never metered (hard rule 7), and the worker runs with `allow_abort_jobs` off. A pass
    already under way finishes and is metered; nothing after it runs or is stored."""
    async with tenant_session(holder.tenant_id) as session:
        if not await _store(session, holder, {"phase": phase}):
            raise _DraftStoppedError


async def _save_if_asked(session: AsyncSession, holder: _Holder, script: CallScript) -> None:
    """A draft asked for with `auto_save` (the first run's, Phase 3b) becomes the holder's
    script at once, with no review, while the holder still has none: a script the owner
    saved meanwhile is never replaced. Saved through the holder's own save, so its length is
    held to the agent's limits; a draft refused there stays for the owner to review."""
    from apps.api.inbound import lines

    row = (
        await session.execute(
            text(
                f"SELECT script IS NULL AS empty, script_proposal->>'auto_save' AS auto "
                # Locked, so an owner's save in flight is waited for and then seen.
                f"FROM {_table_of(holder)} WHERE id = :hid AND script_proposal->>'id' = :pid "
                "FOR UPDATE"
            ),
            {"hid": holder.holder_id, "pid": str(holder.proposal_id)},
        )
    ).first()
    if row is None or row.auto != "true" or not row.empty:
        return
    try:
        async with session.begin_nested():
            if holder.table == "inbound_lines":
                await lines.save_script(
                    session,
                    holder.holder_id,
                    script,
                    author="pip_draft",
                    reason=script_history.FIRST_RUN_REASON,
                )
            else:
                await workspace.save_script(
                    session,
                    holder.holder_id,
                    script,
                    author="pip_draft",
                    reason=script_history.FIRST_RUN_REASON,
                )
            await session.execute(
                text(f"UPDATE {_table_of(holder)} SET script_proposal = NULL WHERE id = :hid"),
                {"hid": holder.holder_id},
            )
    except ProblemError as refused:
        log.info("holder_script_kept_for_review", extra={"reason": refused.code})
        # The draft waits for the owner's review; the first run still needs something to
        # ring, so the ready-made script stands in until they keep the draft.
        await _ready_made(session, holder)


async def _dropped_if_rewrite(session: AsyncSession, holder: _Holder) -> bool:
    """Clear a rewrite's draft (`workers/script_heal._ask_rewrite`), by compare-and-set on its
    id: nobody asked for it, so a rewrite that cannot be saved leaves no draft or failure on
    the owner's page. True when the draft was a rewrite and is gone."""
    return (
        await session.execute(
            text(
                f"UPDATE {_table_of(holder)} SET script_proposal = NULL WHERE id = :hid "
                "AND script_proposal->>'id' = :pid "
                "AND script_proposal->'ask'->>'rewrite' IS NOT NULL RETURNING id"
            ),
            {"hid": holder.holder_id, "pid": str(holder.proposal_id)},
        )
    ).first() is not None


async def _save_if_rewrite(
    session: AsyncSession, holder: _Holder, script: CallScript, *, clean: bool
) -> None:
    """A rewrite under the current rules (founder, 25 Nov 2026) becomes the holder's script
    at once, through the holder's own Save, which keeps it as a `pip_draft` version (so the
    Versions list and Put back reach the script before it), and is then put on the calls of a
    holder that takes them (`notes_live.queue_put_live`, as the heal pass's repairs are).
    Nobody reviews it (founder, 26 Nov 2026: a non-technical owner should not have to), so
    only a CLEAN draft is saved: one the writer left warnings on (`clean` False) is dropped
    and the script keeps its line repairs, rather than saved with its warnings thrown away.
    Only while the script is still the one the rewrite was written from and still Pip's
    (`script_history.pip_owns`): an owner's save meanwhile wins, and the draft is dropped.
    A save refused for its length drops it too."""
    from apps.api.campaigns.notes_live import queue_put_live
    from apps.api.inbound import lines

    if not clean:
        if await _dropped_if_rewrite(session, holder):
            log.info("holder_script_rewrite_dropped", extra={"reason": "warnings"})
        return

    kind: script_history.HolderKind = "line" if holder.table == "inbound_lines" else "campaign"
    row = (
        await session.execute(
            text(
                f"SELECT script, script_proposal->'base_script' AS base, "
                f"script_proposal->'ask'->>'rewrite' AS rewrite FROM {_table_of(holder)} "
                # Locked, so an owner's save in flight is waited for and then seen.
                "WHERE id = :hid AND script_proposal->>'id' = :pid FOR UPDATE"
            ),
            {"hid": holder.holder_id, "pid": str(holder.proposal_id)},
        )
    ).first()
    if row is None or row.rewrite is None:
        return
    if row.script != row.base or not await script_history.pip_owns(session, kind, holder.holder_id):
        log.info("holder_script_rewrite_dropped", extra={"reason": "changed"})
        await _dropped_if_rewrite(session, holder)
        return
    try:
        async with session.begin_nested():
            if kind == "line":
                await lines.save_script(
                    session,
                    holder.holder_id,
                    script,
                    author="pip_draft",
                    reason=script_history.REWRITE_REASON,
                )
            else:
                await workspace.save_script(
                    session,
                    holder.holder_id,
                    script,
                    author="pip_draft",
                    reason=script_history.REWRITE_REASON,
                )
            await _dropped_if_rewrite(session, holder)
            await queue_put_live(
                session,
                tenant_id=holder.tenant_id,
                jobs=[("line" if kind == "line" else "campaign", holder.holder_id)],
            )
    except ProblemError as refused:
        log.info("holder_script_rewrite_dropped", extra={"reason": refused.code})
        await _dropped_if_rewrite(session, holder)


async def _ready_made(session: AsyncSession, holder: _Holder) -> None:
    """The first run's work (`auto_save`) gets the ready-made script when Pip's own cannot
    be saved, so the owner still reaches the test call (`first_run.work.save_ready_made`).
    A refusal leaves the holder as it was: the screen then offers to write it by hand."""
    from apps.api.first_run.work import save_ready_made

    on_line = holder.table == "inbound_lines"
    try:
        async with session.begin_nested():
            await save_ready_made(
                session,
                tenant_id=holder.tenant_id,
                line_id=holder.holder_id if on_line else None,
                campaign_id=None if on_line else holder.holder_id,
            )
    except ProblemError as refused:
        log.info("holder_ready_made_refused", extra={"reason": refused.code})


async def _ready_made_if_asked(holder: _Holder) -> None:
    """After a failed draft: the ready-made script for a first-run holder still without one.
    The failed draft is cleared with it, since the holder now has a script to change."""
    async with tenant_session(holder.tenant_id) as session:
        auto = (
            await session.execute(
                text(
                    f"SELECT script_proposal->>'auto_save' FROM {_table_of(holder)} "
                    "WHERE id = :hid AND script_proposal->>'id' = :pid AND script IS NULL "
                    "FOR UPDATE"
                ),
                {"hid": holder.holder_id, "pid": str(holder.proposal_id)},
            )
        ).scalar_one_or_none()
        if auto != "true":
            return
        await _ready_made(session, holder)
        await session.execute(
            text(
                f"UPDATE {_table_of(holder)} SET script_proposal = NULL WHERE id = :hid "
                "AND script_proposal->>'id' = :pid AND script IS NOT NULL"
            ),
            {"hid": holder.holder_id, "pid": str(holder.proposal_id)},
        )


async def _fail(
    holder: _Holder,
    note: str,
    left_out: list[LeftOut] | None = None,
    *,
    reason: str,
) -> None:
    update = {
        "status": "failed",
        "note": note[:400],
        "reason": reason,
        "left_out": script_proposals.left_out_record(left_out or []),
    }
    async with tenant_session(holder.tenant_id) as session:
        if not await _dropped_if_rewrite(session, holder):
            await _store(session, holder, update)


async def draft_campaign_script(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """A campaign's script, from its main task and the sources it picked."""
    tenant_id = UUID(str(payload["tenant_id"]))
    holder = _campaign(
        tenant_id, UUID(str(payload["campaign_id"])), UUID(str(payload["proposal_id"]))
    )
    if not await _claim(holder, ctx):
        return "not_pending"
    return await _write(holder, "campaign", time.monotonic())


async def draft_line_script(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """An inbound line's script (D-997), from its main task and the sources it picked."""
    tenant_id = UUID(str(payload["tenant_id"]))
    holder = _line(tenant_id, UUID(str(payload["line_id"])), UUID(str(payload["proposal_id"])))
    if not await _claim(holder, ctx):
        return "not_pending"
    return await _write(holder, "line", time.monotonic())


def _part_request(context: ScriptContext, base: CallScript, started: float) -> WriteRequest:
    """A one-part ask (`focus.part`, the part's name as the review shows it) as a request:
    the step it names, the opening, or the lines of the part it names; the flow ask is a
    whole script from a fresh outline."""
    part = (context.part or "").strip()
    folded = part.casefold()
    named = [s.id for s in base.stages if s.name.strip() and s.name.casefold() in folded]
    if context.want == "examples":
        # "Let Pip write examples": only the example turns, of the step named or of every
        # step, the instructions and actions kept word for word.
        return WriteRequest(
            "steps",
            context,
            started,
            base=base,
            step_ids=tuple(named[:1] or [s.id for s in base.stages]),
            fields=EXAMPLES_ONLY,
        )
    if part == FLOW_PART:
        return WriteRequest("whole", context, started, base=base, outline=True)
    if "opening" in folded:
        return WriteRequest("opening", context, started, base=base)
    if named:
        return WriteRequest("steps", context, started, base=base, step_ids=tuple(named[:1]))
    paths = script_proposals.part_paths(base, part)
    if paths:
        rule = f"rewrite it in {context.part_language or context.language}, as said on the call"
        return WriteRequest(
            "lines", context, started, base=base, problems=tuple(f"{p}: {rule}" for p in paths)
        )
    return WriteRequest("whole", context, started, base=base)


def write_request(context: ScriptContext, started: float) -> WriteRequest:
    """The request a holder's draft is: see the module."""
    base = context.asked_from
    if context.part is not None and base is not None:
        return _part_request(context, base, started)
    if context.rewrite or base is None:
        return WriteRequest("whole", context, started)
    if context.request.strip() and not context.replans:
        return WriteRequest("edit", context, started, base=base)
    return WriteRequest("whole", context, started, base=base)


#: Rounds of trim-then-measure before the script is left over the box with a warning.
_FIT_ROUNDS: Final = 6


def _procedure_chars(stage: ConversationStage) -> int:
    return sum(len(p.action) + len(p.wait_for) + 12 for p in stage.procedure)


def trimmed_procedures(script: CallScript, cut: int) -> CallScript | None:
    """`script` with about `cut` characters of step-by-step actions taken off, always from
    the step whose list is longest, last action first; None when no list is left to trim.

    Why the lists and not the examples or the owner's words: a step's instruction already
    holds the owner's own text with every action in it (`script_plan.owners_text`), so a
    shorter list loses no action the agent is told, while the examples are what the in-call
    model copies, and the instruction is the owner's."""
    stages = list(script.stages)
    taken = 0
    while taken < cut:
        index = max(range(len(stages)), key=lambda i: _procedure_chars(stages[i]), default=-1)
        if index < 0 or not stages[index].procedure:
            break
        stage = stages[index]
        last = stage.procedure[-1]
        taken += len(last.action) + len(last.wait_for) + 12
        stages[index] = stage.model_copy(update={"procedure": stage.procedure[:-1]})
    if taken == 0:
        return None
    return CallScript.model_validate(script.model_copy(update={"stages": stages}).model_dump())


def _said_chars(said: StepExamples) -> int:
    return (
        sum(len(t) + 4 for t in said.turns) + len(said.confused) + len(said.stuck) + len(said.busy)
    )


def trimmed_examples(script: CallScript, cut: int, main: str) -> CallScript | None:
    """`script` with about `cut` characters of example lines taken off, the step with the
    most first; None when nothing is left to take. In order: English examples whole in a call
    whose main language is not English, the other languages' turns down to
    `EXAMPLE_LIMITS.turns_min`, then the other languages' examples whole, then `main`'s turns
    down to the minimum. `main`'s examples are never dropped.

    Why this order (26 Nov 2026: a Telugu campaign with English as its extra language came
    back 19,162 characters, every step's examples written twice, and no list to trim): the
    in-call model speaks English unprompted, so English examples in such a call are no longer
    written (`ScriptContext.languages`) and an older script's go first; the main language's
    examples are what it copies to sound like a local caller, and fewer than `turns_min`
    turns stop being a pattern it can vary. The writer writes `turns_min` turns, so the
    turn passes trim only a script written before that or by the owner."""
    least = EXAMPLE_LIMITS.turns_min
    stages = list(script.stages)
    taken = 0
    drops_english = not is_english(main)

    def picks(tag: str, which: str) -> bool:
        if which == "main":
            return tag == main
        if which == "english":
            return drops_english and is_english(tag)
        return tag != main

    passes: tuple[tuple[str, int | None], ...] = (
        ("english", None),
        ("other", least),
        ("other", None),
        ("main", least),
    )
    for which, keep in passes:
        order = sorted(
            range(len(stages)),
            key=lambda i: (
                -sum(_said_chars(s) for t, s in stages[i].examples.items() if picks(t, which))
            ),
        )
        for index in order:
            if taken >= cut:
                break
            examples = dict(stages[index].examples)
            for tag, said in list(examples.items()):
                if not picks(tag, which):
                    continue
                if keep is None:
                    taken += _said_chars(said)
                    del examples[tag]
                elif len(said.turns) > keep:
                    taken += sum(len(t) + 4 for t in said.turns[keep:])
                    examples[tag] = said.model_copy(update={"turns": said.turns[:keep]})
            stages[index] = stages[index].model_copy(update={"examples": examples})
        if taken >= cut:
            break
    if taken == 0:
        return None
    return CallScript.model_validate(script.model_copy(update={"stages": stages}).model_dump())


#: Two lines this alike (shared words over all words) say the same thing.
_SAME_LINE: Final = 0.6
#: The fewest turns a step keeps when one of its turns only repeats another.
_DISTINCT_TURNS: Final = 2


def _alike(one: str, other: str) -> bool:
    a = {w.casefold() for w in re.findall(r"\w{2,}", one)}
    b = {w.casefold() for w in re.findall(r"\w{2,}", other)}
    return bool(a and b) and len(a & b) / len(a | b) >= _SAME_LINE


def trimmed_repetition(script: CallScript, cut: int) -> CallScript | None:
    """`script` without the writer's own repetition, up to about `cut` characters, before any
    example the call needs is taken (`trimmed_examples`); None when it repeats nothing. In
    order: a step's answer to a question a push-back answer or an earlier step already
    answers; a "stuck" line on a step with no actions to be stuck on; a "confused" line that
    only says a turn again; a turn that only says another turn again, down to
    `_DISTINCT_TURNS`. The owner's own words are never among these: a repeated line is the
    model's, and the first saying of it stays.

    Why: on 28 Nov 2026 a script at the writer's minimum of three turns a step was 11,484
    characters against 8,000, and the fitter had nothing it was allowed to take, since its
    only lists were turns past the minimum and other languages."""
    taken = 0
    asked = [o.objection for o in script.objections]
    stages = []
    for stage in script.stages:
        update: dict[str, Any] = {}
        if taken < cut:
            kept_qa = []
            for qa in stage.qa:
                if taken < cut and any(_alike(qa.question, q) for q in asked):
                    taken += len(qa.question) + len(qa.answer) + 16
                    continue
                kept_qa.append(qa)
                asked.append(qa.question)
            if len(kept_qa) != len(stage.qa):
                update["qa"] = kept_qa
            examples = dict(stage.examples)
            for tag, said in stage.examples.items():
                if taken >= cut:
                    break
                fields: dict[str, Any] = {}
                if said.stuck and not stage.procedure:
                    taken += len(said.stuck) + 16
                    fields["stuck"] = ""
                if said.confused and any(_alike(said.confused, t) for t in said.turns):
                    taken += len(said.confused) + 16
                    fields["confused"] = ""
                turns: list[str] = []
                for n, turn in enumerate(said.turns):
                    left = len(turns) + len(said.turns) - n - 1
                    if (
                        taken < cut
                        and left >= _DISTINCT_TURNS
                        and any(_alike(turn, t) for t in turns)
                    ):
                        taken += len(turn) + 4
                        continue
                    turns.append(turn)
                if len(turns) != len(said.turns):
                    fields["turns"] = turns
                if fields:
                    examples[tag] = said.model_copy(update=fields)
            if examples != stage.examples:
                update["examples"] = examples
        stages.append(stage.model_copy(update=update) if update else stage)
    if taken == 0:
        return None
    return CallScript.model_validate(script.model_copy(update={"stages": stages}).model_dump())


async def fitted_to_box(
    context: ScriptContext, script: CallScript
) -> tuple[CallScript, PromptSize | None]:
    """The written script trimmed until the engine's box holds it, then toward the script's
    target (`prompt_size.SCRIPT_TARGET_CHARS`), with its last measure.

    Measured by the save's own measure (`measured`, `script_builder.job_size`), so a draft
    this passes is one Keep and Put it live accept. A script the lists cannot bring inside
    comes back as it is, and its measure becomes the "too long" warning. Toward the target only
    example lines are taken (`trimmed_examples`, which never takes the call language's own
    turns below the minimum): a step's actions are the call's task, and past the box the
    target is a length the calls are faster and steadier under, not a refusal (28 Nov 2026:
    11,472 characters against 8,000)."""
    size = await measured(context, script)
    for _ in range(_FIT_ROUNDS):
        if size is None or (size.fits and not size.over_target):
            break
        if size.fits:
            cut = size.script_chars - SCRIPT_TARGET_CHARS + 50
            shorter = trimmed_repetition(script, cut) or trimmed_examples(
                script, cut, context.language
            )
        else:
            cut = size.over + size.over // 10 + 50
            shorter = (
                trimmed_repetition(script, cut)
                or trimmed_procedures(script, cut)
                or trimmed_examples(script, cut, context.language)
            )
        if shorter is None:
            break
        script = shorter
        size = await measured(context, script)
    return script, size


def too_long_left(size: PromptSize | None) -> list[LeftOut]:
    """The warning for a script that would not fit the engine's box."""
    if size is None or size.fits:
        return []
    parts = ", ".join(part.label for part in size.longest_script_parts(2)) or "the steps"
    return [LeftOut("script", "", TOO_LONG_RULE.format(over=size.over, parts=parts), unfixed=True)]


def over_plan_left(context: ScriptContext) -> list[LeftOut]:
    """Each of the owner's steps the step limit could not hold."""
    plan = context.owner_plan
    return [
        LeftOut(
            "stages",
            "",
            f'Only {MAX_SCRIPT_STAGES} steps fit a script, so "{step.name}" is not in it; '
            "merge two steps or take one out to make room.",
            unfixed=True,
        )
        for step in (plan.over if plan is not None else ())
    ]


def _failed_note(refused: ProblemError) -> str:
    if refused.code == ANSWER_UNUSABLE_CODE:
        return UNUSABLE_NOTE
    note = " ".join(p for p in (refused.detail, refused.remediation) if p)
    return note or script_proposals.FAILED_NOTE


def _disclosure(result: WriteResult) -> str | None:
    """A request the standby answered is disclosed with the draft (D-127 G-6)."""
    return next(
        (
            spent.capability.disclosure
            for spent in result.spends
            if not isinstance(spent, ProblemError) and spent.capability.disclosure
        ),
        None,
    )


async def _write(holder: _Holder, kind: HolderKind, started: float) -> str:
    """Write, check, store and meter one holder's draft. Whatever stops it, before the first
    request or after the last, ends the draft: the job is claimed once, so a draft left
    "writing" would hold the page until it went stale and leave a first run with no script."""
    unmetered: list[Any] = []
    try:
        return await _write_draft(holder, kind, started, unmetered)
    except Exception:
        log.exception("holder_script_crashed", extra={holder.log_key: str(holder.holder_id)})
        if unmetered:
            async with tenant_session(holder.tenant_id) as session:
                await meter(session, holder.tenant_id, unmetered)
        await _fail(holder, workspace.FAILED_NOTE, reason="crashed")
        await _ready_made_if_asked(holder)
        return "failed"


async def _write_draft(
    holder: _Holder, kind: HolderKind, started: float, unmetered: list[Any]
) -> str:
    """`unmetered` holds what was paid for and not yet recorded, for `_write` to record when
    this raises."""
    tenant_id = holder.tenant_id
    log_ids = {holder.log_key: str(holder.holder_id)}
    context = await holder_context(tenant_id, kind, holder.holder_id)
    try:
        await _phase(holder, "writing")
    except _DraftStoppedError:
        log.info("holder_script_cancelled", extra={**log_ids, "spends": 0})
        return "cancelled"
    request = write_request(context, started)
    try:
        result = await write_script(request)
    except WriteRefusedError as refused:
        log.info("holder_script_refused", extra={**log_ids, "reason": refused.refused.code})
        async with tenant_session(tenant_id) as session:
            await meter(session, tenant_id, refused.spends)
        await _fail(holder, _failed_note(refused.refused), reason=refused.refused.code)
        await _ready_made_if_asked(holder)
        return "refused"
    unmetered.extend(result.spends)
    try:
        await _phase(holder, "checking")
    except _DraftStoppedError:
        async with tenant_session(tenant_id) as session:
            await meter(session, tenant_id, result.spends)
        unmetered.clear()
        log.info("holder_script_cancelled", extra={**log_ids, "spends": len(result.spends)})
        return "cancelled"
    result.script, size = await fitted_to_box(context, result.script)
    left_out = [
        *result.left_out,
        *too_long_left(size),
        *over_plan_left(context),
    ]
    why = {"step_outcomes": task_steps_note(result.task_plan)} if result.task_plan else {}
    why.update(result.changed)
    update = {
        "status": "ready",
        "script": result.script.model_dump(mode="json"),
        "disclosure": _disclosure(result),
        "left_out": script_proposals.left_out_record(left_out),
        "why": why,
    }
    # A completed run is money spent: metered in the same transaction that stores the draft.
    async with tenant_session(tenant_id) as session:
        stored = await _store(session, holder, update)
        if stored:
            await _save_if_asked(session, holder, result.script)
            await _save_if_rewrite(session, holder, result.script, clean=not left_out)
            # A draft left for the owner's review is tried on simulated callers first (W3.4);
            # one saved at once (the first run's, a rewrite's) has nobody waiting to review it.
            await queue_try(
                session,
                kind=kind,
                tenant_id=tenant_id,
                holder_id=holder.holder_id,
                proposal_id=holder.proposal_id,
            )
        await meter(session, tenant_id, result.spends)
    unmetered.clear()
    log.info(
        "holder_script_written",
        extra={
            **log_ids,
            "stored": stored,
            "mode": request.mode,
            "requests": len(result.spends),
            "left": len(left_out),
            "seconds": round(time.monotonic() - started, 1),
        },
    )
    return "ready" if stored else "not_pending"


__all__ = [
    "UNUSABLE_NOTE",
    "draft_campaign_script",
    "draft_line_script",
    "over_plan_left",
    "too_long_left",
    "write_request",
]
