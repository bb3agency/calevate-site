> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Use dynamic variables to personalize voice AI calls

> Pass dynamic data into Bolna Voice AI prompts using variables. Personalize calls with customer names and order details via the API or CSV uploads.

Variables let you inject dynamic data into your agent's prompts at call time. Personalize greetings, reference customer details, and pass metadata without changing the prompt itself.

***

## Variable types

> [card] System variables
>
> Predefined by Bolna. Automatically available in every call without any setup.

> [card] User variables
>
> Defined by you in the prompt with `{{variable_name}}`. Values are passed via the API or from CSV rows during batch calling.

***

## System variables

These are injected automatically into every conversation. No setup required.

| Variable | Description |
| - | - |
| `agent_id` | Unique ID of the agent |
| `execution_id` | Unique ID of the conversation or call |
| `call_sid` | Unique ID of the phone call (Twilio, Plivo, etc.) |
| `from_number` | Phone number that **initiated** the call |
| `to_number` | Phone number that **received** the call |
| `current_date` | Current date in the caller's timezone |
| `current_time` | Current time in the caller's timezone |
| `timezone` | Timezone name per [tz database](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) |

> [!NOTE]
>
> **Inbound calls:** `from_number` = caller, `to_number` = your agent
> **Outbound calls:** `from_number` = your agent, `to_number` = recipient

> [!NOTE]
>
> Current date and time are automatically appended to the system prompt. You can also reference them as variables directly in your prompt for more control over placement.

***

## User variables

Define your own variables by wrapping a name in `{{}}` in your prompt. Type `{` in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md) prompt editor to open the variable dropdown, which shows both existing user variables and system variables.

