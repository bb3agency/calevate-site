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
    dropped_voices,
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
from apps.api.engine import acting_engine_name, get_engine, on_engine
from apps.api.engine.acting import moving_engine
from apps.api.engine.hosted_platform import engine_platform_label

log = get_logger(__name__)

#: No Clear voice the new engine can speak is on offer in this agent's language.
NO_VOICE_HERE: Final = "engine_has_no_voice_for_agent"

#: Which voice stood in for which, newest first.
_MOVES_SQL: Final = text(
    "SELECT from_voice, to_voice FROM agent_voice_moves WHERE agent_id = :aid "
    "ORDER BY updated_at DESC LIMIT 50"
)

_RECORD_SQL: Final = text(
    "INSERT INTO agent_voice_moves (id, tenant_id, agent_id, from_voice, to_voice, created_at, "
    "updated_at) VALUES (:id, :tid, :aid, :from, :to, now(), now()) "
    "ON CONFLICT (agent_id, from_voice, to_voice) DO UPDATE SET updated_at = now()"
)


async def _usable_here(session: AsyncSession, voice_ids: Iterable[str], *, engine: str) -> set[str]:
    """Those of `voice_ids` that `engine` can speak and still lists. Engines on our own keys
    speak one provider's voices, and each lists its own share of them. A Studio voice is ours on
    every engine."""
    spoken = {voice for voice in voice_ids if speaks_here(engine, voice)}
    shared = {v for v in spoken if (ref := parse_hosted_voice_id(v)) and ref.source == "engine"}
    return spoken - await dropped_voices(session, shared, engine=engine)


async def _paired(
    session: AsyncSession, *, agent_id: UUID, voice_id: str, engine: str
) -> str | None:
    """The voice that stood in for this one on `engine`, or that it stands in for: read both
    ways and through the voices between, so an agent that went by way of another engine gets
    its own voice back."""
    moves = [
        (str(a), str(b)) for a, b in (await session.execute(_MOVES_SQL, {"aid": agent_id})).all()
    ]
    usable = await _usable_here(session, {v for move in moves for v in move}, engine=engine)
    seen, nearest_first = {voice_id}, [voice_id]
    for voice in nearest_first:
        for pair in moves:
            if voice in pair and (other := pair[pair[0] == voice]) not in seen:
                if other in usable:
                    return other
                seen.add(other)
                nearest_first.append(other)
    return None


async def voice_here(session: AsyncSession, *, agent_id: UUID, voice_id: str | None) -> str | None:
    """The voice this agent speaks on the acting engine: its own where that engine has it, else
    the one recorded as standing in for it. Its own again when none is recorded, which a publish
    then replaces (`settle_voice`) or refuses by name."""
    engine = acting_engine_name()
    if voice_id is None or await _usable_here(session, [voice_id], engine=engine):
        return voice_id
    return await _paired(session, agent_id=agent_id, voice_id=voice_id, engine=engine) or voice_id


async def spoken_voice_id(
    session: AsyncSession, *, agent_id: UUID, voice_id: str | None
) -> str | None:
    """The voice this agent's callers hear: `voice_here` on the engine it works on. The column
    keeps the agent's own choice so that it comes back with the agent, so every screen that
    names the agent's voice reads it through here, or it names a voice nobody hears."""
    from apps.api.agents.where_it_works import engine_of_agent

    if voice_id is None or parse_hosted_voice_id(voice_id) is None:
        return voice_id
    with on_engine(await engine_of_agent(session, agent_id=agent_id)):
        return await voice_here(session, agent_id=agent_id, voice_id=voice_id)


async def keeps_voice(session: AsyncSession, *, voice_id: str) -> bool:
    """Can the acting engine go on with this voice, for an agent about to be moved to it?"""
    return bool(await _usable_here(session, [voice_id], engine=acting_engine_name()))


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
    records nothing. `voice_id` unchanged where the acting engine has it. A voice its list
    dropped is replaced only for an agent being moved there: any other publish is refused by
    name, and a person chooses."""
    engine = acting_engine_name()
    if voice_id is None or parse_hosted_voice_id(voice_id) is None:
        return voice_id
    if speaks_here(engine, voice_id) and (
        moving_engine() is None or await keeps_voice(session, voice_id=voice_id)
    ):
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
    "keeps_voice",
    "nearest",
    "record_voice_move",
    "settle_voice",
    "spoken_voice_id",
    "voice_here",
]
