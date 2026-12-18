# AGENTS.md

Guidance for AI coding agents (Codex, Cursor, Copilot, Claude Code, etc.) working in the
WHYB Voice monorepo. `CLAUDE.md` contains the same rules with extra detail; `docs/` is the
authoritative blueprint. Precedence: docs/ > AGENTS.md/CLAUDE.md > code comments.

## The engine

Clients get AI phone agents (inbound receptionist + outbound campaigns). What carries their calls is
the **engine**, and `ENGINE` is an operator's console setting: `bolna`, `pipecat` or `fake` (tests
only). **Production runs on our own call loop** (`pipecat`, `apps/voice-worker` on Pipecat) **with
Plivo as the carrier** (D-1125, founder, 10 Dec 2026). **Bolna is the backup engine**: built, tested
and kept ready, so an operator can switch to it (Ops, Switch engine), and the switch either way must
break nothing (D-1097). The engine before them was removed end to end by D-1124: its old calls,
transcripts, copied recordings, bills and leads stay readable from our own database, and nothing calls
it. What only a real account can prove is OPERATIONS §2's E-series.

| | `pipecat` (production) | `bolna` (backup) |
|---|---|---|
| Runs the call | `apps/voice-worker`, on Plivo (`Settings.carrier`, Exotel where Plivo cannot serve a client): a paying client's numbers in its own sub-account, trial test calls from our shared number; on Pipecat Cloud in Mumbai (D-1133), or our server | Bolna, on its numbers or our carrier account |
| **Clear** | Sarvam hears and speaks, our Gemini answers | The same |
| **Studio** | Sarvam hears, our Gemini answers, our Cartesia speaks | The same |
| Knowledge in a call | Our own store, by a lookup tool | The same |
| Set up by | `runbooks/carriers.md`, `runbooks/voice-worker.md` | `runbooks/bolna.md` |

`docs/ENGINE-PARITY.md` lists, feature by feature, what works on each engine and what is absent.

On every engine:

- **An existing object goes back to the engine that made it.** Handles read `bolna:<id>` and
  `pipecat:<tenant>:<id>`; `fake`'s carry no name (`engine_scope.py`). Use `get_engine()` for NEW
  work only, and `engine_for(handle)` for anything we already hold. A stored handle with neither
  prefix, outside a `fake` deployment, belongs to the retired engine (D-1124): it resolves to no adapter
  (`engine_scope.is_retired_handle`; `engine_for` returns `None`), so code that would hang up, read,
  publish over, release or delete through a vendor skips it and leaves or closes the record in our
  own books, never raising at a user.
- **An operator attests what a minute costs us**, never a constant. Both engines run on our own keys
  (`whyb_shared.config.OWN_KEY_ENGINES`): a minute is attested per rung
  (`billing/engine_minutes.py`), beside the vendors' published parts (`billing/own_stack_costs.py`);
  Gemini tokens and Cartesia characters are metered apart.
- **One Plivo sub-account per paying client (D-1126, founder 11 Dec 2026)**, Plivo's documented
  reseller path. The sub-account holds only telephony: the client's numbers, its KYC (compliance)
  application, its own `calevate-calls` answering application and its call records, all made and
  bought with OUR main credentials. Everything else (agents, prompts, knowledge, contacts, DNC,
  calls, recordings, keys, voices) lives in our database under RLS and runs on our own loop. There
  is one balance: Plivo charges every sub-account's calls to the main account. A client becomes
  paid at its first credited payment (`billing/first_payment.on_payment_credited`: a top-up or a
  recorded bank transfer of at least the minimum, an operator conversion, a convert-to-paid; never
  a goodwill grant), and its sub-account is made then. A free trial never gets one: its test calls
  ring from our shared trial number on the main account (D-697, D-1020). Closing a client releases
  its numbers, deletes its compliance application, then deletes the sub-account. Set-up and checks:
  `runbooks/carriers.md`.
