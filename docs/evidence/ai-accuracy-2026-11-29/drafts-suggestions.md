# AI accuracy: drafts and suggestions an owner accepts with one tap (29 Nov 2026)

Area: lead-detail drafts (`apps/workers/lead_fields_draft.py`), lead-detail suggestions per
campaign or line (`apps/workers/field_suggestions.py`, API `apps/api/agents/field_suggestions.py`),
outcome drafts (`apps/workers/business_outcomes_draft.py`), stage-name suggestions
(`apps/api/crm/stage_labels.py`, D-1067), campaign goal chips
(`apps/web/src/app/c/[slug]/campaigns/BriefFields.tsx`), "Questions to answer" drafts
(`apps/workers/teach_questions.py`) and the teach box's sorting (`apps/workers/kb_teach.py`).
The decision row's text is in the lane report, for the merge to append to the log. Line numbers are as read on 0.8.0
(`29b4ad619`) before the change.

## 1. Inventory

| Surface | Model leg | Inputs | Output schema | Checked by code | Stored / shown | Owner's tap |
|---|---|---|---|---|---|---|
| Lead-detail draft, once per business (D-715, D-821) | `ask_json` on the account's model (default `gemini-2.5-flash-lite`), Azure only where configured, then the disclosed Sarvam standby; temperature 0.2 | `business_context`: name, type, owner's brief, services, FAQ questions, staff roles, booking rules, branches, type facts, knowledge titles, agents' jobs; the type's standard set as a seed; redacted | strict `json_schema` `{fields:[{label,type,reason,required,choices}]}` | `draft_fields`: core/fixed/output keys, call judgements, phone fields; NOW also filler headings, labels over 5 words, personal data, sensitive asks, repeats in other words, repeated choices | `lead_field_drafts.fields`; Lead details screen | Kept field by field (`POST /v1/lead-fields/draft/review`) |
| Lead-detail suggestions per job (D-889, D-1029, D-1059) | `ask_json(gemini_only=True)` on `google_assist_leg` (`copilot_fast_model`, default `gemini-3.1-flash-lite`; no temperature sent on Gemini 3, D-786) | job purpose and request, business context, job script, quick facts, job fields, 90 days of unlisted answers (redacted) and captured choices | strict schema of add/remove choices and new detail with `evidence` | `suggestions_from_model`: field exists and is a choice, new choice, removed choice not captured and two remain, new detail grounded by evidence, not a core/call judgement/repeat (`restates`), dismissed never offered; NOW also personal data, filler, wordy, sensitive asks, an added choice nobody asked for must be named by the business | `campaigns/inbound_lines.field_suggestions`; LeadSuggestions on Lead details | Accept / Accept all / Dismiss |
| Code-offered details (D-1059) | none | the owner's request text | `shape_suggestions` | `validate_fields` | same column | Accept |
| Outcome draft, once per agent (D-836) | `ask_json` account model ladder; temperature 0.2 | business context + agent goal, steps, business line; capability profile phrases the positive outcome | strict schema `{outcomes:[{label,meaning,counts_when,not_when,lead_status}]}` | `draft_outcomes`: reserved keys, lead move, won/lost; NOW also system outcomes by meaning (call back, missed call, hand-over), repeated names in any spelling, wordy labels, personal data | `agents.business_outcomes` directly | **None: written straight onto the agent** (see section 5) |
| Stage-name chips (D-1067) | none (code) | agents' own outcomes, open campaigns' goals | names per stage | NOW: not a name any stage already reads (business's or platform's), not offered twice, no personal data | `GET /v1/lead-stages/suggestions`; StageNamesView chips | Chip fills the box; Save |
| Campaign goal chips | none (web) | the agent's outcomes that move a lead up | strings | web dedupe | BriefFields chips | Chip fills the box; Save |
| Questions to answer drafts (D-893) | `ask_json(gemini_only=True)`, `google_assist_leg`; temperature 0.1 (dropped on Gemini 3) | the question, numbered business sources | strict `{answer, source}` | grounded source, figures subset of the source (A-21); NOW the refusal names the rule so the one repair actually happens | `teach_questions.draft`; Questions to answer | Owner saves the answer |
| Teach box sorting (D-821) | `ask_json` account model ladder; temperature 0.1 | owner's own words (not redacted: their own number is the fact) | strict `{items:[{kind,text}]}` | dedupe; NOW a long fact is cut at a word, never through a number | review list in the teach box | Owner ticks what to keep |
| Core detail names (3 Nov 2026) | account model; once | business context | names | `labels_from_model` | `organizations.core_field_labels` directly | **None** (founder decision; see section 5) |

