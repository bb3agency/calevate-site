"""WHICH LANGUAGES AN AGENT CAN ACTUALLY HOLD A CONVERSATION IN — and which it can only
hear.

WHY THIS FILE EXISTS. Nothing in this repository declared an agent's languages. What
existed instead was the same three strings spelled independently in TWELVE places —
`agents/voices.py::Language`, `agents/voice_sync._PRODUCT_LANGUAGES`,
`copilot/agent_actions._LANGUAGES` and a second `_LANGUAGE_LABELS`,
a rented engine adapter's voice-language map, `admin/routes.CreateOrgIn.language`,
`tenancy/signup_routes.Language`, and three tables of labels in the frontend
(`admin/new/languages.ts`, `lib/api/signup.ts`, `lib/agentState.ts`) plus a union
hand-written twice in `admin/ops/voices/page.tsx` — each its own `te-IN`/`hi-IN`/`en-IN`
tuple with its own labels, none derived from another. That is the "one way per problem"
defect on a value the picker, the publish path, the DLT script review and the disclosure
copy all read, and it had already drifted: `en-IN` was "Indian English" on the copilot's
confirmation card and "English (India)" on every screen that card refers to.

**EVERY ONE OF THOSE NOW DERIVES FROM HERE**, with exactly two exceptions that cannot:
`agents/languages.Language` (Pydantic needs a static `Literal` to emit the OpenAPI enum
the whole typed frontend is built on) and migration `c7a41e8b52d9` (a migration is a
snapshot of the schema on the day it ran). Both are held equal to `offered_language_
tags()` by `tests/product_languages_test.py`, which also walks every source file in
`apps/` and `packages/shared/src` and fails if any of them starts spelling the set again.
It was also a list that could not GROW: a product sold as Telugu-first to Indian SMBs has
to be able to answer a Marathi caller, and adding Marathi used to mean finding all twelve
copies. It is now one line here plus the things a language genuinely needs — see
`OFFERED_LANGUAGE_IDS`.

**THE DISTINCTION THIS FILE EXISTS TO PROTECT: STT HEARS MORE THAN TTS CAN SPEAK.**
Sarvam's own SDK declares 23 languages its speech-to-text accepts and 11 its text-to-
speech can produce. An agent holds a conversation in the INTERSECTION and nowhere else.
Offer a caller one of the other twelve and you have built an agent that understands the
question perfectly and then cannot say anything back — a failure that does not appear in
any test, any staging click-through or any screenshot, only on a live call with a real
customer on the line. So "understood" and "answerable" are TWO FIELDS here and are never
collapsed into one boolean, and nothing wider than `conversational_languages()` may ever
reach a picker.

**CAPABLE IS NOT OFFERED, AND THE TWO ARE SEPARATE DECLARATIONS ON PURPOSE.** Eleven
languages are conversational; the product SELLS three (`OFFERED_LANGUAGE_IDS` below, and
`offered_languages()` is what every picker, column, enum and label in `apps/` derives
from). Widening the capability set is a VENDOR fact and lands here when somebody reads a
vendor's list; widening the offer is a COMMERCIAL decision — a language needs disclosure
and recording sentences written in it (`compliance/disclosure.py`), a voice the engine
account actually holds, and somebody willing to answer a caller's second question in it —
and it belongs to the founder, not to whoever is editing this file. Collapsing the two
would make reading a vendor's SDK put eight languages on a client's screen.

The containment runs one way and is asserted, not assumed: every offered language is
conversational (`tests/product_languages_test.py`), so the dead-air failure above cannot
be reached by widening the offer.

WHERE THE VENDOR FACTS COME FROM
--------------------------------------------------------------------------------------
EVIDENCE CLASS: **VERIFIED-VENDOR-SDK** — the vendor's own installed package, read in
this tree on **14 Sep 2026**:

* STT — `sarvamai==0.1.28`, `.venv/lib/python3.12/site-packages/sarvamai/types/
  speech_to_text_language.py:5-31`: a `Literal` of `"unknown"` plus 23 language codes.
  `"unknown"` is Sarvam's auto-detect placeholder, not a language, and is excluded.
* TTS — same wheel, `types/text_to_speech_language.py:5-7`: a `Literal` of exactly 11.

**THE ODIA TRAP, CONFIRMED.** Sarvam spells Odia **`od-IN`**, which is NOT its BCP-47
code — ISO 639-1 for Odia is `or`, and `or-IN` is what every standards-driven layer will
produce. Both of the vendor's own literals say `od-IN` (`speech_to_text_language.py:13`,
`text_to_speech_language.py:6`), so the vendor is at least self-consistent. Whoever wires
Odia against a standards-driven layer meets this on the first call and has no reason to
suspect a one-letter difference.

The response is that **`bcp47` and the vendor wire code are separate fields** and nothing
derives one from the other. `KNOWN_WIRE_CODE_ANOMALIES` is the ledger of every place they
differ, and `tests/languages_test.py` asserts the derived set of differences EQUALS it —
so a second vendor with its own spelling fails the suite rather than a call. The rejected
alternative was to normalise `od-IN` to `or-IN` on the way in and out, which is worse in
the way that matters: it makes the discrepancy invisible, so the next person to read this
table has no way to learn that it is there.

WHAT IS UNVERIFIED, AND WHY THAT IS A VALUE RATHER THAN AN OMISSION
--------------------------------------------------------------------------------------
Support is THREE-VALUED — `supported` / `unsupported` / `unverified` — because
"this vendor cannot speak Maithili" and "nobody has read this vendor's language list" are
different facts with the same shape, and only the first is safe to render as a ✗ on a
client's screen.

* **CARTESIA (TTS, D-547's premium tier): UNVERIFIED here.** Cartesia's own SDK is not
  installed in this tree, and nobody has read its docs host. `agents/voices.py` separately
  records a founder reading of Cartesia's per-snapshot list; that is a repo-internal claim
  about a page nobody here opened (hard rule 11), so it is not restated as verification.

Because `unverified` never counts as support, an unread vendor can only ever SHRINK what
we offer, never silently widen it. Adding Cartesia is then a two-line change and no
rewrite: move its pair into `VERIFIED_VENDOR_LEGS` and add its codes to the rows it
covers. Rows for languages it does not cover are not touched.

THE DISPLAY FIELDS ARE A WEAKER CLASS THAN THE WIRE FIELDS, DELIBERATELY
--------------------------------------------------------------------------------------
`endonym`, `english_name` and `script` are REFERENCE knowledge — ISO 15924 script codes
and the Eighth Schedule's own names. **No primary source has been read for them** and
they are not labelled as though one had been. That is tolerable only because of how
they are used: they are display strings, they reach a screen and never a wire, and the
one field that DOES reach a wire (`wire_code`) comes from the vendor's own literal. A
wrong endonym is a typo somebody reports; a wrong wire code is a dropped call. Where a
language is genuinely written in more than one script in India the row carries the
official one and says so in its `script_note` rather than picking silently. A script's
Unicode `block` is the same class of knowledge, and it is what reads a line's letters back
to a language (`script_languages`).

THE ROWS ARE DATA. Every row lives in `languages.json`, one entry per language, read once:
the endonyms are written in the languages' own letters, which belong in a data file and not
in code, and a language's facts are edited in one place that every reader in `apps/`, the
workers and the shared package derives from.

`direction` is on the SCRIPT rather than the language because that is where the property
lives, and it is here at all because three of the comprehension-only languages (Urdu,
Kashmiri, Sindhi) are right-to-left: a transcript panel or a disclosure line rendered
without it is not merely ugly, it is unreadable.

HARD RULE 2. This module imports nothing but the standard library. The vendor tables
above were READ as evidence and transcribed; they are not imported, and `calevate_shared`
must never import `sarvamai` or any other vendor SDK — those live only in
`apps/api/engine/` and its voice-runtime twin.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any, Final, Literal, cast

__all__ = [
    "KNOWN_WIRE_CODE_ANOMALIES",
    "LANGUAGES",
    "OFFERED_LANGUAGE_IDS",
    "SCRIPTS",
    "STAGED_LANGUAGE_IDS",
    "UNVERIFIED_VENDOR_LEGS",
    "VERIFIED_VENDOR_LEGS",
    "Language",
    "LanguageId",
    "Script",
    "SpeechLeg",
    "SpeechVendor",
    "Support",
    "TextDirection",
    "built_language_tags",
    "built_languages",
    "code_mix",
    "comprehension_only_languages",
    "conversational_languages",
    "find_language",
    "get_language",
    "language_of_tag",
    "offered_language_tags",
    "offered_languages",
    "script_languages",
    "staged_language_tags",
    "staged_languages",
]

#: Our own stable identifier for a language. It is NOT a BCP-47 code and NOT a vendor
#: code, which is the point: the two of those already disagree about Odia, and a key that
#: is neither cannot inherit either one's drift. Stored in columns and sent on our own
#: wire; the vendor codes stay inside the adapters.
LanguageId = Literal[
    "telugu",
    "hindi",
    "english_india",
    "bengali",
    "gujarati",
    "kannada",
    "malayalam",
    "marathi",
    "odia",
    "punjabi",
    "tamil",
    "assamese",
    "bodo",
    "dogri",
    "kashmiri",
    "konkani",
    "maithili",
    "manipuri",
    "nepali",
    "sanskrit",
    "santali",
    "sindhi",
    "urdu",
]

#: Which half of the speech stack. Named for the leg rather than the vendor because the
#: two legs are separately sourced (CLAUDE.md: STT is Sarvam throughout, TTS is chosen
#: per agent, D-547) and the whole finding of this module is that they differ.
SpeechLeg = Literal["stt", "tts"]

#: Speech vendors this product has named. Membership here is NOT a claim that we know
#: what a vendor supports — see `VERIFIED_VENDOR_LEGS`.
SpeechVendor = Literal["sarvam", "cartesia"]

#: Three-valued on purpose. `unverified` is not a softer `unsupported`: it says nobody
#: read the vendor's list, and it is the only one of the three that a human can close.
Support = Literal["supported", "unsupported", "unverified"]

TextDirection = Literal["ltr", "rtl"]


@dataclass(frozen=True, slots=True)
class Script:
    """A writing system, by its ISO 15924 code.

    A value object rather than a bare string so `direction` travels with it. Every layout
    that has to decide `dir="rtl"` then asks the script, and cannot get the answer right
    for Urdu and wrong for Kashmiri. `block` is the script's Unicode block, first and last
    codepoint; `None` for Latin, whose letters say nothing about which language a line is.
    """

    iso15924: str
    english_name: str
    direction: TextDirection
    block: tuple[int, int] | None = None

    @property
    def char_class(self) -> str | None:
        """The block as a regular-expression character class, escaped, so no Indic letter
        has to be written into source code to match one."""
        if self.block is None:
            return None
        return f"[\\u{self.block[0]:04x}-\\u{self.block[1]:04x}]"


#: The (vendor, leg) pairs whose language list was read from the VENDOR'S OWN definition.
#: Only these can produce `supported` or `unsupported`; everything else is `unverified`.
VERIFIED_VENDOR_LEGS: Final[frozenset[tuple[SpeechVendor, SpeechLeg]]] = frozenset(
    {
        # sarvamai==0.1.28, types/speech_to_text_language.py:5-31 (read 14 Sep 2026).
        ("sarvam", "stt"),
        # sarvamai==0.1.28, types/text_to_speech_language.py:5-7 (read 14 Sep 2026).
        ("sarvam", "tts"),
    }
)

#: Named so the gap has a name and an owner, rather than being an absence. Each of these
#: is a leg this product either runs or plans to, whose language coverage NOBODY HAS READ
#: from the vendor. Closing one means reading that vendor's own list, not a figure
#: already in this repository (hard rule 11).
UNVERIFIED_VENDOR_LEGS: Final[frozenset[tuple[SpeechVendor, SpeechLeg]]] = frozenset(
    {
        # D-547's premium TTS rung. Cartesia's SDK is not installed in this tree.
        ("cartesia", "tts"),
    }
)


@dataclass(frozen=True, slots=True)
class Language:
    """One language, and what each speech leg can do with it.

    `codes` is keyed by `(vendor, leg)` and holds the code AS THAT VENDOR SPELLS IT.
    Presence means supported; absence means unsupported on a verified leg and unverified
    on any other. Keying it this way is what lets a second TTS vendor be added without
    touching a single row it does not cover.
    """

    id: LanguageId
    #: The BCP-47 tag. OURS to emit, never assumed to be what a vendor accepts — see the
    #: Odia trap in the module docstring.
    bcp47: str
    #: The language's name in its own script, for a picker a caller's own staff will read.
    endonym: str
    english_name: str
    script: Script
    codes: Mapping[tuple[SpeechVendor, SpeechLeg], str]
    #: What a call in this language is commonly mixed with, as the extraction prompt
    #: names it; `None` for none on file, which reads as "English".
    code_mix: str | None = None

    def support(self, vendor: SpeechVendor, leg: SpeechLeg) -> Support:
        """What we can honestly say about this vendor's leg for this language."""
        if (vendor, leg) in self.codes:
            return "supported"
        if (vendor, leg) in VERIFIED_VENDOR_LEGS:
            return "unsupported"
        return "unverified"

    def wire_code(self, vendor: SpeechVendor, leg: SpeechLeg) -> str | None:
        """The code to put on that vendor's wire, or `None` if it cannot take this one."""
        return self.codes.get((vendor, leg))

    @property
    def understood(self) -> bool:
        """Some VERIFIED STT leg can transcribe it."""
        return any(
            self.support(v, leg) == "supported" for v, leg in VERIFIED_VENDOR_LEGS if leg == "stt"
        )

    @property
    def answerable(self) -> bool:
        """Some VERIFIED TTS leg can speak it."""
        return any(
            self.support(v, leg) == "supported" for v, leg in VERIFIED_VENDOR_LEGS if leg == "tts"
        )

    @property
    def conversational(self) -> bool:
        """BOTH legs. The only property a language picker may offer a client.

        Not stored as a column: a stored boolean can disagree with the two legs it was
        derived from, and the disagreement surfaces as an agent that hears a caller and
        says nothing.
        """
        return self.understood and self.answerable

    @property
    def comprehension_only(self) -> bool:
        """Heard but not answerable. Useful for transcription-only surfaces; never a
        language an agent may be configured to converse in."""
        return self.understood and not self.answerable


