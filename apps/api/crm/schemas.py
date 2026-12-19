"""CRM request/response models.

**The response model IS the output whitelist** (BACKEND-PATTERNS §1). Every model here
sets `extra="forbid"`, which is what the redaction-exposure guardrail checks: a field
that is not declared cannot be serialized, so adding a raw transcript column to a query
cannot accidentally ship it to a browser.

Two fields are deliberately absent from every default response:
- `transcript_turns[].text` (raw) — `text_redacted` is the default view (hard rule 5).
- the engine's recording URL — clients get a short-lived presigned link to OUR copy.

A third is present but never raw: `summary` is transcript-DERIVED prose, so the service
puts it through the same `redact()` pass as `text_redacted` before it is serialized
(`crm.service.redacted_summary`). A field name here is not evidence of what the value
holds, which is why the redaction guardrail names `CallSummaryOut.summary` explicitly
and `tests/call_summary_redaction_test.py` is what proves the claim.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from whyb_shared.business_outcomes import LeadMove
from whyb_shared.events import (
    CallInsights,
    InsightNoReason,
    InsightOutcome,
    IssueKind,
    NextStepKind,
    NextStepStatus,
    ObjectionKind,
)
from whyb_shared.extraction import GoalVerdict, NextStepBy, OutcomeTag

from apps.api.agents.trial_panel import TrialPanelOut
from apps.api.core.schemas import Strict

LeadStatus = Literal["new", "contacted", "interested", "hot", "won", "lost"]
#: How a lead came to us. Stable machine words; plain labels are the screen's job.
LeadSource = Literal["inbound_call", "webhook", "campaign", "manual", "test_call", "outbound_call"]


class TranscriptTurnOut(Strict):
    idx: int
    speaker: Literal["agent", "caller"]
    # Redacted by default. The raw view is a separate, role-checked, audited endpoint.
    text: str
    #: The turn in English for the "Show English" toggle, translated after the call from
    #: the REDACTED text, so it is redacted on every view, the raw one included. NULL when
    #: the turn was already English or has not been translated (`translation_state`).
    text_en: str | None = None
    lang: str | None = None
    #: When the line started; NULL when nothing says, as for a caller line the voice
    #: platform timed only by when they stopped (`crm/turn_times`).
    start_ms: int | None = None
    #: Where "play from this line" seeks: `start_ms`, or for a line with no start the start
    #: of the line before it, which comes before its words. NULL when it cannot be played.
    play_from_ms: int | None = None
    #: `start_ms` is the voice platform's rough position, not a point in the audio (a call on
    #: the engine before Bolna). Shown as "~0:21".
    start_approximate: bool = False
    #: An agent turn longer to say than the time before the caller's next turn: the caller
    #: probably spoke over it and may not have heard all of it (`whyb_shared.cut_off`,
    #: an estimate).
    likely_cut_off: bool = False
    redacted: bool = True


#: What a call came to, as the client reads it (`crm/outcomes`, founder decision 6).
CallOutcome = Literal[
    "call_back_booked", "needs_you", "answered", "transferred", "hung_up_early", "missed"
]
SummaryState = Literal["pending", "ready", "failed", "empty"]
TranslationState = Literal["pending", "ready", "failed", "not_needed", "unavailable"]
CallbackStatus = Literal[
    "scheduled", "dialing", "completed", "cancelled", "refused", "missed", "failed"
]


class CallCallbackOut(Strict):
    """The call back booked ON this call, if any (F-4/F-5): the newest one."""

    id: UUID
    #: The promised instant (timestamptz; the screen shows it in IST).
    due_at: datetime
    status: CallbackStatus
    #: The client-facing sentence for why it was not placed (or has not been yet), when a
    #: rule stopped it. NULL while nothing has stopped it.
    blocked_reason: str | None = None
    #: The rule's own name, for a screen that wants to branch
    #: (`trial_live_outbound_unavailable`, `dnc`, ...).
    blocked_rule: str | None = None
    #: Who booked it: `in_call` (the agent's call-back action, or a hand-over that reached
    #: nobody), `after_call` (the caller asked to talk again and the call booked nothing, so
    #: the post-call reading did), or `person` (someone in the account).
    booked_by: Literal["in_call", "after_call", "person"]
    #: For an `after_call` booking: `caller` when it keeps the time the caller named,
    #: `default` when they named none and the platform chose the next day at the hour of
    #: this call (`workers/after_call_callbacks`). NULL for any other booking.
    time_from: Literal["caller", "default"] | None
    #: When it will next be tried, while it waits: `due_at` until something defers it (the
    #: calling hours had closed, every line was busy), then the deferred time. NULL once it
    #: is no longer waiting.
    next_try_at: datetime | None


class CapturedChipOut(Strict):
    """One captured detail, shortened for a call row (`crm/service.captured_previews`)."""

    label: str
    value: str


class CallHolderRefOut(Strict):
    """The campaign that placed a call, or the inbound line that took it, by name (D-1006).
    An archived one keeps its name: its calls stay in the log."""

    id: UUID
    name: str


class CallSummaryOut(Strict):
    id: UUID
    agent_id: UUID
    agent_name: str | None = None
    #: Required and nullable rather than defaulted, so the generated client type says the
    #: server always sends them. At most one is set: a call is placed by a campaign or taken
    #: by a line, never both; a test call or a one-off call has neither.
    campaign: CallHolderRefOut | None
    inbound_line: CallHolderRefOut | None
    direction: Literal["inbound", "outbound"]
    status: str
    # The other party's number IN FULL — `from_e164` inbound, `to_e164` outbound. A
    # calls list whose numbers are dots cannot be worked: the whole action available
    # from this screen is ringing back the person who called (D-436, founder). NULL only
    # when the engine gave us no number for the leg, never as a redaction.
    caller_e164: str | None = None
    started_at: datetime | None = None
    #: When the call was placed or arrived; `started_at` stays null for one that never connected.
    created_at: datetime | None = None
    #: `live` while the call is running (the log lists these first and follows them through
    #: `GET /v1/calls/live`), `unreported` for a row past the longest a call can run whose end
    #: was never heard, null once it has ended (`crm/live_calls.live_state`, D-886).
    live_state: Literal["live", "unreported"] | None = None
    duration_s: int | None = None
    #: DERIVED from facts after the call (`crm/outcomes.derive_outcome`); NULL until the
    #: pipeline has run or when nothing could be told. Never "resolved" any more.
    outcome_tag: CallOutcome | None = None
    #: What the call came to for THIS business (D-836): the key of the agent's own outcome
    #: the call was read as, and its name as it read then. NULL when none fitted or the call
    #: was not read. Shown beside `outcome_tag`, which keeps precedence.
    business_outcome: str | None = None
    business_outcome_label: str | None = None
    #: How far that outcome moves the lead (`BusinessOutcome.lead_status`), from the agent's
    #: list as it stands now (`agents/call_outcomes.outcome_lead_move`). The call screens
    #: colour a likely lead by it rather than by the label's words. NULL with no business
    #: outcome or when the key is on no list.
    business_outcome_lead_status: LeadMove | None = None
    #: A person's mark from the swipe or the ⋯ menu: `resolved` or `needs_you` (D-869,
    #: `PUT /v1/calls/{id}/follow-up`). NULL when nobody marked it.
    follow_up_state: Literal["resolved", "needs_you"] | None = None
    sentiment: str | None = None
    # REDACTED prose, not the stored column: the summary is derived from the transcript,
    # so it ships through the same pass as `text_redacted`. Raw only from the audited
    # raw-transcript route. ENGLISH. NULL unless `summary_state` is `ready`.
    summary: str | None = None
    #: `pending` (not written yet), `ready`, `failed` (could not be written), `empty`
    #: (nothing to summarise). Lets the screen tell "writing" from "none".
    summary_state: SummaryState
    #: One line for the call list, English, at most 90 characters, redacted. NULL when none.
    headline: str | None = None
    #: The call back booked on this call, if one was.
    callback: CallCallbackOut | None = None
    #: This call was a test call: a free trial's (D-697) or a paying account's (D-859).
    test_call: bool
    lead_id: UUID | None = None
    #: The name on this call's lead, when it has one. The client's own contact data, shown
    #: in full like `caller_e164`.
    lead_name: str | None = None
    #: What this call took from the credit balance, in rupees (the `usage` ledger debit
    #: keyed by the call). NULL for a caller without `billing:read`, which keeps staff out
    #: of money as the role promises, and NULL when nothing was charged.
    credits_used_inr: str | None = None
    #: Up to three details the caller gave on this call, labelled, for a glance at the
    #: call list. Phone-type details are left out: staff see numbers masked elsewhere and a
    #: chip is no place to make that distinction. The full list is on the call itself.
    captured_preview: list[CapturedChipOut] = Field(default_factory=list)


#: `whyb_shared.extraction.MomentKind`, spelled here so the wire schema is explicit;
#: `tests/call_moments_test.py` keeps the two equal.
MomentKindOut = Literal[
    "field_captured",
    "booking_agreed",
    "callback_agreed",
    "price_quoted",
    "asked_for_person",
    "could_not_answer",
    "complaint",
    "frustrated",
    "opt_out",
    "strong_interest",
    "asked_delivery_or_payment",
    "will_buy_or_visit",
    "claimed_not_done",
]


class CallMistakeOut(Strict):
    """One thing the agent got wrong on this call (D-949): a kind, the owner's words for it,
    and the transcript turn it was first seen on. Never the caller's words."""

    kind: str
    label: str
    instead: str
    turn_idx: int
    #: What has been done about it since: `repaired`, the line or campaign's script was
    #: repaired of what caused it after this call; `repairing`, Pip is repairing that script
    #: now; `in_script`, a line of that script still causes it, so the owner can have it
    #: fixed there (`script_heal.still_in_script`); `told`, no line of the script causes it,
    #: so our team has it as a rule of how the agent speaks; `agent_repaired`, a speech habit
    #: the agent's own call rules have covered since this call (D-1089, `agents/speech_heal`).
    fix: Literal["repaired", "repairing", "in_script", "told", "agent_repaired"]


class CallFixScriptOut(Strict):
    """The script a fix of this call's mistakes goes in: the inbound line it rang through,
    else its campaign (a campaign's Test call included)."""

    kind: Literal["campaign", "inbound_line"]
    id: UUID
    name: str


class CallProgressStepOut(Strict):
    """One step of the call's script and whether its outcome was reached (`crm/
    step_progress`): the step's scenario names and, when reached, the caller line that shows
    it. Never the words. `not_needed`: a side step the call did not go into."""

    step: int
    name: str
    state: Literal["reached", "not_reached", "unclear", "not_needed"]
    turn_idx: int | None


