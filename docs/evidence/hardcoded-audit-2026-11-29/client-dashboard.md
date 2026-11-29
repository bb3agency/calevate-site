# Hardcoded-assumption audit: client dashboard (`apps/web/src/app/c/[slug]/**` and shared components)

Lane `dyn/client-dashboard`, 29 Nov 2026. Base: release 0.7.4 (`859417903`).

## Method

Every string a person can read was extracted with the repo's own copy reader (`apps/web/tests/copyScan.ts`, the walk the copy guards use): 16,952 strings across `src/app/c`, `src/components`, `src/lib`, `src/app/signup` and `src/app/(auth)`, with marketing, legal and the generated schema left out. They were searched for trade nouns (clinic, patient, farmer, crop, flat, BHK, site visit, property, course, student, loan, order, delivery, install, app, shop, visit, booking, price), place names, client names, festival names and example markers ("e.g.", "For example"). Logic was searched separately for trade-specific regexes, field keys and default column lists. Each hit was read in context.

Most of the area was already driven by the business. It uses `useVerticalExamples` (the account's AI-written copy, D-827, over a neutral set) and `useBusinessCapabilities` (the judged capability profile). The leads table's default columns use the business's own `need_key`. The findings below are what was left over.

## Fixed (14)

| # | Where (after the fix) | What was hardcoded | Wrong for | Now driven by |
|---|---|---|---|---|
| 1 | `knowledge/HowTheySpeak.tsx:96` | "About the business" placeholder: "we bake cakes to order in Kukatpally" | every business that is not a bakery in one Hyderabad suburb | `useVerticalExamples().businessLine` (business copy `business_line`; neutral fallback) |
| 2 | `inbound/InboundLineScreen.tsx:301` | Line main-task placeholder: "answer questions about our services and book a visit" | businesses that take no visits or bookings (apps, helplines, online sellers) | `useVerticalExamples().callGoal` (business copy `call_goal`) |
| 3 | `campaigns/NewCampaignSteps.tsx:53` (`mainTaskPlaceholder`), used by `NewCampaignSteps` and `CampaignWorkspace.tsx:248` | Campaign main-task placeholder ended "book a time with those still interested" | businesses that book nothing | Capability profile (ASSUMED reading): book, order, both, or "note the details" |
| 4 | `campaigns/campaignsCopilotSurface.ts:95` | Pip help for campaign name: "e.g. Diwali service reminder" | non-service businesses, and anyone not running a festival campaign | `useVerticalExamples().campaignName` (business copy `campaign_name`) |
| 5 | `lead-sources/FieldsDrawer.tsx:225` (`ownDetailKey`) | "our name, e.g. budget" (a property-office field) | every business without a budget field | The account's own first lead detail outside the core, else its `need_key` (`GET /v1/lead-fields`) |
| 6 | `knowledge/WhatItKnows.tsx:389`, `knowledge/TeachBox.tsx:49` (`factTopics`) | Pinned facts help: "prices, timings, delivery areas" | businesses that quote no prices or deliver nothing | `factTopics(capabilities)`, the same rules as the teach box placeholder (one function for both) |
| 7 | `knowledge/AddDocument.tsx:193` | Web page placeholder `…/prices` | businesses with no price page | Neutral `…/about` |
| 8 | `agents/actions/KindFields.tsx:289` | Custom API placeholder `…/orders` | businesses that take no orders | Neutral `…/lookup` (it is the caller lookup) |
| 9 | `agents/actions/KindFields.tsx:532` | Sheet columns hint "E.g. Name, Last visit" | businesses callers never visit | `useVerticalExamples().extractionLabel` (business copy `extraction_label`) |
| 10 | `agents/actions/ParamEditor.tsx:66,130` | Parameter examples `order_id`, "The caller's order number" | businesses without orders | Neutral `reference_number`, "The caller's reference number" |
| 11 | `lib/jobStarters.ts:109-120`, `JobStartersCard.tsx` | Home job cards: "Remind bookings" and "Confirm orders" offered to every business. When the copy had a booking job, the "Confirm orders" card was relabelled as that booking job but still opened a new campaign. "Win back old customers" for every business. | apps, helplines and support desks that take no bookings or orders; businesses whose callers are not customers | Capability profile (OFFERED reading: hidden only once judged false). The win-back title uses the business's own caller noun (`callersWord`). |
| 12 | `agents/first/QuestionsStep.tsx:469,482` | Screen-reader names "Service 1", "Price of service 1", "Remove service 1" under visible labels that already used the business's wording | businesses that offer plans, courses or products | Business profile wording `offer_label` / `price_label` |
| 13 | `campaigns/flowLayout.ts:65` (`answerTone`), `agents/[agentId]/script/FlowCanvas.tsx:169` | Arrow colour heuristic counted "installed" as yes (the app-onboarding client's verb), in two separate copies of the regex | every other business; two copies drift | One shared `answerTone`; "installed" replaced by trade-free completion words (done, finished, completed) |
| 14 | `campaigns/CampaignFlow.tsx:4` | Header comment quoted the founder naming the test client | n/a (comment) | Same point made without the client's name |

No new API field was needed. Every value above comes from data the client already reads: `GET /v1/business-copy` (placeholders, capabilities, caller noun), `GET /v1/business-profile` (wording) and `GET /v1/lead-fields`.

## Left as they are (11)

**Platform-wide (4).**
- `lead-sources/sourceKinds.ts:32`: the push-portal list (IndiaMART, 99acres, MagicBricks, Housing.com, LeadSquared). These are the integrations the platform supports, each with a server preset in `ingest/portals.py`. It is a catalogue, the same for every account, like the CRM list.
- `campaigns/contactList.ts:159` (`NOT_THE_PERSON`, `PERSON_HEADERS`): the header lexicon that tells "Village name" or "Business name" from the person's name. It is deliberately broad across trades. The business's own caller noun is already added dynamically (`nameColumn(…, callerNoun)`).
- `campaigns/choices.tsx:41,51` and `lead-sources/FieldsDrawer.tsx:189`: consent-provenance choices ("walk-in", "shop, office or event") and application kinds ("admission, loan, membership, job"). These enumerations span trades on purpose, so any business finds its own case.
- `integrations/whatsapp/Templates.tsx:287`: "About an order, booking or payment." is the description of Meta's utility template category (a vendor definition), not an example.

**Already neutral or data-driven (4).**
- `campaigns/contactList.ts:318` (`SAMPLE_CSV`): `phone,name,preferred_time`, where `preferred_time` is the neutral custom set's own field.
- `agents/[agentId]/script/ScriptSections.tsx:345`: opening-line placeholders use the `[business]` slot notation, not a business.
- `agents/[agentId]/test/TestSummary.tsx:156`: "Add your prices first" appears only when the server lists `prices` in `missing_facts`.
- `leads/useLeadsLens.ts:197`: default lead columns are name, the business's own `need_key`, next step, last call and status. Every own field is one tick away in the chooser. No default column names a trade (the "Phone Type" in the brief is a client's own extraction field, i.e. data).

**No behaviour, or outside this area (3).**
- `lib/api/leads.ts:303`: a doc comment quoting D-504's example question.
- `components/marketing/**`: illustrative pages that deliberately show several trades. Exempt from the copy guards.
- `campaigns/FoldSection.tsx:80`, `components/ui.tsx:1207`: "khata palette" names the design palette (ledger colours), not a client.

## Tests

- `apps/web/tests/businessCapabilities.test.tsx`: job cards follow the capability profile and the caller noun; campaign main-task example; pinned-fact topics.
- `apps/web/tests/leadSources.test.tsx`: the field-name example is the account's own lead detail.
- `apps/web/tests/flowLayout.test.ts`: `answerTone`.
- `apps/web/tests/firstAgent.test.tsx`: price inputs named by the profile's own price label.