_DATA_FILE: Final = "languages.json"


@cache
def _data() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath(_DATA_FILE).read_text(encoding="utf-8")
    )
    return raw


def _script(code: str, row: Mapping[str, Any]) -> Script:
    block = row.get("block")
    return Script(
        iso15924=code,
        english_name=str(row["name"]),
        direction=cast("TextDirection", row["direction"]),
        block=(int(block[0], 16), int(block[1], 16)) if block else None,
    )


def _row(entry: Mapping[str, Any], scripts: Mapping[str, Script]) -> Language:
    """One entry of the data file. The vendor codes are read by name, never by position:
    the two legs differ for twelve of the twenty-three, which is exactly where a positional
    mistake would be invisible."""
    codes: dict[tuple[SpeechVendor, SpeechLeg], str] = {}
    if entry.get("sarvam_stt"):
        codes[("sarvam", "stt")] = str(entry["sarvam_stt"])
    if entry.get("sarvam_tts"):
        codes[("sarvam", "tts")] = str(entry["sarvam_tts"])
    return Language(
        id=cast("LanguageId", entry["id"]),
        bcp47=str(entry["bcp47"]),
        endonym=str(entry["endonym"]),
        english_name=str(entry["english_name"]),
        script=scripts[str(entry["script"])],
        codes=codes,
        code_mix=str(entry["code_mix"]) if entry.get("code_mix") else None,
    )


