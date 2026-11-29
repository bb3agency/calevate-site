"""The English gloss sweep: one short English rendering beside each native-script knowledge
chunk (Telugu, Devanagari, Tamil and the other scripts an agent speaks, `kb/gloss`).

WHY THIS EXISTS, MEASURED RATHER THAN ASSUMED. `docs/evidence/telugu-embedding-quality.md`
measured retrieval over this repo's own seeded verticals (n=24) and found the worst case is
the NORMAL case: a **Tenglish** question — Telugu grammar in Latin script, which is what
Sarvam's Saaras STT returns — scored recall@1 **0.250** against a Telugu-script corpus,
where an English control on the same facts scored 0.958. Storing the fact in English as
well took that cell to **0.750**. On the ranker this repo actually has (deterministic token
overlap, `retrieval/compiled_facts.py`) the failure is total rather than merely poor: a
Latin-script question shares no tokens at all with a Telugu-script line.

WHY AT INGESTION AND WHY NOW. The gloss is written ONCE per chunk and read on every
question, so it is the cheapest possible place to pay — and adding it later means
re-ingesting every client's knowledge base. There are no clients yet. That is the whole
timing argument, and it is the founder's.

WHY A SWEEP AND NOT AN ENQUEUE FROM `kb.service.submit_source`. A cron that selects
`gloss_state = 'pending'` is SELF-HEALING in a way an enqueue is not: a lost job, a
provider outage, a chunk written by a path nobody has invented yet, and a row that existed
before this feature all converge on the next tick with no reconciliation code. An enqueue
would need exactly that reconciliation to be trustworthy, which is the sweep, so the sweep
is the one mechanism rather than the second one. Timeliness is not a cost on the T0 leg
because nothing blocks on a gloss there: `retrieval/compiled_facts.py` reads it live from
`kb_documents`, so a late gloss starts ranking immediately, with no prompt re-mint and no
republish.

⚠ **"NO REPUBLISH" WAS TRUE OF THAT LEG AND THIS PARAGRAPH ONCE SAID IT OF THE WHOLE
FEATURE, WHICH WAS WRONG.** `kb_chunks.tsv` — the sparse arm of T3's hybrid search — is
built from the chunk's text AND its gloss and is FROZEN AT PUBLISH by
`kb.service.project_chunks`. The normal ordering publishes first (a reviewer approves and
publishes in one sitting; this sweep fires at :12 and :42), so the key was built before the
English half of it existed and nothing rebuilt it — permanently, since only a republish of
that same source passes that way again. The consequence is not a degraded match but no
match at all: a Latin-script question and a Telugu-script passage share no lexemes, so
`tsv @@ q` is false and the arm returns nothing. So this sweep now RE-KEYS what it glosses,
through `kb.service.refresh_projection_keys` — the same `_TSV_SQL` the publish uses, never
a second spelling of the key.

THE SPEND CONTROLS, because this job costs real money on a timer and nothing above it
says no:

* **The script test, which is free.** `kb/gloss.needs_gloss` is a character count. An
  English chunk is marked `not_needed` WITHOUT a model call — most chunks in an
  English-speaking account never cost a paisa.
* `MAX_CHUNKS_PER_TICK` — the fleet-wide ceiling on paid calls per tick.
* `MAX_CHUNKS_PER_TENANT` — so one account pasting a book cannot consume the whole tick
  and starve the rest (`retention.py`'s `TENANT_ROW_BUDGET` argument, on calls).
* `GLOSS_MAX_TOKENS` — `EXTRACTION_MAX_TOKENS`' shape on the output side.
* `MAX_GLOSS_CHARS` — a token ceiling bounds the REQUEST's cost, not the size of what gets
  STORED, and stored bytes are what retention and every future embedding actually pay for.

The DERIVED rebuild below (`MAX_REKEY_ROWS_PER_TENANT`) is not in that list and is not a
spend control: it buys no model call. It bounds statements, which is a different currency
with a different right answer.

WHICH LEG, AND WHY NOT SARVAM. `background_leg`: Gemini first, the platform's main model
(D-899), and Azure only when it is configured, through `workers/chat.py` — the ONE
OpenAI-compatible client in this tree. Sarvam does translation on the speech leg and was the obvious
alternative; it is refused on a LICENCE fact rather than on quality. **Sarvam ToS v2.0
(eff. 29 July 2026) s.17.5** permits Sarvam to use Inputs and Outputs to train its models,
and **s.6.2** makes a signed order form or enterprise agreement the only instrument that
displaces it — we have none (CLAUDE.md, evidence class VENDOR-PUBLISHED, read by the
founder at `www.sarvam.ai` on 27 Aug 2026 and relayed; `sarvam.ai` is egress-blocked from
this container so it was not re-read here). The input on this leg is a client's own
business knowledge, in bulk, for every client we have. Gemini is used only once its
data-use attestation is recorded, and Azure is retained on an enterprise DPA with modified
abuse monitoring, which is the difference that decides it. This is the leg
`copilot_memory.py` runs on.

IDEMPOTENCY IS `kb_documents.gloss_state`, AND IT IS WHY THAT COLUMN EXISTS. `gloss IS
NULL` cannot distinguish "nobody has looked at this" from "looked at, English, owes
nothing", so a sweep keyed on it would re-pay a model call to reach the same "no" on every
tick forever. Each chunk is claimed with `FOR UPDATE SKIP LOCKED` inside the transaction
that writes its result, so an overlapping tick, an arq retry or a redeploy skips a row
another worker is holding rather than paying for it twice — and a crash mid-call rolls the
claim back, leaving the row `pending` for the next tick. The state transition and the
`usage_events` row commit together: a translation we paid for and did not record is money
off the books (hard rule 7), and a gloss stored without its state moved would be paid for
twice.

HARD RULE 6. Not one line here logs a chunk, a gloss, a source name or any client prose.
Ids, counts, states and a wire model name — and a provider's error body quotes the request,
which is why the provider branch logs `type(failure).__name__` and nothing else.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

import httpx
from arq import Retry
from calevate_shared.backoff import jittered_delay_s
from calevate_shared.business_frame import BUSINESS_FRAME
from calevate_shared.engine import keeps_default_temperature
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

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
from apps.api.crm.assist import ASSIST_FEATURE_KB_GLOSS
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.kb.gloss import (
    GLOSS_NOT_NEEDED,
    GLOSS_PENDING,
    GLOSS_READY,
    gloss_key,
    needs_gloss,
)
from apps.api.kb.service import refresh_projection_keys
from apps.workers import chat
from apps.workers.background_leg import BackgroundLeg, background_leg
from apps.workers.extraction import azure_credentials
from apps.workers.fleet_walk import WalkBudget, resumed_walk
from apps.workers.set_aside import (
    REFUSED_INPUT_SET_ASIDE,
    RefusalStreak,
    count_refusal,
    set_aside,
    set_aside_ids,
)

log = get_logger(__name__)

#: The minutes this sweep fires. Twice an hour, on minutes no other fleet-wide fan-out
#: uses — a property this comment used to argue by enumerating the register, which is how
#: it came to be wrong about `send_agent_knowledge_digests` (Monday 07:12). It is checked
#: instead now: `settings.WALK_SHAPES` declares each cron's fan-out beside its schedule and
#: `tests/job_registration_test.py` derives the collision check from it.
#: Twice an hour rather than hourly because this is INGESTION latency a
#: client can perceive at the review screen; the per-tick ceiling below is what bounds the
#: spend, so the cadence only decides how fast a backlog drains.
GLOSS_MINUTES: Final[frozenset[int]] = frozenset({12, 42})

#: THE FLEET-WIDE CEILING ON PAID CALLS PER TICK, across every tenant. Two ticks an hour
#: times this is the most translations this feature can buy in an hour. Deliberately
#: modest: a knowledge base is uploaded once and then rarely, so a backlog draining over a
#: few hours is invisible, whereas an unbounded fan-out over a table with a row per chunk
#: of every document every client has ever pasted is an incident.
MAX_CHUNKS_PER_TICK: Final = 60

#: Per tenant, so one account pasting a 200-page manual cannot consume the whole tick.
MAX_CHUNKS_PER_TENANT: Final = 20

#: Projection rows RE-KEYED per tenant per tick (`kb.service.refresh_projection_keys`).
#: A ceiling rather than "all of them" for `MAX_CHUNKS_PER_TICK`'s reason applied to a
#: statement instead of to a provider: this runs over every tenant holding knowledge, and an
#: UPDATE whose size is a client's whole corpus is the shape that turns a background tick
#: into a lock-held incident. Much larger than the gloss budget because the work is one
#: statement and no money — a tick can only make 60 keys stale, so 200 drains any backlog a
#: tick can create and still bounds the one-off catch-up over rows that predate the fix.
MAX_REKEY_ROWS_PER_TENANT: Final = 200

#: The output valve (`EXTRACTION_MAX_TOKENS`' shape). A chunk is at most
#: `kb.service.MAX_CHUNK_CHARS` (700) characters and its English rendering is asked to be
#: no longer, so this is roughly double what a compliant answer needs and can only fire on
#: a runaway.
GLOSS_MAX_TOKENS: Final = 320

#: What gets STORED, in characters. A token ceiling bounds the request; this bounds the
#: row, which is what retention, backups and any future embedding actually pay for. Sized
#: to `MAX_CHUNK_CHARS` with headroom for English being wordier than Telugu.
MAX_GLOSS_CHARS: Final = 900

#: Wall clock for one translation. Nobody is waiting; this exists so a hung provider costs
#: one slot of the tick rather than the tick.
GLOSS_TIMEOUT_S: Final = 30.0

#: The instruction. Deliberately narrow, and deliberately NOT "answer" or "summarise": the
#: output is a RETRIEVAL KEY, so what matters is that the nouns, numbers, days and names a
#: caller would ask about survive into English. A model that paraphrases prettily and drops
#: "Aarogyasri" or "8:30 pm" has produced better prose and a much worse key.
#:
#: "Do not add anything" is here for a reason that is not style: a gloss that invented a
#: fact would put that invention in the retrieval index for a client's own knowledge base,
#: findable by a question none of their approved text answers.
_SYSTEM_PROMPT: Final = (
    f"You translate a short passage of {BUSINESS_FRAME}'s knowledge into plain English. "
    "Keep every fact, number, time, day, price, brand name and person's name exactly as "
    "given; transliterate proper nouns rather than translating them. Do not add anything, "
    "do not explain, do not summarise, and do not comment on the text. Reply with the "
    "English translation and nothing else."
)

#: The claim. `FOR UPDATE ... SKIP LOCKED` is this repo's single-flight primitive
#: (`reliability/service.py`, `agents/reconciliation.py`) and it is here for the same
#: reason: two overlapping ticks must not both pay for the same chunk. `FOR UPDATE OF d`
#: and not a bare `FOR UPDATE`, because the join brings `kb_sources` along and locking a
#: client's source row for the length of a provider round trip would block their next
#: submission on our translation.
#:
#: `s.status <> 'rejected'` rather than `= 'approved'`. A gloss is wanted BEFORE approval so
#: the reviewer sees it on the preview screen, and it is wanted for an ARCHIVED source
#: because a rollback (FLOWS §7) makes an archived version live again by moving a pointer
#: rather than by re-ingesting it. Rejected is the one status certain never to be spoken.
#:
#: `:set_aside` leaves out chunks the provider refused (`workers/set_aside.py`): they stay
#: `pending`, and without it they would head every claim.
_CLAIM_SQL: Final = (
    "SELECT d.id, d.content FROM kb_documents d "
    "JOIN kb_sources s ON s.id = d.source_id "
    f"WHERE d.gloss_state = '{GLOSS_PENDING}' AND s.status <> 'rejected' "
    "AND NOT (d.id = ANY(CAST(:set_aside AS uuid[]))) "
    "ORDER BY d.id LIMIT :limit FOR UPDATE OF d SKIP LOCKED"
)

#: The `set_aside` name for chunks the provider refused to translate.
_SET_ASIDE_SWEEP: Final = "kb_gloss"

#: Refusals of one chunk after which it is closed out with no gloss. A `pending` chunk is
#: never embedded (`kb_embeddings._CLAIM_SQL` waits for the gloss), so a chunk the provider
#: always refuses would otherwise stay out of the dense arm for ever. Closed out as
#: `not_needed` — the gloss is a retrieval key and the chunk is still searchable by its own
#: words — rather than as a new state, which the `gloss_state_enum` CHECK does not allow.
MAX_GLOSS_REFUSALS: Final = 3

_MARK_SQL: Final = (
    "UPDATE kb_documents SET gloss = :gloss, gloss_model = :model, gloss_state = :state, "
    "updated_at = now() WHERE id = :id"
)


async def _gloss_one(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    chunk_id: UUID,
    content: str,
    chosen: BackgroundLeg,
) -> bool:
    """One chunk → a stored gloss, or a stored "nothing owed". True when a model was paid.

    THE FREE BRANCH COMES FIRST and it is most of the traffic: `needs_gloss` is a character
    count, so an English (or purely numeric) chunk is closed out for nothing. Only text in
    a script an agent speaks other than Latin reaches the provider — the asymmetry
    `kb/gloss.needs_gloss` argues, and the reason this feature is nearly free for an
    English-speaking account.
    """
    if not needs_gloss(content):
        await session.execute(
            text(_MARK_SQL),
            {"id": chunk_id, "gloss": None, "model": None, "state": GLOSS_NOT_NEEDED},
        )
        return False

    leg, model = chosen.leg, chosen.meter_model
    async with provider_health.watch("kb_gloss", chat.provider_of(leg), model=leg.wire_model):
        outcome, tier = await chosen.complete(
            [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            timeout_s=GLOSS_TIMEOUT_S,
            # 0: a translation has one right answer. Left out on a model whose vendor warns
            # a lowered temperature loops (`keeps_default_temperature`, D-786), as OCR does.
            temperature=None if keeps_default_temperature(leg.wire_model) else 0,
            max_tokens=GLOSS_MAX_TOKENS,
        )
    if outcome.finish_reason == "length":
        # The valve fired, so this run SPENT the ceiling. A truncated gloss is still a
        # usable retrieval key — unlike truncated JSON it does not fail to parse — so it is
        # kept, and this line is what tells an operator the cap is mis-sized.
        log.warning("kb_gloss_truncated", extra={"chunk_id": str(chunk_id)})

    rendered = (outcome.content or "").strip()
    gloss = gloss_key(content, rendered, max_chars=MAX_GLOSS_CHARS) if rendered else ""
    if gloss:
        await session.execute(
            text(_MARK_SQL),
            {"id": chunk_id, "gloss": gloss, "model": model, "state": GLOSS_READY},
        )
    else:
        # The provider answered and declined to say anything. Left `pending` deliberately:
        # the next tick asks again, which is the right response to an empty completion and
        # cheaper than a fourth state meaning "asked once, got nothing". Still metered
        # below — we paid for the turn whether or not it contained a sentence.
        log.warning("kb_gloss_empty", extra={"chunk_id": str(chunk_id)})

    # HARD RULE 7, in the SAME transaction as the state change above. A model call that
    # spent our credential is recorded. `usage is None` means the provider declined to
    # count, which is the one state D-140 refuses to invent a number for — so it alerts
    # (`crm/assist.meter_assist`'s stage and argument) rather than estimating from the
    # chunk length.
    if outcome.usage is not None:
        await record_ai_assist_usage(
            session,
            tenant_id=tenant_id,
            ref=new_assist_ref(),
            tokens_in=outcome.usage.prompt_tokens,
            tokens_out=outcome.usage.output_tokens,
            cached_tokens_in=outcome.usage.cached_tokens_in,
            # THE SETTING, NOT `leg.wire_model`. On Azure a model is served under a
            # DEPLOYMENT id the operator chose (D-410/D-417); `rates.llm_inr_per_ktok`
            # publishes no price for a deployment name and would raise, on an append-only
            # ledger row that could never afterwards be corrected.
            model=model,
            feature=ASSIST_FEATURE_KB_GLOSS,
            service_tier=tier,
        )
    else:
        alert(
            "CORE_LOGIC",
            "kb_gloss_unmeterable",
            detail=(
                "A knowledge gloss was paid for and the provider returned no usage block, "
                "so it could not be metered: this spend is invisible to the tenant's AI "
                "ceiling and to the platform brake. Nothing was estimated."
            ),
            tenant_id=str(tenant_id),
        )
    return True


async def _rekey_one_tenant(tenant_id: UUID) -> int:
    """Re-key this tenant's stale projection rows. Returns rows written; never raises.

    **ITS OWN TRANSACTION, AFTER THE GLOSS TRANSACTION HAS COMMITTED, AND THAT ORDER IS THE
    POINT.** Inside the gloss transaction a failure here would roll back glosses we had
    already PAID a provider for, and the next tick would buy the identical translations to
    reach the identical failure — the unbounded spend-and-forget loop `kb_embeddings`'
    price pre-flight exists to refuse. So the work we bought commits first and the derived
    key is rebuilt after, which is also why this may swallow.

    **WHAT IT MAY NOT DO IS SWALLOW SILENTLY.** A stale sparse key is invisible from every
    screen: retrieval keeps answering, one arm short, on exactly the cross-script questions
    this whole feature exists for. The publish path has a client in front of it and fails
    the publish loudly; a timer has nobody, so the alarm IS the report. It is `attention`
    and not a page because nothing is lost and the next tick tries the same rows again —
    the refresh is difference-driven, so a tick that failed leaves its work selectable.
    """
    try:
        async with tenant_session(tenant_id) as session:
            return await refresh_projection_keys(
                session, tenant_id=tenant_id, limit=MAX_REKEY_ROWS_PER_TENANT
            )
    except Exception as failure:
        alert(
            "CORE_LOGIC",
            "kb_gloss_rekey_failed",
            detail=(
                "an English gloss was stored but the retrieval projection's sparse key "
                "could not be rebuilt from it, so cross-script questions keep missing "
                "these chunks until a later tick succeeds"
            ),
            tenant_id=str(tenant_id),
            error=type(failure).__name__,
        )
        return 0


async def tenants_holding_knowledge() -> list[UUID]:
    """Every tenant that holds a knowledge source, from D-368's index.

    `retention_worklist` reason `kb_source` is written by a database trigger on
    `kb_sources`, so this is exact for every writer of that table including ones nobody has
    written yet. `kb_documents` is FORCE-RLS'd and an untenanted session sees zero rows of
    it; this table hands an untenanted reader tenant IDS and nothing else, which is the cost
    `retention._due_tenants` refused to pay by exempting a content table instead.

    A FUNCTION RATHER THAN FOUR LINES INSIDE THE TICK, so the tick's tenant LOOP can be
    driven over a known list in a test. The sweep is fleet-wide and its ceiling is per
    tick, so a suite that has left work in the database elsewhere would otherwise spend the
    budget before reaching the tenant under test — a failure that reads exactly like an
    idempotency defect and is not one.
    """
    async with untenanted_session() as session:
        return [
            UUID(str(row))
            for row in (
                await session.execute(
                    text(
                        "SELECT tenant_id FROM retention_worklist "
                        "WHERE reason = 'kb_source' ORDER BY tenant_id"
                    )
                )
            )
            .scalars()
            .all()
        ]


async def write_knowledge_glosses(ctx: dict[str, Any]) -> str:
    """Twice hourly. Give every pending knowledge chunk an English gloss, within a budget.

    THE TENANT LIST COMES FROM `retention_worklist`, reason `kb_source` — the index D-368
    already built for exactly this shape of question, kept current by a database trigger on
    `kb_sources`. `kb_documents` is FORCE-RLS'd, so an untenanted session sees zero rows of
    it; that table hands an untenanted reader tenant IDS and nothing else, which is the cost
    `retention._due_tenants` refused to pay by exempting a content table instead. No new
    reason and no new trigger are needed: a tenant holding a knowledge chunk holds a
    `kb_sources` row by construction.

    ISOLATED PER TENANT, for `distil_copilot_memories`' reason: one account's provider
    error or lock timeout must not end the tick for everyone behind it in the list. What
    DOES reach the retry ladder is a tick-wide failure — the worklist read — because
    retrying that is the only thing that could help.
    """
    chosen = background_leg(azure_credentials(), call="kb_gloss")
    if chosen is None:
        # Tolerant boot (BACKEND-PATTERNS §2): a deployment with no language credential runs
        # every other queue. Not an alert — it is a configuration state an operator already
        # sees at `/healthz/ready`, and alerting twice an hour on it is how an alert becomes
        # noise.
        log.info("kb_gloss_no_provider")
        return "no_provider"

    try:
        tenants = await tenants_holding_knowledge()
    except Exception as failure:
        attempt = job_try(ctx)
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=jittered_delay_s(attempt * 30)) from failure
        alert(
            "WORKER_TERMINAL",
            "kb_gloss_worklist_failed",
            detail="the knowledge gloss sweep could not read the retention worklist",
            error=type(failure).__name__,
        )
        raise

    async with untenanted_session() as session:
        brake = await platform_brake_tripped(session)
    if brake:
        # The platform brake pauses dashboard AI on our key for every account, and a gloss
        # is bought on that key. No chunk is claimed until it clears; the re-key below
        # still runs, since it calls no provider.
        log.warning("kb_gloss_brake_tripped")
    budget = 0 if brake else MAX_CHUNKS_PER_TICK
    translated = 0
    not_needed = 0
    rekeyed = 0
    failed = 0
    set_aside_chunks = await set_aside_ids(_SET_ASIDE_SWEEP)
    # Budgeted in TIME as well as in chunks, and resumed (`fleet_walk`): the re-key below
    # visits every tenant holding knowledge, and past `job_timeout` arq cancels the tick and
    # never retries it, so the newest tenants would never be re-keyed. A tenant past the
    # budget waits for the next tick, which starts after the last one reached.
    walk = WalkBudget()
    probed = 0
    async for tenant_id in resumed_walk("kb_gloss", tenants, walk):
        probed += 1
        # THE PAID HALF IS BUDGETED; THE RE-KEY BELOW IS NOT, AND THE LOOP NO LONGER BREAKS.
        # It used to `break` the moment the tick's translations were spent, which was right
        # while the only work here cost money. The re-key costs one statement and no
        # provider call, and it has to reach tenants this tick bought nothing for: a row
        # left stale by a publish that raced a gloss commit belongs to a tenant whose chunks
        # are all settled, so a budgeted loop would never look at it again. What it costs is
        # one short transaction per tenant holding knowledge, twice an hour.
        if budget > 0:
            refusals = RefusalStreak()
            try:
                async with tenant_session(tenant_id) as session:
                    # A gloss sends the account's own knowledge to a language-model
                    # provider, so it waits for the owner to turn Pip on, as embeddings do
                    # (D-952). Its chunks stay `pending` and are glossed on the first tick
                    # after; the re-key below still runs, since it calls no provider.
                    allowed = await account_content_may_reach_models(session, tenant_id=tenant_id)
                    rows = (
                        (
                            await session.execute(
                                text(_CLAIM_SQL),
                                {
                                    "limit": min(MAX_CHUNKS_PER_TENANT, budget),
                                    "set_aside": set_aside_chunks,
                                },
                            )
                        ).all()
                        if allowed
                        else []
                    )
                    for row in rows:
                        budget -= 1
                        # A SAVEPOINT PER CHUNK. Each gloss is paid for when the provider
                        # answers, and its state and `usage_events` rows must survive a
                        # LATER chunk's provider failure — which used to roll the whole
                        # tenant back, taking earlier paid glosses off the books (hard rule
                        # 7) to be bought again next tick. A transaction per chunk would do
                        # it too, but would re-claim a chunk `_gloss_one` leaves `pending`
                        # (an empty completion) in the same tick and pay for it again; one
                        # claim with savepoints asks each chunk at most once per tick.
                        try:
                            async with session.begin_nested():
                                paid = await _gloss_one(
                                    session,
                                    tenant_id=tenant_id,
                                    chunk_id=UUID(str(row[0])),
                                    content=str(row[1]),
                                    chosen=chosen,
                                )
                        except (httpx.HTTPError, TimeoutError) as failure:
                            # The provider, for THIS chunk. Its savepoint rolls back, so it
                            # and the unvisited chunks stay `pending` for the next tick —
                            # the correct response to a transient failure, at a cost of
                            # thirty minutes — while what was already paid for commits.
                            log.warning(
                                "kb_gloss_provider_failed",
                                extra={
                                    "tenant_id": str(tenant_id),
                                    "chunk_id": str(row[0]),
                                    "error": type(failure).__name__,
                                },
                            )
                            if not chat.refused_this_input(failure):
                                break
                            refused_times = await count_refusal(_SET_ASIDE_SWEEP, str(row[0]))
                            if refused_times >= MAX_GLOSS_REFUSALS:
                                await session.execute(
                                    text(_MARK_SQL),
                                    {
                                        "id": row[0],
                                        "gloss": None,
                                        "model": None,
                                        "state": GLOSS_NOT_NEEDED,
                                    },
                                )
                                log.warning(
                                    "kb_gloss_given_up",
                                    extra={"tenant_id": str(tenant_id), "chunk_id": str(row[0])},
                                )
                            else:
                                # A refusal of THIS text is asked again only after a while,
                                # so it cannot head every claim and starve the chunks
                                # behind it.
                                await set_aside(
                                    _SET_ASIDE_SWEEP,
                                    [str(row[0])],
                                    for_=REFUSED_INPUT_SET_ASIDE,
                                )
                            if refusals.refused():
                                break
                            continue
                        refusals.answered()
                        if paid:
                            translated += 1
                        else:
                            not_needed += 1
            except Exception:
                # Isolated so one tenant cannot end the tick for the rest, and counted so a
                # failure that repeats every tick (a row that always crashes) still alarms.
                log.exception("kb_gloss_tenant_failed", extra={"tenant_id": str(tenant_id)})
                failed += 1

        # ONE RE-KEY PER TENANT, NOT ONE PER DOCUMENT. Every chunk this tick glossed for
        # this tenant is already committed, and the statement selects by DIFFERENCE, so a
        # single call covers every source and every agent the tenant has — where a
        # per-document call would recompute the same tenant's candidate set up to twenty
        # times a tick to write the same rows. It runs whether or not this tick glossed
        # anything here, for the reason above.
        rekeyed += await _rekey_one_tenant(tenant_id)

    unreached = len(tenants) - probed
    if failed or unreached:
        alert(
            "WORKER_TERMINAL",
            "kb_gloss_sweep_incomplete",
            detail=(
                f"{failed} of {len(tenants)} tenant(s) failed the knowledge gloss sweep and "
                f"{unreached} were not reached inside its time budget; their chunks stay "
                "pending and the sweep runs again in thirty minutes, after the last one reached"
            ),
        )
    log.info(
        "kb_gloss_tick",
        extra={
            "tenants": len(tenants),
            "unreached": unreached,
            "translated": translated,
            "not_needed": not_needed,
            "rekeyed": rekeyed,
            "budget_left": budget,
        },
    )
    return f"translated={translated} not_needed={not_needed} rekeyed={rekeyed}"


__all__ = [
    "GLOSS_MAX_TOKENS",
    "GLOSS_MINUTES",
    "MAX_CHUNKS_PER_TENANT",
    "MAX_CHUNKS_PER_TICK",
    "MAX_GLOSS_CHARS",
    "MAX_GLOSS_REFUSALS",
    "MAX_REKEY_ROWS_PER_TENANT",
    "tenants_holding_knowledge",
    "write_knowledge_glosses",
]
