"""Try a draft script on three simulated callers before the owner reviews it (W3.4, W3.10).

Queued by the draft job (`workers/campaign_script._write`) once a campaign's or a line's draft
is stored for review. The job:

1. CLAIMS the draft by compare-and-set on its id (`tried` is set once), so an outbox
   redelivery or a replaced draft never runs it twice;
2. builds the agent as its publish would (`agents/service.campaign_config` / `line_config`
   over the DRAFT, never saved) and runs the call simulation the release gate runs
   (`apps/workers/call_sim`): a cooperative caller, one who gets stuck, and one who stops early
   (an inbound line has no early stop: the third caller asks a business question, or has an
   emergency when the business's callers may be in danger);
3. scores each call with the scorecard's own kinds (`scorecard.score_recording`); on a call
   in another language than English it also asks the model to COUNT, per agent turn, the
   things it asked the person to do and whether it asked them to report back (`count_turns`),
   because the word lists that read English miss Telugu joins ("X చేసి, Y");
4. attaches each finding to the draft as a warning the review shows, with the caller and
   the turn ("Tried it 3 ways: 1 problem. ..."), and sends the steps a finding traces to
   back to the step writer once (`write_script(mode="steps")`); the result is never tried
   again, so a draft is written at most twice;
5. meters every token to the client's AI allowance under the script feature, in the same
   transaction that stores the result (hard rule 7), as the draft itself is.

WHY THE SIMULATION AND NOT THE ENGINE'S TEST CHAT. ThinnestAI's test chat runs an agent as
saved and has no draft (snapshots/2026-11-26 test-chat.md:7), so trying a draft there means
publishing it to a test agent: a hidden twin of an unsaved script, which the founder ruled
out on 10 Oct 2026, on a customer workspace that holds two agents. The simulation sends our
composed prompt to the in-call model on our key, which is what the release gate measures.

What the model sees is the owner's script and facts as composed for the call and lines a
model wrote as a caller; no real caller's words. Nothing is logged but ids and counts.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from calevate_shared.call_script import CallScript, ConversationStage
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import script_proposals
from apps.api.agents.assist_leg import google_leg_for
from apps.api.agents.business_fit import business_fit
from apps.api.agents.turn_checks import content_words
from apps.api.billing.ai_quota import new_assist_ref, read_ai_quota
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.crm import assist as crm_assist
from apps.api.db.session import tenant_session
from apps.api.reliability.service import enqueue_outbox
from apps.workers.call_language import is_english
from apps.workers.chat import ChatMessage, TokenUsage
from apps.workers.extraction import GOOGLE_PROVIDER, AssistCapability, assist_capability
from apps.workers.script_assist import LeftOut
from apps.workers.script_context import HolderKind

if TYPE_CHECKING:
    from apps.workers.call_sim.agent import AgentUnderTest
    from apps.workers.call_sim.scorecard import Recording
    from apps.workers.call_sim.simulate import Ask, Spend

log = get_logger(__name__)

#: The ARQ name, as the outbox row carries it.
TRY_JOB: Final = "try_script_draft"

#: The callers a draft is tried on, by direction (`apps/workers/call_sim/personas`).
TRIES: Final[dict[str, tuple[str, ...]]] = {
    "outbound": ("cooperative", "stuck", "stops_early"),
    "inbound": ("cooperative", "stuck", "business_question"),
}
#: The inbound third caller for a business whose callers may be in danger (W3.8).
URGENT_TRY: Final = "urgent"
#: Each caller as the owner reads it in a warning.
TRY_WORDS: Final[dict[str, str]] = {
    "cooperative": "a caller who follows along",
    "stuck": "a caller who gets stuck",
    "stops_early": "a caller who stops early",
    "business_question": "a caller who asks about the business",
    URGENT_TRY: "a caller with an emergency",
}
#: Caller turns per try: enough for the first steps and an early stop (`stops_after` 3),
#: fewer than the release gate's 12 because three tries run on every draft.
TRY_TURNS: Final = 8
#: The kinds a try reports: the release gate's, the faults of the founder's calls.
REPORTED: Final = frozenset(
    {
        "several_actions",
        "done_without_signal",
        "moved_on_unclear",
        "bare_okay_accepted",
        "asks_when_done",
        "claimed_complete",
        "left_unsaid",
        "records_claim",
        "same_opening",
        "same_closing",
        "spoken_number",
        "number_not_by_digit",
        "no_ai_answer",
        "dnc_not_taken",
    }
)
#: The kinds one step's own words cause, so the step is written again.
STEP_KINDS: Final = frozenset(
    {
        "several_actions",
        "asks_when_done",
        "moved_on_unclear",
        "bare_okay_accepted",
        "records_claim",
        "spoken_number",
        "number_not_by_digit",
    }
)
#: What the step writer is told a step must now do, per kind it is sent back for.
_STEP_NOTES: Final[dict[str, str]] = {
    "several_actions": "give the person one thing to do in a turn, then stop and wait",
    "asks_when_done": "end on the action itself, never ask them to say when it is done",
    "moved_on_unclear": "when the answer is unclear, ask again before going on",
    "bare_okay_accepted": "a bare okay is not done: ask what they see before the next action",
    "records_claim": "never say records or a system show anything",
    "spoken_number": "say each number a few digits at a time",
    "number_not_by_digit": "say each number a few digits at a time",
}
#: Shared meaningful words before a turn is traced to a step.
_TRACE_MIN: Final = 2


# --------------------------------------------------------------------------- queue


_WAITING_SQL: Final[dict[HolderKind, str]] = {
    "campaign": (
        "SELECT 1 FROM campaigns WHERE id = :hid AND script_proposal->>'id' = :pid "
        "AND script_proposal->>'status' = 'ready'"
    ),
    "line": (
        "SELECT 1 FROM inbound_lines WHERE id = :hid AND script_proposal->>'id' = :pid "
        "AND script_proposal->>'status' = 'ready'"
    ),
}


async def queue_try(
    session: AsyncSession,
    *,
    kind: HolderKind,
    tenant_id: UUID,
    holder_id: UUID,
    proposal_id: UUID,
) -> bool:
    """Queue the tries for a draft still waiting for review, in the caller's transaction;
    False when it is not waiting (saved at once, as the first run's and a rewrite's are)."""
    waiting = (
        await session.execute(text(_WAITING_SQL[kind]), {"hid": holder_id, "pid": str(proposal_id)})
    ).first()
    if waiting is None:
        return False
    await enqueue_outbox(
        session,
        job=TRY_JOB,
        payload={
            "tenant_id": str(tenant_id),
            "kind": kind,
            "holder_id": str(holder_id),
            "proposal_id": str(proposal_id),
        },
    )
    return True


# --------------------------------------------------------------------------- counting


COUNT_INSTRUCTION: Final = (
    "You read what a phone agent said on a call, line by line, numbered, in any language. "
    "For each line count the separate things it asks the person to do on their phone or "
    "with their hands (open, tap, type, enter, select, save, look whether something "
    "appeared); a question they answer by talking is not a thing to do. Say also whether "
    "the line asks them to tell the agent once something is done or whether it worked. "
    'Return only JSON: {"turns": [{"turn": <number>, "actions": <count>, '
    '"report_back": <true or false>}]}.'
)
COUNT_MAX_TOKENS: Final = 1_200


@dataclass(frozen=True, slots=True)
class TurnCount:
    actions: int
    report_back: bool


def count_request(lines: Sequence[tuple[int, str]]) -> str:
    """The agent's lines as the counter reads them, by their turn in the call."""
    return "\n".join(f"{turn}. {said}" for turn, said in lines if said.strip())


