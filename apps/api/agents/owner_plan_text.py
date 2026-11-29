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
from dataclasses import dataclass, replace
from typing import Final

from calevate_shared.device_paths import named_platforms, platforms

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
    words with the step's name, then with its text; None when none shares a word.

    The "STEP n" heading gives way to another heading the step's name says in whole: an
    owner who writes a part with no number between "STEP 1" and "STEP 2" ("WHY THEY HAVEN'T
    STARTED") has plan step 2 for that part, and taking "STEP 2" for it laid the next part's
    taps on the step before."""
    if number is not None:
        numbered = next((s for s in sections if s.number == number), None)
        if numbered is not None:
            own = _named_score(name, numbered.name)
            rival = max(
                (_named_score(name, s.name) for s in sections if s is not numbered), default=0.0
            )
            if not (rival > own and rival >= 1.0):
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
#: The ways an owner sends the call to another part: "go to", "skip to", "start from",
#: "continue from", "move on to". "start with", "return to" and "take them back to" are left
#: out: owners write them in answers and for screens ("take them back to "Profile"").
_ROUTE_VERBS: Final = (
    r"go(?:es)?\s+(?:on\s+)?to|skip\s+(?:ahead\s+)?to|jump\s+to|move\s+on\s+to|"
    r"(?:re)?start\s+(?:again\s+)?from|continue\s+from"
)
_CASE_SENTENCE: Final = re.compile(r"(?<=[.!])\s+(?=[A-Z])")
#: What an owner writes for a case that only moves the call on ("go to X", "end the call").
_ROUTES: Final = re.compile(rf"\b(?:{_ROUTE_VERBS})\b|\bend\s+(?:the\s+)?call\b", re.IGNORECASE)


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
            # "Ask whether they paid. Yes -> ...": the case is the sentence before the arrow.
            when = _CASE_SENTENCE.split(pieces[0])[-1]
            when = re.sub(r"^.*:\s*", "", when).strip(" -\"'")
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


#: Headings whose part holds rules for every step ("NEVER: ...", "RULES: ...", "TONE: ...",
#: "IF THEY GET STUCK OR STOP: ..."). A stuck rule binds every step the person acts in: on
#: 29 Nov 2026 the owner's "can't find a button -> never guess where it is" reached no step,
#: and the agent named two places for one button.
_EVERY_STEP: Final = re.compile(
    r"^(?:never|always|rules?|tone|style|do\s+not|don'?t|general|throughout|for\s+every|"
    r"(?:if|when)\s+(?:they|the\s+\w+)\s+(?:get\s+|are\s+|is\s+)?stuck|stuck)\b",
    re.IGNORECASE,
)
_STUCK_HEADING: Final = re.compile(r"\bstuck\b", re.IGNORECASE)
#: Headings whose part holds the answers to callers' questions ("ANSWERS: free -> ...").
_ANSWERS: Final = re.compile(
    r"^(?:answers?|questions?|faqs?|if\s+(?:they|asked)|common\s+questions)\b", re.IGNORECASE
)


def every_step_rules(sections: tuple[OwnerSection, ...]) -> str:
    """The parts of the request that bind every step, each under its heading."""
    return " ".join(f"{s.name}: {s.body}" for s in sections if _EVERY_STEP.search(s.name))


def stuck_rules(text: str) -> tuple[tuple[str, str], ...]:
    """The owner's cases for a person stuck on what to do ("Can't find a button -> never
    guess where it is ..."), from a "stuck" part of the request, as (when, what to do)."""
    return tuple(
        case
        for s in owner_sections(text)
        if _STUCK_HEADING.search(s.name)
        for case in owner_cases(s.body)
        if not routes_only(case[1])
    )


def owner_answers(text: str) -> tuple[tuple[str, str], ...]:
    """The owner's answers to callers' questions (`_ANSWERS` parts), as (question, answer)."""
    return tuple(
        case
        for s in owner_sections(text)
        if _ANSWERS.search(s.name)
        for case in owner_cases(s.body)
    )


# --- the actions one part asks for ---------------------------------------------------------

#: A numbered item ("3. Add a farm: tap ..."), at a line start or after a space.
_ITEM_MARK: Final = re.compile(r"(?:^|(?<=\s))(\d{1,2})[.)]\s+")
#: The name an owner gives a sub-step: short, with no sentence end or quote in it.
_ITEM_LABEL: Final = re.compile(r"^(?P<label>[A-Za-z][^:.!?\"\n“]{0,40}?)\s*:\s+")
_ITEM_LABEL_WORDS: Final = 5


def _items(body: str) -> list[str]:
    """The numbered list 1, 2, 3 ... in `body`, each item's text on one line."""
    run: list[re.Match[str]] = []
    for mark in _ITEM_MARK.finditer(body or ""):
        number = int(mark.group(1))
        if number == 1 and len(run) <= 1:
            run = [mark]
        elif number == len(run) + 1:
            run.append(mark)
    return [
        " ".join(body[m.end() : run[n + 1].start() if n + 1 < len(run) else len(body)].split())
        for n, m in enumerate(run)
    ]


def labelled_items(body: str) -> tuple[OwnerSection, ...]:
    """The named sub-steps of one part ("1. Sign in: tap the icon ..."), each as its name and
    what follows it; () unless the part has two or more and every one is named."""
    out = []
    for item in _items(body):
        found = _ITEM_LABEL.match(item)
        if found is None or len(found.group("label").split()) > _ITEM_LABEL_WORDS:
            return ()
        out.append(OwnerSection(found.group("label").strip(), item[found.end() :].strip()))
    return tuple(out) if len(out) >= 2 else ()


def _named_score(name: str, heading: str) -> float:
    """How much of `heading` (its "(...)" aside and "STEP n" left out) the name `name` says."""
    words = _words(re.sub(r"^step\s*\d+|\([^)]*\)", "", heading, flags=re.IGNORECASE))
    return len(_words(name) & words) / len(words) if words else 0.0


def whole_part(sections: tuple[OwnerSection, ...], name: str) -> str:
    """The one part or sub-step whose heading `name` says in whole, "" when none or more
    than one does."""
    bodies = [s.body for s in sections if _named_score(name, s.name) >= 1.0]
    for section in sections:
        bodies += [
            i.body for i in labelled_items(section.body) if _named_score(name, i.name) >= 1.0
        ]
    return bodies[0] if len(bodies) == 1 else ""


#: What joins two parts' names in one step's name (`owner_plan_shapes.join_name`).
PART_JOIN: Final = " and "


def _joined_parts(sections: tuple[OwnerSection, ...], name: str) -> str:
    """Both parts' words for a step named for two whole parts, "" for any other name."""
    at = name.find(PART_JOIN)
    while at > 0:
        first = whole_part(sections, name[:at])
        second = whole_part(sections, name[at + len(PART_JOIN) :])
        if first and second and first != second:
            return f"{first}\n{second}"
        at = name.find(PART_JOIN, at + 1)
    return ""


def part_for(
    sections: tuple[OwnerSection, ...],
    name: str,
    intent: str = "",
    *,
    number: int | None = None,
    device: str | None = None,
) -> str:
    """The owner's own words about the plan step `name`: its part (`section_for`), or, where
    a part lays named sub-steps ("SET-UP STEPS: 1. Sign in: ... 2. Language: ..."), the
    sub-step whose name the step's name says more of than of any heading; for one device's
    side step (`device`, a platform id), that device's path in its part. "" when none
    matches. A "STEP n" heading for the step's own number is passed over only for a
    heading the name says in whole (`section_for`).

    Before the sub-steps were read, a step called "Sign in" matched no heading, so its
    writer never saw the owner's "type the OTP" and the call dropped it (29 Nov 2026).

    A name joining two parts that each name a heading in whole ("First entry and Sign in",
    joined to fit the step limit) gets both parts, in order."""
    if device is None:
        joined = _joined_parts(sections, name)
        if joined:
            return joined
    found = section_for(sections, name, intent, number=number)
    if found is not None and number is not None and found.number == number:
        return found.body
    best_score = _named_score(name, found.name) if found is not None else 0.0
    best_item = ""
    whole: list[str] = []
    for section in sections:
        for item in labelled_items(section.body):
            score = _named_score(name, item.name)
            if score >= 1.0:
                whole.append(item.body)
            if score > best_score:
                best_score, best_item = score, item.body
    # A step named for two sub-steps ("First expense and sale", where the outline had no room
    # for both) does both, each action of each its own entry.
    if len(whole) > 1:
        return "\n".join(whole)
    if best_item:
        return best_item
    if found is None:
        return ""
    if device is not None:
        return device_ways(found.body).get(device, found.body)
    return found.body


@dataclass(frozen=True, slots=True)
class OwnerAction:
    """One thing the owner has the person do, in their words, and, where the owner set a
    checkpoint on it, what the person must describe before the call goes on ("": none)."""

    action: str
    check: str = ""


@dataclass(frozen=True, slots=True)
class OwnerSteps:
    """What one part of the request has the person do: its actions in order, and the
    owner's other sentences in it ("If they later want the other language, take them back
    ..."), which say how the step goes rather than what to tap."""

    actions: tuple[OwnerAction, ...] = ()
    notes: tuple[str, ...] = ()


_DOES_VERBS: Final = (
    r"tap|press|click|type|enter|open|choose|pick|select|save|add|install|download|scroll|"
    r"swipe|search|fill\s+in|go\s+to|log\s+in|sign\s+in|allow|accept|switch|turn\s+on"
)
#: What starts one thing to do on the phone, at a clause's start only, so "the Add button"
#: never reads as one. "Save their reason in ..." is the agent noting a detail, not a tap.
_DOES: Final = re.compile(
    rf"^(?:{_DOES_VERBS})\b(?!\s+(?:their|his|her|the\s+person's)\s+(?:reason|answer|details?))",
    re.IGNORECASE,
)
#: A question that is its own turn inside a list of actions ("ask whether they want the app
#: in Telugu or English"): the person chooses, and the actions after it follow the choice.
_ASKS_CHOICE: Final = re.compile(
    r"^ask\s+(?:them\s+)?(?:whether|which|if)\s+(?!they\s+(?:can\s+)?see\b)", re.IGNORECASE
)
#: "go on only when they say ...": what the "ask what they see" before it listens for.
_REFINES: Final = re.compile(
    r"^go\s+on\s+only\s+(?:when|once|after)\s+they\s+(?:say|describe|tell\s+you)\s+"
    r"(?:that\s+)?(?P<what>.+)$",
    re.IGNORECASE,
)
#: A checkpoint the owner sets after an action, each with what the person must describe.
_CHECKS: Final = (
    _REFINES,
    re.compile(r"^ask\s+(?:them\s+)?(?:whether|if)\s+(?P<what>they\s+(?:can\s+)?see\b.+)$", re.I),
    re.compile(r"^ask\s+(?:them\s+)?(?P<what>what\s+they\s+(?:can\s+)?see\b.*)$", re.IGNORECASE),
    re.compile(
        r"^ask\s+(?:them\s+)?to\s+(?:tell|say|read)\s+(?:you\s+)?(?:when\s+|whether\s+|if\s+)?"
        r"(?P<what>.+)$",
        re.IGNORECASE,
    ),
)
#: "they see the icon on their home screen" is said as what they describe: "the icon ...".
_SEES: Final = re.compile(
    r"^they\s+(?:can\s+)?(?:see|say)\s+(?:that\s+)?(?=the\b|their\b|a\b)", re.I
)
#: An owner's note on the list itself, not a thing to do ("Each is its own turn.").
_LIST_NOTE: Final = re.compile(
    r"^(?:each\s+(?:one\s+)?is\s+(?:its|a)\s+own\s+turn|one\s+(?:action|thing)\s+(?:per|a)\s+turn)",
    re.IGNORECASE,
)
_SENTENCE: Final = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“])")
#: Where one action ends and the next begins inside a sentence: ";", ", then", " then", a
#: comma before an action's verb, and "and ask" before a checkpoint. A plain "and" is kept:
#: "Type rytukhata.com and open it" is one action as the owner numbered it.
_JOIN: Final = re.compile(
    rf"\s*;\s*|,?\s+(?:and\s+)?then\b,?\s*|,\s*(?=(?:{_DOES_VERBS})\b)|\s+and\s+(?=ask\b)",
    re.IGNORECASE,
)
_LEAD: Final = re.compile(
    r"^(?:(?:and|then|now|next|first|finally)\b[,\s]*|as\s+a\s+separate\s+turn\b[,\s]*)+",
    re.IGNORECASE,
)


