"""Stopping a call mistake before the caller hears it, on our own call loop.

`turn_checks` names what went wrong once a call is over. Here the same checks read each sentence
after the model writes it and before the voice has it. Three things can come of that:

* DROPPED: the sentence holds nothing the caller has not heard, or must wait for their answer (the
  next step while this one is being done). It is not said, and neither the transcript nor the
  model's own history holds it, so a step held back is given on a later turn.
* RETRIED: nothing would be left to say. The model is asked once more, with the reason.
* NOTED: code cannot tell what should be said instead, so the model is told one line about this
  very turn, read last and kept nowhere.

NOTHING SAID FOR THE FIRST TIME IS DROPPED: a sentence goes only if every word that means something
in it was already said, or it cannot be answered or acted on yet. A figure, a price, a time, an
answer about being an AI or being recorded, what a tool found, and a repeat the caller asked for
are said whatever the checks say.

Pure and without Pipecat, so the API's tests replay whole calls through what the loop runs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from whyb_shared import turn_checks as checks
from whyb_shared.opening_notices import says_ai, says_recorded
from whyb_shared.spoken_guard import opens_with_greeting, without_greeting
from whyb_shared.spoken_marks import BRACKETED
from whyb_shared.spoken_moves import (
    asks_when_done,
    english_steps,
    line_ending,
    names_caller_action,
    offers_call_back,
    stacked_line,
    unbacked_thing,
)

Action = Literal["dropped", "retried", "noted"]
Group = Literal["repeats", "steps", "wording", "guesses"]


class SpeechStop(BaseModel):
    """How often one kind of mistake was stopped on a call, and how. Never its words."""

    model_config = ConfigDict(extra="forbid")

    kind: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[a-z_]+$")]
    action: Action
    count: int = Field(ge=1)


def summed(stops: Iterable[SpeechStop]) -> list[SpeechStop]:
    """One entry per kind and action."""
    counts: dict[tuple[str, Action], int] = {}
    for stop in stops:
        key = (stop.kind, stop.action)
        counts[key] = counts.get(key, 0) + stop.count
    return [SpeechStop(kind=k, action=a, count=n) for (k, a), n in sorted(counts.items())]


class OpenStep(BaseModel):
    """A small step of the script that is done only when the caller says what it waits for."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(max_length=600)
    wait_for: str = Field(max_length=600)


class SpeechRules(BaseModel):
    """Which mistakes the loop stops on this call: the console's switches. A group that is off
    leaves every sentence of its kinds as the model wrote it."""

    model_config = ConfigDict(extra="forbid")

    repeats: bool = True
    steps: bool = True
    wording: bool = True
    guesses: bool = True
    #: Ask the model once more when nothing sayable is left. Off, the original line is said.
    ask_again: bool = True
    #: How long the second answer may take before the original line is said after all.
    ask_again_limit_ms: int = Field(default=2000, ge=500, le=6000)
    #: A thinking line covers that wait after this long. Sooner than a slow reply's own filler,
    #: because the caller has waited one answer already.
    ask_again_filler_ms: int = Field(default=700, ge=200, le=5000)
    #: The script's small steps that wait for something, in the order it walks them.
    steps_waiting: list[OpenStep] = Field(default_factory=list, max_length=200)


@dataclass(frozen=True, slots=True)
class Handling:
    """What is done about one kind: the switch it is under and the ways it is stopped. No ways is a
    kind that can only be counted after the call, and `why` says why."""

    group: Group | None
    ways: tuple[Action, ...]
    why: str


