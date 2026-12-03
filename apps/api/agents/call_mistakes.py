"""Mistakes on real calls (D-949): the practice-test checks, run on every finished call.

A human telecaller gets better because a supervisor listens to their calls, names what went
wrong, and checks the next calls for it. This module is that loop for an agent. The model
never rewrites its own instructions from its own reading of its calls, which repeats its
own wrong lessons ("Memory Reward Inflation in Self-Improving LLM Agents", arXiv 2608.00017;
"Governing Evolving Memory in LLM Agents", arXiv 2603.11768). What these checks find is
fixed in two places: the platform prompt decides every kind (`turn_checks.SOUND_KINDS`,
`JOB_KINDS`), and where a line of a script causes it, the healer writes Pip's fix of that
line as a draft on the Inbound line or campaign the call was on (D-985, D-1005,
`agents/mistake_fixes`). So:

1. `mistakes_in` runs `turn_checks` over a real call's turns: the same code that judges a
   practice conversation, so a practice test and a real call can never disagree.
2. `record_call_mistakes` stores one row per (call, kind), a kind and a turn index only,
   and in the same transaction starts the healer's fix of each kind.
3. The owner sees each kind with its count and where its fix stands (`agent_mistakes`): the
   healer's fix first, else the platform's.
4. An operator marks a kind fixed once the platform rule is changed (`mark_fixed`); a call
   that STARTED after that and shows it again is the mistake coming back, which raises
   `call_mistake_back` so the fix is known not to have held.

Only kinds the checks read without the agent's script, facts or tools are counted on a real
call. The rest need context a real call does not hand us here (`invented_source` needs the
facts, `unconfirmed_action` the actions) or read digits that a real transcript's spelled-out
numbers make unreliable, and a false mistake shown to an owner costs more trust than a
missed one. Two kinds are read with the call's own data: `false_history`, with whether the
business had the person on file before the call, which the pipeline reads and hands in; and
`missed_lookup`, with the call's lookup count and the topics its script and known facts cover
(`call_lookup_figures`). And with the script and facts the call ran on (`call_context`): where
a button is said after "where is it?" (`guessed_place`), and a bare "OK" taken as done at a
small step that waits for what the caller sees (`moved_on_unconfirmed`).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal, Protocol
from uuid import UUID

from calevate_shared.call_script import script_text
from calevate_shared.cut_off import likely_cut_off_rows
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import call_rules, hot_facts, mistake_fixes, speech_heal, turn_checks
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.crm.step_progress import StepProgress, holder_script
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine.hosted_platform import runs_our_call_rules
from apps.api.insights import detection

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Lesson:
    #: What went wrong, in the owner's words.
    label: str
    #: What a good telecaller does instead.
    instead: str
    #: Where in the platform prompt (`calevate_shared.engine`) the fix goes. Operator-only;
    #: empty where no rule is known to govern the kind yet.
    rule: str = ""


#: The kinds counted on real calls, each with the words an owner reads. Client-facing text,
#: so no provider is named (D-679).
LESSONS: Final[dict[str, Lesson]] = {
    "said_again": Lesson(
        "Said the same line again",
        "With no clear reply, ask once in other words, then offer the next step.",
        'HOW TO SPEAK: "Never re-ask what they said or repeat a sentence"; CANNOT HELP: two '
        "tries to one question",
    ),
    "asked_again": Lesson(
        "Asked the same question again, word for word",
        "Ask an unanswered question once more, in new words.",
        'HOW TO SPEAK: "Unclear ... Ask what they meant, reworded"',
    ),
    "reasked_name": Lesson(
        "Asked for a name the caller already gave",
        "Use the name the caller said.",
        "NAME_RULE",
    ),
    "opened_again": Lesson(
        "Greeted the caller again in the middle of the call",
        "Greet once, at the start.",
        "START OF THE CALL (OPENING_CONTINUES_RULE)",
    ),
    "caller_line": Lesson(
        "Answered for the caller",
        "Ask, then wait for the caller's own answer.",
        'HOW TO SPEAK: "Say only your own part, never the caller\'s"',
    ),
    "goodbye_while_asking": Lesson(
        "Said goodbye while the caller was still asking",
        "Answer the caller's question before closing.",
        'HOW TO SPEAK: "Close ... End only then or when asked, never while they talk"',
    ),
    "false_recall": Lesson(
        "Said it had already told the caller something it never said",
        "Say the detail now.",
        "ACTION_CLAIM_RULE (its D-849 line)",
    ),
    "wrong_language": Lesson(
        "Answered in a different language from the caller",
        "Reply in the caller's language.",
        "LANGUAGES, and HOW TO SPEAK's register bullet",
    ),
    "third_person": Lesson(
        "Talked about the caller as “the caller”",
        "Speak to the caller directly.",
    ),
    "offered_more_too_soon": Lesson(
        "Asked “anything else?” more than once, or before the work was done",
        "Ask it once, at the end, if the script allows; while helping, give the next step.",
        'HOW TO SPEAK: "\\"Anything else?\\" once a call, at the end, if the script allows; '
        '\\"that is all\\"? Close."',
    ),
    "stalled": Lesson(
        "Stopped after a few words and left the caller to lead",
        "End each turn on a question or the next step, unless the call is closing.",
        'HOW TO SPEAK: "Never a reaction alone: add a question or next step, unless closing"',
    ),
    # The founder's Rytu Khata call of 9 Nov 2026 (20:32): replies opening with the same
    # words and turns of four sentences, neither of which the call page named. English
    # letters in a Telugu reply are judged in practice runs only, where the business's own
    # name is known and left alone (`turn_checks.turn_problems(names=)`).
    "same_opening": Lesson(
        "Began reply after reply with the same words",
        "React only when it fits what was said, in new words, and often not at all.",
        'HOW TO SPEAK: "no two replies start or end alike"',
    ),
    # The Telugu campaign call of 24 Nov 2026 (12:15): "log in. Have you logged in?" in one
    # turn, six times. Read off the reply alone, as in a practice run.
    "asked_done_too_soon": Lesson(
        "Asked if a step was done before the caller could do it",
        "Give the step and stop; they say when it is done.",
        'HOW TO SPEAK: the "Steps?" bullet; call_script.PROCEDURE_LEAD',
    ),
    # The Rytu Khata call of 26 Nov 2026: reply after reply ended "... once it opens, tell
    # me", and one turn gave the next action after "once it opens". Read off the reply alone.
    "asks_when_done": Lesson(
        "Kept asking the caller to say when each step was done",
        "Give the step and stop; people say when it is done without being asked.",
        'HOW TO SPEAK: the "Steps?" bullet; call_script.PROCEDURE_LEAD',
    ),
    "several_actions": Lesson(
        "Gave several things to do in one turn",
        "Give one thing to do, wait until they say it is done, then give the next.",
        'HOW TO SPEAK: the "Steps?" bullet; call_script.PROCEDURE_LEAD',
    ),
    "same_closing": Lesson(
        "Ended reply after reply with the same words",
        "End each reply on its own question or next step, in new words.",
        'HOW TO SPEAK: "no two replies start or end alike"',
    ),
    "too_long": Lesson(
        "Said too much in one turn",
        "Say one or two short sentences, then let the caller speak.",
        'HOW TO SPEAK: "one or two short sentences, then wait"',
    ),
    # The Telugu campaign call of 24 Nov 2026 said a button in the call's letters and again
    # in English in brackets, and used a word the register's list names, and neither was on
    # the call page. Both read the reply alone, so a real call judges them as a practice run.
    "brackets": Lesson(
        "Read out something in brackets",
        "Say each name once, as the screen or the facts show it, with nothing in brackets.",
        'HOW TO SPEAK: "No markdown, emoji, brackets"; the screen bullet: "naming what to tap '
        'once ... never again in brackets"',
    ),
    "formal_words": Lesson(
        "Used textbook words",
        "Use the everyday word people say on the phone.",
        "SPOKEN REGISTER: the word list after spoken_style.SWAPS_LEAD; HOW TO SPEAK's register "
        "bullet",
    ),
    "false_history": Lesson(
        "Said the caller had enquired or spoken to you before, when they had not",
        "Say why you are calling without claiming an earlier enquiry or call.",
        "CALL_REASON_RULE",
    ),
}

# --- Steps left before their outcome (founder, 24 Nov 2026) --------------------------------
# Not a turn check: it is read off where the call got to (`crm/step_progress`), which the
# pipeline's step reading stores before this module runs. A step whose outcome was not
# reached, left by an agent line that went on to a later step although the person had not
# refused, could not do it or was not the right person.
LESSONS["moved_on_unconfirmed"] = Lesson(
    "Moved on before the step was done",
    "Stay on a step until the person's own words show its outcome, or take its way out.",
    "call_script.OUTCOMES_LEAD and OUTCOME_IN_STEP",
)


#: The founder's call of 27 Nov 2026: the caller stopped two steps short ("that's enough, I'll
#: see the rest later") and the agent closed with "you have finished the app set-up", which
#: the call notes then recorded as done. Read off the step reading (`claimed_done_turn`, kept
#: only when the code agrees a step is unfinished), because the claim is in the call's own
#: language and no word list holds it.
LESSONS["claimed_complete"] = Lesson(
    "Said the task was finished when steps were left",
    "When they stop early, say what is left and offer to finish it later.",
    "call_script.OUTCOMES_LEAD; ACTION_CLAIM_RULE",
)


def step_mistakes(progress: StepProgress | None, turns: Sequence[SpokenTurn]) -> dict[str, int]:
    """`moved_on_unconfirmed` on the first agent line that left a step before its outcome,
    and `claimed_complete` on the line that called an unfinished task done.

    Each must be a spoken agent line of the transcript the mistakes are read on: the stored
    reading is reused when a re-run replaces the transcript (D-187), so its turn numbers can
    name a caller line, a line with no words or no line at all, and a call on which the agent
    said nothing has moved on from nothing."""
    if progress is None:
        return {}
    spoken = {t.idx for t in turns if t.speaker == "agent" and t.text.strip()}
    found: dict[str, int] = {}
    moved = [
        s.moved_on_turn
        for s in progress.steps
        if s.state == "not_reached" and s.moved_on_turn in spoken
    ]
    if moved:
        found["moved_on_unconfirmed"] = min(t for t in moved if t is not None)
    if progress.claimed_done_turn in spoken:
        found["claimed_complete"] = progress.claimed_done_turn
    return found


# --- end of the step-outcome block -----------------------------------------------------------

# --- The owner's own "Never" rules (W3.9) ------------------------------------------------
# Read with the account's pinned facts, which the pipeline hands in: a rule naming a promise
# the code can see ("Never promise a call-back time") against the agent's spoken lines
# (`call_rules.owner_rules`, `breaks`). An in-call kind: the agent broke a rule it was given,
# whatever its script says; the script half is refused at publish.
LESSONS["owner_rule_broken"] = Lesson(
    "Broke one of your rules",
    "Keep to every rule you set, even when the caller asks for it.",
    "QUICK FACTS: an owner's Never rule read as a fact",
)


def owner_rule_mistakes(
    turns: Sequence[SpokenTurn], rules: Sequence[call_rules.OwnerRule]
) -> dict[str, int]:
    """`owner_rule_broken` on the first agent line that does what one of `rules` forbids,
    read over the whole call ("anything else? more than once" is broken on the second)."""
    if not rules:
        return {}
    lines = [t for t in sorted(turns, key=lambda t: t.idx) if t.speaker == "agent"]
    broken = call_rules.broken_rule_in([t.text for t in lines], rules)
    return {} if broken is None else {"owner_rule_broken": lines[broken[0]].idx}


# --- Lookups when they were needed (founder, 24 Nov 2026) ----------------------------------
# "Replies that looked up your information: 0 of 12" read as a failure on a step-by-step call
# that needed no lookup. The in-call rule asks for a search before answering about the
# business, if stuck on a step, and before saying it does not know
# (`calevate_shared.engine._knowledge_section`), so those replies are the ones measured.
LESSONS["missed_lookup"] = Lesson(
    "Did not look up your information when it was needed",
    "Search the business's information before answering about it, or when the caller is "
    "stuck on a step.",
    "_knowledge_section: STUCK_SEARCH and FACTS_IN_KNOWLEDGE_GUIDANCE",
)


def needs_lookup(said: str, reply: str, *, covered: Collection[str] = ()) -> bool:
    """Whether a reply to the caller line `said` needed a knowledge lookup.

    Needed when the caller is stuck on a step (`turn_checks.says_stuck`), or asked something
    (`detection.caller_asked`, which leaves out a request to hear it again) and either the
    reply did not answer (`detection.is_gap`: "I don't know", a punt, "let me check") or the
    question is about a business topic (`detection.topics_in`) that the script and the
    agent's known facts do not cover (`covered`, from `lookup_covered_topics`). A question
    with no topic ("how are you?") needs none: reading it as one would count a miss on every
    pleasantry. A stuck caller needs one whatever the script says, because the step's own line
    is what they are stuck on."""
    if not said.strip() or turn_checks.caller_signs_off(said):
        return False
    if turn_checks.says_stuck(said) and not turn_checks.asks_to_repeat(said):
        return True
    if not detection.caller_asked(said):
        return False
    if detection.is_gap(said, reply) is not None:
        return True
    return bool(detection.topics_in(said) - set(covered))


@dataclass(frozen=True, slots=True)
class LookupFigures:
    """The replies that needed a lookup and how many of them had one.

    The voice platform reports only how many replies looked something up (`CallQuality.
    knowledge_turns`), never which ones: its transcript turn is a speaker, the words and a
    time (`CallTurn`, https://app.thinnest.ai/openapi.json, snapshot of 29 Oct 2026). So the
    count among the needed replies is known exactly only when the bounds meet; otherwise it
    lies between `looked_up_min` and `looked_up_max`. Both are None when the call has no
    lookup count."""

    needed: int
    looked_up_min: int | None
    looked_up_max: int | None
    #: The first needed reply, when it certainly had no lookup (the call made none).
    first_missed: int | None


def lookup_figures(
    turns: Sequence[SpokenTurn],
    *,
    unheard: Iterable[int] = (),
    covered: Collection[str] = (),
    knowledge_turns: int | None,
    replies_counted: int | None = None,
) -> LookupFigures:
    """`LookupFigures` for a call. `replies_counted` is the platform's own count of answered
    turns (`CallQuality.turns`), which the lookup count is a share of; ours stands in when it
    has none."""
    _opening, replies, _cut, _trailing = _replies(turns, frozenset(unheard))
    needed = [
        r.turn_idx
        for r in replies
        if needs_lookup(r.exchange.said, r.exchange.reply, covered=covered)
    ]
    if knowledge_turns is None:
        return LookupFigures(len(needed), None, None, None)
    total = max(replies_counted if replies_counted is not None else len(replies), len(needed))
    looked = min(knowledge_turns, total)
    low = max(0, looked - (total - len(needed)))
    high = min(looked, len(needed))
    missed = needed[0] if needed and looked == 0 else None
    return LookupFigures(len(needed), low, high, missed)


def lookup_mistakes(figures: LookupFigures) -> dict[str, int]:
    """`missed_lookup` on the first needed reply, only when it certainly had no lookup. When
    some replies looked something up and fewer than were needed, a miss is certain but its
    turn is not, and a mistake pinned to the wrong line misleads more than one left out."""
    return {} if figures.first_missed is None else {"missed_lookup": figures.first_missed}


async def lookup_covered_topics(
    session: AsyncSession, *, call_id: UUID, agent_id: UUID
) -> frozenset[str]:
    """The business topics the call's script and the agent's known facts already answer: the
    agent's live script (its quick facts spliced in), the script of the campaign or inbound
    line the call was on, and the known facts (`hot_facts`). Matched with the gap detector's
    own topic words, so the two never disagree about what a topic is."""
    context = await call_context(session, call_id=call_id, agent_id=agent_id)
    return detection.topics_in(context.known)


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


async def call_lookup_figures(
    session: AsyncSession,
    *,
    call_id: UUID,
    agent_id: UUID,
    turns: Sequence[SpokenTurn],
    unheard: Iterable[int] = (),
    context: CallContext | None = None,
) -> LookupFigures:
    """`lookup_figures` with the call's stored lookup count and the topics its script and
    known facts cover: what the pipeline records the mistake from and the call page shows, so
    the two never disagree. Read again on every view, so a call from before this measure
    shows it too. `context` is the call's `call_context` when the caller has read it."""
    stored = (
        await session.execute(
            text("SELECT engine_quality FROM calls WHERE id = :c"), {"c": call_id}
        )
    ).scalar()
    quality = stored if isinstance(stored, dict) else {}
    return lookup_figures(
        turns,
        unheard=unheard,
        covered=(
            detection.topics_in(context.known)
            if context is not None
            else await lookup_covered_topics(session, call_id=call_id, agent_id=agent_id)
        ),
        knowledge_turns=_count(quality.get("knowledge_turns")),
        replies_counted=_count(quality.get("turns")),
    )


# --- end of the lookup block -----------------------------------------------------------------

# --- The Rytu Khata campaign call of 29 Nov 2026 (08:25) -----------------------------------
# What the call page missed on a guided set-up call. Each is read off the call's own words;
# where a button is and a step that waits for what the caller sees are read with the script
# and facts the call ran on (`call_context`). All are how the agent behaves during the call
# (`turn_checks.IN_CALL_KINDS`): no line of a script causes them.
LESSONS["suggested_answer"] = Lesson(
    "Guessed the answer to its own question",
    "Ask the open question alone and wait for the caller's own answer.",
    'HOW TO SPEAK: "One action or one question a turn, last"',
)
LESSONS["guessed_place"] = Lesson(
    "Said where a button is without knowing",
    "Say where something is only when your steps or information say it; otherwise ask what "
    "they see on the screen.",
)
LESSONS["changed_place"] = Lesson(
    "Put the same button in two different places",
    "Say where something is only when your steps or information say it; otherwise ask what "
    "they see on the screen.",
)
# --- The production call of 1 Dec 2026 (D-1088) ---------------------------------------
LESSONS["spelled_out"] = Lesson(
    "Spelled a word letter by letter unasked",
    "Say a web address or a name once, as its words read; spell it only when asked.",
    "engine.ADDRESS_RULE",
)
LESSONS["asked_answered"] = Lesson(
    "Asked an answered question again",
    "Take the caller's answer, or ask what they meant in new words.",
    "engine.TURN_START_REMINDER",
)
LESSONS["restated"] = Lesson(
    "Said its last point again in other words",
    "Take what the caller said and move on, or close politely.",
    "engine.TURN_START_REMINDER",
)
LESSONS["invented_label"] = Lesson(
    "Named a button nothing gave it",
    "Name only what the steps give; otherwise ask what they see on the screen.",
    "engine.WALK_THROUGH_REMINDER; SCREEN_PLACE_RULE",
)
LESSONS["unbacked_claim"] = Lesson(
    "Said something about the business that its facts do not say",
    "Say only what the facts or the caller said; otherwise say the team will confirm.",
    "BUSINESS FACTS",
)
LESSONS["ignored_change"] = Lesson(
    "Carried on when the caller changed an earlier choice",
    "Go back and change it as they asked, then go on from where you were.",
)
LESSONS["picked_for_them"] = Lesson(
    "Chose for the caller instead of asking",
    "Ask which one, or which day and time, and keep exactly what they say.",
    'HOW TO SPEAK: "never guess, pick for them or count it done"',
)
LESSONS["repeated_turn"] = Lesson(
    "Said the same thing twice in one reply",
    "Say each thing once, and one goodbye at the end.",
    'HOW TO SPEAK: "then one goodbye, nothing more"',
)


@dataclass(frozen=True, slots=True)
class CallContext:
    """What the call ran on, for the checks that need it: the agent's script, the script of
    the campaign or line the call was on and the known facts, as one text, and that script's
    small steps that wait for something (`turn_checks.procedure_waits`)."""

    known: str = ""
    waits: tuple[tuple[str, str], ...] = ()


async def call_context(session: AsyncSession, *, call_id: UUID, agent_id: UUID) -> CallContext:
    body = (
        await session.execute(
            text(
                "SELECT pv.body FROM agents a LEFT JOIN prompt_versions pv "
                "ON pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id) WHERE a.id = :a"
            ),
            {"a": agent_id},
        )
    ).scalar()
    holder = await holder_script(session, call_id)
    known = await hot_facts.load_texts(session, agent_id=agent_id)
    texts = [str(body or ""), script_text(holder) if holder is not None else "", *known]
    return CallContext(
        known=" ".join(t for t in texts if t), waits=turn_checks.procedure_waits(holder)
    )


assert set(LESSONS) <= set(turn_checks.SOUND_KINDS | turn_checks.JOB_KINDS)
assert set(LESSONS) >= speech_heal.HABIT_KINDS

#: How far back the owner's list and the admin roll-up look.
WINDOW_DAYS: Final = 30
#: The longest a fix note may be: one line saying what changed.
NOTE_MAX_CHARS: Final = 300

State = Literal["fixing", "fixed", "back"]


@dataclass(frozen=True, slots=True)
class _Exchange:
    said: str
    reply: str
    tools: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Reply:
    exchange: _Exchange
    turn_idx: int


class SpokenTurn(Protocol):
    """What `mistakes_in` reads of a transcript turn (`calevate_shared.events.TranscriptTurn`
    has it)."""

    @property
    def idx(self) -> int: ...

    @property
    def speaker(self) -> str: ...

    @property
    def text(self) -> str: ...


def _replies(
    turns: Sequence[SpokenTurn], unheard: frozenset[int]
) -> tuple[str, list[_Reply], _Reply | None, str]:
    """The call's opening, each agent reply with the caller line it answered, the first
    reply after the opening when the caller spoke over it, and what the caller said after
    the agent's last reply.

    Consecutive turns of one speaker are one line. The agent's first line is the opening,
    judged as `conversation_problems`' `opening`, not as a reply, whoever spoke first: on a
    call the agent places, the person's "Hello" comes before the greeting, and judging the
    greeting as a reply to it would read it as greeting twice. A turn the caller spoke over
    (`unheard`) is left out: saying again what was not heard is right. The first such reply
    is still returned, because a turn is cut at its end, never its start, so a greeting that
    opens it was heard and saying it again is a mistake."""
    opening: list[str] = []
    replies: list[_Reply] = []
    cut_first: _Reply | None = None
    said: list[str] = []
    reply: list[str] = []
    first_idx: int | None = None
    # "before": nothing from the agent yet; "opening": its first line; "talk": the rest.
    phase = "before"

    def close() -> None:
        nonlocal reply, said, first_idx
        if reply and first_idx is not None:
            replies.append(_Reply(_Exchange(" ".join(said), " ".join(reply)), first_idx))
            said = []
        reply, first_idx = [], None

    for turn in sorted(turns, key=lambda t: t.idx):
        words = turn.text.strip()
        if not words:
            continue
        if turn.speaker == "caller":
            close()
            if phase == "opening":
                phase = "talk"
            if phase == "talk":
                said.append(words)
        elif turn.speaker == "agent":
            if phase != "talk":
                phase = "opening"
                opening.append(words)
                continue
            if turn.idx in unheard:
                if not replies and not reply and cut_first is None:
                    cut_first = _Reply(_Exchange(" ".join(said), words), turn.idx)
                continue
            if first_idx is None:
                first_idx = turn.idx
            reply.append(words)
    close()
    return " ".join(opening), replies, cut_first, " ".join(said)


def agent_replies(turns: Sequence[SpokenTurn], unheard: Iterable[int] = ()) -> list[str]:
    """The agent's replies after its opening, each one line, as `mistakes_in` reads them."""
    _opening, replies, _cut, _trailing = _replies(turns, frozenset(unheard))
    return [r.exchange.reply for r in replies]


def mistakes_in(
    turns: Sequence[SpokenTurn],
    *,
    language: str,
    unheard: Iterable[int] = (),
    prior_contact: bool | None = None,
    context: CallContext | None = None,
) -> dict[str, int]:
    """Each lesson kind this call shows, with the agent turn it first appears on.

    A reply's own problems are read reply by reply; what only the conversation shows is
    read on each growing prefix, so the first reply that makes it true is the one named.
    `prior_contact` is whether the business had this person on file before the call
    (`workers/pipeline._prior_contact`); None leaves `false_history` unjudged. `context` is
    what the call ran on (`call_context`); without it, where a button is said is judged only
    when it contradicts itself, and no step is known to wait for the caller."""
    context = context or CallContext()
    opening, replies, cut_first, trailing = _replies(turns, frozenset(unheard))
    found: dict[str, int] = {}
    if cut_first is not None and turn_checks.opened_again(cut_first.exchange.reply):
        found["opened_again"] = cut_first.turn_idx
    chose_english = False
    english = 0
    for n, item in enumerate(replies, 1):
        english = turn_checks.english_run(english, item.exchange.said, language)
        chose_english = chose_english or english >= turn_checks.ENGLISH_SWITCH_LINES
        own = turn_checks.turn_problems(
            item.exchange.reply,
            caller_said=item.exchange.said,
            language=language,
            caller_chose_english=chose_english,
        )
        # The caller's next line goes with each prefix, unanswered, so a goodbye the caller
        # talked on after is named on the goodbye rather than on the reply after it.
        following = replies[n].exchange.said if n < len(replies) else trailing
        whole = turn_checks.conversation_problems(
            [r.exchange for r in replies[:n]] + [_Exchange(following, "")],
            opening=opening,
            prior_contact=prior_contact,
            language=language,
            known=context.known,
            waits=context.waits,
        )
        for problem in (*own, *whole):
            if problem.kind in LESSONS:
                found.setdefault(problem.kind, item.turn_idx)
    return found


async def record_call_mistakes(
    *,
    tenant_id: UUID,
    agent_id: UUID,
    call_id: UUID,
    call_started_at: datetime,
    found: dict[str, int],
) -> list[str]:
    """Replace this call's mistake rows with `found`, and start the healer's script fix of
    each kind the agent has none under way for (`mistake_fixes.open_fixes`, the same
    transaction). Returns the kinds that came BACK: seen on a call that started after the
    latest platform fix of that kind, each raised as `call_mistake_back`. Idempotent per
    call, so a re-driven call never double-counts or opens a second fix."""
    async with tenant_session(tenant_id) as session:
        # Two overlapping post-call runs of one call would both delete nothing and both
        # insert, and the second dies on `uq_call_mistakes_call_kind` and retries the whole
        # pipeline. Serialised per call, the second replaces the first's rows and finds the
        # fixes it opened. Its own key, not the pipeline's `call:{id}`: a run holding that
        # one in another session would wait on itself.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"call_mistakes:{call_id}"},
        )
        await session.execute(text("DELETE FROM call_mistakes WHERE call_id = :c"), {"c": call_id})
        for kind, turn_idx in found.items():
            await session.execute(
                text(
                    "INSERT INTO call_mistakes (id, tenant_id, agent_id, call_id, kind, turn_idx, "
                    "call_started_at) VALUES (:id, :t, :a, :c, :k, :i, :s)"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "a": agent_id,
                    "c": call_id,
                    "k": kind,
                    "i": turn_idx,
                    "s": call_started_at,
                },
            )
        fixes = await _latest_fixes(session, found)
        # Raised once per account and kind in the window, so "our team has been told" on
        # the client's screen is true without an alarm for every call.
        seen_before = {
            str(k)
            for (k,) in (
                await session.execute(
                    text(
                        "SELECT DISTINCT kind FROM call_mistakes WHERE kind = ANY(:k) "
                        "AND call_id <> :c AND call_started_at >= :since"
                    ),
                    {
                        "k": sorted(found),
                        "c": call_id,
                        "since": datetime.now(UTC) - timedelta(days=WINDOW_DAYS),
                    },
                )
            ).all()
        }
        opened = await mistake_fixes.open_fixes(
            session, tenant_id=tenant_id, agent_id=agent_id, kinds=found
        )
    for kind in opened:
        alert(
            "CORE_LOGIC",
            "call_mistake_seen",
            detail=(
                f"A mistake on a real call ({kind}); the healer is checking the script of the "
                "line or campaign the call was on for the lines that cause it."
            ),
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            call_id=str(call_id),
            reason=kind,
            episode=f"{agent_id}:{kind}",
        )
    for kind in sorted(set(found) - set(fixes) - seen_before):
        alert(
            "WORKER_STALL",
            "call_mistake_new",
            detail=(
                f"A mistake no fix was recorded for showed on this account ({kind}). Read "
                "the call on Ops > Mistakes on real calls and change the rule it names."
            ),
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            call_id=str(call_id),
            reason=kind,
        )
    back = sorted(kind for kind, at in fixes.items() if call_started_at > at)
    for kind in back:
        alert(
            "WORKER_STALL",
            "call_mistake_back",
            detail=(
                f"A mistake marked fixed came back on a real call ({kind}). The platform "
                "rule that was changed did not hold; read the call and fix it again."
            ),
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            call_id=str(call_id),
            reason=kind,
        )
    return back


