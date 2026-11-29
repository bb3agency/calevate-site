# The shared LLM layer: inventory, sources and what changed (D-1074)

Area: model-leg selection, provider clients, structured output, thinking, temperature,
retries and repair, caching, token budgets, redaction hooks, tracing, prompt versions and the
offline eval harness. Written 29 Nov 2026 on branch `ai/llm-shared-layer` (base 0.8.0,
`29b4ad619`).

## 1. Sources read for this map (29 Nov 2026)

Every vendor fact below that the code relies on comes from one of these pages, read on the
date given. The Google pages now redirect from `ai.google.dev/gemini-api/docs/*` to
`aistudio.google.com/docs/*` and show no "last updated" date.

| # | Source | What it settles |
|---|---|---|
| G1 | aistudio.google.com/docs/openai (OpenAI compatibility) | `reasoning_effort` on Gemini 2.5: `minimal` and `low` both map to a 1,024-token budget, `medium` 8,192, `high` 24,576, `none` disables thinking "only for 2.5 models". Gemini 3 Flash and 3.1 Flash-Lite: levels map to the same-named `thinking_level`. "Reasoning cannot be turned off for Gemini 2.5 Pro, Gemini 3, or Gemini 4 models." Unset means the model's default. `service_tier` `flex`/`priority`, default standard. |
| G2 | aistudio.google.com/docs/thinking | gemini-3.1-flash-lite and gemini-3.5-flash-lite default to `minimal`, "Near-off thinking, lowest latency"; gemini-2.5-flash-lite is off by default. Minimal suits "fact retrieval or classification"; low suits "Cost- and latency-sensitive workloads ... Still capable on agentic tasks"; high suits complex coding and agentic work. Thinking tokens are billed as output. |
| G3 | aistudio.google.com/docs/structured-output | Output is "syntactically correct JSON", values must still be validated ("always validate values in your application", "schema-compliant but semantically incorrect outputs"). `minLength`/`maxLength`, `minProperties`/`maxProperties`, `uniqueItems` are not enforced and are stripped; `minItems`/`maxItems` are enforced. Oversized schemas are refused with 400 INVALID_ARGUMENT. |
| G4 | ai.google.dev/gemini-api/docs/generate-content/gemini-3 and .../interactions/gemini-3 (via search, quoted) | "For all Gemini 3 models, we strongly recommend keeping the temperature parameter at its default value of 1.0"; below 1.0 "may lead to unexpected behavior, such as looping or degraded performance". |
| G5 | aistudio.google.com/docs/prompting-strategies | Gemini 3: put behavioural constraints in the system instruction; supply all context first and the specific instruction or question last; consistent few-shot formatting, and too many examples overfit; use structured output for complex JSON rather than describing it. |
| A1 | learn.microsoft.com/azure/foundry/openai/how-to/structured-outputs (ms.date 2026-08-24) | `response_format: {"type": "json_schema", "strict": true}` on Chat Completions; every field required, `additionalProperties: false`, up to 100 properties and five levels of nesting; `minLength`, `pattern`, `minItems` and others unsupported; key order follows the schema; structured outputs not supported with parallel tool calls; supported on `gpt-4o-mini` 2024-07-18 and `gpt-4.1*`. |
| S1 | docs.sarvam.ai/api-reference-docs/chat/chat-completions | `sarvam-105b`; `response_format` supports `json_schema` ("enables Structured Outputs"), `json_object`, `text`; `reasoning_effort` `none`/`low`/`medium`/`high`/`max`, default medium, "Set to `null` to turn reasoning off"; temperature 0-2, default 1.0 with reasoning on and 0.6 off; `max_tokens` default 2048; key in `api-subscription-key` (Bearer also listed). |
| E1 | developers.openai.com/api/docs/guides/evaluation-best-practices | Mix production, historical and expert data with typical, edge and adversarial cases; automate scoring where possible; run evals on every change; judges show position and verbosity bias and must be calibrated against human labels. |
| E2 | arxiv.org/abs/2604.23178 (Apr 2026) and arxiv.org/abs/2606.19544 (Jun 2026), via search | Style bias now dominates position bias in judges; high test-retest reliability can coexist with position bias, so measure bias separately; judge rankings move across tasks, so validate on your own labelled set. |
| R1 | discuss.ai.google.dev "Thinking ate all the tokens and hit MAX_TOKENS" and the 3.1 Flash-Lite `maxOutputTokens` thread (via search) | REPORTED, not vendor documentation: thinking tokens appear to draw on the output cap. Google's own pages do not say. |