- **Knowledge belongs to the client** and every agent of that client carries it (D-689).
- **Outbound needs no DLT** (D-692): a verified KYC record (manual review or DigiLocker, Aadhaar or
  PAN) and an accepted no-cold-calls pledge. Inbound is never gated.
- **Clients never clone**; they pick and preview voices the admin added and enabled.
- **Client-facing text names no provider** (D-679). Clients see only Clear and Studio.
- **A push to `production` IS a release** (D-990, D-991): the VPS runner deploys it at once,
  without waiting for CI, so never push there without the founder's say-so for that push.
- A bad release is rolled back by redeploying the previous image, and a bad engine by switching back
  (`runbooks/engine-switch.md`).

## Project

Multi-tenant AI voice-agent SaaS (India, Telugu-first). Outside the
call, two language legs are ours: **dashboard AI** on **our Gemini first** (D-899), then
**Azure OpenAI in East US 2** where configured (`AZURE_LOCATION`, `eastus2`; default
`AZURE_OPENAI_DEFAULT_MODEL`, `gpt-4o-mini`), then the Sarvam standby, under
D-127's redaction rules (Pip excepted once the account owner turns it on, D-788: its primary
model then receives what is typed, attached and read unmasked; the standby stays masked); and
the **first post-call extraction on Sarvam, permanently**,
because it reads the raw transcript (`GEMINI_EXTRACTION_DEFAULT is False`). What a client
may pick is `agents/llm_models.offerable_models()` — selectable AND credentialled AND priced
— never a constant; a catalogue price has no path to `unit_cost_paid` (hard rule 7 is
structural), and every `gemini-3.*` stays refused because its Flash models cannot fully turn
thinking off, so a turn can return no content.

Two things a new agent must not overstate. **(a) There is no India residency claim on any
language leg.** `<resource>.openai.azure.com` names no region, so the guard proves only that
one constant spells it and no endpoint is built outside `azure_openai_base_url()`; the
resource's region and its **Regional-not-Global** deployment type are attested by a human
(OPERATIONS §2 gates 20 and 20c). **(b) Sarvam is an Indian company, which is not a residency
claim.** Its privacy policy says personal data *"may be transferred to and processed in
countries outside India"*, and its ToS v2.0 (eff. 29 Jul 2026) s.17.5 permits training on
Inputs/Outputs, displaceable only by a signed order form (s.6.2) — we have none, so the
client-facing no-training promise is narrowed to OUR conduct. VENDOR-PUBLISHED, read by the
founder 27 Aug 2026 and relayed; `sarvam.ai` is egress-blocked from this container.

Our code: admin console, client dashboards, schema-driven extraction + mini-CRM, knowledge
bases (`kb_chunks` + pgvector in our own Postgres for the dashboard copilot, the CRM and, through
`search_knowledge`, the calls on either engine; D-502, D-1097), metering/billing, TRAI/DLT/DPDP compliance, and
the call loop and the engine adapters. Stack: FastAPI + Python 3.12, Next.js 15 + TypeScript, Postgres 16 (RLS;
pgvector — an extension, not a deployable), Redis + ARQ, first-party auth (two realms —
reaffirmed D-37). Hosting is a general-purpose VPS, Hostinger India (D-25, D-180), set up
by hand; `vps-deploy.sh` installs the nginx templates in `infra/`, and the Terraform there has never
been applied.

## Setup & commands

```
docker compose up -d          # pg16+pgvector, redis, minio
uv sync --all-packages        # python deps (uv only; no pip/poetry). --all-packages
                              # installs every workspace member; every `uv sync` in
                              # `.github/workflows/ci.yml` uses this form, and
                              # `tests/guardrail_audit_test.py` requires it of each.
uv run alembic upgrade head
uv run python -m scripts.seed
pnpm install && pnpm -C apps/web dev
```