#: Every kind `call_mistakes.LESSONS` counts; a test holds the two to the same names.
HANDLING: Final[Mapping[str, Handling]] = {
    "said_again": Handling("repeats", ("dropped", "retried"), "word for word, with no figure"),
    "asked_again": Handling("repeats", ("retried",), "the question still has to be asked"),
    "asked_answered": Handling("repeats", ("retried",), "the question still has to be asked"),
    "restated": Handling("repeats", ("dropped", "retried"), "only when it adds no word"),
    "repeated_turn": Handling("repeats", ("dropped",), "a second goodbye or thanks too"),
    "opened_again": Handling("repeats", ("dropped", "noted"), "the greeting is cut off the line"),
    "same_opening": Handling("repeats", ("dropped",), "the reaction is cut off the line"),
    "same_closing": Handling("repeats", ("noted",), "an ending is part of the point"),
    "offered_more_too_soon": Handling("repeats", ("dropped", "retried"), "a question of its own"),
    "reasked_name": Handling("repeats", ("noted",), "asking may be confirming"),
    "several_actions": Handling("steps", ("dropped", "noted"), "the next step waits for its turn"),
    "moved_on_unconfirmed": Handling("steps", ("dropped", "retried", "noted"), "the step is known"),
    "asked_done_too_soon": Handling("steps", ("dropped", "noted"), "the step stands alone"),
    "asks_when_done": Handling("steps", ("dropped", "noted"), "the step stands alone"),
    "missed_lookup": Handling("steps", ("noted",), "only when the caller says they are stuck"),
    "stalled": Handling("steps", ("retried",), "the reaction is said, then the next thing"),
    "too_long": Handling("wording", ("noted",), "a third sentence may be the answer"),
    "brackets": Handling("wording", ("dropped",), "the marks go and the words stay"),
    "formal_words": Handling("wording", ("dropped",), "swapped for the everyday word"),
    "wrong_language": Handling("wording", ("noted",), "code cannot translate"),
    "third_person": Handling("wording", ("noted",), "code cannot rewrite the sentence"),
    "spelled_out": Handling("wording", ("noted",), "the address has to be said"),
    "caller_line": Handling("guesses", ("dropped", "noted"), "its answer to its own question"),
    "suggested_answer": Handling("guesses", ("dropped",), "the open question stands"),
    "goodbye_while_asking": Handling("guesses", ("dropped", "retried"), "the answer is said"),
    "picked_for_them": Handling("guesses", ("noted",), "before the reply is written"),
    "guessed_place": Handling("guesses", ("noted",), "before the reply is written"),
    "changed_place": Handling("guesses", ("noted",), "which place is right is not known"),
    "ignored_change": Handling("guesses", ("noted",), "before the reply is written"),
    "false_recall": Handling("guesses", ("noted",), "the figure itself may be right"),
    "invented_label": Handling("guesses", ("noted",), "the rest of the sentence may be right"),
    "unbacked_claim": Handling("guesses", ("noted",), "the rest of the sentence may be right"),
    "false_history": Handling(None, (), "the loop is not told of earlier enquiries"),
    "claimed_complete": Handling(None, (), "only a reading of the whole call shows it"),
    "owner_rule_broken": Handling(None, (), "the rule is in the instructions; code has no copy"),
}


@dataclass(frozen=True, slots=True)
class Spoken:
    """One line of the conversation so far. `cut`: the caller spoke over it."""

    speaker: Literal["agent", "caller", "tool"]
    text: str
    cut: bool = False


@dataclass(frozen=True, slots=True)
class Note:
    """One line for the model about this turn, and the kinds it is meant to prevent."""

    text: str
    kinds: tuple[str, ...]


#: A note is read on every model request it is sent with; ESTIMATE four English characters a token,
#: so about eighty tokens.
NOTE_MAX_CHARS: Final = 320
_NOTE_LEAD: Final = "For this reply only:"
_STEP_CHARS: Final = 90
_QUOTE_CHARS: Final = 160
#: A step's note is sent this many turns running. The caller may have gone on to something else
#: without the step ever being called done.
_STEP_TURNS: Final = 2
#: A question of so few words, said back to the agent, is "what?" and not a new question.
_WHAT_WORDS: Final = 2

#: What a second request says was wrong with the first answer, and what to do instead.
_AGAIN: Final[Mapping[str, str]] = {
    "said_again": "repeats what you already said. Say the next thing, or the point in new words.",
    "restated": "repeats what you just said. Take what they said and go on.",
    "repeated_turn": "repeats what you just said. Take what they said and go on.",
    "asked_again": "asks your last question again word for word. Take their answer, or ask what "
    "they meant in new words.",
    "asked_answered": "asks again what they just answered. Take their answer and go on.",
    "offered_more_too_soon": "asks again if they need anything else. If they are done, say one "
    "short goodbye; if not, give the next step.",
    "goodbye_while_asking": "says goodbye while they are asking. Answer them.",
    "moved_on_unconfirmed": "goes on before the step they are on is done. Ask what they see now.",
}

