# What the API's refusals say to a client: map and fixes (2 Dec 2026)

Scope: the text a client reads that comes from the API: the problem+json `title`, `detail`
and `remediation` of every refusal, the field messages of a validation refusal, and what the
web adds when it shows one (toast and `ProblemNotice`). Not in scope: Pip's replies, the
screens' own copy, notifications and after-call text, which other lanes own.

Decision: D-1095.

## How a refusal reaches a screen

1. A raise site writes `ProblemError(kind, code, title, detail, remediation)` or one of its
   constructors (`business_rule(code, detail)`, `conflict(code, detail)`, `not_found(what)`).
2. `core/errors.problem_response` renders it. Pydantic failures go through
   `humanise_validation_errors`, which already turned library text into sentences
   ("Password needs to be at least 12 characters").
3. The web's `ApiProblem` (`apps/web/src/lib/api/client.ts`) carries `detail` as the message,
   plus `title`, `remediation`, `fields` and `trace_id`. A body that is not JSON gets a plain
   line from `transportProblem` by status. `ProblemNotice` prints the sentence, the next step,
   field messages by their `label`, and "Error code <trace id>" only for
   `dependency`/`transient`/`internal`.
4. `problemToast` (`components/arc/feedback.tsx`, behind 371 call sites) built the toast.

The server already writes the words, so the one shared mapping is the server's: the kind's
default next step (`_DEFAULT_REMEDIATION`), and now the kind's plain replacement
(`core/client_copy._PLAIN`). The web never maps codes to sentences on its own, except
`SHORT_DESCRIPTIONS` for one measured refusal.

## What was wrong

| Where | Text a client could read | Problem | Fix |
|---|---|---|---|
| `problemToast`, every failure toast | `agent_name_taken · ref 9c83…` under the sentence | The machine code printed to a person; the reference shown even for refusals they can fix | Toast shows "Error code <trace id>" only for `dependency`/`transient`/`internal`, like `ProblemNotice`; the code is never printed |
| `engine/thinnest_customers.py`, `thinnest_numbers.py`, `thinnest_webhooks.py`, `thinnest_actions.py`, `thinnest_customer_data.py` (`engine_bad_response`) | title "Voice engine returned an unusable response", remediation "ThinnestAI /customers returned a customer without an id." | Vendor name and endpoint path as the client's next step (D-679) | One helper, `vendor_http.unreadable_answer(what)`: logs the shape, returns "Our phone service sent something we could not use / We could not finish this just now." with the dependency next step |
| `engine/thinnest.py` `_bad_response` (13 sites) | detail "a created agent without its id" | A diagnostic fragment as the sentence | Same helper |
| `engine/vendor_http.py` (4 sites) | "Voice engine returned an unreadable response" | Internal term; four wordings for one fact | `unreadable_problem()` |
| `vendor_http.EngineRejectedError`, `EngineRateLimitedError`, `dial_lines.engine_backoff_refusal`, `engine/fake.py` | "Voice engine rejected the request", "Voice engine is rate limiting us" | "the request"; internal term | "Our phone service could not do that", "Our phone lines are busy / Too many calls are starting at once just now." |
| `agents/studio_voices.py`, `agents/own_model.py` on a client's Studio publish | "No Cartesia key is installed / Install the Cartesia API key in the ops console" | Vendor and console names reach a client from a path shared with an admin button | Run-time net (below) replaces it on a client path; the admin keeps the exact text |
| `campaigns/engine_numbers.py` | title "phone_number not found" | Machine key as a noun | `not_found("Number")` |
| `actions/routes.py` Sheets picker | title "Connect Google Sheets first. not found" | A sentence passed as `not_found`'s noun | Its own problem: "Google Sheets is not connected / Connect Google Sheets first, then try again." |
| 33 not-found refusals on client routes | "Organization not found", "Tenant not found" | Not the client's word | "Business not found" (admin `ops/routes.py`: "Client not found") |
| `compliance/dnc.py` | "DNC entry not found" | Acronym | "Do-not-call entry not found" |
| `compliance/kyc_routes.py` | "verification run / endpoint not found" | Internal nouns | "Verification not found" |
| `core/errors.InvalidStatusTransitionError` | "A campaign cannot go from in_progress to running." | Stored status spelling | Statuses said in words ("in progress") |
| Validation `literal_error` | "Status has to be one of: new or in_progress." | Stored choice spelling | Choices said in words |
| `core/errors` 405 | "Use the method this address accepts — /docs lists them." | Points at docs that are off in production | "This address does not take that method. If a link inside Calevate brought you here, contact us." |
| `compliance/rights_desk.py` | "That request is more than a year old.", "Use one of: identity_not_confirmed, …" | Ambiguous "request"; machine outcome names | "rights request"; outcomes said in words |
| `reliability/service.py` | "This Idempotency-Key was already used for a different request body." | Header name and "request body" to a person | "This was already sent once with different details. / Reload the page, then try again." |
| `campaigns/engine_number_purchase.py` | "This request key was used for a different number." | Internal key | "This purchase was already started for a different number." |
| `agents/publishing.py` (2) | "The staged script changed while this request was in flight." | "this request" | "The script changed while you were applying it." |
| `compliance/dnc.py` | "That request cannot be undone here." | Ambiguous "request" | "…and that cannot be undone here." |
| `crm/service.py` export | "export one agent at a time with ?agent_id=" | A query parameter as advice | "Filter by status, search, or pick one agent on the Leads screen, then export again." |
| `agents/llm_models.py` | "or send null to fall back to the account default" | Type name | "or clear it to use the account default" |
| `compliance/consent.py` | "Send the call_id of the conversation…" | Machine name | "Name the call the customer agreed on." |
| `ingest/service.py` | "The request did not contain a phone number we could dial." | "the request" (read in the delivery log) | "This lead did not include a phone number we could dial." |
| `flags/service.py` | "…while this request was being prepared" | "this request" | "…while you were changing it" |
| `billing/payments.py` | "not an integer number of paise" | Type name | "not a whole number of paise" |

