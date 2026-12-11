# Build brief: Bolna and our own call loop, switchable (D-1097, 2 Dec 2026)

The hosted engine of the time (ThinnestAI, since removed by D-1124) was switching off on
31 Dec 2026. Founder, 2 Dec 2026: "just build both bolna and pipecat
adapters too as a switchable thing. And the transitions from each adapter at anytime should not
take down everything with it and should work perfectly fine"; "update all those adapters end to
end as per all the latest advancements". We have no live clients, so structure may change.

## The design, decided

- `ENGINE` = `bolna | pipecat | fake`, an operator's console setting.
- **An existing object always goes back to the engine that made it.** Bolna's and our loop's
  handles (agent, call, number, knowledge) carry their engine: `bolna:<id>`,
  `pipecat:<tenant>:<id>`. `fake`'s carry none.
  `calevate_shared/engine_scope.py`: `named_handle`, `engine_of_handle`, `vendor_id`.
- `apps/api/engine/__init__.py`: `get_engine()` = where NEW work goes; `engine_for(handle)` =
  the engine that made this; `engine_named(name)` / `known_engine(name)` for jobs and rows that
  carry a name; `on_selected_engine(handle)`; `engines_holding_credentials()` for sweeps that
  must cover an engine still finishing calls.
- **Voices.** Both new engines run on our own keys: Sarvam hears, our Gemini answers, Clear
  speaks on Sarvam Bulbul, Studio on Cartesia. `apps/api/engine/own_stack.py`. Clear voice ids:
  `engine:sarvam-v4-<speaker>`; Studio ids are unchanged (`byok:<cartesia id>`), so a Studio
  agent keeps its voice across every engine.
- **Capabilities** are `stt/tts/llm="engine"` with `HostsVoices`, so the one catalogue, price
  attestation and voice screen serve all engines. `knowledge_base=False`: knowledge is answered
  from OUR store by an in-call lookup tool on both.
- **In-call tools**: one definition set (`reliability/engine_actions.definitions`), one door
  (`worker/engine_actions.py`), and `engine/in_call_client.py` for what differs by engine.
- **Unsigned vendors** (Bolna, carriers): the address we give them carries
  `callback_key=engine_callback_secret(...)`; voice-runtime checks it
  (`engine_intake.verify_source`). Stream addresses carry a signed claim
  (`sign_call_claim` / `call_claim_is_ours`).
- **Our loop**: carrier -> `voice-runtime /hooks/v1/carrier/{plivo|exotel}/...` -> stream to
  `apps/voice-worker` -> `POST /v1/worker/voice/open` returns `VoiceSession` (keys included,
  one call only) -> the call -> `POST /v1/worker/voice/{ref}/end` with one `CallReport`.
  Contract: `packages/shared/src/calevate_shared/voice_session.py`.
- Vendor docs are mirrored: `bolna-findings/snapshots/2026-12-02/pages/docs/`,
  `own-loop-findings/2026-12-02/{plivo,exotel,pipecat,sarvam,cartesia}/`. Cite them at the point
  of use. Fetch a missing page with curl, add it to the mirror and re-run the MANIFEST hash.
- The old loop is a parts bin: `git show pre-pipecat-removal:apps/voice-worker/...`,
  `...:apps/api/engine/pipecat.py`, `...:apps/api/worker/service.py`; the old Bolna adapter is
  `git show 5246f1556^:apps/api/engine/bolna.py`. Port what still holds; write nothing for Vobiz
  or Gnani.

## House rules (binding)

- Read `CLAUDE.md`. Hard rules 1-13 apply; especially: RLS in the same migration, NUMERIC INR,
  no PII in logs, engine isolation, comments explain the code and never narrate the session.
- **No hardcoding** (founder): word lists in JSON data, policy numbers as console settings, no
  client, app or trade names in code. Never design a special case for one business type.
- Client-facing text names no provider and says "business". Short lines, plain words.
- Never change the AI/recording notice behaviour. Never weaken `compose_engine_prompt`.
- Decide and go on; list the choices you made in your report. Do not ask questions.
- Never send client data to a model or a vendor. No real vendor calls: mock transports only.
- Machine rules: never `docker system prune`, `volume rm`, `compose down`, WSL commands, bare
  `git stash`, or killing other containers.

## How to run things

Your worktree is an isolated copy. FIRST: `git fetch -q . && git checkout -B <your lane branch>
engine/own-loop` (the integration branch in the same repository), then work and commit there.
Do not push. Do not touch other lanes' files (ownership below); when you need a change there,
write it in your report.

Fast checks on Windows (Git Bash), from your worktree root:

    V=/d/Agency/calevate/.venv/Scripts
    export PYTHONPATH="$(cygpath -w $PWD);$(cygpath -w $PWD/packages/shared/src)"
    $V/ruff.exe format <files>; $V/ruff.exe check <files>; $V/mypy.exe <files>

Tests run in a container against your own database (X = your lane letter a..e, N = 11..15):

    S=C:/Users/jumes/AppData/Local/Temp/claude/a50a3f0a872c1724/0c51a750-0b23-4950-961e-84972febca40/scratchpad
    MSYS_NO_PATHCONV=1 docker run --rm --network calevate-dev_default \
      -v calevate-test-venv:/opt/venv -v "$(cygpath -m $PWD):/app" -v "$S:/s" \
      -v "D:/Agency/calevate:/repoenv:ro" -e LANE_DB=calevate_ol_X -e LANE_REDIS=N \
      ghcr.io/astral-sh/uv:python3.12-bookworm-slim sh /s/fresh.sh <test files>

`fresh.sh` migrates, seeds, then runs pytest on the files you name. Run only the tests your
change touches, never the whole suite (4 hours). The shared `calevate-test-venv` volume is
READ-ONLY for you: do not install into it.

Commit often with plain messages ending
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

Do not add tests for things that were removed. Write tests for behaviour that would hurt if it
broke, not for wording.

## Lanes and file ownership

- **A, the loop**: `apps/voice-worker/**` (new), its tests, Dockerfile, `pcc-deploy.toml`, its CI
  job, `docs/VOICE-WORKER.md`, `runbooks/voice-worker.md`.
- **B, our engine's API half**: `apps/api/engine/pipecat.py`, `pipecat_actions.py`,
  `apps/api/engine/carriers.py`, `apps/api/worker/voice_*.py`, `apps/voice-runtime/carrier_routes.py`
  and its mount, the migration and model for call records, `apps/workers/voice_calls.py`.
- **C, Bolna and the in-call door**: `apps/api/engine/bolna.py`, `bolna_actions.py`,
  `own_stack.py`, `sarvam_voices.py`, `cartesia_voices.py`, `apps/api/reliability/engine_actions.py`,
  `engine_lookups.py`, `engine_webhooks.py`, `apps/api/worker/engine_actions.py`,
  `engine_lookups.py`, `apps/voice-runtime/{engine_intake,webhook_routes,signed_intake}.py`, the
  conformance suite subjects for both new engines.
- **D, the switch**: every `get_engine()` caller that acts on an existing handle, publishing,
  reconciliation, the move job, voice mapping, the operator's switch screen and its API
  (`apps/api/ops/engine_switch*.py`, `apps/workers/engine_switch.py`, web `admin/ops/engine/`).
- **E, money, settings, law and guards**: `apps/api/billing/**`, `apps/api/ops/config_catalog.py`,
  `config_controls.py`, `apps/api/core/platform_config.py`, `core/settings.py`, secret probes,
  `.env.example`, `scripts/check_*`, legal pages, `docs/**` other than the lanes' own,
  `CLAUDE.md`, the ops price screens.
