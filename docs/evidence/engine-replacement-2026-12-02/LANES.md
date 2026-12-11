# Lane briefs (D-1097). Read BUILD.md first; it binds every lane.

Every lane: mypy strict and ruff clean on your files; tests over mock transports and the real
lane database; never call a real vendor; commit on your branch; report under 500 words with the
evidence, the choices you made, what other lanes must match, and what is not done.

## A. The loop (`.claude/worktrees/ol-a-loop`, branch `ol/a-loop`, db a, redis 11)

Contract (fixed): `packages/shared/src/calevate_shared/voice_session.py`. Additive changes only,
said first in your report.

- A uv package `apps/voice-worker` on `pipecat-ai==1.17.0` (source: clone tag v1.17.0). Keep it out
  of the root image's dependencies; see `git show pre-pipecat-removal:apps/voice-worker/pyproject.toml`.
  Check each new dependency (hard rule 9). Imports `calevate_shared` only.
- `bot.py` (Pipecat Cloud's `bot(runner_args)`) and `serve.py` (our own server: `/ws/plivo`,
  `/ws/exotel`, `/healthz`, many calls in one process). Read the claim from the `body` query value
  (base64url JSON `{"c","s"}`; `apps/api/engine/carriers.py::stream_address`).
- `api_client.py`: `POST {WORKER_API_BASE_URL}/v1/worker/voice/open` (bearer `WORKER_API_TOKEN`,
  `OpenSession` -> `VoiceSession | RefusedSession`); `POST .../{engine_call_id}/end` with
  `CallReport`, retried with backoff and flushed on SIGTERM; `POST .../{engine_call_id}/hand-over`.
  Tools are POSTs to `SessionTool.url` with its headers; the answer is JSON with a `say`.
- Pipeline per `own-loop-findings/2026-12-02/sarvam/pipecat-production-guide.md` (read all of it):
  `SarvamRealtimeSTTService` (saaras:v4, server VAD, fast) -> External or MinWords turn strategies ->
  `GoogleLLMService` (thinking off) -> output guard -> `SarvamTTSService` or `CartesiaTTSService`.
  8 kHz both ways. No Silero or smart turn: neither knows Telugu and they fight the server VAD.
- All of `CallManners`: opening said verbatim and entered as said; waiting to open; call limit with a
  wrap-up nudge; `end_call` after a goodbye that can be interrupted; nudges then end after silence;
  one filler per slow turn and only before audio starts; interruption by words; voicemail.
- Output guard from `calevate_shared/{spoken_guard,spoken_marks,spoken_style}.py`, no word lists in code.
- Never dead air: a failed provider speaks a short line from data and recovers or ends; sockets
  reconnect; a second LLM attempt on a slow first chunk (about 3 s); tools time out; one closed
  socket gives exactly one report; one call's crash touches no other; SIGTERM drains; a cap on
  calls per process refuses the next socket and shows in `/healthz`.
- Report: turns, timings, spend (cut-off and filler characters count: providers bill them),
  interruptions, end reason, sha256 of the prompt held. Recording: both sides to `recording_url`
  by PUT, spooled to disk. Nothing private in logs; silence vendor loggers.
- Read the tag's `apps/voice-worker/voice_worker/` for lessons; write clean code under half its size.
- Proof: unit tests, and end-to-end tests of the real server against local doubles of Sarvam,
  Gemini, Cartesia and a fake Plivo and Exotel client. `scripts/load_voice_worker.py` measures calls
  per CPU in a container limited to 1 and 2 CPUs; put the real figures in `docs/VOICE-WORKER.md`.
  Use your own docker volume `calevate-ol-a-venv`.
- `Dockerfile` (arm64 and amd64, non-root), `pcc-deploy.toml` (ap-south), `compose.voice.yml`, CI job
  `.github/workflows/voice-worker.yml`, `docs/VOICE-WORKER.md`, `runbooks/voice-worker.md`.

## B. Our engine's API half (`ol-b-engine`, `ol/b-engine`, db b, redis 12)

Read: `voice_session.py`, `engine/carriers.py` (yours to finish), `own_stack.py`, `bolna.py` (shape),
`VoiceEngine`/`ExecutionSnapshot`, `workers/engine_delivery.py`, pipeline ingest and reconcile, and the
tag's `engine/pipecat.py`, `worker/service.py`, `voice-runtime/carrier_routes.py`.

1. One reversible migration on `d1f8a3c6e2b9`, RLS forced in it, registry rows, zero-rows tests:
   `pipecat_agents` becomes one record per holder (agent, line, campaign, arm), keyed on
   `engine_agent_ref` + `holder`, `resolved_config` holding the whole `AgentConfig` including its
   `exclude=True` fields (round-trip tested), no secrets; and `voice_calls`, one row per call
   (`pipecat:<tenant>:<uuid>`, carrier, carrier_call_id, status, times, duration, cause) with the
   dial's private facts and the report sealed, never plaintext. Retention and erasure included.