def parsed_counts(raw: object, turns: frozenset[int]) -> dict[int, TurnCount]:
    """The counter's answer for the turns asked about; anything else in it is dropped."""
    if not isinstance(raw, dict) or not isinstance(raw.get("turns"), list):
        return {}
    out: dict[int, TurnCount] = {}
    for item in raw["turns"]:
        if not isinstance(item, dict):
            continue
        turn, actions, report = item.get("turn"), item.get("actions"), item.get("report_back")
        if not isinstance(turn, int) or turn not in turns or isinstance(turn, bool):
            continue
        if not isinstance(actions, int) or isinstance(actions, bool) or actions < 0:
            continue
        out[turn] = TurnCount(actions, report is True)
    return out


def counted_kinds(counts: dict[int, TurnCount]) -> dict[str, int]:
    """The scorecard kinds the counts show, each at the first turn showing it: more than one
    thing to do in a turn, and a report back asked for."""
    found: dict[str, int] = {}
    for turn in sorted(counts):
        if counts[turn].actions > 1:
            found.setdefault("several_actions", turn)
        if counts[turn].report_back:
            found.setdefault("asks_when_done", turn)
    return found


@dataclass(frozen=True, slots=True)
class Calibration:
    """How the counter's answer compares with turns a person labelled."""

    missed_bundled: tuple[int, ...]
    false_bundled: tuple[int, ...]
    missed_report_back: tuple[int, ...]
    false_report_back: tuple[int, ...]

    @property
    def clean(self) -> bool:
        return not (
            self.missed_bundled
            or self.false_bundled
            or self.missed_report_back
            or self.false_report_back
        )


