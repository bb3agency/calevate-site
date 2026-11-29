"""One provider that answers every tier, by delegating each to the adapter that owns it.

WHY THIS EXISTS RATHER THAN A CHOICE BETWEEN TWO ADAPTERS. `retrieval/routing.py` decides
per QUESTION which tier is earned: "what are your hours" is t0 (the fact is already compiled
into the agent's prompt, 0ms, no store touched) and "what do we tell people about refunds
and returns" is t3 (a cold lookup). Both arrive at the same `look_up` call, so a selector
that returned ONE adapter would have to return the wrong one for half the traffic.

The alternative — teaching `service.look_up` to pick an adapter per tier — was rejected
because it puts the dispatch outside the port, where a second caller (the in-call endpoint
TRD §6.2 may one day allow, or CRM search) would have to reimplement it. Here the dispatch
IS a `RetrievalProvider`, so every caller keeps the one contract and nothing above the port
learns that there are two stores.

WHY THE COMPILED-FACTS TIER IS STILL FIRST FOR THE QUESTIONS IT OWNS, now that a real store
exists. It is not a fallback and it is not slower-but-safer: T0 answers out of the block the
AGENT ACTUALLY SPEAKS FROM, so a dashboard answer and what a caller hears are the same
sentence. `kb_chunks` holds every approved chunk, including ones the T0 compiler left out of
the prompt — a strictly wider corpus, and therefore the WRONG corpus for "what does my agent
say about X". Retiring T0 into the store would have been the tidy-looking change and would
have made the copilot answer a different question from the one it is asked.

WHAT A CAPABILITY MEANS ON A COMPOSITE. `capabilities` is the UNION, because the port's
contract is "what can this provider do for a caller", and the answer is genuinely both. It
is computed from the members rather than typed out, so an adapter that loses a capability
cannot leave a promise behind here.
"""

from __future__ import annotations

from typing import Final

from calevate_shared.retrieval import (
    RetrievalCapabilities,
    RetrievalProvider,
    RetrievalRequest,
    RetrievalResult,
)
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.retrieval.capabilities import require_tier
from apps.api.retrieval.compiled_facts import CompiledFactsRetriever
from apps.api.retrieval.pgvector import PgVectorRetriever


def _union(*members: RetrievalCapabilities) -> RetrievalCapabilities:
    """The OR of every boolean and the MIN of `max_k`.

    `max_k` is a MINIMUM and not a maximum, deliberately: it is a ceiling the composite must
    honour whichever member ends up serving, so promising the larger of two would be
    promising a `k` one member would have to clamp — the silent truncation the port forbids.
    """
    return RetrievalCapabilities(
        compiled_facts=any(m.compiled_facts for m in members),
        semantic_search=any(m.semantic_search for m in members),
        hybrid_search=any(m.hybrid_search for m in members),
        reranking=any(m.reranking for m in members),
        # AND, not OR, and this is the one field where the difference is a security
        # property: the composite isolates tenants only if EVERY member does. A union that
        # ORed this would let one adapter's guarantee vouch for another's.
        per_tenant_namespace=all(m.per_tenant_namespace for m in members),
        deletion_proof=all(m.deletion_proof for m in members),
        max_k=min(m.max_k for m in members),
    )


#: The share of a question's content words T0's best line must carry for T0 to answer
#: alone (`compiled_facts.score_line`, in [0, 1]). Below it — "how much is the mutton
#: biryani family pack" matching only a line that says "biryani" — the store is asked too.
WEAK_T0_SCORE: Final = 0.5


def _weak(compiled: RetrievalResult) -> bool:
    """T0 found nothing, or nothing that carries half of what was asked."""
    best = max((p.score or 0.0 for p in compiled.passages), default=0.0)
    return best < WEAK_T0_SCORE


