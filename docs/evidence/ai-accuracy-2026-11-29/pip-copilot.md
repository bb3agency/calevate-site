# AI accuracy map: Pip, the dashboard copilot, client side (D-1075)

Area: `apps/api/copilot/` (system prompt, area tools, the tool loop, memories and routines,
read tools, write and console actions, grounding, refusals) and `apps/workers/copilot_*.py`.
Lane: AI accuracy, 29 Nov 2026. Evidence classes follow hard rule 11.

## 1. Inventory: where AI generates or judges something a client relies on

| # | Surface | Model leg | Inputs | Output and schema | Validation, storage, display |
|---|---|---|---|---|---|
| P1 | Pip's answer (client realm) `service._run_tool_loop` | Console tiers `copilot_fast_model` / `copilot_planning_model` (Gemini, defaults `gemini-3.1-flash-lite` / `gemini-3.5-flash-lite`, `engine.py:1317`), picked by `model_tiers.route_tier`; Azure only where configured; Sarvam standby masked (`masked_messages`) and tool-less | Static prefix (`prompt.SYSTEM_PROMPT` + area tool array), screen block, LIVE BUSINESS STATE (`context.py`), recalled memories (as a fact), history (12 turns), attachments, the question, `CLOSING_RULES` last | Prose, or tool calls (`set_fields`, `<area>_find` / `<area>_do`, `open_screen`, `run_in_background`) | Text held per turn until the turn is judged; `validate_fill` re-checks every fill; action tier read only from the registry; refused claims withheld (`claims_a_change`); written-out calls retried once; **new: every figure checked against what the run was shown (`grounding.py`)**. Answer stored in the conversation (`transcript.py`), unmasked after D-788 consent. |
| P2 | Pip's answer (admin realm) `admin_routes` | Same loop and tiers | `admin_prompt.ADMIN_SYSTEM_PROMPT`, per-surface tool arrays | Same | Same checks; **new number check applies to both realms**. |
| P3 | Tool choice | P1's model | Area tool descriptions (`areas.ENTRIES`, one line per action), argument names and enums | `{action, args}` per area | `areas.resolve` refuses an unknown action or argument with the action's full schema (one corrective turn); read budget "at most three for one question" in the prompt; identical repeated lookups refused. Eval: `scripts/copilot_tool_eval.py` + `tests/fixtures/copilot_tool_choice.json` (oracle offline; live run is an operator step, no key on the build machine). |
| P4 | Knowledge answers `tools._search_knowledge` -> `retrieval.service.look_up` | No model: keyword router (`retrieval/routing.py`) + T0 compiled facts + pgvector store | The question Pip writes | Passages with provenance labels | **New: a store-routed question is led by the compiled block's strong lines (`tiered.lead_with_compiled`)**; degradation disclosed (`_DEGRADED_NOTE`); undelivered sources named, never passed off. |
| P5 | Episodic memories `memory.remember_exchange` | No model | Question + answer | Redacted text row (`redacted_content`) | 180-day retention, erasure by tenant and by phone digits. |
| P6 | Memory recall `memory.recall` / `admin_memory.recall` | No model (lexical + recency) | The question | `<memory>` block as a fact | XML-escaped. **New: each item carries its IST date and the label says to look a count, status or amount up again.** |
| P7 | Distilled memories `workers/copilot_memory._distil_person` | `background_leg` (Gemini first, Azure where configured), `temperature=0`, `json_schema` strict on Gemini, `max_tokens=512` | A person's quiet episodes (bounded 20) **+ new: up to 15 remembered facts, numbered** | `{"facts": [...], "outdated": [...]}` | Parsed strictly, capped in count and length, redacted whole then cut; `NOT EXISTS` dedupe; idempotent stamp in one transaction; metered absorbed. **New: facts only from the owner's words, never from Pip's answers; facts the owner said changed are retired (deleted) before the new version is inserted.** D-788: runs only while the account's Pip consent holds. |
| P8 | Routines and jobs `copilot/routines.py`, `workers/copilot_jobs.py` | P1's loop in `job` mode (planning tier) | The stored, redacted instruction | Same as P1 | Every write is confirm-tier in a job (D-729); the number check applies to the job's answer too. |
| P9 | Model tier routing `model_tiers.route_tier` | No model (length, numbered steps, marker words) | The question | `fast` or `planning` | A miss costs plan quality, never a refusal (both tiers have every tool). Not changed. |
| P10 | Assist actions that reach other generators (`assist_actions.py`: teach sort, lead-field draft, second reading, business copy; `script_actions.py`: script draft) | Owned by their own lanes (knowledge, extraction, script writing) | | | Pip only proposes them (confirm tier); accuracy of those writers is mapped in their lanes' files. |

