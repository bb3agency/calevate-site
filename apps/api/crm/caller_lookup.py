"""What an agent may know about an inbound caller before it answers (D-716).

The answer to the voice platform's caller lookup (`worker/engine_lookups.py`): a handful of
short values that fill `{{name}}` and the like in the agent's greeting and instructions.
Read from THIS tenant's records only, with reads only and no network calls, because the
caller hears ringing while the engine waits for the answer.

WHAT IS SENT: `name`, `first_name` and `lead_name` (letters and spaces only), when the
number belongs to a lead. A value is used only where a `{{key}}` names it in the greeting or
the instructions (`call_script.substitute_variables`); `lead_name` is the script's merge field
(`whyb_shared.call_script.STANDARD_VARIABLES`). Founder decision 15 (10 Oct 2026) also sent
`product_interest`, `caller_known`, `callback_allowed`, `last_call_topic`, `open_callback` and
`preferred_language`; no prompt, script or greeting ever named them, so they filled nothing and are
no longer read. One comes back as a key here together with the `{{key}}` that uses it.

`booked_call_back`, the day and time of a call back this person is already promised, so an agent
does not book a second one as if they were new (D-1142). It says when, never what about.

`earlier_calls`, on an engine that keeps no caller memory and for an agent whose owner switched
memory on and accepted its statement (D-1098): what our own calls with this person said.

NEVER SENT: the number, email, address, amounts, notes, transcript text or any other field
of the lead. The lookup is answered on the number the call CLAIMS to come from, which is caller
ID and can be spoofed, so nothing here is anything a caller
spoofing a number should be able to learn beyond a name. Memory is the owner's own exception
to that, and off until they choose it.

Limits are the vendor's: at most 20 values, each at most 150 characters, scalars only
(update-agent `callStartUrl`, read 10 Oct 2026).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.calling_window import IST
from whyb_shared.engine import CALL_BACK_VARIABLE, EARLIER_CALLS_VARIABLE, call_variable_value

from apps.api.compliance.caller_memory import MEMORY_ON_SQL
from apps.api.compliance.retention_defaults import CALLER_MEMORY_DAYS
from apps.api.core.settings import get_settings
from apps.api.crm.service import redacted_summary

MAX_VALUES: Final = 20
MAX_VALUE_CHARS: Final = 150
NAME_MAX: Final = 40

_SPACES = re.compile(r"\s+")


def clean_name(raw: Any) -> str | None:
    """Letters and spaces only, any script, at most `NAME_MAX` characters."""
    if not isinstance(raw, str):
        return None
    kept = "".join(ch if unicodedata.category(ch)[0] in ("L", "M") else " " for ch in raw)
    name = _SPACES.sub(" ", kept).strip()[:NAME_MAX].strip()
    return name or None


def bounded(values: dict[str, str]) -> dict[str, str]:
    """The vendor's limits, applied here so nothing is cut where we cannot see it."""
    out: dict[str, str] = {}
    for key, value in values.items():
        if len(out) >= MAX_VALUES:
            break
        if value:
            out[key] = value[:MAX_VALUE_CHARS]
    return out


#: The most of one earlier call's summary the agent is given: about its first two sentences,
#: which is what a summary is asked to hold. The list is read on every turn of the call.
EARLIER_CALL_CHARS: Final = 300

#: Read off our calls at the moment of the call, so the switch, the owner's statement and an
#: erasure all count at once. Only this agent's calls, as the engine that keeps its own memory
#: does, and only as far back as the statement promises notes are kept.
_EARLIER_CALLS_SQL: Final = (
    "SELECT COALESCE(c.started_at, c.created_at) AS at, c.summary FROM calls c "
    "JOIN agents a ON a.id = c.agent_id JOIN organizations o ON o.id = a.tenant_id "
    f"WHERE c.agent_id = :aid AND {MEMORY_ON_SQL} AND btrim(c.summary) <> '' "
    "AND (c.from_e164 = :p OR c.to_e164 = :p) "
    "AND :p = CASE WHEN c.direction = 'inbound' THEN c.from_e164 ELSE c.to_e164 END "
    "AND c.created_at > now() - make_interval(days => COALESCE((SELECT r.ttl_days FROM "
    "retention_policies r WHERE r.data_category = 'caller_memory' "
    "AND r.tenant_id = a.tenant_id), :days)) "
    "ORDER BY at DESC LIMIT :n"
)


async def earlier_calls(session: AsyncSession, *, agent_id: UUID, phone_e164: str) -> str:
    """What this agent's earlier calls with this person said, newest first, as one line of the
    prompt; empty while its memory is off or they never spoke.

    Summaries and not transcripts: short enough to read on every turn. Redacted, because the
    agent can say anything it is given and the number is only what the caller claims."""
    rows = (
        await session.execute(
            text(_EARLIER_CALLS_SQL),
            {
                "aid": agent_id,
                "p": phone_e164,
                "days": CALLER_MEMORY_DAYS,
                "n": get_settings().caller_memory_calls_recalled,
            },
        )
    ).all()
    told = []
    for at, summary in rows:
        said = call_variable_value(redacted_summary(summary) or "", EARLIER_CALL_CHARS)
        told.append(f"{at.astimezone(IST):%-d %b %Y}: {said}")
    return "; ".join(told)


async def booked_call_back(session: AsyncSession, *, phone_e164: str) -> str:
    """When this person is next promised a call back, in Indian time; empty when they are not."""
    at = (
        await session.execute(
            text(
                "SELECT min(requested_at) FROM scheduled_callbacks "
                "WHERE phone_e164 = :p AND status = 'scheduled' AND requested_at > now()"
            ),
            {"p": phone_e164},
        )
    ).scalar()
    return "" if at is None else f"{at.astimezone(IST):%a %d %b, %I:%M %p}"


async def caller_variables(
    session: AsyncSession, *, agent_id: UUID, phone_e164: str, recall: bool = False
) -> dict[str, str]:
    """The lookup answer for `phone_e164` calling `agent_id`, from the records of the
    session's tenant (RLS scopes the read). `recall`: the engine keeps no caller memory, so an
    agent that remembers its callers is told here (`earlier_calls`)."""
    known = await _known_caller(session, agent_id=agent_id, phone_e164=phone_e164)
    booked = await booked_call_back(session, phone_e164=phone_e164)
    if booked:
        known[CALL_BACK_VARIABLE] = booked
    if recall:
        told = await earlier_calls(session, agent_id=agent_id, phone_e164=phone_e164)
        if told:
            known[EARLIER_CALLS_VARIABLE] = told
    return known


async def _known_caller(
    session: AsyncSession, *, agent_id: UUID, phone_e164: str
) -> dict[str, str]:
    lead = (
        await session.execute(
            text(
                "SELECT name FROM leads WHERE phone_e164 = :p AND deleted_at IS NULL "
                # The lead this agent holds first, then the newest of any other agent's.
                "ORDER BY (agent_id = :aid) DESC, updated_at DESC LIMIT 1"
            ),
            {"p": phone_e164, "aid": agent_id},
        )
    ).scalar()
    name = clean_name(lead)
    if not name:
        return {}
    return bounded({"name": name, "lead_name": name, "first_name": name.split(" ")[0]})


__all__ = [
    "MAX_VALUES",
    "MAX_VALUE_CHARS",
    "booked_call_back",
    "bounded",
    "caller_variables",
    "clean_name",
    "earlier_calls",
]