#: Every script the data file names, by ISO 15924 code.
SCRIPTS: Final[Mapping[str, Script]] = {
    code: _script(code, row) for code, row in _data()["scripts"].items()
}

# ORDERING IS PRODUCT ORDERING AND A PICKER SHOULD RENDER IT AS WRITTEN: the data file's
# order. Telugu first because we are Telugu-first (BRD §1); then the two the product
# already sells beside it; then the rest of the conversational set; then the
# comprehension-only tail, which no picker shows. The rows, their endonyms and their vendor
# codes live in `languages.json`, one entry per language, so a language's own letters never
# have to be written into code. Odia is the one entry whose vendor codes (`od-IN`) are not
# its BCP-47 tag (`or-IN`); see `KNOWN_WIRE_CODE_ANOMALIES`.
_ROWS: Final[tuple[Language, ...]] = tuple(_row(entry, SCRIPTS) for entry in _data()["languages"])


#: Every declared language, in product order. A `Mapping`, not a `dict`: callers read.
LANGUAGES: Final[Mapping[LanguageId, Language]] = {row.id: row for row in _ROWS}

#: EVERY PLACE A VENDOR'S CODE IS NOT THE BCP-47 TAG. An equality-asserted ledger, so a
#: second vendor that spells something its own way fails `tests/languages_test.py` rather
#: than one phone call. Today it holds exactly the Odia trap, on both Sarvam legs.
KNOWN_WIRE_CODE_ANOMALIES: Final[Mapping[tuple[SpeechVendor, SpeechLeg, LanguageId], str]] = {
    ("sarvam", "stt", "odia"): "od-IN",
    ("sarvam", "tts", "odia"): "od-IN",
}