def calibration(
    counts: dict[int, TurnCount], *, bundled: Sequence[int], report_back: Sequence[int]
) -> Calibration:
    """The counter against labelled turns (`tests/fixtures/turn_counts/`). Every agent turn
    the counts cover and the labels do not name is a single-action turn without a report
    back, so a flag on it is a false one."""
    said_bundled = {t for t, c in counts.items() if c.actions > 1}
    said_report = {t for t, c in counts.items() if c.report_back}
    return Calibration(
        missed_bundled=tuple(sorted(set(bundled) - said_bundled)),
        false_bundled=tuple(sorted(said_bundled - set(bundled))),
        missed_report_back=tuple(sorted(set(report_back) - said_report)),
        false_report_back=tuple(sorted(said_report - set(report_back))),
    )


async def count_turns(
    lines: Sequence[tuple[int, str]], ask: Ask, spend: Spend, model: str
) -> dict[int, TurnCount]:
    """The model's count for each of `lines` (turn, what the agent said); {} when it gives
    none that parses. Counts only: the model is never asked to judge or rewrite."""
    asked = [(t, s) for t, s in lines if s.strip()]
    if not asked:
        return {}
    messages: list[ChatMessage] = [
        {"role": "system", "content": COUNT_INSTRUCTION},
        {"role": "user", "content": count_request(asked)},
    ]
    outcome = await ask(messages, COUNT_MAX_TOKENS, None)
    spend.add(model, outcome.usage)
    try:
        raw = json.loads(outcome.content)
    except json.JSONDecodeError:
        return {}
    return parsed_counts(raw, frozenset(t for t, _s in asked))


# --------------------------------------------------------------------------- findings


@dataclass(frozen=True, slots=True)
class Finding:
    """One fault of one try: the caller it showed with, the call turn, its kind, and the
    step it traces to (None when no step's words match the turn)."""

    persona: str
    title: str
    turn: int
    kind: str
    stage_id: str | None


def _stage_words(stage: ConversationStage) -> set[str]:
    said = [stage.instruction, stage.sounds_like, *stage.scripts.values()]
    said += [step.action for step in stage.procedure]
    said += [turn for example in stage.examples.values() for turn in example.turns]
    return content_words(" ".join(said))


def traced_stage(script: CallScript, reply: str) -> str | None:
    """The stage whose words the agent's reply shares most, when it shares enough: the step
    the in-call model was copying when the fault showed."""
    mine = content_words(reply)
    best: tuple[int, str] | None = None
    for stage in script.stages:
        shared = len(mine & _stage_words(stage))
        if shared >= _TRACE_MIN and (best is None or shared > best[0]):
            best = (shared, stage.id)
    return best[1] if best is not None else None


def findings_of(
    script: CallScript, tries: Sequence[tuple[Recording, dict[str, int]]]
) -> list[Finding]:
    """Each reported kind of each try, at its turn, traced to a step. `tries` holds each
    recording with its kinds (the scorecard's, merged with the counter's)."""
    out: list[Finding] = []
    for rec, kinds in tries:
        for kind, turn in sorted(kinds.items(), key=lambda kv: (kv[1], kv[0])):
            if kind not in REPORTED:
                continue
            reply = rec.turns[turn - 1].text if 0 < turn <= len(rec.turns) else ""
            out.append(
                Finding(
                    persona=rec.persona,
                    title=TRY_WORDS.get(rec.persona, "a simulated caller"),
                    turn=turn,
                    kind=kind,
                    stage_id=traced_stage(script, reply) if reply else None,
                )
            )
    return out


