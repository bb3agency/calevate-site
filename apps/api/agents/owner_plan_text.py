"""What an owner's long request says step by step, read by code (D-1059 follow-up, 28 Nov 2026).

An owner who lays a call out under headings ("OPENING: ...", "STEP 1: ...", "WHY NOT YET:
...", "ADD IT TO THE PHONE: ...", "DETAILS TO NOTE: ...") has written, per step, the cases it
handles ("forgot -> remind in one sentence what it does"), each device's path, and the details
to note. Such a request is not the numbered "1. Name: ... Outcome: ..." list `owner_plan` reads,
so the outline plans its steps, and before this each step's writer saw only the first 1,200
characters of the request: the Rytu Khata "why not yet" step asked "why?" three ways and gave
none of the five answers the owner wrote, and the Android path stopped after the address.

So the request is cut at its headings here, each plan step is given the part about it
(`section_for`), and the cases, device paths and details in that part are read out of it, so
the step writer, the device split, the reason field and the lead-detail suggestions each get
the owner's own words. English, because the owner's request is; nothing here names a business.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from calevate_shared.device_paths import platforms

#: A heading: "STEP 3:", or one to six words in capitals ("WHY NOT YET:", "SET-UP STEPS:"),
#: with an optional "(...)" after it, at a line start or after a sentence. A capital word in a
#: sentence ("Tap OK: then ...") is not one: it must stand where a heading does.
#: The apostrophes and dashes owners type (U+2019, U+2013, U+2014).
_APOSTROPHES: Final = "'" + chr(0x2019)
_DASHES: Final = "-" + chr(0x2013) + chr(0x2014)
_CAPS_WORD: Final = rf"[A-Z][A-Z{_APOSTROPHES}/&-]+"
_HEADING: Final = re.compile(
    r"(?:^|(?<=\n)|(?<=[.!?:]\s)|(?<=[.!?]\s\s))\s*[-*#\u2022]*\s*"
    rf"(?P<name>(?i:step)\s*\d{{1,2}}(?:\s+{_CAPS_WORD})*|{_CAPS_WORD}"
    rf"(?:\s+[A-Z0-9][A-Z0-9{_APOSTROPHES}/&-]*){{0,5}})"
    rf"\s*(?P<extra>\([^)\n]{{0,80}}\))?\s*(?:[{_DASHES}]\s*)?:(?=\s)",
    re.MULTILINE,
)
_STEP_NUMBER: Final = re.compile(r"^step\s*(\d{1,2})\b", re.IGNORECASE)
#: "STEP 1 - THE REASON": the dash between a step's number and its title, at a line start.
_STEP_DASH: Final = re.compile(rf"^((?i:step)\s*\d{{1,2}})\s*[{_DASHES}]\s*(?=[A-Z])")
#: A heading standing alone on its line with no colon ("OPENING", "HOW IT IS GOING (for those
#: already using it)"): one to six words in capitals, or "STEP n" and capitals, nothing else.
_HEADING_LINE: Final = re.compile(
    rf"^[-*#•]*\s*(?P<name>(?i:step)\s*\d{{1,2}}(?:\s+{_CAPS_WORD})*|{_CAPS_WORD}"
    rf"(?:\s+[A-Z0-9][A-Z0-9{_APOSTROPHES}/&-]*){{0,5}})"
    rf"\s*(?P<extra>\([^)\n]{{0,80}}\))?\s*:?$"
)
#: Words that carry no meaning when a step is matched to a heading.
_STOP: Final = frozenset(
    {
        "the", "a", "an", "to", "of", "and", "or", "it", "its", "their", "them", "they", "for",
        "on", "in", "at", "with", "step", "steps", "this", "that", "then", "who", "what", "if",
        "is", "are", "be", "not", "yet", "do", "does", "how", "when", "from", "by", "as", "say",
        "ask", "asks", "tell", "you", "your", "we", "our", "one", "only",
    }
)  # fmt: skip
#: How much a step's own part of the request one step's writer is shown, in characters.
SECTION_BUDGET: Final = 1_500


@dataclass(frozen=True, slots=True)
class OwnerSection:
    """One headed part of the owner's request: its heading as written and what follows it."""

    name: str
    body: str

    @property
    def number(self) -> int | None:
        found = _STEP_NUMBER.match(self.name)
        return int(found.group(1)) if found else None


