"""The one entry point: route the question, try the cache, ask the provider, measure.

Every caller of retrieval — the dashboard copilot today, an in-call tool endpoint the day
TRD §6.2's round-trip measurement allows one — comes through `look_up`. One function, so
the routing decision, the cache and the measurement cannot be half-applied by a second
caller that reimplemented two of the three.

ORDER, AND WHY IT IS THIS ORDER:

1. **Route first** (`routing.classify`), because the tier is part of the cache key: the
   same question at t0 and at t3 has two different right answers.
2. **Epoch, then cache** (`compiled_facts.knowledge_epoch`, `cache.get`). The epoch read is
   what makes a hit safe rather than fast — see `cache.py`'s invalidation argument. It
   costs one small indexed read on the hit path and that cost is measured, not asserted.
3. **Provider, then store.** A miss pays the store; a degraded answer is stored WITH its
   `unmet_capability` so a later hit still discloses it.

WHAT THIS FUNCTION DOES NOT DO: it does not open a session (the caller's RLS context is the
tenancy control and this module must never widen it), it does not write the knowledge-gap
log (`apps/api/kb/models.py::KbRetrievalLog` — that table has no producer and cannot have
one yet; inventing rows for a T0 lookup would be exactly the invented `tier`/`top_score`
its dated GAP note refuses), and it does not call a model.

The log is named by its MODEL CLASS and not by its table, deliberately:
`tests/kb_tiers_test.py::test_the_knowledge_gap_report_has_no_producer_and_cannot_yet`
greps `apps/` for the raw table name to prove nothing produces it, and a docstring saying
"we do not write this" would otherwise trip the very guard it agrees with.
"""

from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.retrieval import (
    RetrievalProvider,
    RetrievalRequest,
    RetrievalResult,
    RetrievalTier,
)

from apps.api.core.alerting import record_retrieval_ms
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.retrieval import cache
from apps.api.retrieval.compiled_facts import CompiledFactsRetriever
from apps.api.retrieval.embedding import embedding_leg, embedding_price_is_billable
from apps.api.retrieval.pgvector import PROVIDER_NAME as PGVECTOR_PROVIDER
from apps.api.retrieval.pgvector import PgVectorRetriever
from apps.api.retrieval.routing import RouteDecision, classify
from apps.api.retrieval.shadow import (
    SHADOW_OFF,
    ShadowReadRetriever,
    UnavailableArm,
    shadowed_tenants,
)
from apps.api.retrieval.supermemory import PROVIDER_NAME as SUPERMEMORY_PROVIDER
from apps.api.retrieval.supermemory import supermemory_t3
from apps.api.retrieval.tiered import KnowledgeRetriever, lead_with_compiled

log = get_logger(__name__)


