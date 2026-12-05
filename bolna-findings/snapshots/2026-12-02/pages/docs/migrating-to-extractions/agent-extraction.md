> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Agent extraction

> Agent Extraction is discontinued with no automatic replacement — recreate the fields you rely on as your own extractions.

> [!WARNING]
>
> **`agent_extraction` → Discontinued.** `agent_extraction` returns `null`. The key stays in the payload.

Agent Extraction runs on templates Bolna maintains rather than ones you configure. There is no replacement template and no migration performed on your behalf.

> [!WARNING]
>
> **No automatic path.** To keep equivalent data, recreate the fields you rely on as your own extractions. The template's internal prompt is not exposed, so you are writing new extractions rather than copying existing ones.

> [!NOTE]
>
> **Auto-reschedule is unaffected.** Automatic rescheduling of callbacks continues to work with no action from you. It is handled separately from Agent Extraction.

## What to do

The template id (`asst_…`) is not something you can look up, so identify the fields from a recent payload.

**1. Pull a completed execution**

Read the object under `agent_extraction`.

**2. Note every key inside it**

Those are the fields the template produced.

**3. Create a category and one extraction per field you need**

Follow [Extraction](https://www.bolna.ai/docs/migrating-to-extractions/extraction.md). Set each name to the old field name to keep result keys stable.

**4. Write your own question for each**

State what to look at, what to ignore, and what each pre-defined option means.

**5. Test against a real past transcript**

See [Verifying a migration](https://www.bolna.ai/docs/migrating-to-extractions/overview#verifying-a-migration).

## Before and after

```json Before: keyed by template id theme={"system"}
{
  "agent_extraction": {
    "asst_0DxYqjpXy2EObi8cKPs7fwRN": {
      "Final Evaluation Rating": "Strong Fit"
    }
  }
}
```

```json After: a category you created and named theme={"system"}
{
  "agent_extraction": null,
  "extracted_data": {
    "Candidate Evaluation": {
      "Final Evaluation Rating": {
        "objective": "Strong Fit",
        "confidence": 0.86, …
      }
    }
  }
}
```

The opaque `asst_` key is replaced by a category name you control, which is easier to read. But the values behind it come from your prompt, not the template's.

> [!WARNING]
>
> **Results will not match exactly.** You are authoring new questions against the same transcripts, so scores and wording will shift. If Agent Extraction output feeds scoring, hiring decisions, reporting, or anything with an audit trail, revalidate against past calls rather than assuming parity. Reports spanning the changeover show a discontinuity that is not caused by a change in call quality.

## Other features

> [card] [Extraction](https://www.bolna.ai/docs/migrating-to-extractions/extraction.md)
>
> `extracted_data` · flat keys

> [card] [Custom analytics](https://www.bolna.ai/docs/migrating-to-extractions/custom-analytics.md)
>
> `custom_extractions`

> [card] [Call summary](https://www.bolna.ai/docs/migrating-to-extractions/call-summary.md)
>
> `summary`

Email [support@bolna.ai](mailto:support@bolna.ai) to remove a legacy summarization task, or with an `execution_id` for a payload that does not match this guide.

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