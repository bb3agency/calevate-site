> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Concurrency management for organizations

> Understand how Bolna allocates outbound call concurrency across an organization and its sub-accounts using guaranteed minimums and maximum caps.

## Overview

An organization has a pool of outbound call concurrency to share across its **main account** and any **sub-accounts**. Bolna divides that pool using two settings on each account:

> [card] Guaranteed minimum
>
> Concurrency **reserved** for an account — it can always run at least this many calls, even when the rest of the organization is busy.

> [card] Maximum cap
>
> The **ceiling** an account can reach. Leave it unset to make the account **elastic** (**Dynamic concurrency sharing** on in the dashboard) — free to burst into the organization's unused capacity.

Together these let you guarantee critical workloads a floor of capacity while still letting quieter accounts borrow spare capacity when it's available.

> [!TIP]
>
> Concurrency management applies to organizations with sub-accounts, an Enterprise feature. Reach out at [enterprise@bolna.ai](mailto:enterprise@bolna.ai) to get set up.

## The organization envelope

Your organization's envelope is provisioned by Bolna:

* **Organization maximum** — the hard ceiling on total simultaneous outbound calls across the main account and every sub-account combined. The organization never exceeds this.
* **Organization guaranteed minimum** — the capacity Bolna guarantees your organization as a whole, even when the wider platform is under load.

You then distribute that envelope across your accounts. Each account gets its own `min_concurrency` (its guaranteed floor) and an optional `max_concurrency` (its cap).

## Per-account settings

| Setting | Meaning | Notes |
| - | - | - |
| `min_concurrency` | Guaranteed floor for the account | `0` means no guarantee — the account only runs calls when spare capacity is available |
| `max_concurrency` | Hard cap for the account | Omit (or `null`) for **elastic** — the account can burst up to the organization maximum. `0` **pauses** the account |

