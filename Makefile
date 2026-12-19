.DEFAULT_GOAL := help
# EVERY target is phony — none of them produces a file of its own name. `guardrails`
# was missing from this list, which meant a stray file or directory named `guardrails`
# in the repo root would make `make guardrails` print "nothing to be done" and exit 0:
# the CI gate reporting success without running a single check.
.PHONY: help dev dev-otp up down check lint lint-check types test db-reset redis-reset seed-dev eval eval-ci \
        copilot-eval register-eval qa-report qa-report-publish \
        gen-api conformance smoke guardrails web-check legal-hashes coverage-ratchet \
        coverage-ratchet-accept coverage-ratchet-sharded

# `check` fans out to prerequisites that share one database and one working tree.
# Under `make -j` they would interleave — guardrails reading a schema another target
# is migrating — and the failure would be unreproducible. Order is part of the gate.
.NOTPARALLEL:

# Every line is single-quoted: `(CI gate)` unquoted is a shell syntax error, which
# made the DEFAULT goal — plain `make` — exit 2 instead of printing this list.
help:  ## List targets
	@echo 'WHYB Voice targets:'
	@echo '  make up          - start postgres+pgvector, redis, minio'
	@echo '  make down        - stop local infra'
	@echo '  make dev         - run every service'
	@echo '  make lint        - ruff check --fix + format; rewrites files'
	@echo '  make check       - lint-check, mypy, pytest+ratchet, guardrails, eval, web [CI gate]'
	@echo '  make web-check   - frontend typecheck + vitest + browser axe gate'
	@echo '  make legal-hashes - print each legal document'"'"'s operative-text hash (paste into versions.ts)'
	@echo '  make db-reset    - drop, migrate, seed'
	@echo '  make redis-reset - flush the suite'"'"'s Redis db AND its snapshot'
	@echo '  make seed-dev    - LOCAL ONLY: demo tenant + login credentials for both panels'
	@echo '  make eval CLIENT=slug - regression harness (core5)'
	@echo '  make qa-report CLIENT=slug VERTICAL=clinic - client-facing QA report'
	@echo '  make qa-report-publish CLIENT=slug VERTICAL=clinic - same, stored for their Quality screen'
	@echo '  make gen-api     - OpenAPI snapshot -> typed TS client'
	@echo '  make guardrails  - executable governance (D-29)'
	@echo '  make coverage-ratchet - suite under coverage + the per-surface ratchet [CI gate]'
	@echo '  make coverage-ratchet-sharded [SHARDS=4] [REDIS_DBS=15,14,..] - the same gate in concurrent shards'
	@echo '  make conformance - both engine adapters'
	@echo '  make restore-drill [SABOTAGE=kind] - local half of the backup/restore drill'

up:  ## Local infra
	docker compose up -d

down:
	docker compose down

## Two workers, as in compose.prod.yml: the second reads the slow-job queue (document reads,
## test runs, AI copy), which nothing else does. voice-runtime uses --app-dir because its directory is
## hyphenated (not importable as a module path); see README note.
dev:
	uv run uvicorn apps.api.main:app --reload --port 8000 & \
	uv run python -m uvicorn main:app --reload --port 8100 --app-dir apps/voice-runtime & \
	uv run arq apps.workers.settings.WorkerSettings & \
	uv run arq apps.workers.settings.BulkWorkerSettings & \
	pnpm -C apps/web dev

## The one command to start working: heals the stack, then runs it quietly.
##
## Same services as `dev:`, but it first brings the compose stack up (waiting
## for the ports to answer, not just for `up -d` to return), migrates to head and
## seeds — all additive, never destructive; `db-reset` remains the one that drops.
## Then the terminal prints ONLY the emailed auth codes.
##
## `make dev`'s `&`-chained pipeline does not run on Windows at all, and drowns the one
## string a developer cannot get any other way: the six-digit code (D-170/D-409 — it is
## stored only as a keyed hash, so the message body is the sole copy). This starts the
## same services, prints codes and single-use links as they are sent, and stays
## quiet otherwise — except about a service that dies, which it reports with its last
## output. `--verbose` passes everything through. Not an MFA bypass: it reads a log line
## the local-only ConsoleTransport already writes.
##
## COMMENTS AT COLUMN 0, NOT INSIDE THE RECIPE. A `#` line indented with a TAB is part of
## the recipe and make hands it to the shell — harmless under `sh`, and on Windows
## `cmd.exe` answers "'#' is not recognized as an internal or external command" and the
## target fails before running anything. Every explanatory line here therefore sits
## outside the recipe, which is what `dev:` above already does.
dev-otp:
	uv run python -m scripts.dev