def laid_out(text: str) -> str:
    """`text` as an owner's request is kept: each line on its own line with its spaces folded,
    blank lines dropped, and each heading written the one way `_HEADING` reads ("NAME:").

    Folding a request onto one line erased every heading that stood alone on its line, and a
    heading written "OPENING" or "STEP 1 - THE REASON" with no colon was never read as one,
    so a request laid out that way reached every step as one undivided paragraph (Rytu Khata,
    29 Nov 2026). The prompts fold the text where they print it."""
    out = []
    for raw in (text or "").splitlines():
        line = _STEP_DASH.sub(r"\1 ", " ".join(raw.split()))
        if not line:
            continue
        heading = _HEADING_LINE.match(line)
        if heading is not None:
            extra = f" {heading.group('extra')}" if heading.group("extra") else ""
            line = f"{heading.group('name')}{extra}:"
        out.append(line)
    return "\n".join(out)


def owner_sections(text: str) -> tuple[OwnerSection, ...]:
    """`text` cut at its headings (`_HEADING`); () when it has fewer than two, which is a
    request with no layout of its own."""
    marks = list(_HEADING.finditer(text or ""))
    if len(marks) < 2:
        return ()
    out = []
    for n, mark in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(text)
        name = " ".join(f"{mark.group('name')} {mark.group('extra') or ''}".split())
        lines = (" ".join(line.split()) for line in text[mark.end() : end].splitlines())
        out.append(OwnerSection(name, "\n".join(line for line in lines if line)))
    return tuple(out)


def owner_head(text: str) -> str:
    """What the request says before its first heading (a tone, who the call is for)."""
    first = _HEADING.search(text or "")
    if first is None or not owner_sections(text):
        return text
    return " ".join(text[: first.start()].split())


def _words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9]+", text.casefold())
        if w not in _STOP and (len(w) > 2 or w.isdigit())
    }


def section_for(
    sections: tuple[OwnerSection, ...], name: str, intent: str = "", *, number: int | None = None
) -> OwnerSection | None:
    """The part of the request about the plan step `name` (doing `intent`, the `number`th
    numbered step): a "STEP n" heading for that number, else the heading sharing the most
    words with the step's name, then with its text; None when none shares a word."""
    if number is not None:
        numbered = next((s for s in sections if s.number == number), None)
        if numbered is not None:
            return numbered
    wanted = _words(name)
    about = _words(intent)
    best: tuple[float, int] = (0.0, -1)
    for at, section in enumerate(sections):
        heading = _words(re.sub(r"^step\s*\d+", "", section.name, flags=re.IGNORECASE))
        if not heading:
            continue
        named = len(wanted & heading) / len(heading)
        body = _words(section.body)
        shared = len(about & body) / len(about | body) if about and body else 0.0
        score = 3 * named + shared
        if named > 0 and score > best[0]:
            best = (score, at)
    return sections[best[1]] if best[1] >= 0 else None


#: A case and what it gets: "forgot -> remind them", "if they forgot, remind them".
_ARROW: Final = re.compile(r"\s*(?:\N{RIGHTWARDS ARROW}|->|=>|\N{RIGHTWARDS DOUBLE ARROW})\s*")
_IF_SAY: Final = re.compile(
    r"^\s*if\s+(?:they\s+say\s+|they\s+)?(?P<when>[^,:]{2,120}?)\s*[,:]\s*(?:say|tell\s+them|"
    r"answer|reply)\s+(?P<said>.+)$",
    re.IGNORECASE,
)
_LINE: Final = re.compile(r"\s*(?:\n|(?:^|\s)[-•*]\s)\s*")
_CLAUSE: Final = re.compile(r"\s*(?:;|(?<=[.!?])\s+(?=[A-Za-z\"']))\s*")


def _parts(body: str) -> list[str]:
    """`body` cut into one case a part: at its lines and bullets, and at a ";" or a sentence
    end only where a line holds more than one case or none, so "it is not in the store; open
    the site" stays one answer."""
    out: list[str] = []
    for line in _LINE.split(body or ""):
        many = len(_ARROW.findall(line)) != 1
        out += _CLAUSE.split(line) if many else [line]
    return out


