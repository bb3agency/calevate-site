"""Two-speed publishing and the cost-runaway guard (SURFACES §2b) — the API half.

    "**Two-speed publishing** — script/flow/actions/webhook edits require an explicit
     **'Apply to live calls'**; voice, extraction fields and training apply
     immediately. Split by blast radius, with an unsaved-changes banner offering Apply
     or Undo. Nothing goes live silently."  (docs/SURFACES.md §2b:101)

    "**Cost-runaway guard** — a per-agent max call length (their default 10 min,
     adjustable). We have no equivalent today and should."  (§2b:107)

WHAT WAS ACTUALLY MISSING
-------------------------
Prompt versioning with an explicit publish already existed (FLOWS §7), so the split
looked half-present. It was worse than half-present: it was INVERTED, and both halves
were inverted in the same direction — towards publishing the thing you meant to hold
and holding the thing you meant to publish.

    field           §2b lane      behaviour before this module
    -----------     ----------    -------------------------------------------------
    script          staged        `write_prompt_version` re-published a LIVE agent in
                                  the same transaction. Every version was born live.
    voice           immediate     a voice write never touched the
                                  engine; the response said `republish_required`.
                                  CLOSED BY D-586 — see below.
    training (T0)   immediate     `recompile_t0` re-published a LIVE agent. Correct.
    extraction      immediate     admin-only edit, no engine hop. Correct.
    call length     (absent)      no column; every agent published the SDK default.

So FLOWS §7's "explicit publish" was about prompt VERSIONING, not prompt PUBLISHING:
creation and activation were one step, as `insert_prompt_version` said in as many
words. The missing thing was never a button. It was a second pointer — somewhere to
record that the script the client is editing and the script the engine is running are
allowed to differ. `agents.live_prompt_id` (migration a4e7b2c95d18) is that pointer,
and `system_prompt_id IS DISTINCT FROM live_prompt_id` IS the pending state, derived
rather than stored so it cannot drift the way a `has_unsaved_changes` flag would.

WHY THE FAST LANE NEEDED THE SLOW LANE FIRST
--------------------------------------------
`publish_agent` sends ONE `AgentConfig` carrying script, voice, models and cap
together. Before the applied pointer there was no way to push a voice without also
pushing whatever sat in `system_prompt_id`. A fast
lane was not unbuilt, it was unbuildable. Reading the applied pointer at publish time
is what makes "apply the cap now, leave the draft script alone" expressible at all.

WHICH SIDE EACH FIELD FALLS ON
------------------------------
`LANES` below is the answer as DATA, with the precedence rule §2b asks the UI to state
attached to it. The test is not "how risky does this feel" but §2b's own sentence —
*script decides content, rules decide conduct, voice only changes delivery*:

- **script** is content. It is the only field that changes what the agent SAYS, it is
  the field a client is legally answerable for as the Principal Entity, and it is the
  one whose bad version is discovered by a customer on the phone. Staged.
- **max call length** is conduct. It cannot alter one word; it can only reduce
  exposure. Immediate.
- **voice** is delivery. Immediate per §2b, and since D-586 the CODE is immediate too:
  choosing a voice (`lifecycle.update_agent`) writes the row and re-publishes a live
  agent in the same transaction, exactly as the cap does.
  `PendingState.voice`
  still reports configured-vs-sent as two fields, because a PAUSED or draft agent, and
  an agent published before the mirror existed, still make them two facts.
- **extraction fields** shape CRM columns, not the call. Immediate.
- **training (T0)** is immediate, with one documented exception in `agents/t0.py`: a
  recompile splices into the DRAFT body, so while a script edit is staged the
  recompile stages with it rather than dragging an unapproved script live.

A voice write republishes the APPLIED script (`live_prompt_id`), so a
voice change still cannot drag an unapproved draft onto a live line, and a PAUSED or
draft agent is not published by a voice write — `publish_agent` writes
`status = 'live'`, so republishing one would put a switched-off agent back on the
frontline as a side effect of a delivery change. For those, `PendingState.voice` still
reports the configured voice and the sent voice as two fields.

Sessions: every function here opens its own `tenant_session`, so an agent belonging to
another tenant is invisible and "not found" and "belongs to someone else" are the same
answer (hard rule 1). Nothing in this module logs a prompt body or a summary derived
from one (hard rule 6) — version NUMBERS only.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar, Final, Literal, cast
from uuid import UUID

from calevate_shared.call_script import opening_line_of, said_notices_of
from calevate_shared.engine import (
    AgentConfig,
    DisclosurePosture,
    HandoffSpec,
    VoiceEngine,
    compose_opening_line,
    introduces_itself,
    said_as_taught,
)
from calevate_shared.spoken_guard import introduced_opening_problem, without_greeting
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.engine_limits import (
    NOTICE_NEEDS_ROOM,
    FirstWordsOver,
    first_words_over_limit,
    refuse_notice_without_room,
)
from apps.api.agents.give_callers_time import apply_where_default
from apps.api.agents.hosted_voices import parse_hosted_voice_id, source_rate_key
from apps.api.agents.live_apply import queue_live_apply
from apps.api.agents.models import is_published
from apps.api.agents.opening_notices import queue_account_holder_notices, queue_opening_notices
from apps.api.agents.reconciliation import TRUTHFUL_ANSWER_MISSING
from apps.api.agents.service import (
    CAMPAIGN_HOLDING_STATUSES,
    AgentRow,
    effective_call_cap,
    publish_agent,
    refuse_call_cap_out_of_range,
)
from apps.api.agents.verification import EngineDrift, PublishVerification, verify_publish
from apps.api.agents.voices import Voice, get_voice
from apps.api.agents.where_it_works import (
    AGENT_REF_COLUMN,
    acting_where_it_works,
    engine_of_ref,
)
from apps.api.billing.engine_minutes import client_voice_tier
from apps.api.billing.lots import voice_tier_rates
from apps.api.billing.plans import NOW_SQL, OVERAGE_RATE_SECOND_SQL, plan_in_effect_sql
from apps.api.billing.rates import VoiceTier
from apps.api.billing.service import to_paise
from apps.api.compliance.call_notices import (
    AI_NOTICE_SQL,
    RECORDING_NOTICE_SQL,
    read_account_notices,
)
from apps.api.compliance.caller_memory import (
    CALLER_MEMORY_ATTESTATION,
    CALLER_MEMORY_ATTESTATION_VERSION,
    spdi_refuses_memory,
    statement_is_current,
)
from apps.api.core.errors import ProblemError, ProblemExtension, problem_responses
from apps.api.core.logging import get_logger
from apps.api.db.result import rowcount_of
from apps.api.db.session import tenant_session
from apps.api.engine import acting_for, engine_capabilities, engine_named, get_engine
from apps.api.engine.hosted_platform import hosted_agent_limits
from apps.api.tenancy.business_copy import capabilities_for

log = get_logger(__name__)

Lane = Literal["staged", "live"]

# SURFACES §2b's rule, short enough for a banner, worded for where a call's words are now
# written: on each Inbound line and campaign, never on an agent (D-1005, D-1009).
PRECEDENCE_RULE = (
    "Each Inbound line's and campaign's script decides what is said, rules decide conduct, "
    "the voice only changes delivery."
)


@dataclass(frozen=True, slots=True)
class LaneEntry:
    """One configurable field and the speed at which it reaches a live agent.

    Shipped as data rather than as prose in a handler so the client app renders the
    same split the server enforces — a UI that paraphrases this table is how "voice
    applies immediately" becomes a support ticket.
    """

    field: str
    lane: Lane
    # 1 content, 2 conduct, 3 delivery — the precedence rule as a sort key. Lower wins
    # when two changes disagree about what the agent should do.
    precedence: int
    why: str


LANES: tuple[LaneEntry, ...] = (
    LaneEntry(
        field="script",
        lane="staged",
        precedence=1,
        why=(
            "What a call says is written on its Inbound line or campaign, and a bad version "
            "is discovered by a customer on the phone, so a change there waits until it is "
            "put live on that line or campaign."
        ),
    ),
    LaneEntry(
        field="max_call_duration_s",
        lane="live",
        precedence=2,
        why=(
            "A call-length cap decides conduct, not content: it cannot change one "
            "word the agent says, only how long it may keep saying it."
        ),
    ),
    LaneEntry(
        field="training",
        lane="live",
        precedence=2,
        why=(
            "Approved knowledge belongs to the business, so once it is published it reaches "
            "the calls of every Inbound line and campaign, whichever agent's voice they use."
        ),
    ),
    LaneEntry(
        field="voice",
        lane="live",
        precedence=3,
        why=(
            "A voice only changes delivery. It cannot change what is said or decided, "
            "so it applies to the next call."
        ),
    ),
)

_LANE_BY_FIELD: dict[str, LaneEntry] = {entry.field: entry for entry in LANES}

# The table is the contract; a duplicate would silently shadow a lane.
assert len(_LANE_BY_FIELD) == len(LANES), "duplicate field in LANES"


def lane_of(field_name: str) -> LaneEntry:
    """The lane a configurable field is on, or a KeyError — an unknown field is a
    programming mistake, not a client input."""
    return _LANE_BY_FIELD[field_name]


@dataclass(frozen=True, slots=True)
class AgentVoice:
    """One voice at one moment: the id stored on the row, plus the catalog entry when
    we recognise it.

    `catalog` is None for a string outside `agents/voices.CATALOG` — a row set before
    the catalog existed, or an entry retired since. The id is still returned, because
    "we do not recognise this voice" and "there is no voice" are different answers and
    only one of them is worth an operator's attention.
    """

    voice_id: str
    provider: str | None
    catalog: Voice | None
    #: The name of a voice the engine supplies itself (D-687 hosted catalogue), which
    #: `agents/voices.CATALOG` does not hold. None for a voice of our own.
    label: str | None = None
    #: The client rung of a voice the engine supplies, from the rate key a call on it is
    #: metered at. None for a voice of our own: its provider decides the rung.
    tier: VoiceTier | None = None


@dataclass(frozen=True, slots=True)
class VoiceState:
    """What the agent is CONFIGURED to speak in, and what the engine was last SENT.

    THE WHOLE POINT IS THAT THESE ARE TWO FIELDS, AND D-586 DID NOT COLLAPSE THEM.
    A voice write re-publishes a LIVE agent in the same transaction, so on a live
    agent the two converge on the write. They stay two facts everywhere else, and every
    one of those states is reachable:

        draft / not published   nothing is on the engine to hold a voice
        paused                  an engine object exists and still holds the OLD voice;
                                a voice write deliberately does not republish it,
                                because `publish_agent` writes `status = 'live'` and a
                                delivery change must not put a switched-off agent back
                                on the frontline
        published pre-mirror    `live_tts_voice` is NULL; a sync we cannot prove

    Answering with one of them and calling it "the voice" is the same defect
    `live_prompt_id` was added to fix for the script and that `set_call_cap`'s
    in-transaction republish avoids for the cap — twice already, under two other names.

    `live` is None when nothing has been recorded as sent. Two situations produce that
    and they are NOT distinguishable from the row, which is why the caller is given
    `PendingState.published` to read alongside:

        published = False   nothing is on the engine; there is nothing to know
        published = True    published before migration c8b3f14e7a29, or published with
                            no voice set — either way we cannot PROVE the engine holds
                            the configured voice

    Both resolve the same way: `republish_required` is true whenever the two are
    distinct, so an unknown live voice errs towards "publish again", never towards a
    claim of sync we cannot support.
    """

    configured: AgentVoice | None
    live: AgentVoice | None
    # `live IS DISTINCT FROM configured`, and the agent is actually on the engine. An
    # unpublished agent has no callers to mislead, so it is never "republish required".
    republish_required: bool
    headline: str
    #: WHY A VOICE ON THIS AGENT IS SHOWN AS A RAW ENGINE REF, or None when both voices
    #: resolve. D-617.
    #:
    #: `_reading` degrades an unrecognised id to the id itself, deliberately — an operator
    #: can quote an id, and "unknown" reads as a fault rather than as a voice we no longer
    #: list. What was missing is the SENTENCE beside it. A live client's panel printed
    #: `sonic-3.5:b6dafaa0-…` twice, under "Callers hear now" and "Configured", with
    #: nothing anywhere saying what that string was or what to do — which is the defect
    #: class of coding "we do not know" as "nothing happened".
    #:
    #: COMPOSED HERE rather than in the two consoles for `headline`'s reason: there are two
    #: screens, one client and one admin (D-177), and a sentence about the catalogue
    #: written twice in TypeScript is a sentence that comes to say two things. It is
    #: client-readable, so it names no vendor and no setting of ours.
    unnamed_note: str | None


@dataclass(frozen=True, slots=True)
class VerificationState:
    """WHAT WAS CONFIRMED, as opposed to what was sent (migration c1f6a94d2b07).

    `VoiceState` above splits CONFIGURED from SENT. This splits SENT from CONFIRMED, and
    it is the third field on this screen answering one shape of question, for the third
    time, for the same reason: a screen that renders one of two facts as "the" answer is
    wrong on exactly the agents where the difference matters.

    `state` is the stored verdict, so it is a fact about the LAST PUBLISH rather than
    about this instant. `agents/publishing.py::engine_drift_for` is the read that asks the
    engine right now — deliberately a separate, explicit call, because it costs a vendor
    round trip and a banner must not.
    """

    state: str
    verified_at: datetime | None
    #: True only for `applied`. Never true by default — an unread property is not a
    #: passed one, which is the entire `AgentSnapshot.*_readable` doctrine.
    confirmed: bool
    headline: str
    #: **CAN THIS DEPLOYMENT PUBLISH TO ITS VOICE PLATFORM AT ALL?** (D-281)
    #:
    #: Not a fact about this agent — a fact about the engine, read from
    #: `EngineCapabilities.hosts_agents()`. False means the selected platform's agents are
    #: programs deployed to it elsewhere, so there is no create endpoint and no prompt
    #: read-back, and `publish_agent` refuses every attempt by name.
    #:
    #: IT IS ON THIS OBJECT AND NOT A NEW ONE because a screen asking "what is the state
    #: of publishing for this agent" must get one answer, and "unverified, and also
    #: impossible" from two endpoints is how a console comes to offer a button a route
    #: refuses — the divergence D-93 exists to remove. Every other field here describes a
    #: publish that HAPPENED; this one says whether the next one can.
    publishable: bool


@dataclass(frozen=True, slots=True)
class PendingChange:
    """One staged, unapplied change. Version NUMBERS and a lane, never a body."""

    field: str
    lane: Lane
    staged_version: int
    live_version: int | None
    staged_at: datetime
    headline: str
    why: str


@dataclass(frozen=True, slots=True)
class PendingState:
    """What the unsaved-changes banner needs, in one read.

    `worst_case_call_cost_inr` is the answer to the question a cap is really asking —
    what does one runaway call cost me — computed from the dearest minute this account can
    actually be charged (`worst_case_rate`: the plan's overage rate, or, for a prepaid
    account that has no plan row at all, its own credit lots' rate). `None` still means "we
    cannot say", and now means it only when nothing on the account can price a minute.
    """

    agent_id: UUID
    agent_status: str
    published: bool
    has_pending: bool
    pending: list[PendingChange]
    effective_call_cap_s: int
    call_cap_is_platform_default: bool
    worst_case_call_cost_inr: Decimal | None
    # NOT a member of `pending`, and that is a statement about what Apply does rather
    # than an oversight. `pending` is the list Apply and Undo act on: every entry is a
    # `prompt_versions` number, Apply moves `live_prompt_id` and Undo moves it back. A
    # voice divergence has no version to name and neither button clears it on its own —
    # `undo_staged` does not touch the voice columns at all, so listing one here would
    # put an Undo next to a change it cannot undo. Since D-586 a divergence on a LIVE
    # agent cannot outlive the write that created it (a voice write republishes), so
    # what is left here is a draft agent, a PAUSED one, and an agent published before the
    # mirror existed — none of which Apply or Undo acts on either. It is cleared by a
    # PUBLISH, which is what `_next_step` says. (Apply clears it as a side effect when a
    # script is ALSO staged, because `apply_to_live` publishes; the mirror is written by
    # `publish_agent` wherever it is called from, so the answer stays correct either way.)
    voice: VoiceState
    #: What a read-back CONFIRMED at the last publish. Not a member of `pending` for the
    #: same reason `voice` is not: neither Apply nor Undo acts on it, and an unconfirmed
    #: publish is cleared by publishing again, not by moving a pointer.
    engine_verification: VerificationState
    #: The WORST verdict over the engine agents carrying this agent's work (D-1019): its own
    #: while it holds one, its live inbound lines' and its running or paused campaigns'. None
    #: when nothing carries it. For an agent holding no engine agent of its own this is what
    #: "confirmed on the voice platform" means (`holders_verification`).
    holders_verification: VerificationState | None = None
    precedence_rule: str = PRECEDENCE_RULE
    lanes: tuple[LaneEntry, ...] = field(default=LANES)


@dataclass(frozen=True, slots=True)
class ApplyResult:
    agent_id: UUID
    applied: bool
    live_version: int
    engine_synced: bool


@dataclass(frozen=True, slots=True)
class UndoResult:
    agent_id: UUID
    undone: bool
    discarded_version: int | None
    live_version: int | None


#: The account's two switches (D-1021), keyed by the field the API names them by, to the
#: audit action stem, so one spelling serves the setter, the route and the audit row.
DISCLOSURE_TOGGLES: dict[str, str] = {
    "ai_disclosure_enabled": "organization.ai_disclosure",
    "recording_notice_enabled": "organization.recording_notice",
}
#: The action a flip of an agent's own switch wrote before D-1021; still read, so an owner
#: who switched the AI notice off on an agent is not overruled by the first-run step.
LEGACY_AGENT_AI_OFF_ACTION: Final = "agent.ai_disclosure_disabled"


def audit_action_for(field: str, *, enabled: bool) -> str:
    """The `audit_log.action` for one switch flip — WHICH switch and WHICH way, in the row.

    NOT a single `agent.disclosure_changed` with the detail in `summary`, and that is the
    whole point rather than a style choice: `write_audit` deliberately does NOT persist
    `summary` (there is no such column — it goes to the JSONL log stream, keyed by entry
    id). So anything that must survive in the hash-chained LEDGER has to be in a column,
    and `action` is the only column with room for it. A regulator asking "when did this
    client stop announcing their agent as an AI, and who decided" is answered by one
    indexed read of `audit_log`, not by joining a ledger to a log shipper.
    """
    return f"{DISCLOSURE_TOGGLES[field]}_{'enabled' if enabled else 'disabled'}"


@dataclass(frozen=True, slots=True)
class DisclosureResult:
    """The account's two switches after one request (D-1021)."""

    ai_disclosure_enabled: bool
    recording_notice_enabled: bool
    #: The fields this call actually changed, so a caller (and the audit writer above it)
    #: can tell a real flip from a re-assertion of the state that was already there.
    changed: tuple[str, ...]
    #: The live-apply run that republishes every live agent, line and campaign of the
    #: account with the change; None when nothing changed.
    live_apply_run_id: UUID | None


@dataclass(frozen=True, slots=True)
class CallerMemoryResult:
    """What one agent's caller-continuity switch is now, after a flip (D-513)."""

    agent_id: UUID
    enabled: bool
    #: The notices said at the start of a call, recomposed. Nothing about memory is said on a
    #: call (D-971), so this does not change with the switch.
    opening_line: str
    #: Did the change reach the voice platform? False for an agent it does not hold (a
    #: draft): there is nothing to push to, and the first publish carries it.
    engine_synced: bool
    #: True when this call was a no-op because the switch was already where it was asked to
    #: be. Lets the route write one audit row per DECISION rather than per double-click.
    unchanged: bool
    #: When this business attested that its calls are safe to remember. `None` only on the
    #: OFF path, which needs no attestation.
    attested_at: datetime | None
    #: WHO confirmed it, by name. `None` when nobody has, and also when the person who did
    #: has since left — the attestation is the organisation's, so the row survives them
    #: (`caller_memory_attested_by` is `ON DELETE SET NULL`).
    #:
    #: IT IS HERE BECAUSE A CLIENT SWITCHING A SECOND AGENT ON IS NOT ASKED AGAIN, and a
    #: permission that silently does not apply to you is one nobody can audit from their
    #: own screen. "Confirmed by Asha on 2 September" is the sentence that makes "we did
    #: not ask you this time" explicable. The audit ledger is the durable record of the
    #: act; this is the one a client can read.
    attested_by_name: str | None
    #: The `CALLER_MEMORY_ATTESTATIONS` version this business accepted; `None` when nobody has.
    attested_version: int | None = None
    #: The statement version this call recorded, or None when it recorded no acceptance. The
    #: route audits an acceptance whether or not the switch moved: a re-acceptance (D-900) is
    #: made on an agent that is already on.
    statement_accepted: int | None = None


@dataclass(frozen=True, slots=True)
class CallCapResult:
    agent_id: UUID
    max_call_duration_s: int | None
    effective_call_cap_s: int
    is_platform_default: bool
    engine_synced: bool
    worst_case_call_cost_inr: Decimal | None


@dataclass(frozen=True, slots=True)
class _AgentRow:
    status: str
    engine_agent_ref: str | None
    draft_version: int | None
    draft_at: datetime | None
    live_version: int | None
    max_call_duration_s: int | None
    tts_voice: str | None
    tts_provider: str | None
    live_tts_voice: str | None
    live_tts_provider: str | None
    verify_state: str
    verified_at: datetime | None
    #: The voice chosen from an engine's own catalogue (ThinnestAI), and its name there.
    engine_voice_id: str | None = None
    engine_voice_label: str | None = None
    #: The rate key its active route is metered at, which decides the rung a call bills on.
    engine_rate_key: str | None = None

    @property
    def is_live(self) -> bool:
        return self.status == "live"

    @property
    def has_pending(self) -> bool:
        return self.draft_version is not None and self.draft_version != self.live_version

    @property
    def published(self) -> bool:
        # Ready by its status (D-1019): an agent whose lines and campaigns hold the engine
        # agents has no ref of its own. A ref still counts while agents keep one, so an
        # archived agent whose vendor object stands reads as it did.
        return is_published(self.status) or bool(self.engine_agent_ref)

    @property
    def voice_diverged(self) -> bool:
        """SQL's `IS DISTINCT FROM`, in Python. NULL on either side is a value here, not
        an unknown: "no voice configured" and "nothing recorded as sent" are answers."""
        return self.live_tts_voice != self.tts_voice


_AGENT_SQL = (
    "SELECT a.status, a.engine_agent_ref, d.version, d.created_at, l.version, "
    "a.max_call_duration_s, a.tts_voice, a.tts_provider, a.live_tts_voice, "
    "a.live_tts_provider, a.live_verify_state, a.live_verified_at, a.engine_voice_id, "
    "COALESCE(hv.display_label, hv.label), "
    "(SELECT r.engine_rate_key FROM engine_agent_routes r WHERE r.agent_id = a.id "
    "AND r.active ORDER BY r.updated_at DESC LIMIT 1) FROM agents a "
    "LEFT JOIN platform_voice_catalog hv ON hv.voice_id = a.engine_voice_id "
    "LEFT JOIN prompt_versions d ON d.id = a.system_prompt_id "
    "LEFT JOIN prompt_versions l ON l.id = a.live_prompt_id "
    "WHERE a.id = :aid AND a.deleted_at IS NULL"
)
_VOICE_LABEL_SQL: Final = text(
    "SELECT COALESCE(display_label, label) FROM platform_voice_catalog WHERE voice_id = :vid"
)


async def _load(session: AsyncSession, agent_id: UUID) -> _AgentRow:
    row = (await session.execute(text(_AGENT_SQL), {"aid": agent_id})).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    from apps.api.agents.engine_voices import spoken_voice_id

    voice_id, voice_label = row[12], row[13]
    heard = await spoken_voice_id(session, agent_id=agent_id, voice_id=voice_id)
    if heard != voice_id:
        voice_id = heard
        voice_label = (await session.execute(_VOICE_LABEL_SQL, {"vid": heard})).scalar()
    return _AgentRow(
        status=str(row[0]),
        engine_agent_ref=row[1],
        draft_version=int(row[2]) if row[2] is not None else None,
        draft_at=row[3],
        live_version=int(row[4]) if row[4] is not None else None,
        max_call_duration_s=int(row[5]) if row[5] is not None else None,
        tts_voice=row[6],
        tts_provider=row[7],
        live_tts_voice=row[8],
        live_tts_provider=row[9],
        verify_state=str(row[10]),
        verified_at=row[11],
        engine_voice_id=voice_id,
        engine_voice_label=voice_label,
        engine_rate_key=row[14],
    )


async def _overage_rate(session: AsyncSession, tenant_id: UUID) -> Decimal | None:
    """The DEAREST per-minute rate this plan can charge, or None when it states none.

    None is not zero. A missing rate means "we cannot tell you what this costs", and
    quoting ₹0.00 for a ten-minute call is the one answer that is actively wrong.

    **The dearest, because this feeds a worst case.** A plan may now quote two rates —
    `overage_rate` and `overage_rate_second`, the plan's two overage-rate slots (D-36) —
    and which one a call bills at is decided by the rung it is metered on, which is not
    knowable in advance. A ceiling computed from the cheaper rung would promise a
    number the very next call can exceed, and a cost ceiling has exactly one direction
    of error it must not have.

    Taken as GREATEST rather than "the premium column", for the same reason
    `billing.service.split_overage` spends the included allowance on the dearer rung by
    PRICE rather than by label: the two columns are named for the rungs they price
    today, and a plan that ever quoted them the other way round would silently invert
    every guarantee that read the label instead of the number.
    """
    row = (
        await session.execute(
            text(
                # GREATEST ignores NULLs, so a plan quoting only one rate answers with
                # it — the same reason `billing/caps.py` uses LEAST for the cap pair.
                #
                # Resolved through `plan_in_effect_sql` rather than "newest row wins":
                # a quote is a promise about the NEXT call, so it must price on the plan
                # in force now, not on one an operator has staged for next month.
                plan_in_effect_sql(f"GREATEST(overage_rate, {OVERAGE_RATE_SECOND_SQL})", at=NOW_SQL)
            ),
            {"tid": tenant_id},
        )
    ).first()
    if row is None or row[0] is None:
        return None
    return Decimal(str(row[0]))


async def _credit_lot_rate(session: AsyncSession, tenant_id: UUID) -> Decimal | None:
    """The DEAREST per-minute rate this WALLET can charge, or None when nothing can price a
    minute — the prepaid answer to the question `_overage_rate` answers for a plan.

    **A PREPAID ACCOUNT HAS NO PLAN ROW**, which is not a defect and is said outright by the
    metering path (`workers/pipeline.py`: the prepaid tiers are the ones with no plan to
    read). So `_overage_rate` answered None for every one of them and the screen said "we
    cannot put a number on it" one cell away from the very rate it was already rendering —
    the lot rate, on the same response. Under D-547 that lot rate is the real price of a
    minute for these accounts: what a call costs is the rate frozen on the credit lot it
    draws from (`billing/lots.voice_tier_rates`, oldest lot first), so it is the figure a
    worst case must be struck from.

    DEAREST BY PRICE, NEVER BY TIER NAME, for `_overage_rate`'s reason exactly: a ceiling
    computed from the cheaper of the two rates promises a number the very next call can
    exceed, and which tier runs a given call is not knowable in advance. Taking the maximum
    of the rates themselves — rather than "the Cartesia one" — also survives a wallet whose
    two lots were sold at rates the other way round.

    None when NO tier can be priced, which is the empty or overdrawn wallet: there is no
    open lot, so there is no rate, and a card figure would be a guess about a purchase
    nobody has made (`billing/lots.TierRate`).
    """
    quoted = [
        tier.inr_per_min
        for tier in await voice_tier_rates(session, tenant_id=tenant_id)
        if tier.inr_per_min is not None
    ]
    return max(quoted) if quoted else None


async def worst_case_rate(session: AsyncSession, tenant_id: UUID) -> Decimal | None:
    """THE ONE DOOR to "what is the dearest minute this account can be charged": the plan's
    rate when it quotes one, else the wallet's.

    The order is the order the money itself resolves in — a committed plan's overage rate is
    what a bundled account is billed at, and a prepaid account is billed off its lots — so
    this is not a fallback chain looking for any number, it is each tier's own answer asked
    in turn. Both callers of a worst case go through it, so the cap screen and the cap WRITE
    cannot quote different ceilings for one account.
    """
    # `is not None`, never `or`: a plan that genuinely quotes ₹0 a minute is a real answer
    # and `Decimal("0")` is falsy, so `or` would silently price that account off its lots.
    plan_rate = await _overage_rate(session, tenant_id)
    if plan_rate is not None:
        return plan_rate
    return await _credit_lot_rate(session, tenant_id)


def worst_case_cost(cap_s: int, rate_inr: Decimal | None) -> Decimal | None:
    """What one call that runs the whole cap costs, in NUMERIC INR (hard rule 7).

    Billed minutes are WHOLE minutes — `plans.overage_rate` is per minute and
    `billing/invoice.py` multiplies a minute quantity by it — so a 330s cap is six
    billable minutes, not five and a half. Rounding the duration DOWN here would
    understate the guarantee the cap exists to give, which is the only direction of
    error a cost ceiling must not have.
    """
    if rate_inr is None:
        return None
    minutes = Decimal((cap_s + 59) // 60)
    return to_paise(minutes * rate_inr)


def _pending_changes(row: _AgentRow) -> list[PendingChange]:
    if not row.has_pending or row.draft_version is None:
        return []
    entry = lane_of("script")
    return [
        PendingChange(
            field=entry.field,
            lane=entry.lane,
            staged_version=row.draft_version,
            live_version=row.live_version,
            staged_at=row.draft_at or datetime.min,
            # No prompt text: a prompt body carries a client's prices and staff names, and
            # this string is destined for a banner and a log (rule 6). No version number
            # either: owners see dates and notes, never versions (founder, 10 Oct 2026).
            headline=(
                "Script changes are waiting to go live."
                if row.live_version
                else "The script is waiting to go live."
            ),
            why=entry.why,
        )
    ]


def _agent_voice(voice_id: str | None, provider: str | None) -> AgentVoice | None:
    """One stored voice as the API answers it, or None when the column is empty.

    The catalog lookup is best-effort ON PURPOSE. `agents.tts_voice` is free text
    (`voices.py` explains why the allowlist lives at the API rather than the schema), so
    a value we no longer offer must still read back as itself. Returning None for an
    unrecognised id would make an agent speaking a retired voice indistinguishable from
    one speaking none — and "none" is the reading that would send an operator to set a
    voice that is already set.
    """
    if not voice_id:
        return None
    return AgentVoice(voice_id=voice_id, provider=provider, catalog=get_voice(voice_id))


def _voice_headline(row: _AgentRow, configured: AgentVoice | None, live: AgentVoice | None) -> str:
    """The one sentence a banner can carry, composed where the facts are.

    Written here rather than in the UI for the reason the lane table is: a screen that
    paraphrases the configured/live relationship is how "voice applies immediately"
    becomes a support ticket. Names voices by their catalog LABEL where we have one and
    by their raw id otherwise — never a guess, and never silence.
    """
    if configured is None:
        return "No voice has been set on this agent."
    chosen = _reading(configured)
    if not row.published:
        return f"This agent is not on the voice platform yet; publishing it will use {chosen}."
    if not row.voice_diverged:
        return f"Callers hear {chosen} — the voice platform is holding the configured voice."
    if live is None:
        return (
            f"Callers hear whatever voice was last published; we have no record of which. "
            f"{chosen} reaches them at the next publish."
        )
    return f"Callers still hear {_reading(live)}; {chosen} reaches them at the next publish."


def _reading(voice: AgentVoice) -> str:
    """A voice in the words an operator picks on, degrading to the raw id.

    The degradation is never silent any more: `_unnamed_note` supplies the sentence that
    says what the raw id is, and `VoiceState.unnamed_note` carries it beside this string
    (D-617).
    """
    if voice.catalog:
        return voice.catalog.label
    return voice.label or voice.voice_id


#: What a reader is told when a voice on this agent has no catalogue entry to name it by.
#:
#: ONE SENTENCE FOR BOTH REALMS, and it names no vendor, no provider and no setting —
#: `GET /v1/agents/{id}/pending` is read by the client's own console as well as the
#: operator's. It says three things in the order a reader needs them: what the string is,
#: that the agent is unaffected, and who moves it. "Not shown in the list below" is the
#: fact the founder actually reported, so it is stated rather than left to be inferred
#: from a shorter picker.
VOICE_NOT_IN_CATALOGUE_NOTE: Final = (
    "The code shown is the voice platform's own reference for this voice. We cannot put a "
    "name to it, because the voice is not in the list of voices this platform currently "
    "offers — so it is not one of the choices below either. The agent goes on speaking in "
    "it and callers hear no difference; it simply cannot be re-selected once it is changed. "
    "Ask us if this voice should be offered again."
)


def _unnamed_note(voices: tuple[AgentVoice | None, ...]) -> str | None:
    """`VOICE_NOT_IN_CATALOGUE_NOTE` when any voice on this agent cannot be named, else None.

    ONE note for the pair rather than one per voice: on every reachable state the two ids
    are the same unnameable string or one of them is absent, and two identical paragraphs
    under two labels is how a reader concludes something different is wrong with each.
    """
    if any(voice is not None and voice.catalog is None and voice.label is None for voice in voices):
        return VOICE_NOT_IN_CATALOGUE_NOTE
    return None


def _engine_voice_state(row: _AgentRow) -> VoiceState:
    """The voice of an agent whose engine supplies its own voices (ThinnestAI).

    Choosing one in the catalogue re-publishes a live agent in the same request, so what
    is configured is what a published agent holds: nothing here can be "waiting for the
    next publish".
    """
    # A published agent bills on the rate key its route was stamped with at publish; one not
    # yet published will be stamped from its voice's source, so that is the rung it would
    # bill on.
    ref = parse_hosted_voice_id(row.engine_voice_id)
    rate_key = (
        row.engine_rate_key
        if row.published
        else (source_rate_key(ref.source) if ref is not None else None)
    )
    chosen = AgentVoice(
        voice_id=str(row.engine_voice_id),
        provider=None,
        catalog=None,
        label=row.engine_voice_label,
        tier=client_voice_tier(engine_of_ref(row.engine_agent_ref), rate_key) if rate_key else None,
    )
    reading = _reading(chosen)
    return VoiceState(
        configured=chosen,
        live=chosen if row.published else None,
        republish_required=False,
        headline=(
            f"Callers hear {reading}."
            if row.published
            else f"This agent is not on the voice platform yet; publishing it will use {reading}."
        ),
        unnamed_note=_unnamed_note((chosen,)),
    )


def _voice_state(row: _AgentRow) -> VoiceState:
    if row.engine_voice_id and not row.tts_voice:
        return _engine_voice_state(row)
    configured = _agent_voice(row.tts_voice, row.tts_provider)
    live = _agent_voice(row.live_tts_voice, row.live_tts_provider)
    return VoiceState(
        configured=configured,
        live=live,
        # `published`, not `is_live`: a PAUSED agent still has an engine object holding
        # a voice, and a republish still changes it. Using `is_live` here would tell an
        # operator that un-pausing is enough, which it is not.
        republish_required=row.published and row.voice_diverged,
        headline=_voice_headline(row, configured, live),
        unnamed_note=_unnamed_note((configured, live)),
    )


# One sentence per stored verdict, composed here for the reason `_voice_headline` is:
# a screen that paraphrases "we could not read it back" as "not live" is how an operator
# is sent to re-publish a working agent, and paraphrasing it as "live" is how a client is
# told their disclosure line is being spoken when nobody checked.
_VERIFY_HEADLINE: dict[str, str] = {
    "applied": "The voice platform was read back and is running this script and voice.",
    "unreadable": (
        "The voice platform accepted this publish; it did not report back enough for us "
        "to confirm it is running it. Publish again to re-check."
    ),
    "unreachable": (
        "The voice platform accepted this publish and did not answer when we read it "
        "back, so we cannot confirm it is running it. Publish again to re-check."
    ),
    "unverified": (
        "This agent was published before we started reading the voice platform back, so "
        "what it is running has never been confirmed. Publish again to confirm it."
    ),
}


#: Every verdict a holder's route can carry, WORST FIRST. A proven missing truthful-answer
#: rule outranks any other mismatch (D-562); a proven mismatch outranks "not there"; and
#: every "we could not tell" outranks `applied`, so nothing unread is rounded up.
HOLDER_STATES_WORST_FIRST: Final = (
    TRUTHFUL_ANSWER_MISSING,
    "not_applied",
    "not_published",
    "unreachable",
    "unreadable",
    "unverified",
    "applied",
)

_HOLDERS_HEADLINE: Final[dict[str, str]] = {
    "applied": (
        "Everything answering or calling in this agent's voice was read back from the voice "
        "platform and is running what we sent."
    ),
    "unverified": (
        "Something answering or calling in this agent's voice has not been read back from the "
        "voice platform yet."
    ),
    "unreadable": (
        "Something answering or calling in this agent's voice could not be confirmed: the "
        "voice platform did not report back enough to check it."
    ),
    "unreachable": (
        "Something answering or calling in this agent's voice could not be confirmed: the "
        "voice platform did not answer when it was read back."
    ),
}
#: For the three proven mismatches.
_HOLDERS_MISMATCH = (
    "Something answering or calling in this agent's voice is not running what we sent. Publish "
    "the agent again to put it back."
)

#: Each holder's verdict and when it was read, from the routes of the engine agents that hold
#: this agent's work: its own (whose drift reading falls back to its publish read-back), its
#: live lines' and its running or paused campaigns'. `engine_agent_routes` carries no tenant
#: policy, so the tenant is named.
_HOLDER_ROUTES_FROM: Final = (
    "FROM engine_agent_routes r JOIN agents a ON a.id = r.agent_id "
    "WHERE r.agent_id = :aid AND r.tenant_id = :tid AND r.active AND a.deleted_at IS NULL "
    "AND (r.engine_agent_ref = a.engine_agent_ref "
    "OR EXISTS (SELECT 1 FROM inbound_lines l WHERE l.agent_id = a.id "
    "AND l.engine_agent_ref = r.engine_agent_ref AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL) "
    "OR EXISTS (SELECT 1 FROM campaigns g WHERE g.agent_id = a.id "
    "AND g.engine_agent_ref = r.engine_agent_ref AND g.archived_at IS NULL "
    "AND g.status = ANY(:holding)))"
)
_HOLDER_VERDICTS_SQL: Final = (
    "SELECT COALESCE(r.drift_state, CASE WHEN r.engine_agent_ref = a.engine_agent_ref "
    "THEN a.live_verify_state END, 'unverified'), "
    "CASE WHEN r.drift_state IS NOT NULL THEN r.drift_checked_at "
    "WHEN r.engine_agent_ref = a.engine_agent_ref THEN a.live_verified_at END "
    f"{_HOLDER_ROUTES_FROM}"
)
#: The same engine agents' refs, for the on-demand read-back of every one of them.
_HOLDER_REFS_SQL: Final = f"SELECT DISTINCT r.engine_agent_ref {_HOLDER_ROUTES_FROM} ORDER BY 1"


def worst_holder_state(states: list[str]) -> str | None:
    """The worst of `states` by `HOLDER_STATES_WORST_FIRST`; a value outside it counts as
    `unverified`, never as applied. None for no states."""
    if not states:
        return None
    ranks = [
        HOLDER_STATES_WORST_FIRST.index(s)
        if s in HOLDER_STATES_WORST_FIRST
        else HOLDER_STATES_WORST_FIRST.index("unverified")
        for s in states
    ]
    return HOLDER_STATES_WORST_FIRST[min(ranks)]


async def holders_verification(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> VerificationState | None:
    """The WORST verdict over the engine agents carrying this agent's work (D-1019), read in
    the caller's session; None when nothing carries it.

    Worst rather than a list because a screen asks one question — "is what callers reach
    confirmed?" — and one line running something we did not send makes the answer no. A
    holder never read back is `unverified`, never assumed applied. `verified_at` is the
    OLDEST reading when every holder is confirmed, so the time shown is the weakest one.
    """
    rows = (
        await session.execute(
            text(_HOLDER_VERDICTS_SQL),
            {"aid": agent_id, "tid": tenant_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
        )
    ).all()
    worst = worst_holder_state([str(row[0]) for row in rows])
    if worst is None:
        return None
    confirmed = worst == "applied"
    read_at = [row[1] for row in rows if row[1] is not None]
    return VerificationState(
        state=worst,
        # An `applied` reading always carries its time (the sweep's and the publish's).
        verified_at=min(read_at, default=None) if confirmed else None,
        confirmed=confirmed,
        headline=_HOLDERS_HEADLINE.get(worst, _HOLDERS_MISMATCH),
        publishable=engine_capabilities().hosts_agents(),
    )


def _verification_state(row: _AgentRow) -> VerificationState:
    # THE ENGINE'S OWN ANSWER, ASKED FIRST (D-281). `engine_capabilities()` is synchronous
    # and makes no network call — `VoiceEngine.capabilities` is an attribute precisely so a
    # screen deciding whether to render a control can read it — so this costs a dict lookup
    # and buys the console the one thing it could not previously know: that Publish will
    # refuse whatever this agent's own columns say.
    publishable = engine_capabilities().hosts_agents()
    if not publishable:
        return VerificationState(
            state=row.verify_state,
            verified_at=None,
            confirmed=False,
            # It OUTRANKS the two sentences below, and that is the point rather than an
            # ordering accident: "not on the platform yet" invites an operator to press
            # Publish, and on this engine pressing it can only ever fail. Told before the
            # attempt, in our own vocabulary and without naming the vendor (hard rule 2).
            headline=(
                "The voice platform for this account does not host agents built here, so "
                "this agent cannot be published to it."
            ),
            publishable=False,
        )
    if not row.published:
        return VerificationState(
            state=row.verify_state,
            verified_at=None,
            confirmed=False,
            headline="This agent is not on the voice platform yet; there is nothing to confirm.",
            publishable=True,
        )
    return VerificationState(
        state=row.verify_state,
        # Only ever set alongside `applied` (`publish_agent` passes NULL otherwise), and
        # re-derived here rather than trusted, so a hand-edited row cannot make an
        # unconfirmed agent render a confirmation time.
        verified_at=row.verified_at if row.verify_state == "applied" else None,
        confirmed=row.verify_state == "applied",
        headline=_VERIFY_HEADLINE.get(
            row.verify_state,
            "We hold no readable verdict about what the voice platform is running.",
        ),
        publishable=True,
    )


async def _state(session: AsyncSession, tenant_id: UUID, agent_id: UUID) -> PendingState:
    row = await _load(session, agent_id)
    cap = effective_call_cap(row.max_call_duration_s)
    return PendingState(
        agent_id=agent_id,
        agent_status=row.status,
        published=row.published,
        has_pending=row.has_pending,
        pending=_pending_changes(row),
        effective_call_cap_s=cap,
        call_cap_is_platform_default=row.max_call_duration_s is None,
        worst_case_call_cost_inr=worst_case_cost(cap, await worst_case_rate(session, tenant_id)),
        voice=_voice_state(row),
        engine_verification=_verification_state(row),
        holders_verification=await holders_verification(
            session, tenant_id=tenant_id, agent_id=agent_id
        ),
    )


async def pending_state_for(*, tenant_id: UUID, agent_id: UUID) -> PendingState:
    """What is staged, what it will cost, and what applies immediately.

    A pure READ — it is the view a client opens to find out why their edit has not
    taken effect, so per D-22 it must be reachable by someone who may only look.
    """
    async with tenant_session(tenant_id) as session:
        return await _state(session, tenant_id, agent_id)


#: One RUNNING arm of this agent's script test, found by the engine ref its route names.
#: Same joins and the same four columns as `service._VARIANT_CONFIG_SQL`, narrowed to one
#: arm — the arms' configuration has exactly one definition and this is a lookup into it,
#: not a second copy of it.
_ARM_BY_ENGINE_REF_SQL = (
    "SELECT v.id, v.label, v.disclosure_line, pv.body "
    "FROM prompt_experiment_variants v "
    "JOIN prompt_experiments e ON e.id = v.experiment_id "
    "JOIN prompt_versions pv ON pv.id = v.prompt_version_id "
    "WHERE e.agent_id = :aid AND e.status = 'running' AND v.engine_agent_ref = :ref"
)

#: The other holders a route can name besides the agent and its arms: an inbound line's own
#: engine agent (D-997) and the agent's developer-workspace test copy (D-859), which may hold
#: "Just the business" (D-1000).
_LINE_BY_ENGINE_REF_SQL = (
    "SELECT id, archived_at IS NOT NULL FROM inbound_lines "
    "WHERE agent_id = :aid AND engine_agent_ref = :ref"
)
_COPY_BY_ENGINE_REF_SQL = (
    "SELECT business_only FROM agent_test_copies WHERE agent_id = :aid AND engine_agent_ref = :ref"
)
#: A campaign's own engine agent (D-1003), found through its route, and whether the campaign
#: has given it back: archived, ended, or holding another one now. A retired engine agent
#: stays routed until its deletion runs, and is not compared against anything meanwhile.
_CAMPAIGN_BY_ENGINE_REF_SQL = (
    "SELECT r.campaign_id, g.id IS NULL OR g.archived_at IS NOT NULL "
    "OR g.engine_agent_ref IS DISTINCT FROM r.engine_agent_ref "
    "FROM engine_agent_routes r LEFT JOIN campaigns g ON g.id = r.campaign_id "
    "WHERE r.agent_id = :aid AND r.engine_agent_ref = :ref AND r.campaign_id IS NOT NULL"
)


async def engine_drift_for(
    *, tenant_id: UUID, agent_id: UUID, engine_agent_ref: str | None = None
) -> EngineDrift:
    """Ask the ENGINE, right now, what it is running — and compare it with our row.

    WHICH VENDOR OBJECT (D-380). An agent owns one row in `engine_agent_routes` for
    itself and one more for each arm of a RUNNING script test
    (`service.publish_variant`). The scheduled sweep claims ROUTES and passed only the
    agent id, so it read the agent's own object back once per route and stamped that
    verdict onto the ARM's row — a verdict about a different vendor object. The arms are
    the traffic actually under test: each has its own script and its own AI-disclosure
    sentence, each answers real callers, and neither was ever read back after the publish
    that created it. Somebody editing an arm in the vendor's console — or a vendor
    prompt-length ceiling truncating `TRUTHFUL_ANSWER_DIRECTIVE` off the end of it — was
    invisible to every instrument this repository has, indefinitely. Hard rule 5 requires
    that directive verified "on every publish and every drift sweep"; for arms only the
    first half was true.

    So `engine_agent_ref` names the object to compare, and when it belongs to a running
    arm the comparison is against THAT ARM's config, built by `service._variant_config` —
    the same builder the publish uses, for the reason that function already gives. Omitted
    (the on-demand endpoint, which is about the agent) or naming the agent's own ref, the
    behaviour is exactly what it was.

    An inbound line's engine agent (D-997) and the agent's test copy (D-859) are vendor
    objects of their own too, read back by THEIR ref against the config their publish sends:
    the line's (`service.line_config`), and for a copy the agent's, or "Just the business"
    (`business_only.business_row`) when it was last published as that. Compared against the
    agent instead, the sweep read the agent's object once per route and stamped that verdict
    on the holder's row, so a line that lost the truthful-answer directive was never seen.
    A ref matching none of these is compared against the agent, unchanged.

    THE CASE `live_verify_state` STRUCTURALLY CANNOT COVER. That column records what a
    read-back found AT THE LAST PUBLISH. Two divergences appear afterwards and neither
    involves any code of ours running:

    * somebody edits the agent in the VENDOR'S OWN DASHBOARD. Our row is untouched, so
      every table we own agrees with itself and is wrong.
    * a publish failed on OUR side after the vendor committed — a connection reset on the
      response, a soft-delete landing between the write and the UPDATE. Our transaction
      rolled back to the previous script; the engine kept the new one. The divergence
      points the OTHER WAY, and re-reading our own tables can never find it.

    So this is a read of THEIRS, and it is a separate explicit endpoint rather than part
    of the pending banner because it costs a vendor round trip: a banner that silently
    dialled the vendor on every page load would be a rate-limit incident wearing a
    reassurance.

    A READ, not a repair. It reports; it writes nothing and it does not re-publish. What
    to do about a drift is a decision with a blast radius (re-publishing overwrites
    whatever the vendor's dashboard was used to change, which may have been the correct
    emergency edit), and this function exists so a human can make it with evidence.

    Reuses `service._to_config` so the comparison is against the EXACT config a publish
    would send. Rebuilding a config here would compare the engine against a second
    rendering of our intent, and the two would drift on the field nobody looks at — which
    is the defect `_variant_config` is built on `_to_config` to avoid.
    """
    from apps.api.agents.handoff import spec_for
    from apps.api.agents.service import _load_agent, _to_config, _variant_config

    engine = get_engine()
    # Both branches resolve INSIDE the session and the vendor round trip happens outside
    # it — returning `await _drift_of(...)` from in here would pin a pooled connection for
    # the length of a third party's response, which is the cost this function has always
    # declined to pay.
    async with tenant_session(tenant_id) as session:
        row = await _load_agent(session, tenant_id, agent_id)
        if row["status"] == "archived":
            # Archiving leaves the vendor agent standing with nothing bound to it
            # (`lifecycle.archive_agent`); we no longer operate it, so it is not compared,
            # and the sweep does not put back the actions and settings archiving retired.
            return _not_published(
                agent_id, engine.name, "This agent is deleted, so it is not compared."
            )
        # WHO A PUBLISH RIGHT NOW WOULD SEND (D-533), resolved through the ONE resolver
        # the publish itself uses. Not optional and not a shortcut: the destination is a
        # function of the clock, so a sweep that rebuilt it any other way — or skipped it —
        # would score every agent published in the morning as drifted by nightfall, for the
        # entirely correct reason that the roster has gone off duty. Same rule at both ends
        # or this is a false-alarm generator, which is `_to_config`'s own argument about
        # rebuilding a config here.
        handoff, _duty = await spec_for(session, dict(row))
        ref = row["engine_agent_ref"]
        arm = None
        if engine_agent_ref is not None and engine_agent_ref != ref:
            arm = (
                await session.execute(
                    text(_ARM_BY_ENGINE_REF_SQL), {"aid": agent_id, "ref": engine_agent_ref}
                )
            ).first()
        holder = (
            await _holder_config(
                session, tenant_id=tenant_id, agent=row, ref=engine_agent_ref, handoff=handoff
            )
            if arm is None and engine_agent_ref is not None and engine_agent_ref != ref
            else None
        )
        if holder == "archived":
            return _not_published(
                agent_id, engine.name, "This line or campaign is archived, so it is not compared."
            )
        if isinstance(holder, AgentConfig) and engine_agent_ref is not None:
            target, config = engine_agent_ref, holder
        elif arm is not None and engine_agent_ref is not None:
            # The arm IS a published vendor object in its own right, so `not_published`
            # cannot apply to it and the agent's own ref is irrelevant to this comparison.
            target, config = (
                engine_agent_ref,
                _variant_config(
                    tenant_id,
                    row,
                    UUID(str(arm[0])),
                    str(arm[1]),
                    str(arm[3]),
                    str(arm[2]),
                    engine=engine,
                    handoff=handoff,
                ),
            )
        else:
            # `not_published` COVERS THE EXTERNALLY-DEPLOYED ENGINE TOO, and it does so
            # truthfully rather than by luck (D-281): `publish_agent` refuses on such an
            # engine, so no agent can hold an `engine_agent_ref` on it, so this branch is
            # the one every agent takes. It needs no new state and no migration — "this
            # agent is not on the voice platform" is exactly what is true — and the
            # sentence below is already the right one to show. What it must NOT do is fall
            # through to `verify_publish`, which would ask an engine that has no prompt to
            # read back; that guard is in `verify_publish` itself, so a future caller
            # cannot lose it.
            if not isinstance(ref, str) or not ref:
                return _not_published(
                    agent_id,
                    engine.name,
                    "This agent is not on the voice platform, so there is nothing to compare.",
                )
            target, config = ref, _to_config(tenant_id, row, engine=engine, handoff=handoff)

    return await _drift_of(engine, agent_id, target, config)


async def _holder_config(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent: AgentRow,
    ref: str,
    handoff: HandoffSpec | None,
) -> AgentConfig | Literal["archived"] | None:
    """The config the line, campaign or test copy holding `ref` was published with,
    `"archived"` for an archived line or campaign (its engine agent is being retired), or None
    when `ref` is none of them."""
    from apps.api.agents.business_only import business_row
    from apps.api.agents.service import _to_config, campaign_config, line_config

    agent_id = UUID(str(agent["id"]))
    params = {"aid": agent_id, "ref": ref}
    line = (await session.execute(text(_LINE_BY_ENGINE_REF_SQL), params)).first()
    if line is not None:
        if line[1]:
            return "archived"
        return await line_config(session, tenant_id=tenant_id, line_id=line[0], agent=agent)
    campaign = (await session.execute(text(_CAMPAIGN_BY_ENGINE_REF_SQL), params)).first()
    if campaign is not None:
        if campaign[1]:
            return "archived"
        return await campaign_config(
            session, tenant_id=tenant_id, campaign_id=campaign[0], agent=agent
        )
    copy = (await session.execute(text(_COPY_BY_ENGINE_REF_SQL), params)).first()
    if copy is None:
        return None
    held = await business_row(session, tenant_id=tenant_id, agent=agent) if copy[0] else agent
    return _to_config(tenant_id, held, engine=get_engine(), handoff=handoff)


@dataclass(frozen=True, slots=True)
class HoldersDrift:
    """The on-demand read-back of every engine agent carrying one agent (D-1019)."""

    #: The worst holder's verdict, with each property the worst over every holder read.
    worst: EngineDrift
    #: Every holder read, the agent's own included while it has one.
    refs: tuple[str, ...]


def _worst_property(values: list[bool | None]) -> bool | None:
    """False when any holder differs, None when any could not be read, else True."""
    if any(value is False for value in values):
        return False
    if any(value is None for value in values):
        return None
    return True


def _worst_drift(drifts: list[EngineDrift]) -> EngineDrift:
    def rank(drift: EngineDrift) -> int:
        state = str(drift.state)
        if state not in HOLDER_STATES_WORST_FIRST:
            state = "unverified"
        return HOLDER_STATES_WORST_FIRST.index(state)

    worst = min(drifts, key=rank)
    if len(drifts) == 1:
        return worst
    return replace(
        worst,
        prompt_applied=_worst_property([d.prompt_applied for d in drifts]),
        disclosure_applied=_worst_property([d.disclosure_applied for d in drifts]),
        prompt_disclosure_applied=_worst_property([d.prompt_disclosure_applied for d in drifts]),
        truthful_answer_applied=_worst_property([d.truthful_answer_applied for d in drifts]),
        confidentiality_applied=_worst_property([d.confidentiality_applied for d in drifts]),
        voice_applied=_worst_property([d.voice_applied for d in drifts]),
        handoff_applied=_worst_property([d.handoff_applied for d in drifts]),
    )


async def engine_drift_of_holders(*, tenant_id: UUID, agent_id: UUID) -> HoldersDrift:
    """Read back, right now, every engine agent carrying this agent: its own while it has
    one, its live lines' and its running or paused campaigns' (the holders
    `holders_verification` scores).

    Each is compared against the config its own publish sends (`engine_drift_for` with its
    ref). Reading only the agent's own ref answered "not on the voice platform" for every
    agent that holds none (D-1019) while its lines and campaigns took calls. With no holder,
    the agent's own answer stands.
    """
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(_HOLDER_REFS_SQL),
                {"aid": agent_id, "tid": tenant_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
            )
        ).all()
    refs = tuple(str(row[0]) for row in rows)
    if not refs:
        return HoldersDrift(
            worst=await engine_drift_for(tenant_id=tenant_id, agent_id=agent_id), refs=()
        )
    drifts = []
    for ref in refs:
        # Each where it is held: a line not moved yet is still on the old engine (D-1097).
        with acting_for(ref):
            drifts.append(
                await engine_drift_for(tenant_id=tenant_id, agent_id=agent_id, engine_agent_ref=ref)
            )
    return HoldersDrift(worst=_worst_drift(drifts), refs=refs)


def _not_published(agent_id: UUID, engine: str, detail: str) -> EngineDrift:
    return EngineDrift(
        agent_id=str(agent_id),
        engine=engine,
        engine_agent_ref=None,
        checked=False,
        state="not_published",
        prompt_applied=None,
        disclosure_applied=None,
        prompt_disclosure_applied=None,
        truthful_answer_applied=None,
        confidentiality_applied=None,
        voice_applied=None,
        handoff_applied=None,
        detail=detail,
    )


async def _drift_of(
    engine: VoiceEngine, agent_id: UUID, ref: str, config: AgentConfig
) -> EngineDrift:
    """Read ONE vendor object back and render the comparison.

    Split out of `engine_drift_for` when the arm case arrived (D-380) rather than copied
    into it: the two differ only in which config is compared against which ref, and a
    second rendering would be a second place for the `not_applied` sentence and the
    hard-rule-6 log line to be got wrong. An agent in our developer workspace is compared
    against our model like any other while it is on (D-834).
    """
    verdict = await verify_publish(engine, ref, config)
    log.info(
        "agent_engine_drift_checked",
        extra={
            "agent_id": str(agent_id),
            "engine": engine.name,
            # A vendor-issued opaque id, which is what `_reclaim_orphan` already logs for
            # the same reason: it names WHICH object was scored without naming a tenant's
            # script (hard rule 6).
            "engine_agent_ref": ref,
            "verify_state": verdict.state,
        },
    )
    return EngineDrift(
        agent_id=str(agent_id),
        engine=engine.name,
        engine_agent_ref=ref,
        checked=True,
        state=verdict.state,
        prompt_applied=verdict.prompt_applied,
        disclosure_applied=verdict.disclosure_applied,
        prompt_disclosure_applied=verdict.prompt_disclosure_applied,
        truthful_answer_applied=verdict.truthful_answer_applied,
        confidentiality_applied=verdict.confidentiality_applied,
        voice_applied=verdict.voice_applied,
        handoff_applied=verdict.handoff_applied,
        detail=_drift_detail(verdict),
        own_voice_key_applied=verdict.own_voice_key_applied,
        own_voice_key_expected=config.engine_own_voice_key,
        own_model_expected=config.engine_own_model,
    )


def _drift_detail(verdict: PublishVerification) -> str:
    """The operator's sentence for one drift verdict.

    `verify_publish`'s wording assumes a write just happened; here nothing did, so the
    `not_applied` sentence is respelled. It ENUMERATES `judge`'s `checked` tuple and must keep
    doing so: a verdict that names the wrong cause sends whoever opens the screen looking at
    the wrong property (the handover destination once read back as "a different script").

    The confidentiality rule alone gets its own sentence because it has one cause that is
    not drift at all: every agent published before D-674 holds a prompt composed without it,
    and the fix is a republish, not an investigation of the vendor console.
    """
    if verdict.state != "not_applied":
        return verdict.detail
    others = (
        verdict.disclosure_applied,
        verdict.truthful_answer_applied,
        verdict.prompt_applied,
        verdict.voice_applied,
        verdict.handoff_applied,
        # The voice key and language model settings, which `judge` folds into one verdict.
        verdict.own_voice_key_applied,
    )
    if verdict.confidentiality_applied is False and False not in others:
        return (
            "The voice platform is running a prompt without the platform's confidentiality "
            "rule — this agent was last published before that rule existed (D-674). "
            "Publish it again to apply it."
        )
    return (
        "The voice platform is running a different script, opening line, memory notice, "
        "truthful-answer rule, confidentiality rule, voice, voice key or language model "
        "setting, or handover destination from the one this agent last published."
    )


async def apply_to_live(
    *, tenant_id: UUID, agent_id: UUID, expected_version: int | None = None
) -> ApplyResult:
    """ "Apply to live calls": move the applied pointer to the draft and publish.

    Three properties, each of which is a test:

    - **CAS, not last-write-wins** (BACKEND-PATTERNS §5). `expected_version` is the
      draft version the operator actually looked at. Applying "whatever is staged now"
      is how a colleague's half-finished script goes live under someone else's click.
      Passing None opts out deliberately — for a caller with no screen to be stale.
    - **Idempotent.** Nothing pending is `applied=False`, not an error: a
      double-clicked button, a retried request and a second operator on the same
      screen are all the same intent, already satisfied.
    - **The engine push is inside the transaction**, after the pointer write, so a
      vendor failure rolls the pointer back with it and our row never claims a script
      the engine does not hold (the `kb.publish_source` ordering argument).
    """
    async with tenant_session(tenant_id) as session:
        row = await _load(session, agent_id)
        if expected_version is not None and row.draft_version != expected_version:
            raise ProblemError.conflict(
                "stale_pending_change",
                "The staged script changed after this page was loaded.",
                remediation="Reload the agent and review the current draft before applying.",
            )
        if not row.has_pending:
            return ApplyResult(
                agent_id=agent_id,
                applied=False,
                # Not `or 0`: a pending-free agent whose draft pointer is NULL has no
                # script at all, and 0 is the honest "no version" for this field.
                live_version=row.live_version or 0,
                engine_synced=False,
            )

        # Pinned to the version checked above, not to whatever the draft pointer holds when
        # this runs: a draft saved between the read and this write is refused, never applied.
        result = await session.execute(
            text(
                "UPDATE agents SET live_prompt_id = system_prompt_id, updated_at = now() "
                "WHERE id = :aid AND deleted_at IS NULL "
                "AND system_prompt_id IS DISTINCT FROM live_prompt_id "
                "AND system_prompt_id = (SELECT pv.id FROM prompt_versions pv "
                "WHERE pv.agent_id = :aid AND pv.version = :version)"
            ),
            {"aid": agent_id, "version": row.draft_version},
        )
        if rowcount_of(result) == 0:
            # Someone applied or undid between the read and the write.
            raise ProblemError.conflict(
                "stale_pending_change",
                "The script changed while you were applying it.",
                remediation="Reload the agent and review the current draft before applying.",
            )
        if row.is_live:
            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
        elif row.status == "paused" and row.published:
            # Ready, not taking calls (D-838): no caller hears it, but its Try it chat runs
            # what the engine holds, so the engine gets the script that was just applied.
            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)

    assert row.draft_version is not None  # has_pending implies it
    log.info(
        "agent_changes_applied",
        extra={
            "agent_id": str(agent_id),
            "version": row.draft_version,
            "from_version": row.live_version,
            "engine_synced": row.is_live,
        },
    )
    return ApplyResult(
        agent_id=agent_id,
        applied=True,
        live_version=row.draft_version,
        engine_synced=row.is_live,
    )


async def undo_staged(*, tenant_id: UUID, agent_id: UUID) -> UndoResult:
    """Discard the staged edits: the draft pointer returns to the applied version.

    A POINTER moves; no row is written and no row is deleted. `prompt_versions` stays
    the immutable history `agents/prompts.py` promises — the discarded version remains
    readable in the version list, and the next write is still max+1, so a number is
    never reused.

    This is not the "no pointer-rewind" rule being bent. That rule protects what the
    agent is RUNNING: `live_prompt_id` only ever moves forward, and Undo does not
    touch it. The draft pointer is mutable by definition — being able to move it back
    is what the word Undo means.

    Never reaches the engine: by construction the engine is already running the
    applied version, which is what Undo returns the draft to.
    """
    async with tenant_session(tenant_id) as session:
        row = await _load(session, agent_id)
        if not row.has_pending:
            return UndoResult(
                agent_id=agent_id,
                undone=False,
                discarded_version=None,
                live_version=row.live_version,
            )
        # Pinned to the draft read above, for `apply_to_live`'s reason: a draft saved after
        # that read is not discarded by an Undo whose person never saw it.
        result = await session.execute(
            text(
                "UPDATE agents SET system_prompt_id = live_prompt_id, updated_at = now() "
                "WHERE id = :aid AND deleted_at IS NULL "
                "AND system_prompt_id IS DISTINCT FROM live_prompt_id "
                "AND system_prompt_id = (SELECT pv.id FROM prompt_versions pv "
                "WHERE pv.agent_id = :aid AND pv.version = :version)"
            ),
            {"aid": agent_id, "version": row.draft_version},
        )
        if rowcount_of(result) == 0:
            raise ProblemError.conflict(
                "stale_pending_change",
                "The script changed while you were applying it.",
                remediation="Reload the agent and review the current draft before undoing.",
            )
    log.info(
        "agent_changes_undone",
        extra={
            "agent_id": str(agent_id),
            "discarded_version": row.draft_version,
            "version": row.live_version,
        },
    )
    return UndoResult(
        agent_id=agent_id,
        undone=True,
        discarded_version=row.draft_version,
        live_version=row.live_version,
    )


#: The applied script's body for `agents a`: the version `publish_agent` sends, whose
#: opening line follows the notices.
_APPLIED_BODY_SQL: Final = (
    "(SELECT pv.body FROM prompt_versions pv "
    "WHERE pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id))"
)

#: What each switch adds to the first words, for the refusal that names it (D-846).
_NOTICE_ADDED: Final[dict[str, str]] = {
    "ai_disclosure_enabled": (
        "Saying that it is an AI assistant adds a sentence your agent says at the start of "
        "every call, with its opening line."
    ),
    "recording_notice_enabled": (
        "Saying that the call is recorded adds a sentence your agent says at the start of "
        "every call, right after its opening line."
    ),
}


def _refuse_notices_without_room(
    engine: VoiceEngine,
    *,
    agent_id: UUID,
    direction: str,
    posture: DisclosurePosture,
    body: str | None,
    language: str,
    turned_on: tuple[str, ...],
) -> None:
    """Refuse switching on a notice the first words have no room for, before anything is
    written, naming the switch. Switching a notice OFF is never refused here: it only
    makes room."""
    if not turned_on:
        return
    cause = (
        _NOTICE_ADDED[turned_on[0]]
        if len(turned_on) == 1
        else "These notices add sentences your agent says at the start of every call, "
        "with its opening line."
    )
    refuse_notice_without_room(
        engine,
        agent_id=str(agent_id),
        direction=direction,
        posture=posture,
        opening=opening_line_of(body),
        language=language,
        cause=cause,
        said=said_notices_of(body),
    )


#: The refusal to switch the AI notice on over an opening line that already says who is
#: calling; its repair is `script_routes.request_opening_after_introduction`.
OPENING_INTRODUCES_CODE: Final = "opening_introduces_agent"


def _refuse_introduction_twice(
    *, ai_line: str, language: str, body: str | None, names: tuple[str, str]
) -> None:
    """Refuse switching on an AI notice that introduces the agent (D-865) while the opening
    line also says the agent's or the business's name: the caller would hear who is calling
    twice. An opening written while the notice was off had to say it (`spoken_guard.
    unintroduced_opening_problem`). A greeting alone is not refused: the composer drops a
    greeting at the start of an opening said after the introduction (`join_first_words`)."""
    if not introduces_itself(ai_notice=ai_line, language=language):
        return
    opening = without_greeting(opening_line_of(body))
    # An opening that says it is an AI in its woven words is the introduction itself: nothing
    # is said before it (`join_first_words`, D-971).
    if not opening or said_notices_of(body).says_ai_in(opening):
        return
    taught = tuple(said_as_taught(name, body=body, business="") for name in names)
    if introduced_opening_problem("opening_line", opening, names=(*names, *taught)) is None:
        return
    raise ProblemError(
        kind="conflict",
        code=OPENING_INTRODUCES_CODE,
        title="The opening line already says who is calling",
        detail=(
            "With this on, your agent says who it is before the opening line, so callers "
            "would hear it twice."
        ),
        remediation="Rewrite the opening line without the names, then switch this on again.",
        status=409,
    )


class NoticeNeedsRoomOnAgent(ProblemExtension):
    """Switching a notice on for the account was refused: these first words have no room for
    it. Names the agent, and the Inbound line or campaign when the words are its own script's,
    so the screen can open the one thing to fix. `agent_id` is the line's or campaign's voice
    then."""

    code: ClassVar[str] = NOTICE_NEEDS_ROOM
    status: ClassVar[int] = 422

    agent_id: UUID
    agent_name: str
    line_id: UUID | None = None
    line_name: str | None = None
    campaign_id: UUID | None = None
    campaign_name: str | None = None
    #: Which of the campaign's openings: its script's own ("a") or the one tested beside it.
    campaign_opening: Literal["a", "b"] | None = None


class OpeningIntroducesOnAgent(ProblemExtension):
    """Switching the AI notice on for the account was refused: this agent's opening line
    already says who is calling, so callers would hear it twice."""

    code: ClassVar[str] = OPENING_INTRODUCES_CODE
    status: ClassVar[int] = 409

    agent_id: UUID
    agent_name: str


#: `responses=` for the route that switches the account's notices.
ACCOUNT_NOTICE_RESPONSES: Final = problem_responses(
    NoticeNeedsRoomOnAgent, OpeningIntroducesOnAgent
)

#: Every agent of the account not archived or deleted, a draft included: its opening is spoken
#: once it is put live. The two sentences on file and what the first words are measured from.
_ACCOUNT_AGENTS_SQL: Final = (
    "SELECT a.id, a.name, a.status, a.ai_disclosure_line, a.recording_notice_line, "
    "a.caller_memory_notice_line, a.caller_memory_enabled, a.direction, "
    f"{_APPLIED_BODY_SQL}, a.language_primary, "
    f"(SELECT o.name FROM organizations o WHERE o.id = a.tenant_id), {AGENT_REF_COLUMN} "
    "FROM agents a WHERE a.deleted_at IS NULL AND a.archived_at IS NULL "
    "AND a.status <> 'archived' ORDER BY a.created_at, a.id"
)


def _refuse_for_agent(row: Any, *, ai: bool, recording: bool, turned_on: tuple[str, ...]) -> None:
    """The per-agent refusals of switching a notice on, re-raised naming the agent."""
    agent_id = UUID(str(row[0]))
    name = str(row[1] or "")
    posture = DisclosurePosture(
        ai_disclosure_line=str(row[3]),
        ai_disclosure_enabled=ai,
        recording_notice_line=str(row[4]),
        recording_notice_enabled=recording,
        caller_memory_notice_line=str(row[5]),
        caller_memory_enabled=bool(row[6]),
    )
    try:
        _refuse_notices_without_room(
            engine_named(engine_of_ref(row[11])),
            agent_id=agent_id,
            direction=str(row[7]),
            posture=posture,
            body=row[8],
            language=str(row[9]),
            turned_on=turned_on,
        )
        if "ai_disclosure_enabled" in turned_on:
            _refuse_introduction_twice(
                ai_line=posture.ai_disclosure_line,
                language=str(row[9]),
                body=row[8],
                names=(name, str(row[10] or "")),
            )
    except ProblemError as refused:
        extension: ProblemExtension
        if refused.code == NOTICE_NEEDS_ROOM:
            extension = NoticeNeedsRoomOnAgent(agent_id=agent_id, agent_name=name)
        elif refused.code == OPENING_INTRODUCES_CODE:
            extension = OpeningIntroducesOnAgent(agent_id=agent_id, agent_name=name)
        else:
            raise
        who = name or "One of your agents"
        remediation = (
            f"Open {name or 'that agent'}'s script and change its opening line, then "
            "switch this on again."
        )
        # Each refusal's kind written out, both 4xx: a kind read off the caught error is one
        # `scripts/check_alarm_wiring.py` cannot resolve, so it would count it as an alarm.
        if isinstance(extension, OpeningIntroducesOnAgent):
            raise ProblemError(
                kind="conflict",
                code=refused.code,
                title=refused.title,
                detail=f"{who}: {refused.detail}",
                remediation=remediation,
                status=refused.status,
                extensions=extension,
            ) from refused
        raise ProblemError(
            kind="business_rule",
            code=refused.code,
            title=refused.title,
            detail=f"{who}: {refused.detail}",
            remediation=remediation,
            status=refused.status,
            extensions=extension,
        ) from refused


#: The Inbound lines and campaigns that will still speak their own openings: a line not
#: archived, a campaign not archived and not ended. Each with its voice agent and its name.
_ACCOUNT_HOLDERS_FOR_ROOM_SQL: Final = (
    "SELECT 'line' AS kind, l.id, l.name, l.agent_id, NULL AS opening_b FROM inbound_lines l "
    "JOIN agents a ON a.id = l.agent_id WHERE l.archived_at IS NULL AND l.script IS NOT NULL "
    "AND a.deleted_at IS NULL AND a.archived_at IS NULL "
    "UNION ALL SELECT 'campaign', c.id, c.name, c.agent_id, c.opening_b FROM campaigns c "
    "JOIN agents a ON a.id = c.agent_id WHERE c.archived_at IS NULL "
    "AND c.status NOT IN ('completed', 'cancelled') "
    "AND a.deleted_at IS NULL AND a.archived_at IS NULL ORDER BY 1, 2"
)


def _room_refusal(
    over: FirstWordsOver, *, where: str, cause: str, extension: NoticeNeedsRoomOnAgent
) -> ProblemError:
    """`refuse_notice_without_room`'s refusal, for first words measured from a whole config."""
    return ProblemError(
        kind="business_rule",
        code=NOTICE_NEEDS_ROOM,
        title="Shorten the opening line to switch this on",
        detail=(
            f"{where}: {cause} With it, what is said first"
            f"{' on the calls it places' if over.placed else ''} would be {over.length:,} "
            f"characters, and at most {over.cap:,} can be spoken there. Nothing was changed."
        ),
        remediation=(
            f"Shorten the opening line of {where} by at least {over.length - over.cap:,} "
            "characters, then switch this on again."
        ),
        extensions=extension,
    )


async def _refuse_where_first_words_have_no_room(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agents: Sequence[Any],
    ai: bool,
    recording: bool,
    turned_on: tuple[str, ...],
) -> None:
    """Refuse switching a notice on when any first words that are not an agent's answering
    greeting would be over the engine's ceiling with it: a "both" agent's placed-call opening,
    each Inbound line's openings, each campaign's script opening and its tested opening B.
    Each is measured from the config its own publish or dial composes, with the switches as
    they would be, and the refusal names the agent, line or campaign that has no room."""
    from apps.api.agents.service import (
        _load_agent,
        _to_config,
        campaign_agent_row,
        campaign_config,
        campaign_first_words,
        line_config,
    )

    cause = (
        _NOTICE_ADDED[turned_on[0]]
        if len(turned_on) == 1
        else "These notices add sentences your agent says at the start of every call, "
        "with its opening line."
    )
    switched = {"ai_disclosure_enabled": ai, "recording_notice_enabled": recording}
    voices: dict[UUID, AgentRow] = {}

    async def voice(agent_id: UUID) -> AgentRow:
        if agent_id not in voices:
            row = await _load_agent(session, tenant_id, agent_id)
            voices[agent_id] = cast(AgentRow, {**row, **switched})
        return voices[agent_id]

    for row in agents:
        if row[8] is None or str(row[7]) != "both":
            continue
        agent_id, name = UUID(str(row[0])), str(row[1] or "")
        with await acting_where_it_works(session, agent_id=agent_id):
            engine = get_engine()
            over = first_words_over_limit(
                engine, _to_config(tenant_id, await voice(agent_id), engine=engine)
            )
        if over is not None and over.placed:
            raise _room_refusal(
                over,
                where=name or "One of your agents",
                cause=cause,
                extension=NoticeNeedsRoomOnAgent(agent_id=agent_id, agent_name=name),
            )
    for kind, holder_id, holder_name, agent_id, opening_b in (
        await session.execute(text(_ACCOUNT_HOLDERS_FOR_ROOM_SQL))
    ).all():
        with await acting_where_it_works(
            session,
            line_id=holder_id if kind == "line" else None,
            campaign_id=holder_id if kind == "campaign" else None,
        ):
            engine = get_engine()
            dial_cap = hosted_agent_limits(engine).call_opening_chars
            agent = await voice(UUID(str(agent_id)))
            name = str(holder_name or "")
            try:
                cfg = (
                    await line_config(session, tenant_id=tenant_id, line_id=holder_id, agent=agent)
                    if kind == "line"
                    else await campaign_config(
                        session, tenant_id=tenant_id, campaign_id=holder_id, agent=agent
                    )
                )
            except ProblemError:
                # Nothing to speak yet (a campaign in the voice of an agent with no script): its
                # own publish refuses it until there is, so it has no first words to measure.
                cfg = None
            if kind == "line":
                if cfg is None:
                    continue
                extension = NoticeNeedsRoomOnAgent(
                    agent_id=agent_id,
                    agent_name=str(agent["name"]),
                    line_id=holder_id,
                    line_name=name,
                )
                # A line answers in its voice's direction and may place call-backs with its own
                # placed-call opening (D-1019 D2), measured as a "both" agent's.
                placed = first_words_over_limit(
                    engine, cfg.model_copy(update={"direction": "both"})
                )
                over = first_words_over_limit(engine, cfg) or (
                    placed if placed is not None and placed.placed else None
                )
                if over is not None:
                    raise _room_refusal(
                        over, where=name or "One of your lines", cause=cause, extension=extension
                    )
                continue
            over = first_words_over_limit(engine, cfg) if cfg is not None else None
            if over is not None:
                raise _room_refusal(
                    over,
                    where=name or "One of your campaigns",
                    cause=cause,
                    extension=NoticeNeedsRoomOnAgent(
                        agent_id=agent_id,
                        agent_name=str(agent["name"]),
                        campaign_id=holder_id,
                        campaign_name=name,
                        campaign_opening="a",
                    ),
                )
            if not (opening_b and str(opening_b).strip()) or dial_cap is None:
                continue
            speaker = await campaign_agent_row(
                session, tenant_id=tenant_id, campaign_id=holder_id, agent=agent
            )
            length = len(
                campaign_first_words(
                    speaker, str(opening_b), call_is_recorded=engine.capabilities.records_audio
                )
            )
            if length > dial_cap:
                raise _room_refusal(
                    FirstWordsOver(length=length, cap=dial_cap, placed=True),
                    where=f"{name or 'One of your campaigns'} (its second opening)",
                    cause=cause,
                    extension=NoticeNeedsRoomOnAgent(
                        agent_id=agent_id,
                        agent_name=str(agent["name"]),
                        campaign_id=holder_id,
                        campaign_name=name,
                        campaign_opening="b",
                    ),
                )


async def queue_notices_reach_calls(
    session: AsyncSession, *, tenant_id: UUID, reason: str, requested_by: UUID | None = None
) -> UUID:
    """After the account's switches moved, in the same transaction: queue every opening's
    rewrite (each agent's, D-971, and each Inbound line's and campaign's own script) and the
    tenant live apply that republishes every live agent and its holders (D-720). Returns the
    live-apply run."""
    agents = (await session.execute(text(_ACCOUNT_AGENTS_SQL))).all()
    for row in agents:
        await queue_opening_notices(session, tenant_id=tenant_id, agent_id=UUID(str(row[0])))
    await queue_account_holder_notices(session, tenant_id=tenant_id)
    return await queue_live_apply(
        session, scope="tenant", tenant_id=tenant_id, reason=reason, requested_by=requested_by
    )


async def set_account_notices(
    *,
    tenant_id: UUID,
    ai_disclosure_enabled: bool | None,
    recording_notice_enabled: bool | None,
    requested_by: UUID | None = None,
) -> DisclosureResult:
    """Switch the account's AI notice or recording notice on or off (D-1021, over D-163's
    per-agent switches).

    ONE SWITCH EACH FOR EVERY CALL OF THE CLIENT. Founder, 19 Nov 2026: inbound and outbound,
    every agent, every Inbound line and every campaign follow the account's two switches; what
    is SPOKEN still follows the call's direction, because each opening says the notice in its
    own words. Two switches, not one: "this is an AI" (TRAI/UCC) and "this call is recorded"
    (DPDP notice-and-consent) are separate obligations under separate regimes (D-163).

    WHAT NO ARGUMENT HERE CAN REACH. Asked outright, the agent answers truthfully, on every
    call, always: `calevate_shared.engine.TRUTHFUL_ANSWER_DIRECTIVE`, appended to every prompt
    and verified on every publish read-back (hard rule 5).

    SWITCHING ON IS REFUSED, NAMING THE AGENT, LINE OR CAMPAIGN, when any first words would
    then be over the engine's greeting ceiling or say who is calling twice: an account switch
    that one line could not honour would publish that line with an error and leave it
    saying what it said before. Switching OFF is never refused.

    THE CHANGE REACHES THE PHONE LINES THROUGH THE ONE SEAM FOR A CLIENT SETTING
    (`live_apply.queue_live_apply`, D-720), queued in this transaction: every live agent of
    the account is republished from our rows, and each publish carries its lines, campaigns
    and experiment arms with it. Every opening is queued to be rewritten to say, or stop
    saying, the notices — each agent's (`queue_opening_notices`, D-971) and each Inbound line's
    and campaign's own script (`queue_account_holder_notices`); until it is, the stored sentence
    is said beside it, so switching on is never a call without the notice. Every call we
    place carries first words composed from our rows with the account's switch
    (`service.dispatch_call`), so a placed call says a notice that is on, and stops saying one
    that is off, while its republish is still queued. An answered call speaks the greeting
    the engine holds until that republish lands.

    `None` leaves a switch alone. IDEMPOTENT: re-asserting the state changes nothing,
    queues nothing and reports `changed=()`, so a double click writes one audit row.
    """
    wanted_on = {
        "ai_disclosure_enabled": ai_disclosure_enabled,
        "recording_notice_enabled": recording_notice_enabled,
    }
    async with tenant_session(tenant_id) as session:
        current = await read_account_notices(session, tenant_id=tenant_id, for_update=True)
        now = {"ai_disclosure_enabled": current.ai, "recording_notice_enabled": current.recording}
        wanted = {key: now[key] if value is None else value for key, value in wanted_on.items()}
        changed = tuple(key for key in DISCLOSURE_TOGGLES if wanted[key] != now[key])
        run_id: UUID | None = None
        if changed:
            turned_on = tuple(key for key in changed if wanted[key])
            agents = (await session.execute(text(_ACCOUNT_AGENTS_SQL))).all()
            if turned_on:
                for row in agents:
                    if row[8] is not None:
                        _refuse_for_agent(
                            row,
                            ai=wanted["ai_disclosure_enabled"],
                            recording=wanted["recording_notice_enabled"],
                            turned_on=turned_on,
                        )
                await _refuse_where_first_words_have_no_room(
                    session,
                    tenant_id=tenant_id,
                    agents=agents,
                    ai=wanted["ai_disclosure_enabled"],
                    recording=wanted["recording_notice_enabled"],
                    turned_on=turned_on,
                )
            await session.execute(
                text(
                    "UPDATE organizations SET notice_ai_enabled = :ai, "
                    "notice_recording_enabled = :rec, notice_generation = notice_generation + 1, "
                    "updated_at = now() WHERE id = :tid"
                ),
                {
                    "ai": wanted["ai_disclosure_enabled"],
                    "rec": wanted["recording_notice_enabled"],
                    "tid": tenant_id,
                },
            )
            run_id = await queue_notices_reach_calls(
                session, tenant_id=tenant_id, reason="call_notices", requested_by=requested_by
            )

    # Ids, booleans and field names; the sentences are the client's copy and stay out.
    log.info(
        "account_call_notices_set",
        extra={
            "tenant_id": str(tenant_id),
            "ai_disclosure_enabled": wanted["ai_disclosure_enabled"],
            "recording_notice_enabled": wanted["recording_notice_enabled"],
            "changed": list(changed),
        },
    )
    return DisclosureResult(
        ai_disclosure_enabled=wanted["ai_disclosure_enabled"],
        recording_notice_enabled=wanted["recording_notice_enabled"],
        changed=changed,
        live_apply_run_id=run_id,
    )


@dataclass(frozen=True, slots=True)
class CallerScreenResult:
    """Whether one agent's caller follows along on a screen, after a flip (D-906)."""

    agent_id: UUID
    enabled: bool
    #: Did the change reach the voice platform? False for an agent it does not hold yet.
    engine_synced: bool
    #: The switch was already where it was asked to be: nothing written, nothing audited.
    unchanged: bool
    #: The call settings switching on gave the "Give callers time" values, because the owner
    #: had left them at Calevate's default (`give_callers_time.apply_where_default`).
    give_callers_time_settings: tuple[str, ...] = ()


@asynccontextmanager
async def _own_or(within: AsyncSession | None, tenant_id: UUID) -> AsyncIterator[AsyncSession]:
    """The session an agent switch writes in: its own, or one that changes several switches as
    one act. The second publishes once itself when all of them are written (the result's
    `engine_synced` says whether a live agent needs it), so a switch refused half-way leaves
    none of them behind."""
    if within is not None:
        yield within
        return
    async with tenant_session(tenant_id) as session:
        yield session


async def set_caller_has_screen(
    *, tenant_id: UUID, agent_id: UUID, enabled: bool, within: AsyncSession | None = None
) -> CallerScreenResult:
    """Switch "caller follows along on a screen" for one agent (D-906).

    The ordering is `set_call_cap`'s: the column, then the republish in the same
    transaction, so a voice-platform refusal rolls the column back and the screen never says
    the agent guides a screen it does not. Idempotent for the same reason as that one.

    Switching on also gives the agent the "Give callers time" silence settings wherever the
    owner kept Calevate's default, before the republish, so they reach the line together.
    """
    async with _own_or(within, tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT caller_has_screen, status FROM agents "
                    "WHERE id = :aid AND deleted_at IS NULL FOR UPDATE"
                ),
                {"aid": agent_id},
            )
        ).first()
        if row is None:
            raise ProblemError.not_found("Agent")
        unchanged = bool(row[0]) == enabled
        on_engine = is_published(row[1])
        give_time: tuple[str, ...] = ()
        if not unchanged:
            await session.execute(
                text(
                    "UPDATE agents SET caller_has_screen = :on, updated_at = now() "
                    "WHERE id = :aid AND deleted_at IS NULL"
                ),
                {"on": enabled, "aid": agent_id},
            )
            if enabled:
                give_time = await apply_where_default(
                    session, tenant_id=tenant_id, agent_id=agent_id
                )
            if on_engine and within is None:
                await publish_agent(
                    session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False
                )
    synced = not unchanged and on_engine
    log.info(
        "agent_caller_has_screen_set",
        extra={"agent_id": str(agent_id), "enabled": enabled, "engine_synced": synced},
    )
    return CallerScreenResult(
        agent_id=agent_id,
        enabled=enabled,
        engine_synced=synced,
        unchanged=unchanged,
        give_callers_time_settings=give_time,
    )