## 2. Research (read 29 Nov 2026)

| Source | What it says that this lane relies on |
|---|---|
| Google, Structured output, `aistudio.google.com/docs/structured-output` (no date shown; redirected from `ai.google.dev/gemini-api/docs/structured-output`) | Output is syntactically valid JSON but "always validate values in your application" and handle "schema-compliant but semantically incorrect outputs". `minItems`/`maxItems` enforced; `minLength`/`maxLength`/`uniqueItems` stripped, not enforced. Use `description`, strong types and `enum`. |
| Microsoft, Structured outputs, `learn.microsoft.com/azure/ai-foundry/openai/how-to/structured-outputs` (ms.date 24 Aug 2026) | Strict mode needs every field required and `additionalProperties: false`; `minLength`, `maxLength`, `pattern`, `format`, `minItems`, `maxItems`, `uniqueItems` are unsupported; `gpt-4o-mini` 2024-07-18 is supported. So counts and lengths are NOT put in the shared schema (one schema serves both legs) and are enforced in code. |
| Google, Thinking, `aistudio.google.com/docs/thinking` (no date shown) | `gemini-2.5-flash-lite` thinks "Off" by default; Gemini 3 flash-lite models default to "minimal"; minimal suits "simple tasks" such as classification; lower thinking rather than a small `max_output_tokens` to save cost. The drafts send no thinking setting, so each model runs at its default: off on the account default, minimal on the Gemini 3 fast model. |
| Google, OpenAI compatibility, `aistudio.google.com/docs/openai` (no date shown) | `reasoning_effort` maps to 2.5 budgets (`minimal`/`low` 1,024, `medium` 8,192, `high` 24,576), `"none"` turns thinking off on 2.5 only; unset uses the model default. |
| Google, Prompt design strategies, `aistudio.google.com/docs/prompting-strategies` (no date shown) | Lower temperature for deterministic answers; earlier Gemini 3 models keep sampling parameters at default, Gemini 3.6+ ignore them; include "specific and varied" few-shot examples (too many over-fit); put role and output format in the system instruction; for complex JSON use structured output, not prompt wording. |
| OpenAI, Evaluation best practices, `developers.openai.com/api/docs/guides/evaluation-best-practices` (no date shown) | Eval sets of typical, edge and adversarial cases, grown from production; run on every change; code graders for automated regression; LLM judges carry position and verbosity bias and need human calibration. |
| Zheng et al., "Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena", `arxiv.org/abs/2306.05685` (v4, 24 Dec 2023) | Position, verbosity and self-enhancement biases; strong judges reach about 80% agreement with people. Why this lane's gate is deterministic: every property here has a right answer. |
| Spring AI, Structured output validation, `docs.spring.io/spring-ai/reference/api/structured-output/validation.html` (no date shown) | The validation error is appended to the prompt and the call re-issued, bounded (default 3 attempts); refusals are not retried. Matches `ask_json`'s `REPAIR_NOTE` loop, which this lane now feeds from the lead-field, outcome, suggestion and question checks (one round). |
| Practitioner consensus (search, 29 Nov 2026; community posts, not vendor docs) | Layer constrained decoding, typed validation, then a bounded repair that names the exact error; a blind retry repeats the failure; check content against its source deterministically rather than with a second model. |

Sarvam: not re-read here (`sarvam.ai` and `docs.sarvam.ai` are egress-blocked from this
container, CLAUDE.md); nothing in this lane changes what reaches the standby.

## 3. What changed

All checks live in ONE module, `apps/api/agents/draft_checks.py`, so every draft is held to
the same rules and the golden set measures exactly what production enforces.