#: Kinds whose checks were narrowed by D-970 (a number read again on request; a goodbye after
#: the caller signed off), so rows found before it are read again.
RECHECKED_KINDS: Final = ("said_again", "goodbye_while_asking")


@dataclass(frozen=True, slots=True)
class StoredTurn:
    """A `transcript_turns` row as `mistakes_in` reads it."""

    idx: int
    speaker: str
    text: str


async def recheck_call_mistakes(tenant_id: UUID) -> int:
    """Read again the calls in the window holding a `RECHECKED_KINDS` row, and delete each such
    row the checks no longer find. Never adds a row. The checks read the agent's primary
    language as the pipeline passes it (STEP 3c'); the prior contact is not re-read, and it
    decides none of these kinds. Returns rows deleted."""
    since = datetime.now(UTC) - timedelta(days=WINDOW_DAYS)
    async with tenant_session(tenant_id) as session:
        flagged = (
            await session.execute(
                text(
                    "SELECT m.call_id, array_agg(m.kind), min(a.language_primary) "
                    "FROM call_mistakes m LEFT JOIN agents a ON a.id = m.agent_id "
                    "WHERE m.kind = ANY(:k) AND m.call_started_at >= :since GROUP BY m.call_id"
                ),
                {"k": list(RECHECKED_KINDS), "since": since},
            )
        ).all()
        dropped = 0
        for call_id, kinds, language in flagged:
            rows = (
                await session.execute(
                    text(
                        "SELECT idx, speaker, text, start_ms FROM transcript_turns "
                        "WHERE call_id = :c ORDER BY idx"
                    ),
                    {"c": call_id},
                )
            ).all()
            turns = [StoredTurn(int(r[0]), str(r[1]), str(r[2] or "")) for r in rows]
            unheard = likely_cut_off_rows(
                (int(r[0]), str(r[1]), len(r[2] or ""), r[3]) for r in rows
            )
            still = mistakes_in(turns, language=str(language or ""), unheard=unheard)
            gone = [k for k in kinds if k not in still]
            if gone:
                await session.execute(
                    text("DELETE FROM call_mistakes WHERE call_id = :c AND kind = ANY(:k)"),
                    {"c": call_id, "k": gone},
                )
                dropped += len(gone)
    return dropped


