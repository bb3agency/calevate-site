# ThinnestAI exit: engine-layer restructure plan (2 Dec 2026)

## Why this plan exists

**Trigger.** ThinnestAI shuts down on **31 Dec 2026** and wallet top-ups have stopped.
- Source: the ThinnestAI dashboard banner, seen 2 Dec 2026 and relayed by the founder.
  Evidence class: VENDOR-PUBLISHED, founder-relayed.
- The newest docs mirror (`thinnest-findings/mirror/snapshots/2026-11-26/`) does not mention it.

**Premise.** The founder said on 2 Dec 2026: "we are not live yet so it is okay to restructure
everything". That means:
- There are no paying clients, live numbers or client data to rescue.
- The exit is therefore a restructure. We delete the concepts that only ThinnestAI had, and
  leave clean seams that any replacement can fill.

**How this was produced.**
- Read from the code. Nothing was modified.
- The replacement is still undecided. A parallel lane is comparing managed platforms and
  self-built stacks in this folder, so this plan works for whichever wins.
- Steps that depend on that choice are marked **[vendor-dependent]**.

**Evidence labels used below:**
- **CODE**: read in this tree at the cited path.
- **VENDOR-DOCS**: the cited mirror snapshot.
- **UNKNOWN**: not verified.

## Covered in one line each

- **Data export.** Nothing has to be rescued. We already copy recordings to R2 and write
  transcripts to `transcript_turns`. Test data at ThinnestAI can be left to expire.
- **Client communication.** None is owed: there are no clients. Before launch, the
  sub-processor page and the DPA version in `apps/web/src/lib/legal/` must name the new
  vendor, which is a founder sign-off.

---

## 1. What the coupling looks like today (CODE, 2 Dec 2026)

### Counts

| Measure | Count |
|---|---|
| Non-test Python files that mention `thinnest` | 202 |
| Files in `apps/api/engine/`, the home hard rule 2 allows | 19 |
| `ThinnestEngine` (`apps/api/engine/thinnest.py`) | 4,905 lines |
| **Non-test modules outside `engine/` that import `apps.api.engine.thinnest*` directly** | **38** (the boundary leak) |
| `thinnest_*` settings in `calevate_shared/config.py` | 22 |
| ThinnestAI-shaped tables | 9 (§2.1) |
| Test files that mention `thinnest` | 180 |
| `docs/` and `runbooks/` files that mention `thinnest` | 131, including 3 runbooks |
| `apps/web/src` files that mention `thinnest` | 50, mostly comments and the legal pages |

### Structural findings

1. **The protocol is sound; the estate around it is not.**
   - `VoiceEngine` (`packages/shared/src/calevate_shared/engine.py:6172-6810`) is
     vendor-neutral, and so are `EngineCapabilities` (`engine/capabilities.py`) and the
     conformance suite (`packages/shared/tests/engine_conformance/`: 67 tests, `ENGINE_IDS`
     = fake, fake-restricted, fake-deployed, thinnest).
   - Everything the protocol does not cover was built straight against ThinnestAI and imported
     from outside `engine/`: workspaces, the number marketplace, business approval, BYOK,
     Studio and own-model key installs, retention, redelivery and charges.
2. **The engine is chosen per deployment, not per agent.**
   - `get_engine()` (`engine/__init__.py:73`) keys on `Settings.engine` and has **137 call
     sites**.
   - `agents.engine` and `engine_agent_routes.engine` exist as columns, but nothing routes by
     them.
   - We are not live, so this can stay as it is. A single `ENGINE=` switch is enough for one
     engine.
3. **Numbers are bundled into the engine.**
   - The protocol includes `search_numbers`, `provision_number`, `bind_inbound_number` and the
     related calls, because ThinnestAI rented numbers itself.
   - A self-built stack, or a platform where you bring your own carrier, separates the two.
     So numbers should become their own seam (§3.3).

---

## 2. Delete outright: concepts that only ThinnestAI had

Each of these has no counterpart in an engine-agnostic design. Delete the code, its tests
(delete obsolete tests and add no absence tests, per project memory), its console settings,
its runbooks and its doc sections.

Tables go in two releases, as hard rule 8 requires:
- release N stops writing to them;
- release N+1 drops them.

Because we are not live, the two releases can be days apart.