async def set_caller_memory(
    *,
    tenant_id: UUID,
    agent_id: UUID,
    enabled: bool,
    attested_by: UUID | None,
    within: AsyncSession | None = None,
) -> CallerMemoryResult:
    """Switch CALLER CONTINUITY on or off for one agent (D-513). Returns the new state.

    **ONE SWITCH, TWO ABILITIES, AND THAT IS THE FOUNDER'S DECISION RATHER THAN A
    SHORTCUT.** The client-facing copy calls cross-call memory and auto-reschedule callbacks
    "two linked abilities, always on or off together", so `agents.caller_memory_enabled` is
    the ONE column both read, through `compliance.caller_memory.MEMORY_ON_SQL`. A second
    column would let a client switch off the thing their callers were told about and keep
    the thing that reuses it.

    **THE ATTESTATION IS REQUIRED TO TURN IT ON AND IS NOT REQUIRED TO TURN IT OFF.** It is
    a permission, and a permission is asked for when the risk is taken, never when it is
    given up. It is recorded on `organizations` because the attested fact is about the
    BUSINESS, so a client with four agents answers once — and a client who has already
    attested may switch a second agent on without being asked again, which is the whole
    reason it is not an agent column.

    **THE SPDI REFUSAL SITS ABOVE THE ATTESTATION AND CANNOT BE ATTESTED PAST** (D-507(b)).
    A tenant on a refused vertical is told no here, before the switch reaches the engine.

    **FAST LANE, AND THE REPUBLISH IS INSIDE THE TRANSACTION**, exactly as
    `set_caller_has_screen` and `set_call_cap`: a live agent whose column moved is
    re-published before this returns, so the prompt's memory section and the engine's
    caller-memory setting land on the phone line at the same moment the screen changes. That
    ordering is the whole guarantee here — a column that said "forgets" while the engine
    still recalled callers is a state the owner's statement never covered, and
    an engine push after the commit would reintroduce it for the width of one vendor call.

    IDEMPOTENT. Re-asserting the state an agent is already in changes nothing, publishes
    nothing and reports `unchanged=True`.
    """
    async with _own_or(within, tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT a.caller_memory_enabled, a.ai_disclosure_line, "
                    f"{AI_NOTICE_SQL}, a.recording_notice_line, "
                    f"{RECORDING_NOTICE_SQL}, a.caller_memory_notice_line, a.status, "
                    "a.engine_agent_ref, "
                    "COALESCE(o.vertical_template, o.unconfirmed_business_type), "
                    "o.caller_memory_attested_at, "
                    # LEFT JOIN, never inner: the attester is nullable twice over — nobody
                    # has attested yet, or the person who did has left and the FK went to
                    # NULL. An inner join would drop the whole agent row for either, which
                    # is a 404 on a switch because somebody was offboarded.
                    "u.name, o.caller_memory_attestation_version "
                    "FROM agents a JOIN organizations o ON o.id = a.tenant_id "
                    "LEFT JOIN users u ON u.id = o.caller_memory_attested_by "
                    "WHERE a.id = :aid AND a.deleted_at IS NULL FOR UPDATE OF a"
                ),
                {"aid": agent_id},
            )
        ).first()
        if row is None:
            raise ProblemError.not_found("Agent")
        current = bool(row[0])
        vertical = None if row[8] is None else str(row[8])
        attested_at: datetime | None = row[9]
        attested_by_name: str | None = None if row[10] is None else str(row[10])
        attested_version: int | None = None if row[11] is None else int(row[11])

        if enabled and spdi_refuses_memory(
            vertical,
            judged_health=(await capabilities_for(session, tenant_id)).health_business.applies,
        ):
            raise ProblemError.business_rule(
                "caller_memory_refused_for_vertical",
                "Agents on this kind of business cannot remember callers between calls.",
                remediation=(
                    "A note about what a caller asked is information about their health "
                    "when the business gives health care, and Indian law requires written "
                    "consent for that — which a phone call cannot give. Nothing needs to "
                    "be changed here; the feature is not available for this account."
                ),
            )
        posture = DisclosurePosture(
            ai_disclosure_line=str(row[1]),
            ai_disclosure_enabled=bool(row[2]),
            recording_notice_line=str(row[3]),
            recording_notice_enabled=bool(row[4]),
            caller_memory_notice_line=str(row[5]),
            caller_memory_enabled=enabled,
        )
        # No room check: nothing about memory is said on a call (D-971), so switching memory
        # on adds nothing to the first turn.
        #
        # An acceptance of an older statement does not cover memory now (D-900): the account
        # is asked again exactly as one that never accepted.
        covered = attested_at is not None and statement_is_current(attested_version)
        if enabled and not covered and attested_by is None:
            raise ProblemError.business_rule(
                "caller_memory_attestation_required",
                "Confirm what these calls collect before agents can remember callers.",
                remediation=CALLER_MEMORY_ATTESTATION,
            )
        accepted_now = enabled and not covered
        # A re-acceptance resumes memory on every agent whose switch the owner left on,
        # each of which was published paused.
        resumed = accepted_now and attested_at is not None

        if accepted_now:
            # In the SAME transaction as the switch it permits. An attestation that committed
            # while the switch rolled back would be a recorded promise about a capability
            # nobody turned on, and the client would never be asked again.
            await session.execute(
                text(
                    "UPDATE organizations SET caller_memory_attested_at = now(), "
                    "caller_memory_attested_by = :by, "
                    "caller_memory_attestation_version = :version, updated_at = now() "
                    "WHERE id = :tid "
                    "AND COALESCE(caller_memory_attestation_version, 0) < :version"
                ),
                {"by": attested_by, "tid": tenant_id, "version": CALLER_MEMORY_ATTESTATION_VERSION},
            )
            # RE-READ RATHER THAN STAMPED FROM PYTHON: the UPDATE is guarded on the version,
            # so a concurrent request may have won it, and the value the client is shown
            # must be the one on the row — after a race, the WINNER's name.
            attested = (
                await session.execute(
                    text(
                        "SELECT o.caller_memory_attested_at, u.name, "
                        "o.caller_memory_attestation_version "
                        "FROM organizations o "
                        "LEFT JOIN users u ON u.id = o.caller_memory_attested_by "
                        "WHERE o.id = :tid"
                    ),
                    {"tid": tenant_id},
                )
            ).one()
            attested_at = attested[0]
            attested_by_name = None if attested[1] is None else str(attested[1])
            attested_version = None if attested[2] is None else int(attested[2])
        if current != enabled:
            await session.execute(
                text(
                    "UPDATE agents SET caller_memory_enabled = :on, updated_at = now() "
                    "WHERE id = :aid AND deleted_at IS NULL"
                ),
                {"on": enabled, "aid": agent_id},
            )
        on_engine = is_published(row[6])
        engine_synced = (current != enabled or resumed) and on_engine
        if engine_synced and within is None:
            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)
        if resumed:
            await queue_live_apply(
                session,
                scope="tenant",
                tenant_id=tenant_id,
                reason="caller_memory_statement",
                requested_by=attested_by,
            )

    # Ids and booleans (hard rule 6). The sentence itself is the client's own copy and
    # nothing is served by putting it in a log line.
    log.info(
        "agent_caller_memory_set",
        extra={
            "agent_id": str(agent_id),
            "enabled": enabled,
            "changed": current != enabled,
            "engine_synced": engine_synced,
            "statement_accepted": accepted_now,
        },
    )
    return CallerMemoryResult(
        agent_id=agent_id,
        enabled=enabled,
        opening_line=compose_opening_line(
            posture, call_is_recorded=engine_capabilities().records_audio
        ),
        engine_synced=engine_synced,
        unchanged=current == enabled,
        attested_at=attested_at,
        attested_by_name=attested_by_name,
        attested_version=attested_version,
        statement_accepted=CALLER_MEMORY_ATTESTATION_VERSION if accepted_now else None,
    )