def _clauses(text: str) -> list[str]:
    out = []
    # A line holding a case ("forgot -> remind them") is an answer or a way out, read by
    # `owner_cases`, never an action or a note.
    lines = [
        " ".join(line.split()) for line in (text or "").splitlines() if not _ARROW.search(line)
    ]
    for item in (i for line in lines if line for i in (_items(line) or [line])):
        for sentence in _SENTENCE.split(item):
            # "If they already use it, go to step 4" is a way on (`owner_routes`): read as
            # clauses it laid "Go to step 4" as a tap and "If they already use it" as a note.
            if _routes_on(sentence):
                continue
            for clause in _JOIN.split(sentence):
                said = _LEAD.sub("", clause.strip()).strip(" .,:")
                if said:
                    out.append(said)
    return out


def _capitalised(text: str) -> str:
    return text[:1].upper() + text[1:]


def owner_steps(text: str) -> OwnerSteps:
    """The actions `text` (one part of the request, or one device's path) has the person do,
    each its own entry in the owner's order and words, with the checkpoints the owner set on
    them, and its other sentences. No actions when it names nothing to do on the phone (a
    part that only asks or explains).

    Read by code so none is lost: the 29 Nov 2026 call dropped the owner's "type the OTP",
    their "Expenses" and "Add Expense" taps and "choose the farm", and said a whole sale in
    one turn, because the writer listed the actions itself."""
    actions: list[OwnerAction] = []
    notes: list[str] = []
    said: list[str] = []
    for clause in _clauses(text):
        if _LIST_NOTE.match(clause):
            continue
        sentence = _capitalised(clause) + ("" if clause[-1] in "?!" else ".")
        check = next((m for c in _CHECKS if (m := c.match(clause))), None)
        if check is not None and actions:
            last = actions[-1]
            # "Ask what they see; go on only when they say the page is open": the second
            # says what the first listens for.
            if check.re is _REFINES or not last.check:
                what = _SEES.sub("", check.group("what").strip(" ."))
                actions[-1] = OwnerAction(last.action, what)
            continue
        said.append(sentence)
        if _DOES.match(clause) or _ASKS_CHOICE.match(clause):
            actions.append(OwnerAction(_capitalised(clause)))
        else:
            notes.append(sentence)
    # A part laying one path per device is split into side steps, each of which reads its
    # own path (`part_for`); the step that asks which device has none of its actions.
    if not any(_DOES.match(a.action) for a in actions) or len(device_ways(text)) > 1:
        return OwnerSteps(notes=tuple(said))
    return OwnerSteps(tuple(actions), tuple(notes))


