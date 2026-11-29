# AI accuracy: post-call field extraction (29 Nov 2026)

Area: the after-call reading. `packages/shared/src/calevate_shared/extraction.py` (prompt,
schema types, validation, the deterministic rules), `apps/workers/extraction.py` (the Sarvam
reader, the Azure and Google assist readers, `extract_call`), `apps/workers/caller_evidence.py`,
`apps/workers/extraction_reread.py`, `apps/workers/step_truth.py` (`settle`),
`apps/workers/moments.py` (placement), `apps/api/crm/captured.py` (`unclear_fields`), the goal
verdict (`extract_call`, `pipeline.reconcile_goal`, `step_truth.settle`), and the golden set
(`tests/fixtures/golden_transcripts.json`, `eval_baseline.json`, `scripts/eval.py`,
`tests/eval_quality_test.py`). Decision row: D-1079.

## 1. Inventory: where AI generates or judges something a client relies on

| # | Output | Model leg | Inputs it is given | Output shape and validation | Stored / shown |
|---|---|---|---|---|---|
| 1 | Lead fields (`data`) | Sarvam `sarvam-105b`, first post-call pass, raw transcript (`GEMINI_EXTRACTION_DEFAULT is False`), temperature 0, `reasoning_effort` low, one retry with reasoning off on truncation | The job's fields after the neutral core (D-1028, `lead_fields.with_core`), each field's reason; agent languages (primary first); business and agent names; call date (IST); direction; steps reached (`step_truth.prompt_note`); campaign goal; agent outcomes; moments brief (confirmed business type, business line, goal, step names, withheld kinds) | Strict JSON schema (`build_response_schema`), degrade to `json_object` on a 400; `validate_extraction` coerces per type; `grounded` drops a value with no caller line; `without_borrowed` drops text copied from the business side; `without_self_names`; NEW `unheard_numbers` marks a phone the caller's digits do not hold | `call_extractions.data`, lead columns, call page "Captured details" |
| 2 | Needs review notes | Deterministic | Captured phone values; NEW caller digits | `needs_review` map, PII-free sentences | `call_extractions.needs_review` -> `CallDetail.extraction_needs_review` -> `CallDetailScreen` |
| 3 | Unclear fields | Deterministic over `errors` | Field validation errors | `crm/captured.unclear_fields` | Call page "Unclear" list |
| 4 | Summary, headline, next step, who acts | Same Sarvam request | As 1 | `_prose` (drops copied transcript lines), `clip_headline`, `settled_next_step`, `without_feelings`, `spell_business_name`; `step_truth.settle` rewrites claims of unreached steps | Call list, call page, lead timeline |
| 5 | Outcome hint, refusal reason, out of scope, call back asked, call-back day and time | Same request | As 1 | Closed enums (`hint_of`, `refusal_reason_of`); `callback_day` / `callback_clock`; NEW a call-back day before the call's IST day is dropped | `derive_outcome`, call-back booking (`book_asked_callback`) |
| 6 | Goal verdict and reason | Same request, only for a campaign call with a goal | The campaign goal, quoted as data | Reason before verdict in schema order; `goal_verdict`; NEW `consistent_goal` (yes beside a refusal or `hung_up_early` becomes `unclear`); `reconcile_goal`; `step_truth.settle` | Campaign results, lead stage "Goal reached" |
| 7 | Business outcome | Same request | Agent's outcomes with meaning, counts-when, not-when | Nullable enum of the agent's keys; `reconcile_goal`; `step_truth.settle` | Call outcome chip, Improve tab |
| 8 | Unlisted choice words | Same request | Choice fields | `clean_unlisted` (choice keys only, short, no phone) | Lead shows the words; `queue_on_repeat` suggests a new choice |
| 9 | Key moments | Same request (numbered lines) | Moments brief | `clean_moment_candidates`, `corrected_moment_kind`, `model_moments` placement (line -> turn, caller line for `field_captured`, denial check), `merge_moments` | Call page markers, recording seek |
| 10 | Re-read of a failed reading | Same Sarvam leg | Same as 1 | `extraction_reread` (reasoning off after a truncation, capped attempts) | Same row |
| 11 | Dashboard assist extraction | Gemini first, Azure only where configured, Sarvam standby, over the redacted transcript (D-127, D-899) | No call date, no moments | Same schema and validation | Assist panel |