async def set_call_cap(
    *,
    tenant_id: UUID,
    agent_id: UUID,
    max_call_duration_s: int | None,
    within: AsyncSession | None = None,
) -> CallCapResult:
    """Set (or clear) the per-agent max call length — the cost-runaway guard.

    FAST lane: a live or ready agent is re-published in the SAME transaction, because a cap
    that only lands in our table protects nobody. That is safe here and was not safe
    before `live_prompt_id`: the republish sends the APPLIED script, so raising a
    guard cannot smuggle an unapproved script onto a live phone line.

    The transaction ordering is the guarantee that our row never over-promises. If the
    engine push fails, the column write rolls back with it, so there is no state in
    which we display a cap the engine is not enforcing.

    `None` clears the override and returns the agent to the platform default. It does
    NOT mean unlimited — see `effective_call_cap`. Values outside
    [CALL_CAP_MIN_S, `service.call_cap_max_s()`] are refused here with a usable problem+json
    rather than left to surface as an IntegrityError 500 from the CHECK, which is the
    floor under every other writer.
    """
    refuse_call_cap_out_of_range(max_call_duration_s)

    async with _own_or(within, tenant_id) as session:
        result = await session.execute(
            text(
                "UPDATE agents SET max_call_duration_s = :cap, updated_at = now() "
                "WHERE id = :aid AND deleted_at IS NULL RETURNING status"
            ),
            {"cap": max_call_duration_s, "aid": agent_id},
        )
        agent = result.first()
        if agent is None:
            raise ProblemError.not_found("Agent")
        on_engine = is_published(agent[0])
        if on_engine and within is None:
            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)
        rate = await worst_case_rate(session, tenant_id)

    cap = effective_call_cap(max_call_duration_s)
    # Seconds and a boolean; nothing here identifies a caller (hard rule 6).
    log.info(
        "agent_call_cap_set",
        extra={"agent_id": str(agent_id), "cap_s": cap, "engine_synced": on_engine},
    )
    return CallCapResult(
        agent_id=agent_id,
        max_call_duration_s=max_call_duration_s,
        effective_call_cap_s=cap,
        is_platform_default=max_call_duration_s is None,
        engine_synced=on_engine,
        worst_case_call_cost_inr=worst_case_cost(cap, rate),
    )


__all__ = [
    "ACCOUNT_NOTICE_RESPONSES",
    "DISCLOSURE_TOGGLES",
    "HOLDER_STATES_WORST_FIRST",
    "LANES",
    "LEGACY_AGENT_AI_OFF_ACTION",
    "PRECEDENCE_RULE",
    "VOICE_NOT_IN_CATALOGUE_NOTE",
    "AgentVoice",
    "ApplyResult",
    "CallCapResult",
    "CallerScreenResult",
    "DisclosureResult",
    "EngineDrift",
    "HoldersDrift",
    "Lane",
    "LaneEntry",
    "NoticeNeedsRoomOnAgent",
    "OpeningIntroducesOnAgent",
    "PendingChange",
    "PendingState",
    "UndoResult",
    "VerificationState",
    "VoiceState",
    "apply_to_live",
    "audit_action_for",
    "engine_drift_for",
    "engine_drift_of_holders",
    "holders_verification",
    "lane_of",
    "pending_state_for",
    "queue_notices_reach_calls",
    "set_account_notices",
    "set_call_cap",
    "set_caller_has_screen",
    "undo_staged",
    "worst_case_cost",
    "worst_case_rate",
    "worst_holder_state",
]