lint:  ## Fix in place — the dev loop
	uv run ruff check --fix .
	uv run ruff format .

lint-check:  ## Exactly what CI runs: report, never rewrite
	# `make check` uses this rather than `lint`: a gate that silently fixes the tree
	# passes locally and then fails in CI on the code that was actually committed.
	uv run ruff check .
	uv run ruff format --check .

types:
	# `apps packages`, not `.` — two conftest.py files with no package __init__
	# collide under mypy's module resolution, and it stops before checking anything.
	# This is the exact invocation CI runs.
	uv run mypy apps packages

test:
	uv run pytest

## D-29's `coverage:ratchet`. ONE suite run, instrumented — not a second suite on top
## of `make test`, which is what "must not double the suite" rules out. `make check`
## calls this INSTEAD OF `test` for that reason; plain `make test` stays uninstrumented
## because the loop a developer runs fifty times a day should not pay for a gate that
## only has to be right once per push.
##
## `-p scripts.check_coverage_ratchet` loads the gate's own pytest plugin, which records
## what the suite did — outcomes, deselection, whether Postgres and Redis were up, and
## whether EITHER still held data from an earlier run — into `.coverage-run.json`. The
## gate REFUSES to score (exit 2) a run that manifest cannot vouch for, instead of turning
## a partial or differently-seeded run into a fictional regression. Without the flag there
## is no manifest and the gate refuses, which is the intended failure: a measurement whose
## provenance is unknown is not a measurement this repo scores.
coverage-ratchet:  ## Full suite under coverage, then the per-surface ratchet [CI gate]
	# `python -m coverage`, not the `coverage.exe` launcher: Windows antivirus quarantines
	# uv's script launchers mid-run as self-running droppers, which kills the suite.
	uv run python -m coverage run -m pytest -q -p scripts.check_coverage_ratchet
	uv run python -m scripts.check_coverage_ratchet

# The same gate where the serial run outlives the machine's job limit (D-1099). Each shard
# gets its own clone of the DATABASE_URL database (so `make db-reset` first) and its own
# empty Redis db; the checker refuses a shard set that is not provably the whole suite.
SHARDS ?= 4
REDIS_DBS ?=
coverage-ratchet-sharded:  ## The coverage ratchet run as SHARDS concurrent processes
	uv run python -m scripts.ratchet_shards --shards $(SHARDS) --redis-dbs "$(REDIS_DBS)"

coverage-ratchet-accept:  ## Lock in an improvement: rewrite the baseline (shrink-only)
	# The ONLY writer of tests/fixtures/coverage_baseline.json. It refuses to raise a
	# budget without a RAISED_BUDGETS waiver in the script, so this command can lock in
	# progress and can never quietly forgive a regression.
	#
	# START FROM EMPTY STORES: `make db-reset` AND `make redis-reset`. Not a bare
	# `redis-cli flushdb` — that leaves `dump.rdb` holding the pre-flush keys, and the
	# next redis restart puts them back. What those two stores HOLD
	# changes which branches the suite executes — leftover tenants send the dispatch
	# tick down another path, and a warm cache deletes a read-through fallback from the
	# measurement entirely (`loadshed.get_platform_status` queries Postgres only on a
	# MISS) — and this gate is an equality, so
	# the difference lands as a failure on somebody else's PR. That is not hypothetical:
	# it happened twice, both times "fixed" by copying CI's number back into the fixture.
	#
	# A comment was the whole defence, which is why it failed twice: a rule enforced by a
	# comment is enforced by whoever read it last. It is executable now — the plugin
	# loaded below records the pre-suite state of both stores, and `--update-baseline`
	# REFUSES to write from a run that did not start empty. Neither reset is wired as a
	# prerequisite: a target that silently drops a developer's data is worse than one
	# that stops and says exactly what to run.
	uv run python -m coverage run -m pytest -q -p scripts.check_coverage_ratchet
	uv run python -m scripts.check_coverage_ratchet --update-baseline

