"""T3 — hybrid retrieval over `kb_chunks` in the Postgres we already run (D-502).

WHAT THIS SERVES. The dashboard copilot, CRM semantic search, and the search an agent makes on a
call. The call buys the question's vector itself and runs a second search on the words alone,
because a caller hears the wait (`worker/in_call_knowledge.py`). Nothing here is imported by
voice-runtime, and `tests/kb_tiers_test.py` pins its routes so none appears there by accident.

--------------------------------------------------------------------------------
THE QUERY: ONE STATEMENT, TWO ARMS, RECIPROCAL RANK FUSION
--------------------------------------------------------------------------------
A dense arm (`embedding <=> $q`, cosine) and a sparse arm (`ts_rank_cd`), each to
`_ARM_DEPTH`, fused by RRF at `k = 60` and cut to the caller's `k`. One statement and one
round trip, which is the shape the bake-off measured (§2.1) — so the numbers in that
document describe THIS query rather than a relative of it.

**RRF RATHER THAN A WEIGHTED SCORE BLEND, and the reason is that the two arms are not
commensurable.** Cosine distance and `ts_rank_cd` are different quantities on different
scales with different distributions; any weighted sum of them has two magic constants that
have never been tuned on this corpus and would silently favour one arm as the corpus grows.
RRF reads only the RANK each arm assigned, so it needs no normalisation and no tuning.
`k = 60` is Cormack/Clarke/Buettcher (SIGIR 2009) and every mainstream default, and it is
the constant the bake-off's own harness used.

**THE SPARSE ARM IS WHY THIS IS HYBRID AND NOT "SEMANTIC SEARCH".** Dense-only retrieval
misses exact tokens — a price, a phone extension, a drug name, a scheme called
"Aarogyasri" — because an embedding of a rare proper noun is not close to an embedding of a
question about it. The sparse arm carries the chunk's ENGLISH GLOSS as well as its original
text (D-489), which is the whole reason a Tenglish question can reach a Telugu-script chunk
at all.

**AN UNEMBEDDED CHUNK STILL ANSWERS.** `embedding IS NULL` until the sweep reaches it, so
the dense arm simply has fewer rows to rank and the sparse arm answers alone. That is a
weaker result and never a wrong one, and it is what lets publishing be independent of a
provider being up.

--------------------------------------------------------------------------------
HOW RLS AND THE INDEX INTERACT — THE FINDING THAT MADE pgvector VIABLE
--------------------------------------------------------------------------------
Every query here runs inside the CALLER's tenant session, so `kb_chunks`' FORCEd
`tenant_isolation` policy is applied by the planner as an extra qualification. RLS therefore
makes every vector query a FILTERED vector query, which is normally pgvector's weak spot:
before 0.8.0 an HNSW scan walks the graph and the filter is applied to whatever the walk
produced, so a scoped query can silently return fewer rows than asked for.

**It does not happen at our sizes, and that was MEASURED rather than reasoned**
(`kb-retrieval-bakeoff.md` §2.3(b), 500 trials at each of three corpus sizes, zero short
results). The `(tenant_id, agent_id, is_active)` btree is selective enough — one agent held
~1% of a 50-tenant table — that Postgres prefers it and then sorts EXACTLY, never entering
the HNSW graph. The tenancy filter hard rule 1 requires and the recall hazard turn out to be
the same mechanism pointed in opposite directions. Since D-689 the scope is the TENANT, the
index's `tenant_id` prefix, and a tenant's share of the table is larger than one agent's by
its agent count — not separately measured, so the condition below is the one to watch.

⚠ **THE CONDITION, because it is a property of a RATIO and not of pgvector.** It holds while
one tenant's corpus is small relative to the table. Index the resolved-call transcripts TRD
§6 contemplates, or give one tenant a very large knowledge base, and the planner switches to
HNSW and the hazard is live again. Re-run `scripts/spike/kb_pgvector_latency.py` — it
reports the chosen plan and the row yield precisely so this is checkable — or upgrade past
pgvector 0.8.0, which removes it by construction.

**AND `hnsw.iterative_scan` IS NOT THE ANSWER TODAY, FOR A REASON WORSE THAN "TOO OLD".**
That GUC arrived in 0.8.0; this server has 0.6.0 (MEASURED-HERE 1 Sep 2026,
`pg_available_extensions`). On 0.6.0 `SET hnsw.iterative_scan = 'relaxed_order'` **succeeds
and does nothing** — it is an unvalidated GUC placeholder, exactly as `SET
hnsw.total_nonsense = 'banana'` is (both measured here the same day). So writing it would
put a safety control in the code that reads as applied, appears in review as protection,
and protects nothing. It is deliberately absent, and this paragraph is what a reader who
comes to add it should find first.

`hnsw.ef_search` IS set, and always with `SET LOCAL` inside the caller's transaction.
Session-level would be a defect rather than a style choice: these connections come out of a
pool, so a session-level `SET` outlives the request that made it and silently re-tunes every
later query on that connection, including ones belonging to another tenant.

--------------------------------------------------------------------------------
HARD RULES
--------------------------------------------------------------------------------
Rule 1: the statement runs under the caller's RLS session AND re-states `tenant_id` as a
predicate — belt over braces, defending the one mistake RLS cannot see, a caller passing
tenant A's id on tenant B's session. Rule 6: no question, no passage and no chunk text ever
reaches a log line; ids, counts and our own vocabulary only. Rule 7: the question's
embedding is metered before it can be forgotten, and is not bought at all unless its price
is billable.
"""

