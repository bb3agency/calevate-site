> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Extraction categories API overview

> Create and manage extraction categories — named sets of dispositions evaluated together in a single LLM pass after each call they run on.

## What are extraction categories?

**Extractions** is the Bolna feature that automatically captures structured data from call transcripts after every call. A **category** is a named set of **dispositions** evaluated together in a single LLM pass — one category means one LLM call per conversation. Each disposition is a single question inside its category.

```
Agent
└── Extractions (feature)
    └── Category  (one LLM pass, owns the model)
        └── Disposition  (a single question)
```

The category owns the `model` used for its pass: every disposition in the category is evaluated by the category's model in one call. A category belongs to the agent it was created for, and that agent runs every disposition the category holds.

## Endpoints

```
GET    /agent/{agent_id}/extraction-categories   List an agent's categories with their dispositions
POST   /agent/{agent_id}/extraction-categories   Create a category and attach it to the agent
PATCH  /extraction-categories/{category_id}      Rename a category, change its model or change when it runs
DELETE /extraction-categories/{category_id}      Delete a category and all of its dispositions
```

Dispositions are created and placed into categories through the [Dispositions API](https://www.bolna.ai/docs/api-reference/dispositions/overview): pass `category_id` (preferred) or a `category` name on create or update — at most one of the two per payload. A `category` name that does not match one of the agent's categories creates a fresh category.

## Category object

```json theme={"system"}
{
  "id": "9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42",
  "name": "Lead Quality",
  "model": "gpt-4.1-mini",
  "agent_id": "123e4567-e89b-12d3-a456-426614174000",
  "created_at": "2026-03-01T10:00:00Z",
  "updated_at": "2026-03-15T14:30:00Z",
  "min_duration_s": null,
  "skip_voicemail": false,
  "parent_disposition_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "match_mode": "not_in",
  "match_values": ["Not_Interested", "Wrong_Number"]
}
```

| Field | Type | Description |
| - | - | - |
| `id` | UUID | Unique identifier |
| `name` | string | Category name, unique among the agent's attached categories |
| `model` | string | LLM used for the category's extraction pass |
| `agent_id` | UUID | The agent this category is attached to |
| `created_at` | string | ISO 8601 timestamp when the category was created |
| `updated_at` | string | ISO 8601 timestamp of the last update |
| `min_duration_s` | integer \| null | Start rule: skip the category on calls shorter than this many seconds. `null` when not set |
| `skip_voicemail` | boolean | Start rule: skip the category on calls that ended on voicemail, caught by Bolna's voicemail detection or the carrier's answering-machine detection. `false` when not set |
| `parent_disposition_id` | UUID \| null | Follow-ups only: the disposition this category runs after. `null` for a starting category |
| `match_mode` | string \| null | Follow-ups only: `in` or `not_in`. `null` for a starting category |
| `match_values` | string\[] \| null | Follow-ups only: the parent answers `match_mode` checks. `null` for a starting category |

All five rule fields are always present on category responses. See [Run rules](#run-rules).

## Supported models

A category's `model` must be one of:

| Provider | Models |
| - | - |
| OpenAI | `gpt-4.1-mini`, `gpt-4.1-nano`, `gpt-4o-mini`, `gpt-5-mini`, `gpt-5-nano`, `gpt-5.4-mini`, `gpt-5.6-luna`, `gpt-6-luna` |
| Azure OpenAI | `azure/gpt-4.1-mini`, `azure/gpt-4.1-nano`, `azure/gpt-4o-mini`, `azure/gpt-5-mini`, `azure/gpt-5.4-mini`, `azure/gpt-5.4-nano`, `azure/gpt-5.6-luna` |
| Google | `gemini-3.5-flash`, `gemini-3.5-flash-lite` |

Any other value is rejected with a `422` error. `GET /dispositions/models` returns the same list. A category created implicitly by a `category` name on a disposition takes that disposition's `model`, falling back to `gpt-4.1-mini`.

### Azure OpenAI models

An `azure/` model runs on Bolna's Azure OpenAI resource, like every other model on this list. To run a category on your own Azure resource instead, [connect your Azure account](https://platform.bolna.ai/auth/azure) and set the category's `managed_by` to `"user"`.

When a category runs on your Azure resource:

* **Deployment names:** your resource needs a deployment named after the model without the `azure/` prefix, for example `gpt-4.1-mini` for `azure/gpt-4.1-mini`. Bolna does not use the deployment name saved on the connection.
* **API version:** extractions use the Azure OpenAI Responses API, which needs API version `2025-03-01-preview` or later. If the version saved on your connection is older, extractions use `2025-04-01-preview`. Your agents' calls keep the saved version.
* **Region:** the Responses API and each model are available only in some Azure regions. Check [Azure OpenAI model availability](https://learn.microsoft.com/en-us/azure/ai-services/openai/concepts/models) for your resource's region.

If a deployment is missing or your key is rejected, the category's extractions come back empty for that call. Your agents' calls are not affected.

## Run rules

Five fields on the category decide when it runs. Send them on create or update; they are returned on every category response. A category is one of two kinds:

* **Starting category** — `parent_disposition_id` is `null`. Runs first, on every call that passes its start rule: `min_duration_s` (integer, `1` to `86400`) skips calls shorter than that many seconds, measured as the duration shown in call history, and `skip_voicemail: true` skips calls that ended on voicemail, caught by Bolna's [voicemail detection](https://www.bolna.ai/docs/agent-setup/call-tab.md#voicemail-detection) or the carrier's answering-machine detection. A call must pass every condition set; with none set the category runs on every call.
* **Follow-up** — `parent_disposition_id`, `match_mode` and `match_values`, always together. Runs after the category that holds the parent disposition, when the parent's `objective` answer is (`in`) or is not (`not_in`) one of `match_values`, where a listed value also covers the sub-options under it. A follow-up never runs when the parent's category was skipped or failed or the parent's answer is `null`, in either mode. A follow-up can't set `min_duration_s` or `skip_voicemail: true`.

For a follow-up:

* The parent must be an objective disposition (`is_objective: true`) in another of the agent's categories.
* Every `match_values` entry must be one of the parent's `objective_options` values, sub-options included, matched exactly. An answer of a sub-option also matches the value above it.
* A category has one parent. A category can be the parent of any number of follow-ups, at any depth, but the chain can't loop.

For a follow-up, POST to `/agent/{agent_id}/extraction-categories`:

```json Create a follow-up theme={"system"}
{
  "name": "Lead Qualification",
  "model": "gpt-4.1-mini",
  "parent_disposition_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "match_mode": "not_in",
  "match_values": ["Not_Interested", "Wrong_Number"]
}
```

On `PATCH`, only the fields you send change, and an explicit `null` clears a rule field. To switch a category from one kind to the other, clear the old fields in the same request:

```json Starting category to follow-up theme={"system"}
{
  "min_duration_s": null,
  "skip_voicemail": false,
  "parent_disposition_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "match_mode": "in",
  "match_values": ["Interested"]
}
```

```json Follow-up to starting category theme={"system"}
{
  "parent_disposition_id": null,
  "match_mode": null,
  "match_values": null,
  "min_duration_s": 30
}
```

Categories at the same step run in parallel, so each step of follow-ups adds one LLM call's wait before the post-call webhook. A skipped category makes no LLM call and is not billed; its dispositions still appear in `extracted_data` with `status: "skipped"` and a `status_reason` (see [Result status](https://www.bolna.ai/docs/prompting/extraction-output.md#result-status)). Rule changes apply to calls that end after the change; past results are not re-extracted. [Test dispositions](https://www.bolna.ai/docs/api-reference/dispositions/test.md) follows follow-ups, but start rules always pass there.

### Refused changes

A change that would break a rule is refused with `400` and a `message` naming the category that carries the rule. The same response comes back from [Update disposition](https://www.bolna.ai/docs/api-reference/dispositions/update.md), [Delete disposition](https://www.bolna.ai/docs/api-reference/dispositions/delete.md) and [Delete category](https://www.bolna.ai/docs/api-reference/extraction-categories/delete.md) when the change would break a follow-up. The message is written to be shown to a user as is.

```json theme={"system"}
{
  "message": "'Lead Qualification' runs after 'Outcome', which must keep its answer options"
}
```

| Cause | `message` |
| - | - |
| A follow-up also sets `min_duration_s` or `skip_voicemail: true` | `'<category>' runs after another question, so it cannot have start conditions` |
| `parent_disposition_id` without `match_mode` or `match_values` | `'<category>' needs match_mode and match_values to run after another question` |
| `match_mode` or `match_values` without `parent_disposition_id` | `'<category>' has match_mode or match_values but no parent_disposition_id` |
| `parent_disposition_id` is not one of the agent's dispositions | `'<category>' runs after a question that is not on this agent` |
| The parent is not objective, or an update sets its `is_objective` to `false` | `'<category>' runs after '<question>', which must keep its answer options` |
| A `match_values` entry is not one of the parent's options, or an update removes it | `'<category>' lists ['<value>'], which '<question>' does not offer as answers` |
| Deleting the parent disposition, or the category that holds it | `Can't delete '<question or category>': '<category>' runs after its answers. Change those rules first.` (with several follow-ups: `'<a>' and '<b>' run after its answers`) |
| The chain would loop, including a parent in the follow-up's own category | `'<category>' would run after itself` |

## Lifecycle rules

* **Move a disposition between categories**: update the disposition with the new `category_id` (see [Update Disposition](https://www.bolna.ai/docs/api-reference/dispositions/update.md)). There is no separate move endpoint.
* **Renaming a category** rewrites the `category` label on all of its dispositions in the same transaction, so extraction results stay grouped consistently.
* **Deleting a category deletes its dispositions.** The category owns them. Historical call execution results are not affected. A delete that would leave a follow-up without its parent is refused (see [Refused changes](#refused-changes)).
* **Empty categories are removed automatically**: when a move or delete removes a category's last disposition, the category itself is deleted.
* **Category names are per agent.** Two agents can each have a category named `Sales`; these are independent categories.
* **An update must change something.** `PATCH` accepts any of `name`, `model`, `managed_by` and the five run-rule fields, but an empty body is rejected with a `422` error.

> [!NOTE]
>
> For a full walkthrough of the Extractions feature, answer types, output format, and best practices, see the [Using Extractions](https://www.bolna.ai/docs/prompting/using-extractions) guide.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.