smoke:  ## tenant -> agent -> signed webhook -> lead with extraction
	uv run pytest -m smoke

# `coverage-ratchet` stands where `test` used to: it RUNS the suite (once, instrumented)
# and then scores it, exactly as CI does. Listing `test` as well would run the suite
# twice for one gate.
check: lint-check types coverage-ratchet guardrails eval-ci web-check  ## Full CI gate (mirrors .github/workflows/ci.yml)

web-check:  ## Frontend gate: typecheck, lint, vitest, browser axe (CI adds `next build`)
	# Cheapest answer first, same order as the backend half of this gate. The SUITE is
	# the part `tsc` cannot give: the frontend carries fail-closed defaults,
	# server-authoritative verdicts (`is_verified`/`messageable`/`held`) and
	# money-as-string rules, and every one of them type-checks perfectly while being
	# wrong. `next build` is left to CI — it is the slowest check here and it catches a
	# different class of thing (route/bundle validity), so paying for it in the dev loop
	# buys nothing this target does not already have.
	#
	# THE FOURTH LINE IS THE ONE THE OTHER THREE STRUCTURALLY CANNOT BE: colour. The
	# vitest suite runs under jsdom, which implements no layout and resolves no computed
	# background, so `tests/a11y.ts` DISABLES axe's `color-contrast` rule — correctly, and
	# it says so. `tests/contrastTokens.test.ts` covers the palette token-on-token, and a
	# token on a TRANSLUCENT ground (`bg-brand-soft/30`) composites to a colour that is in
	# no token at all. A real browser found SEVEN live WCAG 1.4.3 AA failures on the public
	# site that every gate above reported green on, the worst at 1.04:1 — and two more on
	# the sign-in screens the day this line was added. `test:a11y-browser` serves the app,
	# drives Chromium and runs axe over 13 pages x 2 viewports x 2 palettes.
	#
	# It costs ~93s on top of this target's ~180s, and it does NOT pay `next build`'s price
	# to do it: it serves with `next dev`, having MEASURED that the two produce identical
	# axe verdicts (same violations, same nodes, same ratios) for 22s less. Build mode is
	# one env var away — `WHYB_A11Y_SERVER=build` — for whoever wants to re-check that.
	#
	# It never skips. A missing browser, a dead server, a 404, an empty page list or a scan
	# that did not actually run the contrast rule all FAIL, loudly and by name; a browser
	# gate whose absence reads as a pass is worse than no gate at all. `tests/browser/
	# gate.ts` argues that at length.
	pnpm -C apps/web typecheck
	pnpm -C apps/web lint
	pnpm -C apps/web test
	pnpm -C apps/web test:a11y-browser

## THE HASH A NEW LEGAL REVISION HAS TO CARRY, printed for a person to paste.
##
## `apps/web/src/lib/legal/versions.ts` records, beside every revision, a hash of the
## document's operative text as at that revision — the half `scripts/check_docs_drift.py`
## admits it cannot check, because an acceptance row naming "Terms revision 6" is worth
## what it says only while revision 6 still says what it said. The guard is
## `apps/web/tests/legalContentHash.test.ts` (it runs in `make web-check` and in CI with
## the rest of the suite) and it fails BOTH ways: words that moved with no new revision,
## and a new revision whose words did not move.
##
## THIS TARGET WRITES NOTHING, deliberately. It prints slug, revision and hash; the value
## is typed into `versions.ts` by the person appending the revision, in the same edit that
## appends it there and in `apps/api/legal/catalogue.py`, with `material` decided. A gate
## that could refresh its own evidence would be green by construction — the property
## `scripts/check_drill_freshness.py` is built around and the reason this is a printer.
legal-hashes:  ## Print the operative-text hash of each legal document (paste, never patch)
	pnpm -C apps/web legal:hashes

db-reset:
	# DROP SCHEMA, not `alembic downgrade base` (D-207, scripts/db_reset.py). A downgrade
	# undoes revisions in order, so the DATA a developer's database holds can refuse it —
	# `b3d9f6a2c815` re-imposes NOT NULL on `admin_users.clerk_user_id`, which the first
	# -party operator `scripts/bootstrap_admin.py` creates violates. It then stops
	# MID-CHAIN, leaving `alembic_version` disagreeing with the schema, which is the state
	# the shared development database was found in and could not migrate out of.
	uv run python -m scripts.db_reset
	uv run alembic upgrade head
	uv run python -m scripts.seed

