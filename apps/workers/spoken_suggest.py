"""Up to three more natural ways to say one line of ours, for the language review (D-1137).

Asked only when the operator presses Suggest, on our own words and nothing else: no transcript,
caller or client reaches this. Gemini only, because what comes back is read as writing and the
standby's terms permit training on inputs (CLAUDE.md, "Language models outside the call"). An
answer is an offer on a screen: nothing here saves, and the founder writes the Telugu.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from whyb_shared.languages import find_language

from apps.api.agents.assist_leg import google_assist_leg
from apps.api.core.errors import ProblemError
from apps.workers.script_assist import JsonAnswer, UnusableAnswerError, ask_json

MAX_SUGGESTIONS: Final = 3
MAX_ANSWER_TOKENS: Final = 500
#: What one press is costed at before it is asked: the instruction and one line in, three lines
#: in an Indian script out. The ledger records what it really used.
ESTIMATED_TOKENS_IN: Final = 400
ESTIMATED_TOKENS_OUT: Final = 250

SYSTEM_PROMPT: Final = (
    "You help a native speaker review what a phone agent says. You are given one line or word, "
    "the language, and when it is said. Offer up to three other ways a warm, ordinary person "
    "would say it on the phone today: everyday speech, never literary or textbook forms, never "
    "longer than the original, the same meaning and politeness. Keep every {slot} exactly as it "
    "is written. Follow the writing rule you are given. Offer fewer than three when fewer are "
    "natural, and none when the original is already the natural one. Do not number or explain "
    'them. Return ONLY JSON: {"suggestions": [str]}.'
)

_SCHEMA: Final = {
    "type": "object",
    "properties": {"suggestions": {"type": "array", "items": {"type": "string"}}},
    "required": ["suggestions"],
    "additionalProperties": False,
}


def prompt_for(*, words: str, language: str, said_when: str, rule: str, instead_of: str) -> str:
    row = find_language(language)
    lines = [
        f"Language: {row.english_name if row is not None else language}",
        f"Words: {words}",
        f"When it is said: {said_when}",
        f"Writing rule: {rule}",
    ]
    if instead_of:
        lines.append(f"It is said in place of the formal word: {instead_of}")
    return "\n".join(lines)


def parse_suggestions(
    raw: dict[str, Any], *, words: str, problem: Callable[[str], str | None]
) -> list[str]:
    """The usable suggestions, at most three. One that could not be saved as it stands
    (`problem`), or that only repeats the words, is dropped; an answer in another shape is sent
    back once by the ladder."""
    offered = raw.get("suggestions")
    if not isinstance(offered, list):
        raise UnusableAnswerError("`suggestions` must be a list of strings")
    kept: list[str] = []
    for one in offered:
        said = " ".join(str(one).split())
        if said and said != words and said not in kept and problem(said) is None:
            kept.append(said)
    return kept[:MAX_SUGGESTIONS]


async def suggest_words(
    *,
    words: str,
    language: str,
    said_when: str,
    rule: str,
    instead_of: str,
    problem: Callable[[str], str | None],
) -> JsonAnswer[list[str]]:
    leg = google_assist_leg()
    if not leg.serves_dashboard:
        raise ProblemError(
            kind="business_rule",
            code="spoken_suggestions_unavailable",
            title="Suggestions cannot be made right now",
            detail="The model that writes them is not set up here.",
            remediation="Write the words yourself, or try again later.",
        )
    return await ask_json(
        prompt_for(
            words=words,
            language=language,
            said_when=said_when,
            rule=rule,
            instead_of=instead_of,
        ),
        SYSTEM_PROMPT,
        task="spoken_suggest",
        parse=lambda raw: parse_suggestions(raw, words=words, problem=problem),
        azure_format={
            "type": "json_schema",
            "json_schema": {"name": "spoken_suggestions", "strict": True, "schema": _SCHEMA},
        },
        tenant_leg=leg,
        max_tokens=MAX_ANSWER_TOKENS,
        gemini_only=True,
    )


__all__ = [
    "ESTIMATED_TOKENS_IN",
    "ESTIMATED_TOKENS_OUT",
    "MAX_SUGGESTIONS",
    "SYSTEM_PROMPT",
    "parse_suggestions",
    "prompt_for",
    "suggest_words",
]