2. `PipecatEngine`: the whole protocol, `HostsVoices`, `recording_source`, `placed_reference`,
   `find_placed_call`, `ReadsDeliveries`, `HangsUpCalls`. Row first, then dial; refuse by name before
   dialling when a key, carrier or stream address is missing. Unanswered calls settle from the
   carrier; answered ones from the report, or the carrier's facts after a grace period if the loop
   died. Voices from lane C's `sarvam_voices.list_clear_voices()`,
   `cartesia_voices.list_studio_voices()`, `cartesia_voices.speak(...)`.
3. `pipecat_actions.py`: `InCallClient` over our own rows, with `pipecat_actions()` as its getter.
4. `worker/voice_routes.py` + service: `open`, `/{ref}/end`, `/{ref}/hand-over`, credential
   `Settings.voice_worker_api_token` in constant time, declared in `check_public_routes`. `open`
   verifies the claim (or asks the carrier), resolves number -> line/agent from our rows, runs the
   inbound refusals (paused, empty wallet, released), the caller lookup in-process, fills the prompt,
   picks the first words, builds tools and hand-over, presigns the recording PUT, adds the keys.
   Target under 300 ms, every read bounded, opening twice returns the same session. `end` is
   idempotent, alarms on a prompt digest mismatch, seals, and enqueues the ingest job by engine name.
5. `voice-runtime/carrier_routes.py`: Plivo answer, hangup, hand-over document; Exotel answer
   (`{"url": ...}`) and status. `callback_key` checked, no database on the answer path, callbacks
   through the existing inbox. Split the light parts of `carriers.py` (no httpx) so
   `voice_runtime_import_surface_test` stays true.
6. `workers/voice_calls.py`: callback job, grace-period settle sweep, prune; registered.
7. Tests: dial, answer, unanswered, loop died, duplicates, forged and replayed claims, cross-tenant,
   line routing, refusals, hand-over. Conformance subject in
   `packages/shared/tests/engine_conformance/pipecat_subject.py`; tell lane C how to register it.

## C. Bolna and the in-call door (`ol-c-bolna`, `ol/c-bolna`, db c, redis 13)

`engine/bolna.py` is an untested draft. Check every field against
`bolna-findings/snapshots/2026-12-02/pages/docs/` (and the Aug-Dec 2026 changelogs) and Bolna's source
(`github.com/bolna-ai/{bolna,skills,mcp}`). Use documented advances that make calls better on our own
keys (fallback models, keywords, pronunciation, interruptible goodbye).

1. `bolna_actions.py` (`InCallClient`, getter `bolna_actions()`): tools live in the agent AND in the
   `calevate-placed` version, so writes are locked read-modify-write; header `X-Agent-Secret`,
   `call_id: "%(execution_id)s"`. The caller lookup as Bolna asks it (GET, bearer, 3 s, every platform
   variable present); decide and test what the answering prompt says when the lookup fails. Pause,
   hand-over, adoption after a lost create, concurrent publishes, `429 retry_after_seconds`, recording
   rules, out-of-order statuses, `completed` with nobody reached. `install_own_keys` reached by saving
   a key in the console, through the outbox. `sarvam_voices.py`, `cartesia_voices.py`:
   `list_clear_voices()`, `list_studio_voices()`, `speak(*, voice_id, text, language, tuning=None)`.
2. The door: `ACTION_ENGINES`/`LOOKUP_ENGINES` include both new engines through
   `in_call_client(engine)`; a call on the engine being left keeps its tools; checks that belong to one
   engine run only for it. A new platform tool that looks up the business's knowledge in our own store
   (`retrieval/service.get_retriever`), offered where `capabilities.knowledge_base` is False and there
   is something to search, answering in about a second with lexical fallback. Limits per engine in
   `engine/hosted_platform.py` (yours). Intake tests for `shared_secret` and for an unselected engine.
3. Conformance: a `bolna` subject over a documented-behaviour mock (port from
   `git show 5246f1556^:packages/shared/tests/engine_conformance/conftest.py`); one line registers
   lane B's subject. Green for fake, fake-restricted, fake-deployed, bolna.

## D. The switch (`ol-d-switch`, `ol/d-switch`, db d, redis 14)

Changing `ENGINE` at any moment must break nothing: calls in progress finish, are billed and recorded on
the engine they started on; agents keep working on the old engine until each is made on the new one;
switching back is as easy.

