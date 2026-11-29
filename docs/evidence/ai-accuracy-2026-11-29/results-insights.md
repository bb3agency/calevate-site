# AI that judges and explains results to the owner (29 Nov 2026)

Lane `ai/results-insights`. Scope: the campaign Improve and Diagnose tabs, the weekly summary,
the daily summary, the account Improve page, QA sampling and judged call quality, and any
AI-written insight on a results page.

## 1. Inventory

Only one surface in this area has a model write words the owner reads: the weekly summary.
Every other surface is computed by deterministic code from the call rows. Each row below says
where its inputs come from, so the accuracy question for it is about sample size and
business fit, not about faithfulness to a prompt.

| Surface | Who writes it | Inputs | Output and validation | Stored and shown |
|---|---|---|---|---|
| Weekly summary (`apps/api/campaigns/weekly_summary.py`, `apps/workers/weekly_summary.py`) | **Model**: `background_leg` (our Gemini first, Azure only where configured, never Sarvam). Temperature 0.2. Thinking is left at the model's default. | `insight_facts(WeekFigures)`: counts and rates as display strings, the worst step's name, the best holder's name, the business's word for its callers (`caller_words_for`) and its own name for a reached goal (`stage_labels`, D-1067). No transcript, number or caller word. | One paragraph of plain text. **Now:** `insight_check.problems`, then one repair, then `composed_summary`. **Before:** only `clean_summary` ran (removed markdown and cut the length). | `weekly_summaries.summary` plus `figures` (jsonb). Shown on the Improve page as "Your week", with the figures beside it. |
| Diagnose cards (`campaigns/diagnose.py`) | Code | Last 30 days of the holder's real calls: `step_progress`, `call_mistakes`, `outcome_tag`/`duration_s`, `refusal_reason` | Drop-off needs `MIN_JUDGED_CALLS` (10). Early hang-ups need `MIN_ANSWERED_CALLS` (20), on this holder and on its peers. The sample is returned with each reading. | API `HolderDiagnosisOut`. Shown as the Improve tab cards. |
| Per-call step judging that feeds drop-off (`workers/step_progress.py`) | Model (Gemini only) | The redacted transcript | A "reached" claim must quote the caller's line (`copied_in`). | Another lane owns per-call judging. It is listed here because drop-off reads it. |
| `refusal_reason` (`calevate_shared.extraction`) | Sarvam's first post-call extraction (stays Sarvam) | The raw transcript | Strict enum, nullable | The extraction lane owns it. Listed because "Why people said no" reads it. |
| Best hours and the opening test (`campaigns/learning.py`, `improve.py`) | Code | People tried per IST hour; people per opening | Beta-Binomial `chance_better` with a minimum sample: 50 people per block at 98.75%; 388 answered per opening at 95%. | `campaigns.best_hours_applied` / `opening_test_result`. Shown on the Improve tab and the bell. |
| Account Improve (`campaigns/account_improve.py`) | Code | 30-day holder figures, number health, mistake patterns, follow-ups, contacts, Pip fixes | Each rate has a minimum (`_rate`). Spam flag: 30 recent / 60 baseline placed. **Best holder: now gated by a chance test (see 3b).** | `GET /v1/improve`, account Improve cards |
| Daily summary (`notifications/daily_summary.py`) | Code | Counts and rupees for one IST day; the business's stage and outcome names | Counts only. A day with nothing in it sends nothing. | Email and WhatsApp template. No model. |
| QA sampling (`quality/sampling.py`, `workers/qa_sampling.py`) | **Human** verdicts on a keyed-hash draw (`qa_sample_percent`, D-1064) | Calls of the closed IST week | Verdict enum checked by a database CHECK | Admin queue. No model judges here. |
| Monthly QA report (`quality/service.py`) | The harness computes it (`make qa-report`) | Golden transcripts run through the extractor | `QaReport` model | Stored per run and shown read-only. The extraction eval is another lane's. |
| Knowledge gaps on Improve | Code and a topic-naming model (`workers/gap_topics.py`) | Redacted caller questions | Topic names | The knowledge lane owns it. |