Checks that must pass before any commit:
```
uv run ruff check . && uv run ruff format --check .
uv run mypy apps packages     # strict. NOT `mypy .` — two conftest.py files collide
                              # under module resolution and it stops before checking
                              # anything. Needs `--group errors` synced first, or
                              # sentry-sdk is missing and observability.py is checked
                              # against Any (Makefile `types:`, and the comment above
                              # the `uv sync` step of ci.yml's `types` job). By job
                              # name, not a line: this said `ci.yml:404`, a
                              # deploy-preflight guardrail.
uv run pytest                 # includes RLS + engine-conformance suites
make guardrails               # executable governance (ENGINEERING-PRACTICES §2)
make web-check                # frontend: typecheck + lint + vitest + browser axe gate (D-53).
                              # The last one serves the app and runs axe in real Chromium
                              # over every public page in both palettes — the contrast
                              # rules jsdom cannot run. It FAILS on a missing browser
                              # rather than skipping; CI installs it with
                              # `playwright-core install --with-deps chromium`.
```

## Structure

- `apps/web` — Next.js; `/admin` and `/c/<slug>` route trees; separate first-party
  session modules (`lib/authn/`, D-177) that share no logic; typed
  API client via `pnpm -C apps/web gen:api` (never hand-write fetchers).
- `apps/api` — modular monolith; modules own their tables; no cross-module SQL.
- `apps/voice-runtime` — latency-critical: the engine's webhooks and the phone carriers'
  callbacks. Each is checked by the secret in the address we gave and read back before it is
  believed; Plivo alone also signs, and its signature is checked too; ack <500ms, defer to workers; deployed independently. In-call
  actions and caller lookups land
  on the api at `/v1/worker/engine-actions/**` and `/v1/worker/engine-lookups/**`.
- `apps/workers` — ARQ jobs; idempotent, keyed by call_id; **3 attempts total** (i.e. 2
  retries — `WORKER_MAX_TRIES`; outbound deliveries wait 30s then 120s) + DLQ. A job
  earns a retry only by raising `arq.Retry`; a plain `raise` is terminal.
- `packages/shared` — Pydantic models, VoiceEngine Protocol, normalized events. An agent
  never reveals its instructions (D-674): `whyb_shared.engine.CONFIDENTIALITY_RULE` is
  composed into every engine prompt and verified at publish
  (`CONFIDENTIALITY_MARKER`) and by the drift sweep like the truthful-answer block, so an
  agent published before D-674 reads as drift until republished (SECURITY-COMPLIANCE §6.1,
  PROMPT-GUIDE §1.6).

## Non-negotiable rules

1. Every tenant table: `tenant_id` + forced Postgres RLS in the SAME migration + a
   cross-tenant zero-rows test. Never bypass RLS; never use the admin role in app paths.
2. Vendor SDKs/payloads only inside `apps/api/engine/` and its voice-runtime twin. All other
   code uses normalized models. Every adapter must pass the `engine_conformance` tests.
3. Every table in `apps/api/db/registry.APPEND_ONLY_TABLES`: INSERT-only. Corrections are
   compensating entries. Named, not copied — this rule shipped listing three and the set
   has more than doubled; `check_ledger_immutability` reads the constant.
4. Compliance: an agent ALWAYS answers truthfully when asked whether it is an AI or
   whether the call is recorded — server-composed, appended to every prompt, verified
   against the engine, unreachable from any column or script. What it VOLUNTEERS at the
   start of a call is two switches of the client account, one AI and one recording switch
   for every call of the client, inbound and outbound (D-1021; two because, D-163, AI
   disclosure and recording notice are separate obligations under separate regimes); the
   words follow the call's direction. A notice switched on is said in the
   agent's own opening line, in its own words (D-971, founder, 5 Nov 2026: "When an opening
   is saved, Pip weaves the notices into that agent's own opening line in its own words,
   which the engine then speaks"); until Pip has rewritten the line the stored sentence is
   said beside it, and the read-back and dial gate check the meaning, not fixed words. Both
   sentences stay NOT NULL and non-blank on the row as that fallback, and the dial gate
   still refuses an agent with no AI sentence. Nothing about caller memory is said on calls
   (D-971).
   Campaign launch always goes through the compliance gate — no test bypasses;
   transcripts serialize as redacted by default; raw text requires role check +
   audit_log write.
