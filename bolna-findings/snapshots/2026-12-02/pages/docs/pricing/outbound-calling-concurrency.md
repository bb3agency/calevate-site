> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Account based concurrency tiers

> Learn how Bolna Voice AI account tiers affect outbound call concurrency. Explore limits, scaling tiers, and enterprise options for high-volume operations.

## What are concurrency limits in Bolna?

Concurrency limits determine how many **simultaneous outbound calls** your account can make at once. Higher call volumes automatically increase your concurrency tier, ensuring smooth operations for growing businesses.

> [card] Trial accounts
>
> Up to **2 concurrent calls**, restricted to verified phone numbers only.

> [card] Paid accounts
>
> Starts at **10 concurrent calls**, scaling automatically with monthly usage.

> [card] [Enterprise](https://www.bolna.ai/docs/enterprise/plan)
>
> **Elevated concurrency levels** for high-volume operations. Calls over your limit are automatically queued.

> [card] Inbound calls
>
> **No concurrency limits** - inbound calls are never restricted or queued.

> [!NOTE]
>
> You can read more about our enterprise offering here [Bolna enterprise](https://www.bolna.ai/docs/enterprise/plan).

> [!NOTE]
>
> Running an organization with sub-accounts? See [Concurrency management](https://www.bolna.ai/docs/enterprise/concurrency-management.md) for how a shared concurrency pool is split across accounts using guaranteed minimums and maximum caps.

## What happens to calls above your limit?

Outbound calls that don't fit your concurrency limit are **queued, not rejected**. They dial automatically as active calls finish, so a batch or campaign larger than your limit still runs end to end — it just paces itself.

### Each telephony provider queues independently

Your queued calls are tracked **per telephony provider**, so what happens on one provider doesn't affect the others:

> [card] One busy provider won't stall the rest
>
> If one provider is temporarily out of capacity, your calls on the other providers keep dialing at your usual concurrency instead of waiting behind it.

> [card] Your own provider keys don't share capacity
>
> Calls placed on [your own provider account](https://www.bolna.ai/docs/providers.md) are limited only by your account concurrency — never by how busy that provider is for other Bolna customers.

> [!NOTE]
>
> Calls on your [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview) are also limited by each trunk's **channel count**. Each trunk queues on its own, like a separate provider: its calls dial only while it has a free channel and the rest stay queued until one frees. Inbound calls and transfers on the trunk use the same channels. Legacy SIP trunks (deprecated) are the exception to the point above: they run on Bolna's SIP infrastructure, so they share platform capacity even though the trunk is yours.

### How your limit is shared between providers

Dialing is **not** first-come-first-served across your whole queue. Your concurrency limit is **split evenly between the providers you have calls waiting on**, and any share a provider can't use passes to the others. Within a single provider, calls dial in the order they were queued.

**Example** — your limit is **700**, with **15,000** calls queued on provider A and **15,000** on provider B:

| Queued on | Slots used |
| - | - |
| Provider A | 350 |
| Provider B | 350 |

Both providers dial continuously at 350 concurrent calls, each working through its own queue in order — so neither campaign has to wait for the other to finish. If provider A only had 200 calls waiting, it would use 200 slots and provider B would get the remaining 500.

Inbound calls are never queued, regardless of provider.

## How to check my account's concurrency limits?

**1. Open Workplace settings**

In the left sidebar, expand **Settings → Organisation** and select **Account Information**. You can also click your name at the bottom of the sidebar and select **Account** — that menu item also previews your ongoing calls against the limit, for example *0/2 ongoing calls*.

![Sidebar Settings section with Integrations and an expanded Organisation menu listing Account Information, Team Members, Compliance Settings, Invoices, Violations, Vobiz KYC and Sub Accounts](https://mintcdn.com/bolna-54a2d4fe/wVLzl8ewij3fxwzG/images/outbound_calling_concurrency/organisation_menu.png?fit=max\&auto=format\&n=wVLzl8ewij3fxwzG\&q=85\&s=8b1180502a0fa5194ef91c4eb1ddb93f)

Organisation menu under Settings in the sidebar

**2. Read Concurrency Information**

On the **Account Information** tab of **Workplace settings**, the **Concurrency Information** table shows **Current ongoing calls** and your **Total concurrency**. **Pricing Information** above it breaks down your per-minute cost.

![Workplace settings Account Information tab with a Pricing Information table for voice agent cost, telephony and Bolna platform, and a Concurrency Information table showing current ongoing calls and total concurrency](https://mintcdn.com/bolna-54a2d4fe/s-EV9D56nVtqen2O/images/outbound_calling_concurrency/organisation_account_limits.png?fit=max\&auto=format\&n=s-EV9D56nVtqen2O\&q=85\&s=2797f50a21aeefae11f5367db40cfc06)

Account Information tab of Workplace settings

## Next steps

Ready to scale your calling operations? Explore related features:

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Set up batch calling for high-volume campaigns

> [card] [Outbound calls](https://www.bolna.ai/docs/outbound/making-calls)
>
> Learn about making outbound calls efficiently

> [card] [Enterprise plan](https://www.bolna.ai/docs/enterprise/plan)
>
> Explore elevated concurrency levels with our Enterprise plan

> [card] [Call details](https://www.bolna.ai/docs/prompting/using-extractions)
>
> Monitor call details and execution results

For custom concurrency needs, [contact our team](mailto:support@bolna.ai) to discuss your requirements.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.