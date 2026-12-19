"""The embedding sweep: one vector beside every published knowledge chunk.

WHY A SWEEP UNDERNEATH. A publish asks for its own passages at once (`workers/kb_index.py`),
and this is what makes that safe to lose. `workers/kb_gloss.py`
settled this argument for the sibling job on the same table and the argument is unchanged: a
cron that selects `embed_state = 'pending'` is SELF-HEALING in a way an enqueue is not — a
lost job, a provider outage, a row projected by the migration's backfill, and a row written
by a path nobody has invented yet all converge on the next tick with no reconciliation code.
An enqueue would need exactly that reconciliation to be trustworthy, which IS the sweep. And
timeliness costs nothing here because nothing BLOCKS on a vector: `kb_chunks.tsv` is written
in the publishing transaction, so a chunk is searchable by its sparse arm from the instant it
is published and simply gets better when this lands.

**AND THE GLOSS IS WHY THE ORDER MATTERS.** `kb_documents.gloss` is written by that other
sweep, on a different clock, and it is part of what gets embedded — the English rendering of
a Telugu chunk is the key that lets a Tenglish question find it (D-489). A chunk embedded
before its gloss arrives would carry a vector for half its content, so `_CLAIM_SQL` skips
chunks whose gloss is still `pending` and picks them up on a later tick. That is a delay
measured in half-hours on a corpus uploaded once, and it is the difference between the
retrieval quality D-489 measured and a silently worse one.

IDEMPOTENCY IS `kb_chunks.embed_state`, AND IT IS WHY THAT COLUMN EXISTS. `embedding IS
NULL` cannot distinguish "nobody has looked at this" from "we asked and the answer was
unusable", so a sweep keyed on the vector would re-buy the same refusal on every tick for
ever. Each chunk is claimed with `FOR UPDATE ... SKIP LOCKED` inside the transaction that
writes its result, so an overlapping tick, an arq retry or a redeploy skips a row another
worker holds rather than paying for it twice — and a crash mid-call rolls the claim back,
leaving the row `pending`. The state change and the `usage_events` row commit together:
an embedding we paid for and did not record is money off the books (hard rule 7).

THE SPEND CONTROLS, because this job costs real money on a timer and nothing above it says
no:

* **THE PRICE GATE, WHICH IS FIRST AND WHICH REFUSES RATHER THAN GUESSES.** Nothing is
  bought unless `billing/rates.llm_price_is_billable` already says a rupee figure for this
  model may reach `unit_cost_paid`. Without it `record_ai_assist_usage` raises AFTER the
  provider has been paid, the transaction rolls back, the chunk returns to `pending`, and
  the next tick buys the same vector to reach the same raise — an unpriced leg that spends
  for ever and records nothing. The catalogue's Gemini figure is a pre-fill, never a bill:
  an operator attests the price and until they do this sweep does nothing and says so.
* **THE WIDTH PREFLIGHT, WHICH IS THE SAME ARGUMENT AS THE PRICE GATE POINTED AT THE
  SCHEMA.** `_column_can_hold_our_vectors` asks the catalogue whether `kb_chunks.
  embedding` is as wide as the vectors this deployment buys, because if it is not, every
  purchase in the tick is paid for and then thrown away by a `DataError` that rolls back
  the ledger row beside it — spend for ever, recorded never.
* **The platform brake** (`billing/ai_quota.platform_brake_tripped`): once this month's
  spend on our key crosses it, the tick buys nothing.
* `MAX_CHUNKS_PER_TICK` — the fleet-wide ceiling on embedded chunks per tick.
* `MAX_CHUNKS_PER_TENANT` — so one account pasting a book cannot consume the whole tick and
  starve the rest (`retention.py`'s `TENANT_ROW_BUDGET` argument, on calls).
* `EMBED_BATCH` — how many chunks ride in one request, which bounds what a single failure
  re-does.

WHICH LEG. Gemini (`retrieval/embedding.embedding_leg`, D-952), on the key and the vendor the
dashboard AI already uses — **no new sub-processor**, and only once the Google data-use
attestation is recorded. Not Sarvam: **Sarvam ToS v2.0 (eff. 29 July 2026)
s.17.5** permits Sarvam to use Inputs and Outputs to train its models and **s.6.2** makes a
signed order form the only instrument that displaces it, and we have none (CLAUDE.md,
evidence class VENDOR-PUBLISHED, read by the founder on 27 Aug 2026 and relayed;
`sarvam.ai` is egress-blocked from this container so it was not re-read here). The input on
this leg is every client's entire business knowledge base.

⚠ **WHO PAYS: THE TENANT LEDGER, AND THE FOUNDER ASKED FOR THE PLATFORM ONE.** The intended
destination for ingestion spend is `billing/platform_ai.record_platform_ai_usage`, and that
function exists — but it requires `admin_user_id: UUID`, because it was built for the
admin copilot where a named operator is always behind the turn. A cron has no operator, and
inventing one would put a fabricated identity on an APPEND-ONLY ledger (hard rule 4). So
this sweep meters where the sibling background KB job already meters — the tenant's own
ledger under its own feature name, exactly as `kb_gloss.py` does — and the gap is reported
rather than papered over. Moving it is a one-line change here once that function admits a
caller with no operator behind it.

HARD RULE 6. Not one line here logs a chunk, a gloss, a source name or any client prose.
Ids, counts, states and a wire model name — and a provider's error body quotes the request,
which is why the provider branch logs `type(failure).__name__` and nothing else.
"""

