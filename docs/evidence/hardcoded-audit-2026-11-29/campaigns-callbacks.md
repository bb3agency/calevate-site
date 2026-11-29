# Hardcoded audit: outbound campaigns, call-backs and calling policy (29 Nov 2026)

Area: `apps/api/campaigns/`, `apps/workers/campaign_dispatch.py`, `apps/workers/callbacks.py`,
`apps/workers/after_call_callbacks.py`, `apps/api/callbacks/`, `apps/api/follow_ups/`, the lead
calling plan (`apps/api/ingest/lead_policy.py`, `policy_routes.py`), and the campaign set-up,
results and Leads & hours screens.

Counts: **14 found**, **7 fixed**, **7 deliberately left** (platform-wide, legal, statistical,
already per-campaign, or another lane's).

Line numbers are at release 0.7.4 (`859417903`), before this lane's change.

## Fixed

| # | Where (0.7.4) | What was fixed for everyone | Wrong for | Now driven by |
|---|---|---|---|---|
| 1 | `apps/api/campaigns/service.py:791` `campaign_window_open`, `:834` `holiday_today`; `apps/workers/campaign_dispatch.py:852` | A campaign called every day of the week. The business's calling days on Leads & hours (`lead_call_policies.days`) were read only for new leads; holidays were shared, days off were not. | Any business closed on a weekday or Sunday (a shop shut on Tuesdays, a clinic on Sundays). | `campaigns.calling_days` (new, per campaign); NULL follows the business's calling days. Resolved in one SQL expression, `campaigns/business_window.effective_hours_sql`, read by the dispatcher's plan, the per-dial re-check (`campaign_dialable_now`), the retry spreader, call-backs released from a pause, the after-call booking, the schedule's first-dial answer and the campaign screen. |
| 2 | `apps/api/campaigns/service.py:799` (NULL `calling_hours` = platform window) | A campaign that set no hours of its own called 09:00-21:00, ignoring the business's own calling hours. | Any business whose hours are narrower than the legal window (a shop open 10-7). | The same resolver: NULL `campaigns.calling_hours` follows `lead_call_policies.hours_start/hours_end`. A campaign's own hours still win, inside the platform window. |
| 3 | `apps/web/.../campaigns/campaignForm.ts:144-145` | "Set hours" on the draft edit page started at a fixed 10:00-18:00, and "Any time" was labelled with the platform window. | Every business whose hours are not 10-6. | `EditCampaignScreen` starts "Set hours" from the campaign's own hours, else the business's (`ProgressOut.business_hours`); the choice reads "Business hours". |
| 4 | `apps/web/.../campaigns/OtherCallSettings.tsx:81-108` | The campaign screen's "When to call" started from the platform window, had no days, and treated "equal to the platform window" as "no hours of its own". | As 1 and 2. | Starts from the campaign's resolved window; day chips; saving the business's own hours and days sends null so the campaign keeps following them; "Use business hours" button when it differs. `callingHoursText`/receipt wording (`callingWindow.whenWords`) names the days and the business's hours. |
| 5 | `apps/api/callbacks/service.py:78` `GRACE = 2h` | Every business's call-backs were tried for exactly two hours past the promised time, then settled missed. | A business whose callers expect a later call (a busy service desk), or one that wants it dropped sooner. | `lead_call_policies.callback_grace_minutes` (new, 30-360, default 120), set on Leads & hours "Call-backs"; read per call-back by `expire_stale`, and by the after-call default slot's latest hour. `GRACE` stays as the default. The six-hour ceiling keeps the module's own rule: a call-back promised at 20:00 never survives into the next morning. |
| 6 | `apps/workers/after_call_callbacks.py:66-67, 83-97` `DEFAULT_EARLIEST 10:00`, `DEFAULT_LATEST 19:00`, `+1 day` | A caller who asked to talk again without naming a time was rung the next day, 10:00-19:00, any day of the week. | A business closed the next day, one with other hours, one that wants a longer gap. | `lead_call_policies.callback_default_days` (new, 1-7, default 1); bounds from the business's hours (`default_bounds`: an hour after opening to its grace before closing, 10:00-19:00 with the defaults); the day moves past the business's days off and holidays. A time the caller named is kept as named. |
| 7 | `apps/api/ingest/policy_routes.py` card wording; `CallingPlan.tsx` | Leads & hours said its hours were for new leads only. | Every owner setting hours expecting them to apply to their campaigns. | The card says campaigns use these hours unless one sets its own, and gains the Call-backs group (fix 5, 6). |

Migration: `d6f2b8a4c1e7` (revises `c2e8f4a6b9d1`): `campaigns.calling_days text[]` with the
same CHECK shape as `lead_call_policies.days`; `lead_call_policies.callback_grace_minutes` and
`callback_default_days` with range CHECKs. Existing tables, existing RLS. Reversible.

## Deliberately left platform-wide

| # | Where | Value | Why it stays |
|---|---|---|---|
| A | `calevate_shared.calling_window.DEFAULT_WINDOW`, `compliance/service.within_calling_hours`, `campaigns/service.validated_window` | 09:00-21:00 IST | The legal calling window (TRAI), enforced per dial by the compliance gate whatever a business or campaign sets. Business and campaign hours only narrow it. |
| B | DNC scrub and the gate's refusals (`compliance/service.check_dispatch`) | — | Law (TRAI/DPDP) and hard rule 5; never switchable. |
| C | `campaigns/service.py:178` `DEFAULT_RETRY_POLICY` (3 tries, 30 then 120 min), `:188` `RETRY_GAP_MENU`, console `campaign_max_retry_attempts` / `campaign_retry_gap_max_minutes` | — | Already per campaign: every campaign stores its own `retry_policy`, set on "If nobody answers". The menu and ceilings are the platform's guard against repeated-call patterns; the default only seeds a new campaign. `concurrency` (3) and `skip_recent_days` (7) are per campaign the same way. |
| D | `campaigns/call_timing.py:23` `BLOCK_MINUTES = 180`; `campaigns/diagnose.py:30-41` (`WINDOW_DAYS`, `MIN_JUDGED_CALLS`, `MIN_ANSWERED_CALLS`, `EARLY_HANG_UP_S`, `TOP_MISTAKES`) | — | Statistical design of best-hours and the Improve tab (fixed grid to keep comparisons few; minimum samples before a bar is shown). Not a business preference. |
| E | `campaigns/brief.py:25-28` `PURPOSE_MAX 90`, `GOAL_MAX 50` | — | Vendor limit: the reason rides one Place Call variable cut at 150 characters (`CALL_VARIABLE_VALUE_MAX`, D-905, VERIFIED docs.thinnest.ai place-call 27 Oct 2026). |
| F | `callbacks/service.py:85` `RETRY_AFTER 5 min`, `:91` `STUCK_DIALING_AFTER`; `campaign_dispatch.py` tick, lease, settle waits; `scheduling.py:195-211` `GRACE 24h`, `RECURRENCE_CATCHUP`, `PUT_LIVE_RETRY`; `workers/callbacks.py:63` `MAX_PER_TICK` | — | Internal machinery pacing (retry cadence inside a grace, reapers derived from the call cap, start retries). No owner-visible meaning. |
| G | `campaigns/models.py:38` classifications, `service.py:158` dialable set | promotional / service | TRAI classification; transactional is refused by law (D-773). |

Checked and not hardcoded: goal suggestions (`BriefFields.useGoalSuggestions`) come from the
agent's own drafted outcomes; results headings ("How calls went", "What calls led to", "What
people said", "Goal reached" only when the campaign has a goal) and the per-field breakdown
come from each campaign's outcomes and fields; follow-up steps carry their own times
(`WaitStep.at`, editable per step) and their calls already keep to the business's hours
(`follow_ups/runner.hours_plan` -> `lead_policy.align`).

## Noted for other lanes (not changed here)

- `apps/web/.../campaigns/flowLayout.ts:55` colours a script branch green by English words,
  including "installed" (an app-install campaign's word). English-only, and a script canvas
  concern: the scripts lane.
- `apps/api/copilot/diagnostics.py:743` and `console_reads.py:907` print the campaign's own
  `calling_hours` (or the platform window) when explaining "waiting for calling hours"; they
  should read `ProgressOut.business_hours`/`calling_days` now that a campaign can wait for its
  business's hours or days. Copilot lane. Pip's campaign settings tool
  (`copilot/campaign_actions.py:167`) sets hours but not `calling_days`.
- `apps/api/campaigns/results.py` / `CampaignResults.tsx:101`: the "Interested" figure's hint
  says hot leads "reached a goal"; hot is a lead status, the goal is `calls.goal_reached`.
- The in-call call-back action offers any time inside the platform window
  (`calevate_shared.calling_window.resolve_slot`), not the business's hours or days. The engine
  / in-call lane owns that offer; a time the caller named is a promise and this lane keeps it.