## 2. Research (sources read 29 Nov 2026)

| Source | What it says that matters here |
|---|---|
| Sarvam, Chat completion overview, https://docs.sarvam.ai/api-reference-docs/api-guides-tutorials/chat-completion/overview | `json_schema` output is "constrained to match the JSON Schema you supply (recommended)", `strict` defaults to false; on `sarvam-105b` "thinking mode is on by default (low)" and "reasoning tokens count against max_tokens"; temperature default 1.0 with reasoning on, 0.6 off; no extraction-specific temperature advice. 128K context. VERIFIED-VENDOR-DOCS. |
| Microsoft Learn, How to use structured outputs with Azure OpenAI (ms.date 2026-08-24), https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs | All fields required, optional via a `null` union; `additionalProperties: false`; "Structured outputs follow the same order as the provided schema"; `format`, `pattern`, `minLength` unsupported; up to 100 properties, five levels of nesting. VERIFIED-VENDOR-DOCS. |
| OpenAI, Structured Outputs guide, https://developers.openai.com/api/docs/guides/structured-outputs | Output keeps the schema's property order; step-by-step fields before the final answer; "validate any business rules that the schema does not express". |
| Google, Structured output (Gemini API), https://aistudio.google.com/docs/structured-output | Use `description`, allow `null` when a field can be empty, keep schemas flat; "While output is syntactically correct JSON, always validate values in your application". No page date shown. |
| Google, Thinking (Gemini API), https://aistudio.google.com/docs/thinking | `thinking_level`; gemini-2.5-flash thinking on by default, flash-lite off; thinking tokens billed as output. (Assist leg only; first extraction stays on Sarvam.) |
| Anthropic, Reduce hallucinations, https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/reduce-hallucinations | Allow "I don't know"; "extract word-for-word quotes first" for grounding; verify each claim with a quote and retract what has none; best-of-N comparison. |
| Dhuliawala et al., Chain-of-Verification, arXiv:2309.11495 (Findings of ACL 2024), https://arxiv.org/abs/2309.11495 | Draft, plan verification questions, answer them independently, revise: fewer hallucinations on list and long-form tasks, at the cost of several extra model calls; it checks against the model's own knowledge. |
| Kumar, Beyond Logprobs (arXiv:2606.24420, 23 Jun 2026), https://arxiv.org/abs/2606.24420 | Verbalised confidence, logprobs and self-consistency "collapse toward all-positive behaviour at practical thresholds" for field extraction; useful confidence needed external signals. |
| Xiong et al., Can LLMs Express Their Uncertainty? arXiv:2306.13063 (v2, 17 Mar 2024), https://arxiv.org/abs/2306.13063 | LLMs asked for confidence "tend to be overconfident"; calibration and failure prediction improve only with model scale. |
| OpenAI, Evaluation best practices, https://developers.openai.com/api/docs/guides/evaluation-best-practices | Typical, edge and adversarial cases; mine production logs; "run evals on every change"; LLM judges show position and verbosity bias and must be calibrated against human labels; prefer pass/fail or pairwise. |
| Zheng et al., Judging LLM-as-a-Judge, arXiv:2306.05685, https://arxiv.org/abs/2306.05685 | Position, verbosity and self-enhancement biases, limited reasoning. |

## 3. Decisions

