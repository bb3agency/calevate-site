"""The deterministic check on a paragraph a model wrote from computed figures (an "insight").

The figures are worked out by our code and handed to the model as display strings
(`campaigns/weekly_summary.insight_facts`); the model only puts them into words. A model is
weakest exactly there: quantity entities (numbers, dates, money) are the part of an
abstractive summary most often unsupported by its source, which is why Zhao, Cohen and
Webber verify each quantity against the source rather than trusting the phrasing
("Reducing Quantity Hallucinations in Abstractive Summarization", arXiv:2009.13312, 2020).
So the rule here is exact rather than semantic:

* every run of digits in the paragraph is one of the runs in the facts (`figures_in`, the
  repo's one digit reader), so a total, a difference or a percentage the model worked out
  itself is caught even when it is right;
* no number is spelled as a word ("twelve", "half", "twice"), which would slip past the
  digit check; a word the facts themselves hold (a step called "Two options") is allowed;
* the facts a reader needs are present (`required`), and a percentage never stands without
  the count it is out of (`paired`), so a rate always carries its sample size;
* no technology company is named (D-679, `business_copy.provider_problem`).

Each problem names only digits and our own fact keys, never the paragraph's words, so it is
safe to hand back to the model for its one repair and to count in a log (hard rule 6).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

from apps.api.tenancy.business_copy import provider_problem
from apps.workers.company_training_draft import figures_in

#: Numbers written as words. "one" is left out: it is everyday prose ("no one", "the one
#: that"), and a count of one is still caught when a digit is used, which the prompt asks for.
#: "percent" counts only where no digit is before it ("43 percent" is read as "43%").
_NUMBER_WORDS: Final = (
    "two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    "sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    "ninety|hundreds?|thousands?|lakhs?|crores?|millions?|dozens?|half|halves|twice|"
    "doubled?|tripled?|quarter|percent"
)
_NUMBER_WORD: Final = re.compile(rf"\b({_NUMBER_WORDS})\b", re.IGNORECASE)
#: "43 percent" and "43 per cent" are read as the "43%" the facts hold.
_SPOKEN_PERCENT: Final = re.compile(r"(\d)\s*(?:per\s?cent|percent)\b", re.IGNORECASE)


def _plain(text: str) -> str:
    return " ".join(_SPOKEN_PERCENT.sub(r"\1%", text).casefold().split())


def _says(text: str, value: str) -> bool:
    """Whether `text` holds `value` as written: a figure on digit boundaries (so "10" is not
    found inside "100"), anything else as a case-blind phrase."""
    said, wanted = _plain(text), _plain(value)
    if not wanted:
        return True
    if wanted[0].isdigit():
        return re.search(rf"(?<![\d.,]){re.escape(wanted)}(?![\d.,]*\d)", said) is not None
    return wanted in said


def unsourced_figures(text: str, facts: Mapping[str, str]) -> list[str]:
    """Digit runs in `text` that no fact holds, in ascending order."""
    return sorted(
        figures_in(text) - figures_in(" ".join(facts.values())), key=lambda f: (len(f), f)
    )


def spelled_numbers(text: str, facts: Mapping[str, str]) -> list[str]:
    """Number words in `text` that no fact holds."""
    allowed = {m.casefold() for m in _NUMBER_WORD.findall(" ".join(facts.values()))}
    found = {m.casefold() for m in _NUMBER_WORD.findall(_plain(text))} - allowed
    return sorted(found)


def missing(text: str, facts: Mapping[str, str], required: Iterable[str]) -> list[str]:
    """The `required` keys the facts hold whose value `text` does not say."""
    return [key for key in required if key in facts and not _says(text, facts[key])]


def unpaired(text: str, facts: Mapping[str, str], pairs: Mapping[str, str]) -> list[str]:
    """Each `rate` key of `pairs` that `text` says without its `base` key beside it."""
    return [
        rate
        for rate, base in pairs.items()
        if rate in facts
        and base in facts
        and _says(text, facts[rate])
        and not _says(text, facts[base])
    ]


def problems(
    text: str,
    facts: Mapping[str, str],
    *,
    required: Iterable[str] = (),
    pairs: Mapping[str, str] | None = None,
) -> list[str]:
    """What is wrong with `text` as a paragraph written from `facts`; empty when nothing."""
    if not text.strip():
        return ["The answer was empty: write the paragraph."]
    found: list[str] = []
    stray = unsourced_figures(text, facts)
    if stray:
        found.append(
            f"These numbers are not in the facts: {', '.join(stray)}. Use only the numbers "
            "in the facts, copied as written, and work out no number of your own."
        )
    words = spelled_numbers(text, facts)
    if words:
        found.append(
            f"These numbers are written as words: {', '.join(words)}. Write every number in "
            "digits, exactly as the facts give it."
        )
    for key in missing(text, facts, required):
        found.append(f"Say {key} exactly as the facts give it.")
    for rate, base in (pairs or {}).items():
        if rate in unpaired(text, facts, {rate: base}):
            found.append(f"When you give {rate}, give {base} beside it, the count it is out of.")
    named = provider_problem("The paragraph", text, allowed=" ".join(facts.values()))
    if named:
        found.append(f"{named}: leave it out.")
    return found


__all__ = ["missing", "problems", "spelled_numbers", "unpaired", "unsourced_figures"]
