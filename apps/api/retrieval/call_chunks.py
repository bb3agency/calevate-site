"""The TRANSCRIPT scope's store half: discovery, re-read, and the two forgetting arms.

`call_projection.py` decides what a chunk IS (a window of turns, ending on an answer, with
the speaker labelled). This module is everything that touches the database on its behalf:
what needs projecting, how to read a claimed chunk's text back, and — the part that matters
more than the search — how a caller's sentence is reached when they ask to be forgotten and
when the tenant's retention clock runs out.

--------------------------------------------------------------------------------
THE PREMISE: AN EMBEDDING OF A CALLER'S SENTENCE IS A COPY OF THAT SENTENCE
--------------------------------------------------------------------------------
Not a figure of speech. The vector is a deterministic function of the text and is
substantially invertible with the model; `caller_chunks.tsv` is literally the caller's
lexemes. So "the transcript was scrubbed" is not the same statement as "the sentence is
gone", and this module is where the second one is made true.

**A `CASCADE` ON `call_id` DOES NOT DO IT, AND THIS IS THE MISTAKE THAT SHIPPED TWICE.**
A DPDP erasure does not DELETE a call — `execute_deletion_request` overwrites
`transcript_turns.text` / `.text_redacted` with `retention.REDACTED_MARK`, sets
`calls.summary = NULL` and KEEPS the row, because a call is billing evidence
(`usage_events` references it under FK RESTRICT). Nothing is deleted, so a cascade never
fires. `insights/service.scrub_quotes_for_calls` exists because exactly this happened to
the knowledge-gap quotes; `retention.DERIVED_COPIES` exists because exactly this happened
to `calls.summary`. This scope is the third instance of the same shape, and the response is
the same one that worked: an EXPLICIT arm, `retrieval/caller_erasure`, called by name from
both erasure paths (`erase_subject_vectors`, `erase_tenant_vectors`, both keyed on
`call_id` among others) and from the retention sweep (`EXPIRE_CHUNKS_SQL`).

**AND THE RETENTION CLOCK IS THE OTHER HALF.** An erasure is a request somebody makes; a
retention period is a promise made to every caller who never makes one. A table no
`retention_policies.data_category` names never expires, so these rows carry
`retention_category = 'transcript'` — set by `caller_projections.CallerProjection`, which
derives it from `models.SUBJECT_RETENTION` rather than letting this scope choose — and
the sweep's `caller_erasure.EXPIRE_CHUNKS_SQL` is the arm that reads it.

--------------------------------------------------------------------------------
SCRUBBED, NOT DELETED — THE TOMBSTONE IS THE POINT
--------------------------------------------------------------------------------
Both arms EMPTY the row and set `scrubbed_at`; neither deletes it. `scrub_quotes_for_calls`
keeps its row so a client's analytics do not silently move under a stranger's erasure; here
the reason is sharper still — **discovery re-projects anything with no live projection**, so
deleting the row would let the next tick re-project the call and re-buy a vector for text
the erasure had just destroyed. Money spent to undo a legal obligation, on a certificate
already signed. The tombstone is what makes the forgetting durable, and
`caller_projections._UPSERT_SQL`'s `WHERE caller_chunks.scrubbed_at IS NULL` is what honours
it.

`ck_caller_chunks_forgotten_has_no_keys` is the database's own check that an emptied row
really has no keys left, so neither arm can half-forget a row even if this module is wrong.

--------------------------------------------------------------------------------
WHAT DISCOVERY REFUSES TO PROJECT
--------------------------------------------------------------------------------
A call with no usable turn, and a call whose caller number is gone. The second is not a
convenience: `caller_chunks.subject_ref` is the KEYED handle an erasure derives from the
number, and `execute_deletion_request` NULLs `from_e164`/`to_e164`. A call with no number
is therefore either already erased or was never dialled by anyone we can name, and a row
filed under no subject would be a row a future §12 request could not reach by subject at
all. Refusing to write it is cheaper than any recovery.

HARD RULE 6: no turn text, no summary, no phone number and no `subject_ref` reaches a log
line here. Ids and counts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.crm.performance import IST_ZONE
from apps.api.retrieval.call_projection import (
    SUBJECT_KIND_SUMMARY,
    SUBJECT_KIND_TURNS,
    SUBJECT_KINDS,
    CallChunk,
    Turn,
    label_turn,
    project_call,
    project_summary,
    subject_id_for,
)
from apps.api.retrieval.caller_projections import (
    CallerProjection,
    ChunkKey,
    ProjectedChunk,
    content_digest,
    register_projection,
)
from apps.api.retrieval.caller_search import CallerHit
from apps.api.retrieval.models import EMBED_SUPERSEDED

#: `retention.REDACTED_MARK`, spelled again rather than imported.
#:
#: `apps/workers/retention.py` is the module whose erasure arm CALLS this one, so importing
#: it back would be the cycle `compliance/caller_ref.py` already routes around for
#: `ANONYMIZED_PHONE` — same trade, same mitigation: the duplication is pinned against the
#: original by `tests/caller_chunk_erasure_test.py`, which fails the day either moves.
#:
#: It matters here in two places and both are the same property: discovery must not offer an
#: erased call, and `project_call` must yield nothing for an erased turn. Belt and braces
#: around a re-projection racing an erasure.
REDACTED_MARK: Final = "[erased]"

#: `retention.DERIVED_COPIES["transcript"]` gains these two entries — THE LINE TO ADD, and
#: it is spelled here so the scope that creates the copies is the scope that names them.
#:
#: They are two entries and not one because `DERIVED_COPIES` is read by humans as the
#: policy statement of what the transcript clock owns, and "the vectors of the turns" and
#: "the vector of the summary" are two derived copies of two different things, exactly as
#: `calls.summary` and `knowledge_gap_occurrences.question_redacted` are listed apart.
DERIVED_COPIES_ENTRIES: Final[tuple[str, ...]] = (
    "caller_chunks.tsv[call_turn]",
    "caller_chunks.tsv[call_summary]",
)

#: The caller's own number on a call. `from_e164` inbound, `to_e164` outbound — the OTHER
#: party in both cases, never our client's line. Getting this backwards would file every
#: projection of an outbound campaign under the tenant's own DID, which is one `subject_ref`
#: for every campaign call and an erasure that matches a whole campaign or nothing.
_CALLER_NUMBER: Final = "CASE WHEN c.direction = 'inbound' THEN c.from_e164 ELSE c.to_e164 END"

#: `retention._call_clock('c')`, spelled again rather than imported, and the duplication is
#: deliberate: `apps/workers/retention.py` imports this module's siblings, and reaching back
#: into the worker for a SQL fragment is the cycle `compliance/dnc.py` already routes
#: around. `tests/caller_chunk_erasure_test.py` pins the two against each other.
#:
#: WHY IT IS NOT SIMPLY `ended_at`: that column is nullable and VENDOR-SUPPLIED, so a call
#: the engine never dated has a NULL clock, matches no cutoff, and would keep its vector for
#: ever with nothing to see. The fallback assumes the LATEST moment the call plausibly
#: ended, which retains slightly too long rather than expiring too early.
_CLOCK: Final = (
    "COALESCE(c.ended_at, c.created_at + make_interval(secs => COALESCE(c.duration_s, 0)))"
)

#: Calls whose projection is missing or older than the call itself, oldest first.
#:
#: **SELF-HEALING RATHER THAN ENQUEUED**, for `kb_embeddings.py`'s reason: a lost job, a
#: provider outage, a call ingested before this feature existed and a call whose transcript
#: was corrected later all converge on the next tick with no reconciliation code of their
#: own. `content_sha256` is what stops that costing anything — an unchanged chunk does not
#: return to `pending`, so a nightly re-discovery over the whole corpus buys nothing.
#:
#: `NOT EXISTS (... k.updated_at >= c.updated_at)` and not `NOT EXISTS (... )`: a call whose
#: transcript was re-driven (the post-call pipeline is re-entrant by design, D-31) has to be
#: re-projected, and its projection's age is the only signal available that says so.
#:
#: A call with no summary owes no summary chunk, and `_settle_unchanged` stamps one whose words
#: have not moved since `calls.updated_at` did. Without both, such calls match for ever, and as
#: the oldest they fill the budget and no newer call is ever searchable.
#: An ERASED call is excluded twice over — its turns are the marker, so `project_call`
#: yields nothing, and its number is NULL, so this statement does not return it at all.
_DISCOVER_SQL: Final = f"""
SELECT c.id, c.agent_id, {_CALLER_NUMBER} AS caller_number, {_CLOCK} AS occurred_at,
       c.summary