## 2. Research (read this session, 29 Nov 2026)

| Source | What it says that this lane relies on |
|---|---|
| Google, Function calling guide, https://aistudio.google.com/docs/function-calling (redirected from ai.google.dev; read 29 Nov 2026) | Best practices: "Be clear and specific" in descriptions; "Use specific types (integer, string, enum)"; "Keep active set to 10-20 tools maximum"; "Validate function calls before executing". Parallel calls "when they are independent". Past "roughly 20 to 30 tools" consider tool retrieval, because selection accuracy declines as the count grows. Modes `auto`, `any`, `none`, `validated`. |
| Google, OpenAI compatibility, https://aistudio.google.com/docs/openai (read 29 Nov 2026) | With no `reasoning_effort` "Gemini uses the model's default level or budget"; `reasoning_effort` `"none"` turns thinking off only for 2.5 models; "Reasoning cannot be turned off for Gemini 2.5 Pro, Gemini 3, or Gemini 4 models". Temperature not covered there. |
| Google, Gemini 3 guide, https://aistudio.google.com/docs/gemini-3 (read 29 Nov 2026) | Thinking is set by discrete levels; Gemini 3.5 Flash-Lite lists "`minimal` (default), `low`, `medium`, `high`". The page as read says nothing about temperature (the repo's no-temperature rule for Gemini 3 rests on D-786, read in an earlier session). |
| OpenAI, Function calling guide, https://developers.openai.com/api/docs/guides/function-calling (read 29 Nov 2026) | "Explicitly describe the purpose of the function and each parameter"; "Aim for fewer than 20 functions available at the start of a turn" (a soft suggestion); "Use enums and object structure to prevent invalid states"; "Don't make the model fill arguments you already know"; "Combine functions that are always called in sequence"; strict mode recommended. |
| Microsoft, Azure OpenAI structured outputs, https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs (ms.date 24 Aug 2026, read 29 Nov 2026) | Strict function calling with `strict: true`; "Structured outputs are not supported with parallel function calls" (set `parallel_tool_calls` false); all fields required, `additionalProperties: false`. Pip's area tools are deliberately `strict: false` (`args` shape depends on `action`) and validated server-side instead. |
| Anthropic, Writing effective tools for AI agents, https://www.anthropic.com/engineering/writing-tools-for-agents (published 11 Sep 2025, read 29 Nov 2026) | Consolidate into fewer workflow tools; namespace by resource; return readable names over ids; actionable errors with examples; small description changes can produce large gains; evaluate on realistic tasks with held-out sets. Pip's area tools (D-893) already follow this shape. |
| Hussain and Nielbo, "The Coverage Illusion", arXiv 2605.27220 (submitted 26 May 2026, read 29 Nov 2026) | Pre-retrieval routing cannot close the gap because "the need for LLM augmentation is only revealed after searching the index"; proposes a post-retrieval cascade, cheapest first, escalating only when a step returns nothing. Preprint, one production system: directional evidence. |
| Search summary on numeric hallucination guards (web search 29 Nov 2026; sources include arXiv 2603.10060 "Tool Receipts", arXiv 2509.06902) | Production pattern: extract every number from the answer and check it against tool output, with tolerances for formatting; known limits: number words, real numbers attached to the wrong metric, false positives on correct arithmetic. Secondary sources, REPORTED. |
| Search summary on LLM-as-judge pitfalls (web search 29 Nov 2026; arXiv 2410.02736, 2412.05579, 2606.19544) | Position, verbosity, self-preference and style biases; high test-retest reliability can coexist with severe bias; use judges for screening and calibrate against humans. Why this lane's evals are deterministic oracles, not a model judge. |

