# Hardcoded audit: CRM, lead stages, notifications and owner summaries (29 Nov 2026)

Lane: `dyn/crm-stages-notifications`. Scope: `apps/api/crm/`, the stage ladder and its
labels, owner alerts (email, WhatsApp), the daily and weekly summaries, team alerts, the
campaign-finished notice, CRM fan-out payloads and contact-list import mapping.

Counts: **22 found, 17 fixed, 5 left on purpose** (platform-wide, versioned legal text, or
another lane's surface; each says why).

What drives the dynamic values now:

- `organizations.lead_stage_labels` (JSONB object, stage key to name; `{}` = the platform's
  names). Read by `crm.stage_labels.stage_labels`, cleaned by
  `crm.lead_definition.clean_stage_labels`, served by `GET/PUT /v1/lead-stages`, offered
  from the business's own outcomes and campaign goals by `GET /v1/lead-stages/suggestions`,
  set on Settings > Lead details > "Stage names". The stage KEYS never change.
- `organizations.contact_import_columns` (JSONB array of `[folded header, role]`, newest
  last, at most 100). Read and merged by `crm.import_columns`, served by
  `GET/PUT /v1/contact-import/columns`, chosen on the contact editor's "Which column is
  which?" step and saved on confirm.
- The business's caller noun (`tenancy.caller_words`) and its campaigns' own goals, both of
  which already existed and are now also read by the weekly summary and the
  campaign-finished notice.

Migration: `d4b7e2a9c3f6` (down_revision `c2e8f4a6b9d1`), two columns on `organizations`
(already FORCE-RLS; columns add no policy), each with a JSON-type CHECK; downgrade drops
both.

## Fixed

| # | file:line (before) | What was hardcoded | Wrong for | Now driven by |
|---|---|---|---|---|
| 1 | `apps/api/crm/lead_definition.py:49,101-104` | `GOAL_STAGE_NAME = "Goal reached"` and `stage_name()` gave every business the same six stage names | an app helping users install ("App installed"), a property business ("Site visit booked"), a clinic ("Booked") | `stage_name(status, labels)` with `organizations.lead_stage_labels`; platform names stay the default |
| 2 | `apps/workers/notifications.py:486` | owner alert email body "Stage: Goal reached" | any business that named its goal stage | `stage_labels(session, tenant_id)` passed to `_compose(stages=)` |
| 3 | `apps/workers/whatsapp.py:558` | owner WhatsApp variable fell back to "goal reached" | same | `_compose_variables(triggers, stages)`: the business's goal stage name (owner-written, never caller text) |
| 4 | `apps/api/notifications/daily_summary.py:212,230` | "N of them reached a goal"; top people labelled "Goal reached" | same | `DailySummary.stages`; `goal_reached_words()` ("at App installed"), `stage_name("hot", stages)` |
| 5 | `apps/api/crm/attention.py:699` | Needs-you / bell title "Ravi reached a goal" when the call had no outcome label | same | `goal_title(..., stages)`: the business's goal stage name before the neutral words |
| 6 | `apps/api/notifications/sources.py:121` | bell milestone "Your first goal reached." | same | "Your first {caller} at {goal stage}." when named |
| 7 | `apps/api/crm/service.py:2862` | lead timeline "Moved to Goal reached" | same | `_project_event(..., stages)` |
| 8 | `apps/api/crm/export_words.py:61`, `crm/service.py:_shown_lead_cell` | CSV export stage cells in platform words | same | `lead_stage(status, stages)`; the formula guard still covers every cell |
| 9 | `apps/api/copilot/charts.py:314,387,397` | Pip's "People by status" axis and the goal-stage table title | same | `stage_labels(session)` (minimal change in the copilot lane's file) |
| 10 | `apps/api/notifications/campaign_finished.py:69` | the finished-campaign line counted leads and call-backs, never the campaign's own goal | every campaign whose owner set a goal (D-913) | `goal_reached(result)` from `campaigns/results.summary["goal"]`, added only when the campaign has a goal |
| 11 | `apps/api/campaigns/weekly_summary.py:35-49,182-191` | figures handed to the model had no caller noun and no goal name, so the paragraph said "people" and "goals" for every business | businesses with their own caller noun or goal stage name | `WeekFigures.people_word` (`CallerWords.callers`) and `goal_name` (the goal stage name), named in `SYSTEM_PROMPT` |
| 12 | `apps/web/src/lib/goalStage.ts:9-16` | `GOAL_STAGE` and `stageLabel(stage)` fixed for all | as #1 | `stageLabel(stage, labels)`, `goalReachedWords(labels)`; `lib/api/leadStages.useStageLabel/useStageLabels` |
| 13 | `apps/web/src/app/c/[slug]/leads/{StatusSelect,BulkActionBar,LeadDesk,LeadsFooter,LeadsPhoneList,LeadsScreen,leadsTable,useLeadRowKit,LeadTable}.tsx`, `[leadId]/LeadDetailScreen.tsx`, `ClientFind.tsx` | stage tabs, selects, badges, desk columns, "people at Goal reached", "N new people reached a goal" | as #1 | the business's names through `useStageLabel(s)`; `StatusSelect` and `StatusBadge` take the names as a prop so they stay pure |
| 14 | `apps/web/src/app/c/[slug]/attention/rows.tsx:25`, `attention/page.tsx:110,117` | Needs-you kind label and filter chips "Goal reached" | as #1 | `kindLabel(kind, stageLabel)` |
| 15 | `apps/web/src/app/c/[slug]/NextSteps.tsx:350`, `_ui/copy.ts:24`, `campaigns/CampaignResults.tsx:101,222`, `billing/CostPerResult.tsx:46` | "N users reached a goal", "None reached a goal yet", "Interested, Goal reached or Won", lead badges | as #1 | `goalReachedWords(useStageLabels())`, `stageLabel` |
| 16 | `apps/web/src/components/leadFields/CallOutcomesView.tsx:45-49`, `agents/[agentId]/sections/notesTab.tsx:140` | outcome editor's "moves the lead to" choices fixed to Contacted / Interested / Goal reached | as #1 | `leadMoveWords(stageLabel)` |
| 17 | `apps/web/src/app/c/[slug]/campaigns/contactList.ts:207-246` (`rowsToEntries`) | the contact-file columns were guessed by English header regexes, with no way for the owner to say which column is which and nothing remembered between files | every business whose sheet is not "phone, name": "Mobile No / Farmer name / Village", "Contact / Customer / Model", a sheet whose phone column is called "Contact" | `guessColumns(table, callerNoun, saved)` seeds `ColumnPicker` ("Which column is which?": Phone / Name / Tell the agent / Leave out); the confirmed choice is saved per business (`PUT /v1/contact-import/columns`) and opens the next file from the same sheet; a paste with a header row gets the same step |

