# Hardcoded audit: post-call extraction, lead fields and the call reading (29 Nov 2026)

Area: `packages/shared/src/calevate_shared/extraction.py` (the reader's prompt),
`lead_fields.py`, `apps/workers/extraction.py`, `moments.py`, `step_truth.py`,
`step_progress.py`, the summary, headline and next-step writers in `apps/workers/pipeline.py`
and `call_language.py`, `apps/api/crm/outcomes.py`, business outcomes and the goal verdict.

Line numbers are as read on branch `dyn/extraction-lead-fields` before the fix.

## What was already per business (checked, left as is)

- Lead fields: the call's job's list (D-1028, `pipeline._load_call_context` via
  `CALL_JOB_FIELDS_SQL`) after the neutral core (`lead_fields.with_core`). The core names no
  trade; a business renames it (`organizations.core_field_labels`), and the call page names
  "<field> captured" moments by those names on read (`crm/service._field_moment_label`).
- Business outcomes: the agent's own (D-836), neutral starting set (`STARTING_OUTCOMES`),
  drafts phrased from the capability profile (`workers/business_outcomes_draft`).
- Goal: the campaign's own words (`campaigns.goal`), judged in the same request;
  `reconcile_goal` and `step_truth.settle` work from the agent's outcomes and script steps.
- Moments: business type only when confirmed, goal and steps from the live script, sales
  kinds withheld from a business the capability profile says cannot have them
  (`withheld_moment_kinds`), screen words from the same profile (`interest_moments_label`,
  web `insightWords`).
- Names: the business's and agent's own spellings (`organizations.name`, `agents.name`).
- Where the call got to: built from the script's own step names (`step_truth.where_it_got_to`).

## Findings

| # | File:line | What was fixed in place | Wrong for | Now driven by | State |
|---|---|---|---|---|---|
| 1 | `calevate_shared/extraction.py:920` | Summary asked for "what the caller wanted" on every call | Every outbound campaign: the person rang about nothing, so the business's reason became their wish | The call's direction (`_summary_ask`): outbound says what the business rang about and what the person said | Fixed |
| 2 | `calevate_shared/extraction.py:928-929` | Headline shaped "Asked <...>; wants <...>" | Outbound calls (an enquiry shape on a call nobody asked for) | The call's direction (`_headline_ask`) | Fixed |
| 3 | `calevate_shared/extraction.py:948` | `next_step_by: caller` example "try the app, send a photo, reach out if they get stuck" | Any business without an app (an app-setup client's flow) | Neutral example ("decide, send something, reach out if they need more") | Fixed |
| 4 | `calevate_shared/extraction.py:1055-1057` | Relative-time and digit examples "kal subah", "repu udayam", "tommidi tommidi" written in code for every call | Tamil, Kannada, Malayalam, Marathi, Bengali, Gujarati, Punjabi agents; founder rule (5 Nov 2026) that no Indian-language word is written in code | The agent's languages, then what its primary is mixed with (`_spoken_examples`), read from `call_words.json` `extraction.spoken_examples` (founder-editable on Ops > Call words); English stays in code | Fixed |
| 5 | `calevate_shared/extraction.py:1071-1073` | Completion examples "fully working", "you have finished the setup" | Every non-app business (one client's set-up flow) | Neutral ("all done", "finished", "that is everything done") | Fixed |
| 6 | `calevate_shared/extraction.py:1115` | "names the business, its app or product of that name" | Businesses with no app | "a product or service of that name" | Fixed |
| 7 | `calevate_shared/extraction.py:1203` | Business-outcome rule example "a caller who agreed to a visit" | Businesses with no premises or visits | "a caller who agreed to what was offered" | Fixed |
| 8 | `calevate_shared/extraction.py:1696` | Moment label example "Gave a delivery address" | Businesses that deliver nothing | A core detail: "Gave a preferred time" | Fixed |
| 9 | `apps/workers/extraction.py:1485` | Offline reader took a name only under keys `name`, `caller_name`, `patient_name` (a clinic key) | Every business whose name field has another key | What the field means: the core `name`, or a label `core_meaning` reads as the caller's name | Fixed |
| 10 | `apps/workers/extraction.py:1217-1253` | Telugu and Hindi call-back phrases (Latin and native letters) and the name intro "naa peru" / honorifics in `.py` | Founder rule: Indian-language words live in data | `call_words.json` `offline_extractor.callback`, `.name_intro`, `.name_honorifics`; English in code | Fixed |
| 11 | `apps/workers/step_progress.py:79,98-100` | Step judge's examples: "I can see it", "the set-up being done", "whether something is installed, or logged in" | Every non-app script | Neutral ("yes it is", "the task being done", "agreed, sent or received") | Fixed |
| 12 | `apps/workers/step_truth.py:82` | Bare "working" read as "the whole job is done" | Any call: "they are working until six" was cut from a summary on a call that stopped short | Only "now working" / "working now" | Fixed |
| 13 | `apps/workers/call_language.py:209` | Language pass: "its app or product of that name" | Businesses with no app | "a product or service of that name" | Fixed |
| 14 | `apps/workers/step_outcomes.py:129-130` | Step-outcome writer's one example "The person says the app is open on their phone" | Every non-app script (outside this area, one phrase) | Neutral ("The person says which day suits them") | Fixed |

## Left platform-wide on purpose

| Item | Why it stays |
|---|---|
| `_BUYING_SIGNAL_RULE` (`calevate_shared/extraction.py`) | The words for a business the capability profile has not judged yet (its unknown rule). A judged business gets its own rule from the kinds it can have. |
| `MOMENT_KINDS` / `MomentKind` | One stored vocabulary keeps past calls readable (hard rule 8); which kinds are offered and what the screen calls them is per business. |
| `REFUSAL_REASONS`, `OUTCOME_TAGS`, `crm/outcomes.derive_outcome` | System facts every business shares; the business's own reading is `business_outcome`. |
| `CORE_LEAD_FIELDS` | Neutral by D-715; names are per business (`core_field_labels`). |
| `step_truth._GENERAL`, `_PENDING`, `_NOT_DONE`, `_DONE` (rest) | English grammar and completion words; which step a sentence is about comes from the script's own step names (`step_terms`). |
| Call-back hours for "morning / afternoon / evening" (10:00 / 15:00 / 18:00) | A reading of common words, not a business rule; the call back itself is placed inside the calling window. |
| `DEFAULT_EXTRACTION_LANGUAGE = "te-IN"` | Mirrors the `agents.language_primary` server default; used only when no agent language is known. |
| `HEADLINE_MAX`, `MAX_CALL_MOMENTS`, `MOMENT_LABEL_MAX`, `UNLISTED_MAX` | Screen and safety limits. |
| `pipeline.after_call_status` | Driven by the agent's purpose (sales / support) and its outcomes. |
| `field_suggestions._noted_field` device choices | Taken from the platforms the owner's own request names. |

## Counts

Found 14, fixed 14, left platform-wide 10 (listed above). No storage was needed: every
fixed value is driven by data the platform already holds (the call's direction, the agent's
languages, the job's fields, the founder-owned word file).
