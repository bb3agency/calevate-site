# AI accuracy map: what an owner reads about a call (29 Nov 2026, D-1080)

Area: the call summary, headline and next step; the transcript translation and the language
pass; step progress judged on a call; call mistakes and the turn checks; the "Last call" and
"Where the call got to" lines.

Accuracy targets: a summary states only what happened on the call, never what was only
planned; the headline matches the outcome and the goal verdict; the next step matches what was
actually booked; a translation is faithful (names, numbers and amounts unchanged, register
kept); mistake judging has low false positives.

## 1. Inventory

| # | What the owner sees | Writer / judge | Model leg and settings | Inputs | Output schema and validation | Stored / shown |
|---|---|---|---|---|---|---|
| 1 | Summary (English) | The engine's own summary (ThinnestAI, no prompt of ours), else the first post-call extraction | Extraction: Sarvam `sarvam-105b`, `temperature=0`, `reasoning_effort` `low` (`workers/extraction.SARVAM_EXTRACTION_REASONING_EFFORT`), strict `json_schema` with a `json_object` fallback on a 400 (D-780). Stays on Sarvam (`GEMINI_EXTRACTION_DEFAULT is False`). | Redacted transcript with speaker labels, the agent's schema, languages, business and agent names, call date, direction, campaign goal, business outcomes, where the call got to against its script (`step_truth.prompt_note`) | `ExtractionOutput`; `pipeline._settle_summaries` picks engine vs extraction and checks: romanised (never English), gendered pronoun, asserted feeling (`without_feelings`), an unreached step (`step_truth`), and now **an unheld booking, call back or hand-over (`reading_truth`, new)**; `spell_business_name` | `calls.summary`, `summary_source`; call page verdict, call list, CRM `call.completed` |
| 2 | Summary in the call's language | Engine summary when in an Indic script, else the language pass | Language pass (row 5) | The checked English summary | Script check (an Indic-script language must come back in its script); **numbers and placeholders kept (new)** | `calls.summary_local`, behind "Read it in <language>" |
| 3 | Headline (call list, lead "Last call") | Extraction `headline`, else the first sentence of the checked English summary (`call_language.headline_from_summary`) | Extraction leg | As row 1 | Romanised headline dropped; `step_truth.without_unreached`; **unheld booking / call back / hand-over corrected, else drawn from the checked summary (new)**; `clip_headline` (90 chars); redacted | `calls.headline`; `crm/service` reads it as `last_call_headline` ("Last call" column) |
| 4 | Next step | Extraction `next_step` + `next_step_by` + `next_step_why` | Extraction leg | As row 1 | `settled_next_step`, `owner_step` (owner's imperative), redacted, 300 chars; **a call back the platform booked becomes "Call back booked for <IST day, time>" with the model's purpose kept; an unheld booking claim corrected (new)** | `calls.next_step`, `next_step_by`; call page, outcome derivation (`crm/outcomes`) |
| 5 | English for each turn | Language pass (`call_language.run_language_pass`), its own job after the lead (D-931) | Sarvam `sarvam-105b`, `temperature=0`, `reasoning_effort` off (sent as JSON `null`), `json_object`, 40 turns per request, 4096 max tokens, 120 s budget, split on truncation | Redacted turns, business name | Row parse per line, unchanged lines dropped (`english_lines`), **per-line numbers and placeholders checked, ONE repair round naming what to keep, a line still wrong left without English (new)** | `transcript_turns.text_en`, "Show English" |
| 6 | Where the call got to (steps card, the summary's code-built clause) | Step reading `workers/step_progress.judge_call_steps` | Gemini leg only (`ask_json(gemini_only=True)`, never Sarvam: s.17.5), `temperature=0.0`, strict `json_schema` (`_FORMAT`), one repair round (`repair_rounds=1`), Pip consent required (`account_content_may_reach_models`) | Redacted lines, script steps and scenarios, schema, goal, outcomes | `checked()`: a `reached` must quote the caller's own line (`copied_in`), else `unclear`; `step_truth.facts_of` adds the transcript bound | `calls.step_progress`; `CallStepsCard`; `step_truth.where_it_got_to` writes the summary's last sentence in code |
| 7 | Goal verdict and business outcome | Extraction `goal_reached`, `goal_reason`, `business_outcome` | Extraction leg | Campaign goal, outcomes | `reconcile_goal` (goal verdict wins), `step_truth.settle` (unreached goal step), `_record_business_outcome` | `calls.business_outcome`, call verdict |
| 8 | Outcome word ("Needs you", "Call back booked") | Deterministic `crm/outcomes.derive_outcome` | None | Platform facts + the model's hint | Precedence table, unit-tested | `calls.outcome_tag` |
| 9 | Mistakes on real calls | `agents/call_mistakes.mistakes_in` over `agents/turn_checks` | **No model**: deterministic checks, the same code as practice tests | Turns, script and facts where a kind needs them, prior contact, lookup figures | Only kinds readable without missing context are counted on a real call; `recheck_call_quality` removes rows a narrowed check no longer finds | `call_mistakes`; owner's mistakes list, healer drafts |
| 10 | "Claimed but not done" moment | `pipeline._claim_without_action` | No model | Agent lines, `action_invocations`, `scheduled_callbacks`, opt-out | `turn_checks.claims_done`, D-906 caller-did-it exception | Key moments |

## 2. What changed (D-1080)

1. **Summary, headline and next step held to what the call booked** (`apps/workers/reading_truth.py`, new).
   The platform holds three facts for certain: a live `scheduled_callbacks` row, a
   `handoff_attempts` row that connected, an `action_invocations` row that completed. A clause
   claiming one without its row is corrected: a booking or call back "booked / scheduled /
   reserved / fixed / placed / arranged" reads "agreed" (the day, time and detail stay), and a
   hand-over that never connected is taken out. A clause about something asked for, offered,
   denied or still to come is left alone. Wired into `pipeline._settle_summaries` (an engine
   summary making such a claim gives way to ours, as for feelings and steps; a changed English
   means the engine's call-language summary is written again), `pipeline._record_reading`
   (headline and next step; the earlier language-pass English on re-drive), and
   `call_translation.translate_call` (row 2 below).
2. **The next step names the call back the platform booked**, at the instant it will dial, in
   IST: "Call back booked for Mon 30 Nov, 6:00 pm, about the visit." The model's "Call them
   back tomorrow evening" read as a call the owner must make and could name a different time.
3. **The language pass's English summary gets every check the pipeline's gets.** An English
   summary written by the pass from the engine's call-language summary bypassed the step check
   and had only the feelings check. It now passes `reading_truth.checked` and
   `step_truth.without_unreached` / `with_where_it_got_to` (the stored step reading, else the
   transcript bound). The call-language summary is restated only when a claim was removed, not
   merely when the code-built clause was appended, so no extra model call on every scripted
   call.
4. **Faithful translation or none** (`call_language.unfaithful`, `must_keep`). Each English line
   and each summary must carry every digit-written number of its source (Indic digits read as
   ASCII, thousands commas and leading zeros ignored, "10.30" equal to "10:30") and every
   redaction placeholder. A miss is asked for once more in a repair request listing only the
   failing items and what each must keep; still wrong, it is left without English
   (`LanguagePass.unfaithful`, logged as counts only). Numbers said in words are not checked
   and numbers the English adds are not refused, so the check never refuses a faithful line for
   the form it was given.
5. **Language-pass prompt**: names in English letters as they sound (was the ambiguous "keep
   names as they are"), the same digits as the line, units (rupees, lakh, crore) as said, the
   speaker's register (polite or casual, words of respect), and "every name, number, amount,
   date and time unchanged" on both summaries.
6. `COMPLETED_ACTION_STATUSES` now lives in `reading_truth` (pipeline re-exports it) and
   `step_truth` exposes `clauses` / `without_clauses`, so the prose checks share one clause
   splitter.

## 3. How accuracy is measured

`tests/call_reading_accuracy_test.py` over `tests/fixtures/call_reading_golden.json`, offline,
no model, no client data:

* 25 `reading` cases (summaries, headlines, next steps across trades: property, salon,
  restaurant, hardware, coaching, finance, retail), 10+ of them true sentences that must come
  back byte for byte. Precision and recall of "corrected or not" are both pinned at 1.0.
* 14 `translation` cases (Telugu and Hindi lines, faithful and unfaithful renderings: amounts
  turned to words or changed, a time dropped or reformatted, Telugu digits, lakh converted, a
  placeholder dropped, numbers said in words).
* Gate-gates tests: switching off the claim reader turns exactly the claim cases red and no true
  one; switching off `must_keep` lets every unfaithful case through.
* Behaviour tests: the repair round asks only for the failing lines with their `keep` list and
  is bounded to one; a line still wrong is left without English; a summary that changed a
  figure is repaired; the prompt names digits and register; `_settle_summaries` precedence; and
  end to end through the pipeline (a real `scheduled_callbacks` row becomes the next step; an
  unheld booking in the engine summary is stored as agreed; a connected hand-over is read).

## 4. Research (read 29 Nov 2026)

| Source | URL | What it says, as used |
|---|---|---|
| Google, Gemini API "Structured outputs" (no date on page) | https://aistudio.google.com/docs/structured-output (redirected from ai.google.dev/gemini-api/docs/generate-content/structured-output) | "While structured output guarantees syntactically correct JSON, it does not guarantee the values are semantically correct." and "Always validate the final output in your application code before using it." Basis for code-side checks on top of the step reading's strict schema. |
| Google, Gemini API "Thinking" (no date on page) | https://aistudio.google.com/docs/thinking | `gemini-2.5-flash-lite` thinking "Off" by default; Gemini 3 Flash `minimal` is "Near-off", not off; best practice "Use minimal thinking for fact retrieval or classification". Consistent with every `gemini-3.*` staying `selectable=False` and the step judge on the platform model. |
| Sarvam, Chat Completions v1 reference (no date on page) | https://docs.sarvam.ai/api-reference/chat/chat-completions-v1.md | `reasoning_effort`: "Set to `null` to turn reasoning off" (the language pass sends JSON `null`); temperature range 0 to 2, default 0.6 with reasoning off (we send 0 for a deterministic translation); `json_schema` "guarantees the model generates output matching the supplied JSON Schema", `json_object` "guarantees valid JSON but not a specific schema". |
| Microsoft Learn, Azure OpenAI structured outputs (ms.date 2026-08-24) | https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs | Strict `json_schema` needs every field required and `additionalProperties: false`; JSON mode "couldn't ensure strict adherence". Not on this area's path (Azure only where configured, D-899); recorded for the step judge's `_FORMAT`. |
| FECT, factuality of claims about contact-centre transcripts | https://arxiv.org/html/2508.00889v1 | Decompose a claim into minimal units; "labeled as factual only if all pieces ... were verified". Basis for checking the summary clause by clause rather than as a whole. |
| Zheng et al., "Judging LLM-as-a-Judge" | https://arxiv.org/abs/2306.05685 | Judges show "position, verbosity, and self-enhancement biases, as well as limited reasoning ability". Why mistake judging stays deterministic, and why the step judge must quote the caller's own line. |
| OpenAI, evaluation best practices | https://developers.openai.com/api/docs/guides/evaluation-best-practices | Typical, edge and adversarial cases; continuous evaluation on every change; "Use human feedback to calibrate automated scoring." Shape of the golden set and its gate-gates tests. |
| MQM error typology | https://themqm.org/error-types-2/typology/ | Accuracy errors: "the target text does not accurately correspond to the propositional content of the source text" (addition, mistranslation, omission). The number check targets omission and mistranslation of figures. |
| IndicTrans2 (Gala et al.) | https://arxiv.org/abs/2305.16307v3 | Indic MT evaluation needs metrics shown to correlate with human judgement for Indian languages; no study of number or entity preservation was found, so the deterministic number check is our own guard, not a vendor or benchmark claim. |

Search results only (not relied on for a fact): Gemini JSON-schema announcement (blog.google,
Nov 2025), MQM-Chat (arXiv 2408.16390), LLM-judge bias surveys.

## 5. Decisions taken in this lane

* Correct, do not delete, a booking claim: "agreed" keeps the day and time an owner needs. A
  hand-over has no truthful softer form, so it goes.
* Booking evidence is any completed in-call action, not only a calendar `booked` row: an order
  saved to the CRM or a sheet is the order. Coarse on purpose (low false positives).
* A line whose English lost a figure is left without English after one repair, rather than
  stored. The original line is still on screen.
* The language pass stays on `json_object`, not strict `json_schema`: its keys vary per request
  and every row is validated in code; the faithfulness check is the guard that matters. Revisit
  only with a credentialed Sarvam eval.
* Mistake judging is unchanged: it is deterministic already, and counts only kinds readable
  without missing context (`call_mistakes` module docstring). No model judge was added.
* Headline against the goal verdict: no deterministic word test was added. The verdict and the
  headline come from one answer, `reconcile_goal` and `step_truth.settle` already settle the
  verdict, and a word list for "goal met" would rewrite true headlines. Booking, call back and
  hand-over claims in the headline are now checked.
* No `RULES_VERSION` / prompt version bump: stored outputs are not regenerated; the checks apply
  to every call read from now on and on any re-drive.

## 6. Gaps that wait on something outside this repo

* The language-pass prompt changes and the repair round are unmeasured on the model: the golden
  set runs offline; a credentialed Sarvam run is needed to see how often the repair round fires.
* `sarvam.ai` / `docs.sarvam.ai` were reachable from this session's fetch tool; the vendor page
  shows no date.
