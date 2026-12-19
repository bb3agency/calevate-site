"""How many real calls the agents used a word or a line on, for the order of the language review
(D-1137).

COUNTS ONLY. The transcripts stay in the database: each account is read under its own tenant id,
the matching runs in SQL over the agent's own redacted turns, and what leaves is a number per
phrase (hard rules 1, 5 and 6). A caller's turn is never read.

BOUNDED. The newest calls of `WINDOW_DAYS`, `MAX_CALLS` in all shared out between the accounts,
and `TIME_BUDGET_S` of reading, kept an hour in Redis. When the budget runs out the counts are of
the calls read so far, and `calls` says how many those were.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import text

from apps.api.agents.voice_stamp import ENGINE_VOICE
from apps.api.campaigns.engine_numbers import live_tenants
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.db.session import tenant_session

log = get_logger(__name__)

WINDOW_DAYS: Final = 30
#: An account's share of `MAX_CALLS` stays between these, so many accounts still give each its
#: newest calls and one account cannot be the whole count.
MIN_PER_ACCOUNT: Final = 10
MAX_PER_ACCOUNT: Final = 100
MAX_CALLS: Final = 1000
TIME_BUDGET_S: Final = 4.0
CACHE_TTL_S: Final = 3600
_CACHE_PREFIX: Final = "whyb:spoken-usage:v1:"

#: The Indic blocks as one range, so a vowel sign counts as part of its word: `\\w` and
#: `[:alnum:]` leave combining marks out, and a Telugu word would fall apart at each one.
_INDIC: Final = r"\u0900-\u0d7f"
_NOT_WORD: Final = re.compile(rf"[^\w{_INDIC}]+")
_SLOT: Final = re.compile(r"\{[^}]*\}")


@dataclass(frozen=True, slots=True)
class Usage:
    """`calls` is how many calls were read; `said` how many of them used each phrase asked for;
    `voices` how many each voice spoke."""

    calls: int
    said: dict[str, int] = field(default_factory=dict)
    voices: dict[str, int] = field(default_factory=dict)


def phrase(words: str) -> str | None:
    """`words` as they are matched: lower case, single spaces, no punctuation. A template is
    matched by its longest stretch without a slot; an instruction in brackets, and anything too
    short to mean one thing, is not matched."""
    if words.lstrip().startswith("("):
        return None
    parts = (_NOT_WORD.sub(" ", part.lower()).strip() for part in _SLOT.split(words))
    longest = max(parts, key=len, default="")
    return longest if len(longest) > 1 else None


#: The same rule in PostgreSQL's words, bound rather than written into the statement, where a
#: class name would read as a parameter.
_NOT_WORD_SQL: Final = r"[^[:alnum:]_\u0900-\u0d7f]+"

#: A phrase counts where it begins a word, as the list itself is matched (`spoken_guard`): the
#: text is padded with one space and every run of other characters made one.
_READ: Final = (
    "WITH recent AS MATERIALIZED ("
    "SELECT c.id, c.voice_settings ->> '" + ENGINE_VOICE + "' AS voice "
    "FROM calls c JOIN agents a ON a.id = c.agent_id "
    "WHERE c.status = 'completed' AND c.created_at >= :since "
    "AND NOT c.trial_call AND NOT c.paid_test_call AND c.forwarding_test_id IS NULL "
    "AND (a.language_primary = :language OR :language = ANY (a.languages_extra)) "
    "ORDER BY c.created_at DESC LIMIT :cap), "
    "said AS MATERIALIZED ("
    "SELECT r.id, ' ' || regexp_replace(lower(string_agg(t.text_redacted, ' ' ORDER BY t.idx)), "
    "CAST(:not_word AS text), ' ', 'g') AS words "
    "FROM recent r JOIN transcript_turns t ON t.call_id = r.id "
    "WHERE t.speaker = 'agent' AND t.text_redacted IS NOT NULL GROUP BY r.id) "
    "SELECT 'calls' AS what, '' AS item, count(*) FROM said "
    "UNION ALL SELECT 'voice', voice, count(*) FROM recent WHERE voice IS NOT NULL GROUP BY voice "
    "UNION ALL SELECT 'said', p.item, count(*) FROM said "
    "JOIN unnest(CAST(:phrases AS text[])) AS p(item) "
    "ON strpos(said.words, ' ' || p.item) > 0 GROUP BY p.item"
)


async def _read_account(
    tenant_id: UUID, *, language: str, phrases: Collection[str], since: datetime, cap: int
) -> Usage:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(_READ),
                {
                    "since": since,
                    "language": language,
                    "cap": cap,
                    "phrases": sorted(phrases),
                    "not_word": _NOT_WORD_SQL,
                },
            )
        ).all()
    counted: dict[str, dict[str, int]] = {"calls": {}, "voice": {}, "said": {}}
    for what, item, count in rows:
        counted[str(what)][str(item)] = int(count)
    return Usage(calls=counted["calls"][""], said=counted["said"], voices=counted["voice"])


async def _read(language: str, phrases: Collection[str]) -> Usage:
    until = time.monotonic() + TIME_BUDGET_S
    since = datetime.now(UTC) - timedelta(days=WINDOW_DAYS)
    calls, said, voices = 0, Counter[str](), Counter[str]()
    tenants = await live_tenants()
    share = min(MAX_PER_ACCOUNT, max(MIN_PER_ACCOUNT, MAX_CALLS // max(1, len(tenants))))
    for tenant_id in tenants:
        left = MAX_CALLS - calls
        if left <= 0 or time.monotonic() > until:
            break
        one = await _read_account(
            tenant_id,
            language=language,
            phrases=phrases,
            since=since,
            cap=min(share, left),
        )
        calls += one.calls
        said.update(one.said)
        voices.update(one.voices)
    return Usage(calls=calls, said=dict(said), voices=dict(voices))


async def language_usage(language: str, phrases: Iterable[str]) -> Usage | None:
    """What agents in `language` said on real calls, or None when it cannot be read now: the
    review then goes by importance alone, so a slow read never keeps anybody out of it."""
    wanted = frozenset(phrases)
    key = f"{_CACHE_PREFIX}{language}"
    try:
        raw = await get_redis().get(key)
        held = json.loads(raw) if raw else None
        if held is not None and wanted <= set(held["asked"]):
            return Usage(calls=held["calls"], said=held["said"], voices=held["voices"])
        usage = await _read(language, wanted)
        await get_redis().set(
            key,
            json.dumps(
                {
                    "asked": sorted(wanted),
                    "calls": usage.calls,
                    "said": usage.said,
                    "voices": usage.voices,
                }
            ),
            ex=CACHE_TTL_S,
        )
    except Exception as exc:
        log.warning("spoken_usage_unread", extra={"error": type(exc).__name__})
        return None
    return usage


__all__ = ["WINDOW_DAYS", "Usage", "language_usage", "phrase"]
