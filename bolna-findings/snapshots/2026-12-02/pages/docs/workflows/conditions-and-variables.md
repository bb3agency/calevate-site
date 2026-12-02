> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Workflow conditions and variables

> The expression language behind workflow branching: cases, comparison operators, arithmetic, logical combinators, the variable namespaces they read, the state.* values effects write, and the time variables.

## Cases

Every branching node routes through an ordered list of cases. Each case pairs a condition (`when`) with a destination and optional effects (`then`):

```json theme={"system"}
"cases": [
  {
    "when": { "cmp": "==", "left": { "var": "call.status" }, "right": { "const": "completed" } },
    "then": {
      "to": "n_extract",
      "effects": [ { "set_value": { "state.attempted": { "const": true } } } ]
    }
  }
]
```

Cases are evaluated **in order and the first match wins**. When nothing matches, the execution moves to the node's `on_no_match`, or the definition-wide `on_no_match` if the node doesn't declare one — so an execution always has somewhere to go. Point the definition-wide fallback at a dedicated `end` node (an `unhandled` ending) and it doubles as your safety net.

***

## Operands

Conditions compare **operands**, each one of three forms:

| Form | Example | Meaning |
| - | - | - |
| `var` | `{"var": "extraction.call_score"}` | Reads a variable from the execution context |
| `const` | `{"const": 80}` | A literal — string, number, boolean, null, or (only as the right side of `in`) a list of up to 100 scalars |
| `op` | `{"op": "+", "args": [ ... ]}` | Arithmetic over other operands |

Arithmetic supports `+`, `-`, `*`, `/`. Addition and multiplication take any number of `args`; subtraction and division take exactly two:

```json theme={"system"}
{ "op": "+", "args": [ { "var": "extraction.call_score" }, { "var": "extraction.engagement_intent" } ] }
```

***

## Comparisons

```json theme={"system"}
{ "cmp": "in", "left": { "var": "call.status" }, "right": { "const": ["busy", "no_answer"] } }
```

| Operator | Meaning |
| - | - |
| `==`, `!=` | Equality. String comparison is case-insensitive by default; add `"cs": true` for case-sensitive |
| `>`, `>=`, `<`, `<=` | Numeric ordering — both sides must resolve to numbers |
| `in` | Left value is one of the right-side list's values |
| `contains` | Left string contains the right substring |

***

## Combinators

Combine conditions with `all` (AND), `any` (OR) and `not`, nested up to 32 levels:

```json theme={"system"}
{
  "all": [
    { "cmp": "==", "left": { "var": "response.status" }, "right": { "const": 200 } },
    { "any": [
      { "cmp": ">=", "left": { "var": "entry.loan_amount" }, "right": { "const": 50000 } },
      { "exists": { "var": "entry.priority_flag" } }
    ] }
  ]
}
```

Two more forms round out the language: `{"exists": {"var": "..."}}` is true when the variable is present, and `{"always": true}` matches unconditionally — the standard last case or single-exit route.

***

## Effects

A matching case can write values into `state.*` before the execution moves on. `state.*` is the execution's own memory: it survives every later node, call, retry and wait, and is never reset. Use it for counters, flags, and a value that can come from different nodes depending on the path the contact took, such as the last disposition when several agent nodes can produce it. A single earlier node's outputs don't need it: they stay readable at `node.<id>.*` for the whole execution.