## Guards

- `tests/plain_language_guard_test.py` now reads the constructors' positional sentences
  (`POSITIONAL_TEXT`: `business_rule`/`conflict` detail, `forbidden`/`unauthorized` detail,
  `not_found` noun). There were 981 of them it could not see; 14 broke a rule. Test modules
  are skipped (they raise bad sentences on purpose). Budgets tightened: `payments.py` 1,
  `ingest/service.py` 1; `crm/routes.py`, `crm/service.py`, `flags/service.py`,
  `llm_models.py`, `consent.py`, `engine/fake.py`, `engine/vendor_http.py` removed.
- `tests/client_problem_text_test.py`:
  - no rendered literal names a name in `calevate_shared/backstage_words.json` outside the
    operator files it lists, each with a count that may only fall;
  - every `not_found` noun is a short noun, never a key or a sentence;
  - the run-time net, through a real app: a client path gets plain words and keeps its
    `code`; an admin path keeps the diagnostic; statuses and choices are said in words.
- **The run-time net** (`core/client_copy.for_client`, called by `problem_response`): on a
  client path (not `/v1/admin/`, `/v1/ops/`, `/v1/auth/admin/`, `/hooks`, `/v1/worker/`), a
  `title`/`detail`/`remediation` carrying a backstage name, an ID or a `snake_case` name is
  replaced by its kind's plain line, a leaking field message by "Check this and try again.",
  and `client_problem_text_replaced` is logged with the code so the raise site is fixed.
  File names (`price_list.pdf`), email addresses and backticked names are not touched.

## Left as it is, and why

- `actions/service.py` says "parameter": the client's own Actions screen calls them
  "Parameter" (`agents/actions/ParamEditor.tsx`), so the API matches the screen. Changing
  the word belongs to the screens lane.
- Google, WhatsApp, Meta and Razorpay are named in refusals about them: a business connects
  them to its own account and needs the name to act.
- Admin-realm and machine-path wording (operator files in the budget list, the voice-runtime
  webhooks, the Razorpay hook) is for an operator or a program.
- Pip's error event (`copilot/routes.py` SSE) renders `as_problem()` directly, not through
  `problem_response`; it belongs to the Pip lane.