from __future__ import annotations

from typing import Any, Final, NamedTuple
from uuid import UUID

import httpx
from arq import Retry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.backoff import jittered_delay_s

from apps.api.billing.ai_quota import (
    new_assist_ref,
    platform_brake_tripped,
    record_ai_assist_usage,
)
from apps.api.copilot.consent import account_content_may_reach_models
from apps.api.core import provider_health
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.kb.gloss import GLOSS_PENDING
from apps.api.kb.models import EMBED_PENDING, EMBED_READY, EMBED_REFUSED
from apps.api.retrieval.embedding import (
    ASSIST_FEATURE_KB_EMBED,
    EMBED_BATCH,
    EMBED_TIMEOUT_S,
    EMBEDDING_DIMS,
    EMBEDDING_MODEL,
    embedding_leg,
    embedding_price_is_billable,
    stored_vector_width,
)
from apps.workers import chat, gemini_native
from apps.workers.kb_gloss import tenants_holding_knowledge
from apps.workers.set_aside import (
    REFUSED_INPUT_SET_ASIDE,
    RefusalStreak,
    set_aside,
    set_aside_ids,
)

log = get_logger(__name__)

#: The minutes this sweep fires. Twice an hour, on minutes no other fleet-wide fan-out uses:
#: `settings.CRON_JOBS` already holds :00/:05/:10/:15/:17/:20/:23/:25/:30/:35/:40/:42/:45/:50.
#: Eight and thirty-eight are clear of all of them, so no two O(tenants) sweeps share a
#: minute. Twice an hour because this is INGESTION latency a client can perceive on the
#: search screen; the per-tick ceiling is what bounds the spend, so the cadence only decides
#: how fast a backlog drains.
EMBED_MINUTES: Final[frozenset[int]] = frozenset({8, 38})

#: THE FLEET-WIDE CEILING ON EMBEDDED CHUNKS PER TICK, across every tenant. Deliberately
#: larger than the gloss sweep's: an embedding is one short request per chunk with no
#: generation behind it, batched `EMBED_BATCH` at a time, so the same wall clock buys far
#: more of them — and unlike a gloss every published chunk needs one, including the English
#: ones the gloss sweep closes out for free.
MAX_CHUNKS_PER_TICK: Final = 256

