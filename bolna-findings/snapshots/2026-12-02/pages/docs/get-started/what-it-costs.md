> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# What a Bolna voice AI call costs

> A one-screen summary of Bolna Voice AI pricing: the flat per-minute rate, what sits outside it, telephony charges, and where agent and concurrency costs apply.

A short answer for evaluators. The detailed breakdowns live in [Call pricing](https://www.bolna.ai/docs/pricing/call-pricing.md), [Agent pricing](https://www.bolna.ai/docs/pricing/agent-pricing.md) and [Preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md).

## The short version

> [card] Voice AI
>
> Transcription + LLM + text-to-speech. Covered by a **flat per-minute rate** as long as your agent uses [preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md).

> [card] Telephony
>
> Charged per minute by the carrier, and it varies by country and provider. Billed by Bolna, or by your own provider if you [bring your own account](https://www.bolna.ai/docs/supported-telephony-providers).

> [card] Platform fee
>
> Bolna's own per-minute component. See [Call pricing](https://www.bolna.ai/docs/pricing/call-pricing.md) for how the three parts add up.

> [!NOTE]
>
> Billing is usage-based and prepaid from your wallet. Larger top-ups earn bonus minutes, starting at $300 (10%), then $600 (15%), $1,500 (20%) and $3,000 (33%), for a lower effective per-minute rate.

***

## What pushes the cost up

| Choice | Effect |
| - | - |
| A model outside the preferred list | That component leaves the flat rate and is billed at variable provider rates — the most common reason two similar agents cost differently. See [Preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md). |
| Long calls | Every component except the LLM is billed by duration. Tightening the prompt and setting a `call_terminate` limit in the [Call tab](https://www.bolna.ai/docs/agent-setup/call-tab.md) is the fastest lever. |
| Verbose LLM output | The LLM is billed by tokens generated. |
| Premium voices and international numbers | Both are priced above the standard bundle. |

For a working method rather than a table, see [Control cost per call](https://www.bolna.ai/docs/production/control-cost-per-call.md).

***

## What is not billed per minute

* **Agents themselves** — see [Agent pricing](https://www.bolna.ai/docs/pricing/agent-pricing.md) for how many agents a workspace can hold.
* **Concurrency** — how many calls you can run simultaneously is an account setting, not a per-call charge. See [Plan concurrency](https://www.bolna.ai/docs/enterprise/concurrency-management.md).

***

## Next steps

> [card] [Full pricing breakdown](https://www.bolna.ai/docs/pricing/call-pricing.md)
>
> Every component, with worked examples

> [card] [Preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md)
>
> What the flat rate includes

> [card] [Control cost per call](https://www.bolna.ai/docs/production/control-cost-per-call.md)
>
> Reduce spend without hurting quality


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.