> [!NOTE]
>
> The workflow editor has no field for effects. Write them through the API ([Save a workflow draft](https://www.bolna.ai/docs/api-reference/workflows/save-draft.md)) or the Bolna MCP `save_workflow_draft` tool.

### Writing a value

`set_value` maps each target to the value it receives. One effect can write several targets:

```json theme={"system"}
"then": {
  "to": "n_next_call",
  "effects": [
    {
      "set_value": {
        "state.last_disposition": { "var": "extraction.disposition" },
        "state.dials": {
          "value": { "op": "+", "args": [ { "var": "state.dials" }, { "const": 1 } ] },
          "type": "number"
        }
      }
    }
  ]
}
```

* **Target** — always `state.<name>`, a single segment with no further dots. Any other target fails publish.
* **Value** — either an [operand](#operands) (`var`, `const` or `op`), written as it resolves, or `{"value": <operand>, "type": "<type>"}`, which first coerces the value to one of the ten variable types (`string`, `number`, `integer`, `boolean`, `timestamp`, `phone`, `email`, `url`, `json`, `timezone`). Declare `number` on anything you will count or compare, so a numeric string such as `"3"` is stored as `3`. `integer` also rounds to a whole number, half away from zero, so `45.5` is stored as `46`. `timestamp` stores an ISO-8601 string and also converts an epoch number in seconds or milliseconds, which makes the result usable as a `time` node's `at`.

### How effects run

* Only the matched case's effects run. A node's `on_no_match` fallback carries no effects.
* Effects run in list order, before the execution moves to `to`. A case holds up to 10 effects.
* The assignments inside one `set_value` run in no guaranteed order, so don't read a target in the same `set_value` that writes it. When one write depends on another, put them in two effects.
* When a value can't resolve, for example because it reads a variable that doesn't exist yet, that assignment is skipped, the target keeps its previous value, and the execution's timeline records a `warning`. The case's other assignments still run.
* When a typed value can't be coerced, the uncoerced value is written and a `warning` is recorded.
* An effect never stops the execution.

### Reading state

Read a value with `{"var": "state.<name>"}` anywhere a variable is accepted: case conditions, the agent and api nodes' `config.variables`, a `recipient`, and a `time` or `retry` node's `at`.

A `state.*` variable doesn't exist until a case writes it. Until then every comparison on it is false, even under `not`, and arithmetic over it doesn't resolve, so an increment on a counter that was never set is skipped. Set starting values on a start node case, which runs exactly once, or test for the variable with `exists`.

Each node's outputs in the execution detail include the `state.*` writes its case made, and the execution's final `state` is returned once it finishes.

### Patterns

**Count attempts.** Start the counter on the start node and increment it after every call:

```json theme={"system"}
{ "set_value": { "state.dials": { "value": { "const": 0 }, "type": "number" } } }
```

```json theme={"system"}
{ "cmp": "<", "left": { "var": "state.dials" }, "right": { "const": 10 } }
```

**Carry the previous call into the next one.** When the previous call always comes from the same agent node, read its summary directly from `node.<extraction_node_id>.extraction.call_summary`. When it can come from different agent nodes depending on the path, no single `node.<id>` names it, so copy it into `state.*` on each of those extraction nodes' cases, then pass that as a prompt variable:

```json theme={"system"}
{ "set_value": { "state.last_summary": { "var": "extraction.call_summary" } } }
```

```json theme={"system"}
"variables": {
  "previous_call_summary": { "value": { "var": "state.last_summary" } }
}
```

**Branch on the last outcome later.** A case anywhere downstream, including after a `time` wait, can route on the last outcome, whichever agent node produced it:

```json theme={"system"}
{ "cmp": "in", "left": { "var": "state.last_disposition" }, "right": { "const": ["PTP", "Partial_PTP"] } }
```

***

## Variable namespaces

| Namespace | Written by | Reset | Contents |
| - | - | - | - |
| `entry.*` | contact ingress | never | The contact's fields — system fields plus everything the start node declares. `entry.reference_id` is always present |
| `call.*` | each `agent` node | overwritten per agent node | `call.status`, `call.duration_s`, `call.error`, `call.agent_version_id`, `call.agent_version_name`, plus post-call insights |
| `extraction.*` | `extraction` nodes | cleared on entering any agent node | The selected extracted fields from the latest call |
| `response.*` | each `api` node | cleared on entering any api node | `response.status`, `response.error`, plus every `response_map` name |
| `callback.*` | each `callback` node | cleared on entering any callback node | `callback.status`, plus every `payload_map` name |
| `whatsapp.*` | each `aisensy_whatsapp` node | cleared on entering any WhatsApp node | Reserved (`whatsapp.status`, `whatsapp.message_id`, `whatsapp.error`) — not populated yet, see note |
| `state.*` | `set_value` effects | never | Your own durable values |
| `system.*` | the workflow engine | refreshed at every node | The current time, the agent prompt's time variables — see [Time](#time) |
| `node.<id>.*` | every node | never | Per-node history — read an earlier node's outputs even after the live namespace was overwritten |

> [!NOTE]
>
> `call.*`, `response.*` and `callback.*` hold the **latest** node's values of that kind. When a workflow has two agent nodes and you need the first call's status after the second call ran, read it from `node.<first_node_id>.*` instead.

> [!NOTE]
>
> `aisensy_whatsapp` is fire-and-forget for now — it doesn't wait on or surface AiSensy's delivery status, so `whatsapp.*` isn't actually populated. Don't branch on it; see [Workflow Nodes](https://www.bolna.ai/docs/workflows/nodes.md#aisensy_whatsapp).

***

## Time

`system.*` gives a workflow the same time variables an agent prompt gets (see [System variables](https://www.bolna.ai/docs/prompting/using-context.md#system-variables)), read when each node is evaluated, plus two numbers for arithmetic:

| Variable | Type | Value |
| - | - | - |
| `system.current_hour` | int (0-23) | Hour in the contact's timezone |
| `system.current_minute` | int (0-59) | |
| `system.current_weekday` | string | Lowercase, e.g. `"thursday"` |
| `system.current_day` | int (1-31) | |
| `system.current_month` | int (1-12) | |
| `system.current_year` | int | |
| `system.current_date` | string | e.g. `"Thursday, November 05, 2026"`, for messages, not comparisons |
| `system.current_time` | string | e.g. `"07:00:45 PM"`, for messages, not comparisons |
| `system.timezone` | string | e.g. `"Asia/Kolkata"` |
| `system.current_timestamp` | int | The current time in Unix seconds |
| `system.current_day_start` | int | Midnight today in the contact's timezone, in Unix seconds |

A node that waits, such as an agent node waiting for its call or a `time` node, reads the time it resumed, not the time it started.

### Setting the timezone

Local time is read in each contact's own timezone, like `timezone` in an agent call's `user_data`. Declare one start field with the `timezone` type, under any name, and set a fallback on the definition for contacts that leave it blank:

```json theme={"system"}
{
  "entry_node_id": "n_start",
  "on_no_match": "n_end_unhandled",
  "defaults": { "timezone": "Asia/Kolkata" },
  "nodes": [
    {
      "id": "n_start",
      "type": "start",
      "config": {
        "trigger": { "kind": "manual" },
        "fields": [ { "name": "contact_tz", "type": "timezone" } ]
      },
      "cases": [ ... ]
    }
  ]
}
```

The field takes an exact IANA name such as `Asia/Kolkata` or `America/New_York`; names are case-sensitive. Like any declared field, it arrives as a CSV column, or a top-level key in a JSON upload or single run, under the field's name. A value that isn't an IANA name, such as `IST`, fails that upload row with `invalid_field_type`, and a single run returns `422`. A workflow can declare only one `timezone`-typed field, and a field merely named `timezone` with another type is ordinary data.

A workflow that reads any local-time variable fails publish unless it sets `defaults.timezone` or makes its `timezone`-typed field required, so every contact has a zone. `system.current_timestamp` needs no timezone.

> [!NOTE]
>
> The workflow editor doesn't offer the `timezone` type yet. Declare the field through the API ([Save a workflow draft](https://www.bolna.ai/docs/api-reference/workflows/save-draft.md)) or the Bolna MCP `save_workflow_draft` tool; the editor keeps it when you save.

### Examples

With one hour as 3,600 seconds and one day as 86,400:

**Stop calling after 7 PM.** The same check a graph agent's expression edge makes:

```json theme={"system"}
{ "cmp": ">=", "left": { "var": "system.current_hour" }, "right": { "const": 19 } }
```

**Wait until 10 AM tomorrow.** Add 1 day and 10 hours to midnight, write it as a `timestamp` into `state.*`, then use it as a `time` node's `at`:

```json theme={"system"}
{
  "set_value": {
    "state.resume_at": {
      "value": { "op": "+", "args": [ { "var": "system.current_day_start" }, { "const": 122400 } ] },
      "type": "timestamp"
    }
  }
}
```

```json theme={"system"}
{ "id": "n_wait_morning", "type": "time", "config": { "at": { "var": "state.resume_at" } }, "to": "n_next_day" }
```

Keep `"type": "timestamp"`: without it `state.resume_at` stays a number, which `at` can't wait on, so the node moves on at once. Publish warns about this as `numeric_at`.

**Count days since the journey started.** Save `system.current_day_start` on the start node as `state.day0`, then this is `0` on the first day, `1` on the next, and so on:

```json theme={"system"}
{ "op": "/", "args": [ { "op": "-", "args": [ { "var": "system.current_day_start" }, { "var": "state.day0" } ] }, { "const": 86400 } ] }
```

> [!NOTE]
>
> Offsets from `system.current_day_start` count elapsed seconds, not clock time. On a day the timezone changes for daylight saving, an offset that passes the change lands an hour off. Timezones without daylight saving, such as `Asia/Kolkata`, are unaffected.

***

## Variables in node configs

Node configs (agent prompt variables, API URLs/bodies, WhatsApp templates) don't embed expressions directly. They use `{placeholder}` references resolved by the node's `config.variables` map:

```json theme={"system"}
"config": {
  "url": "https://api.example.com/lookup",
  "body": { "phone": "{phone}" },
  "variables": {
    "phone": { "value": { "var": "entry.mobile_number" }, "required": true }
  }
}
```

Each variable spec takes a `value` operand, an optional `type` (one of `string`, `number`, `integer`, `boolean`, `timestamp`, `phone`, `email`, `url`, `json`, `timezone` — the value is coerced, and one that can't be is sent as is with a `warning` event on the timeline), and `required`. On an agent or API node, a spec typed `timestamp` can also take `timezone`, an IANA name such as `Asia/Kolkata`: the timestamp is then sent in that zone with its offset, for example `2026-11-30T21:28:46+05:30`. Without it, a Unix time is sent in UTC. A `timezone` on any other type fails validation. A missing required variable stops the execution with `termination_reason` `required_variable_missing`; a missing optional one resolves empty and the execution continues with a `warning` event on its timeline.

***

## Next steps

> [card] [Nodes](https://www.bolna.ai/docs/workflows/nodes.md)
>
> What each node writes and branches on

> [card] [Quickstart](https://www.bolna.ai/docs/workflows/quickstart.md)
>
> See conditions in a complete working definition


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.