| Concept (decision) | Code to delete | Tables and settings | Why it has no generic form |
|---|---|---|---|
| **One customer workspace per client** (D-693) | `engine/thinnest_workspace.py`, `engine/thinnest_customers.py`, `tenancy/engine_workspace.py` (`resolve_workspace`, `own_workspace`), `workers/engine_workspaces.py` (provision, retry, offboard, `sweep_engine_workspaces`), `workers/workspace_walk.py`, `workers/engine_workspace_events.py`, `admin/engine_workspace_routes.py`, `go_live/moves.py` + `sweep_agent_moves`, admin `tenants/[id]/numbers/WorkspacePanel.tsx`, `calevate_shared/engine_scope.py` (`<id>@<org_…>` handles), `scripts/engine_handle_audit.py` | `tenant_engine_workspaces`, `agent_workspace_moves`; `thinnest_customer_plan`, `thinnest_developer_workspace_id` | The `Thinnest-Workspace` header and its 100-workspace plan cap belong to their Customers API. Tenancy is ours (RLS, hard rule 1). If the next vendor has sub-accounts, the adapter maps tenant to sub-account internally (§3.1) |
| **BYOK scopes** (`byok: off/voice/llm/llm_voice`, D-688, D-717, D-727, D-834) | `engine/thinnest_agent_model.py`, `agents/own_model.py`, `agents/studio_voices.py` (`ensure_developer_studio`, `ensure_studio_workspace`), `workers/studio_voice_key.py`, `workers/own_model_key.py`, `sweep_studio_workspaces`, `sweep_own_model_workspaces`, `_byok_value`, `engine_agent_byok_unstated`, `refuse_developer_byok_on`, `engine_choice._require_keys_mode_matches` | `studio_voice_model_pins`; `thinnest_byok_enabled`, `thinnest_own_model`, `thinnest_own_model_default`, `thinnest_in_call_default_model`; workspace columns `studio_*`, `own_model_*` | These are ThinnestAI's rules for whose key pays for which leg. In the new design our keys are ordinary adapter credentials (§3.1, `SpeechStack`) |
| **Clear/Studio as ThinnestAI price bands** (D-687, D-792, D-878) | `THINNEST_*_INR_PER_MIN` floors (`billing/rates.py:2274-2297`), `thinnest_clear_voice_band`, `agents/engine_model_bands.py`, `ops/engine_model_band_routes.py`, `RATE_KEY_OF_SOURCE` (`studio`/`byok_voice`/`byok_llm_voice` → rung), `engine_agent_routes.engine_rate_key` stamping, `trial_studio_minutes` | `platform_engine_model_bands` | The rung was derived from which ThinnestAI band or BYOK scope an agent used. The client words survive only if the product decides so (§4) |
| **Vendor voice catalogue and clones** | `agents/hosted_voices.py` (`engine:`/`byok:` ids), `agents/shared_clones.py`, `ops/hosted_voice_routes.py` clone paths, `engine/hosted_platform.py`, `engine/catalogue.py` (the ThinnestAI part), `admin/ops/voices/hosted` | `engine_voice_clone_copies`; the legacy `platform_voice_catalog.sample_object_key`; the hosted columns on `platform_voice_catalog` (`engine_clone_id`, accent) are reviewed | Voice ids and clones exist only at ThinnestAI. The catalogue concept stays (§3.6) |
| **Drift sweep against ThinnestAI's fields** | `sweep_engine_drift` field list (`AgentSnapshot`'s `pastConversations`, `answersCalls`, `maxReplyTokens`, `callInstructions`, `ownRules`, tools pins, `voice.language`, …), `agents/publishing.engine_drift_for` (the vendor-field part), `sweep_kb_drift` vendor shape | `engine_agent_routes.drift_*` stays only if §3.1 keeps a read-back | Only the hard-rule-5 read-back is generic (§3.1). Field-by-field drift against one vendor's schema is not |
| **Vendor charge reconciliation** (D-690) | `workers/engine_charges.py` (`reconcile_engine_charges`, `engine_call_cost_variance`), `engine/charges.py`, `billing/engine_minutes.topup_fee` (2.36% wallet fee) | `calls.engine_charged_inr` (stop writing, then drop) | `costMicro` and a prepaid wallet top-up fee are ThinnestAI's billing model. Our metering is `usage_events` at an attested `unit_cost_paid` (hard rule 7), which stays |
| **ThinnestAI webhook housekeeping** | `reliability/engine_webhooks.py` (redeliver, re-enable, `failuresInARow`), `engine/thinnest_webhooks.py`, `signed_intake.py`'s `x-thinnest-*` scheme | `engine_agent_routes.webhook_id`/`webhook_secret_ciphertext` only if the next vendor has no per-agent webhooks | The intake seam stays (§3.4). The registration and redelivery rules were theirs |
| **Workspace retention and content deletion** (D-798) | `tenancy/engine_retention.py`, `workers/engine_retention.py`, `sweep_engine_retention`, `compliance/engine_content.py`, `workers/engine_customer_data.py` (`DELETE /calls/{id}/content`) | `retention_*` workspace columns; `calls.engine_content_*` | Re-expressed as one optional capability, "erase call content at the engine" (§3.8) |
| **Business-details approval at ThinnestAI** | `campaigns/engine_business_details.py`, `engine_number_purchase.py`, `engine_number_routes.py`, `engine/thinnest_numbers.py`, `workers/number_moves.py`, `kyc/NumberApprovalPanel.tsx` (the vendor part) | `engine_number_purchases`; workspace `business_*` columns | KYC is ours (`kyc_records`, `kyc_documents`). Who approves a number is a numbers-provider concern (§3.3) |
| **ThinnestAI tuning knobs** | 22 `thinnest_*` settings (`config.py`; labels in `ops/config_catalog.py`, which has 141 mentions), `agents/reply_length.py`, `give_callers_time.py`, `engine_limits.py`, `engine_settings.py` (the vendor part), `ops/voice_comparison.py` | — | Turn-taking, reply length and similar are real product concepts, but ThinnestAI defined their names and ranges. Re-introduce only the ones the new engine exposes, under neutral names |
| **Trial line in our developer workspace** (D-697) | `engine/trial_line.py`, `trial_caller_number` semantics | — | Re-decide with the numbers seam |
| **Scripts, runbooks, docs** | `scripts/probe_thinnest_pdf_knowledge.py`, `compare_in_call_models.py`, `register_chat_eval.py`/`register_eval.py` (the vendor parts), `check_deploy_env.py` entries; `runbooks/thinnest-*.md`; `docs/THINNEST-INTEGRATION.md` becomes a historical record; `thinnest-findings/` stays as evidence | — | — |
| **The adapter itself** | `engine/thinnest.py`, `thinnest_actions.py`, `thinnest_customer_data.py`, the `thinnest` conformance subject and its `MockTransport` stub, `WEBHOOK_AUTH_BY_ENGINE["thinnest"]`, `"thinnest"` in `EngineName` (migration narrowing the `agents.engine` CHECK) | — | Deleted last, in the same change that adds the new subject (§5, step 4) |