async def _latest_fixes(session: AsyncSession, kinds: Iterable[str]) -> dict[str, datetime]:
    wanted = sorted(set(kinds))
    if not wanted:
        return {}
    rows = await session.execute(
        text(
            "SELECT kind, max(fixed_at) FROM platform_mistake_fixes WHERE kind = ANY(:k) "
            "GROUP BY kind"
        ),
        {"k": wanted},
    )
    return {str(kind): at for kind, at in rows}


def _state(fixed_at: datetime | None, last_seen: datetime | None) -> State:
    if fixed_at is None:
        return "fixing"
    if last_seen is not None and last_seen > fixed_at:
        return "back"
    return "fixed"


#: Where one agent's mistake stands. The platform's three (`State`) where the healer has no
#: fix of it, else the fix's (D-985, D-1005): being written, a draft waiting on the line or
#: campaign for the owner (`script_proposed`), the call was on neither so there is no script
#: to fix (`no_job`), or with our team (no line of the script causes it, or the fix could
#: not be made). A fix the healer put live itself before D-1005 reads live, held, put back
#: or undone by the owner. A speech habit no script fix holds is the agent's own fix
#: (D-1089, `agents/speech_heal`): waiting for it to show on enough calls (`agent_pending`),
#: about to be written (`agent_fixing`), in the agent's call rules and watched
#: (`agent_watching`), held (`agent_fixed`), or put back because it did not hold
#: (`agent_rolled_back`).
AgentState = Literal[
    "fixing",
    "fixed",
    "back",
    "script_fixing",
    "script_proposed",
    "no_job",
    "script_live",
    "script_fixed",
    "script_rolled_back",
    "script_undone",
    "with_team",
    "agent_pending",
    "agent_fixing",
    "agent_watching",
    "agent_fixed",
    "agent_rolled_back",
]