def conversational_languages() -> tuple[Language, ...]:
    """The languages an agent can actually hold a call in, in product order.

    THIS IS THE ONE ANSWER a language picker, the agent-configuration screen and any API
    that offers a choice may use. Anything wider offers a caller an agent that cannot
    reply.
    """
    return tuple(row for row in _ROWS if row.conversational)


#: WHAT THE PRODUCT SELLS, which is a commercial fact and not a vendor one.
#:
#: Three of the eleven conversational languages, Telugu first (BRD §1, and the server
#: default of `agents.language_primary`). It is a SEPARATE declaration from the capability
#: table above for the reason the module docstring gives: reading a vendor's SDK must never
#: be able to put a language on a client's screen.
#:
#: **ADDING ONE IS NOT AN EDIT TO THIS LINE.** A new offered language needs, in the same
#: change: the tag in `apps/api/agents/languages.Language` (the Pydantic/OpenAPI enum), the
#: three spoken sentences in `apps/api/compliance/disclosure.py`, the handover sentence in
#: `apps/api/agents/handoff.py`, a voice in the engine account's catalogue, and the CHECK
#: constraint on `agents.language_primary` widened by a migration. `tests/product_languages_
#: test.py` fails on each of those that is missing, so the requirement is enforced rather
#: than remembered — except the VOICE, which is operational (an engine account's own
#: catalogue, synced and curated) and which no test in this tree can see.
OFFERED_LANGUAGE_IDS: Final[tuple[LanguageId, ...]] = ("telugu", "hindi", "english_india")