#: What a reply that got through is followed by, on the next turn only.
_AFTER: Final[Mapping[str, str]] = {
    "too_long": "Your last reply was too long: one or two short sentences now.",
    "several_actions": "Your last reply gave several things to do: give one now, then stop.",
    "asked_done_too_soon": "Do not ask if a step is done in the turn that gives it.",
    "asks_when_done": "Do not ask them to say when a step is done: give the step and stop.",
    "wrong_language": "Answer in the language they speak.",
    "third_person": 'Speak to them as "you", never about "the caller".',
    "spelled_out": "Say an address or a name as its words read; spell it only if asked.",
    "caller_line": "Say only your own part; wait for their answer.",
    "reasked_name": "They have given their name: do not ask for it again.",
    "false_recall": "Do not say you told them something before; just say it.",
    "invented_label": "Name only a button or screen your steps give; else ask what they see.",
    "guessed_place": "Say where a button is only if your steps say it; else ask what they see.",
    "changed_place": "Say where a button is only if your steps say it; else ask what they see.",
    "unbacked_claim": "Say only what your facts say; for anything else the team will confirm.",
}


#: What a note may say, so that a reply which begins to read one out can be told.
NOTE_LINES: Final = (*_AGAIN.values(), *_AFTER.values())


@lru_cache(maxsize=2048)
def _split(text: str) -> tuple[str, ...]:
    return tuple(checks.sentences(text))


@lru_cache(maxsize=4096)
def _key(sentence: str) -> tuple[str, ...]:
    return tuple(checks._words(sentence))


@lru_cache(maxsize=2048)
def _point(sentence: str) -> str:
    """`sentence` from its own point on: "Yes, we are open" says "we are open" again."""
    return checks.without_reaction(sentence)


def _holds(whole: tuple[str, ...], part: tuple[str, ...]) -> bool:
    size = len(part)
    return any(whole[at : at + size] == part for at in range(len(whole) - size + 1))


def _negative(text: str) -> bool:
    return bool(
        checks._NOT_THAT.search(text)
        or checks._CALLER_NOT.search(text)
        or checks._EN_NEGATION.search(text)
    )


def _gives_step(text: str) -> bool:
    """`text` tells the caller to do something on their phone."""
    return not checks.is_question(text) and (names_caller_action(text) or english_steps(text) > 0)


#: Asks for the moment, not for what they see: "tell me when it opens" has no question in it.
_WHEN: Final = re.compile(r"\bwhen\b", re.IGNORECASE)


def has_figure(text: str) -> bool:
    """A number, a price or a time, in digits or in words."""
    return bool(
        any(ch.isdigit() for ch in text)
        or checks._fact_words(text)
        or checks._number_values(text)
        or checks._HOUR_SAID.search(text)
    )


def wants_it_again(said: str) -> bool:
    """The caller asked to hear it again, did not hear, or was not heard whole: a repeat is then
    the right answer."""
    return (
        not said.strip()
        or checks.asks_to_repeat(said)
        or checks.broke_off(said)
        or (checks.asks_question(said) and len(_key(said)) <= _WHAT_WORDS)
        or (opens_with_greeting(said) and not without_greeting(said))
    )


def without_brackets(text: str) -> str:
    """`text` without bracket marks. A sentence that is nothing but a bracket is a direction to
    itself ("(Waiting for your reply.)") and goes; inside a sentence the words stay, set off by
    commas, because a price or a name may be in there."""
    if BRACKETED.search(text) is None:
        return text
    bare = text.strip().rstrip(".!?, ")
    opened = bare.count("(") + bare.count("[")
    # The sentence may have been cut before its closing bracket.
    whole = bare[:1] in "([" and (bare[-1:] in ")]" or not any(ch in bare for ch in ")]"))
    if whole and opened == 1 and not has_figure(bare):
        return ""
    out = BRACKETED.sub(lambda found: f", {found.group(0).strip('()[] ')}, ", text)
    out = " ".join(out.split())
    for mark in ",.!?;:":
        out = out.replace(f" {mark}", mark)
    while ",," in out or ", ," in out:
        out = out.replace(", ,", ",").replace(",,", ",")
    for mark in ".!?":
        out = out.replace(f",{mark}", mark)
    return out.strip(" ,")


@dataclass(slots=True)
class _Talk:
    """The conversation as the checks read it: exchanges, the opening apart, and what the agent has
    already said in the turn it is in."""

    opening: str = ""
    #: Replies the caller heard whole, oldest first, each with the line it answered.
    exchanges: list[tuple[str, str]] = field(default_factory=list)
    said: str = ""
    so_far: str = ""
    previous: str = ""
    previous_cut: bool = False
    tool_answered: bool = False

    @property
    def replies(self) -> list[str]:
        return [reply for _, reply in self.exchanges]