def action_parts(sections: tuple[OwnerSection, ...]) -> tuple[OwnerSection, ...]:
    """The parts and named sub-steps of the request that have the person do something on
    the phone (`owner_steps`), or lay one path per device: each must reach a step. A part of
    rules, answers, details to note or what to do when stuck is never one."""
    out: list[OwnerSection] = []
    for section in sections:
        if (
            _EVERY_STEP.search(section.name)
            or _ANSWERS.search(section.name)
            or _DETAILS_HEADING.search(section.name)
            or _STUCK_HEADING.search(section.name)
        ):
            continue
        items = labelled_items(section.body)
        if len(device_ways(section.body)) > 1:
            out.append(section)
        elif items:
            out += [i for i in items if owner_steps(i.body).actions]
        elif owner_steps(section.body).actions:
            out.append(section)
    return tuple(out)


#: "At these five points ask what they see ...: the page opened, the icon is on the home
#: screen, ...": the owner's checkpoints named once for a part's sub-steps.
_POINTS: Final = re.compile(
    r"\bat\s+(?:these|the\s+following|those)\s+(?:\w+\s+)?(?:points?|places?|moments?)\b"
    r"[^\n]*:\s*(?P<listed>[^:\n]+?)\s*\.?$",
    re.IGNORECASE | re.MULTILINE,
)