## Left on purpose

| # | file:line | What | Why it stays |
|---|---|---|---|
| L1 | `apps/api/crm/schemas.py:51` `LeadStatus`, `crm/lead_definition.LEAD_BAND/GOAL_BAND` | the six stage keys and which count as a lead / a goal | the brief: internal keys stay stable. Every rule, count, filter, CHECK and analytics query reads them; only the shown name is per business |
| L2 | `apps/web/src/lib/callReview.ts:229,297` (`OUTCOME_KIND_WORDS.hot`, verdict "Goal reached") and `campaigns/CampaignResults.tsx:93`, `performance/QualityWeeks.tsx`, `improve/*CompareCard/OpeningTestCard` "Goal reached" columns | a CALL's goal verdict (`calls.goal_reached`), not a lead stage | true of every business (a call did or did not reach its campaign's goal). The call page and the campaign results are other lanes' surfaces; naming the campaign's own goal there is theirs |
| L3 | `apps/api/copilot/write_tools.py:307` `"hot": GOAL_STAGE_NAME` | Pip's static tool description | the tool array is built once per process and counted against the client tool token budget; a per-business name there would make it per tenant. Pip reads the business's names from the screen facts (`LeadDetailsScreen` now lists them) |
| L4 | `apps/api/compliance/whatsapp_optin.py` consent text ("such as a hot lead" in v1); Calevate's own registered WhatsApp templates (`settings.whatsapp_template_hot_lead`, `whatsapp_template_owner_digest`) | versioned legal text and Meta-approved template bodies | changing legal text is the founder's; a template body is fixed by Meta approval. The variables we fill are already the business's words |
| L5 | `apps/api/notifications/daily_summary.whatsapp_variables` (counts and rupees), `HOT_LEAD_SUBJECT`, `attention.GOAL_REACHED_DETAIL`, team alert fallback "Needs your team" | neutral platform wording | true of every business; the per-business parts (outcome label, caller noun, stage name) already ride beside them. Team alerts already trigger on and say the business's own outcomes and choice fields (D-904, D-1007, D-1040) |

## Already dynamic (found in rememory, finished rather than duplicated)

- "Hot lead" was removed from owner text on 5 Nov 2026 (bug memory `9fef0237`, `0e33f75a`):
  the neutral "Goal reached" and the business's own outcome label in alert subjects and
  titles. This lane adds the owner's own NAME for the stage on top of that seam.
- Caller nouns and sales words (`tenancy/caller_words.py`, web `leadWords`) were already
  per business and are reused, not re-implemented.
- Core lead detail names ("What they want") were already per business
  (`organizations.core_field_labels`, D-715 follow-up); the stage names follow the same
  pattern: a JSONB on `organizations`, a pure cleaner, one reader, a Rename form.
- Webhook and form lead sources already have an owner-set field mapping
  (`PUT /v1/lead-sources/{id}/mapping`, D-893). The contact-file mapping is the remaining
  import path and now follows the same idea.