FROM calls c
WHERE {_CALLER_NUMBER} IS NOT NULL AND c.forwarding_test_id IS NULL
  AND (CAST(:kind AS text) <> '{SUBJECT_KIND_SUMMARY}'
       OR btrim(COALESCE(c.summary, '')) NOT IN ('', :mark))
  AND EXISTS (
    SELECT 1 FROM transcript_turns t
    WHERE t.call_id = c.id AND t.text_redacted IS NOT NULL
      AND btrim(t.text_redacted) <> '' AND t.text_redacted <> :mark)
  AND NOT EXISTS (
    SELECT 1 FROM caller_chunks k
    WHERE k.call_id = c.id AND k.subject_kind = :kind
      AND k.updated_at >= c.updated_at)
ORDER BY {_CLOCK}
LIMIT :limit
"""

#: What is stored for these calls: a chunk whose digest is unchanged, or that was scrubbed, is
#: one the shared upsert would leave alone.
_STORED_SQL: Final = (
    "SELECT call_id, subject_id, idx, content_sha256, scrubbed_at IS NOT NULL "
    "FROM caller_chunks WHERE subject_kind = :kind AND call_id = ANY(:ids)"
)

#: The calls among these an erasure has not reached, held until the chunks are committed. An
#: erasure updates the call before it empties its chunks, so it either waits here and finds them,
#: or was first and the call is left out. Without it, words read just before an erasure would be
#: indexed just after it and nothing would ever take them away.
_HOLD_SQL: Final = (
    "SELECT c.id FROM calls c WHERE c.id = ANY(:ids) AND c.erased_subject_ref IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM tenant_erasure_requests e WHERE e.tenant_id = c.tenant_id) "
    "FOR SHARE OF c"
)

#: Chunks of a transcript that has since been replaced: their window starts at a line the call
#: no longer has a window for, so no projection names them and their text can never be read.
_DROP_REPLACED_SQL: Final = f"""
UPDATE caller_chunks
   SET embedding = NULL, embed_model = NULL, embed_dim = NULL, tsv = ''::tsvector,
       content_sha256 = '', embed_state = '{EMBED_SUPERSEDED}', updated_at = now()
 WHERE subject_kind = :kind AND call_id = :call AND NOT (subject_id = ANY(:current))
   AND scrubbed_at IS NULL AND embed_state <> '{EMBED_SUPERSEDED}'