class CallMomentOut(Strict):
    """One jump-to point in a call's recording.

    `label` follows the SAME redaction switch as the transcript on the model it hangs
    off: `get_call(raw=False)` fills it from the redacted text and `raw=True` from the
    raw, so a marker can never be the one field on this screen that leaks (hard rule 5).
    There is no second `label_raw` on the wire — one field whose contents depend on the
    endpoint you called is the shape the transcript already established, and a second
    field would be a second thing to forget to gate.

    `source` says how much to trust the TURN: a `derived` marker was found by matching a
    captured value or the opt-out detector, a `model` one is a suggestion from an unscored
    model (D-36). The screen does not show it: `label` is the owner's sentence for the
    moment, and a model moment's is its kind's, never the model's own words (2 Dec 2026).
    `precision` says how much to trust the
    TIME: `approximate` when the turn's time is the voice platform's rough position (a call
    on the engine before Bolna), shown as "~0:21" and played from a couple of seconds earlier.
    """

    #: Null when the voice platform gives its transcript lines no times: the moment is then
    #: shown on its line and cannot be played from.
    at_ms: int | None
    #: The transcript turn the moment is on, for the marker on that turn's bubble.
    turn_idx: int | None
    kind: MomentKindOut
    category: Literal["details", "attention", "buying"]
    label: str
    source: Literal["derived", "model"]
    precision: Literal["exact", "approximate"]
    #: 3 the business must act on it, 2 worth hearing, 1 useful context.
    importance: int = Field(ge=1, le=3)


class CapturedFieldOut(Strict):
    """One captured detail under the name it was captured with (`crm/captured.py`).

    `core` marks the details every business captures (`whyb_shared.lead_fields`);
    `current` is False for a detail the agent no longer captures, whose value is still shown.
    `unlisted` is what the caller said for a choice detail none of whose choices fitted
    (D-889); `value` is then null, because the nearest choice would have been wrong.
    """

    key: str
    label: str
    type: Literal["text", "number", "bool", "enum", "date"]
    core: bool
    current: bool
    value: Any = None
    unlisted: str | None = None
    #: Where `value` came from: `call` (the caller said it), or, for a detail the call did not
    #: capture, `list` (the campaign list row this call dialled: its name or a column naming
    #: the field, `crm/captured.with_list_columns`) or `lead` (the lead's name on file,
    #: `crm/captured.with_known_name`).
    source: Literal["call", "list", "lead"] = "call"
    #: A choice detail's choices, for filling it from a list cell (`with_list_columns`).
    #: Private, so never sent: the screen shows the value, not the field's definition.
    _choices: tuple[str, ...] = PrivateAttr(default=())


class CapturedFieldsOut(Strict):
    fields: list[CapturedFieldOut]


#: Why a captured detail is unclear (`crm/captured.unclear_fields`).
UnclearKind = Literal[
    "not_a_choice", "not_yes_no", "not_a_number", "phone_in_wrong_place", "too_long", "unreadable"
]


class UnclearFieldOut(Strict):
    """One detail the caller answered that the reading could not use, and why. Never the
    value: the reason is ours, chosen by kind."""

    key: str
    label: str
    kind: UnclearKind
    reason: str


class CallGoalOut(Strict):
    """How this call did against its campaign's goal, for a call a campaign with a goal
    placed (its own dial or a call-back of one)."""

    #: The campaign's goal, in the business's words.
    goal: str
    #: `yes` / `no` / `unclear`, judged from what the person said by the end of the call;
    #: NULL when the call was not read against it (not answered, or read before goals).
    reached: GoalVerdict | None
    #: One English sentence saying why, redacted. NULL when there is no verdict, or for a
    #: call read before reasons were asked.
    reason: str | None


class CallQualityOut(Strict):
    """How the call went, as the voice platform measured it once it ended. Any figure is
    null when it could not be measured on that call. `answer_ms_*` run to the first word of
    the actual answer and are the reply time (null on calls before 27 Oct 2026); `reply_ms_*`
    run to the first sound of any kind, a filler line included (D-902)."""

    # A stored record may carry keys an earlier ingest wrote (D-901's `filler_turns`).
    model_config = ConfigDict(extra="ignore")

    turns: int | None = None
    answer_ms_median: int | None = None
    answer_ms_p90: int | None = None
    answer_ms_max: int | None = None
    reply_ms_median: int | None = None
    reply_ms_p90: int | None = None
    reply_ms_max: int | None = None
    first_token_ms_median: int | None = None
    first_token_ms_p90: int | None = None
    first_token_ms_max: int | None = None
    long_silences: int | None = None
    longest_silence_s: float | None = None
    interruptions: int | None = None
    model_errors: int | None = None
    backup_answers: int | None = None
    #: Turns on which the agent looked something up in the client's knowledge.
    knowledge_turns: int | None = None
    #: Keys the caller pressed on the call, counted and never listed.
    keypad_entries: int | None = None
    #: Replies that needed a lookup (`call_mistakes.needs_lookup`), worked out from the
    #: transcript on every read. Null when the call has no transcript.
    lookups_needed: int | None = None
    #: How many of those had a lookup. The platform counts lookups per call, not per reply,
    #: so this is a range that is exact when the two meet; both null with no lookup count.
    lookups_needed_done_min: int | None = None
    lookups_needed_done_max: int | None = None


class TurnTimingOut(Strict):
    """One turn's timings, in milliseconds from the moment the caller stopped speaking; a
    step that did not happen is null, never zero (`whyb_shared.events.TurnTiming`)."""

    turn: int
    first_sound_ms: int | None
    first_sound_kind: Literal["answer", "filler", "other"] | None
    answer_ms: int | None
    #: A filler spoke first, so the answer's start was worked out rather than heard.
    answer_estimated: bool
    wait_before_decision_ms: int | None
    recogniser_ms: int | None
    ear_check_ms: int | None
    model_first_sentence_ms: int | None
    voice_ms: int | None
    #: Negative when the model was asked before the turn was decided (early answers).
    model_asked_ms: int | None
    #: The moments behind the split; the first three only under the end-of-turn check.
    pause_called_ms: int | None = None
    final_words_ms: int | None = None
    check_decided_ms: int | None = None
    turn_decided_ms: int | None = None
    answer_text_ms: int | None = None


CallSignalKind = Literal[
    "conversation_escalated",
    "lead_captured",
    "no_answer_from_model",
    "own_key_failed",
    "slow_reply",
    "voice_failed",
]


class CallSignalOut(Strict):
    """One thing the voice platform reported about the call: a problem while it was live, or
    a lead taken or a hand-over to a person by its agent."""

    kind: CallSignalKind
    occurred_at: datetime | None


class CallInsightNoteOut(Strict):
    """One objection or one problem the customer named. `text` is their words as stored,
    already redacted (`workers/pipeline.stored_insights`)."""

    text: str
    kind: ObjectionKind | IssueKind


class CallInsightNextStepOut(Strict):
    kind: NextStepKind
    #: The day (and time) agreed; null when the call settled none.
    at: datetime | None
    #: One short line, redacted; empty when there is none.
    note: str
    status: NextStepStatus


class CallInsightsOut(Strict):
    """What the call came to: how it ended, why a no was a no, the objections, problems on
    the customer's side, and the next step agreed (D-940)."""

    outcome: InsightOutcome
    no_reason: InsightNoReason | None
    objections: list[CallInsightNoteOut]
    issues: list[CallInsightNoteOut]
    next_step: CallInsightNextStepOut | None


def insights_out(value: object) -> CallInsightsOut | None:
    """A stored `calls.insights` (a dumped `CallInsights`, texts already redacted) for the
    call view and the subject export; None when there is none or it no longer reads as one."""
    if not isinstance(value, dict):
        return None
    try:
        held = CallInsights.model_validate(value)
    except ValidationError:
        return None
    return CallInsightsOut.model_validate(
        held.model_dump(
            exclude={"next_step": {"followed_up_at"}},
            mode="json",
        )
    )


class CallEndingOut(Strict):
    """How a call of our own loop ended, for an operator in a view-as session."""

    #: The loop's end reason, or why it never had the call (`whyb_shared.events.CallEnding`).
    how: str
    #: The loop's own account of the call arrived.
    reported: bool
    #: False when the phone company connected it and our loop never took it. Null once the call's
    #: record is cleared, a month after it.
    reached_our_loop: bool | None
    failed_part: Literal["hearing", "thinking", "speaking"] | None
    failure_category: str | None
    #: What of our own broke: an exception's class, or `setup_timeout`.
    broke: str | None
    agent_spoke: bool | None
    #: Why a stand-in voice spoke part of the call; null when none did.
    stood_in: str | None
    #: Seconds the phone company counted that our loop did not: mostly its cold start. Null on a
    #: transferred call, and before the phone company has said how long the call was.
    before_our_loop_s: int | None
    recording: Literal["kept", "on_its_way", "none"]
    #: Ended by a fault before the agent spoke, so the client paid nothing for it.
    not_charged: bool


class SaidSoFarOut(Strict):
    speaker: Literal["caller", "agent"]
    text_redacted: str
    start_ms: int


class CallWordsSoFarOut(Strict):
    """What has been said on a call our loop still has, personal details masked."""

    #: False once the call is over; its own page has the transcript a minute or so later.
    live: bool
    turns: list[SaidSoFarOut]


