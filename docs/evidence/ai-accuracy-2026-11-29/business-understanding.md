# AI accuracy: the business understanding (29 Nov 2026)

Lane: business-understanding. Scope: what every other generation builds on. That is the
company training writer (D-995, D-1034), the business copy and its capability profile
(D-827, `BusinessFit.does_text`), the business-type suggestion, and the AI-written examples
that overlay the per-trade table (business copy placeholders, profile wording).

## 1. Inventory

| Generator | Model leg | Inputs | Output schema | Validation | Stored / shown | Regenerates when |
|---|---|---|---|---|---|---|
| **Business copy** `apps/workers/business_copy.py` (`generate_business_copy`) | Gemini only (`ask_json(gemini_only=True)`, `google_assist_leg` = `copilot_fast_model`, `gemini-3.1-flash-lite`); no Azure, no Sarvam, because it reads callers' questions (Sarvam ToS s.17.5) | `business_context` (name, chosen type, owner's brief, services, FAQs, staff roles, booking rules, branches, **facts (D-1071)**, knowledge titles, agents' names), **the owner's overview (new)**, pinned facts, lead-detail labels, open gaps, 30 days of callers' questions; all redacted | strict `json_schema` `calevate_business_copy`: placeholders, steps, starter lines, caller details, example questions, screen guide, **capabilities {evidence, reason, applies: bool or null} (new)**, objections, caller noun, Pip questions, starter words, sensitive | Pydantic `GeneratedCopy` (closed, length caps), `copy_problems` (markdown, emoji, providers, medical words, digits in spoken lines, textbook words, message blank, earlier-contact claim), `profile_problems`, one repair, `salvage`; **`ground_capabilities` (new)** | `business_copies.generated` (RLS); `GET /v1/business-copy`, admin panel, `useVerticalExamples`, `useBusinessCapabilities`, `business_fit` | signup, first brief, owner's Refresh (Pip), operator, 15-day check if inputs changed, prompt-version bump; **a change to the type, profile, facts, overview or knowledge (new)** |
| **Capability profile** (part of the copy) `tenancy/business_copy.Capabilities`, read by `capabilities_for` and `agents/business_fit.fit_of` | as above | as above | six capabilities | **a verdict stands only on a quote of the owner's own words (new)** | `BusinessFit.does_text` / `brief_text` feed the script writer, starters, practice callers; `offered` / `assumed` readings | as above |
| **Company training** `apps/workers/company_training_draft.py` (D-1034) | dashboard ladder `ask_json`: account's Gemini, Azure only where configured, Sarvam standby (masked) | `business_context` **now with the chosen type, still without agents' names (new)**, the owner's overview, knowledge sources, the live training and the owner's edits | strict schema of sections (`training_sections.SCHEMA`) | review pass with word-for-word quotes checked by code (`quoted_in`), owner edits kept, figures kept, one repair, shorten once; not saved when ungrounded | `company_trainings` | first agent, knowledge published or withdrawn, profile sections incl. facts, overview, Rewrite now, **type confirmed (new)** |
| **Business-type suggestion** `apps/workers/business_type._suggest` | dashboard ladder `ask_json`, temperature 0 (omitted on Gemini 3) | `business_context(include_type=False)`, **the owner's overview (new)** | strict enum of `verticals.json` keys plus a reason | `suggestion_from_model` (known key only); **not asked when the business says nothing but its name (new, `has_material`)** | `organizations.suggested_business_type` for the operator; changes nothing by itself | unconfirmed account with no suggestion, or "Suggest again" |
| **Profile wording** `apps/workers/profile_wording.py` | dashboard ladder | `business_context`, health judgement | `ProfileWording` | `clean_wording` | stored with the description it was written from | brief or services change; read-time check finds a draft for an older description and queues one |

How a consumer reads the current version: every reader goes to the row on each request
(`copy_for`, `capabilities_for`, `business_fit`); the web query is invalidated by the live
topic `account` (`live/topics.py`, `"business_copies": "account"`). Artifacts that were
*written from* the copy (a client's script, a starter's example lines) are not rewritten
when it changes: they are the client's (hard founder rule).

## 2. Findings (before this lane)

1. **Capabilities were judged without evidence.** The instruction said: when the
   description does not settle one, "judge what a business of exactly this kind usually
   does". The schema forced a boolean, so "unknown" could not be answered. A guessed True
   puts a booking or price in an agent's mouth (`assumed`); a guessed False hides a switch
   (`offered`).
2. **The owner's overview ("About the business") never reached the copy or the type
   suggestion**, only the company training.
3. **No regeneration on change.** A new fact, a type change or a new overview waited up to
   15 days (the scheduled check), and a type change did not rewrite the company training
   either.
4. **The company training ignored the business type**, a guard from before D-722 made
   `vertical_template` a person's choice.
5. **The type suggestion asked about name-only businesses**, where the model can only guess
   from the name, which its own instruction forbids.

## 3. What changed