#: Per tenant, so one account pasting a 200-page manual cannot consume the whole tick.
MAX_CHUNKS_PER_TENANT: Final = 96

#: The table this sweep fills. Named once because the width preflight reads its column
#: type out of the catalogue and a second spelling would check a table nobody writes.
_PROJECTION_TABLE: Final = "kb_chunks"

#: The claim. `FOR UPDATE ... SKIP LOCKED` is this repo's single-flight primitive
#: (`reliability/service.py`, `agents/reconciliation.py`) and it is here for the same
#: reason: two overlapping ticks must not both pay for the same chunk. `FOR UPDATE OF c`
#: and not a bare `FOR UPDATE`, because the join brings `kb_documents` along and locking a
#: client's chunk row for the length of a provider round trip would block the gloss sweep
#: and any publish touching it.
#:
#: `c.is_active` — a superseded version is not retrievable, so buying a vector for one is
#: buying a vector nothing will ever read. A rollback that makes it live again flips
#: `is_active` back and the next tick embeds it then.
#:
#: `d.gloss_state <> 'pending'` — the ordering constraint the module docstring argues:
#: `ready` and `not_needed` are both settled answers, `pending` means the English key has
#: not been written yet and embedding now would vectorise half the chunk.
#: `embed_model` / `embed_dim` ARE READ HERE, AND THIS IS WHY THEY ARE WRITTEN. A `ready`
#: row whose stored model or width is not the one this deployment now embeds with is
#: RE-CLAIMED, because the alternative is the silent failure this projection is most
#: exposed to: two embedding models' vectors in one index are not comparable, so a
#: cosine distance between them is a number with no meaning. Nothing raises, nothing
#: looks wrong, and retrieval quietly returns the wrong chunk — for exactly as long as
#: nobody notices. `check_half_wired` caught these two as write-only, which is the same
#: defect wearing a different hat: a provenance column nothing consults cannot detect the
#: thing it was written down for.
#:
#: `IS DISTINCT FROM` rather than `<>`, because both columns are nullable: a row written
#: before either was recorded compares NULL against a real value, and `<>` would answer
#: NULL and skip it — leaving exactly the un-provenanced rows most likely to be stale.
#:
#: THIS RE-BUYS VECTORS WHEN THE DEPLOYMENT CHANGES, deliberately. It is bounded by
#: `MAX_CHUNKS_PER_TICK` per tick, gated by `llm_price_is_billable` before any provider
#: call, and metered like every other embedding, so a configuration change costs a
#: measured, capped amount rather than an unbounded one. Leaving stale vectors in place
#: to save that spend would be choosing a corrupt index over a bill.
#:
#: `:set_aside` leaves out chunks the provider refused (`_embed_singly`), which would
#: otherwise head every claim.
_CLAIM_SQL: Final = (
    "SELECT c.id, d.content, coalesce(d.gloss, ''), d.title FROM kb_chunks c "
    "JOIN kb_documents d ON d.id = c.document_id "
    "WHERE c.is_active "
    f"AND d.gloss_state <> '{GLOSS_PENDING}' "
    f"AND (c.embed_state = '{EMBED_PENDING}' "
    f"     OR (c.embed_state = '{EMBED_READY}' "
    "         AND (c.embed_model IS DISTINCT FROM :model "
    "              OR c.embed_dim IS DISTINCT FROM :dim))) "
    "AND NOT (c.id = ANY(CAST(:set_aside AS uuid[]))) "
    "ORDER BY c.id LIMIT :limit FOR UPDATE OF c SKIP LOCKED"
)

#: The same claim for one chunk whose batch was refused (`_embed_singly`).
_CLAIM_ONE_SQL: Final = (
    "SELECT id FROM kb_chunks WHERE id = :id AND is_active FOR UPDATE SKIP LOCKED"
)

#: The `set_aside` name for chunks the provider refused to embed.
SET_ASIDE_SWEEP: Final = "kb_embed"