#: The longest "when" of one case, in words.
_CASE_WORDS: Final = 24
#: '"Do I have to pay?" or "Is it free?"': two quoted ways of asking, one case.
_QUOTED_OR: Final = re.compile(r"[\"\u201c\u201d]\s+or\s+[\"\u201c\u201d]", re.IGNORECASE)
#: What an owner writes for a case that only moves the call on ("go to X", "end the call").
_ROUTES: Final = re.compile(
    r"\bgo(?:es)?\s+(?:on\s+)?to\b|\bend\s+(?:the\s+)?call\b|\bskip\s+to\b", re.IGNORECASE
)


def routes_only(said: str) -> bool:
    """Whether what the owner wrote for a case only moves the call on, answering nothing."""
    return _ROUTES.search(said) is not None


def owner_cases(body: str) -> tuple[tuple[str, str], ...]:
    """The cases `body` (one part of the request) names, each as (when, what to do), in the
    owner's words: "X -> Y", "if X, say Y"."""
    out: list[tuple[str, str]] = []
    for part in _parts(body):
        part = part.strip(" .")
        if not part:
            continue
        pieces = _ARROW.split(part)
        if len(pieces) >= 2:
            when = re.sub(r"^.*:\s*", "", pieces[0]).strip(" -\"'")
            when = _QUOTED_OR.sub(" or ", when)
            said = " -> ".join(p.strip() for p in pieces[1:]).strip(" .")
            if when and said and len(when.split()) <= _CASE_WORDS:
                out.append((when, said))
            continue
        found = _IF_SAY.match(part)
        if found is not None:
            out.append((found.group("when").strip(), found.group("said").strip(" .")))
    return tuple(dict.fromkeys(out))


#: "first say that X, then ask Y": what the owner wants said before the question.
_SAYS_FIRST: Final = re.compile(
    r"\bfirst\s+(?:say|tell(?:\s+them)?|explain|mention)\s*(?::\s*)?(?:that\s+)?"
    r"(?P<said>[^;]{4,200}?)[,;.]?\s+(?:and\s+)?then\s+(?:ask|check|find\s+out)\b",
    re.IGNORECASE,
)


def says_first(text: str) -> str:
    """What `text` (a step) says is said before its question ("first say we are calling to
    check whether ..., then ask"), or ""."""
    found = _SAYS_FIRST.search(text or "")
    if found is None:
        return ""
    said = " ".join(found.group("said").split())
    # "first say plainly why we are calling: we are checking ..." says what follows the colon.
    lead, colon, rest = said.partition(":")
    if colon and rest.strip() and len(lead.split()) <= 8:
        said = rest
    return said.strip(" ,")


def device_ways(body: str) -> dict[str, str]:
    """Each device's own path in `body`, by platform id ("Android: Chrome -> ...; iPhone:
    Safari -> ..."): the text after the platform's label up to the next platform's label."""
    marks: list[tuple[int, int, str]] = []
    for platform in platforms():
        label = re.compile(
            rf"(?:{platform.words.pattern})(?:\s+phones?)?\s*(?:users?)?\s*:\s*", re.IGNORECASE
        )
        marks += [(m.start(), m.end(), platform.id) for m in label.finditer(body or "")]
    marks.sort()
    out: dict[str, str] = {}
    for n, (_start, end, pid) in enumerate(marks):
        stop = marks[n + 1][0] if n + 1 < len(marks) else len(body)
        way = " ".join(body[end:stop].split()).strip(" ;,.")
        if way and pid not in out:
            out[pid] = way
    return out