- **Grounded profile** (`apps/workers/business_copy.ground_capabilities`, PROMPT_VERSION 9).
  Each capability returns `evidence` (copied words), `reason`, `applies` (true, false or
  null). Code keeps a verdict only when the quote is at least 4 characters and is a passage
  of the owner's own lines (`campaign_script_ask.copied_in`, tolerant of a letter or two in
  Telugu or Hindi). The business name, the agents' names, the lead-detail labels and callers'
  questions never ground a verdict. The type line grounds `health_business` alone. Anything
  else is turned back into unknown and recorded on the row as "Left out: What the business
  does, X (no words of the owner's show it, so it stays unknown)". A null is an answer
  (`capability_problems` no longer refuses it). The instruction drops "usually does".
- **Inputs**: the owner's overview joins the description, the evidence and the owner's
  words (which also decide whether medical words are the owner's).
- **Regeneration follows the inputs** (`tenancy/business_copy.queue_on_change`, trigger
  `changed`, migration `b8e3d1f7a4c2`). It is called from `profile_service.save_profile`
  (branches, services, FAQs, staff, booking, facts), `company_training.save_overview`,
  `admin/business_type.confirm` (a real type change) and `kb/service._rewrite_training`
  (knowledge published or withdrawn). Changes are bucketed in 2-minute windows, one outbox
  run per window, due 30 s after it closes (the worker defers itself). A run whose inputs
  hash matches the copy in use stops with `inputs_unchanged` and asks no model. Gated on Pip
  consent (it reads callers' questions) and on a copy row existing. Billed like a refresh.
- **Company training** reads the chosen type (`business_context(include_agents=False)`);
  a type change queues its rewrite (`reason="profile_changed"`). No stored training is
  rewritten by this lane, and its prompt version is unchanged.
- **Type suggestion**: reads the overview; skipped with `skipped_too_little_said` when the
  description is the name alone.
- **Web**: client "Your examples" says "Add what your business offers below. Your examples
  follow it." once a copy exists but nothing is shown, instead of a Retry that would read the
  same details. The admin panel reads "Unknown: nothing in its details shows it" for a
  written copy's null, labels the `changed` trigger, and explains a thin profile.

Temperature: `script_assist` already omits temperature for every catalogue model marked
`TEMPERATURE_KEEP_DEFAULT` (D-786), which covers the Gemini 3 legs these jobs run on; no
change needed. Thinking level: left at the vendor default (see §4, UNKNOWN).

## 4. Sources (read 29 Nov 2026)

- Gemini structured output, aistudio.google.com/docs/structured-output (ai.google.dev
  redirects there; no date shown): type unions with `"null"` are supported; `enum` is
  supported; `minLength`/`maxLength` are stripped, not enforced; output is syntactically
  valid but "values still need validation in your application". This is why lengths and
  semantics are checked in code.
- Azure OpenAI structured outputs, learn.microsoft.com/en-us/azure/foundry/openai/how-to/
  structured-outputs (ms.date 2026-08-24): every field required, `additionalProperties:
  false`, optional emulated by a union with `null`, output follows schema key order (so
  evidence, then reason, then verdict is generated in that order), `minItems`/`maxItems` and
  string length keywords unsupported.
- Gemini 3 on Vertex, docs.cloud.google.com/vertex-ai/generative-ai/docs/start/
  get-started-with-gemini-3 (no date shown): temperature strongly recommended at its
  default 1.0, and lower values "may lead to unexpected behavior, such as looping".
  `reasoning_effort` maps to `thinking_level`.
- Gemini thinking, aistudio.google.com/docs/thinking (no date shown): gemini-3.1-flash-lite
  default "On (minimal)"; `max_output_tokens` includes thought tokens. **UNKNOWN**: the
  Vertex page says Gemini 3 defaults to HIGH, which conflicts for Flash-Lite. Which default
  our OpenAI-compatible call gets is not settled, so no thinking level is set here.
- Gemini 3.6 notes, aistudio.google.com/docs/whats-new-gemini-3.6: on those models
  temperature, top_p and top_k "are deprecated and ignored"; determinism comes from explicit
  system-instruction rules.
- Anthropic, platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/
  reduce-hallucinations: allow "I don't know", ground in direct quotes, and verify each
  claim with a supporting quote, retracting it if none is found. This is the shape of
  `ground_capabilities`.
- OpenAI, developers.openai.com/api/docs/guides/evaluation-best-practices: build a
  reference dataset of typical, edge and adversarial cases, prefer code checks for
  regression, and know LLM-as-judge biases (position, verbosity). It also says the Evals
  platform is being shut down 30 Nov 2026. No judge is used in this lane: every property is
  checked by code.

## 5. How accuracy is measured

- `tests/fixtures/business_understanding_golden.json`: 11 hand-written businesses (shop,
  restaurant, name-only "Hospital" store, electrician with callers' questions, caterer with
  paraphrased quotes, free app, clinic type, tutor, saree showroom overview, Telugu owner's
  words, garage with agents' names). It holds 66 verdicts, 17 of them guesses the code must
  turn back.
- `tests/business_understanding_accuracy_test.py` scores the set (`golden: 66/66 verdicts`,
  pinned at all) and also covers:
  - the evidence filter;
  - the operator's record;
  - a guessed health verdict that cannot license medical words;
  - the instruction;
  - change buckets, consent gating, and the fact, overview and type hooks;
  - the settle deferral;
  - "only then" (an unchanged run asks no model);
  - the overview reaching the inputs;
  - the training's view of the type;
  - the name-only type skip.
- Not measured: what the real model answers, because tests never call a model.
  A credentialed run would show how often Gemini quotes correctly; until then the code's
  check is the guarantee, and a miss reads as unknown, never as a guess.