**Keep:** `engine/vendor_http.py` (retry, the 429 hold-off, the error envelope pattern),
`engine/capabilities.py`, `engine/fake.py`, `engine/text_split.py`,
`engine/recording_source.py` (the fetch-rules pattern) and `engine/dial_lines.py` (the
concurrency ceiling, renamed to drop "thinnest").

---

## 3. Make into clean engine-agnostic seams

The rule is one protocol per thing that can come from a different supplier. Business code
asks a capability, never a vendor name, and every seam has a fake subject in the
conformance suite.

### 3.1 `VoiceEngine`: slimmed (`calevate_shared/engine.py`)

**Keep:**
- `create_agent`, `update_agent`, `delete_agent`, `get_agent`, `override_call_script`;
- `start_outbound_call`, `end_call`, `transfer`;
- `get_execution`, `list_executions(since)`, `get_call_timeline`;
- `verify_webhook`, `parse_webhook`;
- `list_voices`;
- KB attach, detach and list (or the `knowledge_base=False` capability).

**Move out:**
- the number methods go to §3.3;
- `set_llm_credential` and BYOK go into the adapter's own configuration.

**`get_agent` is the hard-rule-5 read-back.**
- Publish must verify the truthful-answer block, `CONFIDENTIALITY_MARKER` and the opening
  notices (D-971, by meaning) on what the engine actually holds.
- An engine that cannot read the prompt back takes the `fake-deployed` path instead: our
  prompt goes in on every call through `CallContext.system_prompt`.
- This is the one drift check that survives.