#: `CAST(:vec AS vector)` because psycopg renders a Python list as a Postgres array, which
#: the `vector` type will not accept; the type's own text form is the bracketed literal.
_STORE_SQL: Final = (
    "UPDATE kb_chunks SET embedding = CAST(:vec AS vector), embed_model = :model, "
    "embed_dim = :dim, embed_state = :state, updated_at = now() WHERE id = :id"
)

_REFUSE_SQL: Final = (
    "UPDATE kb_chunks SET embed_state = :state, updated_at = now() WHERE id = ANY(:ids)"
)


def embedding_input(content: str, gloss: str) -> str:
    """What actually gets embedded: the chunk, and its English gloss when it has one.

    ONE VECTOR OVER BOTH RATHER THAN TWO VECTORS. The alternative — a second embedding
    column for the gloss, fused as a third arm — was rejected on the measurement D-489
    already paid for: `docs/evidence/telugu-embedding-quality.md` found that fusing an
    UNGATED second arm dropped cross-script recall@1 from 0.708 to 0.375, because an arm
    that matches nothing still contributes its arbitrary ranking. `compiled_facts.py` solves
    that with a script gate because its ranker is token overlap and cannot mix scripts at
    all; an embedding model can, so concatenating puts both keys in one point in space and
    needs no gate, no second column and no second provider call per chunk.

    The gloss goes SECOND and is separated by a newline rather than by a label: the model is
    embedding meaning, and a word like "English:" in the text is a token that means nothing
    about the client's business competing with the ones that do.
    """
    return content if not gloss else f"{content}\n{gloss}"


class _Claimed(NamedTuple):
    id: UUID
    content: str
    gloss: str
    #: `kb_documents.title`, which publishing writes as the source's name. Sent as the
    #: embedding's document title so a chunk carries whose knowledge it is.
    title: str | None


async def _embed_batch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    claimed: list[_Claimed],
    leg: chat.ChatLeg,
) -> int:
    """One provider request for up to `EMBED_BATCH` chunks. Returns how many were stored.

    RAISES on a transport failure so the CALLER can roll this batch back — the claims
    included, which is what returns those chunks to `pending` for the next tick.
    """
    async with provider_health.watch("embeddings", chat.provider_of(leg), model=leg.wire_model):
        outcome = await gemini_native.embed(
            leg,
            [embedding_input(c.content, c.gloss) for c in claimed],
            task="document",
            titles=[c.title for c in claimed],
            dimensions=EMBEDDING_DIMS,
            timeout_s=EMBED_TIMEOUT_S,
        )

    stored = 0
    refused: list[UUID] = []
    for (chunk_id, *_), vector in zip(claimed, outcome.vectors, strict=False):
        if len(vector) != EMBEDDING_DIMS:
            # A width the column cannot hold. `refused` and NOT `pending`: the next tick
            # would buy the identical wrong answer, so this is the state that stops the
            # loop and the alert below is what gets it looked at.
            refused.append(chunk_id)
            continue
        await session.execute(
            text(_STORE_SQL),
            {
                "id": chunk_id,
                "vec": "[" + ",".join(map(repr, vector)) + "]",
                "model": EMBEDDING_MODEL,
                "dim": EMBEDDING_DIMS,
                "state": EMBED_READY,
            },
        )
        stored += 1

    # SHORT RESPONSES ARE REFUSED TOO, not left pending. The vendor returns one embedding per
    # input; fewer means the request was partially served, and `strict=False` above is what
    # keeps the pairing honest rather than raising on a mismatch we can record instead.
    refused.extend(c.id for c in claimed[len(outcome.vectors) :])
    if refused:
        await session.execute(text(_REFUSE_SQL), {"ids": refused, "state": EMBED_REFUSED})
        alert(
            "CORE_LOGIC",
            "kb_embed_unusable_response",
            detail=(
                "The embedding provider returned vectors this schema cannot store (wrong "
                "width, or fewer than were asked for). Those chunks are marked refused so "
                "the sweep does not re-buy the same answer; they are searchable by their "
                "keyword arm only until this is fixed."
            ),
            tenant_id=str(tenant_id),
        )

    # HARD RULE 7, in the SAME transaction as the state changes above. `usage is None` means
    # the provider declined to count, which is the one state D-140 refuses to invent a number
    # for — so it alerts rather than estimating from the text length.
    if outcome.usage is not None:
        await record_ai_assist_usage(
            session,
            tenant_id=tenant_id,
            ref=new_assist_ref(),
            tokens_in=outcome.usage.prompt_tokens,
            # ZERO, AND IT IS THE TRUTH RATHER THAN A DEFAULT: `usageMetadata` counts prompt
            # tokens only, so the `ai_assist_ktok_out` row this writes is always qty 0.
            tokens_out=0,
            model=EMBEDDING_MODEL,
            feature=ASSIST_FEATURE_KB_EMBED,
        )
    else:
        alert(
            "CORE_LOGIC",
            "kb_embed_unmeterable",
            detail=(
                "A knowledge embedding was paid for and the provider returned no usage "
                "block, so it could not be metered: this spend is invisible to the tenant's "
                "AI ceiling and to the platform brake. Nothing was estimated."
            ),
            tenant_id=str(tenant_id),
        )
    return stored