class CallDetailOut(CallSummaryOut):
    #: A forwarded call that showed the business's own number instead of the caller's
    #: (D-746): the caller was asked for a call-back number, and the lead carries that one.
    caller_id_hidden: bool
    #: Our forwarding test arriving on this number (D-746): no caller, and not charged.
    forwarding_test: bool
    #: Put through to the business's phone by a whole-line forward, so no agent took it and
    #: it was not recorded (D-835).
    forwarded_to_phone: bool
    #: Why a call that was waiting to be placed never rang, as one sentence for the owner
    #: (`crm/service.NOT_PLACED_WORDS`, D-842). NULL on every call that rang. Required so
    #: the generated client type says it is always sent.
    not_placed_reason: str | None
    transcript: list[TranscriptTurnOut] = Field(default_factory=list)
    #: REQUIRED, with no default, and that is deliberate rather than an oversight.
    #:
    #: A `default_factory` does not emit a schema `default`, so the property generates as
    #: OPTIONAL TypeScript — the optional-on-the-wire trap this repo has now been bitten
    #: by five times, and the reason `transcript` above is `transcript?:` in the client
    #: while the server has never once omitted it. Declaring it required makes the
    #: generated type say the true thing and deletes a branch the screen would otherwise
    #: carry for a case that cannot happen. `duration_s` on `RecordingLinkOut` and the
    #: whole of `TierSplitOut` were written the same way today; `transcript` is the older
    #: shape and moving it is a wider change than this one.
    #:
    #: Empty covers BOTH "the call had none" and "nobody has looked yet" — the screen
    #: hides the panel either way, and the distinction that matters to an operator is
    #: NULL-versus-`[]` in the column, which is not a client's question.
    moments: list[CallMomentOut]
    #: What this business calls the moments in the `buying` category: "Buying signal", or
    #: "Strong interest" for a business that sells nothing
    #: (`whyb_shared.extraction.interest_moments_label`).
    interest_moments_label: str
    #: What the agent got wrong on this call (D-949), most worth the owner's attention first
    #: (`call_mistakes.call_rank`). Required for `moments`' reason.
    mistakes: list[CallMistakeOut]
    #: How many of `mistakes` the page shows before "Show all" (`call_mistakes_shown`).
    mistakes_shown: int
    #: Where an `in_script` mistake is fixed; null when the call ran on no line or campaign.
    mistakes_script: CallFixScriptOut | None
    #: Where the call got to against its script's step outcomes, in step order; empty for a
    #: call never judged. Required for `moments`' reason.
    steps: list[CallProgressStepOut]
    extraction: dict[str, Any] = Field(default_factory=dict)
    #: `extraction` with its labels, the core first. Required for `moments`' reason.
    captured: list[CapturedFieldOut]
    #: False when something the caller said could not be used: a detail in `unclear_fields`,
    #: or (with `unclear_fields` empty) the reading itself failing. A required detail the
    #: caller never mentioned does NOT make it false; that detail is just not mentioned.
    extraction_valid: bool = True
    #: The details that came through unclear, each with the owner's reason. Required for
    #: `moments`' reason.
    unclear_fields: list[UnclearFieldOut]
    #: Who acts on `next_step`: `business` (the owner or their team, which is what "Needs
    #: you" means), `caller` (the business waits), `nobody`. NULL for a call read before it
    #: was asked. Required for `moments`' reason.
    next_step_by: NextStepBy | None
    #: How the call did against its campaign's goal; NULL outside a campaign with a goal.
    #: Required for `moments`' reason.
    goal: CallGoalOut | None
    #: Captured fields a human should confirm before acting on — `{field_key: reason}`,
    #: PII-free (the value is in `extraction`). Empty when nothing was flagged. Today the
    #: one producer is a dial-critical field (a phone) whose captured value is not a
    #: standard Indian mobile — see `whyb_shared.extraction.validate_extraction`.
    extraction_needs_review: dict[str, str] = Field(default_factory=dict)
    has_recording: bool = False
    disclosure_played: bool | None = None
    #: The same summary in the call's language, for the "show in Telugu" toggle. Redacted
    #: like `summary`. NULL for an English call or when none could be written.
    summary_local: str | None = None
    #: BCP-47 tag of `summary_local` (`te-IN`).
    summary_language: str | None = None
    #: Who wrote `summary`: the voice platform's own (`engine`) or our extraction model.
    summary_source: Literal["engine", "extraction"] | None = None
    #: What the business should do next, English, redacted. NULL when nothing.
    next_step: str | None = None
    #: The voice platform's reading of the call (D-940), null when it did not read it.
    #: Required for `moments`' reason.
    insights: CallInsightsOut | None
    #: The caller asked to be called back (booked or not). NULL when no model read the call.
    callback_requested: bool | None = None
    #: Whether `transcript[].text_en` is written: `pending`, `ready`, `failed`,
    #: `not_needed` (an English call), `unavailable` (a call from before translation).
    translation_state: TranslationState
    #: The call's language as a BCP-47 tag (`te-IN`, `en-IN`): the script most of its words
    #: were written in, else the agent's own language (`workers/call_language`). The screen
    #: names its language switch from it. Required for `moments`' reason.
    language: str
    #: Which runner produced the extraction (`call_extractions.model`): the Sarvam model id
    #: or `offline-heuristic`. NULL for calls extracted before it was recorded.
    extraction_model: str | None = None
    #: How the call went, from the voice platform (null on an engine that reports none, or
    #: before the call's figures arrive). Required for `moments`' reason.
    quality: CallQualityOut | None
    #: What the voice platform reported about the call, oldest first. Required for
    #: `moments`' reason.
    signals: list[CallSignalOut]
    #: Where the time went in each turn (D-902), for an operator in a view-as session only:
    #: null for a client, and null when the platform timed nothing for the call. Required for
    #: `moments`' reason.
    timeline: list[TurnTimingOut] | None
    #: How it ended and why, for an operator in a view-as session only; null for a client and for
    #: a call of another engine.
    ending: CallEndingOut | None = None


class CallTranslationOut(Strict):
    """Where a call's English stands after a "Try again"."""

    translation_state: TranslationState


class RecordingDownloadOut(Strict):
    """A short-lived link that SAVES the recording rather than playing it.

    Signed with `Content-Disposition: attachment` and `filename`, so the browser downloads
    it under a name that carries the business and the IST time of the call and never the
    caller's number. `filename` is repeated here so the screen can say what it saved.
    """

    url: str
    filename: str
    expires_in_s: int


class RecordingLinkOut(Strict):
    """A short-lived link to OUR copy of a call's audio, and what the player needs to
    render before a single byte of it has arrived.

    `duration_s` is the CALL's metered length, which is what the seek bar is drawn from
    on first paint — `<audio>` reports `duration` as `NaN` until enough of the file has
    been fetched to know, and a scrubber that appears a second after the play button is
    a scrubber people click through. It is nullable because a call the poller never
    resolved has no metered length, and inventing one would put a wrong end on the bar.

    `expires_in_s` is DERIVED from that duration (`recording_link_ttl_s`), not a
    constant: a link shorter than its own audio expires mid-playback and the browser
    reports it as an unexplained network error.
    """

    url: str
    expires_in_s: int
    duration_s: int | None


class LeadOut(Strict):
    id: UUID
    #: E.164, in full. This is the client's OWN captured lead — the one field that makes
    #: the row actionable — and it is behind `leads:read` like every other field on this
    #: model. Hard rule 6 is about LOG LINES and is unaffected: nothing here reaches a
    #: log, a trace or an alarm payload.
    phone_e164: str
    name: str | None = None
    status: LeadStatus
    #: Who last moved `status`: `person` or `system` (the after-call rules, which never
    #: overwrite a person's choice and never move a lead backwards).
    status_set_by: Literal["system", "person"]
    source: LeadSource
    data: dict[str, Any] = Field(default_factory=dict)
    schema_version: int | None = None
    call_count: int
    is_repeat_caller: bool
    #: THE CALL THAT CREATED THIS LEAD — written by the post-call upsert's INSERT arm and,
    #: until 19 Sep 2026, read by nothing (`scripts/check_half_wired.WRITE_ONLY_BASELINE`).
    #: The deferral said in so many words what closed it: "giving it a reader means adding
    #: a field to `LeadOut` — a response-model change, which regenerates
    #: `apps/web/src/lib/api/openapi.json`. Closes with that snapshot, in the change that
    #: adds the field." This is that change.
    #:
    #: It is NOT redundant with `last_call_id` on a repeat caller, which is the case that
    #: matters: the pair is the lead's span, and "which call did this relationship start
    #: on" is the question behind every "where did this lead come from" a client asks. The
    #: upsert's `DO UPDATE` arm deliberately never touches it, so it cannot drift forward.
    #:
    #: NULL for a lead this platform did not create from a call — an import, or a row
    #: written before the column existed — and never a guess.
    first_call_id: UUID | None = None
    last_call_id: UUID | None = None
    #: The last call's one-line headline ("what they want, how it ended"), English,
    #: redacted. NULL when that call has none.
    last_call_headline: str | None = None
    #: The last call's outcome (`CallSummaryOut.outcome_tag`).
    last_call_outcome: CallOutcome | None = None
    #: The last call's own business outcome (`CallSummaryOut.business_outcome_label`).
    last_call_business_outcome_label: str | None = None
    #: When the last call started (when it was created, for one that never connected).
    last_call_at: datetime | None = None
    #: What the business should do next, from the last call. NULL when nothing.
    next_step: str | None = None
    #: The soonest call back still to be placed for this lead. NULL when none is booked.
    next_callback_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    # WHO OWNS THIS LEAD (ROADMAP M3). The id is what the assignee control writes back,
    # the name is what a person reads — and the two are separate fields rather than one
    # resolved string because a name is not an identity: two colleagues called Ravi are
    # not a bug the picker has to solve.
    assigned_to: UUID | None = None
    # NULL for an unassigned lead AND for an assignee this tenant can no longer name —
    # a member who was removed, or (impossibly, but the query does not assume it) a user
    # from another tenant. The resolution goes through `memberships`, which is RLS'd, so
    # a foreign id resolves to nothing rather than to a stranger's name. The screen says
    # "someone who has left" for the second case and never invents a name for it.
    assigned_to_name: str | None = None


class LeadColumnOut(Strict):
    """One selectable column of the Leads table — `crm.columns.LeadColumn` on the wire.

    `kind` is what lets the screen render a column without knowing its name: `fixed`
    columns come off `LeadOut`'s own attributes (the `phone` column is `phone_e164`
    there, the same full number the export writes), `extraction` columns come out of
    `LeadOut.data` under `key`.
    """

    key: str
    label: str
    kind: Literal["fixed", "extraction"]
    type: Literal["text", "number", "bool", "enum", "date"]


class LeadFacetValueOut(Strict):
    value: str
    #: Rows this value would give you, over every OTHER filter currently applied — the
    #: standard faceted-search count, and the same scope rule as
    #: `status_counts_matching_search` one field down.
    count: int
    #: `False` = a value the client's DATA holds that their capture list no longer
    #: declares. Offered anyway (a value that exists and cannot be filtered on is a table
    #: that lies), flagged so the UI can say which it is.
    declared: bool


class LeadFacetOut(Strict):
    key: str
    label: str
    values: list[LeadFacetValueOut]


class LeadFacetsOut(Strict):
    """The filter rail, built from the per-agent EXTRACTION SCHEMA (SURFACES §2).

    Enum fields only, and never a hard-coded list: different tenants and different
    verticals have different columns, so a fixed facet set would be wrong the day a
    second vertical lands. `crm.columns.facetable` is the definition, including why
    `status` and `source` are deliberately not here.
    """

    facets: list[LeadFacetOut]
    #: Enum fields beyond the rail's cap (`crm.service.MAX_FACET_FIELDS`). Reported
    #: rather than hidden — a missing ninth facet should be a sentence, not a mystery.
    omitted_field_count: int