**Add `SpeechStack`.** It is a typed description of where each leg runs and whose credential
pays for it:
- STT, LLM and TTS, each either the engine's or ours;
- for example, our Gemini (D-834) and our Cartesia.

It replaces the four BYOK scopes. The adapter translates it to the vendor's terms, and
billing reads the same value to pick the rate key (§4).

**Tenant isolation is internal to the adapter.** If the vendor has sub-accounts, the adapter
keeps a `tenant → sub-account` map in its own table (`engine_tenant_accounts`; the engine
name is in the key). Business code never sees a header or a scoped handle.

**Engine name.** Add the new name to `EngineName`, `build_engine` and
`all_credential_env_keys`. Write a reversible migration for the `ENGINES`-derived CHECKs.

### 3.2 Conformance suite (`packages/shared/tests/engine_conformance/`)

- Subjects: `fake`, `fake-restricted`, `fake-deployed`, and `<new>` over a `MockTransport`
  stub built from the vendor's mirrored docs, under a new `<vendor>-findings/` snapshot
  (hard rule 11).
- For a self-built stack, the subject is our own runtime driven through its carrier stub.
- Add contract tests for §3.3 to §3.8, so each new seam is tested the same way the engine is.

### 3.3 Numbers and KYC: a new `NumberProvider` protocol

**The protocol:**
- `search(query)`, `provision(spec, applicant)`, `release(n)`, `list()`;
- `bind(number, route)`, `unbind`;
- `application_status(tenant)`, `submit_application(tenant, bundle)`.

**What stays as it is:**
- Our KYC (`compliance/kyc.py`, `kyc_records`, `kyc_documents`, and
  `numbering_submission_bundle` as the bundle);
- `phone_numbers` (`provider`, `engine_number_ref`, `engine_owned`, `client_inr_per_month`);
- holds (D-860);
- rental billing (`renew_number_rentals`, at an attested rent);
- the outbound pledge and KYC gate (D-692: no DLT for outbound);
- the DLT gate for 140-series numbers.

**Who supplies numbers [vendor-dependent]:**
- the engine vendor itself (a managed platform that rents numbers), or
- a carrier (a self-built stack, or a platform that accepts brought numbers).

**Never Vobiz:** D-950 dropped it.

**Reference code for the carrier path.** The `pre-pipecat-removal` tag (`85bf6084a`, 13 Oct
2026) has a carrier seam to start from: `engine/carrier.py`, `plivo_carrier.py`,
`carrier_pacing.py`, voice-runtime `carrier_*`, and `compliance/carrier_application*.py`.

### 3.4 Webhook intake (`apps/voice-runtime`)

**Keep as they are:**
- `POST /engine/{engine}` (`webhook_routes.py`);
- the inbox dedupe;
- the ack within 500 ms and the ARQ hand-off (hard rule 3);
- sealed bodies (`ENGINE_INTAKE_KEK`);
- the `WEBHOOK_AUTH_BY_ENGINE` table.

**Generalise:**
- `signed_intake.py` keeps the shape (secret lookup → verify → freshness → event-id key).
  Each engine supplies its own verifier.
- `engine_intake.py` routes normalised `CallEvent` kinds, never vendor event names.

**Reconciliation.** It stays poller-as-truth: `reconcile_executions` over `list_executions`.
Engine-specific redelivery is replaced by an optional `replay_since` capability.

### 3.5 In-call actions and lookups

**Keep:** `/v1/worker/engine-actions/**` and `/v1/worker/engine-lookups/**`, with
`reliability/engine_actions.py`, `engine_lookups.py`, `in_call_once.py` and
`actions/in_call.py`.

**Move into the adapter:**
- authentication: `X-Agent-Secret` and `X-Workspace-Id` today become an adapter-supplied
  `verify_action_request`;
- call identity: `{{call.id}}`/`X-Call-Id` today becomes an adapter-supplied `call_ref`;
- tool registration (`thinnest_actions.py`) becomes an adapter method `publish_tools(agent,
  tools)` taking our tool schema.

### 3.6 Voices

**Keep:**
- `platform_voice_catalog` as our catalogue, with operator curation (`origin`) and previews
  stored in R2 (`preview_object_key`);
- the rule "clients never clone; they pick voices the admin enabled";
- the rule "client text names no provider" (D-679).