async def _embed_singly(
    tenant_id: UUID, claimed: list[_Claimed], leg: chat.ChatLeg
) -> tuple[int, list[str], bool]:
    """A batch the provider refused, asked one chunk at a time: how many were stored, the
    chunks refused (now set aside), and whether to stop asking for this tenant this tick.

    The refusal names no input, so asking singly is how the chunk it was about is found and
    set aside while the rest are bought. Each is claimed again in a transaction of its own:
    recording what one cost holds the platform's one spend row (`billing/ai_quota`) until its
    transaction ends, and nobody may wait for that across the next provider call."""
    stored = 0
    refusals = RefusalStreak()
    refused: list[str] = []
    stop = False
    for item in claimed:
        try:
            async with tenant_session(tenant_id) as session:
                held = (await session.execute(text(_CLAIM_ONE_SQL), {"id": item.id})).first()
                if held is None:
                    continue
                stored += await _embed_batch(session, tenant_id=tenant_id, claimed=[item], leg=leg)
        except httpx.HTTPStatusError as failure:
            if not chat.refused_this_input(failure):
                raise
            refused.append(str(item[0]))
            log.warning(
                "kb_embed_input_refused",
                extra={"tenant_id": str(tenant_id), "chunk_id": str(item[0])},
            )
            if refusals.refused():
                stop = True
                break
            continue
        refusals.answered()
    await set_aside(SET_ASIDE_SWEEP, refused, for_=REFUSED_INPUT_SET_ASIDE)
    return stored, refused, stop


async def embed_tenant(
    tenant_id: UUID, *, leg: chat.ChatLeg, limit: int, excluded: list[str]
) -> int:
    """Up to `limit` of one client's chunks given their vector, and how many were. A refused
    chunk is added to `excluded`. RAISES a provider failure, with every batch before it kept."""
    async with tenant_session(tenant_id) as session:
        if not await account_content_may_reach_models(session, tenant_id=tenant_id):
            return 0
    embedded, remaining = 0, limit
    while remaining > 0:
        # ONE TRANSACTION PER BATCH, the claim included. A batch is paid for when the provider
        # answers, and its vectors, states and `usage_events` rows must commit with it: a
        # tenant-wide transaction let a LATER batch's failure roll an earlier, paid batch back.
        # The claim stays inside so `SKIP LOCKED` still guards the rows until their result
        # commits.
        claimed: list[_Claimed] = []
        try:
            async with tenant_session(tenant_id) as session:
                rows = (
                    await session.execute(
                        text(_CLAIM_SQL),
                        {
                            "limit": min(EMBED_BATCH, remaining),
                            # The model and width THIS deployment embeds with; a `ready` row
                            # not matching both is stale and re-claimed.
                            "model": EMBEDDING_MODEL,
                            "dim": EMBEDDING_DIMS,
                            "set_aside": excluded,
                        },
                    )
                ).all()
                if not rows:
                    break
                claimed = [
                    _Claimed(
                        UUID(str(r[0])), str(r[1]), str(r[2]), None if r[3] is None else str(r[3])
                    )
                    for r in rows
                ]
                remaining -= len(claimed)
                embedded += await _embed_batch(
                    session, tenant_id=tenant_id, claimed=claimed, leg=leg
                )
        except httpx.HTTPStatusError as failure:
            if not chat.refused_this_input(failure):
                raise
            stored, refused, stop = await _embed_singly(tenant_id, claimed, leg)
            embedded += stored
            excluded.extend(refused)
            if stop:
                break
    return embedded


