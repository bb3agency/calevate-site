# Hardcoded audit: numeric limits, defaults and settings (29 Nov 2026)

Lane `dyn/numeric-limits`, D-1064. Scope: `calevate_shared/config.py`, `ops/config_catalog.py`,
per-tenant and per-agent overrides, billing limits, engine tuning defaults and module constants
in `apps/api/**` and `apps/workers/**`. Line numbers are at base 859417903 (release 0.7.4).

Method: every module-level numeric constant and `timedelta` constant in `apps/api`,
`apps/workers` and `packages/shared` (318 numeric, 39 `timedelta`) was listed and each one a
business or an operator would reasonably need to move was read in context. Request-size caps,
page sizes, timeouts, lease and retry intervals, crypto parameters and batch budgets are
technical bounds that protect the service, not choices that vary per business; they are not
listed one by one below and stay constants.

Counts: **23 found**; **10 fixed** (9 new console settings, and the filler delay gained
per-agent and per-account values over its existing console setting); **13 deliberately left
platform-wide** with the reason. A further **5 were already dynamic** before this lane and are
named so nobody re-does them.

## Fixed

| # | Was (file:line) | Hardcoded | Wrong for | Now driven by |
|---|---|---|---|---|
| 1 | `apps/api/agents/call_handling.py:101` `TURN_SILENCE_DEFAULT_MS = 250` | The pause before an agent replies for every agent whose own and account values are unset | An operator who finds a better platform level for slow-dictating callers (numbers, addresses) had to deploy | Console `thinnest_turn_silence_ms` (200-3000, default 250, applies to live agents); per-agent and per-account values unchanged |
| 2 | `call_handling.py:108` `NUDGE_COUNT_DEFAULT = 1` | Times an agent asks a quiet caller whether they are there | Same, a deploy per change | Console `thinnest_nudge_count` (1-5, default 1) |
| 3 | `call_handling.py:109` `END_AFTER_SILENCE_DEFAULT_S = 20` | Silence before hang-up | Same | Console `thinnest_end_after_silence_seconds` (5-180, default 20) |
| 4 | `call_handling.py:112` `REASK_AFTER_DEFAULT_MS = 5000` | When an unanswered question is asked again | Same | Console `thinnest_reask_after_ms` (1500-10000 in tenths, default 5000). "Never" stays an agent or account choice only |
| 5 | `packages/shared/src/calevate_shared/config.py:617` `thinnest_thinking_delay_ms` (console only) and `apps/api/agents/service.py:1127` | The quiet before a filler line was one value for every agent of every business | A business whose answers need a lookup wants the line sooner; one whose callers hear "one second" before every reply wants it later (D-1061 moved it for everyone to fix one client) | Per agent `agents.thinking_delay_ms`, per account `organizations.default_thinking_delay_ms`, then the console (migration `d4a8c2e6f1b3`). API: the call-handling GET/PATCH/PUT/all-agents routes and the admin twins. Screens: agent Settings (Just this agent / All my agents), operator agent page, operator account defaults |
| 6 | `apps/api/agents/models.py:181` `CALL_CAP_DEFAULT_S = 600` | Longest call of an agent with no length of its own | Raising it platform-wide (say for a real-estate business whose calls run long) needed a deploy | Console `agent_call_cap_default_seconds` (60-3600, default 600) through `agents/service.call_cap_default_s`, held to the engine's ceiling (ThinnestAI 20 min). Per-agent `agents.max_call_duration_s` unchanged |
| 7 | `apps/api/billing/payment_routes.py:233` `MIN_TOPUP_INR = 100.00` | Smallest top-up, first payment and recharge | An operator changing payment policy needed a deploy, and the web mirrored the number by hand (`apps/web/src/lib/api/billing.ts:67`) | Console `wallet_topup_min_inr` through `billing/topup_band`; served on `GET /v1/billing/topups/capability` as `min_topup_inr`; the top-up form reads it |
| 8 | `payment_routes.py:234` `MAX_TOPUP_INR = 100000.00` | Largest self-serve top-up | Same | Console `wallet_topup_max_inr`, served as `max_topup_inr`. A save that puts the floor above the ceiling is refused (`topup_band_inverted`) |
| 9 | `apps/api/billing/service.py:108` `LOW_BALANCE_INR = 200.00` | Low-credit warning line for every client that has not set its own | Same (per-client override already existed) | Console `wallet_low_balance_default_inr` through `billing/service.platform_low_balance_line`; per-client `organizations.low_balance_alert_inr` unchanged |
| 10 | `apps/api/quality/models.py:31` `QA_SAMPLE_RATE = 0.05` | Share of each client's calls drawn for review each week | An operator widening review for a new client wave needed a deploy | Console `qa_sample_percent` (1-100, default 5) through `quality/sampling.qa_sample_rate` |

