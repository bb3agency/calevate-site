> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Migrating to extractions

> Rebuild custom_extractions, agent_extraction, and flat extracted_data keys as Extractions. The legacy post-call extraction features have been removed.

> [!WARNING]
>
> **Legacy post-call extraction has been removed.** `custom_extractions` and `agent_extraction` return `null` on new calls, and flat keys no longer appear in `extracted_data`. All results live in `extracted_data`, nested `category → extraction name → result object`, and each value is an object rather than a scalar. Any webhook, API, or CSV consumer still reading the old shape reads nothing.

Completed calls keep the results and shape they were stored with. This guide covers what changed and how to rebuild each legacy feature as an extraction.

## Am I affected?

Check a webhook payload or `GET /executions/{execution_id}` response from before the change:

| Field that carried a value | Legacy feature | What to do |
| - | - | - |
| `extracted_data` with flat keys | Extraction | Rebuild as extractions |
| `custom_extractions` | Custom Analytics | Rebuild, one per item |
| `agent_extraction` | Agent Extraction | Discontinued |
| `summary` | Call Summary | No change required |

> [!NOTE]
>
> **Already migrated?** Nested keys mean you are on Extractions and no action is needed. The legacy toggles are gone from the agent Extractions tab, which now configures webhooks and Extractions only.

## Migration by feature

Four features, four different paths. Open the one whose field your integration reads.