def checkpoint_points(text: str) -> tuple[str, ...]:
    """The checkpoints an owner lists once for several sub-steps (`_POINTS`), in order."""
    found = _POINTS.search(text or "")
    if found is None:
        return ()
    return tuple(p.strip(" .") for p in found.group("listed").split(",") if p.strip(" ."))


def _stems(text: str) -> set[str]:
    return {w[:4] for w in _words(text) if len(w) >= 4}


def with_points(name: str, steps: OwnerSteps, points: tuple[str, ...]) -> OwnerSteps:
    """`steps` (the sub-step called `name`) with the owner's listed checkpoint for it on its
    last action, when none of its actions has one and a point shares a word with its name:
    "they are signed in" for "Sign in", "the dashboard total" for "Dashboard"."""
    if not steps.actions or any(a.check for a in steps.actions):
        return steps
    point = next((p for p in points if _stems(p) & _stems(name)), None)
    if point is None:
        return steps
    last = steps.actions[-1]
    return replace(steps, actions=(*steps.actions[:-1], OwnerAction(last.action, point)))


#: "Then ask whether the icon is already on their home screen." before its cases.
_ASKS_WHETHER: Final = re.compile(r"\bask\s+(?:them\s+)?whether\s+(?P<what>[^.?;\n]{4,160})", re.I)
#: A case that is only a yes or a no, which needs its question to read on its own.
_BARE_ANSWER: Final = re.compile(r"^(?:yes|no|not\s+sure|maybe)\b", re.IGNORECASE)
_GO_TO_PART: Final = re.compile(
    rf"\b(?:{_ROUTE_VERBS}|go(?:es)?\s+back\s+to)\s+(?:the\s+)?(?P<quote>[\"“])?"
    r"(?P<name>[^\"”.;,]+)",
    re.IGNORECASE,
)
#: A route written as a sentence rather than a case: "If they are not signed in, start from
#: set-up step 1", "otherwise start from set-up step 4".
_IF_ROUTE: Final = re.compile(
    r"^(?:if|when|once)\s+(?P<when>[^,;:]{2,160}?)\s*[,:]\s*(?:then\s+)?(?P<said>.+)$",
    re.IGNORECASE,
)
#: A case named before a colon whose words only send the call on: "- Booked: go to "X"".
_LABEL_ROUTE: Final = re.compile(
    rf"^[-*•]?\s*(?P<when>[^:,;]{{2,80}}?)\s*:\s*(?P<said>(?:{_ROUTE_VERBS})\b.+)$",
    re.IGNORECASE,
)
_OTHERWISE: Final = re.compile(r"^(?:otherwise|else|if\s+not)\b\s*,?\s*(?P<said>.+)$", re.I)
_ROUTE_CLAUSE: Final = re.compile(r"\s*(?:;|(?<=[.!?])\s+)\s*")
#: A part named by its number: "step 4", "set-up step 1", "STEP 2".
_STEP_REF: Final = re.compile(r"^(?:(?P<part>.*?)\s+)?step\s*(?P<n>\d{1,2})\b", re.IGNORECASE)
_BARE_STEP: Final = re.compile(r"^step\s*(\d{1,2})$", re.IGNORECASE)