#: The longest semantic question `LeadLensIn.ask` accepts, and the same bound
#: `copilot/tools._MAX_QUESTION_CHARS` puts on the copilot's version of it. Past this a
#: "question" is a paste, and embedding a paste is a real charge on a client's AI ceiling
#: for a query nobody meant to run. It lives HERE rather than in `crm/lead_search.py`
#: because that module imports this one; one constant, and the wire bound and the service
#: bound are the same number by construction.
LEAD_ASK_MAX_CHARS = 2000


#: Whether a call was marked handled: `done` is `resolved`, `not_done` is anything else.
FollowUpFilter = Literal["done", "not_done"]


class CapturedFieldFilterIn(Strict):
    """One captured detail to match: `key` is the field's key, `value` is compared as text
    (`equals`: the whole value, ignoring case; `contains`: anywhere in it). Bound as a
    parameter, never written into the query."""

    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    op: Literal["equals", "contains"] = "equals"
    value: str = Field(min_length=1, max_length=200)


class CallLensIn(Strict):
    """WHICH CALLS (D-893 F2): the Calls screen's filters, its export's and Pip's, in one
    shape. Days are India days, both ends included; `crm/lens.call_filters` turns them into
    instants."""

    status: str | None = None
    agent_id: UUID | None = None
    outcome: OutcomeTag | None = None
    direction: Literal["inbound", "outbound"] | None = None
    from_day: date | None = None
    to_day: date | None = None
    test_calls: bool = True
    campaign_id: UUID | None = None
    #: The calls one inbound line took (`calls.inbound_line_id`, D-1006).
    inbound_line_id: UUID | None = None
    follow_up: FollowUpFilter | None = None
    #: True: the call has a call-back waiting; False: it has none waiting.
    callback_open: bool | None = None


class LeadLensIn(Strict):
    """The Leads table's lens — WHICH ROWS and WHICH COLUMNS — carried in a request BODY.

    It exists because of the one field in it that is personal data. `search` is matched
    against `leads.phone_e164` with a suffix LIKE (`crm.service._lead_scope`), so on a
    GET it is a customer's phone number written into nginx's `combined` access log
    (`$request` is the whole request line), into Cloudflare's edge log, into browser
    history and into the `Referer` of the next navigation. This repository already made
    that judgement twice — `POST /v1/dnc/check` is a POST because "the identifier IS the
    personal data", and SEC-COMP §4 requires a number in the body and never in a URL —
    and the leads screen is the busiest surface in the product to have been left out of
    it (hard rule 6).

    The field NAMES match the query parameters the GET routes take, including the two
    encoded ones (`columns` as a comma-separated string, `f` as `key:value` entries), so
    one parser serves both shapes and the client's lens object does not change form when
    it moves into a body.
    """

    status: str | None = None
    #: The one field that made this a body. Same 60-character bound the GET had.
    search: str | None = Field(None, max_length=60)
    #: The SEMANTIC question — "leads who asked about a 3BHK in Gachibowli" (D-504).
    #:
    #: A SECOND FIELD RATHER THAN A MODE ON `search`, because the two match different
    #: things and a client must be able to combine them: `search` is an exact name or
    #: phone-suffix predicate, `ask` ranks leads by what their captured answers MEAN. One
    #: field with a flag would have made "Priya, who wanted a 3BHK" unaskable.
    #:
    #: It rides in the BODY for `search`'s reason and one of its own: a question typed
    #: about a caller is a fact about that caller, and a URL is a log line, a browser
    #: history entry and the next request's `Referer` (hard rule 6).
    #:
    #: Bounded at `crm/lead_search.MAX_QUESTION_CHARS`: past that a "question" is a paste,
    #: and embedding a paste is a real charge on the client's AI ceiling for a query
    #: nobody meant to run.
    ask: str | None = Field(None, max_length=LEAD_ASK_MAX_CHARS)
    agent_id: UUID | None = None
    assigned_to: UUID | None = None
    #: Comma-separated column keys, in display order. Omit for every column.
    columns: str | None = None
    #: Facet filters as `key:value`, repeated. An unknown key is REFUSED, never dropped —
    #: dropping one would widen the set, which on the export is a mailed contact list.
    f: list[str] = Field(default_factory=list)
    # D-893 F2. Each is a predicate `crm/lens.LeadRowFilters` turns into SQL; the screens,
    # exports, bulk and Pip all read them from here.
    #: When the lead was created, as India days, both ends included.
    created_from: date | None = None
    created_to: date | None = None
    #: When its latest call happened, as India days, both ends included.
    last_call_from: date | None = None
    last_call_to: date | None = None
    #: What its latest call came to.
    last_outcome: OutcomeTag | None = None
    #: Which way its latest call went.
    direction: Literal["inbound", "outbound"] | None = None
    #: False leaves out leads whose latest call was a test call, free-trial or paid.
    test_calls: bool = True
    #: True: a call-back is waiting for it; False: none is.
    callback_open: bool | None = None
    #: Its latest call marked handled (`done`) or not (`not_done`).
    follow_up: FollowUpFilter | None = None
    #: Captured details: each one matches the field's text exactly or contains it.
    captured: list[CapturedFieldFilterIn] = Field(default_factory=list, max_length=5)
    #: Leads one campaign spoke to: any of its calls reached them (D-905). The calls lens
    #: takes the same field (`CallLensIn.campaign_id`).
    campaign_id: UUID | None = None
    #: Leads one inbound line spoke to: any of its calls reached them (D-1006), so "call
    #: them again" from one line's missed calls acts on that line's callers only.
    inbound_line_id: UUID | None = None


class LeadSearchIn(LeadLensIn):
    """The lens plus the page. Export takes no page: it is the whole filtered set."""

    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class LeadListOut(Strict):
    """The Leads table is schema-driven (TRD §7): the columns travel WITH the rows so
    the frontend never hard-codes a client's fields."""

    items: list[LeadOut]
    #: The columns to RENDER, in order — the chooser's resolved answer, and byte-for-byte
    #: the same list `GET /v1/leads/export.csv` writes its header from for the same
    #: query string. It used to be the raw extraction schema while the screen hard-coded
    #: the fixed columns around it and the export hard-coded a different set; those two
    #: lists are now one registry (`crm.columns`).
    columns: list[LeadColumnOut]
    #: Everything the chooser may offer for this agent. `columns` is a subset of it.
    available_columns: list[LeadColumnOut]
    #: Column keys the request ASKED for that this agent's schema no longer has. The
    #: request still succeeds — a stale bookmark or a saved view outliving one schema
    #: edit must degrade to a narrower table, never to a 500 (`crm.columns` cites what
    #: the industry does instead). A dropped FILTER is refused rather than dropped,
    #: because that one widens the set; `crm.routes.get_leads` argues the asymmetry.
    dropped_column_keys: list[str]
    # Rows matching EVERY filter the request sent, `status` included — the denominator
    # in "showing 50 of 140".
    total: int
    limit: int
    offset: int
    # status → count for all six statuses, over the SAME search, agent and ASSIGNEE
    # scope as the page, but NOT narrowed by `status`. (The name predates the assignee
    # filter and is kept — a shipped field name is a contract, and it was already
    # imprecise about `agent_id`; `crm.service._lead_scope` is the definition.) Under a
    # "my leads" chip these are therefore MY leads by stage, which is the only reading
    # that answers the question the screen is asking. The name carries the scope on purpose: the
    # screen renders this as a badge row, and the two wrong readings of an unlabelled
    # `status_counts` are both damaging. Narrowed by status it would be one real number
    # and five zeroes — which is exactly the bug this replaces, where filtering to `hot`
    # told a client "new 0, contacted 0". Widened to the whole account it would be a
    # different population from the rows above it, and would cost a second unfiltered
    # scan on every keystroke of the debounced search.
    #
    # Always all six keys: a status with no leads answers 0 rather than going missing,
    # so the UI never has to tell "none of these" apart from "the server did not say".
    status_counts_matching_search: dict[str, int]
    #: Set only when the request carried `ask`. True means the ranking hit its depth and
    #: there may be matches this search did not look at — the "there may be more" note the
    #: screen must show rather than guess. False on an ordinary filtered page, where
    #: `total` is exact.
    semantic_truncated: bool = False


class LeadUpdateIn(Strict):
    # Statuses are a FIXED enum (D-21): analytics and hot-lead rules key off them, so
    # clients cannot add their own.
    status: LeadStatus | None = None
    #: The status the lead must hold for `status` to apply — the swipe's Undo (D-869). When
    #: the lead holds anything else (a colleague moved it since), 409
    #: `INVALID_STATUS_TRANSITION` and nothing changes. Ignored without `status`.
    expected_status: LeadStatus | None = None
    name: str | None = Field(default=None, max_length=120)
    # THE OWNER, and the one field here where `null` is a value rather than a silence.
    #
    # A PATCH body that omits `assigned_to` means "leave the owner alone"; a body that
    # sends `"assigned_to": null` means "this lead has no owner", which is a real event
    # — the person who owned it left, or handed it back. Pydantic v2 tells the two apart
    # through `model_fields_set`, which holds exactly the fields the request supplied and
    # not the ones that took their default (pydantic.dev/docs/validation/latest/concepts/
    # models — "fields_set"); `crm.routes.patch_lead` reads it. Every other field here is
    # non-nullable in the domain, so `None` can keep meaning "unchanged" for them.
    #
    # A dedicated `PUT /v1/leads/{id}/assignee` was the alternative, and it would have
    # made the null unambiguous without the sentinel. Rejected because it would put TWO
    # routes on "edit this lead" — the status select and the assignee select sit in the
    # same table row, are the same permission, and would otherwise be two mutations, two
    # cache invalidations and two places for the next field to be added wrongly.
    assigned_to: UUID | None = None


# --- bulk actions (SURFACES §2) ------------------------------------------------
#
# The wire half of `crm.service`'s bulk block, which carries the research this shape
# comes from. Two things are worth having in the SCHEMA rather than only in the service:
# the two selection scopes are named in the request AND echoed in the response, and the
# outcome has three buckets rather than two.

#: How many leads one bulk REQUEST moves itself. It bounds `ids` at the wire; a filter
#: matching more runs as an approved plan in the background (D-893: no fixed size), because
#: the status path is one `transition_status` call per lead — bulk and single-lead share
#: ONE discriminator rather than a set-based copy — and a request is no place for thousands.
MAX_BULK_LEADS = 500


