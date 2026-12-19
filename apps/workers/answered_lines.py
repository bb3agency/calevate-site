"""The lines of an Inbound line's script that fit only a call the agent places, read by meaning.

An Inbound line is written from sources that often describe the calls the business places, and
an agent that also runs a campaign shares both. On 19 Dec 2026 a Telugu line's opening said the
caller had requested the app and asked whether they could talk now. No word list can tell that
in every call language (the words it used were on none of ours), so a model reads the lines and
names the ones at fault; `script_lint.answered_opening_problem` and `answered_line_problem` turn
the answer into findings.

Read twice in a script's life: as Pip writes it (`script_writer`), so the writer repairs its own
lines, and after a save (`script_heal`), where the answer is kept beside the script for the
checks before it goes live, which run inside a request and may not ask a model. Judged only:
nothing here rewrites a line. The owner's script alone is sent, never a caller's words.
"""

from __future__ import annotations

from typing import Any, Final

from whyb_shared.call_script import CallScript

from apps.api.agents.script_lint import OPENING_FIELDS, agent_lines, instruction_fields
from apps.workers.extraction import TenantModelLeg
from apps.workers.script_assist import JsonAnswer, ask_json

READ_INSTRUCTION: Final = (
    "You read the script of an AI phone agent that ANSWERS a business's phone: the person "
    "rang the business. You are given its lines, numbered, in any language: what the agent "
    "says, and what it is told to do. Name each line that fits only a call the business "
    "PLACES to the person: it says why they are being called, says or implies as a fact that "
    "they asked for, requested, enquired about or signed up for something before this call, "
    "asks whether they can talk now or have a minute, or introduces the agent as the one who "
    "called. A line that greets, says who is speaking, offers or gives help, asks what the "
    "caller needs, answers what they said on this call, or agrees a later call they ask for, "
    'fits and is not named. When unsure, do not name it. Return ONLY JSON: {"placed": '
    "[numbers of the lines named]}."
)

_FORMAT: Final[dict[str, object]] = {
    "type": "json_schema",
    "json_schema": {
        "name": "whyb_answered_lines",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"placed": {"type": "array", "items": {"type": "integer"}}},
            "required": ["placed"],
            "additionalProperties": False,
        },
    },
}


def lines_to_read(script: CallScript) -> list[str]:
    """Each line the agent says on a call it answers and each instruction it follows there,
    once, the opening first. What a way out waits for is the caller's words, not a line. A
    "both" voice's opening for its call-backs is said on a call it places, so it is left out,
    as is a hand-written script, which has no lines."""
    if script.raw_override is not None:
        return []
    said = [
        text.strip()
        for path, text in (*agent_lines(script), *instruction_fields(script))
        if path not in OPENING_FIELDS
        and path != "outbound_purpose"
        and not path.endswith((".when", ".wait_for"))
    ]
    return list(dict.fromkeys(line for line in (script.opening_line.strip(), *said) if line))


def parsed_placed(raw: dict[str, Any], lines: list[str]) -> frozenset[str] | None:
    """The named lines by their text; None for an answer without the list. A number no line
    has is dropped."""
    named = raw.get("placed")
    if not isinstance(named, list):
        return None
    return frozenset(lines[n - 1] for n in named if isinstance(n, int) and 1 <= n <= len(lines))


async def read_placed(
    lines: list[str],
    *,
    tenant_leg: TenantModelLeg | None,
    quota_exhausted: bool,
    timeout_s: float,
) -> JsonAnswer[frozenset[str]]:
    """Those of `lines` that fit only a call the agent places, in one small request."""
    return await ask_json(
        "\n".join(f"{n}. {' '.join(line.split())}" for n, line in enumerate(lines, 1)),
        READ_INSTRUCTION,
        parse=lambda raw: parsed_placed(raw, lines),
        azure_format=_FORMAT,
        tenant_leg=tenant_leg,
        quota_exhausted=quota_exhausted,
        max_tokens=600,
        task="answered_lines",
        timeout_s=timeout_s,
    )


__all__ = ["READ_INSTRUCTION", "lines_to_read", "parsed_placed", "read_placed"]
