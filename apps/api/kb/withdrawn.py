"""What a fact leaves behind when its source is taken off the agents (D-1142).

Taking a source down takes it out of the search and out of each agent's known facts at once. Two
other texts may have been written from it: the company training, which Pip writes and every agent
carries, and a script, which is the owner's. Pip's rewrite of the training follows in a minute or
more and can be refused, and then the old text would go on being said. So Pip's own sentences that
rest on the withdrawn words go now, in the same transaction; the owner's own words are never
touched, and where a script still says it, the owner is told which.

A sentence rests on the withdrawn words when it holds something only they held: a figure, or two
of their words, that no remaining source, profile line, fact or overview holds. A sentence
taken out by mistake comes back with Pip's rewrite, from what remains.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.call_script import CallScript, compile_call_script

from apps.api.core.logging import get_logger
from apps.api.kb.figures import figures

log = get_logger(__name__)

#: Words only the withdrawn source held that make a sentence its own.
_OWN_WORDS: Final = 2
#: A one-digit number is in everything.
_SMALLEST_FIGURE: Final = 10

_WORDS_OF_SQL: Final = text(
    "SELECT string_agg(d.content || ' ' || coalesce(d.gloss, ''), ' ') FROM kb_documents d "
    "WHERE d.source_id = ANY(CAST(:ids AS uuid[]))"
)
_REMAINING_SQL: Final = text(
    "SELECT string_agg(d.content || ' ' || coalesce(d.gloss, '') || ' ' || s.name, ' ') "
    "FROM kb_documents d JOIN kb_sources s ON s.id = d.source_id "
    "WHERE s.is_active AND s.name <> :facts"
)


@dataclass(frozen=True, slots=True)
class OnlyThere:
    """What the withdrawn words held and nothing that remains does."""

    figures: frozenset[int]
    words: frozenset[str]

    def holds(self, sentence: str) -> bool:
        from apps.api.retrieval.compiled_facts import tokens

        return bool(self.figures & figures(sentence)) or (
            len(self.words & tokens(sentence)) >= _OWN_WORDS
        )


async def words_of(session: AsyncSession, source_ids: list[UUID]) -> str:
    """The words of these sources and their English lines, read before they are taken down."""
    found = await session.execute(_WORDS_OF_SQL, {"ids": [str(i) for i in source_ids]})
    return str(found.scalar() or "")


async def only_there(session: AsyncSession, *, tenant_id: UUID, gone: str) -> OnlyThere:
    """Read after the source is down, so what is live is what remains."""
    # Deferred: these reach this module through the agents and `kb.service`.
    from apps.api.retrieval.compiled_facts import tokens
    from apps.api.teach.facts import FACTS_SOURCE_NAME, list_facts
    from apps.api.tenancy.business_profile import profile_fact_lines

    remaining = " ".join(
        [
            str(
                (await session.execute(_REMAINING_SQL, {"facts": FACTS_SOURCE_NAME})).scalar() or ""
            ),
            *await profile_fact_lines(session, tenant_id=tenant_id),
            # From the list itself: a removed fact stays in its source until that is published
            # again, a moment later.
            *(f"{fact.question or ''} {fact.text}" for fact in await list_facts(session)),
            str(
                (
                    await session.execute(text("SELECT overview FROM company_trainings LIMIT 1"))
                ).scalar()
                or ""
            ),
        ]
    )
    return OnlyThere(
        figures=frozenset(n for n in figures(gone) - figures(remaining) if n >= _SMALLEST_FIGURE),
        words=tokens(gone) - tokens(remaining),
    )


async def drop_from_training(session: AsyncSession, *, tenant_id: UUID, gone: str) -> int:
    """Take out of the company training what Pip wrote from `gone`. Returns the sentences that
    went. Called before the agents are refreshed, so one republished now is given the new text."""
    from apps.api.agents.company_training import drop_pips_sentences

    if not gone.strip():
        return 0
    only = await only_there(session, tenant_id=tenant_id, gone=gone)
    dropped = await drop_pips_sentences(session, tenant_id, only.holds)
    if dropped:
        log.info(
            "kb_withdrawn_from_training",
            extra={"tenant_id": str(tenant_id), "sentences": dropped},
        )
    return dropped


@dataclass(frozen=True, slots=True)
class ScriptHolding:
    """An inbound line or a campaign: the two things an owner writes a script for."""

    kind: Literal["inbound_line", "campaign"]
    id: UUID
    name: str


_SCRIPTS_SQL: Final = text(
    "SELECT 'inbound_line' AS kind, id, name, script FROM inbound_lines "
    "WHERE tenant_id = :tid AND archived_at IS NULL AND script IS NOT NULL "
    "UNION ALL SELECT 'campaign', id, name, script FROM campaigns WHERE tenant_id = :tid "
    "AND archived_at IS NULL AND script IS NOT NULL "
    "AND status NOT IN ('completed', 'cancelled') ORDER BY 1 DESC, 3, 2 LIMIT 100"
)


async def scripts_holding(
    session: AsyncSession, *, tenant_id: UUID, gone: str
) -> list[ScriptHolding]:
    """The lines and campaigns whose own script still states a figure only `gone` held: a price
    or a number the owner has to change there. Words alone are not enough to say that."""
    if not gone.strip():
        return []
    only = await only_there(session, tenant_id=tenant_id, gone=gone)
    if not only.figures:
        return []
    rows = (await session.execute(_SCRIPTS_SQL, {"tid": tenant_id})).all()
    return [
        ScriptHolding(row.kind, UUID(str(row.id)), str(row.name))
        for row in rows
        if only.figures & figures(compile_call_script(CallScript.model_validate(row.script)))
    ]


__all__ = [
    "OnlyThere",
    "ScriptHolding",
    "drop_from_training",
    "only_there",
    "scripts_holding",
    "words_of",
]