## 3. Decisions and changes

1. **Every figure Pip states is checked against what the run was shown** (`copilot/grounding.py`,
   wired in `service._run_tool_loop` for both realms and for jobs). Corpus: the person's
   message, screen and live blocks, history, tool arguments and tool results; never the
   platform rules, never this run's own prose or our notes to it. Forgiven reformattings:
   digit grouping, trailing zeros, Indian-script digits, date parts, 12/24-hour clock, list
   numbering, values under 10. On a miss the held answer is sent back once naming the figures;
   a second miss is shown with "I could not match every number above to your records." rather
   than withheld (a false positive must not cost the owner a right answer). Skipped when a
   picture or PDF is attached, because figures read off bytes are in no text. Logs carry a
   count, never a figure (hard rule 6). Closing rules in both realms now say "Give each number
   exactly as the lookup returned it" (not in the cached prefix: the prefix budget is untouched).
2. **Router: keywords stay; a post-retrieval fill makes a miss cost a query, never an answer.**
   The table routes Telugu and unlisted phrasings to the store, and `kb_chunks` does not hold
   the business profile, so "nothing on file" could be said about hours or treatments the agent
   speaks every call. `retrieval.service.look_up` now leads a router-chosen store answer with
   the compiled block's lines scoring at least `WEAK_T0_SCORE` (`tiered.lead_with_compiled`),
   mirroring the existing weak-T0 fill. A classification model call was rejected: it costs more
   than the store query it would save, adds latency to every knowledge question, and the
   evidence above favours a post-retrieval check over a smarter pre-retrieval router. Not
   applied when a caller asks for the store by name (`kb/store.search_store` reads the profile
   itself).
3. **Memories are dated and current.** Recall renders each item's IST date; the fact label
   tells the model to look a count, status or amount up again. The distiller now takes facts
   only from the owner's own words (Pip's answers report records that change) and is shown the
   person's newest 15 remembered facts so it can retire the ones the owner said changed; the
   retired rows are deleted, scoped to the person and to semantic rows, before the new version
   is inserted. Redaction on write is unchanged.
4. **Not changed, with reasons.** Temperature 0.2, or none on Gemini 3 (D-786); thinking left at
   the model default (vendor: default level when unspecified; Gemini 3 cannot turn it off); tool
   count per surface (area tools keep the client array at 29 entries: 13 areas x find/do, plus
`set_fields`, `open_screen` and `run_in_background`, measured 29 Nov 2026,
   inside OpenAI's soft 20-per-turn only by grouping, and the prefix budget has no room to grow);
   immediate-tier actions (D-500, reversible with Undo, founder-decided) stay immediate, every
   other write is confirm-first and every write in a job is confirm-first.

## 4. How accuracy is measured now (offline, no model)

- `tests/fixtures/copilot_number_grounding.json` + `apps/api/copilot/grounding_test.py`: 20-case
  golden set, both directions (invented, summed, rounded, computed figures must be named;
  reformattings must pass), including Telugu digits. A production false positive or miss is
  added as a case.
- `apps/api/copilot/loop_test.py`: an untraced figure is sent back once and only the correction
  is shown; a second miss is shown with the unchecked line.
- `tests/fixtures/unrouted_profile_questions.json` + `tests/kb_retrieval_quality_test.py`: questions
  no keyword row matches (English and Telugu) must reach the compiled line through `look_up`;
  the store's own passage still shows beside it. Both tests fail with the fold removed.
- `tests/copilot_memory_lifecycle_test.py`: a changed fact is replaced, not kept beside; nothing is
  retired unless named; the `outdated` parser keeps only integers in range.
- `tests/copilot_memory_test.py`: recalled items carry their IST date.
- Unchanged and still green: `prompt_budget_test.py` (prefix and tool array untouched),
  `copilot_tool_eval` oracle.

## 5. Open items that need something outside this repo

- A live tool-choice and grounding run (`make copilot-eval PROVIDER=google ...`) needs a Gemini
  key on the build machine; until then the accuracy of the model itself is UNKNOWN here and only
  the deterministic guards are measured.
