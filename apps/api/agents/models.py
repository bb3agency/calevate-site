"""Agents & configuration (DATA-MODEL §3).

Circular FKs (agents.system_prompt_id → prompt_versions, prompt_versions.agent_id →
agents) use use_alter so Alembic emits them as separate ALTERs after both tables exist.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Literal, get_args
from uuid import UUID

from calevate_shared.business_outcomes import MAX_BUSINESS_OUTCOMES
from calevate_shared.carrier import NumberProvider
from calevate_shared.config import SELECTABLE_ENGINES
from calevate_shared.engine import (
    LLM_MODEL_NAMES,
    REPLY_TOKENS_MAX,
    REPLY_TOKENS_MIN,
)
from calevate_shared.events import CallStatus
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.agents.languages import BUILT_LANGUAGES, MAX_REPLY_LANGUAGES
from apps.api.db.base import Base, PKMixin, TimestampMixin

#: WHICH WAY AN AGENT'S CALLS GO, as a type rather than as three strings.
#:
#: This existed only as the tuple below, so every value read out of the `direction` column
#: was a `str` to the type checker while `AgentConfig.direction` is
#: `Literal["inbound", "outbound", "both"]` — and `agents/service.py::_to_config` passed
#: one straight into the other. Nothing checked it: not mypy (the value was `str`, and
#: until `[tool.pydantic-mypy] init_typed = true` the model's synthesised `__init__` took
#: `Any` anyway), not Pydantic on the way out. A `direction` this table's CHECK constraint
#: somehow let through would have reached the engine payload unexamined.
#:
#: Derived, never retyped (D-104), and in this direction rather than the other: the
#: LITERAL is the source and `get_args` renders the tuple, because a tuple cannot be
#: turned back into a type. `ck_agents_direction_enum` is rendered from the tuple, so the
#: constraint and the type cannot disagree — adding a fourth direction to the Literal
#: changes the CHECK in the same edit or it changes neither.
AgentDirection = Literal["inbound", "outbound", "both"]
AGENT_DIRECTIONS: tuple[AgentDirection, ...] = get_args(AgentDirection)

#: What an agent is for (founder, 21 Nov 2026). A `support` agent never moves a lead to
#: `interested` on the caller's tone alone (`workers/pipeline.after_call_status`), and an
#: account whose agents are all `support` reads "callers" where it read "leads"
#: (`tenancy/caller_words`). The lead ladder underneath is the same for both.
AgentPurpose = Literal["sales", "support"]
AGENT_PURPOSES: tuple[AgentPurpose, ...] = get_args(AgentPurpose)

#: WHERE AN AGENT IS IN ITS LIFE, as a type, for the reason `AgentDirection` above is one:
#: this vocabulary is compared against, stored, filtered on and returned to a browser, and
#: it spent its whole life as a bare tuple of strings that nothing could check.
#:
#: THE FOUR WORDS, and why they are these words. `draft`/`live`/`paused` are what the
#: column has always held and what every gate in the tree already reads —
#: `compliance/service.check_dispatch` refuses `status <> 'live'` per contact,
#: `campaigns/service.launch_blockers` per launch, `agents/prompts.py` branches on it to
#: decide whether an edit needs an explicit apply. `archived` (migration e4b90d27c1f6) is
#: the fourth, and it is the one the product was missing: a way to take an agent off the
#: roster for good WITHOUT reaching for `deleted_at`, which means "this client's data was
#: erased" and takes the agent's own call history off every screen with it.
#:
#: THE PRODUCT SAYS "ACTIVE" AND "INACTIVE" AND THIS COLUMN DOES NOT, deliberately. Those
#: are labels on a screen — the same class of change as calling a voice agent an "agent" —
#: and renaming the stored values would rewrite a vocabulary that ten modules and thirty
#: test files compare against, to buy nothing a `<span>` cannot. `live` IS active and
#: `paused` IS inactive; the mapping lives in the API description and in the UI, and the
#: wire value stays the one the database holds so there is exactly one vocabulary.
AgentStatus = Literal["draft", "live", "paused", "archived"]
#: Derived from the Literal, never retyped (D-104): this tuple renders
#: `ck_agents_status_enum`, so a fifth status changes the CHECK in the same edit or it
#: changes neither.
AGENT_STATUSES: tuple[AgentStatus, ...] = get_args(AgentStatus)
#: A published agent in this state takes no calls: "Ready, not taking calls" (D-838) is this
#: state with an engine agent. It is the one state besides `live` a free-trial TEST call may
#: come from (D-853); `scripts/check_compliance_invariants` holds it equal to the state
#: `lifecycle.prepare_agent` moves to.
AGENT_READY_STATUS: Final[AgentStatus] = "paused"
#: The states in which the engine holds the agent, so an edit to it must be republished:
#: on the phone, or ready and not taking calls, whose Try it chat and trial test calls run
#: what the engine holds (D-838). A republish keeps the state (`publish_agent(take_calls=
#: False)`). Republishing `live` alone left every edit to a ready agent in our rows only,
#: and the drift sweep then read the engine back as `not_applied` (D-876).
PUBLISHED_STATUSES: Final[tuple[AgentStatus, ...]] = ("live", AGENT_READY_STATUS)


def is_published(status: object) -> bool:
    """Is this agent ready, so a change to what it says must be republished?

    Readiness is the agent's status, never whether it holds an engine agent of its own
    (D-1019): an agent's live lines and running campaigns hold the engine objects that
    speak for it, and `publish_agent` fans a change out to them, so an agent without a
    ref of its own still has every edit sent to the engine.
    """
    return str(status) in PUBLISHED_STATUSES


#: Derived, never retyped (D-104). This WAS a hand-typed pair, and it is the copy that had
#: teeth: it renders `ck_agents_engine_enum`, and
#: `agents/lifecycle.py::create_agent` writes `get_settings().engine` into that column
#: on every agent, the tenant's first included. So on a deployment running
#: `ENGINE=cartesia` — a value
#: `config.EngineName` accepts and the whole adapter exists for — the first thing a new
#: client does, exist, failed with an IntegrityError out of Postgres rather than with a
#: refusal anyone authored. `tests/engine_name_drift_test.py` fails on a fourth spelling.
#:
#: Sorted so the rendered CHECK is stable: an unordered frozenset would produce a
#: different constraint text per interpreter run, and `alembic revision --autogenerate`
#: would offer a spurious diff on every invocation.
#:
#: ThinnestAI is absent because D-31 retired it — do not re-add. It cannot come back by
#: accident now: it would have to be added to `EngineName`, where the decision is cited.
ENGINES = tuple(sorted(SELECTABLE_ENGINES))
NUMBER_SERIES = ("140", "160", "standard")
DLT_STATUSES = ("pending", "registered", "blocked")

#: WHICH LEGS A NUMBER IS BOUGHT FOR — what the client says it is FOR, never what it may
#: lawfully carry. The same three words as `AgentDirection` on purpose: an agent that only
#: dials out and a number bought only to dial out are the same distinction, and a second
#: vocabulary for it would make the two comparable only by translation.
#:
#: It is a purchase intent, not a statement of what series the number is: `series` is
#: derived from the number's own prefix (`series_for_e164`).
NUMBER_DIRECTIONS = ("inbound", "outbound", "both")

#: The India country code, and the two regulated national prefixes the series names.
#:
#: VERIFIED THIS SESSION against the Department of Telecommunications' own press release
#: (PIB PRID 2022249, "DoT allots separate numbering series exclusively for service and
#: transactional voice calls", read 27 Aug 2026): service/transactional calls originate
#: from **160xxxxxxx**, and "calls from telemarketers for transactional or promotional
#: calls would start from 140xxxxxxx". A "series" in Indian numbering IS the leading
#: digits of the ten-digit national number, which is what makes the check below possible
#: at all. Corroborated by `docs/legal/phone-number-research.md:23`, which quotes DoT's
#: May-2024 release to the same effect and records the penalty ladder (₹2/₹5/₹10 lakh
#: under the 2025 TCCCPR amendments) that makes misclassification expensive.
_INDIA_CC = "+91"
_REGULATED_PREFIXES: dict[str, str] = {"140": "140", "160": "160"}


def series_for_e164(e164: str) -> str | None:
    """Which `NUMBER_SERIES` this number's own prefix declares — or None if it says.

    Returns None ONLY for a number outside the Indian country code, where the 140/160
    series do not exist as a concept and no Indian prefix rule can classify the number.
    Every `+91` number gets an answer: `140`, `160`, or `standard` (i.e. "an ordinary
    number, not a regulated series").

    WHY THIS IS A FACT AND NOT A PREFERENCE. `phone_numbers.series` was an operator's typed
    word, never checked against the number sitting in the same INSERT, so a `+91 98…`
    mobile could be filed as a 140 telemarketing header. The prefix is in the row, so the
    series is read from it rather than taken on trust (`number_series_mismatch`). No
    launch or dial gate matches the series to a campaign's classification since D-692.
    """
    if not e164.startswith(_INDIA_CC):
        return None
    national = e164[len(_INDIA_CC) :]
    return _REGULATED_PREFIXES.get(national[:3], "standard")


# The cost-runaway guard (SURFACES §2b:107). NULL on the column means "the platform
# default", never "unlimited": the console's `agent_call_cap_default_seconds`, resolved by
# `agents/service.py::effective_call_cap`.
# 60s floor: a cap a real conversation cannot satisfy is not thrift, it is an agent
# that hangs up on everyone while still billing the connected minute. 3600s ceiling:
# past an hour the guard has stopped guarding. Mirrored by `ck_agents_max_call_
# duration_range` in migration a4e7b2c95d18 (DATA-MODEL §10).
CALL_CAP_MIN_S = 60
CALL_CAP_MAX_S = 3600

# The pause before an agent replies (D-751): ThinnestAI's `voice.turnSilenceSeconds` range,
# 0.2 to 3 seconds (docs.thinnest.ai api-reference/agents/update-agent, read 11 Oct 2026), in
# milliseconds. NULL inherits (`agents/call_handling.resolve_turn_silence`). Migration
# c2e7a9d4f6b1; the account default on `organizations` carries the same range.
TURN_SILENCE_MIN_MS = 200
TURN_SILENCE_MAX_MS = 3000

# The client's voice settings of founder decisions F3 and F9 (12 Oct 2026), ThinnestAI's `voice`
# ranges (ThinnestAI email of 12 Oct 2026, VENDOR-STATED). NULL inherits
# (`agents/call_handling`); migration e7c3a1f9d2b4 carries the same ranges on `organizations`.
#: Ask "are you still there?" after this many seconds; 0 is "never ask". The engine accepts 5,
#: but the floor is 10: the founder's ruling of 6 Nov 2026 is that an agent waits "at least 10
#: secs" before asking (migration a7d3e9c1b5f2 raised stored values and the CHECKs).
NUDGE_AFTER_MIN_S = 10
NUDGE_AFTER_MAX_S = 180
NUDGE_NEVER = 0
NUDGE_COUNT_MIN = 1
NUDGE_COUNT_MAX = 5
NUDGE_PHRASE_MAX_CHARS = 120
END_AFTER_SILENCE_MIN_S = 5
END_AFTER_SILENCE_MAX_S = 180
FILLER_LINES_MAX = 8
FILLER_LINE_MAX_CHARS = 60
#: "off" is a choice, distinct from NULL (inherit).
AMBIENCES: tuple[str, ...] = ("off", "office", "office-quiet")
AMBIENCE_VOLUME_MIN_PCT = 5
AMBIENCE_VOLUME_MAX_PCT = 100
#: How long an opening that waits for the person's hello waits through silence before it
#: plays (D-901): ThinnestAI's `voice.openingWaitSeconds`, 0.5 to 10 s to a tenth (ThinnestAI
#: email of 27 Oct 2026, VENDOR-STATED), in milliseconds on whole tenths.
OPENING_WAIT_MIN_MS = 500
OPENING_WAIT_MAX_MS = 10_000
OPENING_WAIT_STEP_MS = 100
#: How long the agent waits, after a question of its own has had no answer, before asking it
#: again (D-907): ThinnestAI's `voice.reaskAfterSeconds`, `0` never, otherwise 1.5 to 10 s to
#: one decimal (thinnest-findings/mirror/snapshots/2026-10-19/pages/api-reference/agents/
#: update-agent.md:1452-1460), in milliseconds on whole tenths.
REASK_NEVER = 0
REASK_AFTER_MIN_MS = 1500
REASK_AFTER_MAX_MS = 10_000
REASK_AFTER_STEP_MS = 100
#: How long a slow reply waits before the agent says a short filler line (D-1064):
#: ThinnestAI's `voice.thinkingDelayMs`, 200 to 5,000 ms (thinnest-findings/mirror/snapshots/
#: 2026-11-12 update-agent.md:1424-1433). The console's `thinnest_thinking_delay_ms` carries
#: the same range.
THINKING_DELAY_MIN_MS = 200
THINKING_DELAY_MAX_MS = 5000
#: `voice.turnDetection`'s values (`calevate_shared.engine.TurnDetection`), spelled here for
#: the CHECK on `agents.turn_detection`.
TURN_DETECTIONS: tuple[str, ...] = ("timer", "ear", "smart", "timer_v2")


# How a Studio voice sounds on one agent (`agents/voice_tuning`): the ranges and values
# ThinnestAI's `PUT /agents/{id}/byok-voice` accepts for a Cartesia voice (snapshots/
# 2026-10-13/pages/api-reference/agents/set-agent-byok-voice.md:587-627).
STUDIO_VOICE_SPEED_MIN = Decimal("0.6")
STUDIO_VOICE_SPEED_MAX = Decimal("1.5")
STUDIO_VOICE_VOLUME_MIN = Decimal("0.5")
STUDIO_VOICE_VOLUME_MAX = Decimal("2.0")
#: The emotions the docs name (bring-your-own-keys.md:384, "such as").
STUDIO_VOICE_EMOTIONS: tuple[str, ...] = (
    "neutral",
    "calm",
    "content",
    "sad",
    "angry",
    "scared",
    "happy",
    "excited",
)
STUDIO_VOICE_MODELS: tuple[str, ...] = (
    "sonic-3.6",
    "sonic-3.6-2026-08-27",
    "sonic-3.5",
    "sonic-3",
    "sonic-2",
)
#: The model a Studio agent speaks on unless an operator picks another (D-977, D-983).
#: `sonic-3.6`, which "follows Cartesia's latest stable snapshot" (snapshots/2026-10-29/pages/
#: api-reference/agents/set-agent-byok-voice.md:9), rather than the dated
#: `sonic-3.6-2026-08-27` (founder, 12 Nov 2026): agents take Cartesia's 3.6 improvements as
#: they ship, and a model is still stated so the key's own (`sonic-3`) is never spoken.
STUDIO_VOICE_DEFAULT_MODEL = "sonic-3.6"
#: The one model that takes no speed, volume or emotion.
STUDIO_VOICE_OLD_MODEL = "sonic-2"
STUDIO_VOICE_DICTIONARY_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{2,79}$"
# Speed on a Clear voice (one ThinnestAI hosts, clones included): `voice.speakingSpeed`,
# 0.7 to 1.3, "as a multiple of the voice's own pace", null or 1 the voice's own; the console
# slider moves in steps of 0.05 (docs.thinnest.ai/api-reference/agents/update-agent, read
# 25 Oct 2026). The same `studio_voice_speed` column holds it (D-884), so the column CHECK
# stays the Studio range, which contains this one; the step is ours, the console's.
CLEAR_VOICE_SPEED_MIN = Decimal("0.7")
CLEAR_VOICE_SPEED_MAX = Decimal("1.3")
CLEAR_VOICE_SPEED_STEP = Decimal("0.05")


def studio_voice_checks() -> tuple[CheckConstraint, ...]:
    """The CHECKs of the Studio voice columns, named as migration f3b8d1c6a7e2 names them."""
    return (
        CheckConstraint(
            f"studio_voice_speed IS NULL OR (studio_voice_speed >= {STUDIO_VOICE_SPEED_MIN} "
            f"AND studio_voice_speed <= {STUDIO_VOICE_SPEED_MAX})",
            name="studio_voice_speed_range",
        ),
        CheckConstraint(
            f"studio_voice_volume IS NULL OR (studio_voice_volume >= {STUDIO_VOICE_VOLUME_MIN} "
            f"AND studio_voice_volume <= {STUDIO_VOICE_VOLUME_MAX})",
            name="studio_voice_volume_range",
        ),
        CheckConstraint(
            f"studio_voice_emotion IS NULL OR studio_voice_emotion IN {STUDIO_VOICE_EMOTIONS!r}",
            name="studio_voice_emotion_enum",
        ),
        CheckConstraint(
            f"studio_voice_model IS NULL OR studio_voice_model IN {STUDIO_VOICE_MODELS!r}",
            name="studio_voice_model_enum",
        ),
        CheckConstraint(
            "studio_voice_dictionary_id IS NULL OR "
            f"studio_voice_dictionary_id ~ '{STUDIO_VOICE_DICTIONARY_ID_PATTERN}'",
            name="studio_voice_dictionary_id_shape",
        ),
        CheckConstraint(
            f"studio_voice_model IS DISTINCT FROM '{STUDIO_VOICE_OLD_MODEL}' OR "
            "(studio_voice_speed IS NULL AND studio_voice_volume IS NULL "
            "AND studio_voice_emotion IS NULL)",
            name="studio_voice_old_model_untuned",
        ),
    )


def call_setting_checks(prefix: str = "") -> tuple[CheckConstraint, ...]:
    """The CHECKs of the F3/F9 columns, for `agents` (no prefix) and `organizations`
    (`default_`), named as migration e7c3a1f9d2b4 names them."""
    p = prefix
    return (
        CheckConstraint(
            f"{p}nudge_after_seconds IS NULL OR {p}nudge_after_seconds = {NUDGE_NEVER} OR "
            f"({p}nudge_after_seconds >= {NUDGE_AFTER_MIN_S} "
            f"AND {p}nudge_after_seconds <= {NUDGE_AFTER_MAX_S})",
            name=f"{p}nudge_after_range",
        ),
        CheckConstraint(
            f"{p}nudge_count IS NULL OR ({p}nudge_count >= {NUDGE_COUNT_MIN} "
            f"AND {p}nudge_count <= {NUDGE_COUNT_MAX})",
            name=f"{p}nudge_count_range",
        ),
        CheckConstraint(
            f"{p}nudge_phrase IS NULL OR char_length({p}nudge_phrase) <= {NUDGE_PHRASE_MAX_CHARS}",
            name=f"{p}nudge_phrase_length",
        ),
        CheckConstraint(
            f"{p}end_after_silence_seconds IS NULL OR ({p}end_after_silence_seconds >= "
            f"{END_AFTER_SILENCE_MIN_S} AND {p}end_after_silence_seconds <= "
            f"{END_AFTER_SILENCE_MAX_S})",
            name=f"{p}end_after_silence_range",
        ),
        CheckConstraint(
            f"{p}filler_lines IS NULL OR cardinality({p}filler_lines) <= {FILLER_LINES_MAX}",
            name=f"{p}filler_lines_count",
        ),
        CheckConstraint(
            f"{p}ambience IS NULL OR {p}ambience IN {AMBIENCES!r}",
            name=f"{p}ambience_enum",
        ),
        CheckConstraint(
            f"{p}ambience_volume_pct IS NULL OR ({p}ambience_volume_pct >= "
            f"{AMBIENCE_VOLUME_MIN_PCT} AND {p}ambience_volume_pct <= {AMBIENCE_VOLUME_MAX_PCT})",
            name=f"{p}ambience_volume_range",
        ),
        CheckConstraint(
            f"{p}opening_wait_ms IS NULL OR ({p}opening_wait_ms >= {OPENING_WAIT_MIN_MS} "
            f"AND {p}opening_wait_ms <= {OPENING_WAIT_MAX_MS} "
            f"AND {p}opening_wait_ms % {OPENING_WAIT_STEP_MS} = 0)",
            name=f"{p}opening_wait_range",
        ),
        CheckConstraint(
            f"{p}reask_after_ms IS NULL OR {p}reask_after_ms = {REASK_NEVER} OR "
            f"({p}reask_after_ms >= {REASK_AFTER_MIN_MS} AND {p}reask_after_ms <= "
            f"{REASK_AFTER_MAX_MS} AND {p}reask_after_ms % {REASK_AFTER_STEP_MS} = 0)",
            name=f"{p}reask_after_range",
        ),
        CheckConstraint(
            f"{p}thinking_delay_ms IS NULL OR ({p}thinking_delay_ms >= {THINKING_DELAY_MIN_MS} "
            f"AND {p}thinking_delay_ms <= {THINKING_DELAY_MAX_MS})",
            name=f"{p}thinking_delay_range",
        ),
    )


#: The one AI draft of an agent's business outcomes (D-836). `skipped` is a draft the
#: account's AI allowance or the platform AI brake did not allow; the starting set stays.
BUSINESS_OUTCOMES_DRAFT_STATES = ("queued", "running", "done", "failed", "skipped")

#: Where the suggestion pass over an agent's lead details is (D-889), the same ladder as the
#: outcomes draft; unlike it, a `done` pass is queued again whenever its inputs change.
FIELD_SUGGESTION_STATES = ("queued", "running", "done", "failed", "skipped")
#: Suggestions an owner is shown at once. More is a review nobody finishes.
MAX_FIELD_SUGGESTIONS = 6
#: Suggestions an owner said no to, remembered so the same one is not offered again. The
#: oldest drop off past this, so a business that changed a lot can hear an old idea again.
MAX_DISMISSED_SUGGESTIONS = 200
#: What a "does this agent's caller follow along on their phone?" judgement may suggest
#: (founder, 5 Nov 2026): the screen guide (D-906) and "Give callers time" (D-907).
CALLER_HELP_ITEMS = ("screen_guide", "give_time")


class Agent(PKMixin, TimestampMixin, Base):
    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint(f"direction IN {AGENT_DIRECTIONS!r}", name="direction_enum"),
        CheckConstraint(f"purpose IN {AGENT_PURPOSES!r}", name="purpose_enum"),
        # WHICH LANGUAGE THE AGENT SPEAKS, bounded at last (migration c7a41e8b52d9).
        #
        # It was a bare `Text` with a server default and NOTHING else: no FK, no CHECK. So
        # `xx-IN` stored cleanly, and what it cost was not a bad row on a screen — it was
        # `compliance/disclosure._rendered` falling back to English for an agent somebody
        # configured in a language, and `agents/handoff.py` doing the same, silently, on a
        # live call. A column that cannot refuse a value is a column every reader has to
        # guard, and three of the readers here speak sentences to callers.
        #
        # DERIVED from the built set (D-104), like `direction` above and for its reason:
        # a new language changes the Literal and this CHECK in one edit, or it changes
        # neither. It admits the BUILT languages (the three offered plus the staged ones,
        # D-855; migration d6f1a8c3e925) and not the eleven the speech stack can converse
        # in. Which of them a client may choose is decided at run time
        # (`languages.client_language_tags`), so switching a staged language on needs no
        # migration.
        CheckConstraint(
            f"language_primary IN {BUILT_LANGUAGES!r}", name="language_primary_offered"
        ),
        # The reply languages after the main one (migrations e3b9d4a7c218, d6f1a8c3e925): built ones
        # only, at most three, never the main language again.
        CheckConstraint(
            "languages_extra <@ ARRAY["
            + ", ".join(f"'{tag}'" for tag in BUILT_LANGUAGES)
            + f"]::text[] AND cardinality(languages_extra) <= {MAX_REPLY_LANGUAGES - 1} "
            "AND NOT (language_primary = ANY (languages_extra))",
            name="languages_extra_offered",
        ),
        CheckConstraint(f"status IN {AGENT_STATUSES!r}", name="status_enum"),
        # `archived` and `archived_at` are two spellings of one fact (migration
        # e4b90d27c1f6), so the constraint is an EQUIVALENCE rather than an implication:
        # neither an archived agent with no timestamp nor a live one carrying a stale
        # archival date is representable, and the restore path clears the column in the
        # same statement that moves the status.
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="ck_agents_archived_at_matches_status",
        ),
        CheckConstraint(f"engine IN {ENGINES!r}", name="engine_enum"),
        # THIS AGENT'S OWN language-model choice — the top rung of
        # `agent -> organization -> platform` (`agents/llm_models.py`, migrations
        # b7d2f10c93ae then d3a7c81f45be). DERIVED from `LLM_MODEL_NAMES`, never retyped
        # (D-104), and sorted so the rendered SQL is byte-stable.
        #
        # **THE WHOLE CATALOGUE, NOT THE SELECTABLE SET**, and d3a7c81f45be's docstring
        # argues it in full: a CHECK is a FLOOR against values no writer should ever produce
        # — a restore that lands without constraints, a hand-run UPDATE during an incident —
        # and it is not the product's policy surface. Which models may actually be CHOSEN
        # depends on a live credential and a live price attestation, facts a CHECK cannot
        # see; `agents/llm_models.offerable_models()` is where that is decided, and
        # `validate_llm_model` refuses again. NULL is admitted explicitly: it is the
        # "inherit the account default" sentinel.
        CheckConstraint(
            f"llm_model IS NULL OR llm_model IN {tuple(sorted(LLM_MODEL_NAMES))!r}",
            name="llm_model_allowed",
        ),
        # LEGACY, and kept deliberately: the bundled line, step 1 of a two-step
        # deprecation (hard rule 8, D-163). Still written by every writer of the four
        # columns below (`compliance/disclosure.bundled_disclosure_line`), so the
        # constraint still holds and no reader that has not migrated sees a NULL.
        CheckConstraint("length(disclosure_line) > 0", name="disclosure_nonempty"),
        # Hard rule 5 AFTER D-163: the AI sentence must EXIST on every agent — the
        # compliance gate reads it, and the honest answer to "are you an AI?" is
        # meaningless without one. Whether it is VOLUNTEERED is the account's
        # `organizations.notice_ai_enabled` (D-1021), a choice and not a constraint.
        CheckConstraint(
            "length(btrim(ai_disclosure_line)) > 0", name="ck_agents_ai_disclosure_nonempty"
        ),
        CheckConstraint(
            "length(btrim(recording_notice_line)) > 0",
            name="ck_agents_recording_notice_nonempty",
        ),
        # The third sentence, mandatory ON FILE for the two above's reason: turning memory
        # on must never be the moment somebody discovers there is nothing to say (D-507).
        CheckConstraint(
            "length(btrim(caller_memory_notice_line)) > 0",
            name="ck_agents_caller_memory_notice_nonempty",
        ),
        # The former in-call knowledge pack's id, or NULL (migration b5d3a91e7c64): a
        # lower-case sha256 hexdigest. No longer written; kept until the column is dropped.
        CheckConstraint(
            "knowledge_pack_sha256 IS NULL OR knowledge_pack_sha256 ~ '^[0-9a-f]{64}$'",
            name="knowledge_pack_sha256_hex",
        ),
        # The cost-runaway guard's range. NULL is admitted EXPLICITLY (it is the "use
        # the platform default" sentinel), not by the accident that a NULL-returning
        # CHECK passes. Migration a4e7b2c95d18.
        CheckConstraint(
            f"max_call_duration_s IS NULL OR (max_call_duration_s >= {CALL_CAP_MIN_S} "
            f"AND max_call_duration_s <= {CALL_CAP_MAX_S})",
            name="ck_agents_max_call_duration_range",
        ),
        CheckConstraint(
            f"turn_silence_ms IS NULL OR (turn_silence_ms >= {TURN_SILENCE_MIN_MS} "
            f"AND turn_silence_ms <= {TURN_SILENCE_MAX_MS})",
            name="turn_silence_range",
        ),
        # An operator's per-agent turn detection (D-901); NULL follows the console.
        CheckConstraint(
            f"turn_detection IS NULL OR turn_detection IN {TURN_DETECTIONS!r}",
            name="turn_detection_enum",
        ),
        # The agent's own reply ceiling (D-769, migration b9d4e2a7c6f1); NULL inherits.
        CheckConstraint(
            f"max_reply_tokens IS NULL OR (max_reply_tokens >= {REPLY_TOKENS_MIN} "
            f"AND max_reply_tokens <= {REPLY_TOKENS_MAX})",
            name="max_reply_tokens_range",
        ),
        *call_setting_checks(),
        *studio_voice_checks(),
        # A floor, not the offer (migration b7e2d94f1a30): which ids may be chosen is a
        # live catalogue read decided at publish by `agents/engine_choice.py`.
        CheckConstraint(
            "engine_voice_id IS NULL OR engine_voice_id ~ '^[^[:space:]]{1,128}$'",
            name="engine_voice_id_shape",
        ),
        CheckConstraint(
            "engine_model_id IS NULL OR engine_model_id ~ '^[^[:space:]]{1,128}$'",
            name="engine_model_id_shape",
        ),
        # D-836 (migration c4e9a2f7b183): the agent's own outcomes, a bounded array.
        CheckConstraint(
            "business_outcomes IS NULL OR (jsonb_typeof(business_outcomes) = 'array' "
            f"AND jsonb_array_length(business_outcomes) <= {MAX_BUSINESS_OUTCOMES})",
            name="business_outcomes_shape",
        ),
        CheckConstraint(
            "business_outcomes_draft IS NULL OR business_outcomes_draft IN "
            f"{BUSINESS_OUTCOMES_DRAFT_STATES!r}",
            name="business_outcomes_draft_enum",
        ),
        # D-889 (migration d1a7c3e9f246): lead-detail suggestions, two bounded arrays.
        CheckConstraint(
            "field_suggestions IS NULL OR (jsonb_typeof(field_suggestions) = 'array' "
            f"AND jsonb_array_length(field_suggestions) <= {MAX_FIELD_SUGGESTIONS})",
            name="field_suggestions_shape",
        ),
        CheckConstraint(
            "jsonb_typeof(field_suggestions_dismissed) = 'array' "
            f"AND jsonb_array_length(field_suggestions_dismissed) <= {MAX_DISMISSED_SUGGESTIONS}",
            name="field_suggestions_dismissed_shape",
        ),
        CheckConstraint(
            f"field_suggestions_state IS NULL OR field_suggestions_state IN "
            f"{FIELD_SUGGESTION_STATES!r}",
            name="field_suggestions_state_enum",
        ),
        # Founder 5 Nov 2026 (migration e8b3d6a1f427): the per-agent caller-help judgement.
        CheckConstraint(
            "caller_help IS NULL OR jsonb_typeof(caller_help) = 'object'",
            name="caller_help_shape",
        ),
        CheckConstraint(
            "jsonb_typeof(caller_help_dismissed) = 'array' "
            f"AND jsonb_array_length(caller_help_dismissed) <= {len(CALLER_HELP_ITEMS)}",
            name="caller_help_dismissed_shape",
        ),
        CheckConstraint(
            f"caller_help_state IS NULL OR caller_help_state IN {FIELD_SUGGESTION_STATES!r}",
            name="caller_help_state_enum",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str] = mapped_column(String, nullable=False)
    language_primary: Mapped[str] = mapped_column(
        # A literal, not `Settings.default_agent_language`: a column default is fixed by
        # its migration and cannot follow a console setting. Every app path names the
        # language (`languages.default_primary_language`); this only backs a bare INSERT.
        Text,
        nullable=False,
        server_default="te-IN",
    )
    languages_extra: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    # Model choices are plain config strings (D-04/D-20): changing one is a config
    # edit + regression run, never a code change.
    stt_provider: Mapped[str | None] = mapped_column(Text)
    stt_model: Mapped[str | None] = mapped_column(Text)
    tts_provider: Mapped[str | None] = mapped_column(Text)
    tts_voice: Mapped[str | None] = mapped_column(Text)
    # THIS AGENT'S language-model choice, or NULL to inherit
    # `organizations.default_llm_model` and then the platform's
    # (`agents/llm_models.resolve_llm_model`). Bounded by
    # `ck_agents_llm_model_allowed` above.
    llm_model: Mapped[str | None] = mapped_column(Text)
    # A voice and a model from the ENGINE'S OWN catalogue, on an engine that dictates its
    # speech and model legs (ThinnestAI, D-678); NULL is the engine's default. Separate
    # from `tts_voice`/`llm_model`, which name OUR catalogue: the two vocabularies share
    # no value, and one column holding either would send one engine's id to the other.
    engine_voice_id: Mapped[str | None] = mapped_column(Text)
    engine_model_id: Mapped[str | None] = mapped_column(Text)
    #: The builder's autosaved working copy of the script (a `CallScript` as JSON), saved
    #: without a version on every pause in typing; "Put it live" turns it into a version and
    #: clears it (D-714). NULL when there is nothing unpublished. Never reaches a call.
    script_draft: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    script_draft_saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Retired with the agent's script suggestions (D-1005): nothing writes or reads it. Kept
    #: under hard rule 8's two-step deprecation; a later release drops it.
    script_proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # THE SENT VOICE: what `publish_agent` last handed the engine, as opposed to
    # `tts_voice`, which is what an operator CONFIGURED (migration c8b3f14e7a29). The
    # two are allowed to differ — a voice written to the row reaches the engine only at the
    # next publish — so one column could not hold both
    # answers, exactly as `system_prompt_id`/`live_prompt_id` above. The divergence IS
    # `live_tts_voice IS DISTINCT FROM tts_voice`: derived, so it cannot drift the way
    # a `voice_dirty` flag would. NULL = nothing recorded as sent (never published, or
    # published before this column existed); `published` disambiguates the two, and
    # both read as "we cannot prove the engine holds the configured voice".
    #
    # The provider is mirrored alongside because the pair is only meaningful together:
    # an adapter sends the voice provider and the voice as one object, and a mirror of
    # half of it can lie about the other half.
    live_tts_voice: Mapped[str | None] = mapped_column(Text)
    live_tts_provider: Mapped[str | None] = mapped_column(Text)
    # The former owned runtime's in-call knowledge pack (D-599, migrations b5d3a91e7c64 and
    # f4b18c7d2e59): the pack's content digest and when the pointer last moved. No longer
    # written or read; kept until the columns are dropped (hard rule 8).
    knowledge_pack_sha256: Mapped[str | None] = mapped_column(Text)
    knowledge_pack_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # WHAT A READ-BACK CONFIRMED, as opposed to what we sent (migration c1f6a94d2b07).
    # `live_prompt_id` and `live_tts_voice` above record the config `publish_agent`
    # HANDED the engine on the strength of a 2xx; these two record what
    # `VoiceEngine.get_agent` was afterwards observed to be holding. One of the four
    # values in `agents/verification.py::StoredVerifyState`, guarded by a CHECK.
    # `not_applied` is not among them on purpose: a proven mismatch is a refusal, so no
    # row ever commits it.
    live_verify_state: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="unverified"
    )
    # Set only under `applied`. A timestamp of EVIDENCE — stamping one for a verdict that
    # proved nothing would let a screen render "confirmed" over an unread answer.
    live_verified_at: Mapped[datetime | None]
    # THE DRAFT POINTER: the script the client is editing.
    system_prompt_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("prompt_versions.id", use_alter=True, ondelete="SET NULL")
    )
    # THE APPLIED POINTER: the script the engine is actually running (SURFACES §2b's
    # two-speed publishing, migration a4e7b2c95d18). One column could not hold both
    # answers once they are allowed to differ, which is why "Apply to live calls" had
    # nowhere to live. `system_prompt_id IS DISTINCT FROM live_prompt_id` IS the
    # pending state — derived, so it cannot drift the way a boolean flag would.
    live_prompt_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("prompt_versions.id", use_alter=True, ondelete="SET NULL")
    )
    # The live script version the call-mistake sweep last checked (D-989): an agent is
    # checked again only once its live script changed.
    script_checked_version: Mapped[int | None] = mapped_column(Integer)
    extraction_schema_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("extraction_schemas.id", use_alter=True, ondelete="SET NULL")
    )
    # NULL = the platform default (`agent_call_cap_default_seconds`), NEVER unlimited. There is no
    # value of this column, and no absence of one, that publishes an uncapped agent.
    max_call_duration_s: Mapped[int | None] = mapped_column(Integer)
    # The pause before the agent replies and whether it hangs up when it has finished
    # (D-751). NULL inherits the account's default, then Calevate's.
    turn_silence_ms: Mapped[int | None] = mapped_column(Integer)
    end_call_on_finish: Mapped[bool | None] = mapped_column(Boolean)
    # The opening waits for the person who picked up to speak (D-871, D-958). The agent's own,
    # with no account default: set by direction at creation
    # (`call_handling.opening_waits_default`).
    opening_waits_for_caller: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # The caller follows the agent's steps on a screen of their own (D-906): the owner's
    # switch, off by default, read into the composed prompt at publish.
    caller_has_screen: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Selling or helping customers (`AgentPurpose`). Existing agents were backfilled `sales`;
    # a new one takes it from the business at creation (`lifecycle.create_agent`).
    purpose: Mapped[str] = mapped_column(String, nullable=False, server_default="sales")
    # The client's voice settings (F3, F9): the silence prompt, hanging up after silence,
    # filler lines and the background sound. NULL inherits the account's, then Calevate's.
    nudge_after_seconds: Mapped[int | None] = mapped_column(Integer)
    nudge_count: Mapped[int | None] = mapped_column(Integer)
    nudge_phrase: Mapped[str | None] = mapped_column(Text)
    end_after_silence_seconds: Mapped[int | None] = mapped_column(Integer)
    filler_lines: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    ambience: Mapped[str | None] = mapped_column(Text)
    ambience_volume_pct: Mapped[int | None] = mapped_column(Integer)
    # How long an opening that waits for the person's hello waits through silence (D-901).
    # NULL inherits the account's, then the console's `thinnest_opening_wait_ms`.
    opening_wait_ms: Mapped[int | None] = mapped_column(Integer)
    # How long the agent waits before asking an unanswered question again (D-907); 0 is
    # never. NULL inherits the account's, then the console's `thinnest_reask_after_ms`.
    reask_after_ms: Mapped[int | None] = mapped_column(Integer)
    # How long a slow reply waits before a filler line (D-1064). NULL inherits the
    # account's, then the console's `thinnest_thinking_delay_ms`.
    thinking_delay_ms: Mapped[int | None] = mapped_column(Integer)
    # An operator's turn detection for this agent alone (D-901), over the console's
    # `thinnest_turn_detection`; NULL follows the console. Never offered to clients.
    turn_detection: Mapped[str | None] = mapped_column(Text)
    # How a Studio voice sounds on this agent (`agents/voice_tuning`); NULL is the voice
    # provider's own default. Sent only while the agent's voice is a Studio one, except the
    # speed: it is the agent's speed on either rung (D-884), sent as the byok-voice speed on
    # a Studio voice and as `voice.speakingSpeed` on a Clear one.
    studio_voice_speed: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    studio_voice_volume: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    studio_voice_emotion: Mapped[str | None] = mapped_column(Text)
    studio_voice_model: Mapped[str | None] = mapped_column(Text)
    studio_voice_dictionary_id: Mapped[str | None] = mapped_column(Text)
    # The longest reply this agent may give, in tokens, set by an operator only (D-769).
    # NULL inherits `Settings.thinnest_reply_length`.
    max_reply_tokens: Mapped[int | None] = mapped_column(Integer)
    business_hours: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    escalation_config: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    #: The agent's own call outcomes (D-836), `calevate_shared.business_outcomes.
    #: BusinessOutcome` dicts. NULL until drafted or written by the owner; the extraction
    #: then offers `STARTING_OUTCOMES`. `[]` is an owner who wants none.
    business_outcomes: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB)
    #: Where the one AI draft of them is (`BUSINESS_OUTCOMES_DRAFT_STATES`); NULL = never
    #: queued. Nothing re-queues a draft once this is set.
    business_outcomes_draft: Mapped[str | None] = mapped_column(Text)
    #: Changes to this agent's lead details the AI suggests from the business's own script,
    #: facts and calls (D-889), `agents/field_suggestions.Suggestion` dicts, each waiting for
    #: the owner. NULL until a pass has run.
    field_suggestions: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB)
    #: Where the pass is (`FIELD_SUGGESTION_STATES`); NULL = never queued.
    field_suggestions_state: Mapped[str | None] = mapped_column(Text)
    #: The hash of what the last finished pass read. A pass whose inputs hash the same spends
    #: nothing: saving the script twice does not buy a second reading.
    field_suggestions_inputs: Mapped[str | None] = mapped_column(Text)
    #: Fingerprints of suggestions the owner said no to (`MAX_DISMISSED_SUGGESTIONS`).
    field_suggestions_dismissed: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: When the last pass finished or stopped.
    field_suggestions_at: Mapped[datetime | None]
    #: Whether this agent's callers follow along on their own phone, judged from its script,
    #: its campaigns and the business (`agents/caller_help`): `{item: {suggested, reason}}`
    #: for each of `CALLER_HELP_ITEMS`. NULL until a pass has run.
    caller_help: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    #: The same pass ladder as the lead-detail suggestions (`FIELD_SUGGESTION_STATES`).
    caller_help_state: Mapped[str | None] = mapped_column(Text)
    caller_help_inputs: Mapped[str | None] = mapped_column(Text)
    #: The items the owner answered "Not now" to on the Overview; never asked there again.
    caller_help_dismissed: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    caller_help_at: Mapped[datetime | None]
    #: The call-handling settings the engine was last sent for this agent, written by
    #: `agents/service.publish_agent` from the config it published (`agents/voice_stamp`,
    #: D-896). Copied onto each call when its row is first written, so reply times can be
    #: split by the settings a call ran on. NULL until the first publish after D-896.
    voice_settings: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    # THE PER-AGENT MASTER SWITCH for in-call Actions/tools (migration
    # e1f7a3c920b4). Default FALSE: an agent nobody configured actions for makes no
    # mid-call external calls. Read by `actions/service.actions_enabled` and written
    # by the Actions tab's master-switch route; the adapter only ships `api_tools`
    # when this is on. Server-default keeps a row created outside this path safe.
    api_actions_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # THE LEGACY BUNDLE (migration f4a1d0b6e29c, D-163). Both notices joined, whatever
    # the toggles say — see `compliance/disclosure.bundled_disclosure_line` for why it
    # deliberately does NOT track what is spoken. Written, no longer read by the publish
    # path. Step 2 of the two-step is a `drop` in a later release (hard rule 8).
    disclosure_line: Mapped[str] = mapped_column(Text, nullable=False)
    # THE SPLIT (D-163). SEC-COMP §2 has always stated two invariants — "the caller is
    # told this is an AI" (TRAI/UCC) and "the caller is told the call is recorded" (DPDP
    # notice-and-consent) — and they shared the one column above, so a client could only
    # ever have both or neither. Two regimes, two obligations, two columns, two toggles.
    #
    # THE TEXT IS MANDATORY AND THE TOGGLE IS NOT, and the asymmetry is the design. The
    # sentence must exist because `compliance/service.check_dispatch` refuses an agent
    # with no AI disclosure ON FILE and because the truthful answer needs something to
    # say; whether it is VOLUNTEERED unprompted is the tenant's call to make, and theirs
    # to answer for as the Principal Entity.
    ai_disclosure_line: Mapped[str] = mapped_column(Text, nullable=False)
    recording_notice_line: Mapped[str] = mapped_column(Text, nullable=False)
    #: Sentence three (D-507). NO `*_enabled` TWIN, deliberately: it is spoken exactly when
    #: `caller_memory_enabled` below is on, so "remembers a caller without saying so" is
    #: not a state this schema can hold. See `calevate_shared.engine.DisclosurePosture`.
    caller_memory_notice_line: Mapped[str] = mapped_column(Text, nullable=False)
    # NO LONGER READ OR WRITTEN (D-1021): the two switches are the account's,
    # `organizations.notice_ai_enabled` / `notice_recording_enabled`, backfilled from these
    # (any agent on turned the account on) by f2477c8d623d, which re-ran c4e8a2f61d93's
    # backfill inside the RLS bracket it lacked. Kept with
    # their rows under hard rule 8's two-step; the next release's drop migration closes it.
    ai_disclosure_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    recording_notice_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # MAY THIS AGENT REMEMBER ITS CALLERS ACROSS CALLS? (D-503, migration c6b1f0d47e83.)
    #
    # DEFAULT FALSE, because the posture an omission must not produce is "remembers": a
    # forgotten column in an INSERT, a future importer, or a restore from
    # a dump written before this column existed must all yield an agent that keeps no
    # cross-call profile of the people who ring it.
    caller_memory_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # DOES THIS AGENT HAND A LIVE CALLER TO A PERSON (D-533, migration c4a91e60d7b3)?
    # FALSE for the reason the column above is: the posture a silence must not produce is
    # "rings somebody's personal mobile". Read by `agents/handoff.py::on_duty`, which is
    # the ONE place the destination for a publish is decided.
    handoff_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # WHEN THE ENGINE WAS LAST OBSERVED HOLDING THE CREDIT-STOP MESSAGE for this agent
    # (8 Sep 2026, migration d1a7f39c50be). NULL = it is saying its own words.
    #
    # A MIRROR OF THE ENGINE, LIKE `live_tts_voice`, AND NOT A POLICY FLAG. Whether an
    # agent SHOULD be silent is derived — `compliance.service.credits_exhausted`, one
    # predicate, no copy — so this column can never be the thing that disagrees with the
    # wallet. It records only what the vendor was observed to take, which is what makes
    # `agents.service.reconcile_inbound_answering` idempotent and free when there is
    # nothing to do, and what stops a failed PATCH from being recorded as a success.
    #
    # A TIMESTAMP RATHER THAN A BOOLEAN because "since when" is the first question asked
    # of a phone line that has gone quiet, by an operator and by the client's own console.
    inbound_silenced_at: Mapped[datetime | None]
    # AND WHY IT IS SILENT (D-564, migration f4a2c7e19d63). One word from
    # `agents.service.INBOUND_SILENCE_REASONS`, NULL exactly when the stamp above is —
    # an equivalence the table's own CHECK enforces, because a stamp with no reason is a
    # silence nothing can correctly end and a reason with no stamp is a claim about an
    # engine that is answering normally.
    #
    # It exists because the stamp acquired a SECOND writer with a different remedy: an
    # empty wallet holds the credit-stop script, and a proven-missing truthful-answer
    # directive unbinds the numbers so nothing answers at all. With the reason implied by
    # "whatever wrote it", a top-up would have ended a silence it did not cause.
    inbound_silence_reason: Mapped[str | None] = mapped_column(Text)
    # WHEN to hand over, in the client's own words, or NULL for the composed default
    # (`agents/handoff.HANDOFF_TRIGGER_DEFAULT`). A TOOL DESCRIPTION, not a prompt:
    # nothing written here reaches the system prompt, so nothing written here can touch
    # the truthful-answer directive (hard rule 5).
    handoff_trigger: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="draft")
    engine: Mapped[str] = mapped_column(String, nullable=False, server_default="fake")
    engine_agent_ref: Mapped[str | None] = mapped_column(Text)
    engine_staging_ref: Mapped[str | None] = mapped_column(Text)
    # WHEN THE CLIENT RETIRED THIS AGENT (migration e4b90d27c1f6). NOT `deleted_at`, which
    # is the erasure column the DPDP deletion path writes: archiving keeps every row and
    # every screen, it only takes the agent off the working roster. `updated_at` could not
    # order the history list — a republish, a voice change or a disclosure toggle moves it.
    archived_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class PromptVersion(PKMixin, TimestampMixin, Base):
    """Full history + rollback; published versions mirrored to git by CI (PROMPT-GUIDE §6)."""

    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("agent_id", "version"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # No `index=True`: UNIQUE(agent_id, version) leads with `agent_id`, and at the
    # version counts this table reaches no query in the repo named the single-column
    # index even before it was dropped (b9e5d2c74a18).
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # The authored STRUCTURED form (`calevate_shared.call_script.CallScript`) this version's
    # `body` was compiled from — opening line, ordered steps, FAQ, end-call rules, merge
    # variables. NULL means the version was authored as freeform text (everything written
    # before the structured builder existed); the builder represents that losslessly with
    # `CallScript.from_freeform(body)`. Stamped at INSERT beside `body`, never updated
    # (append-only). Migration c7e2b4f019ad.
    structured_script: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    compiled_t0_context: Mapped[str | None] = mapped_column(Text)
    # Operator-facing: why this version exists ("rollback to v3", "new pricing").
    # NOT compiled_t0_context — that is a build artifact OF the version, reserved by
    # D-39 for the T0 compiler (migration 2faa301dc488 split them).
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    published_at: Mapped[datetime | None]


class AgentConfigVersion(PKMixin, Base):
    """A content-addressed snapshot of an agent's composed prompt and model config, minted
    by the former owned-runtime engine (migration `d4e1c7a09b35`). No longer written; kept
    with its rows until the table is dropped (hard rule 8). Append-only
    (`db/registry.APPEND_ONLY_TABLES`).
    """

    __tablename__ = "agent_config_versions"
    __table_args__ = (
        # A sha256 hexdigest as `hashlib.sha256(...).hexdigest()` spells it. Checked in
        # the database because these columns are COMPARED — an attestation is judged by
        # `=` against one of these — and one side stored uppercase or truncated would read
        # as a permanent drift incident on an agent that is fine.
        CheckConstraint("prompt_sha256 ~ '^[0-9a-f]{64}$'", name="prompt_sha256_hex"),
        CheckConstraint("model_config_sha256 ~ '^[0-9a-f]{64}$'", name="model_config_sha256_hex"),
        # CONTENT-ADDRESSED: the same content on the same agent is the same version, so a
        # publish that changes nothing mints nothing and an attestation quoting a version
        # id resolves to exactly one content.
        UniqueConstraint("agent_id", "prompt_sha256", "model_config_sha256"),
        # A version whose prompt is empty cannot carry the truthful-answer floor, and an
        # immutable row saying the agent runs nothing is the one defect that cannot be
        # repaired afterwards. NOT VALID in `e2f5a91c8d47` — rows minted before the content
        # columns existed carry the empty default and cannot be backfilled, because the
        # bytes they digest were never stored and the table is append-only. It still binds
        # every INSERT from there on, which is the population that matters.
        CheckConstraint("length(composed_prompt) > 0", name="composed_prompt_present"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # No `index=True`: the unique constraint above leads with `agent_id`, which is every
    # lookup this table serves — `prompt_versions` two classes up makes the same call.
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    #: sha256 of `compose_engine_prompt(cfg)` as UTF-8.
    prompt_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    #: sha256 of the resolved `ModelConfig` as canonical JSON (sorted keys, no whitespace).
    model_config_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    # The content those two digests are taken over (migration `e2f5a91c8d47`).
    #: Exactly the bytes `prompt_sha256` digests.
    composed_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    #: The greeting, which the composer prepends and `AgentSnapshot.greeting` reports.
    #: Inside `composed_prompt` already; stored apart because the snapshot has its own
    #: field for it, and recovering it by string surgery on a prompt is fragile.
    opening_line: Mapped[str] = mapped_column(Text, nullable=False)
    #: Exactly the object `model_config_sha256` digests, as the same canonical JSON.
    model_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class AgentConfigAttestation(PKMixin, Base):
    """What the former owned-runtime worker reported it loaded (migration `d4e1c7a09b35`).
    No longer written; kept with its rows until the table is dropped (hard rule 8).
    Append-only (`db/registry.APPEND_ONLY_TABLES`). Holds no data principal's data.
    """

    __tablename__ = "agent_config_attestations"
    __table_args__ = (
        CheckConstraint("prompt_sha256 ~ '^[0-9a-f]{64}$'", name="prompt_sha256_hex"),
        # Exactly the read `get_agent` runs — newest attestation for one agent.
        # `observed_at DESC, id DESC` for `ix_legal_acceptances_current`'s reason: two
        # workers attesting in the same instant must still resolve deterministically
        # rather than by planner whim, and `id` is uuid_v7 so it breaks the tie by write
        # order. Declared with a DESC ordering, so autogenerate cannot faithfully diff it;
        # the migration is the source of truth for its existence.
        Index(
            "ix_agent_config_attestations_latest",
            "agent_id",
            text("observed_at DESC"),
            text("id DESC"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    #: Denormalised from the version row, deliberately: the read this table exists for is
    #: "what did the worker last attest FOR THIS AGENT", and reaching it through the
    #: version would put a join on the `get_agent` path to recover a column the writer
    #: already holds.
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    #: WHAT THE PROCESS ACTUALLY LOADED.
    agent_config_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_config_versions.id", ondelete="RESTRICT"), nullable=False
    )
    #: The worker's OWN recomputation over what is in its memory.
    prompt_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    #: WHEN THE WORKER SAW IT, on the worker's clock. Separate from `created_at` for
    #: `legal_acceptances.accepted_at`'s reason: one is the act, the other is when we
    #: wrote it down, and a worker that attests and then waits on a busy database must not
    #: have that delay read as a late load.
    observed_at: Mapped[datetime] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


EXPERIMENT_STATUSES = ("running", "concluded")

# Exactly two arms. Not a limitation we ran out of time for — a third arm needs a
# multiplicity correction (the family-wise error rate of three pairwise 95% intervals is
# not 5%), and `agents/proportions.py` implements none. Two labels, fixed, so the shape
# of the comparison is a property of the schema rather than of the reader's memory.
VARIANT_LABELS = ("A", "B")

# Traffic split in basis points, so a 50/50 is 5000/5000 and an INTEGER column can hold
# a 2.5% ramp. The two variants of an experiment must sum to 10000 — enforced by
# `agents/experiments.py` on the only path that writes them, because a CHECK cannot see
# its sibling row.
SPLIT_TOTAL_BP = 10_000
# A ramp below 5% cannot reach `MIN_CALLS_PER_VARIANT` in any campaign this platform
# dials, so an experiment configured that way is one that can only ever report "not
# enough data" — a control that looks like it is running and can never conclude.
SPLIT_MIN_BP = 500

# What "converted" means, as SQL over the assigned call. Two definitions because the
# verticals genuinely measure different things — a receptionist resolves a call, a sales
# agent produces a lead somebody eventually wins — and hardcoding one would be wrong for
# half the clients. Two is the whole list: this mapping IS the enum, so a metric with no
# predicate cannot be stored, and the CHECK constraint in migration b3c8f27d41ae repeats
# the same two names against the database.
CONVERSION_METRICS: dict[str, str] = {
    # The call was handled without the owner: the agent answered it or booked the call
    # back the caller wanted (`crm/outcomes`). The key keeps its stored name, which the
    # CHECK in migration b3c8f27d41ae pins; the legacy word is counted until the next
    # release narrows `calls.outcome_tag` (hard rule 8).
    "call_outcome_resolved": "c.outcome_tag IN ('answered', 'call_back_booked', 'resolved')",
    # The commercial outcome: the lead this call belongs to was eventually won. Lags the
    # call by however long the client's sales cycle takes, which is why it is not the
    # default — an experiment read too early on this metric shows two zeroes.
    "lead_won": "EXISTS (SELECT 1 FROM leads l WHERE l.id = c.lead_id AND l.status = 'won')",
}
DEFAULT_CONVERSION_METRIC = "call_outcome_resolved"


class PromptExperiment(PKMixin, TimestampMixin, Base):
    """One A/B script test on one agent (ROADMAP M3).

    At most ONE may be running per agent at a time — a partial unique index in the
    migration, not a code check, because two overlapping experiments would each attribute
    the same calls and neither result would mean anything.
    """

    __tablename__ = "prompt_experiments"
    __table_args__ = (
        CheckConstraint(f"status IN {EXPERIMENT_STATUSES!r}", name="ck_prompt_experiments_status"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="running")
    conversion_metric: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[datetime] = mapped_column(nullable=False)
    concluded_at: Mapped[datetime | None]
    # Which arm the operator promoted, or NULL for an experiment that was stopped
    # without promoting either. NULL is a real answer here — "we learned nothing and
    # kept the control" is the commonest honest ending of an A/B test.
    promoted_variant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("prompt_experiment_variants.id", use_alter=True, ondelete="SET NULL")
    )


class PromptExperimentVariant(PKMixin, TimestampMixin, Base):
    """One arm: an EXISTING immutable prompt version, its disclosure line, its share of
    traffic, and the engine agent that actually speaks it.

    The body is not copied here. A variant names a `prompt_versions` row, so the script
    an experiment ran stays readable in the same history a rollback reads, and there is
    exactly one place a prompt body lives (`agents/prompts.py`'s immutability promise).

    `disclosure_line` IS copied, and is NOT NULL with a non-empty CHECK, because hard
    rule 5 says an agent always has one and a variant is what the caller actually hears.
    A variant whose disclosure could be absent would be a way to publish an undisclosed
    agent through a feature flag.
    """

    __tablename__ = "prompt_experiment_variants"
    __table_args__ = (
        UniqueConstraint("experiment_id", "label", name="uq_prompt_experiment_variants_label"),
        CheckConstraint(f"label IN {VARIANT_LABELS!r}", name="ck_prompt_experiment_variants_label"),
        CheckConstraint(
            f"weight_bp BETWEEN {SPLIT_MIN_BP} AND {SPLIT_TOTAL_BP - SPLIT_MIN_BP}",
            name="ck_prompt_experiment_variants_weight_range",
        ),
        # Hard rule 5, at the schema, in the same shape `agents.disclosure_nonempty` has.
        CheckConstraint(
            "length(btrim(disclosure_line)) > 0",
            name="ck_prompt_experiment_variants_disclosure_nonempty",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("prompt_experiments.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String, nullable=False)
    prompt_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("prompt_versions.id", ondelete="RESTRICT"), nullable=False
    )
    disclosure_line: Mapped[str] = mapped_column(Text, nullable=False)
    weight_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    # The engine's own agent for this arm. Two arms means two engine agents, because the
    # vendor contract carries the script ON the agent (`AgentConfig.system_prompt`) and
    # `start_outbound_call` takes only a ref — there is no per-call prompt override to
    # reach for. NULL until the arm is published.
    engine_agent_ref: Mapped[str | None] = mapped_column(Text)


class CallVariantAssignment(PKMixin, TimestampMixin, Base):
    """WHICH ARM THIS CALL GOT. The fact, recorded once, at the moment the call is made.

    This row is the entire reason the attribution can be trusted. The alternative —
    recomputing the bucket at read time from the call's phone number and the experiment's
    split — gives a DIFFERENT answer the moment anybody ramps the split, silently
    reassigning calls that already happened to the arm they never ran. Assignment is
    deterministic so it can be reproduced; it is stored because a reproduction is not
    evidence.

    UNIQUE on `call_id`: one call, one arm, forever. No UPDATE path exists in this
    codebase and none should be added — a correction is a data question for an operator,
    not a code path.
    """

    __tablename__ = "call_variant_assignments"
    __table_args__ = (UniqueConstraint("call_id", name="uq_call_variant_assignments_call_id"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    call_id: Mapped[UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("prompt_experiments.id", ondelete="RESTRICT"), nullable=False
    )
    variant_id: Mapped[UUID] = mapped_column(
        ForeignKey("prompt_experiment_variants.id", ondelete="RESTRICT"), nullable=False
    )


class ExtractionSchema(PKMixin, TimestampMixin, Base):
    """fields JSONB validated by Pydantic on write (DATA-MODEL §3 shape).
    Changing a schema creates a NEW version; leads render by the version active at
    extraction time (no data loss)."""

    __tablename__ = "extraction_schemas"
    __table_args__ = (UniqueConstraint("agent_id", "version"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # No `index=True`: UNIQUE(agent_id, version) leads with `agent_id` (b9e5d2c74a18).
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fields: Mapped[list[object]] = mapped_column(JSONB, nullable=False)
    published_at: Mapped[datetime | None]


#: Where a custom business's one AI draft of its lead fields stands.
LEAD_FIELD_DRAFT_STATUSES = ("queued", "running", "done", "failed")


class LeadFieldDraft(PKMixin, TimestampMixin, Base):
    """The ONE AI draft of a custom business's lead fields (founder decision 15).

    `UNIQUE(tenant_id)` is the "generated once, never again" rule: a second draft has no
    row to live in. A `failed` draft produced nothing and may be asked for again, which
    moves this same row back to `queued`. `fields` is what the model drafted (what the owner
    kept, once reviewed), kept as the
    record of what was generated; the client's later edits live in `extraction_schemas`
    as ordinary versions and never touch it.
    """

    __tablename__ = "lead_field_drafts"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_lead_field_drafts_tenant"),
        CheckConstraint(f"status IN {LEAD_FIELD_DRAFT_STATUSES!r}", name="status_enum"),
        CheckConstraint("fields IS NULL OR jsonb_typeof(fields) = 'array'", name="fields_is_array"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    fields: Mapped[list[Any] | None] = mapped_column(JSONB)
    #: The model that drafted it (a setting name, never a deployment id).
    model: Mapped[str | None] = mapped_column(Text)
    #: A machine code when `failed`; never provider text.
    error_code: Mapped[str | None] = mapped_column(Text)
    #: The user or operator who asked; NULL when the platform asked on its own.
    requested_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: When the owner kept or discarded the draft, field by field (D-821). NULL on a `done`
    #: draft means it waits for review and has reached no agent; `fields` then holds what
    #: was drafted, and after the review only what was kept.
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


AGENT_TEST_RUN_STATUSES = ("queued", "running", "done", "failed")
#: Why an improve round stopped (D-823): it produced edits (`completed`), it had nothing new
#: to offer or its input was already answered (`no_change`), no failure was the script's or
#: the knowledge's to fix (`nothing_fixable_by_script`), the round cap or the AI allowance was
#: reached (`budget`), or it could not be made (`failed`).
IMPROVE_STOPS = ("completed", "no_change", "nothing_fixable_by_script", "budget", "failed")


class AgentTestRun(PKMixin, TimestampMixin, Base):
    """One run of the pre-launch test conversations for an agent (founder decision 11).

    Each scenario is one message sent to the agent as the engine holds it, through the
    engine's own sandboxed test chat (`agents/test_conversations.py`). `results` keeps what
    the agent said and which tools it used, so the owner can read it before switching on;
    it holds no caller data, because no caller is involved. `prompt_version` is the live
    version the engine held when the run started, so a later script change shows the run
    as out of date.
    """

    __tablename__ = "agent_test_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {AGENT_TEST_RUN_STATUSES!r}", name="status_enum"),
        CheckConstraint(
            "results IS NULL OR jsonb_typeof(results) = 'array'", name="results_is_array"
        ),
        CheckConstraint("improve_round BETWEEN 1 AND 3", name="round_range"),
        CheckConstraint(
            "scenarios IS NULL OR jsonb_typeof(scenarios) = 'array'", name="scenarios_is_array"
        ),
        CheckConstraint(
            "improvement IS NULL OR jsonb_typeof(improvement) = 'object'",
            name="improvement_is_object",
        ),
        CheckConstraint(
            f"improve_stop IS NULL OR improve_stop IN {IMPROVE_STOPS!r}", name="improve_stop_enum"
        ),
        CheckConstraint("trials BETWEEN 1 AND 5", name="trials_range"),
        CheckConstraint(
            "trials_done BETWEEN 0 AND trials AND trial_started BETWEEN trials_done AND trials",
            name="trials_done_range",
        ),
        CheckConstraint(
            "trial_results IS NULL OR jsonb_typeof(trial_results) = 'array'",
            name="trial_results_is_array",
        ),
        CheckConstraint("set_version IS NULL OR set_version >= 1", name="set_version_positive"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    results: Mapped[list[Any] | None] = mapped_column(JSONB)
    #: A machine code when `failed`; never vendor text.
    error_code: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The callers the AI wrote for this run, the saved tests and the re-asked failures
    #: (D-724); generated lines, never caller data.
    scenarios: Mapped[list[Any] | None] = mapped_column(JSONB)
    #: 1 for a first run; each "Test again" after a fix adds one, up to three.
    improve_round: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")
    #: The run whose failures this one asks again.
    retest_of: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_test_runs.id", ondelete="SET NULL")
    )
    #: Prepare the improvement proposal by itself when the run has failures.
    auto_improve: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: The latest "Improve my agent" proposal made from this run.
    improvement: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: How the run went, in the owner's words (a fallback disclosure, the standard set).
    note: Mapped[str | None] = mapped_column(Text)
    #: When "Improve my agent" was last asked for (D-748); cleared when the job finishes.
    improve_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Why the last "Improve my agent" could not be made, in the owner's words.
    improve_note: Mapped[str | None] = mapped_column(Text)
    #: The terminal reason of the last improve round (D-823), one of `IMPROVE_STOPS`.
    improve_stop: Mapped[str | None] = mapped_column(Text)
    #: What the agent was tested with (`test_conversations.inputs_fingerprint`), so "Test
    #: again" with nothing changed is refused rather than re-run.
    inputs_hash: Mapped[str | None] = mapped_column(Text)
    #: The version of the agent's test set this run asked (D-828); "Test again" keeps it.
    set_version: Mapped[int | None] = mapped_column(Integer)
    #: Tries per test (`trial_results.TRIALS`), each its own worker job.
    trials: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")
    #: The try chain's compare-and-swap guards: tries finished, and the try last claimed.
    trials_done: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    trial_started: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    #: Each finished try's results; the last try aggregates them into `results`.
    trial_results: Mapped[list[Any] | None] = mapped_column(JSONB)
    #: The owner asked for AI-written practice callers in this new set.
    practice_callers: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class AgentTestLabel(PKMixin, TimestampMixin, Base):
    """A test the owner marked wrong (D-823). The test is left out of that run's score and
    of the fixes, a saved or standing test stops running, and the label stays for calibrating
    the judge. `snapshot` holds closed-set values only (verdict, owner, probe, the judge's
    verdict and model); the conversation stays on the run."""

    __tablename__ = "agent_test_labels"
    __table_args__ = (
        CheckConstraint("label IN ('wrong')", name="label_enum"),
        CheckConstraint("char_length(test_key) BETWEEN 1 AND 120", name="test_key_length"),
        CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="snapshot_is_object"),
        UniqueConstraint("run_id", "test_key"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_test_runs.id", ondelete="CASCADE"), nullable=False
    )
    test_key: Mapped[str] = mapped_column(Text, nullable=False)
    case_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_test_cases.id", ondelete="SET NULL")
    )
    label: Mapped[str] = mapped_column(Text, nullable=False, server_default="wrong")
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))


class AgentVoiceNote(PKMixin, TimestampMixin, Base):
    """How the owner wants this agent to sound, noted after hearing a line in its voice
    (founder, 17 Nov 2026; `agents/voice_notes.py`). Every call the agent makes follows the
    active ones. `language` is a tag, or empty for every language; `source` names where it was
    taught ("Campaign: name, scenario 2.1"). Retired, never deleted.
    """

    __tablename__ = "agent_voice_notes"
    __table_args__ = (
        CheckConstraint("char_length(note) BETWEEN 1 AND 300", name="note_length"),
        CheckConstraint("char_length(language) <= 10", name="language_length"),
        CheckConstraint("char_length(source) <= 200", name="source_length"),
        Index("ix_agent_voice_notes_agent_active", "agent_id", "created_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    language: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    note: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    retired_at: Mapped[datetime | None]


class AgentHotFacts(PKMixin, TimestampMixin, Base):
    """The facts one agent knows by heart (D-896): chosen from the client's live knowledge by
    what its callers ask (`agents/hot_facts.py`) and spliced into its instructions at publish.

    One row per agent, replaced whole by each choice. `items` holds the chosen facts in
    rank order, each `{key, text, asks}`: the client's own approved words and a count, never
    a caller's words. `digest` covers the items and the switch, so a choice that changes
    nothing republishes nothing.
    """

    __tablename__ = "agent_hot_facts"
    __table_args__ = (
        UniqueConstraint("agent_id"),
        CheckConstraint("jsonb_typeof(items) = 'array'", name="items_is_array"),
        CheckConstraint("used_chars >= 0 AND budget_chars >= 0", name="chars_not_negative"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    digest: Mapped[str] = mapped_column(Text, nullable=False)
    #: The room the choice filled: the console ceiling or what the script left, the smaller.
    budget_chars: Mapped[int] = mapped_column(Integer, nullable=False)
    used_chars: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Facts it could have chosen from; the rest are looked up when asked.
    candidates: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Calls whose questions informed the choice.
    calls_read: Mapped[int] = mapped_column(Integer, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScriptLineChange(PKMixin, Base):
    """One step whose example line the platform changed on the owner's behalf, recorded so
    the change can be undone on exactly that step (migration `d7c2e9a4f6b1`, the stock
    Telugu opener of D-894). `target` is the autosaved draft or the current script; the
    lines are the trade plans' own words, never anything a caller said."""

    __tablename__ = "script_line_changes"
    __table_args__ = (
        UniqueConstraint("agent_id", "target", "stage_index", name="step"),
        CheckConstraint("target IN ('draft', 'script')", name="target_enum"),
        CheckConstraint("stage_index >= 0", name="stage_index_not_negative"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    target: Mapped[str] = mapped_column(Text, nullable=False)
    stage_index: Mapped[int] = mapped_column(Integer, nullable=False)
    before_text: Mapped[str] = mapped_column(Text, nullable=False)
    after_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class StudioVoiceModelPin(PKMixin, Base):
    """One Studio agent that migration `e5a9c3d7b2f8` put on the pinned voice model because
    it had none (D-977), recorded so the downgrade clears exactly those and never a model an
    operator chose."""

    __tablename__ = "studio_voice_model_pins"
    __table_args__ = (UniqueConstraint("agent_id", name="agent"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    model: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class PhoneNumber(PKMixin, TimestampMixin, Base):
    __tablename__ = "phone_numbers"
    __table_args__ = (
        CheckConstraint(f"series IN {NUMBER_SERIES!r}", name="series_enum"),
        CheckConstraint(f"dlt_status IN {DLT_STATUSES!r}", name="dlt_status_enum"),
        CheckConstraint(f"direction IN {NUMBER_DIRECTIONS!r}", name="direction_enum"),
        CheckConstraint(
            f"provider IS NULL OR provider IN {get_args(NumberProvider)!r}", name="provider_carrier"
        ),
        # Unique among LIVE numbers only: a released number keeps its row for the rental
        # history, and a table-wide UNIQUE would stop anyone renting it again (e3c7a1f9b542).
        Index(
            "uq_phone_numbers_e164_live",
            "e164",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id", ondelete="SET NULL"))
    #: The inbound line that answers this number (D-997); several numbers may share one.
    inbound_line_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("inbound_lines.id", ondelete="SET NULL"), index=True
    )
    e164: Mapped[str] = mapped_column(Text, nullable=False)
    series: Mapped[str] = mapped_column(String, nullable=False, server_default="standard")
    #: Who holds this number (`calevate_shared.carrier.NumberProvider`), or NULL when it is
    #: held by none this platform dials through (migrations c8f5d1b74a30, b5e1d7c3a906).
    provider: Mapped[str | None] = mapped_column(Text)
    engine_number_ref: Mapped[str | None] = mapped_column(Text)
    dlt_status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    purpose: Mapped[str | None] = mapped_column(Text)
    #: Which legs this number was bought for (`NUMBER_DIRECTIONS`). Defaults to `inbound`
    #: because that is the leg no regulation restricts: a receptionist answering a call the
    #: customer placed is not a sender making one.
    direction: Mapped[str] = mapped_column(String, nullable=False, server_default="inbound")
    #: When this connection became usable — NULL until the holder's identity is verified.
    #: A number can be BOUGHT before verification; it cannot be bound to an agent, and
    #: therefore cannot reach a handset, until this is set (`campaigns/number_catalog.py`).
    #: An instant rather than a flag because an operator asked "since when" needs an answer.
    activated_at: Mapped[datetime | None]
    #: WHAT THE CLIENT PAYS US each month for this number, in rupees, frozen at purchase
    #: from the operator-attested rate. Distinct from `monthly_rental_usd`, which is what
    #: the VENDOR charges Calevate: a price and a cost are different facts and the ledger
    #: needs both. NUMERIC, never float (hard rule 7).
    client_inr_per_month: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # D-537, migration `d1e58c7a94f2`. Did WE buy this number from the voice engine, or is
    # it the client's own connection on their own carrier account? The one column that
    # separates the two commercial models, and the one every release path reads: releasing
    # at the vendor stops a monthly charge for the first and does nothing for the second.
    engine_owned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # The VENDOR's own quote, in the vendor's own currency. The rupee lives in
    # `usage_events.unit_cost_paid`, struck each month at that month's rate; storing a
    # rupee here would freeze one exchange rate into a recurring charge. NUMERIC in both,
    # never float (hard rule 7).
    purchase_price_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    monthly_rental_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    # Given back to the vendor at this instant. The row SURVIVES a release — it is what a
    # closed month's cost query still needs — and this is what stops the meter.
    released_at: Mapped[datetime | None]
    #: The first rental period the CLIENT is charged for (D-665). NULL means from the
    #: purchase; set only on numbers recorded before D-665 shipped, to their first renewal
    #: date after it, so the period already under way then was never charged.
    rental_charged_from: Mapped[date | None] = mapped_column(Date)
    #: The number on a platform we are leaving that this one was given for (D-1099). The client
    #: pays one rent while it has both (`billing/number_rental.covered_by_old_number`).
    replaces_number_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="SET NULL")
    )


#: Why a client's rented number is held (D-860): the account was closed, or its wallet has
#: been below zero for `number_hold_after_negative_days`.
NumberHoldReason = Literal["account_closed", "wallet_negative"]
NUMBER_HOLD_REASONS: Final[tuple[NumberHoldReason, ...]] = get_args(NumberHoldReason)
#: How a hold ended: the client is no longer stopped and the number answers again, or the
#: number was given back to the voice platform.
NumberHoldEnd = Literal["resumed", "released"]
NUMBER_HOLD_ENDS: Final[tuple[NumberHoldEnd, ...]] = get_args(NumberHoldEnd)
#: Where the release date's renewal day came from: the platform's own rent instant, or only
#: our record of the number when the platform could not be read.
NumberHoldAnchor = Literal["vendor", "recorded"]
NUMBER_HOLD_ANCHORS: Final[tuple[NumberHoldAnchor, ...]] = get_args(NumberHoldAnchor)


def number_on_hold_sql(alias: str) -> str:
    """SQL true while the `phone_numbers` row aliased `alias` has an open hold. The one
    spelling every reader that must treat a held number as answering nothing uses."""
    return (
        "EXISTS (SELECT 1 FROM phone_number_holds h "
        f"WHERE h.number_id = {alias}.id AND h.ended_at IS NULL)"
    )


class PhoneNumberHold(PKMixin, TimestampMixin, Base):
    """A stopped client's rented number, held until it is resumed or released (D-860,
    migration e8c4b1d7a352). `campaigns/number_holds.py` is the one writer.

    A row with `release_at` NULL is recorded but not yet applied: the hold job reads the
    platform's rent day, sets the release date, detaches the number and queues the notice.
    The three `*_notice_at` stamps are when each email was queued, written in the
    transaction that queues it, so a tick never queues one twice.
    """

    __tablename__ = "phone_number_holds"
    __table_args__ = (
        CheckConstraint(f"reason IN {NUMBER_HOLD_REASONS!r}", name="reason_enum"),
        CheckConstraint(
            f"end_reason IS NULL OR end_reason IN {NUMBER_HOLD_ENDS!r}", name="end_reason_enum"
        ),
        CheckConstraint(
            f"anchor_source IS NULL OR anchor_source IN {NUMBER_HOLD_ANCHORS!r}",
            name="anchor_source_enum",
        ),
        CheckConstraint("(ended_at IS NULL) = (end_reason IS NULL)", name="ended_with_reason"),
        CheckConstraint("release_at IS NULL OR release_at >= held_at", name="release_after_hold"),
        # One open hold per number: the unique index the hold's insert conflicts on.
        Index(
            "uq_phone_number_holds_open",
            "number_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index(
            "ix_phone_number_holds_tenant_open",
            "tenant_id",
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    number_id: Mapped[UUID] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="CASCADE"), nullable=False
    )
    #: The agent the number was on when the hold began, for the emails: the release clears
    #: `phone_numbers.agent_id`. The hold never changes `phone_numbers.agent_id`, which is
    #: what the number answers on again when the hold ends.
    agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id", ondelete="SET NULL"))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    held_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    release_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: When the reminder is due; NULL when the hold is too short for one to be useful.
    remind_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    anchor_source: Mapped[str | None] = mapped_column(Text)
    #: When the platform confirmed nobody answers the number or calls out on it.
    detached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    start_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(Text)


class AgentHandoffMember(PKMixin, TimestampMixin, Base):
    """ONE person who can take a call from this agent (D-533, migration c4a91e60d7b3).

    THE ROSTER IS ORDERED AND THE ORDER IS THE PRODUCT. The founder's brief asks for "an
    ordered list of people who can take a call, tried in turn"; what this engine can
    actually honour is the FIRST of them who is on duty, because it latches after one
    handover (`HandoffSpec`, and the OSS line it cites). So the position is not decoration
    — it is the whole of "who gets rung", and `agents/handoff.py` is the one module that
    reads it.

    DECLARED HERE AND QUERIED IN SQL, the seam this repo already uses: the model is what
    puts the table in `Base.metadata`, which is what `check_rls_coverage` reads to prove
    `tenant_id` and the FORCEd policy (hard rule 1), and what alembic autogenerate
    compares against. The service writes the roster as one statement per edit.

    **IT REPLACES `agents.escalation_config`**, which held the same list as an unreadable
    JSONB blob with free-text hours and no reader. The migration argues the move.
    """

    __tablename__ = "agent_handoff_members"
    __table_args__ = (
        CheckConstraint("position >= 0", name="ck_agent_handoff_members_position"),
        CheckConstraint("length(btrim(label)) > 0", name="ck_agent_handoff_members_label_nonempty"),
        # E.164. Doubled with the Pydantic pattern at the boundary for the reason every
        # floor in this schema is doubled: a restore or a hand-run UPDATE during an
        # incident does not pass through a model, and this column is DIALLED.
        CheckConstraint(
            r"phone_e164 ~ '^\+[1-9][0-9]{7,18}$'",
            name="ck_agent_handoff_members_phone_e164",
        ),
        # The order is a TOTAL order, per agent, per tenant — and it is the read path too.
        Index(
            "uq_agent_handoff_members_position",
            "tenant_id",
            "agent_id",
            "position",
            unique=True,
        ),
        # One contact appears once in an agent's list: a person listed twice is a rung
        # that can never be reached.
        Index("uq_agent_handoff_members_contact", "agent_id", "contact_id", unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # CASCADE: a roster member is a property OF an agent and has no meaning without one.
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    #: WHICH BUSINESS CONTACT this rung is (D-695). The list is a selection from the
    #: client's one roster; CASCADE because removing somebody from the business removes
    #: them from every agent's list.
    contact_id: Mapped[UUID] = mapped_column(
        ForeignKey("business_contacts.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    #: `label` and `phone_e164` are the CONTACT's, copied here and refreshed in the same
    #: transaction by the one writer (`tenancy/profile_service.save_contacts`), so the
    #: dialling path keeps reading one row. Hard rule 8's first step: the next release
    #: reads them through `contact_id` and drops both.
    label: Mapped[str] = mapped_column(Text, nullable=False)
    #: PII (hard rule 6): a member of the client's staff, on their personal mobile.
    phone_e164: Mapped[str] = mapped_column(Text, nullable=False)
    #: `agents.business_hours`' shape, so ONE reader answers for both. NULL = inherit the
    #: agent's own hours, which is what a three-person shop wants.
    hours: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    note: Mapped[str | None] = mapped_column(Text)


#: Every ending a handover can have. Spelled ONCE here rather than beside the CHECK and
#: again in the service — `callbacks/models.STATUSES` establishes the pattern and the
#: reason: the migration froze what the schema accepts, this is what the running code
#: means by it.
HANDOFF_OUTCOMES: tuple[str, ...] = (
    "started",
    "connected",
    "unreached",
    "unknown",
    "abandoned",
)


class HandoffAttempt(PKMixin, TimestampMixin, Base):
    """ONE handover the agent actually fired (D-533, migration c4a91e60d7b3).

    Written by the mid-call notification, settled by the post-call pipeline. Keyed on the
    ENGINE'S EXECUTION rather than on our call row, because the notification arrives while
    the call is still in progress and the `calls` row may not exist yet — `scheduled_
    callbacks` made the identical choice for the identical reason, and here there is a
    second one: the engine allows exactly one handover per conversation, so the unique
    index records a fact the platform will enforce whatever we do.
    """

    __tablename__ = "handoff_attempts"
    __table_args__ = (
        CheckConstraint("outcome IN " + str(HANDOFF_OUTCOMES), name="ck_handoff_attempts_outcome"),
        CheckConstraint(
            "(outcome = 'started') = (settled_at IS NULL)",
            name="ck_handoff_attempts_settled",
        ),
        Index(
            "uq_handoff_attempts_execution",
            "tenant_id",
            "source_execution_id",
            unique=True,
        ),
        Index(
            "ix_handoff_attempts_open",
            "tenant_id",
            "started_at",
            postgresql_where=text("outcome = 'started'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    source_execution_id: Mapped[str] = mapped_column(Text, nullable=False)
    source_call_id: Mapped[UUID | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"))
    #: SET NULL: removing somebody from the roster must not rewrite the history of the
    #: calls they took.
    member_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_handoff_members.id", ondelete="SET NULL")
    )
    #: The number that actually rang, copied rather than only referenced — see the FK note
    #: above and the migration.
    destination_e164: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(nullable=False)
    #: The model's own words about a live conversation, REDACTED before they get here.
    reason: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, nullable=False, server_default="started")
    raw_status: Mapped[str | None] = mapped_column(Text)
    leg_duration_s: Mapped[int | None] = mapped_column(Integer)
    leg_recording_present: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    leg_cost_reported: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    callback_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scheduled_callbacks.id", ondelete="SET NULL")
    )
    settled_at: Mapped[datetime | None]


class PlatformVoiceCatalogEntry(Base):
    """ONE VOICE THE ENGINE ACCOUNT OFFERS, cached from the engine's own list (D-585).

    **WHY IT IS A TABLE AND NOT A CONSTANT.** `agents/voices.py` used to compile the
    catalogue from Sarvam's SDK enum. The engine's Sarvam provider offers a different
    subset — proved by a live `400 POST /v2/agent`, *"Provided voice: Anushka is not
    available for the provider: sarvam"* (11 Sep 2026) — and a voice the founder CLONES
    after this code ships cannot be in a compiled list at all, by construction. So the
    catalogue is read from the engine (`VoiceEngine.list_voices`) and cached here.

    **WHY THERE IS NO `tenant_id`, AND WHY THAT IS NOT AN OMISSION (hard rule 1).** This is
    a property of OUR engine ACCOUNT, not of a client: one engine account serves every
    tenant, its voice list is the same list for all of them, and there is no tenant whose
    row any of these could be. It is the same shape and the same argument as
    `platform_model_prices`, `platform_tts_prices` and `platform_engine_health`, and the
    written reason `check_rls_coverage` reads lives in `db/registry
    .RLS_EXEMPT_TENANT_COLUMNS`. Every client-facing read of it is mediated by
    `agents/hosted_voices.offered_hosted_voices`, which answers the same catalogue to every
    tenant on purpose.

    **DELIBERATELY NOT IN `APPEND_ONLY_TABLES`** (hard rule 4). Nothing here is a ledger
    entry: it is a CACHE of somebody else's list, refreshed whole, and every row is
    re-derivable by running the sync again. An UPDATE here is a cache line being refreshed,
    not a record being rewritten.
    """

    __tablename__ = "platform_voice_catalog"

    #: OUR catalogue id — `<tts_model>:<speaker>`, composed by `voices.voice_id_for`. The
    #: primary key because it is the value written into `agents.tts_voice`, so a duplicate
    #: here would be two rows claiming one stored id.
    voice_id: Mapped[str] = mapped_column(Text, primary_key=True)
    #: The identifier the ENGINE wants in the synthesizer block — a vendor voice id, or a
    #: clone's generated id. Stored beside the composed id rather than derived from it for
    #: `speech_for_voice_id`'s reason: string surgery on an id splits it in the wrong place.
    engine_voice_id: Mapped[str] = mapped_column(Text, nullable=False)
    #: The engine's own NAME for the voice. A WIRE value as well as a human one (their
    #: synthesizer block requires `voice` beside `voice_id`), and NOT derivable from the id
    #: for a cloned voice — which is the whole reason it is carried rather than computed.
    label: Mapped[str] = mapped_column(Text, nullable=False)
    #: Plain text, not an enum, for `PlatformModelPrice.model`'s reason: a row cached for a
    #: model or provider the catalogue no longer offers must still read back as itself.
    #: The PROVIDER is derived from `tts_model` on the way in (`voices
    #: .provider_of_tts_model`) and stored so a reader need not re-derive it — never
    #: stored independently of it.
    tts_model: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    #: The language codes the engine returned this voice under, ours as the picker renders
    #: them. ARRAY rather than JSONB: it is a list of short codes with no structure.
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    #: `source == "custom"` on the engine's row: cloned or added by our account. The one
    #: entry class no compiled list could ever hold.
    is_custom: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    #: When the sync that last SAW this voice ran. Read by the ops console to say how old
    #: the catalogue is, and by nothing that decides whether a voice may be offered — a
    #: stale cache is a reason to alert an operator, never a reason to silently withdraw a
    #: voice a client's live agent is speaking.
    synced_at: Mapped[datetime] = mapped_column(nullable=False)
    #: WHETHER AN OPERATOR HAS CHOSEN TO OFFER THIS VOICE (D-588) —
    #: `agents/voices.CurationState`, and the ONE thing the founder asked this table for:
    #: *only the voices they enable are selectable*, by a client for their own agent or by
    #: an admin for anyone's.
    #:
    #: It defaults to `disabled` (`voices.ARRIVAL_CURATION_STATE`) so a voice the vendor
    #: adds to their platform cannot reach a client before somebody decides. The sync
    #: NEVER writes it — `sync_voice_catalogue`'s upsert lists every other column by name —
    #: so re-reading the vendor's list can neither enable nor disable anything.
    #:
    #: It is read by `agents/hosted_voices.py` as ground zero of the client offer and by
    #: nothing on the publish path: `voices.catalogue()` still resolves a disabled voice's
    #: id, because a live agent must keep publishing the voice it is already speaking
    #: however this column has been clicked since.
    curation_state: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'disabled'")
    )
    #: When an operator last MOVED that state, or NULL for a voice nobody has looked at.
    #: Not "who" — that is `audit_log`, which is the durable record; this column exists so
    #: the console can separate "reviewed and switched off" from "never reviewed", which
    #: are the same value in the column above and completely different to a human.
    curated_at: Mapped[datetime | None] = mapped_column(nullable=True)
    #: WHEN THIS VOICE STOPPED APPEARING IN THE VOICE PLATFORM'S OWN LIST, or NULL while it
    #: is still listed. A COMPLETE listing that no longer names a voice stamps this instead
    #: of deleting the row (`sync_voice_catalogue`), and a voice that comes back clears it.
    #:
    #: **A DELETE WOULD THROW AWAY THE OPERATOR'S DECISION, WHICH IS THE ONE THING HERE
    #: THAT IS OURS.** Everything else in this row is re-derivable by running the sync
    #: again; `curation_state` is not. A voice that vanished for one listing and returned
    #: would come back as a fresh un-curated row — silently `disabled` if it had been
    #: enabled, and silently un-archived if it had been put away.
    #:
    #: Withdrawn is NOT a curation state and deliberately does not live in that column:
    #: it is the VENDOR's statement about their account, not an operator's about our
    #: product, and the two have to be readable separately — "you disabled this" and "the
    #: voice platform no longer offers this" send an operator to different places.
    #: `read_cached_catalogue` drops a withdrawn row from the catalogue entirely, so it
    #: leaves the picker exactly as a deleted row used to.
    #:
    #: Gone on EVERY engine (a deleted clone). An engine whose own list dropped the voice is in
    #: `withdrawn_from`, with when: engines on our own keys list the same provider's voices, and
    #: what one leaves out the others may still speak.
    withdrawn_at: Mapped[datetime | None] = mapped_column(nullable=True)
    withdrawn_from: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: WHY THIS ROW EXISTS (D-590) — `agents/voices.VoiceOrigin`. `synced` means a sync read
    #: it off the voice platform's list; `operator` means somebody typed its facts into the
    #: admin console's Add-a-voice form and they were verified against that list before the
    #: row was written.
    #:
    #: The two kinds of row are otherwise IDENTICAL on purpose — one shape, one `Voice`, one
    #: picker, so nothing downstream has to branch — and this column is the only thing that
    #: tells them apart. It is what lets the console open with the voices an operator added
    #: rather than with 418 vendor personas to curate, and it is deliberately NOT written by
    #: `sync_voice_catalogue`'s upsert: a re-read of the vendor's list reports what the
    #: platform has and can neither create nor revoke an operator's attestation.
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'synced'"))
    #: ENGINE-HOSTED ROWS ONLY (D-687, `agents/hosted_voices.py`); NULL on cached catalogue rows.
    #: The accent and description the engine's listing gives the voice.
    accent: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: LEGACY, no longer written (D-797): where the sealed recording behind one of OUR clones
    #: was kept to copy it into client workspaces (D-693). Read only to delete the object
    #: with its clone; dropped in a later release (hard rule 8).
    sample_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The engine's id for the CLONE behind a voice we cloned (not the voice id), which is
    #: what deleting it takes.
    engine_clone_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Our stored copy of the voice's preview: the object key, its content type, and whether
    #: it came from the engine (`vendor`) or an operator's upload (`upload`). All three or
    #: none (CHECK). Served by our own route; a vendor link never reaches a browser.
    preview_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_content_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The engine's own price band for one of its voices (`engine/catalogue.HostedVoiceBand`:
    #: `standard`, `premium`, `studio`), NULL on cached catalogue and own-key (`byok:`) rows. Every
    #: band is cached so an operator sees what the platform lists; only
    #: `catalogue.SOLD_HOSTED_BAND` can be added and offered (`hosted_voices.band_is_sold`).
    vendor_band: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The provider's word for the voice's gender, when its listing gives one (own-key voices
    #: only). Written by the sync.
    gender: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The name an operator gives a voice, which clients see instead of the provider's
    #: `label` (D-721). Never written by the sync, so a refresh cannot undo it.
    display_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: An operator marked this voice as a clone of a real person's voice (D-721). Such a voice
    #: cannot be offered until the `consent_*` record below exists.
    person_clone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: The speaker's recorded consent, all set together or all NULL
    #: (`ck_platform_voice_catalog_clone_consent_whole`). Who recorded it is also in
    #: `audit_log`; it is kept here so the row carries its own evidence.
    consent_speaker_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_statement: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_given_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    consent_scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_recorded_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"), nullable=True
    )
    consent_recorded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: The signed consent document, sealed under the platform key, when one was uploaded.
    consent_document_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How the voice sounds, as an operator tagged it (`voices.TONE_TAGS`, D-1053): the client
    #: shelf's tone filter. The listing gives no tone, so the sync never writes it.
    tone_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    #: The gender an operator recorded (`voices.GENDER_TAGS`), which wins over the listing's
    #: `gender`; the platform's own voices are listed with none. Never written by the sync.
    gender_tag: Mapped[str | None] = mapped_column(Text, nullable=True)


class PipecatAgent(PKMixin, TimestampMixin, Base):
    """One agent as our own call loop holds it (D-1097): one record per holder, which is an
    agent, an inbound line, a campaign, a test copy or an experiment arm. Written only by
    `engine/voice_records`; the loop's every session is built from it.
    """

    __tablename__ = "pipecat_agents"
    __table_args__ = (
        UniqueConstraint("engine_agent_ref", name="uq_pipecat_agents_engine_agent_ref"),
        Index("ix_pipecat_agents_agent_id", "agent_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    #: The agent, or the experiment VARIANT for an arm, as `AgentConfig.agent_id` names it. No
    #: foreign key for that reason; `engine_agent_routes` is what maps the ref to an agent.
    agent_id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    #: `AgentConfig.holder`, empty for the agent's own.
    holder: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    #: `pipecat:<tenant>:<uuid>`, derived from tenant, agent and holder.
    engine_agent_ref: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    #: The whole `AgentConfig` as published, its dump-excluded fields included.
    resolved_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: What the agent can do during a call. Addresses and wording only: the secret it presents
    #: stays sealed on `engine_agent_routes`.
    tools: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: The words a stopped agent says instead of its own (`override_call_script`).
    script_override: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: Both belonged to the loop removed by D-763; no longer written, dropped in a later
    #: release (hard rule 8).
    variant_id: Mapped[UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("prompt_experiment_variants.id", ondelete="RESTRICT"),
    )
    agent_config_version_id: Mapped[UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("agent_config_versions.id", ondelete="RESTRICT"),
    )


class VoiceCall(TimestampMixin, Base):
    """One call our own loop placed or answered (D-1097). `id` is the call's `calls.id`, and
    `pipecat:<tenant_id>:<id>` is what `calls.engine_call_id` holds.

    Everything about the person on the line is in the two sealed columns, which are cleared
    three days after the call settles (`workers/voice_calls`) and by every erasure.
    """

    __tablename__ = "voice_calls"
    __table_args__ = (
        CheckConstraint("direction IN ('inbound', 'outbound')", name="direction_enum"),
        CheckConstraint("carrier IN ('plivo', 'exotel')", name="carrier_enum"),
        CheckConstraint(f"status IN {get_args(CallStatus)!r}", name="status_enum"),
        CheckConstraint(
            "settled_at IS NULL OR status NOT IN ('queued', 'ringing', 'in_progress')",
            name="settled_is_over",
        ),
        Index("ix_voice_calls_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_voice_calls_unsettled",
            "tenant_id",
            "engine_agent_ref",
            postgresql_where=text("settled_at IS NULL"),
        ),
        Index(
            "uq_voice_calls_carrier_call",
            "carrier_call_id",
            "carrier",
            unique=True,
            postgresql_where=text("carrier_call_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    engine_agent_ref: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    carrier: Mapped[str] = mapped_column(Text, nullable=False)
    #: None until the phone company has named the call.
    carrier_call_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    #: Why it ended: the loop's reason, else the phone company's. Never a person's words.
    cause: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    time_limit_s: Mapped[int] = mapped_column(Integer, nullable=False)
    #: When the loop asked for its session: somebody was connected to the agent.
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[int | None] = mapped_column(Integer)
    #: The prompt the loop was given; its report must name the same one (hard rule 5).
    prompt_sha256: Mapped[str | None] = mapped_column(Text)
    recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    handed_over_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hand_over_status: Mapped[str | None] = mapped_column(Text)
    hand_over_s: Mapped[int | None] = mapped_column(Integer)
    #: The phone company's count of the caller's whole leg, the person's part included.
    carrier_s: Mapped[int | None] = mapped_column(Integer)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    carrier_over_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Nothing more about this call is expected.
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dial_sealed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    report_sealed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


#: The two states an outbound-sender attestation can be in. A withdrawal is a NEW row
#: (hard rule 4), never an UPDATE, so the current state of a number is its latest row.
SENDER_ATTESTATION_STATES = ("attested", "withdrawn")


class OutboundSenderAttestation(PKMixin, Base):
    """A client's recorded confirmation that it was the sender of outbound calls placed
    from one ordinary (non-140/160) number, per number, with the wording's version.

    UNWRITTEN AND UNREAD SINCE D-775 (founder, 14 Oct 2026): no gate had read it since
    D-692 stopped matching a number's series to a campaign's classification, so the
    confirmation and its routes were removed. The model, the table, its rows, FORCEd RLS
    and the append-only triggers stay until the release whose migration drops the table
    (hard rule 8); `scripts/restore_drill.py` still writes one fixture row to probe them.
    """

    __tablename__ = "outbound_sender_attestations"
    __table_args__ = (
        CheckConstraint(f"state IN {SENDER_ATTESTATION_STATES!r}", name="state_enum"),
        CheckConstraint("length(btrim(statement_version)) > 0", name="statement_version_present"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    phone_number_id: Mapped[UUID] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(String, nullable=False)
    statement_version: Mapped[str] = mapped_column(Text, nullable=False)
    #: The owner who clicked. NOT NULL because an attestation nobody is named on evidences
    #: nothing — the whole point is that a person at the client accepted the obligation.
    attested_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EngineVoiceCloneCopy(PKMixin, TimestampMixin, Base):
    """One of our cloned voices, as cloned again into a client's own workspace (D-693).

    LEGACY, no longer written (D-797): client agents speak our developer clones as shared
    clones, so no copy is made. Rows made before that are read only to delete the copies when
    the clone is deleted; the table is dropped in a later release (hard rule 8).
    `voice_id` is OUR catalogue id; the two vendor ids are the copy's in `workspace_id`.
    """

    __tablename__ = "engine_voice_clone_copies"
    __table_args__ = (UniqueConstraint("tenant_id", "voice_id", "workspace_id"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    voice_id: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_id: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_voice_id: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_clone_id: Mapped[str] = mapped_column(Text, nullable=False)


LIVE_APPLY_SCOPES = ("platform", "tenant", "agent")
LIVE_APPLY_STATUSES = ("pending", "running", "done", "superseded")


class LiveApplyRun(PKMixin, TimestampMixin, Base):
    """One pass that brings the live agents in a scope up to the settings saved (D-720).

    Platform machinery read by operators (`agents/live_apply.py`), with a nullable
    `tenant_id` and no tenant policy, like `heal_incidents`. Migration `f1a7c3e9b2d4` is the
    schema of record.
    """

    __tablename__ = "live_apply_runs"
    __table_args__ = (
        CheckConstraint(
            "scope IN (" + ", ".join(repr(s) for s in LIVE_APPLY_SCOPES) + ")", name="scope_enum"
        ),
        CheckConstraint(
            "status IN (" + ", ".join(repr(s) for s in LIVE_APPLY_STATUSES) + ")",
            name="status_enum",
        ),
        CheckConstraint(
            "(scope = 'platform' AND tenant_id IS NULL AND agent_id IS NULL) OR "
            "(scope = 'tenant' AND tenant_id IS NOT NULL AND agent_id IS NULL) OR "
            "(scope = 'agent' AND tenant_id IS NOT NULL AND agent_id IS NOT NULL)",
            name="scope_target",
        ),
        CheckConstraint(
            "applied >= 0 AND failed >= 0 AND retrying >= 0", name="counts_nonnegative"
        ),
        CheckConstraint("(status = 'done') = (finished_at IS NOT NULL)", name="done_iff"),
        Index(
            "ix_live_apply_runs_open",
            "scope",
            "tenant_id",
            "agent_id",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("ix_live_apply_runs_created", text("created_at DESC")),
    )

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    total: Mapped[int | None] = mapped_column(Integer)
    applied: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    retrying: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failures: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    cursor_tenant_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    cursor_agent_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    superseded_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    walked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CallMistake(PKMixin, Base):
    """One mistake the turn checks found on one real call (D-949): a kind and the agent
    turn it was first seen on, never the words (hard rule 6). Derived from the transcript,
    so a re-driven call replaces its own rows (`agents/call_mistakes.record_call_mistakes`).
    `call_started_at` is the call's own start, so a call placed before a fix and read after
    it never counts as the mistake coming back."""

    __tablename__ = "call_mistakes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "call_id", "kind", name="uq_call_mistakes_call_kind"),
        CheckConstraint("turn_idx >= 0", name="turn_idx_non_negative"),
        Index(
            "ix_call_mistakes_agent_started", "tenant_id", "agent_id", text("call_started_at DESC")
        ),
        Index("ix_call_mistakes_call", "call_id"),
        Index("ix_call_mistakes_started", text("call_started_at DESC")),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    call_id: Mapped[UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    turn_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    call_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlatformMistakeFix(PKMixin, Base):
    """An operator's statement that one mistake kind is fixed in the platform (D-949). One
    row per statement, only ever inserted; the latest per kind is in force. Platform state:
    the kinds are the platform's rules, so there is no tenant and no `tenant_id`."""

    __tablename__ = "platform_mistake_fixes"
    __table_args__ = (
        CheckConstraint("length(btrim(note)) > 0", name="note_present"),
        Index("ix_platform_mistake_fixes_kind_latest", "kind", text("fixed_at DESC")),
    )

    kind: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    fixed_by: Mapped[UUID] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"), nullable=False
    )
    fixed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


#: `agent_mistake_fixes.state` (D-985, D-1005): the healer is writing or waiting to write the
#: fix; the fix is live and being watched (before D-1005 only); it held; it was put back; a
#: person must look; Pip's fix waits as a draft on the line or campaign for the owner.
MISTAKE_FIX_STATES: Final = ("fixing", "live", "fixed", "rolled_back", "needs_person", "proposed")
#: Why a fix stopped, where it stopped short of `fixed`.
MISTAKE_FIX_ENDINGS: Final = (
    "came_back",
    "worse",
    "owner",
    "no_script_cause",
    "waited_too_long",
    "attempts_spent",
    "script_changed",
    "agent_gone",
    # The call was on no Inbound line or campaign, so there is no script to fix (D-1005).
    "no_job",
)
MistakeFixState = Literal["fixing", "live", "fixed", "rolled_back", "needs_person", "proposed"]
#: What opened a fix: a real call showing the kind (D-985), or the sweep of live scripts
#: finding its cause before any call (D-989).
MistakeFixFoundBy = Literal["call", "script_check"]
MISTAKE_FIX_FOUND_BY: Final[tuple[MistakeFixFoundBy, ...]] = get_args(MistakeFixFoundBy)


def _among(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class AgentMistakeFix(PKMixin, TimestampMixin, Base):
    """One automatic fix of one mistake kind in one agent's script (D-985), from the first
    attempt to its end. Ids, kinds, version numbers and times only. At most one per agent and
    kind is in progress; the healer incident doing it is `incident_id`."""

    __tablename__ = "agent_mistake_fixes"
    __table_args__ = (
        CheckConstraint(_among("state", MISTAKE_FIX_STATES), name="state_enum"),
        CheckConstraint(
            f"ended_because IS NULL OR {_among('ended_because', MISTAKE_FIX_ENDINGS)}",
            name="ended_because_enum",
        ),
        CheckConstraint(
            "(state IN ('fixed', 'rolled_back', 'needs_person', 'proposed')) "
            "= (settled_at IS NOT NULL)",
            name="settled_iff",
        ),
        CheckConstraint("attempts >= 0 AND waits >= 0", name="counts_nonnegative"),
        CheckConstraint(_among("found_by", MISTAKE_FIX_FOUND_BY), name="found_by_enum"),
        Index(
            "uq_agent_mistake_fixes_active",
            "agent_id",
            "kind",
            unique=True,
            postgresql_where=text("state IN ('fixing', 'live')"),
        ),
        Index(
            "ix_agent_mistake_fixes_agent_kind",
            "tenant_id",
            "agent_id",
            "kind",
            text("created_at DESC"),
        ),
        Index("ix_agent_mistake_fixes_incident", "incident_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    found_by: Mapped[str] = mapped_column(Text, nullable=False, server_default="call")
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default="fixing")
    ended_because: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    waits: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    incident_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("heal_incidents.id", ondelete="SET NULL")
    )
    proposal_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    #: The live version before the first fix, which a rollback puts back.
    version_before: Mapped[int | None] = mapped_column(Integer)
    #: The live version the current attempt was written from: its put-live CAS.
    version_base: Mapped[int | None] = mapped_column(Integer)
    version_after: Mapped[int | None] = mapped_column(Integer)
    live_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The client user who pressed Undo; None for the healer or an operator in view-as.
    undone_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    #: Where the fix's draft was written (D-1005): the line or campaign the call was on.
    inbound_line_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("inbound_lines.id", ondelete="SET NULL")
    )
    campaign_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )


class AgentVoiceMove(PKMixin, TimestampMixin, Base):
    """The voice that stands in for an agent's own on an engine that cannot speak it (D-1097,
    `agents/engine_voices`). Read both ways: moving back gives the agent its own voice again,
    unless somebody chose another one meanwhile. Catalogue voice ids only."""

    __tablename__ = "agent_voice_moves"
    __table_args__ = (
        CheckConstraint("from_voice <> to_voice", name="moves"),
        UniqueConstraint("agent_id", "from_voice", "to_voice", name="uq_agent_voice_moves_pair"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    from_voice: Mapped[str] = mapped_column(Text, nullable=False)
    to_voice: Mapped[str] = mapped_column(Text, nullable=False)


#: `agent_speech_heals.state` (D-1089): the block is in the agent's call rules and its next
#: calls are being watched; it held; it was put back.
SpeechHealState = Literal["watching", "fixed", "rolled_back"]
SPEECH_HEAL_STATES: Final[tuple[SpeechHealState, ...]] = get_args(SpeechHealState)
#: Why a block was put back: a kind it named did not fall, or the agent's other mistakes rose.
SpeechHealEnding = Literal["came_back", "worse"]
SPEECH_HEAL_ENDINGS: Final[tuple[SpeechHealEnding, ...]] = get_args(SpeechHealEnding)


class AgentSpeechHeal(PKMixin, TimestampMixin, Base):
    """One block of rules the healer wrote into one agent's call rules from its own real
    calls (D-1089, `agents/speech_heal`). The newest watching or fixed row is the block in
    force, so the rows are the rollback history. The block quotes the agent's own redacted
    words, said on two or more calls, never a lead's name."""

    __tablename__ = "agent_speech_heals"
    __table_args__ = (
        CheckConstraint(_among("state", SPEECH_HEAL_STATES), name="state_enum"),
        CheckConstraint(
            f"ended_because IS NULL OR {_among('ended_because', SPEECH_HEAL_ENDINGS)}",
            name="ended_because_enum",
        ),
        CheckConstraint(
            "(state IN ('fixed', 'rolled_back')) = (settled_at IS NOT NULL)", name="settled_iff"
        ),
        CheckConstraint(
            "(state = 'rolled_back') = (ended_because IS NOT NULL)", name="ended_iff_rolled_back"
        ),
        CheckConstraint("block <> ''", name="block_not_blank"),
        Index(
            "uq_agent_speech_heals_watching",
            "agent_id",
            unique=True,
            postgresql_where=text("state = 'watching'"),
        ),
        Index("ix_agent_speech_heals_agent", "tenant_id", "agent_id", text("applied_at DESC")),
        Index("ix_agent_speech_heals_previous", "previous_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    kinds: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    block: Mapped[str] = mapped_column(Text, nullable=False)
    #: The words the block was built from (`speech_heal.Habits.as_json`).
    habits: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default="watching")
    ended_because: Mapped[str | None] = mapped_column(Text)
    #: The calls before the block (`speech_heal.Tally`), and after it with each kind's verdict.
    baseline: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    outcome: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: The block in force when this one went in.
    previous_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_speech_heals.id", ondelete="SET NULL")
    )
    #: The republish that carried it (`live_apply_runs`, a platform table: no foreign key).
    live_apply_run_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


#: What a company training material could be (the table is retired, D-996).
TRAINING_MATERIAL_KINDS: Final = ("file", "link", "note")


class CompanyTraining(PKMixin, TimestampMixin, Base):
    """The one training every agent of a client is given (founder, 16 Nov 2026): the owner's
    overview, the live training text, Pip's background write of it (D-1034) and a version
    moved by every save. Composed into each agent's script by
    `agents/company_training.with_training`."""

    __tablename__ = "company_trainings"
    __table_args__ = (UniqueConstraint("tenant_id"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    overview: Mapped[str | None] = mapped_column(Text)
    training: Mapped[str | None] = mapped_column(Text)
    #: The pending background write (queued, writing or failed), one at a time.
    proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: The text Pip last saved; `training` differing from it is the owner's hand edits.
    pip_training: Mapped[str | None] = mapped_column(Text)
    #: The owner's edits every rewrite carries: `{"said": [...], "removed": [...]}`.
    owner_edits: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: When Pip last wrote the training and why, for the screen.
    last_write: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))


class CompanyTrainingMaterial(PKMixin, TimestampMixin, Base):
    """RETIRED (D-996): nothing reads or writes it. The training is written from What your
    agents know instead of a list of its own. The table shipped in 0.4.24 and is dropped in a
    later release, never in the one that stopped writing it (hard rule 8)."""

    __tablename__ = "company_training_materials"
    __table_args__ = (
        CheckConstraint(f"kind IN {TRAINING_MATERIAL_KINDS!r}", name="kind_enum"),
        Index("ix_company_training_materials_tenant_id", "tenant_id", "created_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    kb_upload_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("kb_uploads.id", ondelete="SET NULL")
    )
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InboundLine(PKMixin, TimestampMixin, Base):
    """What one or more of the business's numbers say when called, in one agent's voice
    (D-997, founder 16 Nov 2026: the work owns the script, the agent is the voice).

    It has its own engine agent (`engine_agent_ref`): the agent's config over the line's own
    script, because a number is answered by one engine agent and the greeting belongs to it.
    A line may be a draft with no number (a trial's first test call rings it). Archived,
    never deleted."""

    __tablename__ = "inbound_lines"
    __table_args__ = (Index("ix_inbound_lines_agent", "agent_id"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    main_task: Mapped[str | None] = mapped_column(Text)
    #: The line's call script, a `CallScript` as JSON (as `campaigns.script`).
    script: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    script_proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: The owner's request the saved script was written from (as `campaigns.script_request`).
    script_request: Mapped[str | None] = mapped_column(Text)
    #: What the line notes from each call, in the extraction-schema field shape.
    extraction_fields: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: The details that list no longer has, as `campaigns.retired_fields` (migration
    #: e4c7a2f9d1b3, which holds the CHECK).
    retired_fields: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: Suggested changes to that list and their pass, as on `campaigns` (D-1029, migration
    #: f3b8d2a6c1e4, which holds their CHECKs).
    field_suggestions: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB)
    field_suggestions_state: Mapped[str | None] = mapped_column(Text)
    field_suggestions_inputs: Mapped[str | None] = mapped_column(Text)
    field_suggestions_dismissed: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    field_suggestions_at: Mapped[datetime | None]
    #: Which of its calls tell the owner and the team, as on `campaigns` (D-1040, migration
    #: b8e3f1c6d2a4, which holds the CHECK).
    team_alert_rule: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: Pip's pass writing missing step outcomes, as on `campaigns` (D-1036, migration
    #: c4f1a8d2e7b3, which holds the CHECK).
    step_outcomes_state: Mapped[str | None] = mapped_column(Text)
    step_outcomes_inputs: Mapped[str | None] = mapped_column(Text)
    step_outcomes_at: Mapped[datetime | None]
    #: The outcomes that pass wrote and their rules version, as on `campaigns` (migration
    #: f7a3c9d1b5e2, which holds the CHECK).
    step_outcomes_pip: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    #: Pip's repair of the script's faulted lines and its pass, as on `campaigns` (migration
    #: a6d2f8c4e1b7, which holds their CHECKs).
    script_heal_state: Mapped[str | None] = mapped_column(Text)
    script_heal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    script_heal_inputs: Mapped[str | None] = mapped_column(Text)
    script_heal_fixed: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: The agent's actions this line switches off; every other action of the agent is on.
    actions_off: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    #: The owner's "Give callers time" choice for this line; NULL lets its script decide
    #: (`agents/give_callers_time.holder_gives_time`).
    give_callers_time: Mapped[bool | None] = mapped_column(Boolean)
    engine_agent_ref: Mapped[str | None] = mapped_column(Text)
    #: When a draft's test holder was last published; it is retired once unused for an hour
    #: (`workers/campaign_engine_agents`). Not the route's `updated_at`, which sweeps rewrite.
    engine_agent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Moves on every save of the script; `published_at` is when that version went live.
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InboundLineSource(PKMixin, TimestampMixin, Base):
    """A source from What your agents know that an inbound line was written from (D-997)."""

    __tablename__ = "inbound_line_sources"
    __table_args__ = (UniqueConstraint("inbound_line_id", "kb_source_id", name="line_source"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    inbound_line_id: Mapped[UUID] = mapped_column(
        ForeignKey("inbound_lines.id", ondelete="CASCADE"), nullable=False
    )
    kb_source_id: Mapped[UUID] = mapped_column(
        ForeignKey("kb_sources.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))


#: What the adoption job did with an agent's own engine agent (D-1019).
RetirementOutcome = Literal["adopted_line", "adopted_campaign", "retired", "held", "waiting"]
RETIREMENT_OUTCOMES: Final[tuple[RetirementOutcome, ...]] = get_args(RetirementOutcome)


class AgentEngineRetirement(PKMixin, TimestampMixin, Base):
    """One agent's own engine agent, and what `agents/engine_retirement` did with it (D-1019):
    given to the line or campaign that used it (`holder_id`), retired, or held for a reason
    an operator reads. Migration `e4b9c2a7d6f3` is the schema of record."""

    __tablename__ = "agent_engine_retirements"
    __table_args__ = (
        UniqueConstraint("agent_id", "old_ref", name="uq_agent_engine_retirements_agent_ref"),
        CheckConstraint(f"outcome IN {RETIREMENT_OUTCOMES!r}", name="outcome_enum"),
        Index("ix_agent_engine_retirements_tenant", "tenant_id", "outcome"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    old_ref: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    #: The inbound line or campaign that adopted it.
    holder_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    #: Our code for why it is held or waiting; never vendor text.
    reason: Mapped[str | None] = mapped_column(Text)
