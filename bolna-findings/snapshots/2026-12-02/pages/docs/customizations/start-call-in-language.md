> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Start a call in a chosen language

> Start a multilingual agent's call in any configured language with agent_data.language on the API, or an agent_language variable in batches and workflows.

A [multilingual agent](https://www.bolna.ai/docs/customizations/multilingual-languages-support) normally opens every call in its default language (`active_language`). When you already know the customer's likely language, from your CRM, the campaign, or the region, you can start that call in any other language the agent has configured instead. The agent keeps its full [language switching](https://www.bolna.ai/docs/customizations/language-switching-behavior.md) behavior for the rest of the call.

Starting in a language switches the starting transcriber, voice, and per-language prompt together, and the call opens with that language's own [welcome message](#welcome-message-per-language) when one is set. Calls that don't ask for a language behave exactly as before.

***

## Two ways to set it

| Method | Where it works | Example |
| - | - | - |
| **`agent_data.language`** | [`POST /call`](https://www.bolna.ai/docs/api-reference/calls/make) and the web-call [session mint](https://www.bolna.ai/docs/developer-resources/sdks/web-call#start-in-a-chosen-language) | `"agent_data": { "language": "hi" }` |
| **`agent_language` variable** | Anywhere call variables are set: `user_data` on `/call`, a [batch](https://www.bolna.ai/docs/outbound/batch-calling.md) CSV column, [inbound caller data](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md) (CSV, Google Sheet, or API), and workflow variables | `"user_data": { "agent_language": "hi" }` |

The value must be one of the language keys in the agent's `multilingual_config.languages` (the languages you added in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md#managing-languages)). It is matched case-insensitively, so `HI` and `hi` both start the call in Hindi.

### Precedence

`agent_data.language` wins over the `agent_language` variable, which wins over the agent's default language. On `/call` and the web-call mint, setting both to **different** languages is rejected with a `400`; set only one.

### Single-language agents

`agent_language` only picks a language on a multilingual agent. On any other agent it stays an ordinary prompt variable, so existing agents that already use a variable with that name keep working unchanged. `agent_data.language`, on the other hand, returns a `400` on a single-language agent.

***

## From the call API

Pass `language` inside `agent_data`:

```bash curl theme={"system"}
curl https://api.bolna.ai/call \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_id": "123e4567-e89b-12d3-a456-426655440000",
    "recipient_phone_number": "+919876543210",
    "agent_data": { "language": "hi" }
  }'
```

```python Python theme={"system"}
import os, requests

requests.post(
    "https://api.bolna.ai/call",
    headers={"Authorization": f"Bearer {os.environ['BOLNA_API_KEY']}"},
    json={
        "agent_id": "123e4567-e89b-12d3-a456-426655440000",
        "recipient_phone_number": "+919876543210",
        "agent_data": {"language": "hi"},
    },
)
```

Or, equivalently, as a call variable in `user_data`:

```json theme={"system"}
{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+919876543210",
  "user_data": { "agent_language": "hi", "name": "Asha" }
}
```

The language is checked when you place the call. `/call` returns a `400` when:

* the language is not configured on the agent (the error lists the allowed ones)
* `agent_data.language` is set on a single-language agent
* `agent_data.language` and `user_data.agent_language` name different languages
* `agent_data.voice_id` is sent together with a language: each language speaks with its own configured voice, so the voice override would be ignored

If the request pins an `agent_version_id`, the language is checked against that version's languages. Scheduled calls keep their language until they fire, and a callback the agent books when the caller asks to be called back later starts in the same language as the original call.

***

## From a batch

Add an `agent_language` column to the CSV:

```csv batch_with_languages.csv theme={"system"}
contact_number,first_name,agent_language
+919876543210,Asha,hi
+919812345678,Karthik,ta
+14155550123,Emma,en
+919900112233,Ravi,
```

Each row starts in its own language. A blank cell means the row starts in the agent's default language.

Rows are checked when the batch is uploaded. A row naming a language the agent doesn't have is marked `error` with the reason, just like a row with a bad phone number, and the rest of the batch runs normally.

***

## From inbound calls and workflows

For inbound calls, return `agent_language` as a field from your [caller data source](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md) (CSV, Google Sheet, or API). In workflows, set it as a workflow variable.

You can also map a carrier's SIP header to a variable named `agent_language`: a custom `X-` header such as `X-Language` on [SIP trunks](https://www.bolna.ai/docs/sip-trunking/sip-headers.md#inbound-header-variables), or any [SIP header](https://www.bolna.ai/docs/sip-trunking/byot-inbound-headers.md) on Legacy SIP trunks (deprecated).

These paths have no request to reject, so an unknown language doesn't fail the call: it starts in the agent's default language instead.

***

## What changes, and what doesn't

| Component | Behavior when a call starts in a chosen language |
| - | - |
| Transcriber | Starts on that language's transcriber |
| Voice | Starts on that language's voice |
| Prompt | Uses that language's prompt, including per-language rich prompts |
| Welcome message audio | Spoken in that language's voice |
| Welcome message text | That language's own welcome message when one is set, otherwise the agent's welcome message. See [Welcome message per language](#welcome-message-per-language) |
| Default filler and transfer messages | Use the chosen language |
| Mid-call switching | Works as usual. The chosen language is only where the call starts |

Every call is checked once more when it is prepared, against the agent version it actually runs. If the language is no longer on the agent (for example, it was removed after a batch was uploaded), the call starts in the default language rather than failing.

***

## Welcome message per language

Each language can have its own welcome message, so a call that starts in Hindi greets in Hindi without any extra call data. Set it from the **Translations** button in the welcome message field, in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md#welcome-message-per-language) or the [graph agent editor](https://www.bolna.ai/docs/graph-agent/settings.md#welcome-message), or as `welcome_message` on the language's entry over the [API](https://www.bolna.ai/docs/customizations/multilingual-config-reference.md#per-language-entry).

The call picks its welcome message in this order:

1. The welcome message of the language the call starts in: the one passed with `agent_data.language` or `agent_language`, or the default language when none is passed
2. The agent's welcome message (`agent_welcome_message`), when that language has none or it is blank

| Call | Welcome message spoken |
| - | - |
| `"user_data": { "agent_language": "hi" }`, and Hindi has its own message | Hindi's message, in the Hindi voice |
| `"user_data": { "agent_language": "hi" }`, and Hindi has none | The agent's welcome message, in the Hindi voice |
| No language passed | The default language's message if set, otherwise the agent's welcome message |

Variables work in every language's message, for example `नमस्ते {{name}}`, and take their values from the same call data as the rest of the agent. You no longer need a `{{greeting}}` variable with localized text in every call or CSV row to greet in the caller's language.

***

## Checking which language a call started in

Whenever a call asks for a language, the execution records both the requested and the applied value under `usage_breakdown.agent_language`:

```json theme={"system"}
"agent_language": { "requested": "HI", "applied": "hi" }
```

An `applied` of `null` means the requested language wasn't available and the call fell back to the agent's default language. Fetch it with [`GET /executions/{execution_id}`](https://www.bolna.ai/docs/api-reference/executions/get_execution).

***

## Next steps

> [card] [Multilingual support](https://www.bolna.ai/docs/customizations/multilingual-languages-support)
>
> Add languages, voices, and per-language prompts

> [card] [How language switching works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)
>
> What happens after the call starts

> [card] [Config reference (API)](https://www.bolna.ai/docs/customizations/multilingual-config-reference.md)
>
> The `multilingual_config` object and `active_language`

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> CSV format and running batches


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.