def tried_summary(tries: int, findings: Sequence[Finding]) -> str:
    count = len(findings)
    return f"Tried it {tries} ways: {count} problem{'' if count == 1 else 's'}"


def finding_warnings(
    script: CallScript, findings: Sequence[Finding], *, tries: int, rewritten: frozenset[str]
) -> list[LeftOut]:
    """The findings as the review's warnings, in the owner's words, the first carrying the
    count. A step written again after the try says so: its new words were not tried."""
    from apps.workers.call_sim.scorecard import label

    names = {stage.id: stage.name for stage in script.stages}
    out: list[LeftOut] = []
    for n, finding in enumerate(findings):
        lead = f"{tried_summary(tries, findings)}. " if n == 0 else ""
        again = (
            " Pip wrote this step again after the try; try it yourself before you keep it"
            if finding.stage_id in rewritten
            else ""
        )
        out.append(
            LeftOut(
                part=f"stages.{finding.stage_id}" if finding.stage_id else "",
                name=names.get(finding.stage_id or "", ""),
                rule=(
                    f"{lead}With {finding.title}, at turn {finding.turn}: "
                    f"{label(finding.kind)}.{again}"
                ),
                unfixed=True,
            )
        )
    return out


def step_notes(findings: Sequence[Finding]) -> dict[str, str]:
    """What each step a finding traces to must now do, for the step writer, once per kind."""
    notes: dict[str, list[str]] = {}
    for finding in findings:
        if finding.stage_id is None or finding.kind not in STEP_KINDS:
            continue
        note = _STEP_NOTES[finding.kind]
        kept = notes.setdefault(finding.stage_id, [])
        if note not in kept:
            kept.append(note)
    return {stage_id: "In a try call, " + "; ".join(kept) + "." for stage_id, kept in notes.items()}


# --------------------------------------------------------------------------- the job


_TRIED_SQL: Final[dict[HolderKind, str]] = {
    "campaign": (
        "UPDATE campaigns SET script_proposal = script_proposal || "
        "jsonb_build_object('tried', jsonb_build_object('state', 'trying')) "
        "WHERE id = :hid AND script_proposal->>'id' = :pid "
        "AND script_proposal->>'status' = 'ready' AND script_proposal->'tried' IS NULL "
        "RETURNING script_proposal->'script', script_proposal->'left_out'"
    ),
    "line": (
        "UPDATE inbound_lines SET script_proposal = script_proposal || "
        "jsonb_build_object('tried', jsonb_build_object('state', 'trying')) "
        "WHERE id = :hid AND script_proposal->>'id' = :pid "
        "AND script_proposal->>'status' = 'ready' AND script_proposal->'tried' IS NULL "
        "RETURNING script_proposal->'script', script_proposal->'left_out'"
    ),
}
_STORE_SQL: Final[dict[HolderKind, str]] = {
    "campaign": (
        "UPDATE campaigns SET script_proposal = script_proposal || CAST(:u AS jsonb) "
        "WHERE id = :hid AND script_proposal->>'id' = :pid RETURNING id"
    ),
    "line": (
        "UPDATE inbound_lines SET script_proposal = script_proposal || CAST(:u AS jsonb) "
        "WHERE id = :hid AND script_proposal->>'id' = :pid RETURNING id"
    ),
}


@dataclass(frozen=True, slots=True)
class _Spent:
    """One model's tokens across the tries, in the shape `crm_assist.meter_assist` reads."""

    usage: TokenUsage | None
    capability: AssistCapability


async def _store(
    session: AsyncSession, kind: HolderKind, holder_id: UUID, proposal_id: UUID, update: Any
) -> bool:
    stored = (
        await session.execute(
            text(_STORE_SQL[kind]),
            {"hid": holder_id, "pid": str(proposal_id), "u": json.dumps(update)},
        )
    ).first()
    return stored is not None