async def ready_leg() -> chat.ChatLeg | str:
    """Where vectors are bought, or the word for why none may be now."""
    if not embedding_price_is_billable():
        # NOT AN ALERT, and not an outage: it is a configuration state with a named action
        # behind it, and alerting twice an hour on it is how an alert becomes noise. Nothing
        # was bought, which is the whole point of checking here rather than at the ledger.
        log.info("kb_embed_unpriced", extra={"model": EMBEDDING_MODEL})
        return "unpriced"
    leg = embedding_leg()
    if leg is None:
        # Tolerant boot (BACKEND-PATTERNS §2): a deployment with no Gemini key or no Google
        # data-use attestation runs every other queue, and the Set up page says so.
        log.info("kb_embed_no_provider")
        return "no_provider"
    if not await _column_can_hold_our_vectors():
        return "width_mismatch"
    async with untenanted_session() as session:
        brake = await platform_brake_tripped(session)
    if brake:
        # The platform brake pauses dashboard AI on our key for every account, and every
        # vector here is bought on that key. Read rather than raised (`caller_embeddings`'
        # reason): a tripped brake is a ceiling working. Chunks stay `pending` and are
        # embedded after the IST month rolls over or the brake is raised.
        log.warning("kb_embed_brake_tripped")
        return "brake_tripped"
    return leg


async def _column_can_hold_our_vectors() -> bool:
    """Will `kb_chunks.embedding` accept a vector of the width this deployment buys?

    **ASKED ONCE PER TICK, BEFORE THE PROVIDER, AND FOR HARD RULE 7's REASON RATHER THAN
    FOR TIDINESS.** `EMBEDDING_DIMS` does two jobs — it sized the column in migration
    `dc1aaeeeff02` and it is sent as the request's `outputDimensionality` — so the two agree
    only while the constant and the applied schema shipped together. Narrowing the constant
    alone is an inviting move (the model is Matryoshka-style, so a smaller width is a
    re-request rather than a re-embedding) and it produces this, measured before it was
    guarded: the staleness clause in `_CLAIM_SQL` re-claims every `ready` row because
    `embed_dim` no longer matches, `gemini_native.embed` is paid for a batch of them, and
    `_STORE_SQL` dies on `DataError: expected 1536 dimensions`. The raise rolls back the
    claim AND the `usage_events` row written in the same transaction, so the tick spends
    money, records none of it, changes no row — and does it again in thirty minutes, for
    every tenant, for ever. The generic per-tenant `except` logs it as a tenant failure,
    which is where it hid.

    The check is against the CATALOGUE and not against a second constant, because the fact
    that decides the outcome is what the database will accept and only the database holds
    it. One indexed catalogue read per tick against a job that otherwise makes network
    calls in batches of 32.

    An alert rather than a log line: unlike an unpriced model this is not a state anybody
    chose, every embedding in the fleet stops until it is fixed, and the repair is a
    migration or a revert that only an operator can make. `alerting` suppresses a repeated
    fingerprint for 15 minutes, so a twice-hourly sweep cannot turn it into noise.
    """
    async with untenanted_session() as session:
        width = await stored_vector_width(session, table=_PROJECTION_TABLE)
    if width == EMBEDDING_DIMS:
        return True
    log.error(
        "kb_embed_width_mismatch",
        extra={"want": EMBEDDING_DIMS, "column": width, "table": _PROJECTION_TABLE},
    )
    alert(
        "CORE_LOGIC",
        "kb_embed_width_mismatch",
        detail=(
            f"the embedding column is {width!r} wide and this deployment buys vectors of "
            f"{EMBEDDING_DIMS} — no knowledge chunk can be embedded until the two agree, "
            "and nothing was bought. Apply the migration that resizes the column, or "
            "restore the previous EMBEDDING_DIMS."
        ),
    )
    return False


