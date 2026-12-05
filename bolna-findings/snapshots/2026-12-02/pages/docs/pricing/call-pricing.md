> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Call Pricing Breakdown (STT, TTS, LLM, Telephony)

> Discover detailed insights into Bolna Voice AI's pricing structure. Learn about cost breakdowns and flexible plans tailored to your business needs.

## How much does Bolna voice AI cost?

For a one-screen summary, see [What it costs](https://www.bolna.ai/docs/get-started/what-it-costs). This page breaks down each component of a call's cost.

> [!NOTE]
>
> Looking for plans and per-minute rates? See [Bolna AI pricing](https://www.bolna.ai/pricing) for pay-as-you-go, volume tiers, the Pilot plan and enterprise pricing in USD and INR.

***

## What does call pricing depend on?

Every call's total cost is the sum of five components across three parts.

**Part A - Voice AI (STT + LLM + TTS)**

> [card] [Transcriber](https://www.bolna.ai/docs/deepgram-transcriber.md)
>
> Your choice of Speech-to-Text (STT) model and provider.
>
> Billed by **call duration** (rounded to seconds).

> [card] [LLM](https://www.bolna.ai/docs/openai-llm.md)
>
> Your choice of Large Language Model (LLM) and provider.
>
> Billed by **tokens generated**.

> [card] [Text to speech (TTS)](https://www.bolna.ai/docs/aws-polly.md)
>
> Your choice of TTS model and provider.
>
> Billed by **characters synthesized**.

**Part B & C - Telephony and Platform**

> [card] [Telephony provider](https://www.bolna.ai/docs/supported-telephony-providers)
>
> Your telephony provider and the country/region of the phone numbers.
>
> Billed by **call duration** (rounded to minutes).

> [card] Bolna platform fee
>
> A flat per-minute fee charged by Bolna on top of your provider costs.
>
> Billed by **call duration**.

***

## Which models are included in my rate?

Every workspace's flat per-minute rate already bundles a curated set of ASR, LLM, and TTS models — Bolna calls these your **preferred models**. Using only preferred models keeps your Voice AI cost at the flat rate; picking any other model bills that component separately at variable, usage-based rates.

> [card] [See your preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md)
>
> View the current preferred ASR, LLM, and TTS model list and how it affects billing.

***

## How can I reduce my voice AI costs?

You can significantly reduce costs by connecting your own provider accounts. When you bring your own keys (BYOK), Bolna does not charge for those components. You only pay your providers directly, plus Bolna's platform fee.

**1. Connect your provider accounts**

Head to [Settings → Integrations](https://platform.bolna.ai/providers) to link your own telephony, LLM, TTS, STT and tool accounts.

**2. Choose cost-efficient models**

Lighter LLM models (e.g. `gpt-4o-mini`) and efficient TTS voices can meaningfully lower per-call costs.

**3. Choose a volume plan**

For predictable workloads, a volume-based plan offers better per-minute rates than pay-as-you-go.
See available tiers at [bolna.ai/pricing](https://www.bolna.ai/pricing).

[Learn more about supported providers](https://www.bolna.ai/docs/providers.md) and how to connect your accounts.

### BYOK on the basic plan

On the Basic plan, the flat per-minute rate bundles Bolna-paid STT, LLM, and TTS. If your own key serves **any one** of these components on a call, that call is billed on base token pricing instead of the flat per-minute rate. This applies whether you bring one, two, or all three.

* **Your BYOK components:** billed directly by your provider, not by Bolna.
* **Remaining Bolna-provided components:** billed at base usage rates (transcription by duration, LLM by tokens, TTS by characters).
* **Telephony and platform fee:** charged as usual.

Other plans keep their negotiated rate regardless of BYOK, except when all three of STT, LLM, and TTS run on your own keys. In that case the bundled rate doesn't apply and you pay only the platform fee, plus telephony if you use Bolna-hosted numbers.

***

## How much can I add to my wallet?

**Pay as you go** in the Add Funds dialog (the **+** next to your wallet balance in [Agent Studio](https://platform.bolna.ai/dashboard)) accepts any whole-dollar amount from **$10 to $5,000**. Drag the slider or type the amount.

***

## Pay in INR

Every wallet top-up and pilot can be paid in rupees. In the Add Funds dialog, switch the **USD** / **INR** toggle at the top to **INR**.

* **Payment methods:** UPI, Indian cards and netbanking, through Razorpay. USD payments go through Stripe.
* **Price:** amounts show in ₹ at the day's exchange rate (shown as ₹/\$ under the Pay button), plus 18% GST. The button reads **Pay ₹X** with the total.
* **What you get:** your wallet is credited the dollar amount you chose, the same as a USD payment.
* **Billing state:** pick your state before **Pay** works. To claim input tax credit, tick **Add GSTIN to claim input tax credit** and enter your GSTIN, legal company name and billing address.

INR applies to **Pay as you go** and **Pilot plan**. For **Enterprise**, book a meeting and we'll set up billing with you.

***

## Where can I see my call costs?

After each conversation, go to the [Call History page](https://platform.bolna.ai/agent-executions) to see what the conversation cost. The summary cards show **Total Cost** and **Avg Cost** for the selected agent and date range, and each execution row has its own **Cost** column.

![Call History summary cards for Total Executions, Total Cost, Total Duration, Avg Cost and Avg Duration above an execution row showing Call Type, Duration, Hangup By, Initiated At, Cost and Status](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/pricing.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=3ffb25447cf9a89d8f452bdeb46f4e59)

Cost per call on the Call History page

For payment receipts, see [how to download your invoices](https://www.bolna.ai/docs/pricing/download-invoices.md).

***

## Next steps

> [card] [View pricing plans](https://www.bolna.ai/pricing)
>
> Explore pay-as-you-go, pilots, and enterprise plans

> [card] [Connect providers](https://www.bolna.ai/docs/providers.md)
>
> Bring your own keys to reduce per-call costs

> [card] [Preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md)
>
> See which models are included in your flat rate

> [card] [Pilot plan](https://www.bolna.ai/docs/pricing/pilot-plan.md)
>
> Discounted minutes and guided support for new accounts

> [card] [Call execution history](https://platform.bolna.ai/agent-executions)
>
> Track credits consumed per call

> [card] [Enterprise plan](https://www.bolna.ai/docs/enterprise/plan)
>
> Custom pricing for high-volume deployments

> [!NOTE]
>
> For customized volume-based pricing, reach out to us at [enterprise@bolna.ai](mailto:enterprise@bolna.ai).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.