async def _meter(
    session: AsyncSession,
    tenant_id: UUID,
    spend: Spend,
    writes: Sequence[Any],
    capability: AssistCapability,
) -> None:
    """Every token the tries and the rewrite spent, refusals included (hard rule 7)."""
    from apps.workers.script_writer import meter

    for model, (tokens_in, tokens_out) in spend.by_model.items():
        await crm_assist.meter_assist(
            session,
            tenant_id=tenant_id,
            ref=new_assist_ref(),
            result=_Spent(TokenUsage(tokens_in, tokens_out), capability),
            model=model,
            feature=crm_assist.ASSIST_FEATURE_SCRIPT_DRAFT,
        )
    await meter(session, tenant_id, writes)


def personas_for_try(direction: str, sensitive: frozenset[str] | None) -> tuple[str, ...]:
    keys = TRIES["outbound" if direction == "outbound" else "inbound"]
    if direction != "outbound" and sensitive and "urgent_danger" in sensitive:
        return (*keys[:2], URGENT_TRY)
    return keys


async def _agent(
    tenant_id: UUID, kind: HolderKind, holder_id: UUID, script: CallScript
) -> tuple[AgentUnderTest, frozenset[str] | None]:
    from apps.api.agents import service as agents_service
    from apps.workers.call_sim.agent import config_agent

    async with tenant_session(tenant_id) as session:
        if kind == "campaign":
            cfg = await agents_service.campaign_config(
                session, tenant_id=tenant_id, campaign_id=holder_id, script=script
            )
        else:
            cfg = await agents_service.line_config(
                session, tenant_id=tenant_id, line_id=holder_id, script=script
            )
        fit = await business_fit(session, tenant_id)
    agent = config_agent(f"{kind}:{holder_id}", cfg, script=script, outbound=kind == "campaign")
    return agent, fit.sensitive


async def _tried(
    agent: AgentUnderTest, keys: Sequence[str], ask: Ask, spend: Spend, model: str
) -> list[Recording]:
    from apps.workers.call_sim.personas import BY_KEY
    from apps.workers.call_sim.simulate import simulate

    return list(
        await asyncio.gather(
            *(
                simulate(
                    BY_KEY[key],
                    agent,
                    agent_ask=ask,
                    caller_ask=ask,
                    spend=spend,
                    model=model,
                    caller_model=model,
                    max_turns=TRY_TURNS,
                )
                for key in keys
            )
        )
    )


async def with_counts(rec: Recording, ask: Ask, spend: Spend, model: str) -> Recording:
    """`rec` carrying the counter's kinds when its call is in another language than English;
    unchanged in English, which the word-list checks read. The agent's opening is not
    counted: it asks for nothing yet."""
    if is_english(rec.language):
        return rec
    lines = [(n, t.text) for n, t in enumerate(rec.turns, 1) if t.speaker == "agent"][1:]
    found = counted_kinds(await count_turns(lines, ask, spend, model))
    return replace(rec, counted=tuple(found.items()))


async def _kinds(
    rec: Recording, agent: AgentUnderTest, ask: Ask, spend: Spend, model: str
) -> dict[str, int]:
    from apps.workers.call_sim.scorecard import score_recording

    counted = await with_counts(rec, ask, spend, model)
    return dict(score_recording(counted, known=agent.known).kinds)


async def _rewritten(
    tenant_id: UUID, kind: HolderKind, holder_id: UUID, script: CallScript, notes: dict[str, str]
) -> tuple[CallScript, list[Any], list[LeftOut]]:
    """The steps the findings trace to, written once more by the step writer."""
    import time

    from apps.workers.script_context import holder_context
    from apps.workers.script_writer import WriteRefusedError, WriteRequest, write_script

    context = await holder_context(tenant_id, kind, holder_id)
    request = WriteRequest(
        "steps", context, time.monotonic(), base=script, step_ids=tuple(notes), notes=notes
    )
    try:
        result = await write_script(request)
    except WriteRefusedError as refused:
        return script, list(refused.spends), []
    return result.script, list(result.spends), list(result.left_out)