1. Every `get_engine()` caller that acts on an EXISTING handle uses `engine_for(handle)`; every job or
   row that names an engine uses `known_engine(name)`; sweeps that must cover an engine still finishing
   calls use `engines_holding_credentials()` (reconcile, recordings, drift, charges, live reads, recalls,
   erasure, knowledge). A dial uses the engine that holds the agent it dials with. `webhook_url` carries
   the publishing engine's name, not the selected one's.
2. Publishing (agent, line, campaign, test copy, experiment arm): a held ref from another engine is not
   updated but replaced: create on the selected engine, verify, swap the ref and route in one
   transaction, then retire the old engine agent once it has no live call (reuse
   `workers/engine_workspaces.retire_moved_engine_agent`). A failure leaves the old one in force.
3. Voices across engines: Studio ids carry over. A Clear voice maps to the nearest offered one of the
   new engine (language, gender, tone; `agents/voice_pick`), recorded in the agent's voice history so
   switching back restores the original. The catalogue sync of one engine never withdraws another's
   voices, and only voices the selected engine can speak are offered.
4. Numbers: a number belongs to the engine or carrier that holds it. Say plainly on the switch screen
   which numbers will not answer on the new engine and what to do; never leave one ringing nowhere by
   surprise. `ENGINE_NUMBER_PROVIDER`, `phone_numbers.provider` and their CHECK (migration) include the
   new engines; concurrency and dial lines per engine (`bolna_max_concurrent_calls`,
   `pipecat_max_concurrent_calls`) in `engine/dial_lines.py`.
5. The operator's switch: `GET/POST /v1/ops/engine-switch` (step-up, audited): for each engine, is it
   ready (keys, price, carrier, voices, address) with each missing thing named; a dry run listing what
   moves; start; progress; pause; go back. The worker job moves holders one at a time, resumable and
   idempotent, newest failures listed with a retry. Saving `engine` elsewhere in the console leads here.
   A web screen under `admin/ops/engine/` in the house style (read the `.claude/skills` design files,
   plain words, short lines, a button per problem).
6. Outage behaviour: if the selected engine is down, existing alarms fire and the screen offers the ready
   alternative. No automatic switch.
7. Features only the engine being left had (workspaces, trial line, forwarding tests, own-key workspaces, test chat)
   must degrade plainly on the new engines, and test chat must work on them through our own Gemini with the
   composed prompt (`engine/test_chat.py`), since owners rehearse agents there every day.
8. Tests: switch in both directions mid-call, mid-publish, mid-campaign, with a failing new engine, and
   twice in a row.

## E. Money, settings, law and guards (`ol-e-money`, `ol/e-money`, db e, redis 15)

1. Rates: both new engines bill by an operator-attested minute per rung (`platform_engine_minute_prices`,
   rate keys per Clear and Studio rung), plus our Gemini tokens and Cartesia characters metered
   as today. Extend `PULSE_SECONDS`, `BAND_SOLD_ENGINES`, `client_rungs`, floors, own-model wiring
   (`agents/own_model.own_model_on` true for both), cost screens. Bolna: the platform fee per minute and the
   phone line rounded to minutes (`pricing/call-pricing.md`); our loop: carrier 30-second pulse, Sarvam
   hearing, Bulbul speech, the Pipecat Cloud active minute or our server. Every figure that is a floor input
   cites its page and date; no figure reaches `unit_cost_paid` unattested (hard rule 7). Show the operator
   what to attest, with the vendor's published parts listed.
2. Settings: every new field in `calevate_shared/config.py` gets its console section, label, help, applies
   rule, bounds, high-risk marking, secret probe (`GET https://api.bolna.ai/user/me`, Plivo account, Exotel
   account, Cartesia, Sarvam), `.env.example` row and readiness check; readiness checks specific to the engine
   being left stay scoped to it; `engine_intake_kek`, `webhook_base_url` and `engine_actions_base_url` are needed by
   all three. Copy that names one vendor for a shared knob becomes neutral.
3. Migrations you need: `platform_voice_catalog.provider` admits `sarvam`; cost-attestation subjects.
   Use revision ids of your own on head `d1f8a3c6e2b9`; the integrator linearises them.
4. Law: subprocessors, DPA and privacy drafts naming Bolna, Plivo, Exotel, Sarvam as hearing and voice,
   Cartesia, Daily (Pipecat Cloud), each marked in use or configured-not-enabled, written but NOT made the
   current version: the founder signs that off. `scripts/check_subprocessor_coverage` passes.
5. Guards and docs: `lint-imports` forbidden modules, drift tests, env parity, deploy preflight, compose and
   vps-deploy for the new settings, ROADMAP row D-1097 (reverses D-639 and D-763), CLAUDE.md's engine
   section, TRD §5, OPERATIONS gates listing what only a real account can prove, and runbooks
   `runbooks/engine-switch.md`, `runbooks/bolna.md`, `runbooks/carriers.md`.