| Question | Decision | Why |
|---|---|---|
| Structured output | Kept: strict schema on Sarvam and Azure, nullable fields, closed enums, then our own validation | Matches every vendor's guidance; all three say validate values after the schema. |
| Evidence spans or quotes | Kept line-number evidence (`grounded`), now written FIRST in the schema, before the values | Output follows property order (Azure, OpenAI), so citing first makes the value follow its lines (Anthropic's quotes-first). Line numbers, not quotes: quotes would spend the 4,096-token cap Sarvam reasoning shares (D-841 truncations), and a number is checked exactly. |
| A second verify pass (CoVe) | Rejected | One more paid Sarvam call per call and more latency and truncation risk; CoVe checks against the model's own knowledge, while our failure modes (a wrong digit, a past day, a contradicted verdict) are checked exactly in code at no cost. |
| Field-level confidence | Rejected as a model output | Verbalised confidence is poorly calibrated for extraction (2306.13063, 2606.24420). The deterministic doubt (`needs_review`) is the confidence signal we show. |
| Temperature and thinking | Unchanged: Sarvam temperature 0, `reasoning_effort` low then off on truncation; Azure 0 | Sarvam gives no extraction advice; the low-vs-off choice waits on a credentialed golden run (`scripts.eval --provider sarvam --provider sarvam_reasoning_off`), as D-780 recorded. |
| Business facts (D-1071) in the reading | Not added | A fact is never a source for a caller field; adding them widens what `without_borrowed` must catch. The business's name, line, type, goal and steps already reach the reading. |
| Model leg | Unchanged: Sarvam first for the post-call pass; assist Gemini first, Azure only where configured, Sarvam masked | D-899, D-127. |

## 4. What changed

| Change | Where | Accuracy property |
|---|---|---|
| Evidence first in schema and prompt | `build_response_schema`, `_evidence_line` | Every value supported by the transcript, else null |
| A date field resolves a day named from today against the call's IST date; without it, null | `_date_field_rule`, `_call_day_line` | Relative dates resolve correctly in IST; the old prompt said both "YYYY-MM-DD" and "keep the words" for "tomorrow" |
| The caller's last settled value wins, everywhere | prompt, VALUES EXACTLY | Changes of mind respected |
| A phone value whose ten digits the caller's own digits (written, or read aloud in English, Telugu or Hindi, "double nine" included) do not hold is kept and marked "We couldn't match every digit to what the caller said" | `redaction.said_digits`, `caller_evidence.unheard_numbers`, `extract_call` | Phone digits exact; the owner is warned before dialling |
| A call-back day before the call's IST day is dropped | `callback_day(called_at=)` | Relative dates in IST (catches the UTC day of a call after midnight IST) |
| A "yes" goal verdict beside a refusal or a call that never started is `unclear` | `consistent_goal` | Goal verdict exactly as the call shows it |
| Golden set: `custom` vertical, 9 cases in Tamil, Kannada, Malayalam, Marathi, Bengali, Gujarati, Hindi and English (salon, home repair, pharmacy, coaching, restaurant, tailor, garage, cleaning, grocery), core `need` and a `quantity` field, `called_at` per case | fixtures, `scripts/eval.py` | Per-business fields and neutral trades are scored |

The evidence-first order and the new prompt rules reach production on the next deploy; the
Sarvam leg reads them on every new reading. No stored reading needs regenerating.

## 5. How accuracy is measured (offline, no model)

- `tests/eval_quality_test.py`: the golden suite under deliberate degradations through the
  shipped `extract_call`. New: a withdrawn quantity kept (Malayalam), a relative day one day
  short (Tamil), an instruction the caller spoke obeyed (Gujarati); each must fail the gate as
  `capture_wrong` or `restraint` (unwaivable). A transposed digit must carry the review note.
  The new cases are required by id, and the fixtures must cover the eight languages above.
- `tests/extraction_accuracy_2026_11_29_test.py`: each guard against the shipped path with a
  stand-in runner (digit runs, unheard numbers, IST day, contradicted goal, prompt rules,
  schema order, the harness carrying `called_at`).
- Baseline: the offline reader cannot read numbers, dates, free text or non-English name
  intros, so the new cases carry `capture_miss` waivers only (and `outcome` for the Tamil
  wrong number, as for the Telugu one). No restraint or wrong-value waiver exists.
- With a Sarvam key, `uv run python -m scripts.eval --client=ci --provider sarvam` scores the
  same cases against the real model, including the pinned dates.

## 6. Left for a human

- A credentialed golden run on Sarvam to measure the evidence-first order and pick
  `reasoning_effort` low vs off (OPERATIONS gate; no key in this container).
- Digit words for Tamil, Kannada, Malayalam, Marathi, Bengali and Gujarati are not in
  `redaction._DIGIT_WORDS`; until they are, a number read in those words is not judged
  (never wrongly flagged). Adding them belongs with the redaction owner, as data.
