"""The embedding vocabulary: which model, how wide, what it costs, and what it refuses.

WHY THIS IS ITS OWN MODULE AND NOT A CONSTANT IN THE ADAPTER. Three surfaces need the same
four facts and must never disagree about them: the migration that sizes the column, the
sweep that fills it, and the retriever that embeds a question to compare against it. A
vector written at one width and searched at another is not an error Postgres reports — it
is `ERROR: different vector dimensions` on the lucky path and a silently wrong ranking on
the unlucky one — so the width has one author.

THE MODEL AND THE WIDTH (D-952, founder 1 Nov 2026: "use gemini for embeddings").
`gemini-embedding-2` on our own Google key, the key the dashboard AI's Gemini leg uses. Read
from Google's pages on 1 Nov 2026: listed Stable, "No shutdown date announced", where
`gemini-embedding-001` shuts down 14 May 2028 with this as its replacement
(ai.google.dev/gemini-api/docs/deprecations, updated 2026-10-22); 8,192 input tokens; 128 to
3,072 output dimensions with 768, 1536 and 3072 recommended; and it "auto-normalizes truncated
dimensions (e.g., 768, 1536)", so the caller does not normalise
(ai.google.dev/gemini-api/docs/embeddings and .../models/gemini-embedding-2, both updated
2026-10-29). Google states "over 100 languages" and names neither Telugu nor Hindi: Telugu
support is UNKNOWN from the vendor, and `docs/evidence/telugu-embedding-quality.md` is where a
measurement belongs.

ONE PROVIDER, NOT A CHAIN. Vectors from two models are not comparable in one column, so a
second encoder "as a fallback" would corrupt the index it fell back into.

`EMBEDDING_DIMS` IS SENT RATHER THAN ASSUMED. The model's default is 3,072; the request names
1,536 (`outputDimensionality`) and `check_width` refuses anything else, so the number in the
column type is the number we asked for.

WHAT THIS MODULE DOES NOT DECIDE: whether a client may search (that is
`retrieval/service.get_retriever`), what a chunk is (`kb/service.chunk_text`), and what a
token costs (`billing/rates.llm_inr_per_ktok` — the one door to `unit_cost_paid`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.engine import EMBEDDING_MODELS, google_native_base_url

from apps.api.agents.llm_models import client_content_data_use_reason
from apps.api.billing.ai_quota import (
    new_assist_ref,
    platform_brake_tripped,
    record_ai_assist_usage,
)
from apps.api.billing.rates import llm_price_is_billable
from apps.api.copilot.consent import account_content_may_reach_models
from apps.api.core import provider_health
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.workers import chat, gemini_native
from apps.workers.chat import ChatLeg

log = get_logger(__name__)

#: The model, spelled as the wire spells it and as the price is attested and metered.
EMBEDDING_MODEL: Final = "gemini-embedding-2"

#: The width every vector in `kb_chunks.embedding` and `caller_chunks.embedding` has, sent as
#: `outputDimensionality` and re-checked on the way back. 1536 because it is the width the
#: columns were built at and one of the three widths Google recommends for this model, so
#: moving to Gemini needed no migration.
#:
#: Under pgvector's own limit for an HNSW index on `vector` (2,000 dimensions) with room to
#: spare, which is what lets the index exist at all at this width.
EMBEDDING_DIMS: Final = 1536

#: `usage_events.meta.feature` for INGESTION embedding — the sweep that vectorises approved
#: chunks (`apps/workers/kb_embeddings.py`).
#:
#: `crm/assist.ASSIST_FEATURE_KB_GLOSS`'s argument, applied a second time and for the same
#: reason: this is background spend that NO CLIENT ACTION TRIGGERS, its quantity is a
#: function of how much knowledge a client UPLOADS rather than of how much they USE, and an
#: operator asking "what did we spend on the client's behalf" cannot answer it if a sweep is
#: filed under an interactive surface. It is deliberately NOT the same name as the gloss:
#: the two run on the same corpus and the same trigger but at different unit prices, and one
#: name would make the two curves unseparable in the only ledger that has them.
ASSIST_FEATURE_KB_EMBED: Final = "kb_embed"

#: `usage_events.meta.feature` for QUERY-TIME embedding — one vector per dashboard search.
#:
#: A SEPARATE NAME FROM INGESTION, and the split is the point rather than bookkeeping
#: neatness. Ingestion is paid once per chunk and is bounded by what a client uploads; this
#: is paid once per QUESTION and is bounded by how much they use the assistant. They are two
#: different cost curves on one model, and an operator sizing either one needs to see it
#: alone. (Who ultimately PAYS for the query side is an open founder question; until it is
#: answered this lands on the tenant's AI ceiling like every other thing their own click
#: caused, which is the existing rule rather than a new one.)
ASSIST_FEATURE_KB_SEARCH: Final = "kb_search_embedding"

#: `usage_events.meta.feature` for QUERY-TIME embedding of a search over PAST CALLS —
#: `retrieval/caller_search.py`, reached from the copilot's `search_calls` tool.
#:
#: **ITS OWN NAME, AND THE SPLIT IS THE SAME ARGUMENT AS THE ONE ABOVE, NOT A NEW ONE.**
#: `kb_search_embedding` is a question asked of what a client PUBLISHED; this is a question
#: asked of what their callers SAID. They are two corpora, two access-control stories and
#: two cost curves — a client who never uploads knowledge can still search a year of calls,
#: and an operator sizing either curve needs to see it alone. One name would make the two
#: unseparable in the only ledger that has them, which is exactly why ingestion and query
#: were split in the first place.
#:
#: It bills the CLIENT's AI quota, like every other thing their own click caused: the
#: search is a person on the dashboard asking a question, not a background sweep.
ASSIST_FEATURE_CALL_SEARCH: Final = "call_search_embedding"

#: `usage_events.meta.feature` for QUERY-TIME embedding of a search over LEADS —
#: `crm/lead_search.py`, reached from the Leads screen and from the copilot's
#: `leads_semantic_search` tool.
#:
#: A THIRD NAME, for the second of the two reasons the first split was made rather than
#: for a new one. The corpora differ (what a client PUBLISHED, what their callers SAID,
#: what the agent CAPTURED as a CRM record) and so do the curves: lead search is bounded by
#: how many leads an account has and is asked by a salesperson working a list, while call
#: search is bounded by call volume and is asked by an owner reviewing a week. An operator
#: sizing either cannot do it from a merged number, and a client disputing a bill is owed
#: the surface their click was on.
#:
#: It bills the CLIENT's AI quota, exactly as the other two query-time names do: a person
#: on the dashboard typed a question. INGESTION of these same leads is the platform's spend
#: and is metered by the shared sweep under its own name — one claim, one price check.
ASSIST_FEATURE_LEAD_SEARCH: Final = "lead_search_embedding"

#: Wall clock for one embedding request. Nobody is waiting on the sweep; the dashboard
#: search is, which is why this is short — a hung provider costs a slow tool call, not a
#: hung copilot turn.
EMBED_TIMEOUT_S: Final = 20.0

#: The most texts one `batchEmbedContents` request carries. Google's reference states no
#: maximum (ai.google.dev/api/embeddings, updated 2026-10-26), so the vendor's limit is
#: UNKNOWN here; what this bounds is OUR blast radius — one failed request re-does at most
#: this many chunks on the next tick, and one request's tokens are one `usage_events` row.
EMBED_BATCH: Final = 32


def embedding_price_is_billable() -> bool:
    """May an embedding's cost reach `unit_cost_paid`? **THIS IS HARD RULE 7's PRE-FLIGHT.**

    Asked BEFORE a provider is called, never after, and that ordering is the whole value of
    the function. `record_ai_assist_usage` derives the price from the model and RAISES for a
    model nobody priced — correct, and fatal in a worker: the raise rolls back the
    transaction that also holds the state change, so the chunk returns to `pending` and the
    next tick pays the provider again to reach the same raise. An unpriced embedding leg
    would therefore buy vectors for ever and record none of them. Checking first turns that
    loop into one log line and no spend.

    `billing/rates.llm_price_is_billable` is asked rather than a second rule written here:
    it is total, never raises, and already encodes the only two grounds this repository
    accepts (an operator attested it, or the catalogue figure was read from the vendor).
    The catalogue's Gemini figure is filed `verified=False` like every Gemini price here, so
    this is True only once an operator has attested the price in the ops console
    (`ops/model_pricing.attest_embedding_price`).
    """
    return llm_price_is_billable(EMBEDDING_MODEL)


def embedding_leg() -> ChatLeg | None:
    """Where an embedding request goes, or None when this deployment cannot make one.

    Gemini's native `batchEmbedContents` on `gemini_api_key`, the key and the vendor the
    dashboard AI already uses (D-899/D-834), so this adds no sub-processor. The URL is
    derived from `google_native_base_url()`, the builder `scripts/check_model_residency.py`
    grants the host literal to.

    **IT ASKS THE GOOGLE DATA-USE ATTESTATION FIRST.** What is embedded is a client's own
    knowledge, their calls and their leads, sent to Google outside a call — the question
    `llm_models.client_content_data_use_reason` exists to answer, and the one the OCR leg
    asks for the same reason. Google's paid tier does not use prompts or responses to improve
    its products and its free tier does (ai.google.dev/gemini-api/terms, updated 2026-04-28);
    the attestation is the operator's record of which tier our project is on.

    Returns None rather than raising: a deployment that cannot embed runs every other queue,
    and search answers from its keyword arm.
    """
    provider = EMBEDDING_MODELS[EMBEDDING_MODEL].provider
    if client_content_data_use_reason(provider) is not None:
        return None
    api_key = get_settings().gemini_api_key
    if not api_key:
        return None
    return ChatLeg(
        url=f"{google_native_base_url()}/models/{EMBEDDING_MODEL}:batchEmbedContents",
        api_key=api_key,
        wire_model=EMBEDDING_MODEL,
        dialect="google",
    )


@dataclass(frozen=True, slots=True)
class QuestionVector:
    """What asking for one question's vector came to."""

    #: None when there is none to search with.
    vector: list[float] | None
    #: What the provider counted, still to be recorded; None when it was not asked or did not say.
    tokens: int | None = None
    #: It was asked and gave nothing usable: an answer ranked without it is weaker than the next
    #: one will be, so it is not kept (`retrieval/cache.put`).
    failed: bool = False