def get_retriever(session: AsyncSession) -> RetrievalProvider:
    """THE selector. Every caller asks this; nothing constructs an adapter directly.

    THE BRANCH THE PORT WAS BUILT FOR (D-502). `Settings.retrieval_provider` names it:
    `compiled-facts` is T0 alone (what shipped before the bake-off ran) and `pgvector` adds
    the T3 store in the Postgres we already run. Adding a managed vendor later is a third
    branch here and a new module beside `pgvector.py` — no caller changes, because every
    caller holds a `RetrievalProvider` and nothing above this line knows a store exists.

    **`pgvector` WITHOUT AN EMBEDDING LEG RUNS KEYWORD-ONLY.** With no embedding deployment
    (or no attested embedding price) there is no question vector and nothing fills the
    `embedding` column, so the dense arm is empty; the sparse arm (`tsv`, written at publish
    over each chunk and its English gloss) still ranks every approved chunk. That is
    strictly more than T0 alone, so the store is served and the missing leg is a WARNING.

    **THE THIRD BRANCH IS THE ONE THE PORT WAS BUILT FOR** (TRD §6.3,
    14 Sep 2026). `supermemory` swaps the T3 MEMBER of the composite and nothing else: T0
    still answers out of the compiled block, and the store it replaces becomes the thing it
    falls back TO, per request, so an unreachable box 3 costs a log line rather than a
    client's question.

    IT IS ASKED FIRST, AND BEFORE THE EMBEDDING PRECONDITIONS, because those are facts about
    OUR Postgres dense arm and box 3 embeds its own questions (TRD §6.3). A deployment with a
    working box 3 and no Azure embedding deployment is a real and correct configuration; a
    check ordered the other way would have degraded it to T0 over a credential its live
    store does not use. A misconfigured box 3 falls through to the Postgres rules below with
    the missing precondition already named by `supermemory.supermemory_t3`.

    **`_with_shadow` WRAPS WHICHEVER STORE WAS CHOSEN AND CHANGES NOTHING ABOUT IT**
    (TRD §6.3). It is how step 15's retirement gets a number instead of a preference: the other
    store is asked the same question in the dark and the difference is logged, while the
    result a client sees is the primary arm's own object. It is off by default, it is off
    for every tenant nobody enrolled, and it is never the reason a question goes unanswered.
    """
    provider = get_settings().retrieval_provider
    if provider == SUPERMEMORY_PROVIDER:
        # The fallback is the store box 3 replaces, constructed whatever this deployment's
        # embedding state is: `PgVectorRetriever` degrades to its own sparse arm when no
        # question vector can be bought, which is strictly more than T0 and is a decision
        # that adapter already took and tested.
        t3 = supermemory_t3(session, fallback=PgVectorRetriever(session))
        if t3 is not None:
            return KnowledgeRetriever(session, t3=_with_shadow(session, t3))
    elif provider != PGVECTOR_PROVIDER:
        return CompiledFactsRetriever(session)
    if embedding_leg() is None or not embedding_price_is_billable():
        # Keyword-only rather than T0-only: the sparse arm needs no embedding (the `tsv` is
        # written at publish), and `PgVectorRetriever` already skips the dense arm when no
        # question vector can be bought. Falling back to T0 would hide every approved chunk
        # outside the compiled facts from Pip on a deployment that cannot embed.
        log.warning(
            "retrieval_pgvector_keyword_only",
            # Which precondition failed, and never the credential itself.
            extra={
                "leg": embedding_leg() is not None,
                "priced": embedding_price_is_billable(),
            },
        )
    return KnowledgeRetriever(session, t3=_with_shadow(session, PgVectorRetriever(session)))


def _shadow_arm(session: AsyncSession, arm: str) -> RetrievalProvider | None:
    """The store to ask SECOND, built to fail loudly rather than to answer.

    THE ONE DIFFERENCE FROM THE SERVING CONSTRUCTORS, and it is the whole point: box 3's
    adapter is given `UnavailableArm` as its fallback instead of the Postgres retriever. On
    the serving path that fallback is right (TRD §6.3 — a client's question still gets answered);
    here it would make every request box 3 failed to handle read as "box 3 agrees with
    pgvector perfectly", which is the precise opposite of what the comparison is for.
    """
    if arm == SUPERMEMORY_PROVIDER:
        return supermemory_t3(session, fallback=UnavailableArm())
    if embedding_leg() is None or not embedding_price_is_billable():
        # Same contradiction as the serving path's, logged under its own name so an
        # operator reading an empty comparison is not sent to the wrong switch.
        log.error(
            "retrieval_shadow_pgvector_unconfigured",
            extra={
                "leg": embedding_leg() is not None,
                "priced": embedding_price_is_billable(),
            },
        )
        return None
    return PgVectorRetriever(session)


def _with_shadow(session: AsyncSession, served: RetrievalProvider) -> RetrievalProvider:
    """`served`, or `served` with the other store asked in the dark beside it (TRD §6.3).

    FOUR WAYS THIS RETURNS `served` UNTOUCHED, and each is a case where a wrapper would cost
    a round trip and measure nothing: the switch is off; it names the store already serving
    (an arm compared with itself); no tenant is enrolled, which is the money gate
    `shadow.py` argues; or the named arm is not configured on this deployment.

    It wraps the T3 MEMBER rather than the composite, so a t0 question — which both arms
    would answer out of the same compiled block — never pays for a comparison that is true
    by construction.
    """
    arm = get_settings().retrieval_shadow_arm
    if arm == SHADOW_OFF or arm == served.name:
        return served
    tenants = shadowed_tenants()
    if not tenants:
        return served
    shadow = _shadow_arm(session, arm)
    if shadow is None:
        return served
    return ShadowReadRetriever(served, shadow=shadow, tenants=tenants)