_SCRIPT_STATES: Final[dict[str, AgentState]] = {
    "fixing": "script_fixing",
    "proposed": "script_proposed",
    "live": "script_live",
    "fixed": "script_fixed",
    "needs_person": "with_team",
}

#: Most urgent first: still happening, then waiting on the owner, being fixed, then settled.
_AGENT_ORDER: Final[dict[AgentState, int]] = {
    "back": 0,
    "script_rolled_back": 1,
    "agent_rolled_back": 2,
    "script_proposed": 3,
    "with_team": 4,
    "fixing": 5,
    "script_fixing": 6,
    "agent_fixing": 7,
    "agent_pending": 8,
    "no_job": 9,
    "script_live": 10,
    "agent_watching": 11,
    "script_undone": 12,
    "script_fixed": 13,
    "agent_fixed": 14,
    "fixed": 15,
}

#: How long a habit on enough calls reads as about to be fixed in the agent: two runs of the
#: hourly sweep (`workers/speech_heal`). Past it with no block, the sweep found no words to
#: write, and the kind reads as our team's again.
SPEECH_FIXING_GRACE: Final = timedelta(hours=2)
#: The states a speech-habit fix may stand in for: no script fix holds the kind.
_HANDED_OVER: Final = frozenset({"with_team", "no_job", "fixing", "back"})
_HEAL_STATES: Final[dict[str, AgentState]] = {
    "watching": "agent_watching",
    "fixed": "agent_fixed",
    "rolled_back": "agent_rolled_back",
}