async def embed_knowledge_chunks(ctx: dict[str, Any]) -> str:
    """Twice hourly. Give every published knowledge chunk a vector, within a budget.

    THE TENANT LIST COMES FROM `kb_gloss.tenants_holding_knowledge` — the same
    `retention_worklist` index, asked through the same function rather than re-derived, so
    the two KB sweeps cannot come to disagree about which accounts hold knowledge.

    ISOLATED PER TENANT, for `write_knowledge_glosses`' reason: one account's provider error
    or lock timeout must not end the tick for everyone behind it. What DOES reach the retry
    ladder is a tick-wide failure — the worklist read — because retrying that is the only
    thing that could help.
    """
    leg = await ready_leg()
    if isinstance(leg, str):
        return leg

    try:
        tenants = await tenants_holding_knowledge()
    except Exception as failure:
        attempt = job_try(ctx)
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=jittered_delay_s(attempt * 30)) from failure
        alert(
            "WORKER_TERMINAL",
            "kb_embed_worklist_failed",
            detail="the knowledge embedding sweep could not read the retention worklist",
            error=type(failure).__name__,
        )
        raise

    budget = MAX_CHUNKS_PER_TICK
    embedded = 0
    failed = 0
    excluded = await set_aside_ids(SET_ASIDE_SWEEP)
    for tenant_id in tenants:
        if budget <= 0:
            break
        try:
            done = await embed_tenant(
                tenant_id, leg=leg, limit=min(MAX_CHUNKS_PER_TENANT, budget), excluded=excluded
            )
            embedded += done
            budget -= done
        except (httpx.HTTPError, TimeoutError) as failure:
            # The provider, for THIS batch. Its claims roll back, so those chunks stay
            # `pending` and the next tick picks them up — the correct
            # response to a transient failure, at a cost of thirty minutes.
            log.warning(
                "kb_embed_provider_failed",
                extra={"tenant_id": str(tenant_id), "error": type(failure).__name__},
            )
        except Exception:
            # Isolated so one tenant cannot end the tick for the rest, and counted so a
            # failure that repeats every tick (a row that always crashes) still alarms.
            log.exception("kb_embed_tenant_failed", extra={"tenant_id": str(tenant_id)})
            failed += 1

    if failed:
        alert(
            "WORKER_TERMINAL",
            "kb_embed_sweep_incomplete",
            detail=(
                f"{failed} of {len(tenants)} tenant(s) failed the knowledge embedding sweep; "
                "their new knowledge stays keyword-searchable and the sweep runs again in "
                "thirty minutes"
            ),
        )
    log.info(
        "kb_embed_tick",
        extra={"tenants": len(tenants), "embedded": embedded, "budget_left": budget},
    )
    return f"embedded={embedded}"


__all__ = [
    "EMBED_MINUTES",
    "MAX_CHUNKS_PER_TENANT",
    "MAX_CHUNKS_PER_TICK",
    "embed_knowledge_chunks",
    "embed_tenant",
    "embedding_input",
    "ready_leg",
]