def route_target(sections: tuple[OwnerSection, ...], name: str) -> str:
    """The heading or sub-step the target `name` of an owner's route means, for a target
    given by number: "set-up step 4" is the 4th named sub-step of the part whose heading says
    "set-up"; "step 4" is the "STEP 4" part's title, or the 4th sub-step where the request
    has no "STEP n" parts and one list of named sub-steps. A "STEP 4" heading with no title is
    returned as "STEP 4", which `bare_step_number` reads. Any other `name` is returned as it
    is. Before this a route to "step 4" named no step and was dropped."""
    found = _STEP_REF.match(name.strip())
    if found is None:
        return name
    n = int(found.group("n"))
    wanted = _words(found.group("part") or "")
    lists = [(s, items) for s in sections if (items := labelled_items(s.body))]
    if wanted:
        for section, items in lists:
            if wanted & _words(section.name) and n <= len(items):
                return items[n - 1].name
    numbered = next((s for s in sections if s.number == n), None)
    if numbered is not None:
        title = re.sub(r"^step\s*\d{1,2}\s*", "", numbered.name, flags=re.IGNORECASE)
        title = re.sub(r"\([^)]*\)", "", title).strip()
        return title or f"STEP {n}"
    if len(lists) == 1 and n <= len(lists[0][1]):
        return lists[0][1][n - 1].name
    return name


