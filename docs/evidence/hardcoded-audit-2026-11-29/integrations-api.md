# Hardcoded audit: integrations, public API, inbound lines, admin tools, seed (29 Nov 2026)

Area: WhatsApp templates and follow-ups, outbound webhooks and CRM fan-out, inbound webhooks
and lead ingest mapping, Google Sheets and LeadSquared, the public API `/api/v1/*`, inbound
lines (greeting, after-hours, forwarding), admin console per-client tools, and the business
types seed (`calevate_shared/verticals.json`, which `scripts/seed.py` names as the source of
the per-tenant defaults).

Line numbers are those at release 0.7.4 (`859417903`), before the fixes on `dyn/integrations-api`.

Counts: **27 found**, **16 fixed**, **6 left platform-wide on purpose**, **5 routed to other
lanes** (outside this area's files).

## Fixed

| # | File:line (0.7.4) | What was hardcoded | Wrong for | Now driven by |
|---|---|---|---|---|
| 1 | `apps/api/public_api/routes.py:244-251` | `GET /api/v1/numbers` listed every number of the account | A key bound to some agents saw every agent's numbers | The key's agent binding: numbers an agent calls from, or answers through its inbound line (`_NUMBER_AGENTS`) |
| 2 | `apps/api/public_api/routes.py:476-480` | `POST /api/v1/calls` with a `lead_id` checked only `agent_id` | A bound key could dial another agent's lead through its own agent | The same visibility `GET /leads/{id}` gives the key (`_bound_lead`); another agent's lead is 404 |
| 3 | `packages/shared/src/calevate_shared/verticals.json` (8 types) | No restaurant, salon, farming/agri or app support type; "Salon or local service" folded salons into home services | A restaurant, salon, agri dealer or app help desk ran as a shop, home service or custom | Four new data rows (`restaurant`, `salon`, `agriculture`, `app_support`) with their own lead details, starter words and admin examples; `local_services` relabelled "Home or local service" (key unchanged) |
| 4 | `apps/web/src/app/(public)/business-types/page.tsx:17-42`, `apps/web/src/app/resources/page.tsx:118` | "The eight kinds of business" | Any list that is not eight long | Count-free copy; the mirror `lib/marketing/businessTypes.ts` carries the new rows (diffed against the JSON by `estatePages.test.tsx`) |
| 5 | `apps/api/whatsapp/templates.py:53` | `STANDARD_LANGUAGES = ("te", "hi", "en")` | A business offered another language, once its wording exists | `standard_languages(tenant)`: each language the business may use (`client_template_languages`) that every standard template has founder wording for in `spoken_lines.json`, plus English |
| 6 | `apps/api/whatsapp/templates.py:108,116,133` | Meta review examples "Lakshmi Traders", "Open 9 am to 7 pm, Monday to Saturday", "+91 98765 43210" | Every other business under review | The business's own name and its connected WhatsApp number (`display_phone_number`); fallbacks name no business or hours |
| 7 | `apps/api/forwarding/save_number.py:47-49` | Telugu and Hindi letters in a `.py` comment | Founder rule: Indian-language letters only in JSON data | Comment states the shared English body; the locales stay a platform fact (see L4) |
| 8 | `apps/api/follow_ups/starters.py:122-125` | Starter WhatsApp = first approved template by name | A business whose own template should be used, or whose agent speaks another language | Business's own template first, in the starter agent's language, then English (`_TEMPLATE_SQL`) |
| 9 | `apps/api/follow_ups/starters.py:155,197,256` | `values=[{"source": "lead_name"}]` for every template | Every standard template (blank 1 is the business name; 3 blanks, 1 value) | Each blank filled from its label: business name, its number, a captured detail of the same label, the person's name, else text the owner writes (publish asks for it) |
| 10 | `apps/api/follow_ups/starters.py:55,92` | `("pay","due","instal","emi")` substring match | "Seminar", "premium", "remind" read as payment dates | Whole-word match (`_PAYMENT_WORDS` regex) |
| 11 | `apps/api/ingest/service.py:598` | Lead name only from a field called `name` | Meta forms (`full_name`), CRMs sending first and last names apart (LeadSquared preset `FirstName` + `LastName`) | `lead_name()`: `name`, else `full_name`, else `first_name`, with `last_name` joined |
| 12 | `apps/workers/pipeline.py:2392-2421`, `apps/api/integrations/service.py:149-159` | Call events carried only fixed keys | Every business whose agent captures its own details (party size, crop, budget) | `fields` keyed by the agent's own schema, masked like the summary (`pipeline.event_fields`); sent only where the endpoint asked (`captured_fields_opted_in`) |
| 13 | `apps/api/integrations/service.py:1945`, `leadsquared.py:123`, `service.apply_mapping` | Sheets columns, webhook renames and LeadSquared attributes could name only top-level keys | Any captured detail | `fields.<key>` names a captured detail (`integrations/payload.event_value`) |
| 14 | `apps/api/integrations/routes.py:807-816`, `apps/web/.../integrations/LeadSquaredForm.tsx:52-53` | LeadSquared values limited to 8 fixed keys; the form mapped one attribute to the platform `outcome` | A business wanting its own details or outcome in its CRM | Server accepts the fixed keys or `fields.<key>`; the form adds rows filled from the business's own lead details (`capturedDetails`) and "What the call came to" |
| 15 | `apps/web/src/app/c/[slug]/lead-sources/FieldsDrawer.tsx:212` | Placeholder "our name, e.g. budget" | Every business that is not real estate | Suggestions from the business's own lead detail keys (`datalist` from `/v1/lead-fields`) |
| 16 | `apps/api/ingest/lead_policy.py:66-67,77` | With no saved plan, new leads called 09:00-21:00 all seven days | A business shut on Sunday, or open 10 to 7 | `plan_from_hours`: the profile's open days and hours inside the platform window; `DEFAULT_PLAN` when the profile says nothing |
| 17 | `apps/api/forwarding/testing.py:216-219` | "Test calls run between 9 am and 9 pm" typed beside the check | Drift from `DEFAULT_WINDOW` | Sentence rendered from `DEFAULT_WINDOW` (the window itself is L1) |

(Row 4 is part of row 3's finding, so the table holds 16 fixed findings.)

## Left platform-wide on purpose

| # | File:line | Value | Why it stays |
|---|---|---|---|
| L1 | `calevate_shared/calling_window.DEFAULT_WINDOW` (09:00-21:00 IST), used by forwarding tests and every plan | Permitted calling window | A legal and platform bound; a business's hours only narrow it |
| L2 | `apps/api/public_api/deps.py:30-31` `DAILY_CALLS_TRIAL/PAID` | Daily API call budget | Our cost protection, not a business choice |
| L3 | `apps/api/whatsapp/templates.py:68-69` `MAX_VARIABLES`, `MAX_TEMPLATES_PER_ACCOUNT` | Template limits | Platform limits within Meta's rules |
| L4 | `apps/api/forwarding/save_number.py:52` `LOCALES = ("en","hi","te")` | Languages of the save-our-number template | Templates approved in Calevate's own WhatsApp account; a language joins when Meta approves it |
| L5 | `apps/api/integrations/service.py:1810-1864` `DEFAULT_SHEET_COLUMNS` | Default column order per event | A sheet's header is written once; changing defaults would misalign every connected sheet. Captured details join through `columns` naming `fields.<key>` |
| L6 | `apps/api/integrations/models.py:27-39` source enum (`indiamart`, `99acres`, `magicbricks`, `housing`, ...) | Built-in push portals | Each is a vendor whose payload shape we read; adding one needs its documented format. Any other form posts through the generic website/webhook source with its own mapping |

## Routed to other lanes (outside this area's files)

| # | File:line | Value | Lane |
|---|---|---|---|
| O1 | `apps/workers/maintenance.py:289` | Maintenance greeting, English for every line | Agents/publishing (spoken lines) |
| O2 | `apps/api/agents/service.py:1770`, `apps/api/engine/thinnest.py:468` | Credit-stop and paused-line messages in English | Engine adapter |
| O3 | `apps/api/forwarding/quiet.py:33-36` | "Forward looks off" counts calendar days, not the business's open days | Inbound lines monitoring; needs the profile's hours and holidays, kept for that lane |
| O4 | `apps/api/crm/find.py:46-55` | Phonetic name search folds Telugu script only | CRM / client dashboard |
| O5 | `apps/web/src/app/admin/ops/voices/hosted/VoiceDrawer.tsx:75-76` | Voice-clone consent statement English only | Admin voices (needs the founder's wording per language) |

## Not findings

- `apps/api/ingest/service.py:665,703` `source = 'webhook'` on every form lead: `leads.source` is a
  closed enum of HOW a lead arrived (`crm/columns.py:100-107`), not which form; which source sent it
  is `leads.data` provenance. Widening the enum is a schema decision outside this area.
- Tests, fixtures and docs naming real clients; `spoken_lines.json` per-language lines.