from __future__ import annotations

import time
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.retrieval import (
    Passage,
    Provenance,
    RetrievalCapabilities,
    RetrievalRequest,
    RetrievalResult,
)

from apps.api.core.logging import get_logger
from apps.api.kb.models import EMBED_READY
from apps.api.retrieval.capabilities import require_tier
from apps.api.retrieval.embedding import (
    ASSIST_FEATURE_KB_SEARCH,
    EMBEDDING_DIMS,
    EMBEDDING_MODEL,
    QuestionVector,
    embed_question,
    vector_literal,
)
from apps.api.retrieval.query_terms import content, expanded, native

log = get_logger(__name__)

#: OUR name for this implementation. A metric label and a log field, never shown to a client
#: (hard rule 2's reasoning applied to the store).
PROVIDER_NAME: Final = "pgvector"

#: How deep each arm ranks before fusion. Twenty is the bake-off harness's depth, so the
#: measured latency describes this query; it is also comfortably more than any `k` the port
#: admits (`RetrievalRequest.k` is capped at 20), which is what gives RRF something to fuse
#: rather than two lists that are already the answer.
_ARM_DEPTH: Final = 20

#: RRF's smoothing constant. Cormack, Clarke and Buettcher, SIGIR 2009 — the value every
#: mainstream implementation uses, and the one the bake-off measured with. It damps the
#: difference between rank 1 and rank 2 so a single arm cannot dominate the fusion.
_RRF_K: Final = 60

#: `hnsw.ef_search` for a query that DOES enter the graph. 100 rather than pgvector's
#: default 40 because the port's `k` can be 20 and a candidate list of 40 leaves almost no
#: headroom for the filter — and at our corpus sizes the graph is usually not entered at
#: all, so the extra work is bounded by how rarely it is paid.
#:
#: ⚠ ALWAYS `SET LOCAL`. See the module docstring: a pooled connection makes a session-level
#: set a cross-request side effect.
_EF_SEARCH: Final = 100

#: The text-search configuration. It MUST equal migration `dc1aaeeeff02.TS_CONFIG`: a
#: `tsvector` stored under one configuration and a `tsquery` built under another do not
#: match, and the symptom is an empty sparse arm rather than an error. Spelled here as a
#: constant so the two are greppable together.
TS_CONFIG: Final = "english"