async def route_inputs(
    session: AsyncSession, *, tenant_id: UUID
) -> tuple[frozenset[str], bool | None]:
    """What `classify` needs to know about this business: which t0 sections of its compiled
    facts hold anything (the business profile's), and whether it gives health care."""
    from apps.api.tenancy.business_copy import capabilities_for
    from apps.api.tenancy.business_profile import load_profile

    profile = await load_profile(session, tenant_id=tenant_id)
    sections = {
        "hours": bool(profile.hours),
        "location": bool(profile.branches),
        "staff": bool(profile.staff),
        "services_pricing": bool(profile.services),
        "booking": bool(profile.booking_rules and profile.booking_rules.strip()),
    }
    caps = await capabilities_for(session, tenant_id)
    with_content = frozenset(intent for intent, filled in sections.items() if filled)
    return with_content, caps.health_business.applies


async def look_up(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    question: str,
    agent_id: UUID | None = None,
    k: int = 3,
    tier: RetrievalTier | None = None,
) -> tuple[RouteDecision, RetrievalResult]:
    """Answer one question about a tenant's own approved knowledge.

    Returns the ROUTING DECISION alongside the result, because the caller has to be able to
    say why: "we answered from the compiled facts" and "we searched" are different sentences
    to a client, and a caller that only got passages would have to guess.

    `allow_degrade=True` is passed unconditionally and deliberately. The router will ask for
    t3 on any open-ended question, and no provider serves t3 today — refusing outright would
    make the copilot fail at the thing it exists to do, on exactly the questions a client
    most wants help with. Degrading is the alternative and it is not silent: the result
    carries `unmet_capability`, the caller must surface it (`copilot/tools.py::
    _search_knowledge` puts it in front of the model as tool output), and the log line
    below names it. The refusal
    machinery is still real and still reachable — a caller that must not be answered from a
    lower tier passes `allow_degrade=False` on the request it builds and gets
    `RetrievalCapabilityAbsentError` by name.
    """
    started = time.perf_counter()
    if tier is None:
        with_content, health = await route_inputs(session, tenant_id=tenant_id)
        decision = classify(question, t0_with_content=with_content, health=health)
    else:
        # The caller asks for a corpus rather than an answer: Pip's search of everything
        # the client gave us is a t3 search whatever the question looks like, because the
        # compiled block is only what the agents carry (`kb/store.search_store`).
        decision = RouteDecision(
            intent="whole_store", tier=tier, rule=None, words=len(question.split())
        )
    request = RetrievalRequest(
        tenant_id=tenant_id,
        agent_id=agent_id,
        question=question,
        k=k,
        tier=decision.tier,
        allow_degrade=True,
    )
    provider = get_retriever(session)

    epoch = await provider.knowledge_epoch(request)
    result = await cache.get(request, epoch=epoch)
    if result is None:
        result = await provider.retrieve(request)
        await cache.put(request, epoch=epoch, result=result)
    if tier is None and decision.tier == "t3" and result.served_tier == "t3":
        # The router chose the store; the compiled block the agent speaks from still leads
        # where it answers (`tiered.lead_with_compiled`). Not when a caller asked for the
        # store by name: `kb/store.search_store` reads facts and the profile itself.
        compiled = await CompiledFactsRetriever(session).retrieve(
            request.model_copy(update={"tier": "t0"})
        )
        result = lead_with_compiled(compiled, result, k=k)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    record_retrieval_ms(
        elapsed_ms, provider=provider.name, tier=result.served_tier, cached=result.cached
    )
    log.info(
        "retrieval_served",
        # Ids, counts and our own vocabulary. Never the question, never a passage
        # (hard rule 6) — the question is a client's prose and the passages are their
        # business knowledge, and neither belongs in a log line.
        extra={
            "tenant_id": str(tenant_id),
            "intent": decision.intent,
            "requested_tier": decision.tier,
            "served_tier": result.served_tier,
            "unmet": result.unmet_capability,
            "passages": len(result.passages),
            "cached": result.cached,
            "elapsed_ms": round(elapsed_ms, 3),
        },
    )
    # The result's own `elapsed_ms` is the store-or-cache leg; this one is the whole port,
    # epoch read included, which is the number a budget is actually spent against.
    return decision, result.model_copy(update={"elapsed_ms": elapsed_ms})


__all__ = ["get_retriever", "look_up"]