#: BUILT BUT NOT YET OFFERED (D-855, founder 23 Oct 2026). Each has its spoken sentences, a
#: place in the `agents` CHECK constraints and in the wire enum, and stays off every client
#: screen and out of every client API until the console switch
#: `staged_agent_languages_enabled` turns it on. The switch refuses a language whose
#: sentences, test call and engine confirmation are not on record
#: (`apps/api/agents/languages.STAGED_LANGUAGE_READINESS`). Offering one for good is moving
#: it from here to `OFFERED_LANGUAGE_IDS`.
STAGED_LANGUAGE_IDS: Final[tuple[LanguageId, ...]] = ("tamil", "kannada", "malayalam", "marathi")


def offered_languages() -> tuple[Language, ...]:
    """The languages this product SELLS today, in the order a picker renders them.

    A subset of `conversational_languages()` and never wider — see the module docstring.
    Rows rather than tags so a caller that needs a label, a script or a text direction has
    it without a second lookup table.
    """
    return tuple(LANGUAGES[language_id] for language_id in OFFERED_LANGUAGE_IDS)


def offered_language_tags() -> tuple[str, ...]:
    """The same three, as the BCP-47 tags our own wire and our own columns carry.

    OUR tags, never a vendor's: `wire_code()` is the only thing that may reach a vendor,
    and the Odia trap in the module docstring is why the two cannot be the same function.
    """
    return tuple(row.bcp47 for row in offered_languages())