UNKNOWN: whether Gemini thinking tokens count against `max_tokens` on the OpenAI-compatible
surface (R1 is community reports only); whether Sarvam's `json_schema` accepts every keyword
our schemas use (a 400 degrades, see §4); Langfuse behaviour (no client is built, §5).

## 2. Inventory: every generation through the shared layer

All of these run in workers or scripts, never in a request handler. Legs: D-899's order, our
Gemini (`agents/assist_leg.google_assist_leg`, `copilot_fast_model`, a Gemini 3 Flash-Lite)
first, Azure only where configured, then the disclosed Sarvam standby; `gemini_only` jobs stop
at Gemini (D-827). Every row now names its task in `apps/workers/generation.TASKS`.

| Task | Call site | Output | Settings (temp / thinking) | Validation |
|---|---|---|---|---|
| business_type | workers/business_type.py | one type from a closed list | 0.0 / minimal | strict schema + parse |
| step_progress | workers/step_progress.py (gemini_only) | which steps a call reached | 0.0 / minimal | strict schema + parse |
| kb_teach_sort | workers/kb_teach.py | owner's text sorted into parts | 0.1 / minimal | strict schema + parse |
| gap_topics | workers/gap_topics.py (gemini_only) | topics knowledge lacks | 0.1 / minimal | strict schema + parse |
| caller_help | workers/caller_help.py (gemini_only) | answer from the business's facts | 0.1 / minimal | strict schema + grounding parse |
| teach_questions | workers/teach_questions.py (gemini_only) | question for the owner | 0.1 / minimal | strict schema + parse |
| script_edit_map | workers/script_writer.py `edit_map` | where an edit goes | 0.1 / minimal | strict schema + parse |
| business_outcomes_draft | workers/business_outcomes_draft.py | call outcomes | 0.2 / minimal | strict schema + parse |
| lead_fields_draft | workers/lead_fields_draft.py | lead fields | 0.2 / minimal | strict schema + `fields_from_model` |
| core_labels | workers/core_labels.py | core labels in the business's words | 0.2 / minimal | strict schema + parse |
| field_suggestions | workers/field_suggestions.py (gemini_only) | suggested fields | 0.2 / minimal | strict schema + parse |
| step_outcomes | workers/step_outcomes.py via `OutcomesAsk` | step endings | 0.2 / minimal | strict schema + parse + salvage |
| script_plan | workers/script_writer.py `_ask_steps` | the script's step plan | 0.2 / low | strict schema + outline checks + repair |
| company_training_review | workers/company_training_draft.py | review findings | 0.2 / low | strict schema + parse |
| agent_test_judge | workers/agent_test_ai.py `judge_conversations` | verdict per conversation | 0.1 / low | strict schema + parse; rule checks in code |
| agent_test_improve | workers/agent_test_ai.py | script edits and facts | 0.3 / low | strict schema + send-back parse |
| first_run_questions | workers/first_run.py | owner questions | 0.3 / minimal | strict schema + parse |
| company_training_proposal | workers/company_training_draft.py | training lines | 0.3 / minimal | strict schema + parse |
| campaign_whatsapp_follow_up | workers/campaign_whatsapp_follow_up.py | follow-up message | 0.3 / minimal | strict schema + parse |
| profile_wording | workers/profile_wording.py | profile wording | 0.3 / minimal | strict schema + parse |
| starter_steps | workers/starter_steps.py | first steps | 0.3 / minimal | strict schema + parse |
| step_frame, step_parts | workers/step_writer.py | frame and loose lines | 0.3 / minimal | strict schema + lints + repair |
| business_copy | workers/business_copy.py (gemini_only) | screen examples | 0.4 / minimal | strict schema + provider check + salvage |
| opening_line | workers/opening_line.py | opening line | 0.5 / minimal | strict schema + notice checks |
| step_words | workers/step_writer.py `write_step` | one step's lines | 0.6 / minimal | strict schema + lints + repair |
| agent_test_scenarios | workers/agent_test_ai.py | test callers | 0.9 / minimal | strict schema + parse |
| kb_gloss | workers/kb_gloss.py (background_leg) | English gloss | 0.0 / minimal | text, truncation logged |
| copilot_memory | workers/copilot_memory.py (background_leg) | remembered facts | 0.0 / minimal | strict schema on both legs (was `json_object` on Azure) |
| weekly_summary | workers/weekly_summary.py (background_leg) | week paragraph | 0.2 / minimal | `clean_summary` |
| script_eval_judge | scripts/eval_script_writer.py | rubric scores (offline) | 0.0 / low | strict schema + quote checks |