class LeadBulkIn(Strict):
    """One bulk action, and the two ways of saying which leads it is about.

    **`scope` is required and has no default**, which is the whole guardrail. A default
    would decide the ambiguous case — page or query — on the caller's behalf, and that
    ambiguity is the defect this field exists to remove; a client that forgets to say
    gets a 422 rather than an action over a set it did not choose.

    The FILTER scope's predicates ride as the same query parameters `GET /v1/leads` and
    `GET /v1/leads/export.csv` take, with the same meanings, so there is one spelling of
    "which rows" across the screen, the file and this — EXCEPT `search`, which is here in
    the body because it matches a phone number and a query string is written to access
    logs, history and referrers (`LeadLensIn` carries the full argument). The lens's
    other members are not personal data and stay where they were.
    """

    scope: Literal["ids", "filter"]
    #: The filter scope's search term. Same 60-character bound the query parameter had.
    search: str | None = Field(None, max_length=60)
    #: The ticked rows, for `scope: "ids"`. Bounded by the same cap the filter scope is
    #: refused at, so neither route into the action can exceed it.
    ids: list[UUID] = Field(default_factory=list, max_length=MAX_BULK_LEADS)
    action: Literal["status", "assign"]
    status: LeadStatus | None = None
    #: The new owner, `null` to unassign. Named `assign_to` and not `assigned_to` on
    #: purpose: `assigned_to` is already a QUERY parameter on this route meaning "leads
    #: owned by this person" (the filter), and one word carrying both "which rows" and
    #: "what to write" is a mistake waiting for its first reviewer.
    assign_to: UUID | None = None
    #: What the screen told the person it was about to change, for `scope: "filter"`.
    #: A filter-scoped batch is confirmed against a count that can move while the dialog
    #: is open — a call lands, a colleague edits a row — and the researched rule is that
    #: the confirmation must describe the set that will actually be acted on. When this
    #: is sent and no longer matches, the action is refused rather than run over a
    #: different set than the one that was agreed to. Omitted = no such claim was made.
    expected_count: int | None = Field(default=None, ge=0)
    #: The filter scope's full lens (D-893): every filter the Leads screen applies, in the
    #: body. When sent, the query-string filters and `search` above are not read.
    lens: LeadLensIn | None = None

    @model_validator(mode="after")
    def _coherent(self) -> LeadBulkIn:
        if self.scope == "ids" and not self.ids:
            raise ValueError("scope 'ids' needs at least one lead id")
        if self.scope == "filter" and self.ids:
            raise ValueError("scope 'filter' takes its rows from the filter, not from ids")
        if self.action == "status" and self.status is None:
            raise ValueError("action 'status' needs a status")
        if self.action == "assign" and "assign_to" not in self.model_fields_set:
            # An ABSENT `assign_to` is not an unassignment — the same distinction
            # `LeadUpdateIn.assigned_to` makes, and the one a bulk action can least
            # afford to get wrong: it would clear the owner of every lead in the batch.
            raise ValueError("action 'assign' needs assign_to (send null to unassign)")
        return self


class LeadBulkFailureOut(Strict):
    """One lead the action did not move, named and explained.

    `(rule, reason)` is this API's established pair for a refusal — `BlockerOut`,
    `CallLeadOut.blocked_rule`/`blocked_reason`, `DispatchDecision` — so a client that
    already renders one of those renders this. `lead_id` and nothing else identifies the
    row: the response must be safe to log and to put in an audit summary (hard rule 6).
    """

    lead_id: UUID
    rule: str
    reason: str


class LeadBulkOut(Strict):
    """What the action DID — the three buckets, and which set it ran over.

    `scope` and `action` are echoed so the sentence on screen ("Moved 47 of the 1,240
    leads matching these filters") is built from the server's answer rather than from
    what the screen believed it had asked for.

    `changed + unchanged + len(failures) == requested`, always. `unchanged` is a success:
    a lead already in the target state is the caller's intent already satisfied (D-65,
    `db/transition.py`), and reporting it as a failure would make the most ordinary bulk
    outcome — re-running an action over a set that partly overlaps the last one — look
    like an incident.
    """

    action: Literal["status", "assign"]
    scope: Literal["ids", "filter"]
    requested: int
    changed: int
    unchanged: int
    #: Empty on a clean run. NEVER omitted and never summarised into a count alone: the
    #: client has to be able to see which rows were left behind, which is the difference
    #: between a partial success and a green tick over one.
    failures: list[LeadBulkFailureOut] = Field(default_factory=list)
    #: Set when the filter matched more than one request can move at once (D-893): the
    #: change runs as an approved plan in the background, and `GET /v1/copilot/plans/
    #: {plan_id}` reads its progress. `changed` and `unchanged` are then 0 until it finishes.
    plan_id: UUID | None = None


# --- saved views (SURFACES §2: "named filter+column combinations per user") ----

#: How many views one person may keep on one account. A named lens is a small thing and
#: fifty of them is already a list nobody scans; the cap exists so an automated client
#: cannot make an unbounded table out of per-user UI state.
MAX_SAVED_VIEWS_PER_USER = 50

#: Facet keys one view may pin, and values per key. Both bound the WHERE clause a single
#: saved view can generate — `crm.service._lead_scope` emits one `= ANY` per key.
MAX_VIEW_FILTER_KEYS = 10
MAX_VIEW_FILTER_VALUES = 25

#: The longest rolling range a view may keep: a year and a day, so "the last 365 days"
#: across a leap day still fits.
MAX_VIEW_LAST_DAYS = 366


class ViewDaysIn(Strict):
    """A saved view's range of India days: fixed (`from_day`..`to_day`, both included), or
    `last_days` counted back from the day the view is read, so a view saved as "the last 7
    days" still means the last 7 days next month.

    `last_days` wins: a rolling range is stored without `from_day`/`to_day`, and a read
    answers it with the days it means today (`crm.saved_views`), so the screen can show and
    apply concrete days and send the same object back unchanged.
    """

    from_day: date | None = None
    to_day: date | None = None
    last_days: int | None = Field(default=None, ge=1, le=MAX_VIEW_LAST_DAYS)

    @model_validator(mode="after")
    def _one_form(self) -> ViewDaysIn:
        if self.last_days is not None:
            self.from_day = None
            self.to_day = None
            return self
        if self.from_day is None and self.to_day is None:
            raise ValueError("a date range needs a start, an end or last_days")
        if self.from_day is not None and self.to_day is not None and self.to_day < self.from_day:
            raise ValueError("the date range ends before it starts")
        return self

    def days(self, today: date) -> tuple[date | None, date | None]:
        """The India days this range covers when read on `today`."""
        if self.last_days is not None:
            return today - timedelta(days=self.last_days - 1), today
        return self.from_day, self.to_day

    def resolved(self, today: date) -> ViewDaysIn:
        """This range with `from_day`/`to_day` filled in for `today`; `last_days` kept."""
        start, end = self.days(today)
        return ViewDaysIn.model_construct(from_day=start, to_day=end, last_days=self.last_days)


class SavedViewFilters(Strict):
    """What a saved view narrows the table to.

    **`search` is deliberately not a field.** A saved view is a named LENS — a stage, a
    set of facet values, an agent — and the search box is a transient lookup, not a lens.
    Storing one would also put a phone SUFFIX (what the box accepts) into a durable row
    for no product gain, which is a hard-rule-6 surface bought for nothing.

    **`assigned_to_me` is a boolean, not a user id.** Views are private to one user
    (see `SavedViewOut`), so the only owner a view can usefully pin is its own reader —
    and a stored uuid would be a dangling pointer the day that colleague leaves, where a
    boolean is resolved fresh against the caller on every read.
    """

    status: LeadStatus | None = None
    agent_id: UUID | None = None
    assigned_to_me: bool = False
    #: extraction-schema key → the values selected under it. OR within a key, AND across
    #: keys — the researched faceted-search semantic (`crm.service._lead_scope`).
    fields: dict[str, list[str]] = Field(default_factory=dict)
    # The rest of the lead lens (`LeadLensIn`, D-893 F2), so applying a view puts back every
    # filter it was saved with. Views saved before these existed read as their defaults.
    created: ViewDaysIn | None = None
    last_call: ViewDaysIn | None = None
    last_outcome: OutcomeTag | None = None
    direction: Literal["inbound", "outbound"] | None = None
    test_calls: bool = True
    callback_open: bool | None = None
    follow_up: FollowUpFilter | None = None
    captured: list[CapturedFieldFilterIn] = Field(default_factory=list, max_length=5)

    def lens(self, today: date) -> LeadLensIn:
        """The lead lens this view selects when read on `today` (search, question, owner and
        columns are the reader's; `assigned_to_me` is resolved by the caller)."""
        created_from, created_to = self.created.days(today) if self.created else (None, None)
        call_from, call_to = self.last_call.days(today) if self.last_call else (None, None)
        return LeadLensIn(
            status=self.status,
            agent_id=self.agent_id,
            f=[f"{key}:{value}" for key, values in self.fields.items() for value in values],
            created_from=created_from,
            created_to=created_to,
            last_call_from=call_from,
            last_call_to=call_to,
            last_outcome=self.last_outcome,
            direction=self.direction,
            test_calls=self.test_calls,
            callback_open=self.callback_open,
            follow_up=self.follow_up,
            captured=list(self.captured),
        )

    @field_validator("fields")
    @classmethod
    def _bounded(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        if len(v) > MAX_VIEW_FILTER_KEYS:
            raise ValueError(f"a view may filter on at most {MAX_VIEW_FILTER_KEYS} fields")
        for key, values in v.items():
            # The extraction-schema key grammar (`whyb_shared.extraction`). Checked
            # here as well as against the live schema at read time, because this is what
            # lands in the DB and the live check is what a schema edit invalidates.
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key):
                raise ValueError(f"{key!r} is not an extraction field key")
            if not values:
                raise ValueError(f"{key!r} selects no values; drop the key instead")
            if len(values) > MAX_VIEW_FILTER_VALUES:
                raise ValueError(f"{key!r} selects more than {MAX_VIEW_FILTER_VALUES} values")
        return v


#: A saved view's name, trimmed BEFORE the length check: a name of spaces passed
#: `min_length=1`, was stripped to "" by the service, broke the table's CHECK, and came
#: back as "you already have a view called “”" (409) instead of a 422.
ViewName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class SavedViewIn(Strict):
    name: ViewName
    filters: SavedViewFilters = Field(default_factory=SavedViewFilters)
    #: Column keys in the order the chooser left them. `null` = "whatever this agent
    #: has", which keeps a view useful when the capture list grows.
    columns: list[str] | None = Field(default=None, max_length=40)


class SavedViewUpdateIn(Strict):
    """Rename, or re-pin. Every field optional; an omitted one is left alone.

    `columns` cannot be cleared back to `null` through this route — sending `null` means
    "leave the columns alone", the same silence every other field here means. Clearing
    is `columns: []`, which `crm.saved_views` stores as "no choice made". Two spellings
    of "unset" on one field is how the assignee sentinel next door earned its comment,
    and this field does not need the ambiguity: an empty selection has no other meaning.
    """

    name: ViewName | None = None
    filters: SavedViewFilters | None = None
    columns: list[str] | None = Field(default=None, max_length=40)


