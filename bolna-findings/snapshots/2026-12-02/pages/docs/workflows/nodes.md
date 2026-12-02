> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Workflow nodes

> Every workflow node type — start, agent, extraction, api, callback, time, retry, WhatsApp and end — with configuration, defaults, bounds and examples.

Every node in a definition is an envelope with the same shape:

```json theme={"system"}
{
  "id": "n_call",              // ^[a-z0-9_]{1,64}$, unique within the workflow
  "type": "agent",             // one of the types below
  "name": "Qualify",           // optional display name
  "config": { ... },           // type-specific, documented below
  "cases": [ ... ],            // ordered routing conditions (most types)
  "on_no_match": "n_end_x"     // optional per-node fallback
}
```

Most nodes route onward through `cases` — ordered conditions where the first match wins (see [Conditions and variables](https://www.bolna.ai/docs/workflows/conditions-and-variables.md)). `time` nodes use a single `to` instead, and `end` nodes have no exit. When no case matches, the execution moves to the node's `on_no_match`, or the definition-wide one if the node doesn't declare its own.

The [Node Types API](https://www.bolna.ai/docs/api-reference/workflows/node-types.md) returns this catalog programmatically — every parameter with defaults and bounds, generated from the same models that publish enforces.

> [!NOTE]
>
> Definition limits: at most 200 nodes, 25 cases per node, 10 effects per case, 250 declared start fields, and 512 KB of definition JSON.

> [!TIP]
>
> Building this from the dashboard instead? See [Using the Workflow Editor](https://www.bolna.ai/docs/workflows/using-the-editor) — `Add node` opens the same catalog visually, grouped the same way as below.

***

## start

The entry point. Exactly one per workflow, referenced by `entry_node_id`, and it must have at least one case. It declares the contact fields the workflow accepts — the schema that single runs and campaign uploads are validated against.

| Config | Type | Default | Notes |
| - | - | - | - |
| `trigger.kind` | string | required | `manual` — contacts enter via the run endpoint or campaigns |
| `fields` | array | `[]` | Up to 250 declared fields |
| `fields[].name` | string | required | `^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$` |
| `fields[].type` | string | `string` | `string`, `number`, `integer`, `boolean`, `timestamp`, `phone`, `email`, `url`, `json`, `timezone` (at most one field; the contact's zone for [time variables](https://www.bolna.ai/docs/workflows/conditions-and-variables.md#time)) |
| `fields[].required` | boolean | `false` | Rows missing a required field fail validation |

Four **system fields** are always accepted without declaring them: `reference_id`, `mobile_number`, `name`, `email`. Declaring one (for example to make `mobile_number` required) refines the built-in rather than duplicating it.

```json theme={"system"}
{
  "id": "n_start",
  "type": "start",
  "config": {
    "trigger": { "kind": "manual" },
    "fields": [
      { "name": "mobile_number", "type": "phone", "required": true },
      { "name": "loan_amount", "type": "number" },
      { "name": "city", "type": "string" }
    ]
  },
  "cases": [
    { "when": { "always": true }, "then": { "to": "n_call" } }
  ]
}
```

Declared fields become `entry.*` variables — `entry.loan_amount` in the example — usable in any downstream condition. Typed fields are coerced at upload, so `"42000"` in a CSV compares numerically.

***

## agent

Places a call with one of your Bolna voice agents and waits for it to finish.

| Config | Type | Default | Notes |
| - | - | - | - |
| `agent_id` | string | required | The agent to dial with |
| `recipient` | operand | `{"var": "entry.mobile_number"}` | Who to call |
| `from_number` | string | `null` | Originating number override |
| `timeout_s` | integer | `3600` | 60–86400. The case branch on `call.status` `"timeout"` fires if the call hasn't concluded in time |
| `variables` | object | `{}` | Values passed to the agent as prompt variables, e.g. `{"customer_name": {"value": {"var": "entry.name"}}}` |
| `version_split` | object | `null` | Splits the node's calls across saved versions of the agent: `{"arms": [{"agent_version_id": "...", "weight": 50}, ...], "sticky": true}`. Leave it out to call the live version. See [A/B test agent versions](https://www.bolna.ai/docs/workflows/ab-testing.md) |

After the call, the node writes `call.*` variables and its cases branch on them:

* `call.status` — `completed`, `busy`, `no_answer`, `failed`, `voicemail`, `cancelled`, `rejected`, `timeout`, or `error`
* `call.duration_s` — call duration when known
* `call.error` — set when `status` is `error`. Common values: `missing_recipient` (the recipient variable is blank), `unknown_agent` (the agent ID doesn't match an agent in your account) and `restricted_agent` (the agent is restricted for disallowed content; update its prompt, or write to [moderation@bolna.ai](mailto:moderation@bolna.ai))
* `call.agent_version_id` and `call.agent_version_name` — the saved version of the agent the call ran on, set whenever a call is placed. Branch on the name: each save into a version gives it a new `id`

```json theme={"system"}
{
  "id": "n_call",
  "type": "agent",
  "name": "Qualify",
  "config": {
    "agent_id": "<agent_id>",
    "timeout_s": 3600,
    "variables": {
      "customer_name": { "value": { "var": "entry.name" } }
    }
  },
  "cases": [
    { "when": { "cmp": "==", "left": { "var": "call.status" }, "right": { "const": "completed" } },
      "then": { "to": "n_extract" } },
    { "when": { "cmp": "in", "left": { "var": "call.status" }, "right": { "const": ["busy", "no_answer"] } },
      "then": { "to": "n_retry" } }
  ]
}
```

Each agent node produces a regular [call execution](https://www.bolna.ai/docs/api-reference/executions/overview) with its own transcript and recording.

***

## extraction

Exposes fields your agent extracted from the call — its [dispositions](https://www.bolna.ai/docs/api-reference/dispositions/overview) — as `extraction.*` variables for branching.

| Config | Type | Default | Notes |
| - | - | - | - |
| `agent_node_id` | string | required | The agent node whose call to read from |
| `selected` | array of strings | required | The extraction field names this node exposes; publish requires a non-empty list |

An extraction node must directly follow its linked agent node. At publish, the field types are filled in server-side from the agent's dispositions — numeric dispositions compare numerically.

```json theme={"system"}
{
  "id": "n_extract",
  "type": "extraction",
  "config": {
    "agent_node_id": "n_call",
    "selected": ["call_score", "engagement_intent"]
  },
  "on_no_match": "n_end_cold",
  "cases": [
    { "when": { "cmp": ">", "left": { "op": "+", "args": [ { "var": "extraction.call_score" }, { "var": "extraction.engagement_intent" } ] },
                "right": { "const": 80 } },
      "then": { "to": "n_end_hot", "effects": [ { "set_value": { "state.lead": { "const": "hot" } } } ] } },
    { "when": { "cmp": ">", "left": { "var": "extraction.call_score" }, "right": { "const": 40 } },
      "then": { "to": "n_end_warm" } }
  ]
}
```

***

## api

Calls an external HTTP endpoint, maps values out of the response, and branches on the result.

| Config | Type | Default | Notes |
| - | - | - | - |
| `method` | string | `POST` | `GET`, `POST`, `PUT`, `PATCH`, `DELETE` |
| `url` | string | required | The host must be literal (no variables in the host) |
| `headers` | object | `{}` | `x-internal*` header names are reserved |
| `body` | any | `null` | JSON body; string values may embed `{placeholder}` references |
| `timeout_s` | integer | `30` | 1–300 |
| `follow_redirects` | boolean | `false` | |
| `response_map` | object | `{}` | Maps names to dotted paths into the response, e.g. `{"score": "data.score"}` |
| `variables` | object | `{}` | Resolves `{placeholder}` references in the URL, headers and body |

After the request, cases branch on `response.*`:

* `response.status` — the HTTP status code as a number. A 4xx/5xx is **not** retried away — it reaches your cases so you decide what happens.
* `response.<name>` — every `response_map` entry.
* `response.error` — `"transport"` on DNS failure, connection refusal or timeout (no `response.status` in that case).

```json theme={"system"}
{
  "id": "n_record",
  "type": "api",
  "name": "Record the promise",
  "config": {
    "method": "POST",
    "url": "https://api.example.com/promises",
    "body": { "customer": "{customer}", "date": "{promised_date}" },
    "variables": {
      "customer": { "value": { "var": "entry.reference_id" } },
      "promised_date": { "value": { "var": "extraction.promised_date" } }
    },
    "response_map": { "promise_id": "id" }
  },
  "cases": [
    { "when": { "cmp": "==", "left": { "var": "response.status" }, "right": { "const": 200 } },
      "then": { "to": "n_end_recorded" } },
    { "when": { "cmp": "==", "left": { "var": "response.error" }, "right": { "const": "transport" } },
      "then": { "to": "n_end_unreachable" } },
    { "when": { "always": true }, "then": { "to": "n_end_failed" } }
  ]
}
```

***

## callback

Pauses the execution until your system sends a `POST` to the node's callback URL, or until the timeout elapses. Each node gets its own URL, shown in the editor's Inspector. The request your system sends, signing and URL rotation are covered in [Callback node](https://www.bolna.ai/docs/workflows/callback.md).

| Config | Type | Default | Notes |
| - | - | - | - |
| `correlation.payload_path` | string | required | Dotted path into the request body that identifies the contact, e.g. `lead.phone`. Numeric segments index arrays, e.g. `leads.0.phone` |
| `correlation.matches` | string | `entry.mobile_number` | The contact field that value must equal: a field declared on the start node, or a system field such as `entry.reference_id` |
| `payload_map` | object | `{}` | Maps names to dotted paths into the request body, e.g. `{"amount": "payment.amount"}`. `status` is reserved |
| `require_signature` | boolean | `false` | Reject requests without a valid `X-Bolna-Signature` header |
| `timeout_s` | integer | `86400` | 60–2592000 (60 seconds to 30 days) |

Phone numbers, meaning `entry.mobile_number` and any field declared `phone`, are normalised to their full international form: spaces, dashes and parentheses are ignored, and a number without a country code is read as an Indian (+91) number. Other declared fields are coerced to their type first, so `00123` matches `123` for a `number` field. Text compares as trimmed, case-sensitive text. A contact with no value in the field skips the wait and takes the `timeout` branch at once, with a `missing_correlation_value` warning. A request that arrives before the execution reaches the node is not buffered.

When the execution resumes, cases branch on `callback.*`:

* `callback.status` — `received`, or `timeout` when `timeout_s` elapsed first. A timeout sets nothing else.
* `callback.<name>` — every `payload_map` entry, scalar values only, with strings truncated at 1024 characters. A path missing from the body is omitted with a warning rather than set.

Durable copies stay at `node.<node_id>.callback.*`, including `status` on a timeout.

The timeout must be routed explicitly. The editor adds a locked **Timed out** condition on `callback.status` `"timeout"` when you place the node. Connect its exit to the node a timed-out contact should go to. Left unconnected, it doesn't count. Publishing fails with `callback_timeout_unrouted` if no case covers the timeout and the node has no `on_no_match` of its own. The definition-wide `on_no_match` does not count.

```json theme={"system"}
{
  "id": "n_wait_payment",
  "type": "callback",
  "name": "Wait for payment",
  "config": {
    "timeout_s": 172800,
    "correlation": { "payload_path": "lead.phone", "matches": "entry.mobile_number" },
    "payload_map": { "payment_id": "payment.id", "amount": "payment.amount" },
    "require_signature": true
  },
  "cases": [
    { "when": { "cmp": "==", "left": { "var": "callback.status" }, "right": { "const": "received" } },
      "then": { "to": "n_end_paid" } },
    { "when": { "cmp": "==", "left": { "var": "callback.status" }, "right": { "const": "timeout" } },
      "then": { "to": "n_reminder_call" } }
  ]
}
```

***

## time

Waits, then moves on. The only node with a single exit — it takes `to` instead of `cases`.

| Config | Type | Default | Notes |
| - | - | - | - |
| `delay` | object | — | `{"days": 0, "hours": 0, "minutes": 30}` — relative wait, up to 365 days |
| `at` | string or operand | — | Absolute timestamp: an ISO datetime with offset, or `{"var": "..."}` reading a `timestamp` field |
| `timezone` | string | `null` | IANA zone, only valid with a variable `at` |

Exactly one of `delay` or `at` must be set.

```json theme={"system"}
{
  "id": "n_wait",
  "type": "time",
  "config": { "delay": { "hours": 24 } },
  "to": "n_followup_call"
}
```

***

## retry

Re-runs an earlier node on a schedule — the only legal way to close a cycle in the graph. Any other loop back upstream is rejected at publish with `unbounded_cycle`.

| Config | Type | Default | Notes |
| - | - | - | - |
| `target_node_id` | string | required | The node to re-run |
| `attempts` | array | required | 1–10 schedule entries, each `{"delay": {...}}` or `{"at": ...}` — one entry per retry |

Each time the execution reaches the retry node it consumes the next attempt: waits out that entry's schedule, then jumps back to the target. Once all attempts are consumed, the node's `cases` are evaluated instead — that's your "gave up" path. The target therefore runs at most `attempts + 1` times.

```json theme={"system"}
{
  "id": "n_retry",
  "type": "retry",
  "config": {
    "target_node_id": "n_call",
    "attempts": [
      { "delay": { "minutes": 2 } },
      { "delay": { "minutes": 2 } },
      { "delay": { "minutes": 2 } }
    ]
  },
  "cases": [
    { "when": { "always": true }, "then": { "to": "n_end_unreachable" } }
  ]
}
```

***

## aisensy\_whatsapp

Sends a WhatsApp template message through your connected AiSensy account.

| Config | Type | Default | Notes |
| - | - | - | - |
| `template_name` | string | required | The approved template's name |
| `language` | string | required | The template's ISO language code, e.g. `en` or `en_US` — never a display name like `English` |
| `recipient` | operand | required | Who to message, e.g. `{"var": "entry.mobile_number"}` — no default |
| `variables` | object | `{}` | Template placeholder values keyed by index — `"1"`, `"2"`, ... contiguous from 1 |
| `campaign_name` | string | `null` | Records which AiSensy campaign the template came from; display-only |

```json theme={"system"}
{
  "id": "n_wa",
  "type": "aisensy_whatsapp",
  "config": {
    "campaign_name": "lead_warmup",
    "template_name": "followup_v2",
    "language": "en",
    "recipient": { "var": "entry.mobile_number" },
    "variables": {
      "1": { "value": "{entry.name}", "required": true }
    }
  },
  "cases": [
    { "when": { "always": true }, "then": { "to": "n_end_messaged" } }
  ]
}
```

> [!NOTE]
>
> This node is fire-and-forget for now: it sends the message but doesn't wait on or surface AiSensy's delivery status, so there's nothing to branch on yet — a single `always: true` case is the only useful one. `whatsapp.status`, `whatsapp.message_id` and `whatsapp.error` aren't populated.

For connecting an AiSensy account and picking a campaign from the dashboard, see [AiSensy WhatsApp integration](https://www.bolna.ai/docs/workflows/aisensy-whatsapp.md).

For connecting an AiSensy account and picking a campaign from the dashboard, see [AiSensy WhatsApp integration](https://www.bolna.ai/docs/workflows/aisensy-whatsapp.md).

***

## end

Terminates the execution.

| Config | Type | Default | Notes |
| - | - | - | - |
| `label` | string | required | Becomes the execution's `termination_reason` and a key in campaign reports |
| `outcome` | string | required | `success`, `failure` or `neutral` — rolls up into campaign and version counters |

```json theme={"system"}
{
  "id": "n_end_reached",
  "type": "end",
  "config": { "label": "reached", "outcome": "success" }
}
```

Design your endings deliberately: every distinct `label` becomes a row in the [campaign report](https://www.bolna.ai/docs/api-reference/workflow-campaigns/report.md), and the outcomes drive the `success_count` / `failure_count` / `neutral_count` rollups everywhere.

***

## Next steps

> [card] [Conditions and variables](https://www.bolna.ai/docs/workflows/conditions-and-variables.md)
>
> The expression language cases are written in

> [card] [Node types API](https://www.bolna.ai/docs/api-reference/workflows/node-types.md)
>
> This catalog, programmatically


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.