Outside the shared ladder, owned by their own lanes and unchanged here: the first post-call
extraction (Sarvam permanently, `GEMINI_EXTRACTION_DEFAULT is False`, strict schema with a
`json_object` degrade, reasoning `low` then `off` on truncation, `workers/extraction.py`); the
call-language pass (Sarvam, `json_object`, reasoning off, `workers/call_language.py`); Pip's
streamed tool loop (`copilot/service.py`, temperature 0.2 or the Gemini 3 default, its Sarvam
standby with reasoning off); the PDF turn on Gemini's native API (`workers/gemini_native.py`);
document OCR (`workers/document_ocr.py`, temperature 0 or the Gemini 3 default); the call
simulator and its judge (`workers/call_sim/`, `json_object`, offline evaluation only).

## 3. Gaps found, against the targets

1. **Thinking was never stated.** No dashboard assist sent a thinking control, so every
   Gemini answer ran at the model's default (`minimal` on 3.1 Flash-Lite, G2) and every
   Sarvam standby answer at Sarvam's default medium (S1), billed as output inside the
   standby's 4,096-token ceiling, the failure that emptied a Pip answer on 30 Oct 2026.
2. **`reasoning_effort: "off"` was spelled the Sarvam way for every vendor.** `chat.py` sent
   JSON `null`; on Gemini the off value is `none`, and only on 2.5 (G1).
3. **Background jobs lowered Gemini 3's temperature.** `kb_gloss` and `copilot_memory` sent
   `temperature: 0`, `weekly_summary` 0.2, straight to `copilot_fast_model`; the dashboard
   ladder already dropped it (D-786), the background leg did not. Google warns this can loop
   (G4).
4. **The Sarvam standby was never given the schema.** Every ladder answer from the standby
   was free-text `json_object` parsed by `_first_json_object`, although Sarvam documents
   strict `json_schema` (S1). `copilot_memory` likewise sent Azure `json_object` although
   Azure enforces strict schemas (A1).
5. **A malformed answer got no repair.** A paid answer with no readable JSON object fell
   straight to the standby or a refusal; only a parse that raised named problems was sent
   back.
6. **The leg and settings were not recorded per output.** The meter recorded the model, but
   not the task, prompt, thinking, temperature, output format or repairs, so two outputs of
   one task could not be compared.
7. **The eval harness scored only extraction and the script writer.** No offline way to
   score an arbitrary task's ladder behaviour.
8. Not built and not built here: Langfuse tracing (config only, no client), explicit context
   caching (rejected at current volume; implicit caching measured on Pip, memory
   `35a5ccdb`), a prompt version per task (per-writer `PROMPT_VERSION` exists only where a
   stored output must be regenerated: `business_copy`, `caller_help`).

## 4. What changed

