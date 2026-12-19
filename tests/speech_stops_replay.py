"""Whole calls put through what our call loop runs on a reply (`whyb_shared.speech_stops`), for
`speech_stops_replay_test.py` and for reading what it would change (`python -m
tests.speech_stops_replay`).

The stored transcripts stand for what the model wrote. A reply the loop would ask for again is said
as it was, because no model answers here; it is counted on its own."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from apps.api.agents.call_mistakes import CallContext, mistakes_in
from whyb_shared.speech_stops import OpenStep, SpeechRules, SpeechWatch, Spoken
from whyb_shared.spoken_guard import honorific_once, said_as_read, spoken_swapped

FIXTURES = Path(__file__).parent / "fixtures"
#: The loop cuts at a mark with a space after it, so an address stays whole.
_CUT = re.compile(r"(?<=[.?!।])\s+")
_INDIC = re.compile("[\u0900-\u0d7f]")


@dataclass(frozen=True)
class Line:
    idx: int
    speaker: str
    text: str


@dataclass(frozen=True)
class Call:
    name: str
    language: str
    turns: tuple[tuple[str, str], ...]
    known: str = ""
    waits: tuple[tuple[str, str], ...] = ()


@dataclass
class Replayed:
    turns: list[Line] = field(default_factory=list)
    stops: Counter[tuple[str, str]] = field(default_factory=Counter)
    #: (the caller's line, the sentence not said, the reply it was in)
    unsaid: list[tuple[str, str, str]] = field(default_factory=list)
    asked_again: list[tuple[str, str]] = field(default_factory=list)
    #: Replies whose first sentence was held, when the loop already sends the second request.
    asked_early: int = 0
    notes: list[str] = field(default_factory=list)
    replies: int = 0
    #: Replies in which nothing at all would have been said.
    silent: int = 0


def replay(call: Call, rules: SpeechRules | None = None, *, speaks_again: bool = False) -> Replayed:
    """`speaks_again`: a reply the loop asks for again is a new one, and not the original."""
    steps = [OpenStep(action=a, wait_for=w) for a, w in call.waits]
    rules = (rules or SpeechRules()).model_copy(update={"steps_waiting": steps})
    watch = SpeechWatch(rules, language=call.language, given=call.known)
    out, heard = Replayed(), list[Spoken]()
    for idx, (speaker, text) in enumerate(call.turns):
        if speaker == "caller" or not any(line.speaker == "agent" for line in heard):
            heard.append(Spoken("caller" if speaker == "caller" else "agent", text))
            out.turns.append(Line(idx, speaker, text))
            continue
        note = watch.note(heard)
        if note is not None:
            watch.note_used(note)
            out.notes.append(note.text)
        gate, said = watch.reply(heard), list[str]()
        written = [_fit(s, call.language) for s in _CUT.split(text.strip())]
        early = False
        for sentence in written:
            said += gate.offer(sentence)
            early = early or gate.needs_another
        out.asked_early += early or gate.only_reacted
        if gate.needs_another or gate.only_reacted:
            out.asked_again.append((gate.held_kind or "stalled", text))
            if speaks_again:
                # What a second answer is like is the model's; only that it is another one counts.
                said, held = [f"answer{len(out.asked_again)}"], gate.say_held()
                out.unsaid += [(call.name, h, text) for h in held]
        said += gate.close()
        gate.over()
        whole = " ".join(said)
        out.replies += 1
        out.silent += not whole
        before = next((s.text for s in reversed(heard) if s.speaker == "caller"), "")
        out.unsaid += [(before, s, text) for s in written if s and s not in whole]
        if whole:
            heard.append(Spoken("agent", whole))
            out.turns.append(Line(idx, "agent", whole))
    for stop in watch.stops():
        out.stops[stop.kind, stop.action] += stop.count
    return out


def _fit(sentence: str, language: str) -> str:
    """The wording rules every sentence of the loop has always gone through."""
    return spoken_swapped(honorific_once(said_as_read(sentence)), language)


def mistakes(call: Call, turns: Sequence[Line]) -> dict[str, int]:
    context = CallContext(known=call.known, waits=call.waits)
    return mistakes_in(turns, language=call.language, context=context)


def as_written(call: Call) -> list[Line]:
    return [Line(i, who, words) for i, (who, words) in enumerate(call.turns)]


def recorded_calls() -> list[Call]:
    """The production calls the repository holds because something went wrong on them."""
    from tests import call_2026_11_24_1215_test as nov24
    from tests import call_2026_11_29_0825_test as nov29
    from tests import call_mistakes_test as listed
    from tests import sri_estates_call_2026_10_30_test as oct30

    dec = json.loads((FIXTURES / "call_2026_12_01_varsha.json").read_text(encoding="utf-8"))
    said = [("agent", dec["opening"])]
    for exchange in dec["exchanges"]:
        said += [("caller", exchange["said"]), ("agent", exchange["reply"])]
    trial = [("agent", oct30.OPENING)]
    for line in oct30.CALL:
        trial += [("caller", line.said), ("agent", line.reply)]

    def turns(lines: Sequence[listed._T] | Sequence[nov24._T]) -> tuple[tuple[str, str], ...]:
        return tuple((line.speaker, line.text) for line in lines)

    return [
        Call("24 Nov 12:15", "te-IN", turns(nov24.CALL)),
        Call("29 Nov 08:25", "te-IN", nov29.CALL, nov29.KNOWN, nov29.WAITS),
        Call("1 Dec", "te-IN", tuple(said), dec["known"]),
        Call("30 Oct Sri Estates", "te-IN", turns(listed.SRI_ESTATES)),
        Call("30 Oct Sri Estates, practice", "te-IN", tuple(trial)),
        Call("2 Nov Rytu Khata", "te-IN", turns(listed.RYTU_KHATA)),
    ]


def good_calls() -> list[Call]:
    """Conversations nothing went wrong on: the extraction golden set, whose calls hold prices,
    times, spelled names and confirmations, and the two calls kept for being right."""
    from tests import call_mistakes_test as listed

    golden = json.loads((FIXTURES / "golden_transcripts.json").read_text(encoding="utf-8"))
    calls = []
    for case in golden["cases"]:
        pairs = [line.partition(":") for line in case["transcript"]]
        turns = tuple((who.strip(), words.strip()) for who, _, words in pairs)
        # Most of the set is written as the recogniser once wrote Telugu, in English letters, and
        # no agent writes so: read as Telugu, every reply of those would be in the wrong language.
        indic = any(_INDIC.search(words) for who, words in turns if who == "agent")
        calls.append(Call(case["id"], "te-IN" if indic else "", turns))
    for name in ("RYTU_KHATA_NUMBER", "RYTU_KHATA_CALL_LATER"):
        turns = tuple((line.speaker, line.text) for line in getattr(listed, name))
        calls.append(Call(name, "en-IN", turns))
    return calls


def _show() -> None:
    for title, calls in (("RECORDED", recorded_calls()), ("GOOD", good_calls())):
        before, after, stops = Counter[str](), Counter[str](), Counter[tuple[str, str]]()
        replies = again = early = silent = notes = chars = 0
        for call in calls:
            done = replay(call)
            before.update(mistakes(call, as_written(call)).keys())
            after.update(mistakes(call, replay(call, speaks_again=True).turns).keys())
            stops += done.stops
            replies, again = replies + done.replies, again + len(done.asked_again)
            early += done.asked_early
            silent, notes = silent + done.silent, notes + len(done.notes)
            chars += sum(len(t) for _, t in call.turns) - sum(len(t.text) for t in done.turns)
            for said, unsaid, reply in done.unsaid:
                print(f"[{call.name}] {said!r}\n   NOT SAID {unsaid!r}\n   OF {reply!r}")
            for kind, reply in done.asked_again:
                print(f"[{call.name}] ASKED AGAIN {kind}: {reply!r}")
            for note in done.notes:
                print(f"[{call.name}] NOTE {note}")
        print(
            f"== {title}: {len(calls)} calls, {replies} replies, asked again {again}, "
            f"second requests {early}, silent {silent}, notes {notes}, characters fewer {chars}"
        )
        print("   before", dict(before))
        print("   after ", dict(after))
        print("   stops ", {f"{k}/{a}": n for (k, a), n in stops.items()})


if __name__ == "__main__":
    _show()