def bare_step_number(name: str) -> int | None:
    """The number of a route target that is only "STEP n" (`route_target`), else None."""
    found = _BARE_STEP.match(name.strip())
    return int(found.group(1)) if found else None


def _names_part(sections: tuple[OwnerSection, ...], name: str) -> bool:
    """Whether `name` is the name of a heading or named sub-step of the request."""
    return bool(whole_part(sections, name)) or bare_step_number(name) is not None


def _sentence_routes(line: str, *, labels: bool = True) -> list[tuple[str, str, bool]]:
    """The routes `line` writes as sentences ("If X, start from Y"; "otherwise go to Z";
    with `labels`, "- Booked: go to "Confirm the day""), as (when, target, quoted). An
    "otherwise" route says which way it is not. A device's label ("Android: go to ...") is
    its path, never a case."""
    out: list[tuple[str, str, bool]] = []
    for clause in _ROUTE_CLAUSE.split(line):
        clause = clause.strip(" .")
        cased = _IF_ROUTE.match(clause) or (_LABEL_ROUTE.match(clause) if labels else None)
        if cased is not None and named_platforms(cased.group("when")):
            continue
        other = None if cased else _OTHERWISE.match(clause)
        said = cased.group("said") if cased else other.group("said") if other else ""
        target = _GO_TO_PART.match(said.strip())
        if target is None:
            continue
        if cased is not None:
            when = cased.group("when").strip()
        else:
            when = f"Otherwise (not: {out[-1][0]})" if out else "Otherwise"
        out.append((when, target.group("name").strip(), bool(target.group("quote"))))
    return out


def _routes_on(sentence: str) -> bool:
    """Whether `sentence` is the owner's way on to a numbered part ("otherwise start from
    set-up step 4"). A quoted target may be a screen ("If it is not there, go to
    "Settings""), so only a step number marks a sentence as no action."""
    return any(
        _STEP_REF.match(name) is not None
        for _when, name, _quoted in _sentence_routes(sentence, labels=False)
    )


def owner_routes(body: str, sections: tuple[OwnerSection, ...] = ()) -> tuple[tuple[str, str], ...]:
    """The ways one part of the request sends the call to another part by name ("Yes -> go
    to "First entry"", "If they are not signed in, start from set-up step 1; otherwise start
    from set-up step 4"), as (when, the part's name), in order. A bare yes or no carries the
    question it answers ("No, or not sure (asked whether the icon is on their home
    screen)"), so the way out reads on its own. With the request's `sections`, a part named
    by number is given its name (`route_target`). A route written as a sentence is kept only
    where its target is quoted or names a part, since "if it is not there, go to Settings" is
    an action on the phone."""
    out: list[tuple[str, str]] = []
    seen = 0
    for line in (body or "").splitlines():
        at = body.find(line, seen)
        seen = at + len(line)
        before = f"{body[:at]} {_ARROW.split(line, maxsplit=1)[0]}"
        asked = [m.group("what") for m in _ASKS_WHETHER.finditer(before)]
        found: list[tuple[str, str]] = []
        for when, said in owner_cases(line):
            target = _GO_TO_PART.search(said)
            if target is None:
                continue
            if _BARE_ANSWER.match(when) and asked:
                when = f"{when} (asked whether {asked[-1].strip()})"
            found.append((when, target.group("name").strip()))
        if not _ARROW.search(line):
            for when, name, quoted in _sentence_routes(line):
                named = route_target(sections, name)
                if quoted or named != name or _names_part(sections, name):
                    found.append((when, name))
        out += [(when, route_target(sections, name)) for when, name in found]
    return tuple(dict.fromkeys(out))


__all__ = [
    "PART_JOIN",
    "SECTION_BUDGET",
    "NotedDetail",
    "OwnerAction",
    "OwnerSection",
    "OwnerSteps",
    "action_parts",
    "bare_step_number",
    "checkpoint_points",
    "device_ways",
    "every_step_rules",
    "labelled_items",
    "laid_out",
    "noted_details",
    "owner_answers",
    "owner_cases",
    "owner_head",
    "owner_routes",
    "owner_sections",
    "owner_steps",
    "part_for",
    "route_target",
    "routes_only",
    "says_first",
    "section_for",
    "stuck_rules",
    "whole_part",
    "with_points",
]
