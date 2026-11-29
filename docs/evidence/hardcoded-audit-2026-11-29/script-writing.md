# Hardcoded audit: script writing and Pip as a writer (29 Nov 2026)

Lane `dyn/script-writing` (D-1065). Scope: the script builder and generator (`apps/api/agents/script_*`,
`apps/workers/script_writer.py`, `step_writer.py`, `campaign_script*.py`, `step_outcomes.py`,
`opening_line.py`), company training (D-995: `company_training_draft.py`,
`training_sections.py`), opening-notice weaving, the business types (`calevate_shared/verticals.json`,
which `scripts/seed.py` defers to), the per-business AI drafts (business copy, lead fields,
outcomes, field suggestions) and Pip's prompts and tools (`apps/api/copilot/`).

Method: every string literal that is not a docstring in those modules was extracted with `ast`
and searched for client, trade, device and flow words (the client names, farm, crop, clinic,
patient, doctor, property, BHK, site visit, install, app, Android, iPhone, Chrome, Play Store,
screen, button); the hits were read in context. Comments naming a real call as the evidence for
a rule were not counted: they are the evidence class rule 11 asks for, not behaviour.

Counts: **found 27**, **fixed 14**, **left platform-wide or conditional 13**.

## Fixed

| # | Where (before) | What was hardcoded | Wrong for | Now driven by |
|---|---|---|---|---|
| F1 | `apps/workers/step_writer.py` `STEP_INSTRUCTION` (procedure and naming sentences) | Every step of every business was told "one thing to tap, type or pick", "each screen and button by the exact name the facts give" and "one device's step names only its browser or store" | Every business whose calls never touch a screen (a clinic booking, a shop order, a site visit); it pulled the writer towards a guided phone set-up | `SCREEN_NOTE` is added to a step's request only when `screen_step(ask)`: the owner gave the step actions, or the owner's main task, request, step words or the step's intent name a screen (English screen words, or the call language's own action words on text in its letters) |
| F2 | same, "one device's step names only its browser or store" | Device rule given to every step | Any business with no device paths | `DEVICE_NOTE` is appended to `SCREEN_NOTE` only where the business's words name a device, browser or store |
| F3 | same, procedure field | "one thing to tap, type or pick"; wait_for "what they see or say" | Procedures done in person or on paper | "one thing to do"; wait_for "what they see, have or say" |
| F4 | `step_writer.step_request` | Told only the business name | Every business: the step writer never saw the type the owner picked or what the business does | Adds `ScriptBrief.business_type_line()` (the picked type's label from `verticals.json`) and `BusinessFit.does_text()` (books, orders, sells, quotes prices, has premises, as the business copy judged it) |
| F5 | `step_writer.frame_request` | No business type | as F4 | Adds `business_type_line()` |
| F6 | `apps/workers/script_assist.py` `ScriptBrief.user_message` | Printed the stored key ("Business type: real_estate", "Business type: custom") | Every writer reading it; "custom" says nothing | The type's label; nothing for a business that fits no type (its own description says it) |
| F7 | `apps/workers/step_outcomes.py` `ASK` | The one example outcome was "The person says the app is open on their phone" | Every business that is not an app | A neutral example ("The person says which day suits them"). `RULES_VERSION` is unchanged on purpose: no stored outcome is rewritten |
| F8 | `apps/api/agents/call_rules.py` `PLACED_REASON_RULE` | Examples of a task the opening must not name: "install, set up, fill in, open" | Non-app businesses: the only examples were app tasks | "book, visit, pay, fill in, set up" |
| F9 | `call_rules.CALL_RULES["facts"].judge` | "that they use it, installed it, liked it or asked for it" | as F8 | "that they use it, bought it, booked, liked it or asked for it" |
| F10 | `call_rules.SCRIPT_FLOW_RULE` | "Having something, installing it or registering is not using it" | as F8 | "Having, buying, installing or signing up for something is not using it" |
| F11 | `apps/workers/opening_line.py` `OPENING_WRITER_INSTRUCTION` | Task examples "installing, setting up, filling in" | as F8 | "booking, paying, filling in, setting up" |
| F12 | `apps/api/agents/script_checks.py` `caller_action_claimed`; `script_shape.py` `caller_action_claimed_problems` | Repair hint "what they do in the app is theirs" | Any business without an app | "what they do themselves is theirs" |
| F13 | `packages/shared/src/calevate_shared/verticals.json` | Seven trades plus custom; no type for an app or online service (the kind of business the platform's current test client is), a hotel or restaurant, a loan agency, a professional office or a gym, so each ran as "custom" with drafted fields | Those businesses | Five types added as data: `online_service`, `hospitality`, `finance`, `professional_services`, `fitness`, each with fields, starter words and admin placeholders. Every reader (pickers, starters, type suggestion, lead fields) already reads the file |
| F14 | `apps/web/src/lib/marketing/businessTypes.ts`, `apps/web/src/app/(public)/business-types/page.tsx` | The count "eight" in copy and metadata | Any change to the file | No count in the copy; the five types added to the page list (the test diffs it against the file) |
| F15 | `apps/web/src/app/admin/ops/kit/sections/callFlow.tsx` | The admin kit's sample call flow was one client's farm app ("My Farms", seeds and fertiliser, the season's profit, a green leaf icon) | Every reader of the kit | A neutral sign-up flow with the same shape (the editor's states are unchanged) |
| F16 | `apps/workers/step_writer.py` `DOUBLED_PARTICLES` | A Telugu particle typed in a `.py` string (founder rule: Indian-language words only in data) | The rule, and any other language's doubled particle | `call_words.json` entry `step_writer.DOUBLED_PARTICLES`, read live (`call_words.LivePattern`), editable on Ops > Call words; `tests/call_words_test.py` now checks the file |

(F2 and F3 are parts of F1's prompt and are counted with it: 14 fixes.)

## Left as they are

| # | Where | What | Why it stays |
|---|---|---|---|
| L1 | `apps/api/agents/script_lint.py` `_NOT_A_SCREEN`, `_PLATFORM_THINGS`, `two_devices_problem` | Android, iPhone, Chrome, Safari, store names | Detectors that fire only on a script that names them; they say nothing to a business that does not |
| L2 | `script_lint.py` set-up and action regexes (`_SETS_UP`, `_SPOKEN_ACTION`, `_CALLER_ACTION`, "let me know when ... installed") | English action verbs, install among them | Detectors of a shape, conditional on the script's own words; the call languages' words are already data (`call_words.json`) |
| L3 | `apps/api/agents/owner_plan_shapes.py` adoption and device-split patterns; `script_writer.py` adoption plan note and "one more step for each phone" | An onboarding/adoption flow shape | Triggered only when the owner's words lay out that flow; a business that does not write it never gets it |
| L4 | `apps/workers/business_copy.py` `MEDICAL_WORDS_RULE` (doctor, hospital) | Health words named | A guard that keeps health wording away from businesses that give no health care (D-507(b)) |
| L5 | `apps/api/agents/retired_lines.py` | Old trade lines (site visit, doctor, property) | Kept only to find and refuse them on live agents (D-962) |
| L6 | `trade_playbooks.py`, `starters.py`, `business_fit.py` | Step plans per job | Already structure only; trade words come from `verticals.json` and each business's own copy (D-856, D-962) |
| L7 | `apps/api/copilot/*.py` (Pip system prompts and tools) | Searched: no business, client, trade or device is named in any prompt or tool description | Nothing to fix; Pip reads the account's own records |
| L8 | `company_training_draft.TRAINING_ASK`, `training_sections` | Searched: generic ("what the business is", "what it sells or provides") | Nothing to fix |
| L9 | `apps/workers/opening_notices.py`, `apps/api/agents/opening_notices.py` | Searched: generic | Notice behaviour is not changed (founder rule) |
| L10 | `calevate_shared/spoken_style.json` examples per business type | The five new types have no example exchanges of their own | They fall back to `_default`, as custom does; the founder writes Telugu examples (json data) |
| L11 | `scripts/eval.py` `VERTICALS = ("clinic", "real_estate")` | The eval harness covers two types | An offline evaluation tool, never seen by a business; widening it needs golden cases per type |
| L12 | `scripts/seed_dev.py` `TENANT_VERTICAL = "real_estate"` | Dev seed | A local development fixture |
| L13 | `apps/workers/step_writer.py` `_DOUBLED` danda (`।`) | A sentence-end mark | Punctuation, which `tests/call_words_test.py` treats as mechanics, not a word |

## Not rewritten

No client's stored script, step outcomes or company training was changed: every fix is in what
the writer is told for the next draft. Scripts already saved keep their words until the owner
asks Pip for a new draft.