def lead_with_compiled(
    compiled: RetrievalResult, searched: RetrievalResult, *, k: int
) -> RetrievalResult:
    """The store's answer with the compiled block's strong lines in front (D-1075).

    The mirror of `KnowledgeRetriever._fill_from_store`. The router sends a question to the
    store when no keyword row matches, which is every Telugu question and every phrasing the
    table lacks ("when can people come in"), and `kb_chunks` holds approved knowledge
    sources, not the business profile the compiled block is built from. So a store answer
    alone could say "nothing on file" about hours or staff the agent speaks every day. With
    both directions filled, a routing miss costs a store query and never an answer, which is
    the post-retrieval check the evidence favours over a smarter pre-retrieval router
    (docs/evidence/ai-accuracy-2026-11-29/pip-copilot.md §Router).

    A compiled line leads only when it carries at least `WEAK_T0_SCORE` of the question's
    words, and takes at most half the page while the store has passages to show."""
    seen = {passage.text for passage in searched.passages}
    strong = [
        passage
        for passage in compiled.passages
        if (passage.score or 0.0) >= WEAK_T0_SCORE and passage.text not in seen
    ]
    if not strong:
        return searched
    compiled_slots = max(k - len(searched.passages), (k + 1) // 2)
    fused = (*strong[:compiled_slots], *searched.passages)[:k]
    return searched.model_copy(update={"passages": fused})


class KnowledgeRetriever:
    """T0 from the compiled block, T3 from `kb_chunks`. One `RetrievalProvider`.

    `name` is the composite's own, not a member's: it labels a metric and a log field, and
    reporting "compiled-facts" for a query that ran in Postgres would make the one
    observability field that says WHERE an answer came from a lie.
    """

    name = "knowledge"

    def __init__(self, session: AsyncSession, *, t3: RetrievalProvider | None = None) -> None:
        """`t3` NAMES THE COLD-LOOKUP STORE, and defaults to the one in our own Postgres.

        A parameter rather than a second composite class, because what changes between
        `pgvector` and `supermemory` (TRD §6.3) is exactly one member
        and nothing else: T0 still answers out of the block the agent speaks from, the
        dispatch is still per-tier, the union is still computed from the members. A second
        class would have duplicated all three to vary none of them.

        The DEFAULT is what keeps `retrieval_provider = pgvector` byte-identical in
        behaviour: a caller that names no store gets the store this composite has always
        had, so adding a provider leaves the current one working and selected.
        """
        self._t0: RetrievalProvider = CompiledFactsRetriever(session)
        self._t3: RetrievalProvider = t3 if t3 is not None else PgVectorRetriever(session)
        self.capabilities = _union(self._t0.capabilities, self._t3.capabilities)

    def _member(self, request: RetrievalRequest) -> RetrievalProvider:
        """Which adapter owns this request's tier.

        t3 is the store. Everything else is T0: t0 by definition; t1/t2 are CACHE tiers no
        adapter serves (`RetrievalTier`) and the cache sits in front of whatever answers; t4
        is "refuse and escalate", a prompt instruction with no store behind it, so the
        cheapest member is the honest one to ask.
        """
        return self._t3 if request.tier == "t3" else self._t0

    async def retrieve(self, request: RetrievalRequest) -> RetrievalResult:
        """Delegate, and REPORT THE COMPOSITE'S OWN NAME on the way out.

        The refusal is raised HERE, against the composite's union capabilities, before the
        member is asked. Letting the member refuse would name ITS gap — "compiled-facts
        cannot do semantic_search" — for a provider that demonstrably can, which is a
        refusal an operator would chase into the wrong module.
        """
        missing = self.capabilities.serves(request.tier)
        if missing is not None and not request.allow_degrade:
            require_tier(request.tier, provider=self)
        result = await self._member(request).retrieve(request)
        if request.tier == "t0" and _weak(result):
            return await self._fill_from_store(request, result)
        # `unmet_capability` is re-derived from the UNION rather than passed through: a
        # member that degraded because IT could not serve the tier has not degraded the
        # composite if the other member could have. Here the dispatch already sent the
        # request to the member that owns the tier, so the union's answer is the true one.
        return result.model_copy(update={"provider": self.name, "unmet_capability": missing})

    async def _fill_from_store(
        self, request: RetrievalRequest, compiled: RetrievalResult
    ) -> RetrievalResult:
        """T0's lines first, then the store's best passages, when T0's answer is weak.

        T0 holds only what fits `agents/t0.KNOWLEDGE_CHAR_BUDGET` and skips a source whole
        when it does not fit, so a price list or a timetable longer than the budget is
        absent from it even though it is approved and live. Routing a price or hours
        question to T0 alone therefore answered "nothing on file" for a fact the client
        gave us. T0 still leads — it is what the agent speaks from — and a t0 question T0
        answers well (`WEAK_T0_SCORE`) never touches the store and stays served as t0.

        `served_tier` becomes t3 when a store passage is used, so a caller that treats
        searched passages differently (`copilot/tools._search_knowledge`'s undelivered
        filter) still sees them as searched, and `unmet_capability` is the store's gap for
        the same reason. The cache key needs no change: `knowledge_epoch` already joins
        both members' stamps.
        """
        searched = await self._t3.retrieve(request.model_copy(update={"tier": "t3"}))
        seen = {p.text for p in compiled.passages}
        extra = [p for p in searched.passages if p.text not in seen]
        if not extra:
            return compiled.model_copy(
                update={
                    "provider": self.name,
                    "unmet_capability": self.capabilities.serves(request.tier),
                }
            )
        # A weak T0 page can still be full; the store keeps at least half of it.
        store_slots = max(request.k - len(compiled.passages), (request.k + 1) // 2)
        kept = compiled.passages[: request.k - min(len(extra), store_slots)]
        fused = (*kept, *extra)[: request.k]
        return compiled.model_copy(
            update={
                "passages": fused,
                "served_tier": "t3",
                "provider": self.name,
                "unmet_capability": self.capabilities.serves("t3"),
            }
        )

    async def knowledge_epoch(self, request: RetrievalRequest) -> str:
        """BOTH members' stamps, joined.

        Both, not the serving member's, because the cache key must change when EITHER
        corpus changes: the tier a question earns is decided by `routing.classify` from the
        question's own words, so the same cache namespace holds answers from both members
        and a stamp that tracked only one would keep serving the other's stale rows.
        """
        t0 = await self._t0.knowledge_epoch(request)
        return f"{t0}|{await self._t3.knowledge_epoch(request)}"


__all__ = ["KnowledgeRetriever", "lead_with_compiled"]
