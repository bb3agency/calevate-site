> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Custom analytics

> Custom Analytics has been retired. Rebuild each custom_extractions item as its own Bolna extraction, with a type mapping for every item type.

> [!WARNING]
>
> **`custom_extractions` → Rebuild, one per item.** `custom_extractions` returns `null`. The key stays in the payload.

One extraction per configured item. The item type determines the answer type you pick.

## Type mapping

| Custom Analytics type | Becomes |
| - | - |
| `freeflow` | Free text |
| `numeric` | Free text, expected format numeric. Return type changes and min/max clamping has no equivalent. |
| `list` | Pre-defined, one option per list value, each with a condition |
| `advanced_list` | Several extractions in one category |
| `eligibility_analysis` | One pre-defined extraction for the verdict, replacing `eligibility_key`, plus one per underlying question |

An extraction returns one value, not a nested structure. Pre-defined options accept `sub_options`, but these fold into the same flat set of allowed answers instead of nesting. That is why a multi-part item becomes several extractions in a shared category.

## What to do

**1. List your configured items and their types**

**2. Create a category per logical group**

For example `Loan Eligibility`.

**3. Add one extraction per item**

Use the mapping above. Set name to the existing key to keep result keys stable.

**4. For eligibility\_analysis, name the verdict**

Give the verdict a real name instead of the fixed `eligibility_key`.

**5. Test against a real past transcript**

See [Verifying a migration](https://www.bolna.ai/docs/migrating-to-extractions/overview#verifying-a-migration).

**6. Remove the Custom Analytics items from the agent**

## Before and after

```json Before: verdict under a fixed key theme={"system"}
{
  "custom_extractions": {
    "loan_amount": 250000.0,
    "eligibility_key": "Eligible",
    "income_verified": "Yes",
    "employment_type": "Salaried"
  }
}
```

```json After: verdict takes a name you choose theme={"system"}
{
  "custom_extractions": null,
  "extracted_data": {
    "Loan Eligibility": {
      "loan_amount": {
        "subjective": "250000",
        "validation": {
          "is_valid": true,
          "expected_type": "numeric"
        }, …
      },
      "eligibility": {
        "objective": "Eligible", …
      },
      "income_verified": {
        "objective": "Yes", …
      },
      "employment_type": {
        "objective": "Salaried", …
      }
    }
  }
}
```

Note that `advanced_list` and eligibility items were flattened up to the same level as everything else, rather than nested. That structure is unchanged in principle: related fields now sit in a shared category instead.

> [!WARNING]
>
> **Numbers become strings.** `loan_amount` was the JSON number `250000.0` and is now the string `"250000"`. This is the change most likely to break a downstream numeric field silently. `validation.is_valid` confirms the value parses as a number, but the parsing is yours. There is also no equivalent of the min/max clamping Custom Analytics applied, so out-of-range values now reach you unchanged.

## What changes in your code

| Before | After |
| - | - |
| `d["custom_extractions"]["loan_amount"]` → `250000.0` | `float(d["extracted_data"]["Loan Eligibility"]["loan_amount"]["subjective"])` |
| `d["custom_extractions"]["eligibility_key"]` | `…["Loan Eligibility"]["eligibility"]["objective"]` |
| Values clamped to your min/max | No clamping, so range-check yourself |

Full detail on the result object is in [What the payload looks like](https://www.bolna.ai/docs/migrating-to-extractions/overview#what-the-payload-looks-like).

## Other features

> [card] [Extraction](https://www.bolna.ai/docs/migrating-to-extractions/extraction.md)
>
> `extracted_data` · flat keys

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