"""

#: "Looked at, nothing owed." Writes no key and no text.
_SETTLE_SQL: Final = (
    "UPDATE caller_chunks SET updated_at = now() WHERE subject_kind = :kind AND call_id = ANY(:ids)"
)

_TURNS_SQL: Final = (
    "SELECT call_id, idx, speaker, text_redacted FROM transcript_turns "
    "WHERE call_id = ANY(:ids) ORDER BY call_id, idx"
)

_CALLS_SQL: Final = f"""
SELECT c.id, c.agent_id, {_CALLER_NUMBER} AS caller_number, {_CLOCK} AS occurred_at,
       c.summary
FROM calls c WHERE c.id = ANY(:ids)
"""

#: The calls behind a set of claimed chunks. `content_for` cannot invert a uuid5, so it asks
#: the store which call each claimed row belongs to and re-projects that call — which is
#: also the only way to be sure the text it hands the sweep is the text the row's
#: `content_sha256` was computed from, rather than a second derivation that could drift.
_CLAIMED_CALLS_SQL: Final = (
    "SELECT DISTINCT call_id FROM caller_chunks "
    "WHERE subject_kind = ANY(:kinds) AND subject_id = ANY(:sids) AND call_id IS NOT NULL"
)


async def _projected(
    session: AsyncSession, call_ids: Sequence[UUID]
) -> dict[UUID, list[tuple[CallChunk, UUID, UUID, str, datetime]]]:
    """Re-project these calls: chunk → (chunk, call_id, agent_id, number, clock)."""
    if not call_ids:
        return {}
    ids = list(call_ids)
    heads = {
        UUID(str(row[0])): (UUID(str(row[1])), str(row[2]), row[3], row[4])
        for row in (await session.execute(text(_CALLS_SQL), {"ids": ids})).all()
        if row[2] is not None
    }
    turns: dict[UUID, list[Turn]] = {call_id: [] for call_id in heads}
    for row in (await session.execute(text(_TURNS_SQL), {"ids": list(heads)})).all():
        turns[UUID(str(row[0]))].append(
            Turn(idx=int(row[1]), speaker=str(row[2]), text_redacted=row[3])
        )

    out: dict[UUID, list[tuple[CallChunk, UUID, UUID, str, datetime]]] = {}
    for call_id, (agent_id, number, occurred_at, summary) in heads.items():
        chunks = project_call(turns[call_id], summary=summary, mark=REDACTED_MARK)
        if chunks:
            out[call_id] = [(chunk, call_id, agent_id, number, occurred_at) for chunk in chunks]
    return out


async def _settle_unchanged(
    session: AsyncSession,
    kind: str,
    chunks: Mapping[UUID, Sequence[ProjectedChunk]],
) -> frozenset[UUID]:
    """The calls among these with nothing to write, stamped so they stop being candidates."""
    stored = {
        (UUID(str(row[1])), int(row[2])): (str(row[3]), bool(row[4]))
        for row in (
            await session.execute(text(_STORED_SQL), {"kind": kind, "ids": list(chunks)})
        ).all()
    }

    def settled(chunk: ProjectedChunk) -> bool:
        held = stored.get((chunk.subject_id, chunk.idx))
        return held is not None and (held[1] or held[0] == content_digest(chunk.text))

    done = frozenset(call_id for call_id, own in chunks.items() if own and all(map(settled, own)))
    if done:
        await session.execute(text(_SETTLE_SQL), {"kind": kind, "ids": list(done)})
    return done


async def _discover(session: AsyncSession, limit: int, kind: str) -> Sequence[ProjectedChunk]:
    """Every chunk of ONE kind this tenant owes the store, oldest call first, in budget.

    **PER KIND, and that is not a nicety.** `store_chunks` writes whatever a scope returns
    under THAT scope's `subject_kind`, so one discovery returning both kinds would file
    summaries under `call_turn` — a discriminator that lies, which is worse than a missing
    row because every reader downstream believes it.

    The budget is a CHUNK budget and calls are taken whole: half a call would be discovered
    again on the next tick as a call whose projection is older than it is, which is correct
    and pays the discovery twice. So the loop stops before the first call that would
    overrun rather than splitting one — unless nothing has been taken yet, in which case a
    single over-budget call is taken rather than never taken at all.
    """
    rows = (
        await session.execute(
            text(_DISCOVER_SQL), {"mark": REDACTED_MARK, "kind": kind, "limit": limit}
        )
    ).all()
    projected = await _projected(session, [UUID(str(row[0])) for row in rows])

    owed = {
        UUID(str(row[0])): [
            _as_projected(entry)
            for entry in projected.get(UUID(str(row[0])), ())
            if entry[0].subject_kind == kind
        ]
        for row in rows
    }
    settled = await _settle_unchanged(session, kind, owed)

    held = {
        UUID(str(row[0]))
        for row in (await session.execute(text(_HOLD_SQL), {"ids": list(owed)})).all()
    }

    out: list[ProjectedChunk] = []
    for call_id, chunks in owed.items():
        if not chunks or call_id in settled or call_id not in held:
            continue
        if out and len(out) + len(chunks) > limit:
            break
        await session.execute(
            text(_DROP_REPLACED_SQL),
            {"kind": kind, "call": call_id, "current": [c.subject_id for c in chunks]},
        )
        out.extend(chunks)
    return out


async def discover_turns(session: AsyncSession, limit: int) -> Sequence[ProjectedChunk]:
    """`caller_projections.Discover` for `call_turn`."""
    return await _discover(session, limit, SUBJECT_KIND_TURNS)


async def discover_summaries(session: AsyncSession, limit: int) -> Sequence[ProjectedChunk]:
    """`caller_projections.Discover` for `call_summary`."""
    return await _discover(session, limit, SUBJECT_KIND_SUMMARY)


def _as_projected(
    entry: tuple[CallChunk, UUID, UUID, str, datetime],
) -> ProjectedChunk:
    chunk, call_id, agent_id, number, occurred_at = entry
    return ProjectedChunk(
        subject_id=subject_id_for(call_id, chunk),
        idx=chunk.idx,
        text=chunk.text,
        agent_id=agent_id,
        phone_e164=number,
        occurred_at=occurred_at,
        call_id=call_id,
        first_turn_idx=chunk.first_turn_idx,
        last_turn_idx=chunk.last_turn_idx,
    )


async def content_for(session: AsyncSession, keys: Sequence[ChunkKey]) -> Mapping[ChunkKey, str]:
    """The text behind claimed chunks — RE-DERIVED from the turns, never stored.

    A uuid5 does not invert, so this asks the store which calls the claimed rows belong to
    and re-runs the SAME pure projection over their turns. That is stronger than a lookup
    would be: the text handed to the embedding provider is produced by the one function
    whose output `content_sha256` was computed from, so the two cannot drift.

    A key with no entry in the result is a chunk whose source has changed or been erased
    since it was claimed. It is OMITTED rather than filled with anything — the sweep must
    not buy a vector for text that no longer exists.
    """
    if not keys:
        return {}
    wanted = set(keys)
    call_ids = [
        UUID(str(row[0]))
        for row in (
            await session.execute(
                text(_CLAIMED_CALLS_SQL),
                {"kinds": list(SUBJECT_KINDS), "sids": [key[0] for key in keys]},
            )
        ).all()
    ]
    out: dict[ChunkKey, str] = {}
    for call_id, entries in (await _projected(session, call_ids)).items():
        for chunk, *_ in entries:
            key = (subject_id_for(call_id, chunk), chunk.idx)
            if key in wanted:
                out[key] = chunk.text
    return out


#: One line per hit, for a reader. `lead_id` is LEFT JOINed because most inbound callers
#: have no lead row and a hit that vanished for want of a name would be the truncation
#: `copilot/tools._listing` exists to make impossible.
_HEADS_SQL: Final = f"""
SELECT c.id, to_char({_CLOCK} AT TIME ZONE '{IST_ZONE}', 'DD Mon YYYY'), c.summary, l.name
FROM calls c LEFT JOIN leads l ON l.id = c.lead_id
WHERE c.id = ANY(:ids)
"""


async def describe_hits(
    session: AsyncSession, hits: Sequence[CallerHit], *, max_chars: int
) -> list[str]:
    """Search hits as lines a person (and a model) can read. NEVER `transcript_turns.text`.

    **THE HIT CARRIES NO TEXT AND THAT IS THE DESIGN** (`caller_search.CallerHit`): the
    store holds no content, so the words come back through THIS reader, over the same
    `text_redacted` column every other derived surface reads (hard rule 5). A search result
    therefore cannot become a side door onto the raw transcript, because the raw column is
    not named anywhere on this path.

    Ordered as the hits are — RRF order — and never re-sorted by date: the caller asked a
    question, and the best answer to it is the top line.
    """
    if not hits:
        return []
    call_ids = [hit.call_id for hit in hits if hit.call_id is not None]
    heads = {
        UUID(str(row[0])): (str(row[1]), row[2], row[3])
        for row in (await session.execute(text(_HEADS_SQL), {"ids": call_ids})).all()
    }
    turns: dict[UUID, dict[int, tuple[str, str]]] = {}
    for row in (await session.execute(text(_TURNS_SQL), {"ids": call_ids})).all():
        body = (row[3] or "").strip()
        if body and body != REDACTED_MARK:
            turns.setdefault(UUID(str(row[0])), {})[int(row[1])] = (str(row[2]), body)

    lines: list[str] = []
    for hit in hits:
        head = heads.get(hit.call_id) if hit.call_id is not None else None
        if head is None:
            # The call is gone (a `SET NULL` on `call_id`, or a tenant's transcript policy
            # deleted it). A hit with nothing to show is DROPPED rather than rendered as an
            # empty quote — the row is already emptied of keys, so this is the rare race
            # between a search and a sweep, not a state a reader needs told about.
            continue
        when, summary, lead_name = head
        who = f"{lead_name} on {when}" if lead_name else when
        passage = _passage(hit, turns.get(hit.call_id or UUID(int=0), {}), summary)
        if passage is None:
            continue
        # The whole id: `call_detail` and the call actions take nothing shorter.
        lines.append(f"- {who} [call_id {hit.call_id}]: {passage[:max_chars]}")
    return lines


def _passage(
    hit: CallerHit, turns: Mapping[int, tuple[str, str]], summary: str | None
) -> str | None:
    """What this hit actually matched, re-read from the source. None when it is gone."""
    if hit.subject_kind == SUBJECT_KIND_SUMMARY:
        # `project_summary` is the one reading of a summary, so the hit shows exactly the
        # redacted text that was indexed, never the raw column.
        chunk = project_summary(summary, idx=0, mark=REDACTED_MARK)
        return chunk.text if chunk is not None else None
    if hit.first_turn_idx is None or hit.last_turn_idx is None:
        return None
    said = [
        label_turn(speaker, body)
        for idx in range(hit.first_turn_idx, hit.last_turn_idx + 1)
        if (pair := turns.get(idx)) is not None
        for speaker, body in (pair,)
    ]
    return " / ".join(said) if said else None


#: Registered at import, once, for BOTH kinds a call contributes.
#:
#: Two registrations and not one, because `CallerProjection` is keyed by `subject_kind` and
#: the two kinds are separately searchable — a client asking "which callers asked about
#: weekend appointments" wants windows, and a client asking "which calls were about a
#: refund" wants summaries. They share every function below, so there is one implementation
#: and two entries rather than two implementations.
TURN_PROJECTION: Final = register_projection(
    CallerProjection(
        subject_kind=SUBJECT_KIND_TURNS, discover=discover_turns, content_for=content_for
    )
)
SUMMARY_PROJECTION: Final = register_projection(
    CallerProjection(
        subject_kind=SUBJECT_KIND_SUMMARY, discover=discover_summaries, content_for=content_for
    )
)


__all__ = [
    "DERIVED_COPIES_ENTRIES",
    "REDACTED_MARK",
    "SUMMARY_PROJECTION",
    "TURN_PROJECTION",
    "content_for",
    "describe_hits",
    "discover_summaries",
    "discover_turns",
]