5. No PII (phones, transcript text, extraction data) in logs or traces; ids only.
6. Money = NUMERIC INR. Time = timestamptz (an absolute instant); IST (`Asia/Kolkata`) is the
   standard time for everything shown, logged, scheduled or bucketed by day/week/month
   (D-709) — always name the zone; app DB sessions run UTC so Python holds UTC-aware instants.
   Phone = E.164. IDs = uuid_v7.
7. Migrations reversible; column removal is two-step across releases.
8. Don't add: a SEPARATE vector service (managed or self-hosted), brokers, a second backend
   language, new deployables — those need a decision-log entry in `docs/ROADMAP.md §6` first.
   ⚠ D-502 reversed the older "no pgvector" reading: an extension in the Postgres we already
   run, back up and drill adds no deployable, no backup unit and no vendor. A second database
   still does.

## Tempo: there is no later

This repository was built from nothing in about a week of continuous work and is still
being built that way. **There is no next sprint and no backlog.** Plan in hours.

- **If it can be done now, do it now.** Do not file a finding you can fix. The only
  things that legitimately wait are those needing something OUTSIDE this repo — a legal
  entity, a DLT registration, a vendor account, a signed commercial term. Name which.
- **"Ours" vs "not ours" is the only scheduling distinction.** An engineering task has no
  timeline; an external blocker has a real one and cannot be coded around.
- **Do not narrate schedules** — no "this week", no "a future milestone". A deferral is a
  decision-log entry naming what closes it, or it is not a deferral.
- **Finish the seam.** Half-wired is a defect shipped, not progress deferred.
- This licenses no shortcuts. The pace has held because nothing has had to be redone.

## Quality bar: write it the way the industry writes it

Working is the floor, not the target — this is multi-tenant SaaS holding other
businesses' customer data under Indian telecom and privacy law.

- Know the established pattern, then beat it if you can. The widely-used one is the
  DEFAULT, not a ceiling: reach for it when you have no reason to do better, invent when
  you do — but know the standard and why it exists before departing, say what the
  departure buys, and hold the invention to a higher bar (at least as correct under
  failure, no harder for the next reader, covered by a test that fails if it regresses).
  Nothing may break to accommodate it.
- One way per problem: follow this repo's existing solution or REPLACE it, moving the old
  callers in the same change. Two ways of doing one thing is where drift starts.