redis-reset:  ## Empty the Redis db the suite reads — AND its snapshot [pair with db-reset]
	# `redis-cli flushdb` is NOT this, and believing it was cost a REFUSED-TO-SCORE.
	# FLUSHDB empties the live dataset and leaves `dump.rdb` alone; a redis started from
	# the repo root reloads that file at boot, so "flush, restart, run the gate" hands the
	# suite back every key the flush removed. scripts/redis_reset.py flushes and then
	# SAVEs, so the snapshot matches. Same two-fact local guard as db-reset.
	uv run python -m scripts.redis_reset

# NOT part of `db-reset`, and not part of `check`. A developer who wants a populated
# database asks for one; a developer who wants a clean one must not have three accounts
# and six calls appear in it because a reset happened to imply them. The script refuses
# any APP_ENV but `local` on its own (tests/seed_dev_guard_test.py), so this target
# cannot be the thing that seeds a deployed host either.
seed-dev:  ## LOCAL ONLY: demo tenant, demo calls, and the login credentials for both panels
	uv run python -m scripts.seed_dev

# Expanded only when the `eval` recipe actually runs, so `make help` stays quiet.
# Without it `make eval` ran `--client=` and exited 0 — a harness reporting success
# for a client nobody named.
REQUIRE_CLIENT = $(or $(CLIENT),$(error make eval needs CLIENT=<slug>, e.g. CLIENT=ci))

eval:  ## make eval CLIENT=<slug>   [regression harness; fails on a REGRESSION, not on absolute red]
	uv run python -m scripts.eval --client=$(REQUIRE_CLIENT)

eval-ci:  ## The ratchet exactly as CI runs it — part of the gate, not an extra
	uv run python -m scripts.eval --client=ci

# Pip's first-turn tool choice (D-779). With no PROVIDER it checks the fixture against the
# tool arrays; with one it calls that model once per case and needs its credential.
copilot-eval:  ## make copilot-eval [PROVIDER=google MODEL=<gemini id> | PROVIDER=azure] [RECORD=run.json]
	uv run python -m scripts.copilot_tool_eval $(if $(PROVIDER),--provider=$(PROVIDER)) $(if $(MODEL),--model=$(MODEL)) $(if $(RECORD),--record=$(RECORD))

# The in-call spoken register (D-829): the real composed prompt, the in-call model on our
# Google key, every reply scored by the test loop's checks (D-830: several variants and the
# cross-language cases in one run). Paid: it states its estimate and stops at --max-inr (₹80).
register-eval:  ## make register-eval OUT=<scratch>/run.json [VARIANTS=current,pack-native] [LANGUAGE=te-IN,hi-IN]
	uv run python -m scripts.register_eval --spend --out=$(OUT) $(if $(VARIANTS),--variants=$(VARIANTS)) $(if $(LANGUAGE),--language=$(LANGUAGE))

# G3 ships this to every client monthly, so VERTICAL is required for the same reason
# CLIENT is: a clinic's report listing property calls is not the asset it is sold as,
# and a default would produce one silently rather than refusing.
REQUIRE_VERTICAL = $(or $(VERTICAL),$(error make qa-report needs VERTICAL=<clinic|real_estate>))
# Its own CLIENT guard rather than `REQUIRE_CLIENT`: that one's message names `make eval`,
# and an error telling you to fix a different command than the one you ran is the kind of
# small lie that costs somebody ten minutes. The duplication is the message, not the rule.
REQUIRE_QA_CLIENT = $(or $(CLIENT),$(error make qa-report needs CLIENT=<slug>))

qa-report:  ## make qa-report CLIENT=<slug> VERTICAL=<clinic|real_estate>   [client-facing QA report, ROADMAP M3]
	uv run python -m scripts.qa_report --client=$(REQUIRE_QA_CLIENT) --vertical=$(REQUIRE_VERTICAL)