def _talk(spoken: Sequence[Spoken]) -> _Talk:
    """As `call_mistakes` folds a transcript: the agent's first words are its opening whoever spoke
    first, lines of one side in a row are one line, and a reply spoken over is no reply."""
    talk = _Talk()
    said: list[str] = []
    reply: list[str] = []
    opened = cut = tool = False
    for line in spoken:
        words = line.text.strip()
        if line.speaker == "tool":
            tool = True
        elif words and line.speaker == "agent":
            reply.append(words)
            cut = cut or line.cut
        elif words:
            if reply:
                text = " ".join(reply)
                if opened:
                    if not cut:
                        talk.exchanges.append((" ".join(said), text))
                    talk.previous, talk.previous_cut = text, cut
                else:
                    opened, talk.opening = True, text
                said, reply, cut = [], [], False
            tool = False
            said.append(words)
    if opened:
        talk.so_far = " ".join(reply)
    else:
        # Nobody has answered the agent yet: what it has said is its opening.
        talk.opening = " ".join(reply)
    talk.said, talk.tool_answered = " ".join(said), tool
    return talk


Verdict = Literal["say", "skip", "ask", "wait", "react"]


@dataclass(frozen=True, slots=True)
class _Judged:
    """`say` (perhaps with a part cut off), `skip` (nothing in it is new), `ask` (a question put
    again, which has to be asked in new words), `wait` (this and the rest belong to a later turn)
    or `react` (a stock reaction or greeting on its own, said only if nothing follows it)."""

    verdict: Verdict
    text: str
    kind: str = ""