The main account and each sub-account each carry their own pair of values. In the dashboard, the **Dynamic concurrency sharing** toggle switches an account between elastic and hard-capped; see [Set limits in the dashboard](#set-limits-in-the-dashboard).

## How calls are allocated

Each scheduling cycle, Bolna decides how many new calls to start per account:

**1. Guarantees first**

Every account is brought up to its guaranteed minimum before any spare capacity is handed out. Calls already in progress are never dropped to make room.

**2. Spare capacity is shared fairly**

Whatever is left in the organization pool is shared among the accounts that still have calls waiting, in proportion to their guarantees — so an account with a larger floor also gets a larger share of the surplus.

**3. Bursting up to the cap**

A capped account bursts up to its `max_concurrency`; an elastic account (no max) can keep climbing until the organization pool is full.

**4. Excess is queued, never dropped**

Calls that don't fit this cycle stay queued and dial automatically as in-flight calls finish. Inbound calls are never queued.

## Telephony providers and your concurrency

Queued calls are tracked **per telephony provider**, so congestion on one provider stays contained to that provider:

* **An account's capacity is split evenly across its providers.** Dialing is not first-come-first-served across an account's whole queue: its share of the pool is divided equally between the providers it has calls waiting on, and any share a provider can't use passes to the others. Within a single provider, calls dial in the order they were queued.
* **One busy provider doesn't stall the others.** If a provider is temporarily out of capacity, your accounts keep dialing their queued calls on every other provider at their usual share of the pool.
* **Your own provider credentials don't share capacity.** Calls placed on an account's [own provider account](https://www.bolna.ai/docs/providers.md) are limited by that account's guarantee and cap alone — never by how busy the provider is for other Bolna customers.

For example, an account allowed 700 concurrent calls with 15,000 calls queued on one provider and 15,000 on another runs 350 on each, both dialing continuously, rather than draining the first queue before starting the second.

> [!NOTE]
>
> Calls on your [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview) are also limited by each trunk's **channel count**. Each trunk queues on its own: its calls dial only while it has a free channel and the rest stay queued until one frees, without holding back your other trunks or providers. Inbound calls and transfers use the same channels, and an inbound call that arrives while every channel is in use is refused with SIP `486 Busy Here`. Legacy SIP trunks (deprecated) are the exception to the point above: those calls run on Bolna's SIP infrastructure, so they share platform capacity even though the trunk is yours.

> [!NOTE]
>
> When a telephony provider is saturated platform-wide, Bolna temporarily rations each organization toward its **guaranteed minimum** on **that provider only**: floors are still honored and every other provider keeps bursting, until the saturated provider frees up.

## Configuration rules

When you set or change limits, Bolna validates the whole account set so guarantees and caps stay consistent with the organization envelope:

* The sum of all account **minimums** must not exceed the organization's guaranteed minimum.
* The sum of all **capped** account maximums must not exceed the organization maximum. Elastic accounts (no max) are not counted toward this sum.
* For any account, `min_concurrency` must not exceed `max_concurrency`.

An edit that breaks a rule is rejected with a `400` explaining which sum was exceeded, for example:

```json theme={"system"}
{
  "message": "Sum of account minimums (60) exceeds the org minimum (50) by 10; lower an account minimum first."
}
```

## Worked example

An organization with a maximum of **100** concurrent calls, distributed across three accounts:

| Account | `min_concurrency` | `max_concurrency` | Behavior |
| - | - | - | - |
| Main | 20 | *(elastic)* | Always has 20; can burst toward 100 when capacity is free |
| Sales (sub) | 30 | 50 | Always has 30; bursts up to 50 |
| Support (sub) | 10 | 30 | Always has 10; bursts up to 30 |

* **Only Sales is busy:** Sales runs up to its cap of 50; the remaining capacity stays available for the other accounts.
* **All three busy, demand over 100:** each account first gets its guarantee (20 + 30 + 10 = 60), then the remaining 40 is shared in proportion to those guarantees, up to each account's cap. Anything that still doesn't fit queues and dials as calls finish.
* **One provider saturated:** the organization is rationed toward its guaranteed minimum on that provider — the guarantees above are preserved — while calls on the organization's other providers keep bursting normally.

## Who can manage it

Only **organization admins** can set or change account concurrency, from the dashboard or the API. Sub-account members cannot.

## Set limits in the dashboard

Organization admins manage account limits from **Settings → Organisation → Sub Accounts**. The page lists the organization's concurrency at the top and one row per account (the main account and each sub-account) below it.

![Sub Accounts page with an Organization concurrency panel showing Guaranteed, Active now and Ceiling, and account rows with utilization bars, Minimum and Maximum values, and a Dynamic sharing or Hard-capped label](https://mintcdn.com/bolna-54a2d4fe/wVLzl8ewij3fxwzG/images/concurrency_management/sub-accounts-overview.png?fit=max\&auto=format\&n=wVLzl8ewij3fxwzG\&q=85\&s=b2daceaa6151d5dc1e30ff9ffa35005f)

Organization concurrency and per-account rows

The **Organization concurrency** panel shows the **Guaranteed** minimum, the calls **Active now** across all accounts, and the **Ceiling** (the organization maximum). Bolna provisions these values; they are labelled **Set by Bolna**. If no ceiling is provisioned yet, the page shows that concurrency is not provisioned and asks you to contact Bolna.

Each account row shows:

* **Dynamic sharing** for an elastic account, or **Hard-capped** for an account with a maximum.
* A meter of active calls, with a tick at the guaranteed minimum. An elastic account's meter runs to the organization ceiling and reads `up to <organization maximum>`; a hard-capped account's meter runs to its cap and reads `cap <maximum>`.
* **Minimum** and **Maximum** values. An elastic account shows **Elastic** as its maximum.

The counts refresh automatically while the page is open. Members who are not organization admins see the same page without the edit controls.

### Choose elastic or hard cap

Select the pencil icon on an account row, or **Add sub-account** to create one. The dialog is titled **Main account concurrency** for the main account, **Edit** followed by the account name for a sub-account, and **Add sub-account** for a new one.

![Edit dialog for a sub-account with a Name field, a Minimum (guaranteed) field and the Dynamic concurrency sharing toggle switched on, described as elastic up to the organization maximum](https://mintcdn.com/bolna-54a2d4fe/wVLzl8ewij3fxwzG/images/concurrency_management/dialog-dynamic-on.png?fit=max\&auto=format\&n=wVLzl8ewij3fxwzG\&q=85\&s=85872f0d1ef4a3263ed412ec51a9e9cd)

Account concurrency dialog with Dynamic concurrency sharing on

| Field | Behavior |
| - | - |
| **Name** | Required for a sub-account. The main account has no name field |
| **Minimum (guaranteed)** | The floor this account always has under contention. Blank means `0`. A larger minimum also earns a proportionally larger share of spare capacity |
| **Dynamic concurrency sharing** | **On** (the default for a new sub-account): the account is elastic and bursts into spare capacity up to the organization maximum. **Off**: the account is hard-capped at the maximum you enter |
| **Maximum (hard cap)** | Appears only when **Dynamic concurrency sharing** is off, and is required. It must be zero or greater and not lower than the minimum. `0` pauses the account |

![Edit dialog for a sub-account with the Dynamic concurrency sharing toggle switched off, described as hard-capped, and a required Maximum (hard cap) field below it](https://mintcdn.com/bolna-54a2d4fe/wVLzl8ewij3fxwzG/images/concurrency_management/dialog-hard-cap.png?fit=max\&auto=format\&n=wVLzl8ewij3fxwzG\&q=85\&s=1c0f8e95ce6ea7f23a51ead25b20df64)

Account concurrency dialog with Dynamic concurrency sharing off

Turning the toggle on saves the account with no maximum, and turning it off saves the number in **Maximum (hard cap)**; both map to the `max_concurrency` field described in [Per-account settings](#per-account-settings). Saving is subject to the [configuration rules](#configuration-rules), and a rejected edit shows the reason in the dialog.

### Elastic and hard-capped accounts under load

* **Elastic account:** can keep climbing while the organization has unused capacity, up to the organization maximum. It does not reserve that capacity: other accounts still reach their own minimums first, and spare capacity is shared by [the allocation steps above](#how-calls-are-allocated).
* **Hard-capped account:** never exceeds its maximum, even when the organization has spare capacity. Its minimum still applies as a floor.
* **Organization at capacity:** calls in progress are never dropped. New calls from either kind of account stay queued and dial as capacity frees, in proportion to each account's minimum (an account with a minimum of `0` shares as if its minimum were `1`).

## Setting concurrency through the API

> [card] [Create a sub-account](https://www.bolna.ai/docs/api-reference/sub-accounts/create.md)
>
> Set `min_concurrency` and `max_concurrency` when creating a sub-account.

> [card] [Update a sub-account](https://www.bolna.ai/docs/api-reference/sub-accounts/patch_update.md)
>
> Change an existing sub-account's guarantee or cap.

For the broader account tiers (trial, paid, enterprise), see [Concurrency tiers](https://www.bolna.ai/docs/pricing/outbound-calling-concurrency.md).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.