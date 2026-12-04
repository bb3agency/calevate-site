# PLATFORM-CONFIG — the ops console, and where secrets actually live

**Status:** SPEC, approved for build (Aug 2026). Decision row: D-95.
**Surface:** `admin.calevate.tech/ops` — admin realm, first-party session
(`apps/api/authn/`, D-165/D-170/D-177 — this line said "existing Clerk app" until
20 Aug 2026), and the admin realm's mandatory second factor, which is an emailed one-time
code and is a frozen `MFA_REQUIRED_REALMS = {"admin"}` with no setting behind it.
**Reading order:** after SECURITY-COMPLIANCE §2 (secrets) and BACKEND-PATTERNS §1
(module anatomy). DATA-MODEL owns the table shapes once they land.

---

## 0. The problem, in the founder's words

> "env keys also can be managed via that route only instead of env file, that is very
> user friendly where we don't have to login into VPS every time to update keys."

That goal is legitimate and this spec delivers it. Rotating a Sarvam key, switching the
engine from `bolna` to `cartesia`, or turning off a vertical template must not require an
SSH session. What it must ALSO not do is put plaintext credentials in Postgres, which
CLAUDE.md forbids outright.

Both are achievable at once. The rest of this document is how, and what it costs.

## 1. Two problems wearing one coat

The request reads as one feature. It is two, with different rules, and conflating them is
the most likely way this ends badly.

| | **Core config** | **Secrets** |
|---|---|---|
| Examples | engine selection, calling windows, retry ladders, vertical templates, rate limits, the big red switch, **operator-attested model prices** (§5) | Sarvam key, `AZURE_OPENAI_API_KEY` (D-410), Cartesia key (the Studio rung), Google Sheets service account (D-23), Razorpay webhook secret, Meta page access tokens, R2 credentials. **No authentication credential appears here at all** — D-177 removed the vendor whose secret keys this cell used to name, and there is nothing in its place to configure |
| Storage | plaintext rows | ciphertext + wrapped DEK |
| Readable back in the UI | **yes** — you must be able to see what the value is | **never** — last-4, who, when |
| Blast radius if leaked | embarrassing | catastrophic |
| Already exists here | partly — `apps/api/flags/registry.py`, "feature flags via plain config rows, not a flag SaaS" | no |

**They share a screen and share nothing else.** One table each, one permission each, one
audit shape each. A single `settings` table holding both, with an `is_secret` boolean
deciding whether to encrypt, is the design that eventually leaks — because the boolean is
one bad migration or one mis-set default away from storing an API key in plaintext, and
nothing would notice.

## 2. What we are NOT building, and why

The standard answers were read before departing from them (CLAUDE.md: know the standard,
then beat it if you can).

- **HashiCorp Vault** — BSL since 2023, and its seal/unseal model is a genuine
  lock-yourself-out risk for a single operator at 2am. Rejected.
- **OpenBao** (MPL fork of Vault 1.14, OpenSSF-governed) — technically excellent, free
  dynamic credentials, but it is a second stateful deployable on a one-VPS estate.
  CLAUDE.md requires a decision-log entry for a new deployable and prefers Postgres
  first. Rejected **for now**, and this spec is deliberately shaped so that swapping the
  KEK provider for OpenBao or a cloud KMS later touches one module.
- **Infisical** (MIT, Postgres + Redis, free ≤5 identities, self-hostable) — the closest
  call, and the one to revisit if we ever run more than one environment or more than two
  operators. Same objection: a second deployable, plus Redis and Postgres of its own.
- **Doppler / cloud KMS SaaS** — a second vendor holding the key that unlocks every
  client's vendor credentials, and a second deployable's worth of failure modes with it.
  ⚠ **THE RESIDENCY HALF OF THIS OBJECTION IS SPENT AND THE ROW SAYS SO RATHER THAN
  KEEPING A REASON THAT EVAPORATED.** It read *"D-36 chose an all-India model stack; a
  US-hosted KMS ... is a strange place to give that up"* — true when the language leg was
  Indian, and false since **D-449** moved it to Azure OpenAI `eastus2` and WITHDREW the
  India warranty. Speech is still Sarvam — and as of 27 Aug 2026 "still Indian" is a claim
  about the COMPANY only: Sarvam's own privacy policy permits it to process personal data
  outside India (US cloud infrastructure, EU model and security vendors), so "we keep
  everything in India anyway" is not an argument this repository may make any more, and it
  is now doubly unavailable. VENDOR-PUBLISHED (Sarvam Privacy Policy, "Cross-Border Data Transfers"; Sarvam ToS v2.0 eff. 29 Jul 2026 ss.6.2/17.5 — read by the founder 27 Aug 2026 and relayed; `sarvam.ai` is still egress-blocked from this container). **The rejection is
  unchanged on the grounds above**: it is a new sub-processor on the one secret that
  unlocks all the others, on a one-VPS estate that CLAUDE.md tells us to answer with
  Postgres first. Recorded rather than quietly re-justified, because a decision whose
  stated reason evaporates and keeps its conclusion is the shape that needs re-arguing
  out loud (the same discipline D-451 applied to its own priority letter).

**What we build instead:** envelope encryption inside our own Postgres, which is the
"boring solutions: Postgres before new infra" answer and the same shape the vendors
implement internally.

## 3. Key hierarchy

```
PLATFORM_KEK            (32 bytes, env var on the VPS — NEVER in the database)
   │  wraps
   ├── DEK per secret   (32 bytes, AES-256-GCM, generated fresh per secret VERSION)
   │      │  encrypts
   │      └── the secret value
   └── PLATFORM_KEK_RETIRED (verification/unwrap only, never wraps — mirrors D-86)
```

Rules, each with the reason it exists:

1. **AES-256-GCM**, nonce per encryption, never reused. The DEK is generated fresh per
   secret *version*, not per write of the same version, so re-reading never re-wraps.
2. **The KEK never enters the database.** If it did, the database would hold both the
   lock and the key, and encryption would be theatre.
3. **KEK rotation re-wraps DEKs only** — cheap, because the secrets themselves are not
   re-encrypted. This is why the envelope exists.
