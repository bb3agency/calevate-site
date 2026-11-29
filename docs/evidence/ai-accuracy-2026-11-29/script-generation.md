# AI accuracy: script generation (29 Nov 2026)

Lane `ai/script-generation`, on 0.8.0 (`29b4ad619`). Scope: `apps/api/agents/script_*`,
`script_builder`, `apps/workers/step_writer.py`, `step_outcomes.py`, the frame writer, the
opening-line writer, the facts judge, `writer_guidance` / `spoken_style.json`, and the practice
judge's rules in `apps/api/agents/call_rules.py`.

## 1. Inventory: where AI writes or judges something the owner sees or the call relies on

Every call below goes through `workers/script_assist.ask_json`, the dashboard AI ladder (D-899:
the account's own Gemini first, Azure only where configured, then the masked Sarvam standby).
Each sends a strict `json_schema` response format (degrading to `json_object` on a 400), parses
the JSON in code, and sends a refused answer back once to the same leg with its problems
(`repair_rounds`, the `Repair` turn carrying the leg's own answer).

| Writer / judge | Prompt | Inputs | Schema | Validation after parse | Stored / shown |
|---|---|---|---|---|---|
| Task steps read from a numbered main task | `script_writer.TASK_STEPS_INSTRUCTION`, temp 0.2 | main task | `TASK_STEPS_FORMAT` | count must match the list | plan only |
| Outline (no owner plan) | `script_writer.OUTLINE_INSTRUCTION`, temp 0.2 | brief, main task, sources | `OUTLINE_FORMAT` | `script_plan.outline_problems` | plan only |
| One step's words | `step_writer.STEP_INSTRUCTION`, temp 0.6, `STEP_MAX_TOKENS` 3000 | `step_request`: business name, type line (D-1065), what the business does, direction, languages, register note, tone, main task, owner's request, **owner's facts**, source passages by word overlap, opening already said, steps either side, the step's plan, owner words/actions, screen note only for screen steps | `step_format(languages)`: instruction, procedure, examples per language, qa | `parsed_step` (English instruction, own-script turns, turn count, spoken swaps); then `script_writer.checked`: the check registry's writer findings, `example_problems`, way-outs, and now unsupported answers; failing steps rewritten alone up to `REWRITE_ROUNDS` = 2; what is left becomes `LeftOut` warnings on the draft | campaign / line `script_proposal`, shown in the Script review with warnings |
| Frame (identity, goal, business line, purpose, ending, objections) | `step_writer.FRAME_INSTRUCTION`, temp 0.3 | `frame_request`: business, type, direction, language, what it does, main task, **owner's facts**, label rule, source passages, steps, owner's answers | `_FRAME_FORMAT` | English parts by `english_problem`; frame findings fixed once by `write_parts` (`_frame_fixed`) | same draft |
| Parts repair (single lines outside steps) | `step_writer.PARTS_INSTRUCTION`, temp 0.3 | each line, its path, what failed | `_PARTS_FORMAT` | a line is kept only where its finding is gone | same draft |
| Opening line | `opening_line.OPENING_WRITER_INSTRUCTION`, temp 0.5 | `ScriptBrief.user_message` (business, type, direction, spoken-style guide, facts with the label rule, capabilities, owner's words) | `opening_line` + notice words | `opening_problems` + provider/said-line/spoken-line lint; refused answers sent back with the exact problems | `opening_line`, notices (founder's: untouched here) |
| Edit map (owner asks for a change) | `script_writer.EDIT_MAP_INSTRUCTION`, temp 0.1 | the ask and the script's parts | `_EDIT_MAP_FORMAT` | only mapped parts change | draft |
| Step outcomes | `step_outcomes.ASK` | steps, main task, aims, `lead_fields_draft.business_context`, sources | `_FORMAT` with quotes | quote must be found in the material by code, figures must be in it, case sets covered, provider names refused | `step_outcomes`, Pip-owned only |
| Starter steps | `starter_steps` | `business_context` | inline schema | `screen_text_problems` | starter job steps |
| Practice judge | `agent_test_ai.JUDGE_INSTRUCTION` + `call_rules.judge_rules()`, temp 0.1, on another model family (`judge_leg`) | `brief_text`: script, objections, pinned facts, **business facts** (new), knowledge titles, actions | `_JUDGE_SCHEMA` | `judgements_from_model`; deterministic `RuleContext` hard checks | practice results |

Deterministic guards on everything a script line may claim (`script_checks.CHECKS`): figures
(`unknown_figure`), offers, assurances, promises outside the manifest, later-call promises,
addresses, labels, owner "Never" rules, AI/recording notices (hard rule 5, founder's), English
instruction, own-script lines, provider names in examples.

## 2. What was found

1. **The step and frame writers saw only the first 600 characters of the facts, cut
   mid-fact.** `"; ".join(brief.facts)[:FACTS_BUDGET]` over `owner_facts` (up to 3000
   characters: profile hours, branches, every offer with its price, FAQs, staff, booking, then
   the D-1071 business facts, then pinned and known facts). The business's own facts came last
   and so reached no step; a cut could end inside a figure.
2. **The writer never repaired, nor warned, its own invented figure or its own break of an
   owner's "Never" rule on a step.** `writer_findings` reused the healer's filter
   (`Check.heals`), and `unknown_figure` and `owner_rule` are `heals=False` (right for the
   healer, which lacks the facts). `_off_step_warnings` only reports findings on no step. So
   such a line went into the draft silently; `owner_rule` then blocked Put it live with no
   repair. `script_assist.language_problems`, which once caught figures, has no production
   caller since the rebuild.
3. **A step's `qa` answer had no grounding guard at all.** The instruction says "answered ...
   from the fact that answers it, and only where one does"; nothing checked it. The registry's
   `ignored_fact` checks the opposite direction only.
4. **Figures were compared letter by letter.** `\d` matches Devanagari and Telugu digits, so a
   Hindi line with the right fee in Devanagari digits read as an invented figure and its
   repair was told to leave the fee out.
5. **The practice judge was told "a fact in neither the pinned facts nor the knowledge is
   invented", but the agent also holds the business profile's [T0 FACTS]** (hours, branches,
   offers, booking, the business's own facts). An agent that said its hours right could be
   judged to have invented them.
6. **Step outcomes and starter steps were not given the business's own facts**
   (`lead_fields_draft.business_context` listed services, FAQs, staff, booking, branches, but
   not `business_profiles.facts`).
7. Checked and found sound: trade-neutral examples (D-1065), business type in every request
   (D-1065), schema on every call, a bounded repair everywhere, step outcomes grounded by
   code-found quotes, the judge on a different model family than the agent, Gemini 3
   temperature left at the default (D-786).

## 3. What changed

| # | Change | Where |
|---|---|---|
| 1 | `facts_for(facts, about, budget)`: whole facts only, those sharing the most words with the step (or the call and its steps) first, the rest in order, within the same 600 characters, in the owner's order. `FACT_LABELS_RULE` now reaches a step request when a labelled fact is shown (it reached only the frame and the opening). No budget raised. | `apps/workers/step_writer.py` |
| 2 | `Check.writer_repairs`: a `heals=False` check the writer still rewrites its own new line for. Set on `unknown_figure` and `owner_rule`. `repairs(writing=True)` honours it; the healer (`writing=False`) is unchanged, so no stored script is rewritten for it. What survives the two rounds becomes a draft warning. | `apps/api/agents/script_checks.py` |
| 3 | `script_lint.unsupported_answer` / `unsupported_answer_problems`: an English step answer must share a word (in some form) with the facts, owner's words or sources; a bare "Yes, we do" is judged on the question's words; "I do not have that detail" and "the team will confirm" claim nothing; grounding with under 12 English words is not judged. Run in `script_writer.checked` only (a saved script is checked without its sources), so the step is rewritten told exactly what failed. | `apps/api/agents/script_lint.py`, `apps/workers/script_writer.py` |
| 4 | Figures compared by value: digits of any script normalised to ASCII. | `script_lint._figure_digits` |
| 5 | `AgentBrief.business_facts` (= `profile_fact_lines`, the agent's [T0 FACTS]); `brief_text` lists them; the judge's facts rule reads "a pinned fact or a business fact"; `RuleContext.known` includes them. | `test_conversations.py`, `agent_test_ai.py`, `call_rules.py` |
| 6 | `business_context` lists the business's own facts under their names. | `apps/workers/lead_fields_draft.py` (another lane's file; three lines) |
| 7 | The writer eval scores `unsupported_answer` on every case. | `scripts/eval_script_writer.py`, `tests/fixtures/script_writer_cases/baseline.json` (new key, 0 on all 12 recorded cases) |

Not changed, on purpose: notices (founder's), any stored script, prompt or rules versions (no
stored output needs regenerating: the changes act on the next draft), the in-call prompt, the
shared ladder in `script_assist` (other lanes' surface), temperatures.

## 4. Settings against the vendor docs

- **Structured output.** Both legs already send a strict `json_schema`. Gemini: output is
  "syntactically correct JSON that matches the schema" but not semantically checked, so "always
  validate values in your application"; `minLength`/`maxLength` are ignored, `minItems`/
  `maxItems` enforced (aistudio.google.com/docs/structured-output, redirected from
  ai.google.dev/gemini-api/docs/structured-output, read 29 Nov 2026, no date on page). Azure:
  every property required, `additionalProperties: false`, keys come back in schema order,
  `minItems`/`maxItems`/`maxLength` unsupported, `gpt-4o-mini` 2024-07-18 supported
  (learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/structured-outputs, ms.date
  24 Aug 2026, read 29 Nov 2026). Our schemas carry no length keywords and every length rule is
  enforced in code (`parsed_step`, `opening_problems`), which is what both pages ask.
- **Thinking.** Gemini 2.5 Flash-Lite (the platform default, `gemini-2.5-flash-lite`) has
  thinking off by default; 2.5 Flash and Pro think dynamically by default
  (aistudio.google.com/docs/thinking, read 29 Nov 2026). On the OpenAI-compatible surface "If
  no `reasoning_effort` is specified, Gemini uses the model's default", and `"none"` turns it
  off for 2.5 models (aistudio.google.com/docs/openai, read 29 Nov 2026). The writer sends none,
  so a Flash-Lite account writes without thinking. Left as is: every answer is validated and
  repaired by code, and no measurement here shows thinking would lower the repair rate;
  `script_assist` is the shared ladder.
- **Temperature.** Unchanged (step 0.6 for varied example turns, frame/parts 0.3, outline 0.2,
  edit map 0.1, judge 0.1). Gemini 3 keeps the vendor default (D-786, `keeps_default_temperature`).
- **Sarvam.** The standby leg is masked and gets `json_object` (D-127 G-1); nothing here
  changes it. `docs.sarvam.ai` is egress-blocked from lanes: UNKNOWN beyond D-780's reading.

## 5. Prompt and evaluation practice cited

- Restrict to the provided material, allow "I don't know", and verify each claim against a
  supporting quote, retracting it when none is found; these reduce hallucinations "but they
  don't eliminate them entirely" (platform.claude.com/docs/en/test-and-evaluate/
  strengthen-guardrails/reduce-hallucinations, read 29 Nov 2026). The step outcomes already
  require a code-found quote; `unsupported_answer` is the cheap deterministic version of that
  check for step answers, with the honest "team will confirm" answer allowed.
- Offline evals: narrow golden sets per failure mode, with failures and clean counter-examples;
  deterministic code scorers first; LLM judges validated against human labels and watched for
  verbosity bias; versioned datasets run in CI (mlflow.org/articles/offline-llm-evaluation,
  6 Oct 2026, read 29 Nov 2026).
- LLM-as-judge biases: position, verbosity and self-preference; swap orders, control length,
  judge with another model family (arXiv 2306.05685 MT-Bench; arXiv 2410.21819 self-preference;
  search 29 Nov 2026). The practice judge already runs on another family (`judge_leg`) and the
  writer eval's `--judge-against` asks both orders; neither is in CI.

## 6. How accuracy is measured now

- `tests/ai_accuracy_script_generation_2026_11_29_test.py` over
  `tests/fixtures/script_generation_accuracy/grounding_cases.json`:
  - 13 step answers from six kinds of business, labelled supported or unsupported: every label
    must match, and the set must flag exactly the invented ones (precision and recall 1.0);
  - 7 figure cases, including Devanagari and Telugu digits and Indian digit grouping;
  - 2 fact-selection cases whose needed fact lies past the old 600-character cut: shown whole,
    in order, within budget;
  - the writer rewrites its invented figure and its owner-rule break while the healer does not;
  - the writer sends back an unsupported step answer, and not a line the owner already had;
  - the practice judge's brief and rules carry the business facts.
- `scripts/eval_script_writer.py` scores `unsupported_answer` on the twelve recorded cases
  (baseline 0 each), so a writer change that starts inventing answers moves the CI baseline.

## 7. Known limits

- `unsupported_answer` reads English word overlap: it catches a claim with no tie to any fact
  and passes a wrong claim that shares a word with one ("open on Sunday" beside "Open:
  Mon-Sat"). Facts written mostly in another script are not judged.
- Number words ("five hundred") are not read as figures; only digits are.
- Objection responses are written in the call language and are only figure-checked.
- `inputs_fingerprint` (practice runs) does not include the business facts, so editing them
  does not by itself mark the last practice run stale.