**Change:** voice ids are namespaced by provider (`cartesia:<id>`, `<engine>:<id>`), not by
ThinnestAI band.

### 3.7 Knowledge and caller memory

**Knowledge.**
- It is already ours: `kb_*` tables, R2 `kb-uploads/`, and pgvector (D-502).
- The engine either takes pushed documents (`knowledge_base=True`) or answers through our
  in-call lookup (`/v1/worker/engine-lookups`).
- Keep the "Business facts out of the prompt" pattern (`agents/engine_facts.py`) only if the
  new engine has a prompt size limit worth working around.

**Caller memory.**
- D-973 made it the engine's job (`pastConversations`), and retired our own store.
  `caller_memories` still exists until its drop migration.
- Whether to keep the engine's memory or bring it back into our own store is a product
  decision (§4).
- These gates are ours and stay: the switch `agents.caller_memory_enabled`, the SPDI refusal
  (D-507(b)), the owner statement (D-971) and `MEMORY_ON_SQL`.

### 3.8 DNC and erasure

**DNC.**
- Our `dnc_list` stays master, and the dial gate (`check_dispatch`) decides every call (hard
  rule 5).
- Pushing to the engine becomes an optional `push_dnc(tenant, number)` capability.
- An engine-detected opt-out arrives as a normalised event, filed through
  `record_call_optout`.

**Erasure.**
- We always erase our own copies.
- Vendor-side deletion becomes an optional `erase_call_content(call)` capability. When it is
  absent, the result is `VOICE_PLATFORM_RETAINED`, which is disclosed.

### 3.9 Metering and rates

**Keep:**
- `usage_events` (append-only, `unit_cost_paid` NUMERIC INR);
- `platform_engine_minute_prices` keyed `(engine, rate_key)` with operator attestation;
- the rule "no attested rate, no sale" (hard rule 7).

**New rate keys** come from `SpeechStack`. One example is
`<engine>:engine_voice`/`<engine>:our_voice`. Their figures are attested from the new
vendor's own published prices; nothing is carried over from ThinnestAI.

---

## 4. Client-facing concepts that need a product decision (founder)

| # | Decision | Current state (CODE / repo docs) | Options |
|---|---|---|---|
| P1 | **Do the Clear and Studio tiers survive?** | `VoiceTier = Literal["clear", "studio"]` (`billing/rates.py:2132`). Clear = ThinnestAI's voice band; Studio = our Cartesia key. 20 client screens use the words | (a) Keep the two words and redefine them: Clear = the engine's own voices, Studio = our Cartesia premium voices. (b) Collapse to one voice tier until the new engine's costs are known. (c) Rename. Under every option, client text names no provider (D-679) |
| P2 | **Rate card** | D-728 (`docs/BRD.md` §6.1, `billing/credit_packs.PACK_CATALOGUE`): Clear ₹4.50, Studio ₹6.00, flat on every pack. Floors were ThinnestAI figures | Hold the card and check the margin against the new attested floors, or re-price. Margins are recomputed from `cost_floor_inr_per_min` once the new rates are attested |
| P3 | **Number price** | ₹499 per month client rental (OPERATIONS §2 gate 26, repo-internal) against ThinnestAI's rent | Re-attest against the new numbers provider |
| P4 | **Caller memory** | Engine-held (D-973). The owner statement is v3 | Use the new engine's memory, if it has one, or revive our own store (`caller_memories`), or ship without it |
| P5 | **Free trial** | One shared trial number in our developer workspace (D-697); `trial_studio_minutes` | A trial number on the new provider; Studio minutes in the trial or not |
| P6 | **Voice cloning** | The admin clones at ThinnestAI (D-797) | Clone at our TTS vendor (Cartesia) or at the engine; clients still never clone |
| P7 | **Live transfer, scheduled callbacks, the in-call tools on offer** | ThinnestAI built-ins pinned off; our actions on | Re-decide against what the new engine verifiably supports (TRD §5: unverified built-ins land in our layer) |

---

## 5. Dated plan to a working replacement

Today is Wed 2 Dec. The target is a working replacement in staging by **Fri 18 Dec**, which
leaves 13 days of slack before 31 Dec.