#: The part of a request listing what to note: "DETAILS TO NOTE: ...", "Details to note: ...".
_DETAILS_HEADING: Final = re.compile(
    r"\b(?:details?|things?|what)\s+to\s+(?:note|record|capture|collect|save)\b|"
    r"\bnote\s+(?:down\s+)?(?:these|the\s+following)\b",
    re.IGNORECASE,
)
_DETAILS_INLINE: Final = re.compile(
    r"\b(?:details?|things?)\s+to\s+(?:note|record|capture|collect|save)\s*:\s*(?P<body>.+?)"
    r"(?=\n\s*\n|$)",
    re.IGNORECASE | re.DOTALL,
)
_ITEM_SPLIT: Final = re.compile(r"\s*(?:;|\n|\s\d{1,2}[.)]\s|^\d{1,2}[.)]\s|\s[-•*]\s)\s*")
_OPTIONS: Final = re.compile(r"\((?P<options>[^)]{2,120})\)|:\s*(?P<listed>.+)$")
_OPTION_SPLIT: Final = re.compile(r"\s*(?:/|,|\bor\b)\s*", re.IGNORECASE)


def _capital(word: str) -> str:
    """`word` with a capital first letter, unless it is written like "iPhone"."""
    if len(word) > 1 and word[1].isupper():
        return word
    return word[:1].upper() + word[1:]


@dataclass(frozen=True, slots=True)
class NotedDetail:
    """One detail the owner asks the calls to note: its label in their words, and the
    choices they list for it ((): free text)."""

    label: str
    choices: tuple[str, ...] = ()


#: What an owner writes after a detail's name to explain it: '(from the "Why not yet" step)',
#: ": the last set-up step they finished". The choices "(Android / iPhone)" are kept.
_DETAIL_ASIDE: Final = re.compile(r"\s*\((?![^)]*/)[^)]*\)|\s*:\s+(?![^:]*\b(?:or|/)\b)[a-z][^:]*$")


def noted_details(text: str) -> tuple[NotedDetail, ...]:
    """The details the owner's request asks to note, in order, each once."""
    body = next(
        (s.body for s in owner_sections(text) if _DETAILS_HEADING.search(s.name)),
        None,
    )
    if body is None:
        found = _DETAILS_INLINE.search(text or "")
        body = found.group("body") if found else ""
    out: dict[str, NotedDetail] = {}
    for item in _ITEM_SPLIT.split(body):
        item = _DETAIL_ASIDE.sub("", item.strip(" .,-\u2022*")).strip(" .,")
        if not item or len(item) > 140:
            continue
        options = _OPTIONS.search(item)
        choices: tuple[str, ...] = ()
        label = item
        if options is not None:
            listed = options.group("options") or options.group("listed") or ""
            parts = [p.strip(" .") for p in _OPTION_SPLIT.split(listed) if p.strip(" .")]
            if len(parts) >= 2:
                choices = tuple(_capital(p) for p in parts)
                label = item[: options.start()].strip(" ,:")
        label = _capital(label)
        if label and label.casefold() not in out:
            out[label.casefold()] = NotedDetail(label[:60], choices)
    return tuple(out.values())


#: Headings whose part holds rules for every step ("NEVER: ...", "RULES: ...", "TONE: ...").
_EVERY_STEP: Final = re.compile(
    r"^(?:never|always|rules?|tone|style|do\s+not|don'?t|general|throughout|for\s+every)\b",
    re.IGNORECASE,
)
#: Headings whose part holds the answers to callers' questions ("ANSWERS: free -> ...").
_ANSWERS: Final = re.compile(
    r"^(?:answers?|questions?|faqs?|if\s+(?:they|asked)|common\s+questions)\b", re.IGNORECASE
)


def every_step_rules(sections: tuple[OwnerSection, ...]) -> str:
    """The parts of the request that bind every step, each under its heading."""
    return " ".join(f"{s.name}: {s.body}" for s in sections if _EVERY_STEP.search(s.name))


def owner_answers(text: str) -> tuple[tuple[str, str], ...]:
    """The owner's answers to callers' questions (`_ANSWERS` parts), as (question, answer)."""
    return tuple(
        case
        for s in owner_sections(text)
        if _ANSWERS.search(s.name)
        for case in owner_cases(s.body)
    )


__all__ = [
    "SECTION_BUDGET",
    "NotedDetail",
    "OwnerSection",
    "device_ways",
    "every_step_rules",
    "laid_out",
    "noted_details",
    "owner_answers",
    "owner_cases",
    "owner_head",
    "owner_sections",
    "routes_only",
    "says_first",
    "section_for",
]