| # | Finding (0.8.0) | Fix |
|---|---|---|
| 1 | `field_suggestions.gather` cut the script to 5,000 and the quick facts to 2,000 characters BEFORE redacting (`:836`, `:839`, `:844`): a phone number across the cut kept eight digits, too few for `redact` to recognise, and reached the model unmasked (the class 0.7.3 fixed in Pip's memory) | `model_view` redacts each part whole, then cuts |
| 2 | `lead_fields_draft.business_context` cut the owner's brief to 1,500 characters before redacting (`:263`); the same class, on the context every draft and the business-type suggestion read | `brief_excerpt` redacts, then cuts |
| 3 | No draft checked its output for personal data: a model that wrote a number or copied a redaction mask into a label, reason or choice had it offered and, accepted, written into every later call's notes | `carries_personal_data` on every label, reason, hint, choice and outcome line |
| 4 | Filler headings ("Customer details", "Additional notes") and sentence-long labels were offered | `is_filler` (every word generic), `too_wordy` (over 5 words); prompt now gives neutral good and bad examples |
| 5 | The lead-field draft kept a field asking for an email, Aadhaar, PAN, bank or card detail whenever the extractor did not read it as a phone field; the prompt forbade it but nothing held it | `asks_sensitive` on drafted and suggested details |
| 6 | Repeats: the draft kept "Visit date" beside "Date of visit", "Summary" (an after-call output) as `summary_2`, and repeated choices ("Paddy", "paddy "); outcome drafts kept "Table booked" beside "Table-Booked" | `same_detail`, recorded-key check, `distinct` choices, `normalise`d outcome names |
| 7 | Outcome drafts kept system outcomes in other words ("Call back requested", "Missed call", "Transferred to manager"); only exact reserved keys were refused | `_SYSTEM_MEANING` (a missed or dropped CALL, not a business's "Missed the due date") |
| 8 | An added choice was offered with no caller asking and no mention by the business ("Swimming pool villa" for a business that never names one), although the prompt allows only those two grounds | `mentioned`: an add with no caller must have every naming word in the business's own text |
| 9 | Repair never happened where the docstrings said it did: `teach_questions.parse_draft` and the suggestion parser returned None for a fixable answer, and `ask_json` only repairs on `UnusableAnswerError`; an invented figure became "no draft" at once | Both raise `UnusableAnswerError` naming the rule (never the answer's words); one repair, then a plain "no draft" |
| 10 | Lead-field and outcome drafts with most items dropped stood with one or two, never asking again | Fewer than 3 standing with some dropped: one repair naming positions and rules, then `salvage` keeps what stood; one clean item is still an answer |
| 11 | Stage chips offered a name some stage already reads, a platform name `clean_stage_labels` refuses on save (a chip that saves nothing), or the same name under two stages | `_add` drops all three and personal data |
| 12 | The teach box cut a long fact at a character, which can cut a price or number | cut at a word (`clip_words`) |

Not changed, with the reason:

- Temperatures. The account-model drafts send 0.2 or 0.1 on a model whose thinking is off by
  default, which is what Google's guidance asks for a deterministic answer; on the Gemini 3
  fast model `ask_json` already sends none (`keeps_default_temperature`, D-786), as Google asks.
- No `reasoning_effort` is plumbed: `ask_json` is shared by every lane, and each model's
  default (off or minimal) is the documented choice for short structured answers.
- `maxItems` in the schemas: Azure strict mode does not support it and one schema serves both
  legs; counts are enforced in code.
- `company_training_draft.figures_in` duplicates `draft_checks.figures` in another lane's
  area; left for that lane to fold into one.

## 4. How accuracy is measured

`tests/draft_suggestions_golden_test.py` over `tests/fixtures/draft_suggestion_cases/*.json`:
a salon and a farm-inputs shop (lead fields), a restaurant and a school (outcomes), a property
campaign (suggestions) and a clinic's hours (question answers). Each case is what the model
reads, a stand-in model answer (replace with a live run's, as `script_writer_cases` does) and
exactly what must be offered. Every offered item in every case is also held to the universal
properties: no personal data, a short label naming something, no repeat of another item or
of the core, valid type and distinct choices, no call judgement, no system outcome, grounded
evidence, figures found in the cited source. The repair (rule-only text, one round, salvage)
and redact-then-cut are pinned too. No model is called. A new case is one JSON file.

## 5. For the founder (conflicts with the brief)

The brief asks that no draft is applied without the owner's tap. Two are, by founder decision:

- Outcome drafts (D-836, founder 20 Oct 2026) are written straight onto the agent and read by
  every later call's extraction until the owner edits them.
- Core detail names (founder 3 Nov 2026) are written onto the account, never over a name the
  owner typed.

The docs set wins over a lane brief (CLAUDE.md), so both are left as decided; this lane makes
what lands better (section 3, rows 3, 6, 7 and 10). Changing either to a review step is a
product decision.