#: THE ONE STATEMENT. Read it as: scope, then two arms over the scope, then fusion.
#:
#: `scope` is a CTE rather than a repeated predicate so the tenancy filter is written ONCE
#: and both arms provably see the same rows — the alternative is two WHERE clauses that can
#: drift, on the predicate that is hard rule 1.
#:
#: The dense arm is skipped entirely when no question vector was bought (`:qvec IS NULL`),
#: which is what makes the sparse-only degradation a data path rather than a second query.
#:
#: The scope is the TENANT and nothing narrower: knowledge is the client's and every agent
#: answers from all of it (D-689), so `RetrievalRequest.agent_id` does not narrow this tier.
#:
#: The dense arm reads only vectors made by the model that made the question vector, at its
#: width (`embed_model = :model AND embed_dim = :dim`): while the sweep re-embeds after a
#: model change, an old model's vector beside a new one gives a cosine distance with no
#: meaning. Those chunks answer from the sparse arm until their new vector lands.
_SEARCH_SQL: Final = f"""
WITH scope AS (
  SELECT c.id, c.document_id, c.source_id, c.embedding, c.embed_model, c.embed_dim, c.tsv
  FROM kb_chunks c
  WHERE c.tenant_id = :tid
    AND c.is_active
),
dense AS (
  SELECT id, row_number() OVER (ORDER BY embedding <=> CAST(:qvec AS vector)) AS rnk,
         embedding <=> CAST(:qvec AS vector) AS distance
  FROM scope
  WHERE CAST(:qvec AS vector) IS NOT NULL AND embedding IS NOT NULL
    AND embed_model = :model AND embed_dim = :dim
  ORDER BY embedding <=> CAST(:qvec AS vector)
  LIMIT {_ARM_DEPTH}
),
sparse AS (
  SELECT id, row_number() OVER (
           ORDER BY coalesce(ts_rank_cd(tsv, q), 0) DESC, ts_rank_cd(tsv, qx) DESC, id
         ) AS rnk
  -- ANY of the question's lexemes matches (`&` turned into `|`, as `kb/store.py` does) and
  -- `ts_rank_cd` orders by how many and how close: AND found nothing for a natural
  -- question carrying one word the chunk does not.
  --
  -- `qx` is the question widened by the English its Indian-language words stand for
  -- (`query_terms`). It decides what MAY match; the question's own words (`q`) rank first
  -- and the widening only orders what they tie on, so "zip entha" finds the zip passage
  -- before every chunk that merely mentions a price.
  FROM scope,
       CAST(NULLIF(replace(CAST(plainto_tsquery('{TS_CONFIG}', :question) AS text), '&', '|'),
                   '') AS tsquery) q,
       CAST(NULLIF(replace(CAST(plainto_tsquery('{TS_CONFIG}', :expanded) AS text), '&', '|'),
                   '') AS tsquery) qx
  WHERE tsv @@ qx
  ORDER BY coalesce(ts_rank_cd(tsv, q), 0) DESC, ts_rank_cd(tsv, qx) DESC, id
  LIMIT {_ARM_DEPTH}
),
fused AS (
  SELECT id, sum(1.0 / ({_RRF_K} + rnk)) AS score
  FROM (SELECT id, rnk FROM dense UNION ALL SELECT id, rnk FROM sparse) arms
  GROUP BY id
)
SELECT d.content, s.name, c.source_id, f.score, (SELECT min(distance) FROM dense)
FROM fused f
JOIN scope c ON c.id = f.id
JOIN kb_documents d ON d.id = c.document_id
JOIN kb_sources s ON s.id = c.source_id
ORDER BY f.score DESC, d.id
LIMIT :k
"""

#: The invalidation stamp. `count(*)` of live chunks plus the highest live source version in
#: scope, plus how many of them are embedded — the third term because a chunk gaining its
#: vector CHANGES what the same question returns while neither of the first two moves, and a
#: cache that could not see that would keep serving the sparse-only answer for its whole TTL
#: after the sweep landed.
#:
#: **THE FOURTH TERM IS THE SAME ARGUMENT ONE COLUMN OVER, AND IT GENERALISES THE THIRD.** A
#: chunk gaining its English GLOSS re-keys its `tsv` (`kb.service.refresh_projection_keys`)
#: and so changes what a cross-script question returns, while the count, the version and the
#: embedded tally all stand still — the exact defect the third term was added for, on the
#: arm that fires when the dense one cannot. `max(updated_at)` rather than a fourth
#: FILTERed count because it is a property of the TABLE rather than of one feature: every
#: writer of this projection stamps it, so the next column somebody derives here cannot
#: reintroduce this bug. No join, so the measured cost of the epoch read does not move.
_EPOCH_SQL: Final = f"""
SELECT count(*), coalesce(max(c.version), 0),
       count(*) FILTER (WHERE c.embed_state = '{EMBED_READY}'),
       coalesce(extract(epoch FROM max(c.updated_at)) * 1000000, 0)
FROM kb_chunks c
WHERE c.tenant_id = :tid AND c.is_active
"""