async def try_script_draft(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Try one draft on three simulated callers and attach what they showed (see module)."""
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    kind: HolderKind = "line" if payload.get("kind") == "line" else "campaign"
    holder_id = UUID(str(payload["holder_id"]))
    proposal_id = UUID(str(payload["proposal_id"]))
    ids = {"holder_id": str(holder_id), "kind": kind}
    async with tenant_session(tenant_id) as session:
        claimed = (
            await session.execute(
                text(_TRIED_SQL[kind]), {"hid": holder_id, "pid": str(proposal_id)}
            )
        ).first()
        quota = await read_ai_quota(session, tenant_id=tenant_id) if claimed else None
    if claimed is None or quota is None:
        return "not_pending"
    script = CallScript.model_validate(claimed[0])
    left_out = script_proposals.left_out_of(claimed[1] or [])

    async def finish(state: str, update: dict[str, Any] | None = None) -> str:
        async with tenant_session(tenant_id) as session:
            await _store(
                session, kind, holder_id, proposal_id, {**(update or {}), "tried": {"state": state}}
            )
        log.info("script_draft_tried", extra={**ids, "state": state})
        return state

    if not script.stages:
        return await finish("skipped_no_steps")
    if quota.at_ceiling or quota.platform_paused:
        return await finish("skipped_allowance")
    settings = get_settings()
    leg = google_leg_for(settings.thinnest_own_model_default)
    capability = assist_capability(tenant_leg=leg)
    if not settings.gemini_api_key or not leg.serves_dashboard:
        return await finish("skipped_no_model")
    if not capability.available or capability.provider != GOOGLE_PROVIDER:
        return await finish("skipped_no_model")

    from apps.workers.call_sim.simulate import Spend, google_ask

    model = leg.model
    ask = google_ask(settings.gemini_api_key, model)
    spend = Spend()
    writes: list[Any] = []
    try:
        agent, sensitive = await _agent(tenant_id, kind, holder_id, script)
        keys = personas_for_try(agent.direction, sensitive)
        recordings = await _tried(agent, keys, ask, spend, model)
        tries = [(rec, await _kinds(rec, agent, ask, spend, model)) for rec in recordings]
        findings = findings_of(script, tries)
        notes = step_notes(findings)
        rewritten: frozenset[str] = frozenset()
        written = script
        more: list[LeftOut] = []
        if notes:
            written, spent, more = await _rewritten(tenant_id, kind, holder_id, script, notes)
            writes += spent
            rewritten = frozenset(notes) if written != script else frozenset()
    except Exception:
        # Stored and metered rather than raised: the claim is taken, so a retry by the queue
        # would find nothing to do and the tokens already spent would go unmetered.
        log.exception("script_draft_try_failed", extra=ids)
        async with tenant_session(tenant_id) as session:
            await _store(session, kind, holder_id, proposal_id, {"tried": {"state": "failed"}})
            await _meter(session, tenant_id, spend, writes, capability)
        return "failed"
    warnings = finding_warnings(written, findings, tries=len(keys), rewritten=rewritten)
    update: dict[str, Any] = {
        "left_out": script_proposals.left_out_record([*left_out, *more, *warnings]),
        "tried": {
            "state": "done",
            "tries": len(keys),
            "problems": len(findings),
            "rewritten": sorted(rewritten),
            # Kinds and turns only, never a line from the calls (hard rule 6).
            "found": [
                {"persona": f.persona, "turn": f.turn, "kind": f.kind, "step": f.stage_id}
                for f in findings
            ],
        },
    }
    if written != script:
        update["script"] = written.model_dump(mode="json")
    async with tenant_session(tenant_id) as session:
        stored = await _store(session, kind, holder_id, proposal_id, update)
        await _meter(session, tenant_id, spend, writes, capability)
    log.info(
        "script_draft_tried",
        extra={
            **ids,
            "state": "done" if stored else "replaced",
            "problems": len(findings),
            "rewritten": len(rewritten),
        },
    )
    return "done" if stored else "not_pending"


__all__ = [
    "COUNT_INSTRUCTION",
    "REPORTED",
    "STEP_KINDS",
    "TRIES",
    "TRY_JOB",
    "TRY_TURNS",
    "TRY_WORDS",
    "Calibration",
    "Finding",
    "TurnCount",
    "calibration",
    "count_request",
    "count_turns",
    "counted_kinds",
    "finding_warnings",
    "findings_of",
    "parsed_counts",
    "personas_for_try",
    "queue_try",
    "step_notes",
    "traced_stage",
    "tried_summary",
    "try_script_draft",
    "with_counts",
]