> [card] [Extraction](https://www.bolna.ai/docs/migrating-to-extractions/extraction.md)
>
> `extracted_data` · flat keys → **Rebuild as extractions.** One extraction per field in your prose box. Keys stay stable if you reuse your current names.

> [card] [Custom analytics](https://www.bolna.ai/docs/migrating-to-extractions/custom-analytics.md)
>
> `custom_extractions` → **Rebuild, one per item.** Types map onto answer types. Numbers become strings, and min/max clamping has no equivalent — use `validation.is_valid` instead.

> [card] [Agent extraction](https://www.bolna.ai/docs/migrating-to-extractions/agent-extraction.md)
>
> `agent_extraction` → **Discontinued.** No replacement template and no migration on your behalf. Identify the fields from a payload and author your own.

> [card] [Call summary](https://www.bolna.ai/docs/migrating-to-extractions/call-summary.md)
>
> `summary` → **No change required.** Stays a flat top-level key, now sourced from the Call Summary extraction. Keep reading it as you do today.

## What the payload looks like

Category is a grouping label you choose. Name is the key you choose.

```json Before theme={"system"}
{
  "summary": "The agent confirmed…",
  "extracted_data": {
    "call_reason": "Billing dispute",
    "preferred_day": "Thursday"
  },
  "custom_extractions": {
    "loan_amount": 250000.0,
    "eligibility_key": "Eligible"
  },
  "agent_extraction": {
    "asst_0DxYqjpXy2EObi8c": {
      "Final Rating": "Strong Fit"
    }
  }
}
```

```json Now theme={"system"}
{
  "summary": "The agent confirmed…",
  "custom_extractions": null,
  "agent_extraction": null,
  "extracted_data": {
    "Call Details": {
      "Call Reason": {
        "subjective": null,
        "objective": "Billing_Dispute",
        "confidence": 0.88,
        "confidence_label": "High",
        "reasoning_subjective": null,
        "reasoning_objective": "Charged twice…",
        "validation": null
      }
    }
  }
}
```

### Result object fields

| Field | Type | Description |
| - | - | - |
| `subjective` | `string \| null` | Free-text answer. `null` if free text is disabled. |
| `objective` | `string \| null` | Selected pre-defined value, exactly as configured. `null` if pre-defined answers are disabled. |
| `confidence` | `float` | 0.0–1.0, 3 decimal places. |
| `confidence_label` | `string` | `"High"` ≥ 0.8, `"Medium"` ≥ 0.5, `"Low"` below that. |
| `reasoning_subjective` | `string \| null` | Why the LLM gave that free-text answer. |
| `reasoning_objective` | `string \| null` | Why the LLM selected that option. |
| `validation` | `object \| null` | `null` for plain text. Otherwise `{"is_valid": bool, "expected_type": "…"}`, plus `"pattern"` for regex. |

**Which field to read:**

| Configuration | Read |
| - | - |
| Pre-defined only | `objective` |
| Free text only | `subjective` |
| Both | `objective`, fall back to `subjective` |

## Breaking changes

* **Values are two levels deeper.** `extracted_data.call_reason` becomes `extracted_data["Call Details"]["Call Reason"]`.
* **Values are objects, not scalars.** Select `objective` or `subjective` from the result.
* **`subjective` and `objective` are always JSON strings.** A numeric extraction returns `"250000"`, not `250000`. Custom Analytics returned a real number, so parse it yourself. Min/max clamping has no equivalent; use `validation.is_valid` to confirm the value parses.
* **`custom_extractions` and `agent_extraction` return `null`.** The keys stay in the payload, so a consumer reading them finds them present and empty rather than missing.
* **`summary` stays a flat top-level key.** Webhook payloads keep `summary` as a string at the top level, populated by the Call Summary extraction instead of the legacy summarization task. If you read top-level `summary`, no change is required.
* **`objective` cannot drift.** Pre-defined answers are constrained by the request, so the value matches your configured option character for character. Switch fuzzy matching to exact comparison.
* **New capabilities: per-answer confidence, LLM reasoning, and format validation.** Route `confidence_label: "Low"` to human review.

### Expected formats

| Expected format | Validation |
| - | - |
| `text` (default) | `null` |
| `numeric`, `boolean`, `email`, `timestamp` | `{"is_valid": true\|false, "expected_type": "<format>"}` |
| `regex` | `{"is_valid": …, "expected_type": "regex", "pattern": "<pattern>"}` |

A failed check never loses the value. `is_valid: false` is set and `subjective` holds the LLM's response unchanged.

## Calls with no user speech

When a call contains no user turns (voicemail, an immediate hangup, dead air), the LLM has nothing to work from and could only invent an answer. Extractions don't run on these calls. Every extraction on the agent keeps its key and returns empty values instead, with `status: "skipped"` and `status_reason: "no_user_turn"` (see [Result status](https://www.bolna.ai/docs/prompting/extraction-output.md#result-status)).

```json No user turns detected theme={"system"}
"extracted_data": {
  "Sales": {
    "Interest Level": {
      "subjective": null,
      "objective": null,
      "confidence": 0.0,
      "confidence_label": "Low",
      "reasoning_subjective": null,
      "reasoning_objective": null,
      "validation": null,
      "status": "skipped",
      "status_reason": "no_user_turn"
    }
  }
}
```

> [!WARNING]
>
> * The top-level `summary` key returns `Summary not generated as there was no user turn`. Anything writing `summary` into a CRM note, ticket field, or report writes that sentence. Check for it before persisting.
> * `objective` is `null`, which matches none of your configured options, so exact-match comparisons hit no branch.

Route these calls to your no-contact path rather than treating them as answered.

## CSV exports

One column per result field instead of one per extraction, following `extracted_data_<Category>_<Name>_<field>`.

| Legacy | Now |
| - | - |
| `extracted_data_call_reason` | `extracted_data_Call Details_Call Reason_objective`, `…_subjective`, `…_confidence`, `…_confidence_label`, `…_reasoning_objective`, `…_reasoning_subjective`, `…_validation`, `…_status`, `…_status_reason` |
| `summary` | `summary`, unchanged |

Update any loader or formula referencing columns by name.

## Configuring through the API

> [!NOTE]
>
> Extractions are managed under `/dispositions`. "Disposition" is the API's name for a single extraction. The `/extractions` path is an internal template registry, not this endpoint.

| Method | Endpoint | Description |
| - | - | - |
| `GET` | `/dispositions/?agent_id={agent_id}` | List an agent's extractions plus platform ones |
| `GET` | `/dispositions/models` | Allowed models |
| `GET` | `/dispositions/library` | Reusable library items |
| `POST` | `/dispositions/` | Create one and attach it to an agent |
| `POST` | `/dispositions/bulk` | Create several at once |
| `POST` | `/dispositions/copy` | Copy one onto another agent |
| `PUT` | `/dispositions/{id}` | Update |
| `DELETE` | `/dispositions/{id}` | Remove |
| `POST` | `/v2/agent/{agent_id}/dispositions/test` | Dry-run every extraction on a transcript |

### Creating one

```json POST /dispositions/ theme={"system"}
{
  "agent_id": "3f9a1c22-7b40-4e51-9c8d-6a2f0b13d7e4",
  "name": "Call Reason",
  "category": "Call Details",
  "question": "Why did the customer call? Choose the closest reason and ignore small talk.",
  "is_objective": true,
  "objective_options": [
    { "value": "Billing_Dispute", "condition": "The customer questions or disputes a charge." },
    { "value": "Appointment",     "condition": "The customer books, moves or cancels an appointment." },
    { "value": "NA",              "condition": "The reason for the call never became clear." }
  ],
  "is_subjective": false,
  "subjective_type": "text"
}
```

* `name` is the result key. `category` is the key above it.
* `question` is the LLM prompt. State what to look at, what to ignore, and what each option means.
* Always include a fallback option such as `NA` so the model is never forced to pick a real answer for a question the call never reached.
* Set `is_subjective: true` for free text, `is_objective: true` for pre-defined, or both.
* `subjective_type` accepts `text`, `numeric`, `boolean`, `email`, `timestamp`, `regex`. `regex` also requires `subjective_type_config: {"pattern": "…"}`.
* Extractions in one category are answered in a single LLM call, so grouping related fields keeps their answers consistent with each other.

### Verifying a migration

```json POST /v2/agent/{agent_id}/dispositions/test theme={"system"}
{ "transcript": "assistant: …\nuser: …", "call_date": "2026-08-31T10:00:00" }
```

Returns `{"extracted_data": {…}}` in exactly the shape a live call produces. Paste a real past transcript and diff against what your old configuration returned for that call. No call is spent.

## Reading historical calls

`extracted_data` was a shared field, so calls placed while both a legacy extraction task and Extractions were enabled hold both shapes at once — flat legacy keys alongside nested categories:

```json A call from the transition period theme={"system"}
{
  "extracted_data": {
    "call_reason": "Billing dispute",
    "Call Details": {
      "Call Reason": { "objective": "Billing_Dispute", … }
    }
  }
}
```

Check which shape you have rather than assuming. A nested category is an object whose own values are objects containing `subjective` and `objective`. Code that branches on the nested shape reads both new calls and historical ones correctly.

## FAQ

> [accordion] Is historical data converted?
>
> No. Completed calls keep the results and shape they were stored with, readable indefinitely. Only calls placed after you migrate use the new shape. Code that reads historical calls must keep handling the old shape permanently, not just until the cutoff.

> [accordion] Can I still run the legacy features?
>
> No. They are removed, and an agent still carrying a legacy configuration simply produces no results from it. Rebuild the fields you need as extractions.

> [accordion] Will results be worded differently?
>
> Free-text answers may be phrased differently for an identical call, because the prompt structure differs. Pre-defined answers are stable, since they can only be one of your configured values. Diff side by side before disabling anything.

> [accordion] Can I keep my field names?
>
> Yes. Set each extraction's name to your current key. The name is unchanged; the path is one level deeper.

> [accordion] Will you migrate my configuration for me?
>
> No. Recreating extractions is self-serve, through the dashboard or the `/dispositions` API. This includes Agent Extraction, which is discontinued rather than replaced.

> [accordion] What happens if I never migrated?
>
> Agents keep taking calls. Only structured results stop: legacy fields return `null`, and no extractions run unless configured. Transcripts, recordings and call summaries are unaffected.

> [accordion] My payload does not match these pages.
>
> Email [support@bolna.ai](mailto:support@bolna.ai) with the `execution_id` of the call, the field you were reading, and the value you expected. The `execution_id` is the id in the webhook payload and in `GET /executions` responses. One id is much quicker for us to work with than a description of the problem — we can pull that exact execution and see which extraction path produced the value.

Email [support@bolna.ai](mailto:support@bolna.ai) with an `execution_id` for a payload that does not match this guide.

## Next steps

> [card] [Using extractions](https://www.bolna.ai/docs/prompting/using-extractions)
>
> Configure extractions in the dashboard

> [card] [Dispositions API](https://www.bolna.ai/docs/api-reference/dispositions/overview)
>
> Manage extractions programmatically

> [card] [Webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Receive extraction data in real-time


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.