class SavedViewOut(Strict):
    """One saved view, RESOLVED against the agent's current extraction schema.

    **Private to its author.** Shared views are a separate slice with a separate
    question (who may edit a view three colleagues rely on), and the industry default
    for a saved view is private-unless-published — Tableau and SeaTable both create
    private and require an explicit act to share. Private-first is also the only choice
    that cannot leak: this table holds no shared row to get the permission wrong on.

    **`stale_*` is the graceful degradation.** A view pinned to a field an admin later
    removed from the capture list is not an error — the reader gets the view with the
    dead references REMOVED and named here, so the screen can say "this view also
    filtered on Budget, which your capture list no longer has" instead of 500ing or
    silently returning a different set of rows. Jira's answer to the same event is a
    broken filter and an integrity checker; this is cheaper and kinder.
    """

    id: UUID
    name: str
    filters: SavedViewFilters
    columns: list[str] | None
    #: Facet keys this view pinned that the agent's schema no longer declares. Already
    #: removed from `filters` above — reported so the removal is visible, never silent,
    #: because a silently dropped filter WIDENS the set the client is looking at.
    stale_filter_keys: list[str]
    #: Column keys this view pinned that no longer exist. Already removed from `columns`.
    stale_column_keys: list[str]
    created_at: datetime
    updated_at: datetime


class SavedViewListOut(Strict):
    items: list[SavedViewOut]


class ExportDownloadIn(Strict):
    #: From Pip's confirmed `leads_export` / `calls_export` (`crm/export_tickets.py`).
    ticket: str = Field(min_length=16, max_length=64)


class CallViewFilters(Strict):
    """What a saved view of the Calls screen narrows the log to: the call lens
    (`CallLensIn`) with its days as a `ViewDaysIn`, so a rolling range stays rolling."""

    status: str | None = Field(default=None, max_length=32)
    agent_id: UUID | None = None
    outcome: OutcomeTag | None = None
    direction: Literal["inbound", "outbound"] | None = None
    when: ViewDaysIn | None = None
    test_calls: bool = True
    campaign_id: UUID | None = None
    inbound_line_id: UUID | None = None
    follow_up: FollowUpFilter | None = None
    callback_open: bool | None = None

    def lens(self, today: date) -> CallLensIn:
        """The call lens this view selects when read on `today`."""
        start, end = self.when.days(today) if self.when else (None, None)
        return CallLensIn(
            status=self.status,
            agent_id=self.agent_id,
            outcome=self.outcome,
            direction=self.direction,
            from_day=start,
            to_day=end,
            test_calls=self.test_calls,
            campaign_id=self.campaign_id,
            inbound_line_id=self.inbound_line_id,
            follow_up=self.follow_up,
            callback_open=self.callback_open,
        )


class CallSavedViewIn(Strict):
    name: ViewName
    filters: CallViewFilters = Field(default_factory=CallViewFilters)


class CallSavedViewUpdateIn(Strict):
    """Rename or re-pin; an omitted field is left alone."""

    name: ViewName | None = None
    filters: CallViewFilters | None = None


class CallSavedViewOut(Strict):
    """One saved view of the Calls screen, private to its author like a leads view. A
    rolling `when` comes back with the days it covers today."""

    id: UUID
    name: str
    filters: CallViewFilters
    created_at: datetime
    updated_at: datetime


class CallSavedViewListOut(Strict):
    items: list[CallSavedViewOut]


class TimelineNoteOut(Strict):
    """The words of a note a person left, on the timeline row that records it (W7.2).

    The person's own text for their own team, shown in full on their own console the way
    the lead's name is. `author_user_id` is what lets the screen offer Edit to its writer.
    """

    id: UUID
    body: str
    #: The CAS token an edit sends back as `expected_version`.
    version: int
    author_user_id: UUID | None = None
    edited_at: datetime | None = None


class LeadTimelineEventOut(Strict):
    """One line of a lead's history, PROJECTED — never `lead_events.payload` itself.

    `lead_events.payload` is JSONB written by six producers in three deployables
    (`crm.service.update_lead`, `ingest.service._timeline`, `workers.pipeline`,
    `workers.notifications`, and two paths in `workers.whatsapp`), with no schema
    between them and the column. Every one of them was read before this model was
    written, and today every one of them stores ids, authored rule/reason codes,
    booleans and counters — no phone number, no transcript text, no extraction payload
    (`crm.service.lead_timeline` records the audit key by key).

    That is a fact about today's writers, not a property of the column, and hard rules 5
    and 6 have to survive the seventh producer. So the read PROJECTS: the service builds
    every field below from a whitelist of keys, and a key nothing here names cannot
    reach a browser however it got into the row. The blob is never serialized, which is
    also why this model needs no `ACKNOWLEDGED_PASSTHROUGH` entry in
    `scripts/check_redaction_exposure.py` — there is no free-form dict to acknowledge.
    """

    id: UUID
    # A STRING, not a `Literal` of the five values `crm.models.LEAD_EVENT_TYPES` allows.
    # The database CHECK is the enum's home, and a build older than the database it is
    # talking to would otherwise 500 on `extra="forbid"` and take a client's whole
    # history off the screen rather than one unfamiliar row. The screen reads this
    # through `lookup` with a visible fallback — the same call the call-detail transcript
    # makes for `speaker`, and for the same reason.
    type: str
    occurred_at: datetime
    # "system" when the platform did it (a call landed, an alert went out), "member"
    # when a person did. The two are told apart HERE rather than by the screen sniffing
    # `actor_name`, because "a colleague we can no longer name" and "the platform" are
    # different sentences and both would otherwise render as an absent name.
    actor_kind: Literal["system", "member"]
    # The member's own name. None for a system event, and None for a member this tenant
    # can no longer name (removed, deactivated, or — see `LeadOut.assigned_to_name` —
    # never theirs to begin with). Resolved through `memberships`, so RLS decides.
    actor_name: str | None = None
    # Client-safe prose, composed by the service from the whitelist. Same doctrine as
    # `AttentionItemOut.title`/`detail`, which already projects rows from this table.
    title: str
    detail: str | None = None
    # The call this line is about, when there is one, so the screen can link to it.
    # OUR id — never the engine's handle, which is a vendor identifier (hard rule 2).
    call_id: UUID | None = None
    #: A call event's key moments, redacted, so the lead page can open the call at each
    #: one. Empty for every other event and for a call with none. Required on the wire so
    #: the generated type is not optional.
    moments: list[CallMomentOut]
    #: A person's note: its words, read from `lead_notes`. None for every other row, and
    #: for a note since removed (the row's title then says so).
    note: TimelineNoteOut | None = None


#: A note's words: trimmed, never empty, at most `crm.models.LEAD_NOTE_MAX_CHARS`.
NoteBody = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class LeadNoteIn(Strict):
    body: NoteBody
    #: The call the note is written from, which must be one of this lead's calls.
    call_id: UUID | None = None


class LeadNoteEditIn(Strict):
    body: NoteBody
    #: The `version` the editor read; a note changed since is refused with 409.
    expected_version: int = Field(ge=1)


class LeadNoteOut(Strict):
    id: UUID
    lead_id: UUID
    call_id: UUID | None = None
    author_user_id: UUID | None = None
    #: The writer's name while they are on this account; None for an operator or a person
    #: who has left.
    author_name: str | None = None
    body: str
    version: int
    created_at: datetime
    edited_at: datetime | None = None


class CallNotesOut(Strict):
    """The notes written from one call, oldest first; `total` is all of them."""

    items: list[LeadNoteOut]
    total: int
    limit: int


class FindIn(Strict):
    """The console's Find box. A POST body, because the term can be a phone number."""

    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    #: How many people, calls and screens each.
    limit: int = Field(default=8, ge=1, le=20)


class FindPersonOut(Strict):
    lead_id: UUID
    name: str | None = None
    #: The last four digits only; the full number is on the person's own page.
    phone_last4: str
    status: LeadStatus


class FindCallOut(Strict):
    call_id: UUID
    lead_id: UUID
    name: str | None = None
    phone_last4: str
    direction: str
    at: datetime
    outcome_tag: CallOutcome | None = None
    business_outcome_label: str | None = None
    headline: str | None = None


class FindScreenOut(Strict):
    #: The route template, `{slug}` unfilled, as `copilot/screens.py` and `clientNav.ts`
    #: spell it.
    route: str
    name: str
    group: str | None = None


class FindOut(Strict):
    people: list[FindPersonOut]
    calls: list[FindCallOut]
    screens: list[FindScreenOut]
    #: False for a role that may not read calls; the screen then says nothing about calls.
    calls_shown: bool


class LeadTimelineOut(Strict):
    """A page of a lead's history, newest first.

    `total` is the size of the SET, counted with `count(*) OVER ()` in the same pass as
    the rows — never `len(items)`, which is the size of the page (BUILD-LOG §52, and
    `AttentionOut` makes the identical distinction in the identical words).
    """

    items: list[LeadTimelineEventOut]
    total: int
    limit: int
    offset: int


class CallLeadOut(Strict):
    status: Literal["queued", "blocked"]
    call_handle: str | None = None
    #: Our call row, once one was reserved (`GET /v1/calls/{id}`, `GET /v1/calls/live`).
    call_id: UUID | None = None
    blocked_reason: str | None = None
    blocked_rule: str | None = None


class CallbackOut(Strict):
    """D-21 M2. `eligible` is a first-class answer, not an error: the call detail
    screen renders the button disabled with `blocked_reason` rather than hiding it,
    which is what SURFACES §2b asks of every gated action."""

    status: Literal["queued", "blocked"]
    call_handle: str | None = None
    #: Our call row, once one was reserved (`GET /v1/calls/{id}`, `GET /v1/calls/live`).
    call_id: UUID | None = None
    blocked_reason: str | None = None
    blocked_rule: str | None = None
    follow_up_number: int | None = None


class CallbackEligibilityOut(Strict):
    eligible: bool
    reason: str | None = None
    rule: str | None = None
    follow_up_number: int | None = None
    #: When `rule` is `calling_hours`: the next instant a call may be placed (timestamptz;
    #: show it in IST). NULL otherwise.
    opens_at: datetime | None = None