NO_VECTOR: Final = QuestionVector(vector=None)


async def question_leg(session: AsyncSession, *, tenant_id: UUID, feature: str) -> ChatLeg | None:
    """Where this account's question may be sent to be embedded, or None when it may not be:
    no attested price (hard rule 7, asked before the provider is), no key or data-use
    attestation, an owner who has not turned Pip on, or the platform brake."""
    if not embedding_price_is_billable():
        log.info("query_embedding_unpriced", extra={"model": EMBEDDING_MODEL, "feature": feature})
        return None
    leg = embedding_leg()
    if leg is None:
        log.info("query_embedding_no_provider", extra={"feature": feature})
        return None
    if not await account_content_may_reach_models(session, tenant_id=tenant_id):
        log.info("query_embedding_no_consent", extra={"feature": feature})
        return None
    if await platform_brake_tripped(session):
        # The platform brake pauses dashboard AI on our key for every account, and this
        # vector is bought on that key: the sparse arm answers alone until it clears.
        log.info("query_embedding_brake_tripped", extra={"feature": feature})
        return None
    return leg


async def buy_question_vector(
    leg: ChatLeg, question: str, *, feature: str, timeout_s: float = EMBED_TIMEOUT_S
) -> QuestionVector:
    """One question as a vector. Needs no database session, so a call can wait on the provider
    without holding a connection; what it spent goes to `record_question_vector`.

    HARD RULE 6: `feature` and an exception's TYPE, never the question and never a provider's
    error body, which quotes the request."""
    try:
        async with provider_health.watch("embeddings", chat.provider_of(leg), model=leg.wire_model):
            outcome = await gemini_native.embed(
                leg,
                [question],
                task="query",
                dimensions=EMBEDDING_DIMS,
                timeout_s=timeout_s,
            )
    except (httpx.HTTPError, TimeoutError) as failure:
        log.warning(
            "query_embedding_failed",
            extra={"feature": feature, **provider_health.failure_fields(failure)},
        )
        return QuestionVector(vector=None, failed=True)
    tokens = outcome.usage.prompt_tokens if outcome.usage is not None else None
    vector = outcome.vectors[0] if outcome.vectors else None
    if vector is None or len(vector) != EMBEDDING_DIMS:
        log.warning(
            "query_embedding_width",
            extra={
                "feature": feature,
                "want": EMBEDDING_DIMS,
                "got": 0 if vector is None else len(vector),
            },
        )
        return QuestionVector(vector=None, tokens=tokens, failed=True)
    return QuestionVector(vector=list(vector), tokens=tokens)