## 2. Research (each source was read this session, on the date given)

- Gemini OpenAI-compatible surface (aistudio.google.com/docs/openai, read 29 Nov 2026; the page
  shows no update date):
  - `reasoning_effort` maps to Gemini thinking levels or budgets.
  - "If no `reasoning_effort` is specified, Gemini uses the model's default level or budget."
  - `"none"` turns thinking off on 2.5 models.
  - Thinking cannot be turned off on 2.5 Pro, Gemini 3 or Gemini 4.
- Gemini thinking (aistudio.google.com/docs/thinking, read 29 Nov 2026):
  - gemini-2.5-flash-lite thinks "Off" by default.
  - "Simple tasks: Use minimal thinking for fact retrieval or classification."
  - **Applied:** the weekly summary sends no `reasoning_effort`. The Azure model (gpt-4o-mini)
    takes none. The default suits restating facts.
- Gemini prompting strategies (aistudio.google.com/docs/prompting-strategies, read 29 Nov 2026):
  - "Lower temperatures are good for prompts that require a more deterministic or less
    open-ended response."
  - Early Gemini 3 models should keep the default parameters.
  - Few-shot examples are recommended, with a warning about overfitting to them.
  - Put constraints and output format in the system instruction.
  - **Applied:** temperature stays at 0.2. The leg is Gemini 2.5 (every `gemini-3.*` is
    `selectable=False`). The prompt now has numbered rules and one example, with invented,
    trade-neutral figures.
- Gemini structured output (aistudio.google.com/docs/structured-output, read 29 Nov 2026):
  - "While output is syntactically correct JSON, always validate values in your application."
  - "Implement robust error handling for schema-compliant but semantically incorrect outputs."
  - The summary is one prose paragraph, so a JSON schema adds nothing. The checks below are
    the "validate values" step.
- Azure OpenAI structured outputs (learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/
  structured-outputs, ms.date 2026-08-24, read 29 Nov 2026):
  - Strict JSON schema; every field is required; `additionalProperties: false`.
  - gpt-4o-mini 2024-07-18 is supported.
  - Not used here (prose output). Recorded for the Azure rung.
- Zhao, Cohen and Webber, "Reducing Quantity Hallucinations in Abstractive Summarization",
  arXiv:2009.13312 (28 Sep 2020), read 29 Nov 2026:
  - Quantity entities (numbers, dates, money) are verified against the source.
  - **Applied:** the number check.
- Ji et al., "Survey of Hallucination in Natural Language Generation", arXiv:2202.03629
  (v7, 14 Jul 2024), read 29 Nov 2026: the survey covers data-to-text. Its abstract page
  says nothing specific about numbers (checked, and not relied on).
- Zheng et al., "Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena", arXiv:2306.05685
  (v4, 24 Dec 2023), read 29 Nov 2026:
  - Position, verbosity and self-enhancement biases, and "limited reasoning ability".
  - **Applied:** no model judges the summary. The check is deterministic, and the golden set
    scores it offline.
- Evan Miller:
  - "Formulas for Bayesian A/B Testing" (evanmiller.org/bayesian-ab-testing.html, dated
    1 Oct 2015, read 29 Nov 2026) gives the closed form `learning.chance_better` implements.
    The page says to add 1 to the success and failure counts, and to work in logs.
  - "How Not To Sort By Average Rating" (evanmiller.org, 6 Feb 2009, read 29 Nov 2026):
    with few ratings, a raw average outranks items with many.
  - **Applied:** the best-holder gate.
- Sarvam: not used in this area (the summary never takes the standby leg).
  `docs.sarvam.ai` was not needed.

## 3. What changed

### 3a. Weekly summary: the model works out no number

- `insight_facts` hands the model display strings only:
  - counts as plain digits;
  - percentages rounded half up from the counts (`whole_percent`; a stored 0.435 is
    43.4999… in binary);
  - each rate with its base: `answer_rate` with `outgoing_placed`, `best_goal_rate` with
    `best_answered`, and `drop_off_lost` with `drop_off_judged`.
