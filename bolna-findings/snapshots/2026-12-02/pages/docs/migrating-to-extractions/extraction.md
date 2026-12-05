> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Extraction

> The legacy Extraction feature has been retired. Rebuild each flat extracted_data key as its own Bolna extraction, grouped into categories.

> [!WARNING]
>
> **`extracted_data` · flat keys → Rebuild as extractions.** Flat keys no longer appear in `extracted_data`.

The legacy feature took one prose box describing several fields and compiled it into a JSON structure. Each field in that prose becomes one extraction.

## What to do

**1. Create a category**

Group the fields, for example `Call Details`.

**2. Add one extraction per field**

Name is the result key; set it to your current key to keep names stable. Question is the sentence describing that field, lifted from your prose. Answer type is pre-defined if you listed allowed values, free text otherwise. Set expected format for numbers, dates, booleans, emails, or patterns.

**3. Test against a real past transcript**

See [Verifying a migration](https://www.bolna.ai/docs/migrating-to-extractions/overview#verifying-a-migration).

**4. Remove the old extraction task from the agent**

> [!NOTE]
>
> **Keys are now stable.** The old feature let the model choose field names, so a key could appear or disappear between calls. The name you configure is the key you get on every call. If a call never covers the question, you get a low-confidence result rather than a missing key.

## Before and after

```json Before: flat, model-chosen keys theme={"system"}
{
  "extracted_data": {
    "call_reason": "Wants to reschedule",
    "preferred_day": "Thursday",
    "callback_requested": "No"
  }
}
```

```json After: names reused, path one level deeper theme={"system"}
{
  "extracted_data": {
    "Call Details": {
      "call_reason": {
        "objective": "Reschedule",
        "confidence": 0.92, …
      },
      "preferred_day": {
        "subjective": "Thursday",
        "confidence": 0.874, …
      },
      "callback_requested": {
        "objective": "No",
        "confidence": 0.9, …
      }
    }
  }
}
```

`call_reason` and `callback_requested` moved from free text to pre-defined. Optional, but recommended: `"Wants to reschedule"` was whatever the model wrote that day; `"Reschedule"` is guaranteed to be one of your values.

## What changes in your code

| Before | After |
| - | - |
| `d["extracted_data"]["call_reason"]` | `d["extracted_data"]["Call Details"]["call_reason"]["objective"]` |
| Value is a string | Value is an object, so select `objective` or `subjective` |
| Key may be missing on some calls | Key always present; low confidence signals an uncovered question |
| Free-text wording varies per call | Pre-defined answers match your option values character for character |

Full detail on the result object is in [What the payload looks like](https://www.bolna.ai/docs/migrating-to-extractions/overview#what-the-payload-looks-like), and the complete list is in [Breaking changes](https://www.bolna.ai/docs/migrating-to-extractions/overview#breaking-changes).

## Other features

> [card] [Custom analytics](https://www.bolna.ai/docs/migrating-to-extractions/custom-analytics.md)
>
> `custom_extractions`

> [card] [Agent extraction](https://www.bolna.ai/docs/migrating-to-extractions/agent-extraction.md)
>
> `agent_extraction`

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