# The same document, ALSO filed against the tenant so it appears on their Quality screen
# (SURFACES §2 "rendered in-app, not just PDF"). A separate target rather than a flag on
# the one above, because the two have different requirements: `qa-report` needs no
# database and prints for any CLIENT string, while this one needs a database and refuses
# a CLIENT that is not a real tenant slug. One target that sometimes needs Postgres would
# be a target nobody could tell had half-worked.
qa-report-publish:  ## make qa-report-publish CLIENT=<slug> VERTICAL=<...>   [same report, stored for the client's in-app Quality screen]
	uv run python -m scripts.qa_report --client=$(REQUIRE_QA_CLIENT) --vertical=$(REQUIRE_VERTICAL) --store

gen-api:
	pnpm -C apps/web gen:api

conformance:  ## Keep the exit door oiled — run both adapters
	uv run pytest -m conformance

guardrails:  ## Executable governance (ENGINEERING-PRACTICES.md §2); grows per milestone
	uv run lint-imports
	uv run python -m scripts.check_env_parity
	# Parity asks whether a key is DECLARED; this asks whether the value behind it is
	# coherent (D-168) — the two DSNs naming one database through two roles, a REDIS_URL a
	# container can reach, a value still carrying `.env.example`'s text. Pointed at THIS
	# machine's environment, so the local gate and the deploy ask one question of two
	# environments; `scripts/vps-deploy.sh` runs it in the new image before migrations.
	# Most refusals are scoped to APP_ENV != local, so a laptop exercises the subset that
	# applies to it — the negative controls live in tests/deploy_env_preflight_test.py.
	uv run python -m scripts.check_deploy_env
	# The deploy's other preflight (D-1124): what the retired engine left in the database. On
	# the test double it counts nothing, so here it proves the entry point still runs.
	uv run python -m scripts.check_engine_retired
	# The same rule for the OTHER tier's config. `next build` INLINES every
	# NEXT_PUBLIC_* value, so an undeclared or misspelled browser key is not a build
	# error — it is the empty string in the bundle and a broken screen in production.
	# Reads come off the live `apps/web` tree, declarations off `apps/web/.env.example`
	# (a second file because a real `KEY=` line in the root one fails the check above).
	# Needs no Node and no database. Negative controls in tests/web_env_parity_guard_test.py.
	uv run python -m scripts.check_web_env_parity
	uv run python -m scripts.check_rls_coverage
	uv run python -m scripts.check_ledger_immutability
	# The obligation with the highest price and, until now, the only hard-rule-adjacent
	# surface with no enumeration gate: DPDP erasure. Every live table carrying a
	# subject handle, a link to a call or a lead, or a free-text/jsonb payload is named
	# by an erasure arm or registered in ERASURE_EXEMPT with a reason. Needs the same
	# migrated database as the two checks above it. Negative controls, including the
	# doctored states it must fail on, in tests/erasure_coverage_guard_test.py.
	uv run python -m scripts.check_erasure_coverage
	# Every vendor that CAN receive client data is named on /legal/subprocessors, derived
	# from the code (credential-shaped Settings fields and the adapter modules) rather than
	# from the register, which is the side that drifts: three vendors were live and
	# unpublished while apps/web's own legal test passed, because that test compares the
	# register with itself. Both directions, and it needs no database.
	uv run python -m scripts.check_subprocessor_coverage
	# The ORM models are what the NEXT migration is autogenerated against, so a live
	# column no model declares is `--autogenerate` proposing to DROP it in a diff a human
	# skims. Eight had accumulated (P4.3) — including one created while the finding was
	# being fixed, which is why this is a check and not a list. Columns only: 38 of the 39
	# live `compare_metadata` diffs are indexes and constraints the ORM deliberately does
	# not declare. Needs the migrated database, and says so: exit 2 = REFUSED, because an
	# absent TABLE arrives as one `add_table` op rather than one per column, so against an
	# unmigrated database this printed OK having compared nothing (D-176). Negative
	# controls in tests/metadata_columns_guard_test.py.
	uv run python -m scripts.check_metadata_columns
	# The six bootstrap keys may only ever be read from the environment (D-95 §4). A
	# change that lets APP_ENV resolve from the console store is a security-posture
	# inversion that reads like a harmless refactor, so it fails CI by name.
	# The production image installs `whyb-shared` EDITABLE, which records the
	# builder's WORKDIR as an absolute path in a `.pth`. A runtime stage that lands the
	# tree anywhere else still builds, still lists the package, and cannot import it —
	# D-188's shape one layer along. Negative controls in tests/image_paths_guard_test.py.
	uv run python -m scripts.check_image_paths
	uv run python -m scripts.check_bootstrap_keys
	# Every console-managed setting says WHEN a change takes effect, and is bounded.
	# `applies: live` on a key really read once at boot is a lie that costs an outage,
	# and a new Settings field arrives managed but unclassified (D-101).
	uv run python -m scripts.check_config_applies
	# The SAME doctrine as the two above, on the value whose change is a compliance event
	# rather than an outage: the model region is a `Final` constant (`AZURE_LOCATION`,
	# `eastus2` under D-449's declared posture `us-azure-openai`) rather than a console
	# field, and no Azure endpoint is constructible outside `azure_openai_base_url()`
	# (D-410, superseding D-127's Vertex form; D-449 moved the region).
	#
	# THIS COMMENT NAMED `southindia` AND "South India" UNTIL D-449 — the third time this
	# repo has left a region code behind in a label after moving the leg, and the reason
	# ci.yml's step NAME now carries the decision number: a stale region here sends whoever
	# reads it to a promise this product has withdrawn. D-449 is not a narrowing. There is
	# no India residency claim about the language leg at all.
	#
	# WHAT IT NO LONGER PROVES, because a green line here would otherwise be read as the
	# old promise: Vertex put the region in the hostname AND the path, so the guard could
	# prove from the AST where traffic went. `<resource>.openai.azure.com` names no
	# region — it is a property of the Azure RESOURCE. This step now proves there is no
	# CODE PATH to change the destination without editing one frozen constant, and that
	# the one region spelled in the tree is the declared posture's; that the resource is
	# really in East US 2, and that its deployment is Regional Standard rather than
	# Global, are attested by a human at OPERATIONS §2 gates 20 and 20c. The
	# script prints both caveats on every run, pass or fail. Needs
	# no network and no credential; it is decidable from syntax. `extraction.py`'s AI
	# Studio URL is a dated, self-expiring allowance IN the script, not a skip. Negative
	# controls, including a doctored `us-central1` tree, in tests/model_residency_guard_test.py.
	uv run python -m scripts.check_model_residency
	# WHERE the model runs is the check above; WHEN it stops answering is this one. The
	# allow-list carried no lifecycle at all — D-410 deleted `GEMINI_DEFAULT_LLM_RETIRES`
	# and read the absence of a dated constant as a benefit, but Gemini's DATE left with
	# Gemini and the class of problem (a rented model on a vendor's clock) arrived at
	# Azure unchanged. Every model in `AZURE_OPENAI_MODELS` now declares a retirement date
	# and a deployment-type constraint with the SOURCE and the DATE IT WAS READ
	# (`whyb_shared/model_lifecycle.py`); this fails when one is past its date or when
	# nothing in the list outlives the 120-day lead, warns inside it, and REFUSES (exit 2)
	# when the allow-list, the table or a filed portal attestation cannot be read — a
	# guard that cannot see its own subject must never print OK. Needs no network and no
	# credential. Negative controls in tests/model_lifecycle_guard_test.py.
	uv run python -m scripts.check_model_lifecycle
	# `audit_log.ip` records the CALLER. Eighty handlers used to read the socket peer
	# inline — behind nginx that is our own edge — so SEC-COMP §5's fourth field was
	# satisfied in shape only on every audited route. Syntax-decidable; the one
	# permitted peer read is named, and the check fails if it leaves its function.
	uv run python -m scripts.check_audit_ip
	# A component DECLARED on that is silently off reports nothing and says nothing, which
	# is indistinguishable from a platform that is not failing. Off skips, on-and-broken
	# fails by name: a DSN with a non-numeric project id, an OTLP endpoint that already
	# ends in `/v1/traces`, a 0.0 sample ratio, a `sentry-sdk` nobody installed — plus the
	# two export filters hard rule 6 rests on and the langfuse absence D-49 decided.
	# Configuration only: REACHABILITY is OPERATIONS §2 gate 15 and is never simulated
	# here. Exit 2 = refused (no resolvable configuration). Negative controls in
	# tests/observability_readiness_guard_test.py.
	uv run python -m scripts.check_observability_ready
	# Restore-drill evidence expires (D-166). Reads the newest quarterly record in
	# docs/evidence/ and refuses one more than a quarter stale, post-dated, unfilled or
	# FAILing. It CANNOT produce that evidence — no writer, no import that reaches
	# `scripts.restore_drill`, and it says so from its own AST on every run; the local
	# `make restore-drill` records in the same directory are counted and never counted AS
	# a drill. Negative controls in tests/drill_freshness_guard_test.py.
	uv run python -m scripts.check_drill_freshness
	# The same read, banned from a worse destination. An idempotency record is a cache of
	# a completed response; if two callers can compute one scope, the second is served the
	# first's payload before any tenant-scoped query runs. `scope_key` has no address
	# fallback and this is what keeps it that way — across voice-runtime and workers too,
	# which hold the inbox and outbox replay keys and which `check_audit_ip` does not scan
	# (D-175). Negative controls in tests/idempotency_scope_guard_test.py.
	uv run python -m scripts.check_idempotency_scope
	# How many pooled connections one task may hold at once (D-182). The pool's
	# `max_overflow` is 1, so two is survivable and three is a self-deadlock against a
	# saturated pool — and the shape that produces three is a cross-module call chain no
	# single-file reviewer can see. Syntax-decidable; needs no database. Negative
	# controls, including a doctored three-deep tree, in tests/session_nesting_guard_test.py.
	uv run python -m scripts.check_session_nesting
	uv run python -m scripts.check_redaction_exposure
	# Raw SQL is how most tenant-scoped access is written here (493 statements), and it
	# runs as a NOBYPASSRLS role — so an injection is not a leak in one account, it is a
	# `SET LOCAL` away from every account. Every string reaching `text()` must be
	# assembled from text typed in this repo, and where a fragment is passed by callers
	# the check reads the CALLERS (D-172). Syntax-decidable; no database, no app boot.
	# Negative controls, including the two-step one that pins what `_identifier()` buys,
	# in tests/raw_sql_guard_test.py.
	uv run python -m scripts.check_raw_sql
	uv run python -m scripts.check_openapi_fresh
	# The public API changes only by addition within a version (D-1047, WEBHOOKS.md §0).
	uv run python -m scripts.check_public_api_snapshot
	# The other half of the RBAC boot assertion, which SKIPS everything under a public
	# path prefix — default-OPEN for whatever lands there next, and `/v1/auth/` is about
	# to hold the whole first-party auth module. The exempt set is enumerated instead,
	# each row saying what it verifies in place of a session, checked against the live
	# app (D-173). Needs the app to boot, like check_openapi_fresh above it.
	uv run python -m scripts.check_public_routes
	# An amount read from another company names its currency where it is read (D-1138): Plivo's
	# balance was taken for rupees and paged falsely. Decidable from source; no database.
	uv run python -m scripts.check_vendor_amounts
	# The OTHER thing a route table can be wrong about, and the one no permission check
	# can see: a response whose LENGTH is decided by somebody's row count. Every
	# list-shaped response either takes a `limit` the schema bounds, or is declared with
	# what bounds it instead (a constant, a registry, a schema ceiling, the client count).
	# Needs the app to boot, like the two checks above it. Negative controls, including
	# four routes mounted on the real app, live in tests/list_bounds_guard_test.py.
	uv run python -m scripts.check_list_bounds
	# Half-wired features (CLAUDE.md). Here rather than in pytest because it needs no
	# database and its subject is the SHAPE of the tree — the same class of question
	# `lint-imports` and the redaction scan ask. Its negative controls, which need a
	# tmp tree and a doctored route table, live in tests/wiring_guard_test.py.
	uv run python -m scripts.check_wiring
	# The same doctrine on BACKGROUND work, which `check_wiring` declines by name ("No
	# ARQ cron check"). Three questions, all derived: a job function nothing registers, a
	# registration nothing enqueues, and — the silent one — an enqueue by a name no
	# worker answers to, which arq accepts and then drops with a warning nothing reads.
	# Needs no database; it parses the tree and imports `WorkerSettings`. Negative
	# controls in tests/job_registration_test.py.
	uv run python -m scripts.check_job_wiring
	# The half-wired shapes `check_wiring` declines, said in its own docstring: a column
	# something WRITES and nothing reads (the write/read distinction it says it cannot
	# make), a `Settings` knob nothing consumes, a public function nothing names, a stub
	# body standing in for logic, a broad handler whose body does nothing at all, and a
	# TODO/FIXME deferring work without naming what closes it. Needs no database and no
	# app boot; exit 2 = REFUSED when a scan cannot see its own subject, on `check_wiring`
	# and `check_metadata_columns`' terms. Negative controls in
	# tests/half_wired_guard_test.py, one per section plus the states that must NOT fail.
	uv run python -m scripts.check_half_wired
	# Hard rule 5 over the whole tree (D-29's `check:compliance-invariants`). Here and
	# not in pytest for two reasons: its schema half reads pg_catalog exactly as
	# `check_rls_coverage` does, and its subject is the SHAPE of every dial path rather
	# than the behaviour of one — the pytest suites (compliance_audit, campaigns,
	# campaign_dispatch_audit) own the behaviour and keep it. Negative controls in
	# tests/compliance_guard_test.py.
	uv run python -m scripts.check_compliance_invariants
	# The alarm vocabulary, both directions (OPERATIONS §4, runbooks/alarm-index.md). A
	# documented alarm with no call site is worse than no alarm — an operator reads the
	# runbook and stops looking — and a raised alarm with no row is a page at 3am with
	# nothing to look it up in. Three of the first kind and 44 of the second were live
	# when this landed. Derived from the tree (every alert(), every ProblemError carrying
	# a failure_stage, every ack meter, every host-side shell alarm), so no list is kept
	# by hand; it REFUSES when it matches nothing. Negative controls in
	# tests/alarm_wiring_guard_test.py.
	uv run python -m scripts.check_alarm_wiring
	# D-29's `check:docs-drift`. Here rather than in pytest for the reason the two above
	# are: no database, no app boot, and its subject is the SHAPE of the repo — the doc
	# set against the Makefile, the package scripts, the decision log and the code's own
	# vocabulary. Negative controls in tests/docs_drift_guard_test.py.
	uv run python -m scripts.check_docs_drift
	# The deploy WORKFLOW against the deploy SCRIPT (D-290). A CD workflow and a deploy
	# script are two descriptions of one procedure and the workflow is the copy nobody runs
	# by hand, so every flag it passes must be one the script parses, no step of the script
	# may be reimplemented in it, and every secret/var it reads must be in DEPLOYMENT.md.
	# Also `bash -n` on each `run:` block: CI shellchecks `git ls-files '*.sh'` and a
	# workflow's inline bash is in no such file. Exit 2 = refused. Negative controls in
	# tests/deploy_workflow_guard_test.py.
	uv run python -m scripts.check_deploy_workflow