- `apps/workers/generation.py` (new): `TASKS`, every task's temperature, thinking level and
  reason; `sent_temperature` (none on Gemini 3); `ceiling` (+1,024 tokens on the Gemini leg
  for a task thinking above minimal, the scale of G1's `low` budget, because R1 reports
  thinking draws on the cap); `prompt_fingerprint` (a 12-hex id of the instruction, so every
  prompt edit is traceable with nothing to bump); `GenerationRecord` (task, prompt id, leg,
  model, thinking, temperature, output format, repairs; never text).
- `apps/workers/chat.py`: `ReasoningEffort` is our vocabulary (`off`, `minimal`, `low`,
  `medium`, `high`); `thinking_wire` spells it per vendor: Sarvam `null`/`low`/levels,
  Gemini 2.5 Flash `none`/`low`, Gemini 3 `minimal` for off, Pro `low`, Azure omitted (its
  models are GPT-4-class and the wire id is a deployment name).
- `apps/workers/script_assist.ask_json`: takes `task=` instead of `temperature=` (every
  caller migrated); sends the task's thinking on Gemini; gives the Sarvam standby the same
  strict schema with the same one-time `json_object` degrade and thinking off, counted on the
  `standby` health leg; a paid answer with no readable JSON gets one repair with
  `NOT_JSON_PROBLEM` and its own text sent back, then the plain refusal; the answer carries a
  `GenerationRecord`, logged once as `ai_generation`.
- `apps/workers/background_leg.BackgroundLeg.complete`: takes `task=`; no temperature on
  Gemini 3; the task's thinking; the ceiling; logs the record. `copilot_memory` sends its
  strict schema on Azure too.
- `apps/api/crm/assist.meter_assist` and the standby meter write the record into
  `usage_events.meta` beside the model, so every metered output names its task, prompt id,
  thinking, temperature, output format and repairs.
- `scripts/eval_ai_tasks.py` + `tests/fixtures/ai_task_cases/*.json`: the offline harness
  that runs any task's recorded answers through the real `ask_json` with the transport
  replaced (`httpx.MockTransport`), and checks the outcome, the leg, the repairs, the output
  format, the wire values per request and the value. `tests/eval_ai_tasks_test.py` runs every
  case on every test run.

## 5. How accuracy is measured now

- `tests/eval_ai_tasks_test.py`: every recorded case passes (strict schema asked on every
  leg, the 400 degrade, one repair for malformed JSON and none for a cut-off answer, the
  standby's schema and thinking-off, `low` with headroom on judges, no temperature on Gemini
  3, Gemini 2.5's spelling); every task a call site names has settings and none is unused;
  each vendor's thinking spelling; background jobs' temperature and thinking.
- Another lane adds a case file to `tests/fixtures/ai_task_cases/` with its task's real
  parse function as the reader and recorded answers; nothing else is needed.
- In production, `usage_events.meta` (`task`, `prompt_id`, `thinking`, `output_format`,
  `repairs`) and the `ai_generation` log line let an operator compare repair rates and legs
  per task and per prompt version. Judges remain uncalibrated against human labels (E1, E2):
  `scripts/judge_calibration.py` exists for the agent-test judge; the script-eval judge asks
  in both orders.

## 6. Decisions taken in this lane

1. Thinking stays `minimal` (the model's own default, now stated) for classification and
   drafting; `low` only for single-request judgements over many rules (script plan, training
   review, agent-test judge and improver, script-eval judge). Step writing stays `minimal`
   because it is many requests per script inside a person's wait.
2. Temperatures keep the values the call sites had; on Gemini 3 none is sent.
3. Azure gets no thinking key; the Sarvam standby always thinks off.
4. A prompt fingerprint instead of a hand-bumped prompt version per task; `RULES_VERSION` /
   `PROMPT_VERSION` stay where stored outputs must be regenerated, and none was bumped (no
   stored output needs regenerating for this change).
5. No migration: the record travels in the existing `usage_events.meta` and in a log line.