async def record_question_vector(
    session: AsyncSession, *, tenant_id: UUID, bought: QuestionVector, feature: str
) -> None:
    """Meter it, usable or not: we paid for the turn. `tokens_out=0` is the truth about an
    embedding rather than a default, because `usageMetadata` counts prompt tokens only.

    It updates the platform's one row for the month (`billing/ai_quota`), so it waits for any
    transaction that holds it: never in a transaction a caller is waiting on."""
    if bought.tokens is None:
        return
    await record_ai_assist_usage(
        session,
        tenant_id=tenant_id,
        ref=new_assist_ref(),
        tokens_in=bought.tokens,
        tokens_out=0,
        model=EMBEDDING_MODEL,
        feature=feature,
    )


async def embed_question(
    session: AsyncSession, *, tenant_id: UUID, question: str, feature: str
) -> QuestionVector:
    """One QUESTION as a vector, metered, for a dashboard search. No vector means the dense arm
    is skipped.

    **ONE IMPLEMENTATION FOR EVERY DASHBOARD SEARCH** (knowledge, past calls, leads): they
    differ only in the `feature` name the spend is filed under. A dashboard question is not the
    place to surface a provider outage as an exception: the sparse arm still answers, and the
    operator gets the log line."""
    leg = await question_leg(session, tenant_id=tenant_id, feature=feature)
    if leg is None:
        return NO_VECTOR
    bought = await buy_question_vector(leg, question, feature=feature)
    await record_question_vector(session, tenant_id=tenant_id, bought=bought, feature=feature)
    return bought