- A rate below its sample is left out together with its base. The week's date is left out,
  because its digits would let a stray figure pass.
- `WeekFigures` stores the new sample sizes and percentages, so the card shows "50% of 80"
  (the paragraph's own figure) instead of rounding the float a second way.
  `WeekFiguresOut` gains `answer_rate_pct` and `outgoing_placed`, and the typed client is
  regenerated.
- `apps/workers/insight_check.py` is the deterministic check. It is generic, so any future
  AI-written insight can use it. It finds:
  - every digit run not in the facts (`figures_in`, the repo's one digit reader);
  - numbers written as words (the facts' own words are allowed);
  - a required fact that is missing (`calls`, `answer_rate`, `drop_off_step`, `best_name`
    whenever they are given);
  - a percentage given without its base;
  - a provider name (`business_copy.provider_problem`, D-679).

  Each problem names only digits and fact keys.
- The worker allows one repair, told exactly what is wrong. If the answer still fails, our
  own `composed_summary` is stored. That paragraph passes the same check on every golden case
  by construction. Every paid answer is metered. The log line carries only the result and a
  problem count.
- **Choice:** no "plain refusal" here. A refusal would leave the owner without the week.
  The composed paragraph is the plain, correct alternative.

### 3b. Best campaign or line: named only when clearly ahead

`account_improve.best_verdict` replaces `best_holder`:
- With two or more measured holders, the top goal rate must beat the others' pooled with
  `chance_better ≥ 1 − 0.05/k`. That is Bonferroni over the k holders it could have been:
  97.5% for two, 99% for five.
- `CompareOut` gains `best_state` (`too_few` / `too_close` / `named`), `best_chance` and
  `best_chance_needed`.
- The card says "None stands out yet" instead of wrongly saying "too few calls", and states
  the best one's answered calls.
- This also feeds the weekly summary's `best_name`, and "Use what works", which copies the
  best holder's opening and steps into others. A lucky 6/24 against 5/24 no longer names a
  best one.

### 3c. Best hours follow the business's hours (D-1066)

- A campaign with no hours of its own follows the business's. `improve.py` read only
  `campaigns.calling_hours`, so it measured and cut the best block inside the whole
  09:00-21:00 window. It could then recommend, and auto-apply, hours outside the business's
  own.
- `calling_hours_now` reads `business_window.effective_hours_sql`. The read path, apply,
  Pip's automatic run, the call-again draft and the Improve route all use it.
- Undo still restores NULL, so the campaign goes back to following the business.

## 4. How accuracy is measured (offline; no model is called)

- `tests/fixtures/insight_cases/weekly_summary.json` holds 15 golden cases:
  - faithful controls, including a step name holding a number and a people word in Telugu;
  - a recomputed share;
  - a re-rounded rate;
  - an invented week-on-week change;
  - spelled numbers;
  - a rate without its base (for both rates);
  - missing required facts;
  - a figure inside a bigger number;
  - a provider's name;
  - a rate below its sample.
- `tests/insight_check_test.py`:
  - every case draws exactly its expected problem kinds;
  - the composed paragraph passes on every case;
  - the facts are display strings with their bases;
  - percentages round half up.
- `tests/account_improve_test.py`:
  - one repair, then the stored paragraph, both answers metered;
  - a composed fallback after a failed repair;
  - the model never sees a raw rate;
  - a "too close" lead names no best;
  - a clear lead is named with its chance.
- `tests/campaign_improve_test.py`: best hours stay inside the business's 10:00-18:00.

The eval baseline is not involved: these are exact-property tests, not scored cases.

## 5. Left as it is, and why

- **The weekly summary stays in English.** The owner surface has no display language
  (D-1070's rejected alternative).
- **Refusal reasons get no minimum.** Each row is a plain count of calls, with "N calls"
  shown, not a claim.
- **The digit check cannot tell a coincidence.** A re-rounded rate that happens to equal
  another fact's count is caught only by the required and paired checks. In the golden
  set's re-rounded case, the required-fact check catches it.