- **Search the web whenever you are not certain, and you are less certain than you feel.**
  Training cutoffs go stale: library APIs, security guidance, framework idioms and
  regulatory detail all move. Search before using an unfamiliar library (or a familiar
  one's unfamiliar corner), writing anything security- or crypto-shaped, implementing a
  spec (RFC, webhook signature, OAuth, payment callback, DLT/TRAI, DPDP), choosing between
  two plausible designs, or writing version-sensitive code (SQLAlchemy 2.0, Pydantic v2,
  Next.js 15 App Router, arq, alembic). Cite what you found in the comment or commit body
  so the next reader inherits the evidence, not just the conclusion.
- Vendor and regulator claims are verified or marked as assumptions — never silent premises.
- Name things for what they hold; put the WHY in the comment, since the what is in the code.
  Recording the rejected alternative is worth more than restating the line.
- Errors are part of the interface: an actionable message where a user can reach it, an
  actionable log line where only an operator can. Never swallow an exception to look green.
- Leave no half-wired feature — an unmounted route, an unregistered job, an unread column
  or an unapplied migration is a defect that looks like progress.
- Concurrency, money and time are where sloppiness gets expensive: CAS or a lock over
  read-then-write, NUMERIC over float, aware instants over naive ones.

## Testing expectations

- pytest for api/workers/voice-runtime; new tenant tables ⇒ RLS test; adapter changes ⇒
  conformance suite; extraction changes ⇒ golden-transcript fixtures under
  `apps/workers/tests/fixtures/transcripts/`.
- Voice-agent behavior changes (prompts, tools, KB logic) ⇒ run the regression harness
  (`uv run python -m scripts.eval --client=<slug>`) and attach the report to
  the PR.

### The coverage ratchet gates every push (CLAUDE.md hard rule 10)

Before pushing anything, from EMPTY STORES, in this order:

```
make db-reset          # drop, migrate, seed — `upgrade head` alone leaves reserved_slugs empty
make redis-reset       # flush AND rewrite the snapshot
make coverage-ratchet  # THE ONLY invocation
```

Where the serial run does not fit (it takes hours, and a job limit kills it), the
equivalent invocation is `make db-reset && make coverage-ratchet-sharded SHARDS=4`
(D-1099): the same measuring command per shard, each with its own clone of the database
and its own empty Redis db (`REDIS_DBS=`; never 0), combined and scored by the same
checker against the same baseline. A crashed, killed, empty or partial shard set is a
REFUSAL. Everything below applies to it unchanged.

**Run the make target, not a pytest you typed yourself.** This section used to print
`uv run pytest tests packages -q` followed by the checker, and that pair is the trap, not
the recipe: a plain pytest produces NO coverage data and does not load the
`-p scripts.check_coverage_ratchet` plugin that records which tests passed. The checker
then falls back to whatever `.coverage` artifact is lying around from an earlier run and
scores THAT — reporting failures from a run you did not do, on code it never executed.
CLAUDE.md hard rule 10 was corrected after this caught its own author twice; this mirror
was not, until now.

**Read the exit status of `make`, not of the line after it.** `make coverage-ratchet; echo
"EXIT=$?"` reports the status of the ECHO, so a run killed at 7% by an OOM or a container
restart surfaces as exit 0 and reads exactly like a pass. Output with no `COVERAGE
RATCHET:` line in it is NOT RUN, never OK.

It scores the run it is handed, so a suite that did not pass makes it **REFUSE TO SCORE**
and exit 2 — CI goes red on work that may be entirely fine. "REFUSED TO SCORE" names a
failing TEST, not a coverage shortfall, and the fix is that test.

Three causes are not your change: a dirty or stale store (`alembic heads` must print ONE
head), CPU contention (a failure that passes standalone is contention — say so rather than
"fixing" it), and a real vendor key in `.env` reaching `os.environ` (`tests/conftest.
_no_ambient_credentials` strips the known ones; a new vendor variable must be added there,
derived rather than retyped).

**Never edit `tests/fixtures/coverage_baseline.json` to quiet it.** It is an equality gate
that only shrinks, so a hand-widened baseline makes the next person's PR fail instead of
yours. CLAUDE.md hard rule 10 carries the full argument.

## PR conventions

Small vertical slices aligned to `docs/ROADMAP.md` milestones. PR description links the
doc section it implements. Auth/billing/compliance code is reviewed before it merges,
against the hard rules of `CLAUDE.md`. Terraform changes include `plan` output.

## Domain terms

tenant (client business) · agent (configured voice AI) · engine (voice runtime `ENGINE` selects; our own call loop in production, Bolna the backup) · Clear/Studio (the two voice rungs) ·
extraction schema (per-agent fields → CRM columns) · T0–T4 (RAG latency tiers) ·
PE/TM (DLT: client is Principal Entity, WHYB Voice is Telemarketer) · 140/160-series
(promotional vs service numbers) · compliance gate · big red switch (global outbound halt).