async def embed_query_vector(
    session: AsyncSession, *, tenant_id: UUID, question: str, feature: str
) -> list[float] | None:
    """`embed_question`'s vector alone, for a search that keeps no answer."""
    return (
        await embed_question(session, tenant_id=tenant_id, question=question, feature=feature)
    ).vector


#: The declared width of a projection's `embedding` column, read from the catalogue.
#:
#: `atttypmod` IS the dimension count for a pgvector `vector` column — pgvector stores the
#: declared width there directly rather than with an offset (MEASURED-HERE 1 Sep 2026:
#: `kb_chunks.embedding` reports `atttypmod = 1536` and `format_type` renders
#: `vector(1536)`). `to_regclass` rather than a cast so a table this deployment does not
#: have answers None instead of raising `UndefinedTable` inside a sweep.
_COLUMN_WIDTH_SQL: Final = (
    "SELECT atttypmod FROM pg_attribute "
    "WHERE attrelid = to_regclass(:table) AND attname = 'embedding' AND NOT attisdropped"
)


async def stored_vector_width(session: AsyncSession, *, table: str) -> int | None:
    """How wide `<table>.embedding` actually is, or None when it cannot be read.

    **WHY A SWEEP HAS TO ASK THIS BEFORE IT SPENDS (hard rule 7).** `EMBEDDING_DIMS` sizes
    the column in a migration and is sent as the request's `dimensions`, so the two agree
    only while the constant and the applied schema were deployed together. Change the
    constant alone — the exact move the Matryoshka narrowing above invites, since it is
    "free" at the provider — and the sweep's staleness clause re-claims every `ready` row,
    buys a vector for each of them, and the UPDATE fails with `DataError: expected 1536
    dimensions`. That raise rolls back the claim AND the `usage_events` row written beside
    it, so the tick pays the provider, records nothing, changes nothing, and does it again
    on the next tick for ever. Reproduced before it was guarded
    (`tests/kb_embedding_sweep_test.py::test_a_width_the_column_cannot_hold_is_refused_
    before_anything_is_bought`).

    It is the catalogue and not a constant because a constant compared against itself
    proves nothing: the fact that matters is what the DATABASE will accept, and only the
    database has it.

    A catalogue read, so it needs no tenancy and sees no client data — which is why the
    callers take it on whatever session they already hold.
    """
    width = (await session.execute(text(_COLUMN_WIDTH_SQL), {"table": table})).scalar()
    return None if width is None else int(width)


def vector_literal(vector: list[float] | None) -> str | None:
    """A vector as the text form `CAST(:q AS vector)` accepts, or None.

    psycopg renders a Python list as a Postgres ARRAY, which the `vector` type will not
    accept; the type's own text form is the bracketed literal. Spelled once here because
    every adapter that passes a question vector into a `text()` statement needs it and a
    second spelling is a silent `DataError` on one of them.
    """
    return None if vector is None else "[" + ",".join(map(repr, vector)) + "]"


__all__ = [
    "ASSIST_FEATURE_CALL_SEARCH",
    "ASSIST_FEATURE_KB_EMBED",
    "ASSIST_FEATURE_KB_SEARCH",
    "ASSIST_FEATURE_LEAD_SEARCH",
    "EMBEDDING_DIMS",
    "EMBEDDING_MODEL",
    "EMBED_BATCH",
    "EMBED_TIMEOUT_S",
    "NO_VECTOR",
    "QuestionVector",
    "buy_question_vector",
    "embed_query_vector",
    "embed_question",
    "embedding_leg",
    "embedding_price_is_billable",
    "question_leg",
    "record_question_vector",
    "stored_vector_width",
    "vector_literal",
]
