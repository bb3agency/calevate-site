"""An agent's voice on an engine that cannot speak the one it has (D-1097).

A Studio voice is Cartesia on our key on every engine, so it is never changed. A Clear voice is
the engine's own: ThinnestAI's hosted voices on ThinnestAI, Sarvam's Bulbul on Bolna and on our
own loop (`engine/own_stack`). An agent moving between the two is given the nearest voice on
offer there, the pair is written down (`agent_voice_moves`), and moving back gives it its own
voice again, unless somebody chose another one meanwhile.

`service._load_agent` is the one reader of an agent's row, so it asks `voice_here` and every
config composed from that row (the agent's, its lines', its campaigns', a dial's) speaks a
voice the engine it is for can speak.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.hosted_voices import (
    STUDIO_VOICE_PROVIDER,
    HostedVoiceRow,
    list_hosted_voices,
    offered_hosted_voices,
    parse_hosted_voice_id,
    speaks_here,
)
from apps.api.agents.voice_offer import tts_price_is_billable
from apps.api.agents.voice_pick import rank_voices
from apps.api.billing.engine_minutes import attested_rate_keys
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.engine import acting_engine_name, get_engine
from apps.api.engine.hosted_platform import engine_platform_label

log = get_logger(__name__)

#: No Clear voice the new engine can speak is on offer in this agent's language.
NO_VOICE_HERE: Final = "engine_has_no_voice_for_agent"

#: The voices this one stands in for, or that stood in for it, newest first: the pairs are
#: read both ways.
_PAIRED_SQL: Final = text(
    "SELECT CASE WHEN to_voice = :v THEN from_voice ELSE to_voice END FROM agent_voice_moves "
    "WHERE agent_id = :aid AND :v IN (from_voice, to_voice) ORDER BY updated_at DESC LIMIT 20"
)

_RECORD_SQL: Final = text(
    "INSERT INTO agent_voice_moves (id, tenant_id, agent_id, from_voice, to_voice, created_at, "
    "updated_at) VALUES (:id, :tid, :aid, :from, :to, now(), now()) "
    "ON CONFLICT (agent_id, from_voice, to_voice) DO UPDATE SET updated_at = now()"
)


async def _paired(
    session: AsyncSession, *, agent_id: UUID, voice_id: str, engine: str
) -> str | None:
    rows = await session.execute(_PAIRED_SQL, {"aid": agent_id, "v": voice_id})
    return next((str(v) for v in rows.scalars() if speaks_here(engine, str(v))), None)


async def voice_here(session: AsyncSession, *, agent_id: UUID, voice_id: str | None) -> str | None:
    """The voice this agent speaks on the acting engine: its own where that engine can speak
    it, else the one recorded as standing in for it. Its own again when none is recorded, which
    a publish then replaces (`settle_voice`) or refuses by name."""
    engine = acting_engine_name()
    if voice_id is None or speaks_here(engine, voice_id):
        return voice_id
    return await _paired(session, agent_id=agent_id, voice_id=voice_id, engine=engine) or voice_id


def nearest(
    rows: Iterable[HostedVoiceRow], like: HostedVoiceRow | None, *, language: str
) -> HostedVoiceRow | None:
    """The voice of `rows` (already best-first for the agent's language) closest to `like`: the
    same gender before anything else, then one whose own language is the agent's (every Sarvam
    voice speaks them all, with its own accent), then the most tones in common, then the given
    order."""
    ranked = list(rows)
    if like is None or not ranked:
        return ranked[0] if ranked else None
    wanted = set(like.tones)
    return min(
        enumerate(ranked),
        key=lambda pair: (
            like.shelf_gender is not None and pair[1].shelf_gender != like.shelf_gender,
            pair[1].native_language not in (None, language),
            -len(wanted & set(pair[1].tones)),
            pair[0],
        ),
    )[1]


async def choose_voice_here(
    session: AsyncSession, *, agent_id: UUID, voice_id: str, language: str
) -> str:
    """The voice to give an agent that speaks `voice_id` on an engine that cannot: the one it
    was paired with last time, while it is still usable, else the nearest one on offer. Reads
    only."""
    engine = acting_engine_name()
    attested = await attested_rate_keys(session, engine=engine, at=datetime.now(UTC))
    paired = await _paired(session, agent_id=agent_id, voice_id=voice_id, engine=engine)
    catalogue = {row.voice_id: row for row in await list_hosted_voices(session, scope="all")}
    if paired is not None and (held := catalogue.get(paired)) is not None and held.keepable:
        return paired
    found = nearest(
        rank_voices(
            await offered_hosted_voices(session),
            rung="clear",
            engine=engine,
            language=language,
            attested=attested,
            platform=engine_platform_label(get_engine()),
            voice_key_priced=tts_price_is_billable(STUDIO_VOICE_PROVIDER),
        ),
        catalogue.get(voice_id),
        language=language,
    )
    if found is None:
        raise ProblemError(
            kind="business_rule",
            code=NO_VOICE_HERE,
            title="No voice is ready for this agent",
            detail="None of the voices on offer can speak this agent's language right now.",
            remediation="Add and switch on a Clear voice in its language, then try again.",
        )
    return found.voice_id


async def settle_voice(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, voice_id: str | None, language: str
) -> str | None:
    """`choose_voice_here` for a publish: recorded in its transaction, so a publish that fails
    records nothing. `voice_id` unchanged where the acting engine speaks it."""
    engine = acting_engine_name()
    if voice_id is None or parse_hosted_voice_id(voice_id) is None or speaks_here(engine, voice_id):
        return voice_id
    chosen = await choose_voice_here(
        session, agent_id=agent_id, voice_id=voice_id, language=language
    )
    await record_voice_move(
        session, tenant_id=tenant_id, agent_id=agent_id, from_voice=voice_id, to_voice=chosen
    )
    log.info("agent_voice_moved", extra={"agent_id": str(agent_id), "engine": engine})
    return chosen


async def record_voice_move(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, from_voice: str, to_voice: str
) -> None:
    await session.execute(
        _RECORD_SQL,
        {"id": uuid7(), "tid": tenant_id, "aid": agent_id, "from": from_voice, "to": to_voice},
    )


__all__ = [
    "NO_VOICE_HERE",
    "choose_voice_here",
    "nearest",
    "record_voice_move",
    "settle_voice",
    "voice_here",
]