| # | Dates | Work | Gate |
|---|---|---|---|
| 0 | Wed 2 to Fri 4 Dec | **Founder decides the vendor or self-built stack** from this folder's comparison. Record it as a decision-log entry (D-next) covering the vendor, its DPA and data location, and whether it supplies numbers. Answer P1, P2 and P4 provisionally | Decision recorded. Vendor docs mirrored, hash-pinned, under `<vendor>-findings/` |
| 1 | Thu 3 to Tue 8 Dec (runs in parallel with 0; independent of the vendor) | **Delete phase A**: the rows of §2 that need no replacement (workspaces, BYOK scopes, Studio and own-model key installs, the vendor charge reconciliation, workspace retention, clone copies, ThinnestAI tuning settings, runbooks). Release N stops writing to those tables and columns. Set `ENGINE=fake` in staging for the interim, so ThinnestAI test calls stop | `uv run mypy apps packages`, ruff, `lint-imports`, then `make db-reset && make redis-reset && make coverage-ratchet` green (hard rule 10; the baseline only shrinks, so never widen it). `.github/workflows/ci.yml` read for the full gate list (hard rule 12) |
| 2 | Mon 7 to Thu 10 Dec | **Seams**: slim `VoiceEngine`; add `SpeechStack`, `NumberProvider`, the action-auth hooks and the optional capabilities (`push_dnc`, `erase_call_content`, `replay_since`); fake subjects for each; move the call sites of the 38 former importers onto them | Conformance passes on the three fake subjects. Import-linter `forbidden_modules` is extended so that nothing outside `engine/` (and `numbers/` if split) imports a vendor module |
| 3 | Wed 9 to Tue 15 Dec | **New adapter** (and a carrier adapter if the stack is self-built): agent publish with prompt read-back, dial, end, transfer, `list_executions`, webhook verifier, recording source, tools, KB or lookup, voices. Reversible migration adding the engine name. New rate keys | The new subject passes the **unchanged** conformance suite. Staging: one internal agent places and receives a call; publish verifies the truthful-answer block, the confidentiality rule and the notices; the recording lands in R2; the transcript lands in `transcript_turns`; `usage_events` is written |
| 4 | Tue 15 to Wed 16 Dec | **Delete phase B**: the ThinnestAI adapter, its conformance subject, `"thinnest"` from `EngineName` (migration), `signed_intake`'s ThinnestAI scheme, `docs/THINNEST-INTEGRATION.md` made historical | Full suite and ratchet green; `grep -ri thinnest apps packages` returns only historical comments and evidence paths |
| 5 | Wed 16 to Fri 18 Dec | **Numbers and KYC on the new provider**: business application from our KYC bundle, one test number rented and bound. **Rates attested** by the operator from the vendor's published prices. Product decisions P1 to P3 applied to the screens and `PACK_CATALOGUE` | **Working replacement in staging**: inbound and outbound call end to end on a real number, billed at an attested rate |
| 6 | Mon 21 to Wed 23 Dec | Release N+1: drop the tables stopped in phase A (`tenant_engine_workspaces`, `agent_workspace_moves`, `engine_number_purchases`, `engine_voice_clone_copies`, `studio_voice_model_pins`, `platform_engine_model_bands`, and columns such as `calls.engine_charged_inr` and `calls.engine_content_*`), as reversible migrations. Legal pages updated (founder sign-off). Production deploy with `ENGINE=<new>` | Production smoke call; `/healthz/ready` green with the new credential keys |
| 7 | Thu 24 to Thu 31 Dec | Slack. Remove `THINNEST_API_KEY` from the VPS env. Retire the ThinnestAI account (unused wallet balance: ask them about a refund) | — |

**Rollback.** We are not live, so rollback means redeploying the previous image (the
standing practice). There is no ThinnestAI to fall back to after 31 Dec, and none is needed.

**Risk to watch.** If the chosen vendor cannot read the prompt back, the `fake-deployed` path
(our prompt on every call) becomes the hard-rule-5 route. Check that in step 0, not step 3.

---

## 6. Not touched

These are engine-agnostic and stay as they are:
- tenancy and RLS, the append-only ledgers and `usage_events`;
- the compliance gate, the dial gate, the big red switch, and `compose_engine_prompt` with
  its confidentiality rule and opening notices;
- the post-call pipeline (recording copy to R2, transcript and redaction, Sarvam extraction);
- the KB store (pgvector);
- dashboard AI and Pip;
- R2 buckets and lifecycle rules.