# --- Backup/restore drill (OPERATIONS §6, runbooks/backup-restore-drill.md) ---
# Its own .PHONY line: an append cannot collide with a slice editing the one at the top.
.PHONY: restore-drill

## THE LOCAL HALF of the quarterly drill, and the target `scripts/restore_drill.py`'s own
## usage block has always named — there was no rule for it, so a committed 1500-line
## harness naming a command that did not exist was reachable from nothing and had almost
## certainly never run. That is the same class of finding as an unapplied terraform tree,
## and it is worse here, because the whole point of this harness is proving the verifier
## goes RED.
##
## NEEDS `make up` (Postgres on 5433 for the scratch databases, MinIO on 9000 standing in
## for R2) plus `age`, `pg_dump` and `pg_restore` on PATH. It creates and drops its own
## `whyb_drill_*` databases and touches nothing else — every destructive statement in
## it checks the name against `SCRATCH_DB_PATTERN` first.
##
## Its verdict is `GREEN (local scope)`, never `PASS`: it does not test wal-g, R2, the
## offsite provider, the age identity in the secrets manager, the systemd timers or
## rclone, and it prints that list next to its verdict every run. **A green run here does
## NOT tick "backups verified" on OPERATIONS §8** — only the quarterly runbook does, and
## §0a there maps what this covers onto what it does not.
##
##   make restore-drill                              # the chain, green path
##   make restore-drill SABOTAGE=drop-rls-policy     # prove it goes red, naming that defect
##
## SABOTAGE kinds: corrupt-object, drop-rls-policy, disable-append-only-trigger,
## tamper-audit-row.
restore-drill:  ## Local half of the backup/restore drill [GREEN (local scope), never PASS]
	uv run python -m scripts.restore_drill $(if $(SABOTAGE),--sabotage=$(SABOTAGE),)
