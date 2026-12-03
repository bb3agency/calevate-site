"""The sentences our code writes about a call for its owner to read: how far the call got
through its script, and what a key moment says (2 Dec 2026, founder: "map all such
non-user facing content and fix them all").

One module, so the worker that writes a summary and the request that reads an old one say
the same thing, and so a guard test (`tests/after_call_owner_words_test.py`) can hold every
sentence here to the owner's vocabulary: no step name quoted on its own, no "captured" or
"suggested", no field key.

A step is always named with its number ("step 2 of 7, Sign in"): a step name alone reads as a
word the caller said ("The call stopped before \"Dashboard\"", 1 Dec 2026, on a call that
stopped at step 2 of 7, where Dashboard was the seventh).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Final

from calevate_shared.call_words import LivePattern, say

from apps.api.crm.step_progress import StepProgress

#: The code-built sentence as releases before this one wrote it into `calls.summary`:
#: a quoted step name, optionally followed by "or the N after it". Matched on read so a
#: stored summary shows the sentence this module writes now (`with_where_sentence`).
OLD_WHERE: Final = re.compile(
    r"\s*The call (?:stopped before|did not get to|reached) \"[^\"]*\""
    r"(?: and did not reach \"[^\"]*\")?(?: or the (?:step|\d+) after it)?\.",
)
#: The sentence this module writes, so composing twice replaces rather than stacks.
_NEW_WHERE: Final = re.compile(
    r"\s*(?:The call (?:went through every step of the script|got as far as step \d+[^.]*|"
    r"stopped before its first step[^.]*|ended on step \d+[^.]*)|"
    r"No step of the script was clearly done)\.",
)
#: A field label shaped as a question ("Why not using yet") reads as what the caller said.
_QUESTION: Final = LivePattern(lambda: say("review_words._QUESTION"), re.I)
#: The suffix the after-call worker wrote on a field's key-moment label before this release.
_OLD_FIELD_SUFFIX: Final = re.compile(r"\s+captured$", re.I)


def _plain(name: str) -> str:
    return " ".join(name.split()).strip().rstrip(".?!:;,")


def step_phrase(step: int, main: Sequence[int], names: Mapping[int, str]) -> str:
    """ "step 2 of 7, Sign in": the step by its number, then its name. "of N" only when the
    main steps are numbered 1..N, so the number matches the call page's list; a script whose
    side steps sit between them says "step 4, Pay"."""
    total = f" of {len(main)}" if list(main) == list(range(1, len(main) + 1)) else ""
    name = _plain(names.get(step, ""))
    return f"step {step}{total}, {name}" if name else f"step {step}{total}"


def where_sentence(
    names: Mapping[int, str],
    main: Sequence[int],
    reached: Collection[int],
    missed: Collection[int],
    *,
    judged: bool,
) -> str | None:
    """One sentence saying where the call stopped in its script's main steps, or None when
    there is nothing the code can say.

    From a reading (`judged`): every main step reached; else the furthest step reached, which
    is where the call stopped; else, with none reached, the first step when the reading says
    it was not reached, and otherwise only that no step was clearly done, because a step
    judged not reached later in the script ("Dashboard", the seventh) is not where a call
    with steps 1 to 6 unclear stopped. From the words alone, a step the agent raised and the
    caller never answered is where the call ended."""
    order = sorted(main)
    if not order:
        return None
    if not judged:
        ended = next((n for n in order if n in missed), None)
        return f"The call ended on {step_phrase(ended, order, names)}." if ended else None
    done = [n for n in order if n in reached]
    if len(done) == len(order):
        return "The call went through every step of the script."
    if done:
        return f"The call got as far as {step_phrase(done[-1], order, names)}."
    if order[0] in missed:
        first = _plain(names.get(order[0], ""))
        return f"The call stopped before its first step{f', {first}' if first else ''}."
    return "No step of the script was clearly done."


def without_where(summary: str) -> str:
    """`summary` without a code-built where-the-call-got-to sentence, old or new."""
    return _NEW_WHERE.sub("", OLD_WHERE.sub("", summary)).strip()


def with_where_sentence(summary: str, sentence: str | None) -> str:
    """The prose of `summary`, then `sentence`; any earlier code-built sentence replaced.
    Empty prose stays empty: the sentence is never a summary on its own."""
    prose = without_where(summary)
    if not prose or sentence is None:
        return prose
    end = "" if prose[-1:] in (".", "!", "?") else "."
    return f"{prose}{end} {sentence}"


def summary_where(summary: str | None, progress: StepProgress | None) -> str | None:
    """A stored summary as the owner reads it: an earlier release's quoted-step sentence
    (`OLD_WHERE`) replaced by this module's, built from the call's stored step reading, or
    dropped when the call has none. Every other summary is returned as stored, so a summary
    the worker wrote with this module is never rebuilt on read.

    Built from the reading alone: a side step the call never went into is `not_needed`, and
    a step named for an absence (`workers/step_truth`) cannot be told apart without the
    script, which a read does not load; such a step only ever shows as reached or unclear."""
    if not summary or not OLD_WHERE.search(summary):
        return summary
    if progress is None:
        return without_where(summary) or None
    names = {s.step: s.name for s in progress.steps}
    main = sorted(s.step for s in progress.steps if s.state != "not_needed")
    reached = {n for n in main if progress.shows_reached(n)}
    missed = {s.step for s in progress.steps if s.state == "not_reached"} - reached
    sentence = where_sentence(names, main, reached, missed, judged=True)
    return with_where_sentence(summary, sentence) or None


def _lower_first(text: str) -> str:
    """A label as it reads mid-sentence: "Phone Type" -> "phone type", each title-cased
    word lowered and an initialism ("PAN number") kept as written."""
    return " ".join(
        word.lower() if word[:1].isupper() and word[1:] == word[1:].lower() else word
        for word in text.split(" ")
    )


def field_said(label: str, field_type: str | None = None) -> str:
    """A key moment for a detail the caller gave, by the business's own field label: "Said
    why not using yet", "Said whether interested in a demo", "Gave their phone type". The
    label, never the value (hard rule 6)."""
    name = _plain(_OLD_FIELD_SUFFIX.sub("", " ".join(label.split())))
    if not name:
        return "Gave a detail"
    if _QUESTION.match(name):
        return f"Said {_lower_first(name)}"
    if field_type == "bool":
        return f"Said whether {_lower_first(name)}"
    return f"Gave their {_lower_first(name)}"


def stored_field_said(stored: str, label: str | None, field_type: str | None) -> str:
    """A stored detail marker as the owner reads it: by `label` (the details list's name for
    the field) when there is one; else a marker stored as "<label> captured" before 2 Dec
    2026 rewritten; else the stored sentence, which this module already wrote."""
    if label and label.strip():
        return field_said(label, field_type)
    if _OLD_FIELD_SUFFIX.search(stored.strip()):
        return field_said(stored, field_type)
    return stored


__all__ = [
    "OLD_WHERE",
    "field_said",
    "step_phrase",
    "stored_field_said",
    "summary_where",
    "where_sentence",
    "with_where_sentence",
    "without_where",
]