class DashboardDayOut(Strict):
    """One IST calendar day of the dashboard's 7-day call chart.

    **The four class counts PARTITION `calls.status`** — every value the CHECK
    constraint allows (`crm.models.CALL_STATUSES`) belongs to exactly one of them, so
    `completed + no_answer + failed + in_flight == total` on every bucket and an owner
    can check the arithmetic against the bar they are looking at.
    `tests/dashboard_daily_test.py` pins both halves of that claim: the partition
    against the constraint's own tuple, and the sum against real rows.

    The grouping is the one the product already uses. `CALL_STATUS_STYLES` in
    apps/web/src/components/ui.tsx already paints these exact sets in these exact
    colours, so a bar and a status badge on the same screen never disagree about what a
    call was:

    - `completed` (green) — the one status that means a conversation happened.
    - `no_answer` (amber) — `no_answer`, `busy`, `voicemail`. Three ways a dial reaches
      the network and not a person. Deliberately NOT folded into `failed`: nothing
      malfunctioned, and the owner's next move ("ring them back") is a different move
      from the one a failure calls for.
    - `failed` (red) — the dial itself broke. Ours to fix, not the callee's.
    - `in_flight` — `queued`, `ringing`, `in_progress`. Not an outcome YET, and a
      FOURTH field rather than a silent omission: today's bar always carries some, and
      a reader seeing three bands add to less than `total` cannot tell a live call from
      a dropped row. The chart draws three bands and may show this one as the gap.

    No status is dropped. A ninth one added to `CALL_STATUSES` without a class here
    fails the partition test rather than quietly unbalancing every bucket.
    """

    # The IST calendar day — not UTC, and not the browser's zone. Serialized `YYYY-MM-DD`
    # and meant to be rendered verbatim: re-parsing it as an instant in a client-side
    # timezone is how "Tuesday" becomes "Monday" for a reader in London.
    ist_date: date
    # Calls that STARTED on this day. A row with a NULL `started_at` was never dialled,
    # so it has no calendar day and appears in no bucket.
    total: int
    completed: int
    no_answer: int
    failed: int
    in_flight: int


class DashboardOut(Strict):
    calls_today: int
    calls_7d: int
    #: People who became a lead in the window (`crm/lead_definition`), not everyone called.
    leads_new_7d: int
    hot_leads_open: int
    # The same two counts over the 7 days BEFORE the window above (days 8 to 14 back), so
    # the screen can say "12 more than the week before" without a second request. Same
    # rolling definition as `calls_7d`/`leads_new_7d`, one week earlier.
    calls_prev_7d: int
    leads_new_prev_7d: int
    # How `calls_7d` ended, over the SAME rolling window and in the chart's classes
    # (`service.DAILY_CALL_CLASSES`): connected is `completed`; not connected is the
    # `no_answer` and `failed` classes. Calls still in flight are in neither, so the two do
    # not always sum to `calls_7d`. Summing `daily_7d` instead would mix the rolling window
    # with seven IST calendar days and could show more connected calls than calls.
    calls_connected_7d: int
    calls_not_connected_7d: int
    # THE WINDOW IS IN THE NAME, like every other bounded number on this model (D-215).
    #
    # This shipped as `avg_duration_s` and was the only tile here with no time bound at
    # all — the mean of every completed call the account has ever made, on a polled
    # endpoint, over a table nothing deletes from. It was the one field whose name did
    # not say its window because it did not have one.
    #
    # Renamed rather than quietly re-scoped: the number a client reads changes, and a
    # field that keeps its name while changing its meaning is the version of this fix
    # that costs somebody a support call. `PerformanceOut.avg_duration_s` keeps ITS name
    # because its window is a field on the same response (`days`), which is the other
    # honest way to say it.
    #
    # None, never 0, when no completed call fell inside the window: "no calls to measure"
    # and "the calls averaged nothing" are different facts, the same rule
    # `PerformanceOut.connect_rate_pct` follows.
    avg_duration_s_7d: int | None = None
    sentiment_split: dict[str, int] = Field(default_factory=dict)
    outcome_split: dict[str, int] = Field(default_factory=dict)
    after_hours_captured_7d: int = 0
    # WHICH definition of "after hours" produced the number above. `business_hours` =
    # this client's own recorded opening times; `default_window` = the 09:00-21:00 IST
    # fallback used while no agent has any hours recorded.
    #
    # It is a field rather than a comment because the two are not the same claim. The
    # fallback is a guess that is wrong in both directions — it undercounts the
    # late-night clinic and overcounts the salon that closes on Sundays — and a tile
    # that renders "14 captured after hours" identically from a guess and from a fact
    # invites a client to trust a number we did not earn. The UI can now say which one
    # it is holding, and prompt for the intake that turns the guess into the fact.
    after_hours_basis: Literal["business_hours", "default_window"] = "default_window"
    # Client-facing spend is INR NUMERIC, never a float (hard rule 7).
    #
    # NOT nullable, and no default. It was `Decimal | None = None` while the dashboard
    # read `spend_state` directly and a tenant with no row that month produced nothing
    # to send. `read_spend_counters` closed that: an absent OR month-stale row answers
    # `NO_SPEND_THIS_MONTH` — a real, correct zero — so the null arm became a state the
    # server can no longer be in, and a nullable field the server never nulls is a
    # branch every consumer must write and no test can ever reach. Zero minutes and
    # "we could not say" are different facts; this field now only ever carries the
    # first, and the second would have to be modelled deliberately if it returns.
    minutes_used_month: Decimal
    # The stacked bar chart: the last 7 IST calendar days, OLDEST FIRST, ending today.
    #
    # ALWAYS exactly 7 entries. A day with no calls answers zero rather than going
    # missing — the same rule `PerformanceOut.busiest_hours_ist` follows with its 24
    # hours, and for the same reason: a chart that omits its silent buckets reads as
    # data loss, and the UI must never have to tell "no calls that day" apart from "the
    # server did not say". The zero-fill is the server's job, not the chart's, because
    # only the server knows which seven days it meant.
    #
    # No default: `dashboard()` always emits all seven, so an empty list is a bug that
    # should surface loudly here rather than render as a week of flat bars.
    #
    # These bars do NOT sum to `calls_7d`, and that is not a defect in either. `calls_7d`
    # is a rolling 168 hours back from this instant; this is seven IST calendar days
    # ending tonight, so it holds today's part-day and reaches further back than the
    # rolling window on every day but one. Two different questions — "how busy has the
    # last week been" and "what did each day look like" — and a chart that had to agree
    # with a headline number would have to lie about one of them.
    daily_7d: list[DashboardDayOut]
    # The free-trial card, carried here so it renders with the rest of the dashboard
    # rather than after a second round trip to `GET /v1/trial` (D-787). The same builder
    # serves both. Null only for a reader without `org:read`, which that route requires.
    trial: TrialPanelOut | None = None


# --- panels that used to answer `dict[str, Any]` --------------------------------
#
# These three returned an untyped dict, which meant OpenAPI advertised
# `additionalProperties: true` with no properties at all. Two things followed, and the
# second is the one that mattered: the frontend hand-wrote its own interfaces (free to
# drift), and `scripts/check_redaction_exposure.py` — which reads response MODELS — had
# nothing to read, so a field that later carried a raw phone or a transcript line would
# have shipped past the guardrail green. Every field below is declared, so it is now
# inspectable; none is a free-form dict, so none needs an ACKNOWLEDGED_PASSTHROUGH entry.
#
# No field carries a default: the services always emit every key, so a missing one is a
# bug that should surface as a loud 500 rather than a silently invented value.


class PerformanceFunnelOut(Strict):
    """Calls → connected conversations → LEADS that moved past `new` (crm/performance.py
    states each definition; `qualified` is lead-level on purpose)."""

    calls: int
    connected: int
    qualified: int


class PerformanceOutcomeOut(Strict):
    #: The business outcome's label, or the platform outcome word (`source` says which).
    key: str
    source: Literal["business", "platform"]
    calls: int


class PerformanceOut(Strict):
    days: int
    funnel: PerformanceFunnelOut
    # None, never 0, when the denominator is zero: "0% connected" and "no calls yet"
    # are different facts and the screen must keep them apart.
    connect_rate_pct: int | None
    qualify_rate_pct: int | None
    inbound: int
    outbound: int
    avg_duration_s: int | None
    # Outcome tag, or the bare status when a call was never tagged → count. Typed
    # VALUES, so this is a map and not the free-form passthrough the redaction
    # guardrail has to be told about.
    outcomes: dict[str, int]
    #: The same calls by the business's own outcome label, most calls first; a call with no
    #: business outcome counts under its platform word (`source` "platform").
    business_outcomes: list[PerformanceOutcomeOut]
    # Always exactly 24 buckets, index = IST hour; silent hours are 0, not absent.
    busiest_hours_ist: list[int]


#: `inbound_stopped` is the one member that is a STATE rather than an event (8 Sep 2026):
#: the other four are things that happened in the last fortnight, this one is true right
#: now and stops being true the moment the client tops up. It earns its place in the same
#: queue because the queue's promise is "everything this platform refuses to do quietly",
#: and a phone that has stopped being answered is the loudest refusal we make.
AttentionKind = Literal[
    "lead_blocked",
    "delivery_failed",
    "campaign_stalled",
    "kb_rejected",
    "inbound_stopped",
    "action_broken",
    "lead_hot",
    # L3-03: a call that ended asking the business to act, not yet marked handled.
    "call_needs_you",
    "call_failed",
    "credit_low",
    "forwarded_line_quiet",
    "caller_memory_paused",
    # D-943: a customer data request near or past its 90-day deadline (a LIVE state).
    "rights_request_due",
]


class AttentionItemOut(Strict):
    """One thing the platform refused to do quietly (crm/attention.py).

    `title` and `detail` are already client-safe prose composed by us — never a vendor
    string and never transcript text. A blocked lead is named by its captured lead NAME,
    falling back to its number in full, because "ring this person" is the action the row
    exists to prompt (D-436).
    """

    kind: AttentionKind
    id: str
    title: str
    detail: str
    # The machine name of the rule that fired ("dnc"), or the campaign status for a
    # stalled campaign. None for the sources that have no rule (deliveries, knowledge).
    rule: str | None
    occurred_at: datetime
    # Realm-relative link to the screen where the fix lives, e.g. "/leads".
    href: str | None


class AttentionOut(Strict):
    """The queue, and the two numbers that say what it is a page OF.

    `counts` and `total` are counted SEPARATELY from the rows (crm/attention.py argues
    it, and `LeadListOut.status_counts_matching_search` above is the same decision on the
    leads table). They are the size of the set, never the size of the page: `items` is
    capped at the request's `limit` and these are not, so `total > len(items)` is the
    normal state of a busy account and the screen says so in words. The bug this
    replaces capped each of the four sources at 25 and then counted what came back, so a
    client with 40 blocked leads read 25 — on the badge, in the nav bell, and in the "of
    M" the shortfall sentence divides by.
    """

    # Everything the four sources match, inside the queue's 14-day window. The nav bell
    # renders this, so it is the number an owner sees most often.
    total: int
    # kind → count, for the summary chips. Only the kinds present appear: absent means
    # genuinely zero, which is what lets the screen skip a chip rather than draw "0".
    counts: dict[str, int]
    # The newest `limit` across all four sources. Truly the newest: each source is
    # fetched to the merged limit, so nothing older is shown above something newer.
    items: list[AttentionItemOut]