![Canvas with curly brace dropdown open showing User Variables section with referrer\_name, referee\_name, city, user\_number and System Variables section with agent\_id, call\_sid](https://mintcdn.com/bolna-54a2d4fe/OWBQUaHOqqwPitsb/images/tips/variable-dropdown.png?fit=max\&auto=format\&n=OWBQUaHOqqwPitsb\&q=85\&s=096c13adae8b1705d25b984eba6cc418)

Variable dropdown showing User Variables (referrer\_name, city, user\_number) and System Variables (agent\_id, call\_sid)

With `{`, you can:

* **Select** an existing user or system variable
* **Define a new variable** by typing a name that does not exist yet (e.g., `{{appointment_date}}`)

You can also type `@` in the prompt editor to insert existing variables, [prompt modules](https://www.bolna.ai/docs/prompting/introduction#prompt-modules), or [custom functions](https://www.bolna.ai/docs/tool-calling/custom-function-calls). Unlike `{`, `@` cannot create new variables.

Any variable you define **automatically appears** as a test input field in the [Variables panel](https://www.bolna.ai/docs/agent-setup/agent-tab.md#variables-panel). Click **Variables** at the top right of the Canvas to open it.

![Variables panel with the Asia/Kolkata timezone selector, Hindi and English tabs, fields for candidate\_name, role and city, a screening JSON editor, a name field, and Import and Export in the footer](https://mintcdn.com/bolna-54a2d4fe/wRPUSRR7s2gkvTws/images/getting-started/agent-setup/agent-variables-panel.png?fit=max\&auto=format\&n=wRPUSRR7s2gkvTws\&q=85\&s=4b013a34c5b3a4d82c3100efe5e2af0f)

Variables panel with the timezone selector and fields auto-detected from the prompt and welcome message

### Brace styles

`{variable_name}` is the canonical form. `{{variable_name}}` is also accepted, so a prompt carried over from a Jinja or Handlebars template works as written. The editor keeps whichever form you typed rather than rewriting it. Padding inside the braces — `{ variable_name }` — is tolerated as well.

### Reading into a JSON value

A variable can hold a whole JSON object or array, and the prompt can read into it with a path:

```
Their score is {prior.score}, and their first loan is for {prior[loans][0][amount]}.
```

Dot and bracket notation are interchangeable: `prior.loans.0.amount` and `prior[loans][0][amount]` address the same value. Quote a key that contains spaces, e.g. `{order["line items"].total}`.

Only the **root** is a variable you fill in. `{prior.score}` and `{prior.loans.0.amount}` are two views of the same value, so they collapse onto a single `prior` entry — pass the whole object under that one key:

```json theme={"system"}
"user_data": {
  "prior": { "score": 720, "loans": [{ "amount": 15000 }] }
}
```

A path that lands on an object or array is substituted as JSON; anything else is substituted as its plain value.

> [!NOTE]
>
> In the dashboard, a variable read into with a path gets a JSON editor in the [Variables panel](https://www.bolna.ai/docs/agent-setup/agent-tab.md#json-variables) instead of a one-line field.

***

## Passing variables via API

When making a single call, pass variable values in the `user_data` object. Every key in `user_data` maps to a `{{variable_name}}` in your prompt.

**1. Define Variables in Your Prompt**

```
Hi {{customer_name}}, this is Sam from {{company_name}}.

I see you contacted us on {{last_contacted_on}} about your order for {{product_name}}.
Your call reference is {call_sid}.
```

**2. Pass Values in the API Call**

```bash theme={"system"}
curl --request POST \
  --url https://api.bolna.ai/call \
  --header 'Authorization: Bearer <token>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+10123456789",
  "from_phone_number": "+1987654007",
  "user_data": {
    "customer_name": "Caroline",
    "company_name": "Acme Corp",
    "last_contacted_on": "4th August",
    "product_name": "Pearl shampoo bar"
  }
}'
```

**3. Result After Substitution**

```
Hi Caroline, this is Sam from Acme Corp.

I see you contacted us on 4th August about your order for Pearl shampoo bar.
Your call reference is PDFHNEWFHVUWEHC.
```

> [!NOTE]
>
> `call_sid` is a system variable and gets filled automatically.

### Nested JSON variables

Variable values aren't limited to flat strings — a `user_data` value can be a whole JSON object or array, and double-brace `{{ }}` tokens reach inside it with dotted paths.

| Syntax | What it renders |
| - | - |
| `{{customer}}` | The entire `customer` object, serialized as JSON |
| `{{customer.name}}` | One nested field |
| `{{orders.0.id}}` | Array elements by index (`{{orders[0][id]}}` also works) |
| `{customer_name}` | Flat substitution, unchanged from before |

**1. Pass a JSON object in user\_data**

```json theme={"system"}
{
  "user_data": {
    "customer": {
      "name": "Caroline",
      "tier": "gold"
    },
    "score_trend": {
      "q1": 712,
      "q2": 748,
      "history": [700, 712, 748]
    }
  }
}
```

**2. Reference nested fields in your prompt**

```
Hi {{customer.name}}, you're on our {{customer.tier}} plan.
Your latest score is {{score_trend.q2}}, up from {{score_trend.history.0}}.
Full trend data: {{score_trend}}
```

**3. Result after substitution**

```
Hi Caroline, you're on our gold plan.
Your latest score is 748, up from 700.
Full trend data: {"q1": 712, "q2": 748, "history": [700, 712, 748]}
```

**Path rules:**

* **The first path segment must be a top-level key of `user_data`.** If you send `"score_trend": {...}`, then `{{score_trend.q1}}` resolves — but `{{response_data.data.score_trend.q1}}` does not, because there is no top-level `response_data` key. The path must mirror your JSON exactly, starting at the root.
* **Stringified JSON is parsed automatically** — if your system sends `"score_trend": "{\"q1\": 712}"` (a JSON *string* instead of an object), paths still walk into it: `{{score_trend.q1}}` renders `712`.
* **`{{path}}` renders objects and arrays as valid JSON**; single-brace `{path}` keeps plain-string rendering for backward compatibility.
* **JSON literals in your prompt are safe.** Braces that don't look like a variable path (for example a JSON example you pasted into the prompt) are left untouched.

> [!WARNING]
>
> An unresolved `{{path}}` renders as `{path}` in the prompt (visible in transcripts as a literal brace token — a useful signal the data didn't match), while an unresolved `{path}` renders as empty. If the agent speaks a literal `{something}`, check that the first path segment matches a top-level `user_data` key and that the nesting mirrors your JSON.

Nested variables work everywhere flat variables do: the agent prompt and welcome message, `user_data` on [`/call`](https://www.bolna.ai/docs/api-reference/calls/make), `userData` in the [Web Call SDK](https://www.bolna.ai/docs/developer-resources/sdks/web-call#passing-user-data), and the JSON returned by [incoming caller identification](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md).

### Setting the timezone

Pass `timezone` in `user_data` to ensure accurate date and time values:

```bash theme={"system"}
curl --request POST \
  --url https://api.bolna.ai/call \
  --header 'Authorization: Bearer <token>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+10123456789",
  "user_data": {
    "timezone": "America/New_York"
  }
}'
```

***

## Passing variables via CSV (batch calling)

When using [batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md), upload a CSV file where each row is a call. The `contact_number` column is required. All other columns are treated as user variables and passed to the agent automatically.

```csv theme={"system"}
contact_number,customer_name,company_name,product_name,last_contacted_on
+11231237890,Bruce Wayne,Wayne Enterprises,Batsuit,3rd March
+91012345678,Bruce Lee,Dragon Corp,Training Kit,15th June
+44999999007,James Bond,MI6,Gadget Pack,1st January
```

Each column name maps directly to a `{{variable_name}}` in your prompt. For the first row, `{{customer_name}}` becomes "Bruce Wayne", `{{product_name}}` becomes "Batsuit", and so on.

> [!TIP]
>
> CSV columns are passed as-is without validation. Make sure column names match the variable names in your prompt exactly.

***

## Next steps

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Configure prompts and test variables in the editor

> [card] [Prompting guide](https://www.bolna.ai/docs/prompting/introduction)
>
> Variable syntax, prompt modules, and best practices

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Upload CSVs to make calls at scale with variables

> [card] [API reference](https://www.bolna.ai/docs/api-reference/calls/make.md)
>
> Full API docs for the Make Call endpoint


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.