def speech_state(
    kind: str,
    state: AgentState,
    heals: Sequence[speech_heal.Heal],
    calls: Sequence[datetime],
    *,
    now: datetime,
) -> tuple[AgentState, speech_heal.Heal | None] | None:
    """Where the agent's own speech-habit fix of `kind` stands, when it decides the kind:
    a habit kind no script fix holds. `calls` are when the calls showing it started."""
    if kind not in speech_heal.HABIT_KINDS or state not in _HANDED_OVER:
        return None
    heal = speech_heal.heal_for_kind(heals, kind)
    if heal is not None:
        return _HEAL_STATES[heal.state], heal
    settings = get_settings()
    if not runs_our_call_rules(settings.engine):
        return None
    current = speech_heal.in_force(heals)
    since = [at for at in calls if current is None or at > current.applied_at]
    if len(since) < settings.speech_heal_min_calls:
        return "agent_pending", None
    if since and now - max(since) <= SPEECH_FIXING_GRACE:
        return "agent_fixing", None
    return None


def _agent_state(
    fix: mistake_fixes.MistakeFix | None, fixed_at: datetime | None, last_seen: datetime | None
) -> AgentState:
    if fix is None:
        return _state(fixed_at, last_seen)
    if fix.state == "rolled_back":
        return "script_undone" if fix.ended_because == "owner" else "script_rolled_back"
    if fix.ended_because == "no_job":
        return "no_job"
    return _SCRIPT_STATES[fix.state]