def staged_languages() -> tuple[Language, ...]:
    """The languages built and held back from clients (`STAGED_LANGUAGE_IDS`)."""
    return tuple(LANGUAGES[language_id] for language_id in STAGED_LANGUAGE_IDS)


def staged_language_tags() -> tuple[str, ...]:
    return tuple(row.bcp47 for row in staged_languages())


def built_languages() -> tuple[Language, ...]:
    """Every language an agent can be stored in: the offered ones, then the staged ones.
    What the database and the wire enum admit, never what a client is shown."""
    return offered_languages() + staged_languages()


def built_language_tags() -> tuple[str, ...]:
    return tuple(row.bcp47 for row in built_languages())


def comprehension_only_languages() -> tuple[Language, ...]:
    """Understood, not answerable. For transcription-only surfaces and for explaining to
    an operator WHY a language they can see in a transcript is not on the picker."""
    return tuple(row for row in _ROWS if row.comprehension_only)


def get_language(language_id: LanguageId) -> Language:
    """Look one up by our own identifier. Raises `KeyError` on an unknown id — this takes
    a `LanguageId`, so an unknown one is a bug rather than bad input."""
    return LANGUAGES[language_id]


def find_language(code: str) -> Language | None:
    """Look one up by ANY code that identifies it — our id, its BCP-47 tag, or any
    vendor's spelling — returning `None` rather than raising, because this is the arm
    that takes a string off a wire or out of a column.

    It accepts vendor spellings on purpose: `od-IN` arriving from Sarvam and `or-IN`
    arriving from a standards-driven layer are the same language, and a caller that had to
    know which layer produced the string would be re-deriving the trap this module holds.
    """
    for row in _ROWS:
        if code in (row.id, row.bcp47) or code in row.codes.values():
            return row
    return None


def language_of_tag(tag: str | None) -> Language | None:
    """`find_language`, then by the tag's primary subtag alone, so a region we do not
    declare still names its language ("en-US" is English, "te" is Telugu). For naming what a
    listing or a column holds, never for choosing what an agent speaks."""
    clean = (tag or "").strip().replace("_", "-")
    if not clean:
        return None
    exact = find_language(clean)
    if exact is not None:
        return exact
    base = clean.split("-")[0].lower()
    return next((row for row in _ROWS if row.bcp47.split("-")[0].lower() == base), None)


def script_languages() -> tuple[tuple[Script, Language], ...]:
    """Each script with a Unicode block of its own, and the language a line written in it is
    taken to be when nothing else says: the first CONVERSATIONAL language in product order
    written in it (Devanagari is Hindi, Bengali-Assamese is Bengali). A script no
    conversational language is written in (Perso-Arabic, Ol Chiki) has no entry: no agent
    can answer in it, so a call is never placed in it by its letters."""
    found: dict[str, tuple[Script, Language]] = {}
    for row in conversational_languages():
        if row.script.block is not None and row.script.iso15924 not in found:
            found[row.script.iso15924] = (row.script, row)
    return tuple(found.values())


def code_mix(language: Language) -> str:
    """What a call in `language` is commonly mixed with, as the extraction prompt names it:
    the data file's `code_mix`, else English, the one mix true of every Indian call."""
    return language.code_mix or "English"