class PgVectorRetriever:
    """The T3 adapter. Constructed with the caller's tenant-scoped session.

    Holding the session rather than taking one per call is the port's shape and the reason
    it survives a managed vendor: that adapter is constructed with a client instead, and
    neither leaks into `RetrievalRequest`. It also means the RLS context is the CALLER's —
    this class never opens a session of its own and so can never widen the tenancy of the
    code that used it.
    """

    name = PROVIDER_NAME

    #: What this adapter can do, declared rather than discovered (the port's rule).
    #:
    #: `hybrid_search` is TRUE and it is earned: a dense arm and a sparse arm are fused, in
    #: this port's own vocabulary. `compiled_facts` is FALSE — T0 is a different corpus and
    #: `KnowledgeRetriever` is what puts the two together. `reranking` is FALSE: no
    #: cross-encoder exists here and declaring one we do not have is the exact thing
    #: `RetrievalCapabilities` was introduced to forbid.
    #:
    #: `per_tenant_namespace` is TRUE for the strongest available reason — a FORCEd RLS
    #: policy, so a query that forgets the tenant returns zero rows rather than a
    #: neighbour's. `deletion_proof` is TRUE because there is no second copy to prove
    #: anything about: `kb_chunks` CASCADEs from `kb_documents`, which retention genuinely
    #: DELETEs (`workers/retention._KB_EXPIRE_SQL`).
    capabilities = RetrievalCapabilities(
        compiled_facts=False,
        semantic_search=True,
        hybrid_search=True,
        reranking=False,
        per_tenant_namespace=True,
        deletion_proof=True,
        # Equal to the request model's own ceiling by intent: a `k` this adapter would have
        # to clamp is a `k` the port should have refused, and clamping silently is the
        # no-op the port forbids.
        max_k=20,
    )

    def __init__(
        self,
        session: AsyncSession,
        *,
        words_only: bool = False,
        asked: QuestionVector | None = None,
        also: str = "",
    ) -> None:
        """What the in-call search does differently (`worker/in_call_knowledge`):

        * `words_only` asks no model for the question's meaning and ranks on its words alone:
          weaker, free, and answered in the time of one indexed read;
        * `asked` is the question's vector, bought already;
        * `also` is the caller's own words for what the question asks in English. They and the
          Indian-language words for the question's English ones (`query_terms.native`) find a
          passage written in the caller's language before it has its English line."""
        self._session = session
        self._words_only = words_only
        self._asked = asked
        self._also = also
        self._meaning_lost = False
        #: How far the nearest passage was from the question, 0 for the same; None when meaning
        #: was not searched. Logged, to choose a cut-off from real questions.
        self.best_distance: float | None = None

    async def _question_vector(self, request: RetrievalRequest) -> list[float] | None:
        """The question as a vector, metered under this surface's own feature name.

        `retrieval/embedding.embed_question` is the one implementation for every search
        surface, and this method is now the thin place where THIS surface names itself. The
        price gate, the leg, the metering and the width check moved there when a second and
        third surface needed the identical four steps — three copies would have been three
        places to get hard rule 7 right. What is unchanged is the contract this adapter
        depends on: None on every failure, so the dense arm is skipped and the sparse arm
        still answers the client's own approved words.
        """
        found = self._asked or await embed_question(
            self._session,
            tenant_id=request.tenant_id,
            question=request.question,
            feature=ASSIST_FEATURE_KB_SEARCH,
        )
        self._meaning_lost = found.failed
        return found.vector

    async def retrieve(self, request: RetrievalRequest) -> RetrievalResult:
        """Hybrid RRF over this tenant's published chunks.

        A tier this adapter cannot serve refuses BY NAME first, before a row is read —
        unless the caller opted into degrading, in which case the result says which
        capability was missing and the caller must surface it.
        """
        started = time.perf_counter()
        missing = self.capabilities.serves(request.tier)
        if missing is not None and not request.allow_degrade:
            require_tier(request.tier, provider=self)

        vector = None if self._words_only else await self._question_vector(request)
        widened = expanded(f"{request.question} {self._also}")
        if self._words_only or self._asked is not None:
            widened = " ".join([widened, *native(request.question)])
        # `SET LOCAL`, inside the caller's transaction, for the pooled-connection reason in
        # the module docstring. It reverts at COMMIT or ROLLBACK whichever way this goes.
        await self._session.execute(text(f"SET LOCAL hnsw.ef_search = {_EF_SEARCH}"))
        rows = (
            await self._session.execute(
                text(_SEARCH_SQL),
                {
                    "tid": request.tenant_id,
                    # The dense arm embeds the question as asked. The sparse arm ranks on its
                    # content words and may also match the English its Indian-language words
                    # stand for (`query_terms`).
                    "question": content(f"{request.question} {self._also}"),
                    "expanded": widened,
                    # The bracketed text form the `vector` type accepts —
                    # `embedding.vector_literal`, spelled once for every adapter that
                    # passes a question vector into a `text()` statement.
                    "qvec": vector_literal(vector),
                    "model": EMBEDDING_MODEL,
                    "dim": EMBEDDING_DIMS,
                    "k": request.k,
                },
            )
        ).all()

        passages = tuple(
            Passage(
                text=str(row[0])[:4000],
                provenance=Provenance(
                    # The SOURCE's own name — what the client called this thing when they
                    # uploaded it, which is what makes a citation checkable by them. Bounded
                    # to the `Provenance.label` ceiling rather than assumed to fit.
                    label=str(row[1])[:200],
                    tier="t3",
                    # No agent: the passage is the TENANT's published knowledge, which every
                    # agent answers from (D-689).
                    source_id=UUID(str(row[2])),
                ),
                # The FUSED score. Comparable only within one result — the port says so, and
                # an RRF score is a sum of reciprocal ranks, not a similarity.
                score=float(row[3]),
            )
            for row in rows
        )
        self.best_distance = float(rows[0][4]) if rows and rows[0][4] is not None else None
        return RetrievalResult(
            passages=passages,
            partial=self._meaning_lost,
            requested_tier=request.tier,
            served_tier="t3",
            unmet_capability=missing,
            provider=self.name,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def knowledge_epoch(self, request: RetrievalRequest) -> str:
        """`<live chunks>:<max version>:<embedded>:<last write>` for this tenant and scope.

        A STAMP DERIVED FROM THE DATA, not an event, for the port's stated reason: a cache
        invalidated by a publish HOOK is correct only while every writer remembers to call
        it, and the failure is silent and lands as a stale answer. All four terms are
        needed — a republish moves the version, an archive or a new source moves the count,
        the sweep landing a vector moves neither while changing every answer, and a late
        English gloss re-keying `tsv` moves none of the first three while changing what
        every cross-script question returns.

        The last term is the projection's own `max(updated_at)`, in microseconds so the
        stamp stays a string of integers. THE COST, STATED: it is a clock, not content, so
        FLOWS §7's rollback — which flips `is_active` back and stamps the rows — lands on a
        NEW key rather than re-exposing the entries computed from the identical corpus, the
        property `compiled_facts.knowledge_epoch` argues for its own stamp. That buys a
        miss and a recompute, never a wrong answer, and the three content terms stay in
        front of it so the common cases still key on content.
        """
        row = (await self._session.execute(text(_EPOCH_SQL), {"tid": request.tenant_id})).first()
        if row is None:  # pragma: no cover - an aggregate always returns one row
            return "0:0:0:0"
        return f"{int(row[0])}:{int(row[1])}:{int(row[2])}:{int(row[3])}"


__all__ = ["PROVIDER_NAME", "TS_CONFIG", "PgVectorRetriever"]
