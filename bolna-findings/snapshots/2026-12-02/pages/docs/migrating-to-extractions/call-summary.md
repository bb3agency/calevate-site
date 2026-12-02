> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Call summary

> The summary field in Bolna webhooks keeps working with no code changes; it is now sourced from the Call Summary extraction that runs on every call.

> [!NOTE]
>
> **`summary` → No change required.** `summary` continues to work, sourced from the Call Summary extraction.

The Call Summary extraction runs on every call and populates the flat top-level `summary` key in webhook payloads, replacing the legacy summarization task as the source.

## No integration change

Keep reading `summary` as before. The field is a string at the top level of the execution, and its CSV column name is unchanged.

## Before and after

```json Before: legacy summarisation task theme={"system"}
{
  "summary": "The customer asked to move their Tuesday appointment to Thursday and confirmed 3pm works."
}
```

```json After: same field, new source theme={"system"}
{
  "summary": "The customer asked to move their Tuesday appointment to Thursday and confirmed 3pm works."
}
```

Wording may differ from the legacy task for an identical call, because the prompt structure differs. Diff the two over a few days of live calls if `summary` text feeds anything downstream, such as a ticket body, a CRM note, or a report someone reads.

> [!WARNING]
>
> **Calls with no user speech.** A call where the customer never speaks (voicemail, an immediate hangup, dead air) returns `Summary not generated as there was no user turn` in `summary`. Anything persisting `summary` into a record a human will read should check for it first. See [Calls with no user speech](https://www.bolna.ai/docs/migrating-to-extractions/overview#calls-with-no-user-speech).

## Removing the legacy task

The legacy summarization task lived in the agent's `tasks` array. It is stripped from the configuration handed to the engine, so an agent still carrying one runs nothing from it.

Leaving it in the stored configuration is harmless; it no longer runs.

## Other features

> [card] [Extraction](https://www.bolna.ai/docs/migrating-to-extractions/extraction.md)
>
> `extracted_data` · flat keys

> [card] [Custom analytics](https://www.bolna.ai/docs/migrating-to-extractions/custom-analytics.md)
>
> `custom_extractions`

> [card] [Agent extraction](https://www.bolna.ai/docs/migrating-to-extractions/agent-extraction.md)
>
> `agent_extraction`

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