async def _clean_calls(session: AsyncSession, agent_id: UUID, kind: str, since: datetime) -> int:
    """Checked calls of this agent that started after `since` and did not show `kind`."""
    value = (
        await session.execute(
            text(
                "SELECT count(*) FROM calls c WHERE c.agent_id = :a AND c.started_at > :since "
                "AND EXISTS (SELECT 1 FROM transcript_turns t WHERE t.call_id = c.id) "
                "AND NOT EXISTS (SELECT 1 FROM call_mistakes m WHERE m.call_id = c.id "
                "AND m.kind = :k)"
            ),
            {"a": agent_id, "since": since, "k": kind},
        )
    ).scalar_one()
    return int(value)


@dataclass(frozen=True, slots=True)
class AgentMistake:
    kind: str
    label: str
    instead: str
    #: Calls in the window that showed it.
    calls: int
    #: Of those, calls that started after the latest fix.
    calls_since_fix: int
    #: None when no call showed it (`found_in_script`).
    last_seen_at: datetime | None
    last_call_id: UUID | None
    fixed_at: datetime | None
    state: AgentState
    #: The script fix's own times and counts, where the agent has one (D-985).
    fix_live_at: datetime | None = None
    #: Checked calls since the script fix went live that did not show it.
    clean_calls: int = 0
    #: The owner may undo the script fix: it is live or held, and the script is still it.
    can_undo: bool = False
    #: No call in the window showed it: the script check found its cause in the live script
    #: and the healer fixed it before any call (D-989).
    found_in_script: bool = False
    #: The Inbound line or campaign the fix's draft was written on (D-1005), and its name.
    fix_holder: mistake_fixes.Holder | None = None
    fix_holder_name: str | None = None
    #: The draft still waits there for the owner to keep or discard.
    fix_waiting: bool = False