class UsageTrialOut(Strict):
    """Whether this client's calling is on us, and until when (D-536).

    The CLIENT's view of a trial. It carries no cost figure of any kind — what this trial
    costs WHYB Voice is our supplier price and lives on the operator's own read
    (`billing/trial_routes.TrialStatusOut.cost_to_us_inr`); what the client is being given
    is `trial_absorbed_inr` beside this block, at their own rate.
    """

    active: bool
    #: Whole days left, rounded UP, or null once it is over. Four hours left reads "1 day":
    #: rounding down would tell somebody with a working service that it had stopped.
    days_remaining: int | None
    #: When it runs out. Null once it has.
    ends_at: datetime | None


class UsagePanelOut(Strict):
    """GET /v1/usage — this month's usage and what it costs (SURFACES §2b).

    **Every money field is a STRING.** The values are `Decimal` all the way through
    billing (hard rule 7) and the route stringifies them at the boundary, because a
    JSON float cannot hold a rupee amount exactly. They must stay strings to the
    screen; `Number()` on INR is how ₹10,159.00 becomes ₹10,158.999999999998.

    Our supplier cost (`unit_cost_paid`) is deliberately absent — that is the admin
    margin panel, and a client who can see it is a client negotiating against it.
    """

    month: str
    minutes_used: str
    calls: int
    included_minutes: int
    overage_minutes: str
    # The two overage-rate rungs the overage was split across — the plan's
    # `overage_rate` and `overage_rate_second` slots, NOT voice qualities. They add to
    # `overage_minutes` exactly, so an owner can check the arithmetic.
    overage_minutes_base_rung: str
    overage_minutes_second_rung: str
    overage_cost_inr: str
    # The rate the overage was actually priced at, published so the invoice does not
    # re-read `plans` and risk quoting a different row.
    overage_rate_inr: str
    # The second rung's rate, or None when this plan quotes no separate one — in which
    # case BOTH rungs above were priced at `overage_rate_inr`. None rather than a repeat
    # of the base rate, because "one rate" and "two rates that happen to be equal" are
    # different plans and the screen says different things about them.
    overage_rate_second_inr: str | None
    # ⚠ DEPRECATED, STEP 1 OF TWO (hard rule 8, D-558). The three fields above replace
    # these three; `premium`/`value` named a voice quality that never chose the rung.
    # They carry the IDENTICAL figures — `billing/service.usage_summary` emits each pair
    # from one expression — so no consumer breaks while it moves. The console prefers the
    # new names and falls back to these, which is what lets an older bundle keep working
    # against a newer API and vice versa; STEP 2 deletes these three fields, their
    # `deprecated` marks, and that fallback together.
    #
    # Marked with `json_schema_extra` rather than Pydantic's own `deprecated=`, and that
    # is not a style choice: `deprecated=` emits a runtime DeprecationWarning on every
    # ATTRIBUTE ACCESS, and FastAPI serialises this model by reading every field on every
    # request — so the correct wire annotation would have put a warning in the log of a
    # path hard rule 6 already keeps quiet, on a response nobody has done anything wrong
    # to ask for. The generated OpenAPI carries `deprecated: true` either way.
    overage_minutes_premium: str = Field(
        description=(
            "DEPRECATED — renamed to `overage_minutes_base_rung`, which carries the "
            "identical figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    overage_minutes_value: str = Field(
        description=(
            "DEPRECATED — renamed to `overage_minutes_second_rung`, which carries the "
            "identical figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    overage_rate_value_inr: str | None = Field(
        description=(
            "DEPRECATED — renamed to `overage_rate_second_inr`, which carries the "
            "identical figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    # THE LANGUAGE-MODEL SURCHARGE (D-455) — what this month's calling cost EXTRA because
    # the client chose a dearer AI model, and at what rate. Three figures that check
    # against each other by hand: `llm_surcharge_inr` is `llm_surcharge_minutes` x
    # `llm_surcharge_rate_inr`, and the minutes are a part of `minutes_used`.
    #
    # The rate is None exactly when the plan quotes no surcharge — in which case the total
    # is ₹0.00 because there is nothing to charge, not because nothing was upgraded. It is
    # published as a RATE (unrounded, `rate_to_display`) for the reason `overage_rate_inr`
    # is: the invoice re-prices from it and the line has to multiply out.
    llm_surcharge_rate_inr: str | None
    llm_surcharge_minutes: str
    llm_surcharge_inr: str
    # WHICH tiers the client chose, so the screen can name the cause of the number rather
    # than only its size — tier words, never model ids (D-680). Empty when nothing this
    # month carried a surcharge.
    llm_surcharge_tiers: list[str]
    # None until the client has a plan row with a fee (mid-onboarding is a real state).
    monthly_fee_inr: str | None
    # WHAT THIS MONTH COSTS IN TOTAL — the retainer plus the calling, summed by the SERVER.
    #
    # The three components above are published so a client can check the arithmetic; this
    # is published so no screen has to do it. Adding rupees in a browser means `Number()`
    # on an exact decimal string, or a hand-written paise routine per screen — and this
    # panel feeds two of them (the usage page and the dashboard's money tile), which is
    # where one month grows two answers. `billing.service.month_charges_inr` is the single
    # expression, and the admin margin panel books the same value as revenue.
    #
    # NOT the same field as `spend_used_inr`, which is what has been METERED so far and on
    # an open month carries no retainer at all.
    month_charges_inr: str
    cap_minutes: int | None
    # WHAT REMAINS OF THE PLAN'S INCLUDED MINUTES — ONE MEANING, NOT TWO (D-547).
    #
    # This field used to be the cap remainder for a managed plan AND the wallet balance
    # divided by the live list rate for a prepaid one, which forced the browser to branch
    # on `plan_tier` to know which quantity it had been handed
    # (`apps/web/src/app/c/[slug]/billing/UsageTab.tsx`) — a decision the server had
    # already made and then thrown away. The prepaid half is also no longer answerable
    # this way: a minute costs what the LOT it is spent from was sold at, so one balance
    # over one live rate is wrong for every client who bought at a rate the card no longer
    # offers, and the honest prepaid runway is a PAIR of figures, one per voice quality
    # (`billing/wallet.tier_minutes`, published by `GET /v1/billing/wallet/lots`).
    #
    # So: the cap remainder, or `None` when this account has no cap to remain under — a
    # prepaid wallet, a plan with no included minutes, or a live trial. `0` means the cap
    # is spent (or a spend cap has stopped dialling), never "we cannot say".
    minutes_left: int | None
    capped: bool
    spend_used_inr: str
    plan_tier: str
    # Credits only mean something for the self-serve motion (D-34); None for a managed
    # client, whose ₹0 wallet would otherwise invite a support ticket.
    credit_balance_inr: str | None
    # IS THIS PERIOD ON US (D-536)? Always present — `active: false` for every account that
    # has never had a trial — because a key that appears and disappears is a key a screen
    # forgets to handle, and this one decides how the two money figures above are read.
    #
    # While it is active, `month_charges_inr` and `spend_used_inr` are BOTH ₹0.00 and that
    # is not a bug in the meter: every minute was recorded, and the window this panel counts
    # over starts at the trial's own start, so everything in it was free when it happened.
    # `trial_absorbed_inr` is what those same minutes WOULD have cost at this client's own
    # rate — published so the screen can say what the service is worth rather than leaving a
    # month of work reading as nothing.
    trial: UsageTrialOut
    trial_absorbed_inr: str
    # WHAT EACH VOICE COST THIS MONTH (D-547). The minutes add to `minutes_used` and the
    # charges are the rupees actually taken off the wallet — read from the lot splits the
    # `usage` rows carry, so the panel and the ledger cannot disagree about a month.
    #
    # **THE FIELD NAMES NAME THE VENDOR AND THE `*_label` FIELDS NAME THE PRODUCT.** They
    # answer different questions: `clear_charges_inr` is what an auditor reconciles
    # against a vendor invoice, and no client-facing surface names a vendor as a tier
    # (founder, 7 Sep 2026) — the client reads "Clear" and "Studio". The label is SENT
    # rather than held in the browser for the reason every money figure here is: a second
    # copy in TypeScript is how the two drift and a client meets both names.
    #
    # Both tiers are always present, at "0.00" where nothing was spoken, and both are
    # "0.00" for a MANAGED client, who is invoiced against a retainer and whose calls take
    # no wallet debit at all. That is not a gap; it is the same answer
    # `credit_balance_inr` gives them.
    clear_minutes: str
    clear_charges_inr: str
    clear_label: str
    studio_minutes: str
    studio_charges_inr: str
    studio_label: str


__all__ = [
    "MAX_SAVED_VIEWS_PER_USER",
    "MAX_VIEW_FILTER_KEYS",
    "MAX_VIEW_FILTER_VALUES",
    "AttentionItemOut",
    "AttentionKind",
    "AttentionOut",
    "CallDetailOut",
    "CallLeadOut",
    "CallNotesOut",
    "CallSavedViewIn",
    "CallSavedViewListOut",
    "CallSavedViewOut",
    "CallSavedViewUpdateIn",
    "CallSummaryOut",
    "CallTranslationOut",
    "CallViewFilters",
    "CallbackEligibilityOut",
    "CallbackOut",
    "CapturedChipOut",
    "DashboardDayOut",
    "DashboardOut",
    "ExportDownloadIn",
    "FindCallOut",
    "FindIn",
    "FindOut",
    "FindPersonOut",
    "FindScreenOut",
    "LeadColumnOut",
    "LeadFacetOut",
    "LeadFacetValueOut",
    "LeadFacetsOut",
    "LeadListOut",
    "LeadNoteEditIn",
    "LeadNoteIn",
    "LeadNoteOut",
    "LeadOut",
    "LeadStatus",
    "LeadTimelineEventOut",
    "LeadTimelineOut",
    "LeadUpdateIn",
    "PerformanceFunnelOut",
    "PerformanceOut",
    "RecordingDownloadOut",
    "RecordingLinkOut",
    "SavedViewFilters",
    "SavedViewIn",
    "SavedViewListOut",
    "SavedViewOut",
    "SavedViewUpdateIn",
    "TimelineNoteOut",
    "TranscriptTurnOut",
    "UsagePanelOut",
    "UsageTrialOut",
    "ViewDaysIn",
]
