# User-facing audit: what we send a business owner outside the dashboard (2 Dec 2026)

Lane `ux/notify`. Scope: every message an owner reads away from the dashboard
screens: emails (transactional and alerts), WhatsApp owner messages and Calevate's own
templates, phone (web push) alerts, bell and Needs-attention titles, the daily and weekly
summaries, CSV exports, billing mails, and Pip's notes.

Defect classes looked for: raw ids, stage keys instead of the business's stage names
(D-1067), snake_case keys, internal state words, provider names (D-679), developer words,
English problem codes, ISO/UTC times or bare `YYYY-MM` months (D-709), empty placeholders
("None", "null"), and test calls presented as real activity.

Shared helpers now: `apps/api/core/owner_text.py` (`ist_moment`, `ist_day`, `month_words`,
`key_words`, `label_or_key`, `shown_or`). The guard is `tests/owner_messages_guard_test.py`:
it renders each producer below with fixture data and refuses uuids outside links,
snake_case, event wire names, ISO/UTC times, bare months, empty placeholders and provider
names.

## Map

| Producer | Channel | What it sends | Internal leak found | State |
|---|---|---|---|---|
| `workers/notifications.notify_hot_lead` (`hot_lead_subject`, `_compose`) | email | subject (the call's outcome), name, masked number, stage, why, redacted summary, link | a test call read as a real person waiting; "Why" could carry a raw key (see team reasons) | **fixed**: "Test call: " subject prefix and "This was a test call, so no {caller} is waiting."; name through `shown_or` |
| `workers/notifications.compose_digest` / `release_held_alerts` | email | held/folded alert titles | none (titles are the stored subjects, so the test-call prefix carries) | guarded |
| `workers/notifications.notify_campaign_finished` + `notifications/campaign_finished.title` | bell, email | campaign name, people called, leads, goal reached, call-backs | none | guarded |
| `workers/notifications.compose_sample`, `send_alert_sample` | email, WhatsApp | sample wording | none | guarded |
| `workers/whatsapp._compose_variables` | WhatsApp (Calevate template) | one variable: why | a reason with no label fell back to its key (`wants_callback`) | **fixed** via `team_alerts.service.reason_label` |
| `team_alerts/service.reason_label` and `workers/team_alerts._reason_line` | email, WhatsApp, owner "Why" | outcome / field label + values / follow-up why | two copies of the same wording, both falling back to the snake_case key | **fixed**: one wording (`reason_label`), `_reason_line` adds only the lead-in; fallback `label_or_key` ("Wants callback") |
| `workers/team_alerts.compose_alert` and the team WhatsApp variables | email, WhatsApp | caller name, number, IST call time, reasons, summary, link | a stored name of "null" printed as `Name: null` (caught by the guard); test calls unlabelled | **fixed**: `shown_or`; "This was a test call: nobody is waiting." in the email and first in the WhatsApp "why" |
| `notifications/daily_summary` (`email_subject`, `email_lines`, `email_facts`, `whatsapp_variables`) via `workers/owner_digest` | email, WhatsApp | counts, rupees, people at the goal stage by name with masked number | none (stage names and test-call exclusion were already done, D-1067, D-944) | guarded |
| `campaigns/weekly_summary.composed_summary` (fallback paragraph) | dashboard insight, Pip | weekly figures, step name, best campaign | none | guarded |
| `workers/push_alerts.compose`, `sample` | web push | Needs-attention titles | inherits the attention titles below | guarded |
| `crm/attention.failed_deliveries` | Needs attention, bell, push | "{event} did not reach your spreadsheet / LeadSquared / your system" | the event's wire name (`lead.created did not reach your spreadsheet`) | **fixed**: `delivery_title` with `integrations.service.EVENT_WORDS` ("A new lead did not reach your spreadsheet") |
| `crm/attention.rights_requests_due` | Needs attention, bell, push | "Answer a customer's {kind} request by {day}" | the stored kind (`erasure`, `nomination`) and a zero-padded day | **fixed**: `rights_request_title` ("request to delete their data by 3 Dec", IST day) |
| `crm/attention.failed_calls` | Needs attention, bell, push | "A call to/from {who} failed" | a failed test call read as a real one | **fixed**: "A test call to … failed" |
| `crm/attention` other sources (goal reached, needs you, campaign stalled, KB rejected, inbound stopped, action broken, low credit, quiet line, caller memory) | Needs attention, bell, push | titles and remedies | none found (stage names D-1067; block remedies already mapped) | unchanged |
| `notifications/sources` (milestones, reminders, opt-outs), `notifications/service` (call lines, Pip plans, announcements) | bell | titles | none | unchanged |
| `workers/billing.compose` | email | platform fee due / reminder / paused | the billing month as `2026-12` | **fixed**: `month_words` ("December 2026") |
| `workers/trial_notices`, `workers/credit_expiry` | email | trial and lapse dates | none; their IST stamp moved to `owner_text.ist_moment` (one helper, was imported from a trial module by billing and credit mails) | moved |
| `workers/razorpay_jobs.compose`, `compose_dispute`, `wallet_alerts`, `comp_notices`, `rate_card_notice`, `number_holds`, `kyc_notices`, `campaign_archive_notice`, `account_closure`, `maintenance` | email | money, dates (IST), reasons typed by our team | none found; operator reasons are quoted as written by design | guarded where pure (`razorpay_jobs`, `credit_expiry`, `kyc_notices`, `campaign_archive_notice`) |
| CSV exports (`crm/service.export_calls_csv`, `export_leads_csv`, `crm/export_words`) | file | headers and cells | none: headers are labels, stage/source/outcome/status in words, times IST (D-709, D-1067) | unchanged |
| Calevate's WhatsApp templates (`whatsapp_template_hot_lead`, `whatsapp_template_owner_digest`) | WhatsApp | Meta-approved bodies | the approved hot-lead body says "a hot lead came in"; the H-5 digest body says "hot" and "Spent today" (wrong for the morning summary) | **drafted** in `apps/api/notifications/owner_whatsapp_templates.json` for the founder to submit; not resubmitted |
| Pip's notes (`copilot/notes.py`) | Pip panel | "{n} leads did not reach where you send them", hot-lead nudges | "leads" not in the business's caller words on the delivery-failed note | **left**: the `ux/pip` lane owns `apps/api/copilot/` |

## Founder items

1. Submit the two WhatsApp template drafts in `apps/api/notifications/owner_whatsapp_templates.json`
   (`calevate_call_flagged_v2`, `calevate_daily_summary_v2`), then point
   `whatsapp_template_hot_lead` and `whatsapp_template_owner_digest` at the approved names
   (OPERATIONS §2 gate H-5 now says so). Waiting on Meta approval, which is external.

## Left on purpose

- Operator-typed reasons (campaign archive, account closure, maintenance, KYC rejection,
  complimentary credit) are quoted verbatim: they are the answer to the one question each
  mail raises, and they are a person's words, not a stored key.
- `crm/attention.failed_calls` keeps "a caller" when no name is known: the source has no
  caller-noun read, and adding one per row is a query for a two-word gain.
- The admin console's labels for the template settings ("Hot-lead template name") are
  operator-facing and name the setting.