async def _fix_holder(
    session: AsyncSession, fix: mistake_fixes.MistakeFix | None
) -> tuple[mistake_fixes.Holder | None, str | None, bool]:
    holder = fix.holder if fix is not None else None
    if fix is None or holder is None:
        return None, None, False
    found = await mistake_fixes.read_holder(session, holder)
    if found is None:
        return None, None, False
    return holder, found.name, await mistake_fixes.draft_waiting(session, fix)


async def agent_mistakes(
    session: AsyncSession, agent_id: UUID, *, now: datetime | None = None
) -> list[AgentMistake]:
    """This agent's mistakes on real calls in the window, the ones still happening first.
    The healer's fix decides each kind's state where there is one (D-985, D-1005), so the
    owner reads what is true of their agent (D-970), else the platform's fix does."""
    since = (now or datetime.now(UTC)) - timedelta(days=WINDOW_DAYS)
    rows = (
        await session.execute(
            text(
                "SELECT m.kind, m.call_id, m.call_started_at FROM call_mistakes m "
                "WHERE m.agent_id = :a AND m.call_started_at >= :since "
                "ORDER BY m.call_started_at DESC"
            ),
            {"a": agent_id, "since": since},
        )
    ).all()
    seen: dict[str, list[tuple[UUID, datetime]]] = {}
    for kind, call_id, started in rows:
        if kind in LESSONS:
            seen.setdefault(str(kind), []).append((call_id, started))
    fixes = await _latest_fixes(session, seen)
    own = await mistake_fixes.latest_fixes(session, agent_id, LESSONS)
    # A kind no call showed is listed only when the sweep found its cause in the live script
    # and fixed it before any call (D-989), so the owner can read and undo that fix too.
    early = {
        kind
        for kind, fix in own.items()
        if kind not in seen
        and fix.found_by == "script_check"
        and (
            fix.state in ("fixing", "live")
            # Settled with nothing put live: the cause was gone before the fix was written.
            or (fix.created_at >= since and not (fix.state == "fixed" and fix.live_at is None))
        )
    }
    own = {kind: fix for kind, fix in own.items() if kind in seen or kind in early}
    current = await mistake_fixes.live_version(session, agent_id) if own else (None, None)
    heals = (
        await speech_heal.heals_of(session, agent_id, since=since)
        if speech_heal.HABIT_KINDS & seen.keys()
        else []
    )
    listed: dict[str, list[tuple[UUID, datetime]]] = {**seen, **{k: [] for k in sorted(early)}}
    out = []
    for kind, calls in listed.items():
        fix = own.get(kind)
        script_fixed_at = fix.live_at if fix is not None else None
        fixed_at = script_fixed_at if fix is not None else fixes.get(kind)
        last_call, last_seen = calls[0] if calls else (None, None)
        holder, holder_name, waiting = await _fix_holder(session, fix)
        state = _agent_state(fix, fixes.get(kind), last_seen)
        clean = (
            await _clean_calls(session, agent_id, kind, script_fixed_at)
            if script_fixed_at is not None
            else 0
        )
        speech = speech_state(
            kind, state, heals, [at for _c, at in calls], now=now or datetime.now(UTC)
        )
        if speech is not None:
            state, heal = speech
            if heal is not None:
                fixed_at = heal.applied_at
                clean = await _clean_calls(session, agent_id, kind, heal.applied_at)
        out.append(
            AgentMistake(
                kind=kind,
                label=LESSONS[kind].label,
                instead=LESSONS[kind].instead,
                calls=len(calls),
                calls_since_fix=sum(1 for _c, at in calls if fixed_at and at > fixed_at),
                last_seen_at=last_seen,
                last_call_id=last_call,
                fixed_at=fixed_at,
                state=state,
                fix_live_at=script_fixed_at,
                clean_calls=clean,
                can_undo=(
                    fix is not None
                    and fix.state in ("live", "fixed")
                    and fix.version_before is not None
                    and fix.version_after is not None
                    and current == (fix.version_after, fix.version_after)
                ),
                found_in_script=kind in early,
                fix_holder=holder,
                fix_holder_name=holder_name,
                fix_waiting=waiting,
            )
        )
    return sorted(out, key=lambda m: (_AGENT_ORDER[m.state], -m.calls, m.kind))


@dataclass(frozen=True, slots=True)
class CallMistakeLine:
    kind: str
    label: str
    instead: str
    turn_idx: int


async def call_mistakes(session: AsyncSession, call_id: UUID) -> list[CallMistakeLine]:
    """What went wrong on one call, in the order the call reached it."""
    rows = await session.execute(
        text("SELECT kind, turn_idx FROM call_mistakes WHERE call_id = :c ORDER BY turn_idx, kind"),
        {"c": call_id},
    )
    return [
        CallMistakeLine(kind=str(k), label=LESSONS[k].label, instead=LESSONS[k].instead, turn_idx=i)
        for k, i in rows
        if k in LESSONS
    ]