class SpeechWatch:
    """What one call's agent has said and is about to say."""

    def __init__(
        self, rules: SpeechRules, *, language: str, given: str = "", can_search: bool = False
    ) -> None:
        self.rules = rules
        self.language = language
        self._given = given
        self._can_search = can_search
        self._counts: dict[tuple[str, Action], int] = {}
        #: The step the caller is on, where the next is looked for, and the same before the last
        #: reply, for one the caller spoke over.
        self._step: int | None = None
        self._next = 0
        self._before: tuple[int | None, int] = (None, 0)
        self._step_turns = 0
        self._after: list[str] = []
        self._places: checks.Places | None = None

    # -- the count --------------------------------------------------

    def count(self, kind: str, action: Action) -> None:
        self._counts[kind, action] = self._counts.get((kind, action), 0) + 1

    def stops(self) -> list[SpeechStop]:
        return [SpeechStop(kind=k, action=a, count=n) for (k, a), n in sorted(self._counts.items())]

    def on(self, kind: str) -> bool:
        group = HANDLING[kind].group
        return group is not None and bool(getattr(self.rules, group))

    @property
    def anything_on(self) -> bool:
        rules = self.rules
        return rules.repeats or rules.steps or rules.wording or rules.guesses

    # -- before the model is asked --------------------------------------------------

    def open_step(self, talk: _Talk) -> OpenStep | None:
        step = self._before[0] if talk.previous_cut else self._step
        return self.rules.steps_waiting[step] if step is not None else None

    def note(self, spoken: Sequence[Spoken]) -> Note | None:
        """What the model is told about the turn it is asked for; None, as on most turns, when
        there is nothing to say. Asked as often as the model is: it changes nothing here."""
        talk = _talk(spoken)
        if not talk.said or talk.so_far or not self.anything_on:
            return None
        lines: list[tuple[str, str]] = []
        if self.rules.steps:
            lines += self._step_lines(talk)
        if self.rules.guesses:
            lines += self._guess_lines(talk)
        if self.rules.repeats:
            lines += self._repeat_lines(talk)
        lines += [(kind, _AFTER[kind]) for kind in self._after if self.on(kind)]
        text, kinds = _NOTE_LEAD, []
        for kind, line in lines:
            if len(text) + 1 + len(line) <= NOTE_MAX_CHARS and line not in text:
                text = f"{text} {line}"
                kinds.append(kind)
        return Note(text, tuple(kinds)) if kinds else None

    def _step_lines(self, talk: _Talk) -> list[tuple[str, str]]:
        said = talk.said
        found: list[tuple[str, str]] = []
        step = self.open_step(talk)
        if step is not None and not wants_it_again(said):
            on = f"They are on this step: {step.action[:_STEP_CHARS].rstrip('.')}. It is done only "
            on += f"when: {step.wait_for[:_STEP_CHARS].rstrip('.')}."
            if checks.bare_line(said):
                how = "They have not shown it: ask what they see, and do not give the next step."
                found.append(("moved_on_unconfirmed", f"{on} {how}"))
            elif self._step_turns < _STEP_TURNS:
                how = "If they show it, give the next step, one only; if not, help with this one."
                found.append(("moved_on_unconfirmed", f"{on} {how}"))
        if self._can_search and checks.says_stuck(said) and not checks.asks_to_repeat(said):
            found.append(("missed_lookup", "They are stuck: search your information first."))
        return found

    def _guess_lines(self, talk: _Talk) -> list[tuple[str, str]]:
        said = talk.said
        found: list[tuple[str, str]] = []
        if checks.changed_choice(said, " ".join((talk.opening, *talk.replies))):
            how = "They changed an earlier choice: go back and change it first."
            found.append(("ignored_change", how))
        wants_call = offers_call_back(said) or bool(checks._CALL_ME_BACK.search(said))
        if wants_call and not self._named_a_time(talk):
            how = "They named no time for the call back: ask which day and time suit them."
            found.append(("picked_for_them", how))
        elif (
            any(checks._offered_numbers(s) for s in _split(talk.previous))
            and not checks._number_values(said)
            and not checks.asks_question(said)
        ):
            how = "Their answer named none of the choices you gave: ask again, pick none."
            found.append(("picked_for_them", how))
        if checks.asks_where(said):
            found.append(("guessed_place", _AFTER["guessed_place"]))
        return found

    @staticmethod
    def _named_a_time(talk: _Talk) -> bool:
        return any(
            checks._HOUR_SAID.search(said) or checks._YOUR_CHOICE.search(said)
            for said in (talk.said, *(said for said, _ in talk.exchanges))
        )

    @staticmethod
    def _repeat_lines(talk: _Talk) -> list[tuple[str, str]]:
        if not talk.previous and checks._ASKS_IF_NOW_SUITS.search(talk.opening):
            how = "You have greeted them and asked if now suits: do neither again."
            return [("opened_again", how)]
        endings = [line_ending(r, checks.REPLY_ENDING_WORDS) for r in talk.replies[-2:]]
        if (
            len(endings) == 2
            and endings[0] is not None
            and endings[0] == endings[1]
            and not checks.says_goodbye(talk.previous)
        ):
            return [("same_closing", "End this reply in other words than your last two.")]
        return []

    def note_used(self, note: Note) -> None:
        """The reply asked for with `note` has begun."""
        for kind in note.kinds:
            self.count(kind, "noted")
        if "moved_on_unconfirmed" in note.kinds:
            self._step_turns += 1

    # -- while a reply is written --------------------------------------------------

    def reply(self, spoken: Sequence[Spoken]) -> ReplyGate:
        talk = _talk(spoken)
        if talk.previous_cut:
            self._step, self._next = self._before
        return ReplyGate(self, talk)

    # -- after it --------------------------------------------------

    def reply_over(self, talk: _Talk, reply: str) -> None:
        """The reply as it was said. Called when its last sentence has gone to the voice, so what
        is worked out here holds nobody up."""
        if not reply.strip() or not self.anything_on:
            return
        self._follow_steps(reply)
        said = talk.said
        lines = [*(line for line, _ in talk.exchanges), said]
        found = [
            problem.kind
            for problem in checks.turn_problems(
                reply,
                caller_said=said,
                language=self.language,
                caller_chose_english=self._chose_english(lines),
            )
        ]
        caller = " ".join(lines)
        if checks._GIVES_NAME.search(caller) and checks._ASKS_NAME.search(reply):
            found.append("reasked_name")
        if checks.false_recall(reply, " ".join((talk.opening, *talk.replies, talk.so_far))):
            found.append("false_recall")
        if self._given:
            given = f"{self._given} {caller}"
            if not talk.tool_answered and checks.invented_label(reply, given):
                found.append("invented_label")
            elif not talk.tool_answered and unbacked_thing(reply, given):
                found.append("unbacked_claim")
            if self._places is None:
                self._places = checks.Places(self._given)
            guessed, changed = self._places.read(reply, said, looked_up=talk.tool_answered)
            found += ["guessed_place"] if guessed else []
            found += ["changed_place"] if changed else []
        self._after = [kind for kind in dict.fromkeys(found) if kind in _AFTER]

    def _chose_english(self, lines: Sequence[str]) -> bool:
        run = 0
        for line in lines:
            run = checks.english_run(run, line, self.language)
            if run >= checks.ENGLISH_SWITCH_LINES:
                return True
        return False

    def _follow_steps(self, reply: str) -> None:
        steps = self.rules.steps_waiting
        if not steps:
            return
        self._before = (self._step, self._next)
        if (
            self._step is not None
            and checks.gives_action(reply)
            and not checks._gives_step(reply, steps[self._step].action)
        ):
            self._step = None
        given = next(
            (
                at
                for at in range(self._next, len(steps))
                if checks._gives_step(reply, steps[at].action)
            ),
            None,
        )
        if given is not None:
            self._step, self._next, self._step_turns = given, given + 1, 0

    def catch_up(self, spoken: Sequence[Spoken]) -> None:
        """A call that goes on in this process: the step it was on is found again."""
        for line in spoken:
            if line.speaker == "agent":
                self._follow_steps(line.text)