Every console setting above has its `config_catalog` entry (label, one-line description, unit
and range hint) and its `AppliesRule`; the defaults equal the old constants, so nothing moves on
the wire until an operator saves another value. Money settings are `Decimal` with
`decimal_places=2` (new fields, so no stored or env value can fail boot on precision; the 0.7.3
note about four-decimal env values concerns fields that predate the bound).

## Already dynamic before this lane

| Value | Where | Driven by |
|---|---|---|
| Free trial days and minutes | `config.py:791-792`, `billing/trials.py:205-211` | Console `self_serve_trial_days`, `self_serve_trial_free_minutes`; an operator's own trial per client sets both per tenant |
| Trial test calls, trial call length, Studio minutes | `config.py:720-733` | Console `trial_daily_call_cap`, `trial_call_max_seconds`, `trial_studio_minutes` |
| Filler repeat, temperature, interrupt words, "still there?" wait, timer pause, opening wait | `config.py:560-621` | Console settings (dyn-limits, 86e996ed8, and earlier) |
| Campaign pace, tries, retry gap, follow-up days | `config.py:245-258`, `:1947` | Console settings with code ceilings |
| Calls at once per client | `tenancy/call_lines.py:52-53` | Per tenant `organizations.call_lines`; the platform defaults (2 paid, 1 trial) were not moved in this lane |

## Deliberately left platform-wide

| Value (file:line) | Why it stays |
|---|---|
| Call-setting ranges, `agents/models.py:186-239` (`CALL_CAP_MIN_S/MAX_S`, `TURN_SILENCE_*`, `NUDGE_*`, `END_AFTER_SILENCE_*`, `OPENING_WAIT_*`, `REASK_*`, new `THINKING_DELAY_*`) | Vendor ranges of ThinnestAI's `voice` fields, each cited at the constant (update-agent snapshots 2026-10-13..2026-11-12; email 12 Oct 2026). Mirrored by DB CHECKs |
| Studio and Clear voice speed and volume ranges, `agents/models.py:238-276` | Vendor ranges (`set-agent-byok-voice.md:587-627`) |
| `MANDATE_MAX_DEBIT_INR` ₹15,000 (`billing/razorpay_api.py`) | Per-debit limit without extra authentication for e-mandates (cited in `billing/auto_recharge.py:40-41`). Regulatory and vendor |
| `GST_RATE_PCT = 18` (`billing/invoice.py:85`) | Law |
| `RECORDING_FLOOR_DAYS = 90` (`apps/workers/retention.py:161`) | TRAI floor (SEC-COMP §1), duplicated from the DB CHECK on purpose |
| `BACKUP_WINDOW_DAYS = 35` (`compliance/deletion.py:408`) | Must equal the ops backup prune window stated on the erasure certificate |
| `INQUIRY_CONSENT_WINDOW_DAYS = 7`, `APPLICATION_CONSENT_WINDOW_MONTHS = 3`, `RECONSENT_LOCKOUT_DAYS = 90`, `RIGHTS_RESPONSE_DAYS = 90` (`compliance/models.py:228-248`) | TCCCPR amendments and DPDP Rules, cited at each constant |
| `TRANSACTIONAL_WINDOW = 30 min` (`ingest/service.py:146`) | TCCCPR Regulation 2(bt); evidence class REPORTED at the constant, so it is not a value an operator should tune |
| `MESSAGING_CONSENT_VALIDITY_DAYS = 365` (`compliance/consent.py:144`) | Consent policy argued from TRAI, DPDP and Meta guidance at the constant; a compliance decision, not a business preference |
| Complaint-spike guard `MIN_OPTOUTS`, `RATE`, `WINDOW_HOURS` (`campaigns/complaint_spike.py:101-107`) | A compliance brake anchored on TRAI's complaint trigger; making it console-tunable would let it be loosened without review |
| `MAX_CALLBACK_DEPTH = 2`, `CALLBACK_WINDOW_DAYS = 7` (`crm/service.py:3404-3405`) | Protects the person being rung (three chained call-backs is a robot phoning someone three times); the same for every business |
| `PLATFORM_AI_BRAKE_INR = 25000` (`billing/ai_quota.py:391`) | The brake on our own AI key; `billing/platform_ai.py:304` makes a change a reviewed code change on purpose |
| `KNOWLEDGE_CHAR_BUDGET = 1500` (`agents/t0.py:84`), call-length typo bounds `MAX_HORIZON`, `GRACE`, `MIN_LEAD`, `MAX_AHEAD` (`campaigns/scheduling.py:184-206`, `calling_window.py:63-69`) | Prompt-size budget and typo guards, argued at each constant; not per-business choices |

## Not done in this lane

- Pip's `agent_settings_set` does not offer `thinking_delay_ms`, as it already does not offer
  `opening_wait_ms` or `reask_after_ms`; the field is in Pip's read of an agent's call handling
  (it iterates `SETTING_FIELDS`). Adding it is a Pip tool-schema change with its own prompt-size
  budget test.