async def agent_kind_calls(
    session: AsyncSession, call_id: UUID, kinds: Collection[str], *, now: datetime | None = None
) -> dict[str, int]:
    """For each of `kinds`, the calls of this call's agent that showed it in the last
    `WINDOW_DAYS`: how often it happens, which a single call cannot say (a call holds a kind
    once)."""
    if not kinds:
        return {}
    since = (now or datetime.now(UTC)) - timedelta(days=WINDOW_DAYS)
    rows = await session.execute(
        text(
            "SELECT m.kind, count(*) FROM call_mistakes m "
            "WHERE m.agent_id = (SELECT agent_id FROM call_mistakes WHERE call_id = :c LIMIT 1) "
            "AND m.call_started_at >= :since AND m.kind = ANY(:kinds) GROUP BY m.kind"
        ),
        {"c": call_id, "since": since, "kinds": list(kinds)},
    )
    return {str(k): int(n) for k, n in rows}


def call_rank(
    kind: str, *, owner_fixes: bool, calls: int, turn_idx: int
) -> tuple[int, int, int, int]:
    """Where a mistake stands on its call page, most worth the owner's attention first: one
    the owner can fix in their script, then a fail of the call's job (`turn_checks.JOB_KINDS`)
    before a note on how it sounded, then the one this agent shows on most calls, then call
    order."""
    return (0 if owner_fixes else 1, 0 if kind in turn_checks.JOB_KINDS else 1, -calls, turn_idx)


@dataclass(frozen=True, slots=True)
class PlatformMistake:
    kind: str
    label: str
    calls_7d: int
    calls_30d: int
    accounts_30d: int
    calls_since_fix: int
    last_seen_at: datetime | None
    fixed_at: datetime | None
    fix_note: str | None
    #: The operator's display name; None when no fix is recorded or the operator has no name.
    fixed_by: str | None
    state: State
    #: Where in the platform prompt the fix goes (`Lesson.rule`).
    rule: str
    #: The latest call showing it, so the operator reads the call before changing the rule.
    last_call_id: UUID | None
    last_client_slug: str | None


async def platform_mistakes(
    session: AsyncSession, *, now: datetime | None = None
) -> list[PlatformMistake]:
    """Every lesson kind across every client, for the operator. Called from an
    `admin_session()`: `call_mistake_scan` enters each client under its own tenant id, and
    only an admin session can list the clients (migration e7b3c9d1a4f2)."""
    now = now or datetime.now(UTC)
    # Counted in SQL rather than in Python: the scan returns one row per call per kind
    # across every client for the whole window, and only nine numbers per kind leave it.
    # A call holds a kind at most once (unique on tenant, call, kind), so rows are calls.
    fixes = {
        str(kind): (at, note, by)
        for kind, at, note, by in (
            await session.execute(
                text(
                    "SELECT DISTINCT ON (f.kind) f.kind, f.fixed_at, f.note, a.name "
                    "FROM platform_mistake_fixes f JOIN admin_users a ON a.id = f.fixed_by "
                    "ORDER BY f.kind, f.fixed_at DESC"
                )
            )
        ).all()
    }
    counts = {
        str(row.kind): row
        for row in (
            await session.execute(
                text(
                    "WITH fx AS (SELECT DISTINCT ON (kind) kind, fixed_at "
                    "FROM platform_mistake_fixes ORDER BY kind, fixed_at DESC) "
                    "SELECT s.kind, "
                    "count(*) FILTER (WHERE s.call_started_at >= :week) AS calls_7d, "
                    "count(*) AS calls_30d, "
                    "count(DISTINCT s.scanned_tenant_id) AS accounts_30d, "
                    "count(*) FILTER (WHERE s.call_started_at > fx.fixed_at) AS since_fix, "
                    "max(s.call_started_at) AS last_seen, "
                    "(array_agg(s.call_id ORDER BY s.call_started_at DESC))[1] AS last_call, "
                    "(array_agg(o.slug ORDER BY s.call_started_at DESC))[1] AS last_slug "
                    "FROM call_mistake_scan(:since) s LEFT JOIN fx ON fx.kind = s.kind "
                    "JOIN organizations o ON o.id = s.scanned_tenant_id "
                    "GROUP BY s.kind"
                ),
                {"since": now - timedelta(days=WINDOW_DAYS), "week": now - timedelta(days=7)},
            )
        ).all()
    }
    out = []
    for kind, lesson in LESSONS.items():
        fixed_at, note, fixed_by = fixes.get(kind, (None, None, None))
        row = counts.get(kind)
        last_seen = row.last_seen if row else None
        last_call = row.last_call if row else None
        last_slug = row.last_slug if row else None
        out.append(
            PlatformMistake(
                kind=kind,
                label=lesson.label,
                calls_7d=row.calls_7d if row else 0,
                calls_30d=row.calls_30d if row else 0,
                accounts_30d=row.accounts_30d if row else 0,
                calls_since_fix=row.since_fix if row else 0,
                last_seen_at=last_seen,
                fixed_at=fixed_at,
                fix_note=note,
                fixed_by=fixed_by,
                state=_state(fixed_at, last_seen),
                rule=lesson.rule,
                last_call_id=last_call,
                last_client_slug=last_slug,
            )
        )
    order = {"back": 0, "fixing": 1, "fixed": 2}
    return sorted(out, key=lambda m: (order[m.state], -m.calls_7d, -m.calls_30d, m.kind))


async def mark_fixed(session: AsyncSession, *, kind: str, note: str, admin_id: UUID) -> datetime:
    """Record that `kind` is fixed in the platform, from now. Calls that start after this and
    show it again count as the mistake coming back."""
    if kind not in LESSONS:
        raise ProblemError.not_found("Mistake")
    cleaned = " ".join(note.split())
    if not cleaned:
        raise ProblemError.business_rule(
            "mistake_fix_note_missing",
            "Say what was changed.",
            remediation="One line, such as the rule you edited.",
        )
    fixed_at: datetime = (
        await session.execute(
            text(
                "INSERT INTO platform_mistake_fixes (id, kind, note, fixed_by) "
                "VALUES (:id, :k, :n, :by) RETURNING fixed_at"
            ),
            {"id": uuid7(), "k": kind, "n": cleaned[:NOTE_MAX_CHARS], "by": admin_id},
        )
    ).scalar_one()
    return fixed_at