3a. **The KEK label is a FINGERPRINT of the key material, never an operator-maintained
   counter (D-96, amending §5's first draft).** A counter is only correct while somebody
   remembers to bump it on every rotation; forget once and new rows are stamped with the
   OLD generation, the rewrap job then skips exactly the rows that need it, and the
   following rotation renders them permanently unreadable — silent, unrecoverable data
   loss gated on human memory. A fingerprint derived from the key cannot disagree with
   reality. It is a LABEL, not a security control: unwrap performs trial decryption over
   the ring, which is sound because GCM's tag is a 128-bit MAC, so a mislabelled row
   still opens. **The rewrap job must therefore never use the fingerprint to decide which
   rows to process** — every row is unwrapped and re-wrapped, or the counter's failure
   mode returns wearing a hash.
4. **`PLATFORM_KEK_RETIRED` unwraps but never wraps**, exactly as
   `AUDIT_CHAIN_SECRET_RETIRED` verifies but never signs (D-86). One way per problem: the
   rotation story is already written, so it is reused rather than reinvented.
5. **Minimum 32 bytes, and a short key is refused exactly like an absent one** — the
   D-86 argument transfers verbatim: to a caller they are one condition, "there is no
   usable key here."
6. **A plaintext secret exists only in memory, only during a request**, and is never
   logged, never traced, never returned in a response body. Hard rule 6 applies to
   credentials as strictly as to phone numbers.

## 4. Precedence, and the bootstrap set

**Environment always wins over the database.** This is not a fallback, it is the escape
hatch, and it is load-bearing three times over:

- it prevents a bootstrap deadlock (the KEK cannot live in the store it unlocks);
- it means a broken or unreachable store never bricks the deployment — you can always
  boot from `.env`;
- it makes an emergency override possible without a database write, which is what you
  want at 3am when the console itself is what is broken.

**One exception, `CONSOLE_FIRST_KEYS` in `core/settings.py` (D-1103): `ENGINE`.** The engine is
chosen on the Switch engine screen, which checks the new one and moves every agent, so a choice
saved there wins and `ENGINE` in `.env` is only where a server without one starts. The other way
round, the line had to be taken out of `.env` before the first switch, and from that restart until
somebody pressed the button every process ran the code default, the test double. A rolled-back
release that does not know the chosen engine falls back to the same line.

**Production never runs on the test double.** Where neither a saved choice nor `.env` names a real
engine (or the database did not answer at start and `.env` has none), calls are refused with
`engine_not_chosen` and readiness names `ENGINE`.

Resolution order for every other key: **`os.environ` → `platform_settings` / `platform_secrets`
→ code default → refuse.** The refusal is fail-closed and names the key.

**The bootstrap set can never move to the database**, and the guardrail enforces it:

| Key | Why it can never move |
|---|---|
| `APP_ENV` | decides whether dev tokens are accepted (D-49) — reading it from the DB means the DB decides the security posture |
| `DATABASE_URL` | it is how you reach the store |
| `ALEMBIC_DATABASE_URL` | migrations run before the store is guaranteed to exist |
| `PLATFORM_KEK` | it is the key that opens the store |
| `PLATFORM_KEK_RETIRED` | same |
| `REDIS_URL` | needed by workers before settings resolve |

Everything else is a candidate. **`.env` goes from ~54 keys to 6.** That is the outcome
the founder asked for, stated as a number so it can be checked — **and when it was checked
it came out at 8, not 6, for a mechanical reason this table does not cover**:
`OBJECT_STORE_ENDPOINT` and `OBJECT_STORE_BUCKET` are type-required `Settings` fields with
no default, so a process whose environment lacks them cannot construct `Settings()` and
therefore cannot boot far enough to look anything up. The console does manage them and
renders them read-only when the environment supplies them. `.env.example` carries those 8;
`tests/env_example_bootstrap_floor_test.py` proves both halves. The census of what is
console-managed is `managed_fields()` itself, and every managed setting has exactly one entry
(section, label, one-line description) in `apps/api/ops/config_catalog.FIELD_META`, which
`tests/ops_config_catalog_test.py` holds exhaustive in both directions; read those, not a count
in prose. This section names the settings whose behaviour needs more than the catalogue's line.

**Env-only by decision, beside the bootstrap set.** Some keys could technically live in the
store and are kept out of it on purpose: `apps/api/core/settings.ENV_ONLY_REASONS` names
each with its reason, the console shows them read-only and REFUSES to store them.
Today that includes `RESEND_API_KEY`, the engine intake key
`ENGINE_INTAKE_KEK` and its `_RETIRED` twin, and the ThinnestAI pair `THINNEST_API_KEY` /
`THINNEST_API_BASE_URL` (D-678: the adapter captures the key at start-up, and the base URL
decides which host the key is sent to) — read the dict, not this sentence, for
the current list. The line SWITCHES are console-managed: ThinnestAI's call ceiling
`thinnest_max_concurrent_calls` (default 5, applies live), `inbound_reserved_lines` and
`inbound_reserve_ratio`; DEPLOYMENT §12 (`THINNEST_MAX_CONCURRENT_CALLS`) gives their effect.
ThinnestAI's other console-managed settings are `thinnest_byok_enabled` (applies to live agents, with the typed
step-up confirmation; the operator's statement that the developer workspace runs on all three
of its own keys, which moves every minute to the ₹1 BYOK rate and locks per-agent voice and
model choices; not Studio),
`closed_engines` (live; the engines an operator has said are gone, by name, which nothing of ours asks again; written by This engine is gone, D-1097) and `engine_actions_base_url` (applies to live agents; the public API origin its in-call actions call)
and `thinnest_clear_voice_band` (added by D-688, 8 Oct 2026, applies to live agents, default
`studio` since D-792: the ThinnestAI voice band sold as Clear, `studio` or `premium`; Studio voices and
clones need ThinnestAI Pro). D-764 (13 Oct 2026) adds `thinnest_own_model` (applies to live
agents, typed step-up, default off: agents answer on our Gemini model through our Google key,
Clear on scope `llm` and Studio on `llm_voice`, refused until it is ready) and
`thinnest_own_model_default` (applies to live agents, default `gemini-3.1-flash-lite` since D-817, must be
offerable on the own-model leg: key, attested price, and no Google access limit, so a 2.5 value is refused). D-769 (14 Oct 2026) adds `thinnest_reply_length` (applies to live agents,
default 800 (300 until 5 Nov 2026: a reply that reaches it is heard as the voice cutting out mid-word), bounds 100-800: the reply ceiling every agent without its own is published with
as ThinnestAI `maxReplyTokens`; a reply that reaches it is cut off; an operator sets one
agent's own on the admin agent page, which clients never see). D-847 (21 Oct 2026) adds `thinnest_own_rules` (applies to live agents, typed step-up, default off: every agent sends ThinnestAI `ownRules: true` and our prompt carries the hand-over rule it stops adding; OPERATIONS gate T-31) and `thinnest_test_chat_call_mode` (live, default off: practice tests ask Test Chat's call mode; gate T-32). D-850 (21 Oct 2026) adds `thinnest_call_instructions` (applies to live agents, typed step-up, default off: every agent sends our call rules, `calevate_shared.engine.CALL_INSTRUCTIONS`, as ThinnestAI `voice.callInstructions` in place of its default call rules, and `null` when off; gate T-33). D-852 (21 Oct 2026) adds `thinnest_early_answers` (applies to live agents, default on, the vendor default: every agent states ThinnestAI `voice.earlyAnswers`; on, a reply may start before the caller has finished and a discarded run is billed to our Google key but missing from `usage`; off, replies wait for the caller to finish; gate T-34). The call-handling settings below are
stamped on every agent at publish, so each applies to live agents (`FIELD_APPLIES` in
`apps/api/core/platform_config.py`): `thinnest_turn_detection` (D-849, `timer` default, `ear` or `smart`,
sent as `voice.turnDetection`; the console calls them Silence and Ear); `thinnest_timer_turn_silence_ms`
(D-901/D-903, default 400, 200..3000: the pause of an agent an operator put on the timer on its
own, used only when neither the agent nor its account sets one, `agents/call_handling.
platform_turn_silence_ms`). The pause is used under Ear as well as the timer (ThinnestAI's reply of
28 Oct 2026, `docs/vendor/thinnest-replies-2026-10-12.md` §39, D-924), and the client's pause row
is shown and editable in every mode; `thinnest_opening_wait_ms` (D-901, optional, 500..10000 on
whole tenths, sent as `voice.openingWaitSeconds` to an agent that waits for hello and has no wait of
its own; unset, nothing is sent and ThinnestAI's own 4 s applies); `thinnest_acknowledgements`
(default on, the vendor default: under Ear the agent says a short "haan ji" while a caller explains,
spoken in its voice and billed as voice characters on Studio, §25.0); `thinnest_interrupt_words`
(D-862, default 2 against ThinnestAI's 3, 1..6: the words a caller must say to stop the agent);
`thinnest_nudge_after_seconds` (founder, 6 Nov 2026: default 15, 10..180, sent as
`voice.nudgeAfterSeconds` to every agent whose own and account values are unset; the engine adds
two or three seconds of audio processing, and asks on its own timer, which a caller's "one
minute" cannot lengthen).
`thinnest_in_call_default_model` (optional; applies to live agents: saving it moves every live
Clear agent with no model of its own onto it, and the settings sweep `agents/engine_settings.py`
repairs one left behind) is the in-call model such an agent is published with; empty keeps
ThinnestAI's own. `webhook_base_url` is the voice runtime's public origin ThinnestAI posts signed
call events to; outside `APP_ENV=local` a non-public value fails readiness
(`core/settings.is_public_callback_base`). D-770 (14 Oct 2026) added `reply_time_target_ms`; D-896 (27 Oct 2026) replaces it with `reply_time_typical_target_ms` and `reply_time_slow_target_ms` (live, defaults 1600 and 2200, bounds 100-10000; the migration retires a stored row of the old key): how long a caller should usually wait for a reply, and the longest a slow reply should take; the admin Voice response time screen counts a call over target when its p90 reply time exceeds the slow one. D-896 also adds `hot_facts_enabled` (applies to live agents, default on) and `hot_facts_max_chars` (applies to live agents, default 6000, bounds 0-12000): each agent carries the facts its callers ask most in its instructions, up to the smaller of the ceiling and the room its script leaves. D-687's `thinnest_studio_workspace_id` is removed; each agent
says whether it speaks on our voice key (its `byok`). Since D-693 every client has its own
ThinnestAI customer workspace, and two settings support that, both applying live:
`thinnest_customer_plan` (`payg` default, `pro`, `scale` or `enterprise`) is the plan our
ThinnestAI account is on as an operator states it, and sets the customer-workspace cap the
ops dashboard's headroom and the `engine_workspace_plan_limit` alarm quote (3, 100, 1,000,
10,000; a deleted customer counts until it is erased,
`thinnest-findings/mirror/snapshots/2026-10-08/pages/api-reference/customers.md:191-200`) —
the vendor's own 402 is what actually refuses a workspace over the cap, so change it after
the plan changes, never before; `thinnest_developer_workspace_id` (optional, `org_…`) is our
own developer workspace's id, which is `org_…` like every customer's
(`api-reference/workspace/get-workspace.md:327-351`) and is therefore never accepted as a
client's own workspace (`tenancy/engine_workspace.is_own_workspace`). Provisioning also reads
it from `GET /workspace`; the setting covers a process that has not (OPERATIONS §2 gate T-16).
`thinnest_action_source_ips` (applies live, default `34.47.220.98`, comma-separated) is where
ThinnestAI says its in-call action requests come from (email of 11 Oct 2026, VENDOR-STATED,
not in the docs); a request from another address is still served when its per-agent secret
is valid and alarms `engine_action_source_unexpected` once per episode (D-743).
Free-trial test calls (D-697, 9 Oct 2026) add three console-managed settings, all applying
live, under Calling limits, Free-trial test calls: `trial_caller_number` (optional, +91 form)
is the shared number every test call rings from, held in our developer workspace and
recorded against no client (OPERATIONS §2 gate T-22; unset, the client's Trial panel says
test calls are not available yet); `trial_daily_call_cap` (default 10) is how many test calls
one trial account may place per IST day; `trial_call_max_seconds` (default 180, 60..1200) is
the per-call `maxCallSeconds` each test call carries (THINNEST-INTEGRATION §3c).
D-727 adds `trial_studio_minutes` (default 15, 0..1000, live): the Studio minutes one trial
account may use on test calls before a Studio test call is refused; Clear test calls go on.
D-859 adds `paid_test_copy_idle_days` (default 14, 1..365, live): how long a paying client's
developer-workspace test copy of an agent (used for its test calls on the shared trial line
before it has a number, founder option A) may sit unused before the hourly sweep retires it;
the next test call makes it again. A paying client's test calls are capped per IST day by
`paid_test_daily_call_cap` (default 10, 1..100, live); one from its own number runs at most
`own_number_test_max_seconds` (default 900, 60..1200, live, never below
`trial_call_max_seconds`), and one on the shared trial line keeps `trial_call_max_seconds`.
D-855 adds two settings under Speech, Agent languages, both live. `staged_agent_languages_enabled`
(comma-separated tags from `ta-IN`, `kn-IN`, `ml-IN`, `mr-IN`; default empty; high risk) names
the held-back languages every client may give an agent. A write naming a language whose
readiness record (`agents/languages.STAGED_LANGUAGE_READINESS`) is incomplete is refused with
`staged_language_not_ready`, each option shows what that language still needs, and the record is
checked again on every read, so a row written in psql offers nothing unready. Turning one off
hides it from pickers and client inputs at once, refuses publishing an agent whose main language
it is, and drops it from other agents' extra languages at their next publish.
`staged_language_test_tenant_ids` (comma-separated tenant ids, default empty) names our own test
accounts, which are offered each staged language whose sentences are reviewed, for the test call
OPERATIONS §2 L-1 to L-4 require. Never a paying client's account.
D-746 adds three console-managed settings, all applying live. Under Calling limits, Free-trial
test calls: `forwarding_test_second_number` (optional, +91 form) is the second number
a forwarding test rings a client's published number from, so two calls reach it at once; it must
be held in our own account on the engine in use (D-1098), recorded against no client and differ
from `trial_caller_number` (OPERATIONS §2 gate F-5; unset, a test places one call and reports
concurrency untested); `forwarding_test_daily_cap` (default 3, 1..20) is how many forwarding
tests one client may run per IST day. Under Notifications, WhatsApp: `whatsapp_message_inr`
(optional, 0..10 rupees) is what one WhatsApp from Calevate's own account costs us, attested
from Meta's rate card, and prices the absorbed `whatsapp_msg` row of each save-our-number
message (unset, the row is written unpriced; gate F-8).
D-703 adds, all live: `self_serve_trial_days` (default 7, D-853) and `self_serve_trial_free_minutes`
(default 15, D-853), the trial EVERY new account starts with, signed up or invited by an operator
(D-853; console label "Free trial days / minutes for a new account"; the `self_serve_` names are
kept because each is a stored row's key). A trial an operator sets for a client replaces it; under
Integrations,
Google, `google_signin_redirect_uri` (`https://app.calevate.tech/auth/google/callback`,
OPERATIONS gate G-1), `google_cloud_project_number` and the secret `google_picker_api_key`
(gate G-2). `google_sheets_service_account_json` is deleted: Sheets now writes with each
client's own Google account.
D-840 adds, live, under Billing: `credit_pack_expiry_months`, the months after purchase that pack
credit lapses. Since D-897 (27 Oct 2026) it defaults to 12 and `billing/credit_expiry.
TERMS_REVISION_STATING_EXPIRY` names Terms revision 19, whose clause 6.1 promises 12 months: a
value under 12 is refused (`credit_expiry_shorter_than_terms`), a longer one or none is allowed
and applies only to credit bought afterwards. Credit bought before 27 Oct 2026 never expires. The wallet top-up fee, the payment
gateway's fee and a console-rented number's rent are not settings: they are attested, dated rows
(`platform_cost_attestations`) on the ops Per-minute rates panel.
`ENGINE_INTAKE_KEK` is env-only, in `ENV_ONLY_REASONS`. No BYOK provider key is stored
under a ThinnestAI setting: full (`scope: all`) BYOK is not on sale (D-681), and the Studio
rung's voice-only BYOK sends our Cartesia key to ThinnestAI: switched on in our developer
workspace for free-trial agents (on "Studio ready", D-727), and in the customer workspace of
each paying client that uses Studio (at its first Studio publish, D-717), and again to every one of them
through the outbox when `cartesia_api_key` is rotated, where it is stored encrypted (`thinnest-findings/mirror/snapshots/2026-10-07b/pages/
api-reference/bring-your-own-keys.md:77-78`; `docs/THINNEST-INTEGRATION.md` §4a).
The ThinnestAI keys appear in the console's Calling section with plain labels, and
`/healthz/ready` names `THINNEST_API_KEY`, `ENGINE_INTAKE_KEK`, `WEBHOOK_BASE_URL` and
`ENGINE_ACTIONS_BASE_URL` on `ENGINE=thinnest` when one is missing or unusable (D-682).
The auto-healer (D-701, 9 Oct 2026) adds six console-managed settings, all applying live.
Under Auto-healer: `healer_enabled` (default on) is the global kill switch, which stops every
automatic repair, line hold and scheduled repair sweep except the agent settings check that
also enforces the truthful-answer rule; `healer_paused_playbooks` (comma-separated playbook
keys, `apps/api/healer/playbooks.py`) pauses individual playbooks, and the healer page flags
a key no playbook has; `healer_founder_whatsapp` (optional, E.164) is where alarm pages go on
WhatsApp, and is messaged only when it was set here, which is the founder's opt-in record.
D-985 (12 Nov 2026) adds these under Auto-healer, Fixing mistakes in scripts, all live, read
by the `call_mistake_fix` playbook (`apps/workers/mistake_fix.py`):
`call_mistake_fix_max_attempts` (default 2) drafts per agent and mistake;
`call_mistake_fix_wait_minutes` (30) between looks while a fix waits; and
`call_mistake_fix_max_waits` (48) looks before a person is asked. D-1089 (2 Dec 2026) adds
these under Auto-healer, Fixing speech habits in agents, all live, read by the
`speech_habit_fix` playbook (`apps/workers/speech_heal.py`): `speech_heal_min_calls` (2, 1 to
50) calls a habit must show on since the agent's block in force before the block is written
with it; `speech_heal_watch_calls` (8, 2 to 100) calls watched after a block goes in;
`speech_heal_fixed_max_calls` (1, 0 to 50) of those that may still show a habit for it to
count as fixed; `speech_heal_worse_per_100_calls` (50, 0 to 1,000) rise in the agent's other
mistakes that puts the block back; `speech_heal_block_max_chars` (600, 200 to 1,500) the
longest block; and `speech_heal_calls_read` (20, 2 to 100) the agent's newest calls read for
its habits' words. D-1005 retired
`call_mistake_fix_clean_calls`, `_compare_calls` and `_worse_per_100_calls` with the watch of a
fix the healer put live itself. D-989 (13 Nov 2026) adds `script_mistake_repair_passes` (2,
live), the repair rounds Pip may spend on the lines the mistake checks still find in a script
it wrote (`apps/workers/script_proposal.py`, 0 checks and reports only); its sweep settings
`script_check_sweep_*` were retired by D-1005 with the sweep. Under Assistant, `script_edit_repair_rounds`
(2, 1 to 5, live) is how many times Pip may repair its own change to a script, when a part
breaks a rule or the answer comes back in the wrong shape, before the parts still broken are
put back as the owner had them (`apps/workers/script_assist.ask_json`).
`campaign_delete_started` (on, live, high risk) lets a client delete an archived campaign that
already called people, for the build phase only (founder, 16 Nov 2026); its calls, recordings,
charges and ledgers stay, its list of people and materials go (`campaigns/archive.delete_campaign`).
Turn it off before launch.
`campaign_script_repair_rounds` (2, 1 to 5, live) is how many times Pip may repair a campaign
script it wrote before giving up; the standby is never asked, since its 4,096-token ceiling cuts a
whole Telugu script off (`apps/workers/campaign_script.py`).
`caller_memory_calls_recalled` (3, 1 to 10, live, D-1098) is how many of a person's last calls an
agent that remembers callers is told about, on an engine that keeps no memory of its own.
D-1101 (3 Dec 2026) moves numbers of our own call loop out of code, each default the old value and
all live from the next call: `own_loop_ring_seconds` (30, 15 to 60) and `hand_over_ring_seconds`
(30, 10 to 60), how long a dialled phone and the person a caller is put through to are rung;
`own_loop_opening_wait_ms` (4,000, 500 to 10,000), the silence after which an opening held for a
hello starts; `own_loop_goodbye_wait_ms` (1,500, 500 to 10,000), `own_loop_nudge_answer_ms` (4,000,
1,000 to 20,000) and `own_loop_wrap_up_seconds` (30, 10 to 120), how a call ends
(`docs/VOICE-WORKER.md`); `stopped_agent_call_seconds` (60, 30 to 300) and
`stopped_agent_silence_seconds` (8, 3 to 30), the bounds of a call to an agent stopped for credit.
`in_call_knowledge_passages` (4, 1 to 10) and `in_call_knowledge_chars` (2,400, 500 to 8,000) bound
what one search of a business's knowledge gives an agent during a call, on every engine that
searches through us. `bolna_backup_stt_model` (`gemini-3.5-transcribe-live`) and
`bolna_backup_llm_model` (`sarvam-105b-conversations`) are the models that take over on Bolna when
the one that hears or answers fails; saving one republishes every live agent on Bolna.
D-987 (13 Nov 2026) adds, all live, read per healer tick or scored window:
under Moving an agent off a failing voice (`voice_fallback`, `apps/workers/voice_fallback.py`)
`healer_voice_probe_max_chars` (40), `healer_voice_probe_minutes` (10),
`healer_voice_restore_probes` (3), `healer_voice_clear_recovery_minutes` (60),
`healer_voice_clear_recovery_calls` (3), `healer_voice_clear_blind_restore_minutes` (360),
`healer_voice_watch_minutes` (120), `healer_voice_switch_window_minutes` (360),
`healer_voice_breaker_agents` (3) in `healer_voice_breaker_minutes` (60),
`healer_voice_candidates` (3); under Paging `healer_page_repeat_minutes` (60),
`healer_page_spread_agents` (2); under Silent and dropped calls `healer_silent_call_seconds`
(10), `healer_dead_air_seconds` (8), `healer_dead_air_count` (3),
`healer_repeat_call_minutes` (10), `healer_repeat_call_count` (2),
`healer_repeat_call_window_minutes` (60), `healer_domain_agents` (2),
`healer_domain_window_minutes` (30); under Call success objective
`healer_slo_target_permille` (990), `healer_slo_fast_burn_tenths` (144) over
`healer_slo_fast_long_minutes` (60) / `healer_slo_fast_short_minutes` (5),
`healer_slo_slow_burn_tenths` (60) over `healer_slo_slow_long_minutes` (360) /
`healer_slo_slow_short_minutes` (30), `healer_slo_min_calls` (10); under Kill switches
`healer_shadow_playbooks` (empty), `healer_new_playbook_shadow_days` (0),
`healer_action_breaker_count` (30) in `healer_action_breaker_minutes` (10),
`healer_summary_hours` (24); under Watching calls after a change
`healer_publish_watch_calls` (5), `healer_publish_watch_hours` (24),
`healer_publish_watch_drop_points` (25).
Under Notifications, WhatsApp: `whatsapp_template_healer_page`,
`whatsapp_template_line_notice` and `whatsapp_template_line_restored` name the three utility
templates (OPERATIONS §2 gate H-1). No new secret: the healer sends through the WhatsApp
credentials D-91 already declared.

D-944 (30 Oct 2026) adds two live settings. Under Notifications, WhatsApp:
`whatsapp_template_owner_digest` (default `calevate_daily_summary_v1`) names the utility
template of the owner's daily summary (OPERATIONS §2 gate H-5). Under Voice engine:
`public_quality_page_enabled` (default off) says whether a public page may show the fleet's
weekly reply speed by language; the founder has not decided to publish one, no public route
serves the figures, and the admin Reply speed by language screen shows the flag beside the
data such a page would use.

W12.3 (28 Nov 2026) adds two live settings under Notifications, Client support:
`support_contact_phone` (+91 form) and `support_contact_hours` (free text, at most 80
characters). The client console's Help menu offers "Talk to us" (WhatsApp or a call) only
when both are set; both are unset until the founder names who answers support.

## 5. Data model

Neither table is tenant-scoped. They are PLATFORM state, admin realm only, and they
therefore carry no `tenant_id` and are exempted in `check_rls_coverage` **with a written
reason**, the same way `audit_log` and `engine_agent_routes` already are. Per-tenant
credentials are a different table and a different problem — see §11.

```sql
-- Core config. Plaintext, readable, revertible.
CREATE TABLE platform_settings (
    key           text PRIMARY KEY,               -- matches the Settings field name
    value         jsonb        NOT NULL,          -- typed on read against the Settings model
    updated_at    timestamptz  NOT NULL DEFAULT now(),
    updated_by    uuid         NOT NULL REFERENCES admin_users(id),
    note          text                            -- why, for the next reader
);

-- Secrets. Ciphertext only. INSERT-only: a new value is a new VERSION.
CREATE TABLE platform_secrets (
    key            text        NOT NULL,
    version        integer     NOT NULL,
    ciphertext     bytea       NOT NULL,          -- AES-256-GCM(value, DEK, nonce)
    nonce          bytea       NOT NULL,
    dek_wrapped    bytea       NOT NULL,          -- AES-256-GCM(DEK, KEK)
    dek_nonce      bytea       NOT NULL,
    kek_id         integer     NOT NULL,          -- FINGERPRINT of the wrapping KEK, not a counter (D-96)
    last_four      text        NOT NULL,          -- the ONLY plaintext fragment stored
    created_at     timestamptz NOT NULL DEFAULT now(),
    created_by     uuid        NOT NULL REFERENCES admin_users(id),
    retired_at     timestamptz,                   -- set when superseded; never deleted
    PRIMARY KEY (key, version)
);

-- The sentinel every process polls. One row, ever.
CREATE TABLE platform_config_version (
    id       boolean PRIMARY KEY DEFAULT true CHECK (id),
    version  bigint  NOT NULL DEFAULT 1,
    bumped_at timestamptz NOT NULL DEFAULT now()
);

-- Operator-attested vendor prices per LLM model. CONFIG, not a secret (visible,
-- revertible), effective-dated, and append-only: a correction is a new dated row. See
-- the note below and migration c7f1a9e34b62.
CREATE TABLE platform_model_prices (
    model               text        NOT NULL,     -- a key of calevate_shared.engine.LLM_MODELS
    effective_from      timestamptz NOT NULL,     -- when this price becomes authoritative
    input_usd_per_mtok  numeric(12,6) NOT NULL CHECK (input_usd_per_mtok > 0),
    output_usd_per_mtok numeric(12,6) NOT NULL CHECK (output_usd_per_mtok > 0),
    attested_by         uuid        NOT NULL REFERENCES admin_users(id),
    attested_at         timestamptz NOT NULL DEFAULT now(),
    source_note         text        NOT NULL,     -- the invoice/console the figure was read off
    -- D-816: input served from the vendor's prompt cache; NULL = none attested, so cached
    -- input is billed at input_usd_per_mtok. CHECK: NULL or (> 0 and <= input_usd_per_mtok).
    cached_input_usd_per_mtok numeric(12,6),
    PRIMARY KEY (model, effective_from)
);

-- The published SELF-SERVE list rate, effective-dated (D-492). Same family, same shape:
-- a price change is a new dated row, never an edit, so a closed month resolves the rate it
-- was struck at. See the note below and migration d3b81f5c02ae.
CREATE TABLE platform_list_rates (
    rate_key       text        NOT NULL,     -- the Settings field it dates; today only
                                             -- 'self_serve_inr_per_min'
    effective_from timestamptz NOT NULL,     -- when this figure becomes the published rate
    inr_amount     numeric(12,4) NOT NULL CHECK (inr_amount > 0),
    recorded_by    uuid        NOT NULL REFERENCES admin_users(id),
    recorded_at    timestamptz NOT NULL DEFAULT now(),
    source_note    text        NOT NULL,     -- the operator's reason for the change
    PRIMARY KEY (rate_key, effective_from)
);
```

**`platform_secrets` is append-only and joins the hard-rule-4 family** (`usage_events`,
`consent_ledger`, `audit_log`, `credit_ledger`, `one_time_charges`), enforced by the same
trigger pattern and picked up by `check_ledger_immutability`. Rotation is a new version;
the old row is retired, never updated and never deleted. That is what makes "which key was
live when this call was billed?" answerable a year later.

**`last_four` is the only plaintext fragment that touches disk**, and it exists so the
console can show *which* key is installed without being able to show the key.

**`platform_model_prices` is where hard rule 7 meets the two BYOK legs whose prices
nobody here can read** (D-456's `openai` and `google`). A price is the one vendor claim
that reaches `unit_cost_paid`, so `calevate_shared.engine.LlmModelSpec` refuses to make a
model selectable on an unverified price — and every OpenAI and Google pricing page is
egress-blocked from this deployment. The founder's own workflow supplies the missing
evidence: the AUTHORITATIVE billing price is a figure they read off their own vendor
console or invoice and attest here (first-party evidence, and the only figure true for
THIS account). It is CONFIG, not a secret — auditable and revertible, never encrypted —
and it is **append-only and effective-dated** (it joins the hard-rule-4 family with the
SHARED `calevate_forbid_mutation`/`calevate_forbid_truncate` triggers, `ENABLE ALWAYS`,
picked up by `check_ledger_immutability`): a correction is a new dated row, so a
re-rendered invoice resolves the price that was live in the month it is re-rendering
(`ops.model_pricing.attested_model_prices(session, at=…)`, the same effective-dating
`billing/plans.py` gives plans). Azure is the exception that needs NO attestation — D-410
read its price first-hand, so `billing/rates.llm_price_is_billable` treats it as billable
off the verified catalogue figure — which is why the panel shows Azure offerable with no
row here. It is NOT tenant-scoped and carries no `tenant_id`, exempted in
`check_rls_coverage` with a written reason like its siblings.

**`platform_engine_minute_prices` holds the voice platform's POSTED rate per billed minute,
before its wallet top-up fee** (D-678, D-723). It is the same append-only, effective-dated
attestation as the model prices above, for an engine that reports no cost per call
(ThinnestAI). The operator types the figure on the platform's price page or invoice, which
is also what its per-call `costMicro` charges; the meter adds the wallet top-up fee, the payment
gateway's 2.36% on every plan (`billing/engine_minutes.topup_fee`, ThinnestAI email of
12 Oct 2026, VENDOR-STATED; D-754 replaced the 10% / 9% first read), so a figure attested
with the fee already folded in would be charged twice. The ops console's
per-minute panel shows the all-in figure (`inr_per_min_with_fee`) beside each posted rate.

**`platform_list_rates` is what stops a CLOSED month being re-priced by a later rate
move** (D-492). `self_serve_inr_per_min` is what the platform charges a prepaid client for
a calling minute, and `platform_settings` is keyed by `key` — so changing it OVERWRITES the
row and the store that holds the price cannot say what the price WAS. Two money readers
needed exactly that and were reading today's figure for a month already charged at another
one: `billing/service.calling_revenue_inr` on a settled statement (client-reachable at
`GET /usage?month=`) and `workers/pipeline` on a call that settles after the IST month
rolls. This table is the effective-dated home; `platform_settings` keeps its own job, which
is what the platform charges RIGHT NOW, and the ops config route appends a dated row here in
the SAME transaction as the setting it changes. `billing/list_rates.self_serve_rate_at(
session, at=…)` is the only reader, resolved at `billing/plans.month_pricing_instant` by
every caller. **It ships EMPTY and there is no backfill** (hard rule 11): nobody ever
recorded when the price last moved, so the reader falls back to the live `Settings` value
when no row covers the instant — for those months the current rate is the only rate we know,
and dating today's figure to the beginning of time would assert a claim nobody here can make.
History accrues from the first console price change after it landed. Not tenant-scoped, no
`tenant_id`, exempted in `check_rls_coverage` with a written reason like its siblings.

**How an attested price reaches billing** is the seam the catalogue lane defined
(`billing/rates.install_llm_price_attestations`, `agents/llm_models
.install_llm_credential_reader` — a sync, no-argument reader each, installed once at
startup). `ops/pricing_snapshot.py` is the ops side: it keeps an in-process snapshot of
the attested prices and the installed legs, refreshes it off the request path on a poll,
and installs both readers — the same durable-truth-in-Postgres / snapshot-in-front shape
`core/platform_config` uses, and for the same reason (the readers are sync and must not
open a database on the metering path). With no reader installed the seam defaults to
Azure-only and the catalogue's verified prices, exactly as the platform billed before the
seam existed. **The offerability rule the console renders and the seam encodes: a model is
offerable only when its provider credential is installed AND its price is billable** (an
operator attestation, or the catalogue figure being a first-hand vendor reading).

## 6. Resolution and propagation — no restart, no SSH

The problem: `get_settings()` is `@lru_cache`d today, and four processes read it (api,
voice-runtime, workers, plus the pilot CLI). A value changed in the console must reach all
of them quickly, and **voice-runtime must not pay a database round-trip per webhook**
(hard rule 3: ack < 500ms, no heavy work).

**The sentinel-key pattern** (as Azure App Configuration does it): every process holds a
cached snapshot plus the `platform_config_version` it was built from. A cheap poll — one
integer read, ≤5s interval, from Redis with Postgres as the source of truth — compares
versions. Equal: keep the snapshot, zero cost. Different: rebuild the snapshot once.

- **Propagation target: under 10 seconds**, everywhere, without a process restart.
- **voice-runtime reads the snapshot, never the database, on the request path.**
- A store that is unreachable **keeps serving the last good snapshot** and alerts — a
  config lookup must never be able to take the phone system down. This is the same
  fail-visible-not-fail-empty doctrine as §52.
- Secrets are resolved lazily and cached with a shorter TTL, because a rotation should
  take effect fast and secrets are read far less often than config.

## 7. API surface

All under the existing admin realm. Permission `platform:config` for §1's left column,
`platform:secrets` for the right — a new permission in `core/rbac.py`, not a reuse of
`admin:tenants`, because the blast radii are not comparable.

| Route | Permission | Notes |
|---|---|---|
| `GET /v1/ops/config` | `platform:config` | every key: current value, source (`env`/`db`/`default`), who set it, when |
| `PUT /v1/ops/config/{key}` | `platform:config` | validated against the `Settings` model before it is stored; a value the app would reject is refused at the boundary, not at the next boot |
| `DELETE /v1/ops/config/{key}` | `platform:config` | revert to code default |
| `GET /v1/ops/secrets` | `platform:secrets` | key, `last_four`, version, who, when, `kek_version`. **No plaintext, ever, on any route.** |
| `PUT /v1/ops/secrets/{key}` | `platform:secrets` | new version; step-up `X-Confirm-Action: set_secret:<key>` |
| `DELETE /v1/ops/secrets/{key}` | `platform:secrets` | appends a REMOVAL version (the key then reads as not set); step-up `X-Confirm-Action: remove_secret:<key>`; refused (422 `secret_set_in_environment`) for a key the environment sets |
| `POST /v1/ops/secrets/{key}/test` | `platform:secrets` | **dry-run against the vendor** before the value goes live — see below |
| `GET /v1/ops/secrets/kek` | `platform:secrets` | active KEK, and how many DEKs are still under another one — `platform_secrets` AND clients' `integration_credentials` (walked per tenant, `tenant_credentials_complete` false when the walk ran out of time) |
| `POST /v1/ops/secrets/kek/rewrap` | `platform:secrets` | KEK rotation: re-wrap every DEK in both stores under the new KEK; step-up `X-Confirm-Action: rewrap_platform_keks` |
| `GET /v1/ops/model-prices` | `platform:config` | every catalogue model: provider, reference price (greyed pre-fill), attested price if any, and offerability (credential installed? price billable?) |
| `POST /v1/ops/model-prices/{model}` | `platform:config` | attest a price as a NEW effective-dated row; step-up `X-Confirm-Action: attest_model_price:<model>`; money sent as a decimal STRING, never a float |

**There is no read-back route and there will not be one.** A console that can display a
credential is a console that leaks every credential through one screenshot or one
compromised session. If an operator needs the value, they hold it already — they are the
one who set it.

**`/test` is the feature that makes this safe to use.** Setting a wrong key today fails
silently until a call drops. The test route asks the vendor a cheap authenticated
question with the *candidate* value before storing it, and reports our own reason code.
Wrong key, refused at the screen, is the difference between this console being a
convenience and being a new outage source.

> ⚠ **AMENDED BY D-101.** Three things on this page are now stale and the code is right:
> the `PUT` is **conditional** — `If-Match` is required (428 without it, 412 when the
> value moved, carrying the current value and who set it), and an identical value is a
> true no-op with no sentinel bump and no audit row; `GET` also returns each key's `etag`
> and a `bootstrap` array naming the keys that can only change with an SSH session and a
> restart; and `applies` has **five** values, not two — `live`, `on_restart`,
> `needs_republish`, `env_only`, `unclassified`. §6's "secrets are cached with a shorter
> TTL of their own" was superseded by D-97: they ride the same sentinel, so a rotation
> propagates on the same poll as a config change.
>
> ⚠ **AMENDED BY D-720 (10 Oct 2026).** `needs_republish` is retired. A setting every live
> agent carries is `live_agents`: saving or reverting it queues a platform-wide live apply
> in the same transaction (`agents/live_apply.queue_live_apply`), every live agent is
> republished and read back at once, a call already in progress finishes on the previous
> value, and the console shows "Applied to N of M live agents" with any that failed
> (`GET /v1/ops/live-apply`). A setting no republish can deliver is `operator_step`, and its
> caveat names the step (`engine`, for one). So `applies`
> has six values: `live`, `on_restart`, `live_agents`, `operator_step`, `env_only`,
> `unclassified`.

## 8. The console

**`admin.calevate.tech/ops/config` — its OWN screen, with its own sidebar entry**, and the
first line of this section used to say these panels sat beside the incident ones on
`/ops`. They did, and the founder's correction to D-457 moved them: "only super admin has
access to ops config panel and it should be added to the sidebar in the super admin
login". A nav entry needs a destination, and one screen carrying three different
permissions could declare only one of them in the nav — `/ops` is `ops:manage` (the
incident levers, held by whoever is on call) while everything below is `platform:config`
or `platform:secrets`, which is change management. The entry is gated on `platform:config`
and is the ONE entry in either console that is ABSENT rather than shown-and-dead for a
session that may not use it (`apps/web/src/app/admin/layout.tsx::renderItem` argues why
this surface is the exception).

The panels — beside the incident ones on `/ops`, which keep outbox replay, DLQ depth,
spend-cap recompute and audit-chain verify:

1. **Engine** — which adapter is live (`thinnest` / `fake`), its capability
   descriptor rendered from the API rather than hard-coded, and its credential status.
   This is the panel that makes the D-94 orchestrator switch a screen action.
2. **Core config** — grouped, each row showing value, source, who, when. A value coming
   from `env` is shown as **read-only with the reason**, because the DB cannot override it
   and a field that silently does nothing is worse than no field. The grouping, each
   setting's plain label and one-line description, and which engine a setting is read by
   are served with the values from `apps/api/ops/config_catalog.py` (`sections`, and per
   field `label`, `description`, `section`, `subsection`, `engine_scope`,
   `used_by_current_engine`); `tests/ops_config_catalog_test.py` fails on a managed key
   with no entry. A closed setting's `options` are exactly the values its validator
   accepts, and a language-model option carries its offer state from
   `agents/llm_models.unofferable_reason`.

   **Each setting is edited with a control derived from its field (D-704).** Every field
   carries a `control` (`apps/api/ops/config_controls.py`): `kind` (switch, segmented,
   select, multi_select, entity_picker, number, money_inr, duration, percent, phone_in,
   phone, url, email, text), bounds as decimal strings, `step`, `unit`, the field's own
   `pattern` and lengths, a `placeholder` and `help` line, the `source` of an entity
   picker, and `risk` (`high` / `standard`) with its reason. Options carry a human `label`
   and `hint`. Only what the annotation cannot say lives in
   `config_catalog.CONTROL_HINTS` and `HIGH_RISK`; a plain string becomes a text box only
   when `config_controls.FREE_TEXT` gives the reason, and
   `tests/ops_config_controls_test.py` fails on any setting that would otherwise fall
   through. The control guides input; the PUT still validates against the `Settings`
   field and nothing else.

   Entity pickers read their choices live and never fall back to a text box when the read
   fails: the shared trial number (`GET /v1/ops/trial-number`, ThinnestAI's numbers in
   our developer workspace minus those recorded to clients, with each number's label and
   the agent that answers it), our developer workspace (`GET
   /v1/ops/config-sources/thinnest-workspace`, ThinnestAI's `GET /workspace`), the
   clients in the shadow comparison (`GET /v1/admin/tenants`) and the pausable healer
   playbooks.

   The change drawer shows the value in force, the typed control, inline checks from the
   control and the server's own field errors, a before → after preview, when the change
   applies, and the reason (presets plus free text; it is the audit entry). A `high` risk
   setting asks for the new value to be typed back; any other is saved with one press
   after the preview. Both send the same `X-Confirm-Action` and `If-Match`. The row shows
   the label, a one-line description, the value in human form, "Default" / "Changed by
   <name> on <date>" / "Locked by the server", and when a change applies; the key, the
   environment variable and the raw value are under "Technical details".
3. **Secrets** — key, last-4, version, who, when. Set (write-only), test, rotate.
4. **Key management** — KEK version, how many DEKs are wrapped under each, and the rewrap
   action with its progress.
5. **Model prices** — every catalogue model with its leg, its offerability, and the
   per-million-token price billing charges. The founder enters the figure their own
   vendor invoice states; the catalogue's reference figure is shown greyed as a pre-fill
   to confirm against, never as the value (money is a decimal STRING end to end, never a
   float). Gated on `platform:config` like Core config — a price is configuration, not a
   credential — so it sits beside the settings rather than the secrets.

Every destructive or credential-touching action follows the repo's existing step-up
pattern (`X-Confirm-Action`), and every one writes `audit_log` in the same transaction as
the change — money's rule, applied to credentials.

## 9. Audit

Every write records: actor, key name, action, old version → new version, source, IP, and
the operator's stated reason. It records **no value and no fragment beyond `last_four`**.

The audit rows land in the existing hash-chained `audit_log`, so "who changed the Bolna
key on the day the margin moved" is answerable and tamper-evident. New action names:
`platform.config_set`, `platform.config_reverted`, `platform.secret_set`, `platform.secret_removed`,
`platform.secret_tested`, `platform.kek_rewrapped`, `platform.model_price_attested` (the
model, the two USD-per-Mtok figures, the instant it takes effect and the operator's stated
source — no secret, no PII).

## 10. The trade, stated plainly

**Today, stealing every vendor credential requires VPS access. After this, one
compromised admin session is enough.** That is a real reduction in security, bought with
real operational convenience, and it should be made knowingly rather than discovered.

Accepted because the mitigations are already in place and are not hypothetical:

- admin realm MFA is mandatory for every admin token (D-68);
- `platform:secrets` is a distinct permission, held by fewer people than `admin:tenants`;
- no route returns plaintext, so a session gives write access, not read access — an
  attacker can break the system but cannot quietly exfiltrate the keys;
- every write is audited into a hash-chained ledger;
- `env` still overrides the database, so an operator with VPS access can always take
  control back from a compromised console.

**Residual risk, unmitigated and recorded:** an attacker with an admin session can
*replace* a vendor key with one they control — e.g. pointing our engine at their own
account. The `/test` route makes that easier to do convincingly. Detection, not
prevention, is the answer: the audit row plus an alert on every `platform.secret_set` in
production.

## 11. Its twin: per-tenant credentials

The Meta Lead Ads slice needs a Page access token **per tenant** — the same problem one
level down. It must not grow a second mechanism. The rule: **`platform_secrets` is the
crypto implementation; a tenant-scoped `tenant_secrets` table reuses the same envelope
module, the same KEK, and the same append-only doctrine, and adds `tenant_id` + FORCEd
RLS.** Two tables because the access rules genuinely differ; one encryption module,
because two ways to encrypt a secret is how one of them ends up wrong.

## 12. Guardrails that must change

- **`check_env_parity`** compares `.env.example` against code reads. It must learn the
  new source of truth: a key managed in the console is *declared* there, not missing.
  Without this, the guardrail fails the day the first key moves — and the temptation
  would be to weaken it.
- **New guardrail: `check_bootstrap_keys`** — the §4 list may only be read from the
  environment. A future change that lets `APP_ENV` resolve from the database must fail
  CI, loudly, because that is a security-posture inversion that would look like a
  refactor.
- **`check_ledger_immutability`** picks up `platform_secrets` automatically once its
  trigger exists — verify it does rather than assuming.
- **`check_rls_coverage`** needs both new tables in its exempt-with-reason list, and the
  reason must say *platform-scoped, admin realm only*.

## 13. Build order

Each phase is independently shippable and independently useful. No phase leaves a
half-wired seam.

| Phase | What lands | Done when |
|---|---|---|
| **1** | envelope module (`core/envelope.py`), `PLATFORM_KEK` resolution reusing D-86's ladder, unit tests incl. wrong-key, short-key, tampered-ciphertext | encrypt/decrypt round-trips and every failure mode refuses by name |
| **2** | `platform_settings` + version sentinel + resolution order + the cached snapshot with sentinel polling | a value changed in psql reaches all four processes in <10s with no restart |
| **3** | config routes + the ops console config panel | an operator changes a calling window from the screen |
| **4** | `platform_secrets` + append-only trigger + secret routes + `/test` | a wrong key is refused at the screen, not at the next call |
| **5** | KEK rotation + rewrap + the key-management panel | a rotation completes and every old DEK is re-wrapped, verified by a test |
| **6** | guardrail changes (§12) + `.env.example` reduced to the bootstrap 6 + DEPLOYMENT and DEV-SETUP updated | `make guardrails` green with the new source of truth |

## 14. Open questions, honestly listed

1. **Where does `PLATFORM_KEK` itself come from on a fresh VPS?** Today: generated once
   and pasted into `.env` by the operator. That is acceptable and is what the backup
   runbook already assumes for the age identity — but it means the KEK is in the same
   backup-and-restore story as the `age` key, and §13 phase 1 should say so.
2. **Does a KEK rotation need the app quiesced?** Re-wrapping is a write per secret
   version. Almost certainly not, with a version column and read-old/write-new — but it
   is a money-adjacent concurrency question and gets a CAS, not a hope.
3. **Should `AUDIT_CHAIN_SECRET` move into the store?** It is the one credential whose
   compromise undermines the audit of the store itself. Leaning **no** — keep it in the
   bootstrap set. Decide before phase 4.
4. **Alerting on `platform.secret_set` in production** — which sink, and does it page?
   §10's residual risk rests on it, so it is not optional.