class ReplyGate:
    """One reply of the model's, a sentence at a time: what is said, what is held, and whether the
    model should be asked again."""

    def __init__(self, watch: SpeechWatch, talk: _Talk, *, last_try: bool = False) -> None:
        self._watch = watch
        self._talk = talk
        self._last_try = last_try
        #: What has gone to the voice in this turn, words said before a tool ran included.
        self._said: list[str] = list(_split(talk.so_far)) if talk.so_far else []
        #: Where this reply begins in it.
        self._from = len(self._said)
        self._held: list[_Judged] = []
        self._over = False
        said = talk.said
        self._again = wants_it_again(said)
        self._asks = checks.asks_question(said)
        #: Nothing is stopped in an answer about being an AI or being recorded (hard rule 5).
        self._truthful = says_ai(said) or says_recorded(said)

    # -- what the guard asks --------------------------------------------------

    @property
    def spoke(self) -> bool:
        return len(self._said) > self._from

    @property
    def substance(self) -> bool:
        """This reply said something that is more than "okay"."""
        return any(not checks.only_reaction(s) for s in self._said[self._from :])

    @property
    def held_kind(self) -> str:
        """Why the first held sentence is held; empty when none is, or it is only a reaction."""
        return next((h.kind for h in self._held if h.verdict != "react"), "")

    @property
    def needs_another(self) -> bool:
        """Nothing sayable has come so far. True as soon as the first sentence is held, so the
        second request can start while the first answer is still being read."""
        return (
            bool(self.held_kind)
            and not self.substance
            and not self._last_try
            and self._watch.rules.ask_again
        )

    @property
    def only_reacted(self) -> bool:
        """The whole reply is a reaction to a caller who asked nothing and is doing nothing, so
        they would have to ask what comes next."""
        said, watch = self._talk.said, self._watch
        return (
            watch.on("stalled")
            and watch.rules.ask_again
            and not self._last_try
            and not self._held
            and self.spoke
            and not self.substance
            and checks.hears_stalls(watch.language)
            and bool(said)
            and not checks._asks_or_requests(said)
            and not checks._ASKS_TO_WAIT.search(said)
            and not checks.broke_off(said)
            and not checks._closes_call(said)
            and not checks.gives_action(self._talk.previous)
        )

    def second(self) -> ReplyGate:
        """The gate of the second answer: it is never asked for again."""
        gate = ReplyGate(self._watch, self._talk, last_try=True)
        gate._said = list(self._said)
        gate._from = len(gate._said)
        return gate

    def again_note(self) -> str:
        """What the model is told when it is asked again: what it wrote, and why it was not said."""
        kind = self.held_kind
        if not kind:
            return "You only reacted. Go on now with your next question or step, no new reaction."
        held = next(h.text for h in self._held if h.kind == kind)
        return (
            f'You were about to say "{held[:_QUOTE_CHARS]}". It was not said, because it '
            f"{_AGAIN.get(kind, _AGAIN['said_again'])} One or two short sentences."
        )

    # -- sentence by sentence --------------------------------------------------

    def offer(self, sentence: str) -> list[str]:
        """What to say now that the model has written `sentence`."""
        if self._over:
            return []
        judged = self._judge(sentence)
        if not judged.text or judged.verdict == "wait":
            self._over = judged.verdict == "wait"
            self._watch.count(judged.kind, "dropped")
            return []
        if judged.verdict != "say":
            # A goodbye is held to the end: the reply may go on to close the line.
            if self.substance and judged.kind != "goodbye_while_asking":
                if judged.verdict == "ask":
                    # Beside something else it may be what the reply is for.
                    return self._release(judged.text)
                self._watch.count(judged.kind, "dropped")
                return []
            self._held.append(judged)
            return []
        if judged.kind:
            self._watch.count(judged.kind, "dropped")
        if checks.only_reaction(judged.text):
            return self._release(judged.text)
        asked = [held.text for held in self._held if held.verdict == "ask"]
        self._drop_held(but="ask")
        return self._release(*asked, judged.text)

    def _release(self, *texts: str) -> list[str]:
        self._said += texts
        return list(texts)

    def _drop_held(self, *, but: str = "") -> None:
        for held in self._held:
            if held.verdict != but:
                self._watch.count(held.kind, "dropped")
        self._held.clear()

    def answered_again(self) -> None:
        """The second answer is said in place of what was held, or after a bare reaction."""
        self._watch.count(self.held_kind or "stalled", "retried")
        self._held.clear()

    def say_held(self) -> list[str]:
        """The original after all: a repeat is better than silence."""
        texts = [held.text for held in self._held]
        self._held.clear()
        return self._release(*texts)

    def tool_called(self) -> list[str]:
        """The reply goes on to a tool. What was held is said: "let me check" is right the second
        time something is checked, and a goodbye has to be said before the line closes."""
        return self.say_held()

    def close(self) -> list[str]:
        """The reply is written and the model is not asked again: what is left to say."""
        if self.substance:
            self._drop_held()
            return []
        return self.say_held()

    def over(self) -> None:
        self._watch.reply_over(self._talk, " ".join(self._said))

    # -- the checks, one sentence --------------------------------------------------

    def _judge(self, text: str) -> _Judged:
        watch, rules = self._watch, self._watch.rules
        if rules.wording:
            bare = without_brackets(text)
            if bare != text:
                if not bare:
                    return _Judged("skip", "", "brackets")
                watch.count("brackets", "dropped")
                text = bare
        if self._truthful or says_ai(text) or says_recorded(text):
            return _Judged("say", text)
        stopped = (
            (rules.repeats and self._repeats_this_turn(text))
            or (rules.guesses and self._guesses(text))
            or (rules.steps and self._steps(text))
            or (rules.repeats and self._repeats_the_call(text))
        )
        return stopped or _Judged("say", text)

    def _repeats_this_turn(self, text: str) -> _Judged | None:
        key = _key(text)
        if len(key) < 2:
            return None
        # Word for word, or a part of it in the same order: a figure in it was heard then too.
        if any(_holds(_key(earlier), key) for earlier in self._said):
            return _Judged("skip", text, "repeated_turn")
        if has_figure(text):
            return None
        if not checks.is_question(text) and any(
            not checks.is_question(earlier)
            and set(key) <= set(_key(earlier))
            and _negative(text) == _negative(earlier)
            for earlier in self._said
        ):
            return _Judged("skip", text, "repeated_turn")
        for closing in (checks._GOODBYE, checks._THANKS):
            if closing.search(text) and any(closing.search(s) for s in self._said):
                return (
                    _Judged("skip", text, "repeated_turn") if self._only_a_courtesy(text) else None
                )
        return None

    def _only_a_courtesy(self, text: str) -> bool:
        """Beside its thanks and goodbye, every word of `text` that means something was said in this
        turn, or is a courtesy."""
        rest = checks._GOODBYE.sub(" ", checks._THANKS.sub(" ", text))
        said = {word for sentence in self._said for word in _key(sentence)}
        return all(w in said or checks.only_reaction(w) for w in checks.content_words(rest))

    def _guesses(self, text: str) -> _Judged | None:
        if self._said:
            parts = [*self._said, text]
            if checks._answered_own_choice(parts) == text:
                return _Judged("wait", text, "caller_line")
            if checks.suggested_answer(parts) == text:
                return _Judged("skip", text, "suggested_answer")
        said = self._talk.said
        if (
            checks.says_goodbye(text)
            and checks.caller_asks(said)
            and not checks.says_goodbye(said)
            and not has_figure(text)
            and self._only_a_courtesy(text)
        ):
            return _Judged("skip", text, "goodbye_while_asking")
        return None

    def _steps(self, text: str) -> _Judged | None:
        said = self._talk.said
        question = checks.is_question(text)
        acts = _gives_step(text)
        given = [s for s in self._said if _gives_step(s)]
        if given and question:
            # A question of one clause: anything before a comma in it is not a check on the step.
            if checks.asks_done_too_soon(f"{given[-1]} {text}") == text:
                return _Judged("skip", text, "asked_done_too_soon")
        elif given and not acts:
            asks_more = checks._asks_wh(_WHEN.sub(" ", text))
            if asks_when_done(text) and not has_figure(text) and not asks_more:
                return _Judged("skip", text, "asks_when_done")
        elif given:
            if (
                not _negative(text)
                and not checks._ASKS_DETAIL.search(said)
                and stacked_line(f"{given[-1]} {text}")
                and not self._same_thing(given[-1], text)
            ):
                return _Judged("wait", text, "several_actions")
        elif acts and not self._again and checks.bare_line(said):
            step = self._watch.open_step(self._talk)
            if step is not None and not checks._gives_step(text, step.action):
                return _Judged("skip", text, "moved_on_unconfirmed")
        return None

    @staticmethod
    def _same_thing(given: str, text: str) -> bool:
        """More about the thing just named ("It is the round one, tap it"), not the next step. With
        nothing named, a line that opens on its verb is a step and any other is about the last."""
        names = checks._word_keys(text)
        if not names:
            return not english_steps(text)
        return checks._share(names, checks._word_keys(given))

    def _repeats_the_call(self, text: str) -> _Judged | None:
        talk = self._talk
        first = not self._said
        # To a silent line "hello?" asks whether anybody is there.
        if talk.opening and first and talk.said:
            greeted = self._greets_again(text)
            if greeted is not None:
                return greeted
        if checks.offers_more(text) and not has_figure(text):
            return self._offers_again(text)
        if first:
            reaction = self._stock_reaction(text)
            if reaction is not None:
                return reaction
        if self._again or self._asks or talk.tool_answered or checks.says_stuck(talk.said):
            return None
        before = () if talk.previous_cut else _split(talk.previous)
        key = _key(_point(text))
        word_for_word = len(key) >= checks.SAID_AGAIN_MIN_WORDS and any(
            key == _key(_point(s)) for reply in talk.replies for s in _split(reply)
        )
        if checks.is_question(text):
            if any(checks.is_question(s) and checks.same_reply(text, s) for s in before):
                return _Judged("ask", text, "asked_again")
            if before and checks.asked_answered(text, talk.previous):
                return _Judged("ask", text, "asked_answered")
            return _Judged("ask", text, "said_again") if word_for_word else None
        # "Now tap Save" is said again for the next form they fill, and is what to do there.
        if has_figure(text) or _gives_step(text):
            return None
        if word_for_word:
            return _Judged("skip", text, "said_again")
        words = checks.content_words(_point(text))
        if len(words) >= checks.RESTATED_MIN_WORDS and any(
            not checks.is_question(s)
            and words <= checks.content_words(s)
            and _negative(s) == _negative(text)
            for s in before
        ):
            return _Judged("skip", text, "restated")
        return None

    def _offers_again(self, text: str) -> _Judged | None:
        """As `turn_checks.conversation_problems` counts it: an offer after the caller said that is
        all, or a second one; an offer that follows their thanks is the close and not counted."""
        talk, done = self._talk, checks._CALLER_DONE_WITH_TOPIC
        offered = any(
            checks.offers_more(reply) and not done.search(said) for said, reply in talk.exchanges
        )
        if checks.caller_signs_off(talk.said) or (offered and not done.search(talk.said)):
            return _Judged("skip", text, "offered_more_too_soon")
        return None

    def _greets_again(self, text: str) -> _Judged | None:
        opens = not self._talk.previous and opens_with_greeting(text)
        if checks.says_goodbye(text) or not (opens or checks._SALUTATION.search(text)):
            return None
        rest = without_greeting(text)
        if any(ch.isalnum() for ch in rest):
            return _Judged("say", rest, "opened_again")
        return _Judged("react", text, "opened_again")

    def _stock_reaction(self, text: str) -> _Judged | None:
        """A reaction is dropped where one more would make it a habit, never sooner: people do
        react. Kept when the caller asked something, where "yes" is the answer."""
        talk = self._talk
        if checks._asks_or_requests(talk.said) or checks.says_goodbye(text):
            return None
        alone = checks.only_reaction(text)
        if not alone and checks.reaction_lead(text) is None:
            return None
        # A reaction that is a sentence of its own opens the reply as one before a comma does.
        lead = checks.opener(text)
        replies, limit = talk.replies, checks.STOCK_OPENER_REPLIES - 1
        same = lead is not None and sum(checks.opener(r) == lead for r in replies) >= limit
        running = len(replies) >= limit and all(
            checks.reaction_lead(reply) is not None for reply in replies[-limit:]
        )
        if not (same or running):
            return None
        if alone:
            return _Judged("react", text, "same_opening")
        return _Judged("say", checks.without_reaction(text), "same_opening")


__all__ = [
    "HANDLING",
    "NOTE_LINES",
    "NOTE_MAX_CHARS",
    "Action",
    "Handling",
    "Note",
    "OpenStep",
    "ReplyGate",
    "SpeechRules",
    "SpeechStop",
    "SpeechWatch",
    "Spoken",
    "has_figure",
    "summed",
    "wants_it_again",
    "without_brackets",
]
