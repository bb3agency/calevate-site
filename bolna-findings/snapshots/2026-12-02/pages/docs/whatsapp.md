> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Answer WhatsApp Voice Calls with Bolna Voice AI Agents

> Connect your WhatsApp Business number to Bolna so a Voice AI agent answers the WhatsApp voice calls your customers place to it. No telephony provider account needed.

> [!NOTE]
>
> WhatsApp Business Calling is currently in invite-only beta. [Contact our sales team](https://www.bolna.ai/book-demo) to learn more and request access. Feature behavior and usage limits may change before general availability.

## What is WhatsApp Business Calling in Bolna?

WhatsApp Business Calling lets a Bolna Voice AI agent answer the WhatsApp voice calls your customers place to your WhatsApp Business number. You connect the number to Bolna once, choose the agent, and every WhatsApp call to that number is answered by it.

* **Inbound only**: customers call you from WhatsApp. Bolna does not place outbound WhatsApp calls.
* **No telephony provider needed**: WhatsApp calls reach Bolna directly over SIP, so you don't need a Twilio, Plivo, Exotel or Vobiz account.
* **Any agent**: the answering agent can be any of your agents, whatever telephony provider it uses for phone calls.

Learn more about [supported telephony providers](https://www.bolna.ai/docs/supported-telephony-providers).

## How are WhatsApp calls billed and limited?

* **Billing**: WhatsApp calls are billed per minute: your agent's voice AI usage plus Bolna's per-minute platform fee. There is no telephony charge, and Meta does not charge for calls your customers place to you. See [call pricing](https://www.bolna.ai/docs/pricing/call-pricing.md).
* **Up to 10 calls at once**: each account can take up to 10 WhatsApp calls at the same time. A call over the limit is rejected as busy. [Contact us](https://www.bolna.ai/docs/getting-help.md) to raise it.
* **Your inbound settings apply**: the agent's [inbound settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md) apply to WhatsApp calls too, including **Allow incoming phone calls only from the chosen database**, **Maximum calls allowed per Phone Number** and the **Always-allow list**.
* **Wallet balance**: an account without enough balance cannot take WhatsApp calls.

## What do I need before connecting?

* **A Meta business portfolio** with a WhatsApp Business Account. The guided sign-up can create both for you.
* **A phone number that is not in use on the WhatsApp or WhatsApp Business app.** A number registered on either app cannot be connected until it is removed from that app.
* **A high enough messaging limit.** Meta only enables calling when your business portfolio's messaging limit is high enough. Completing Meta business verification for your business portfolio raises it.

## How to connect a WhatsApp number from the dashboard

**1. Open Connect WhatsApp**

Go to **My Numbers** from the left menu bar and click **Connect** (with the WhatsApp logo) next to **Buy Phone Number**. Once you have a connected number, the button moves to the **WhatsApp** tab.

**2. Connect your number**

> [tab] Guided sign-up with Meta (recommended)
>
> Click **Continue with Meta**. In Meta's sign-up window:
>
> 1. Sign in with Facebook.
> 2. Pick your business portfolio and WhatsApp Business Account, or create new ones.
> 3. Add your phone number and verify it with the code Meta sends.
>
> When the window closes, Bolna connects the number for you.

> [tab] Advanced setup (paste a token)
>
> Click **Use advanced setup (paste a token)** and fill in:
>
> | Field | Where to find it |
> | - | - |
> | **WhatsApp Business Account ID** | WhatsApp Manager, account settings |
> | **Phone number ID** | WhatsApp Manager or your Meta app's WhatsApp API setup page |
> | **Business access token** | A system user access token with the `whatsapp_business_management` and `whatsapp_business_messaging` permissions |
>
> Click **Connect number**. Bolna reads the phone number from Meta.

**3. Let Bolna enable calling**

Bolna turns on WhatsApp calling for the number and points its calls at Bolna. The number appears in the **WhatsApp** tab with the status **Calling enabled**.

If calling can't be enabled, the status shows **Error** with the reason (usually Meta's). Fix the cause and click **Retry**. See [Troubleshooting](#troubleshooting).

**4. Choose the answering agent**

Pick an agent in the **Inbound Agent** column. The number goes **Live** and the agent answers every WhatsApp call to it.

![WhatsApp tab of the My Phone Numbers page with a table of Phone number, Inbound Agent, Status and Action, showing a Live number](https://mintcdn.com/bolna-54a2d4fe/nWAmHX737WYAlsQQ/images/whatsapp-numbers-tab.png?fit=max\&auto=format\&n=nWAmHX737WYAlsQQ\&q=85\&s=c0795064c033e1e5ba05fd9b8acf3f69)

WhatsApp tab with a live number

> [!NOTE]
>
> Enabling calling sets the number's WhatsApp calling settings on Meta to route calls to Bolna. If the number's calls were going to another system, they come to Bolna from then on.

## How to test it

From a phone with WhatsApp installed, open a chat with your business number and tap the call button. Your agent answers.

The call appears in your agent's call history like any other call, with `provider` set to `whatsapp` and `call_type` set to `inbound`.

## How to change or remove the answering agent

* **Switch agents**: pick a different agent for the number. It takes effect on the next call.
* **Unlink the agent**: click **Unlink agent**. The number stops answering WhatsApp calls and stays connected with calling enabled, ready for a new agent.
* **Disconnect the number**: click **Disconnect**. The number stops answering WhatsApp calls immediately. Its calling settings on Meta are left in place, so you can connect it again later. Disconnecting the last number of a WhatsApp Business Account also removes that account's connection and its stored token from Bolna, so the account can then be connected to a different Bolna account.

## How to connect a WhatsApp number using APIs

1. [Connect the WhatsApp Business Account](https://www.bolna.ai/docs/api-reference/whatsapp/create_integration.md) with `waba_id`, `phone_number_id` and `business_token`. Bolna reads the phone number from Meta, and the response returns a `number_id`.
2. [Enable calling](https://www.bolna.ai/docs/api-reference/whatsapp/provision.md) on the `number_id`. A `200` response means the number is `calling_enabled`; a `422` response carries the reason in `last_error`.
3. [Set the answering agent](https://www.bolna.ai/docs/api-reference/whatsapp/map_agent.md) with an `agent_id`. The number is now `live`.

[List your WhatsApp Business Accounts](https://www.bolna.ai/docs/api-reference/whatsapp/list_integrations.md) to see each number's state, `last_error` and answering agent. Once calling is enabled, the number also appears in the [List Phone Numbers API](https://www.bolna.ai/docs/api-reference/phone-numbers/get_all.md) with `telephony_provider: "whatsapp"`, and you can set or switch its agent with the [Set Inbound Agent API](https://www.bolna.ai/docs/api-reference/inbound/agent.md). See the [WhatsApp Calling API reference](https://www.bolna.ai/docs/api-reference/whatsapp/overview) for every endpoint.

## Troubleshooting

> [accordion] The number shows Error after enabling calling
>
> Calling could not be enabled, and the error shows the reason. The most common cause is a messaging limit that is too low: complete Meta business verification for your business portfolio, then click **Retry** (or call the [enable calling API](https://www.bolna.ai/docs/api-reference/whatsapp/provision.md) again).

> [accordion] The number is already on the WhatsApp or WhatsApp Business app
>
> A number registered on the WhatsApp or WhatsApp Business app cannot be used with WhatsApp Business Calling. Delete the account from the app on that phone, then connect the number again.

> [accordion] Two-step verification PIN mismatch
>
> The number already has its own two-step verification PIN. Turn off two-step verification for the number in WhatsApp Manager, then click **Retry**.

> [accordion] The number is connected to a different account
>
> A WhatsApp Business Account or number can only be connected to one Bolna account at a time. To move it, sign in to the other Bolna account and disconnect its numbers from that WhatsApp Business Account. Disconnecting the last number releases the WhatsApp Business Account, and you can then connect it here.

> [accordion] The number is already on Bolna as a phone number
>
> A number that is already on Bolna as a regular phone number, from another telephony provider or on another Bolna account, cannot be connected as a WhatsApp number. Enabling calling fails with an error before anything changes on Meta, and the [set answering agent API](https://www.bolna.ai/docs/api-reference/whatsapp/map_agent.md) returns `409`. Remove the number from **My Numbers** on the account that has it, then try again.

## Next steps

[Configure your agent](https://www.bolna.ai/docs/agent-setup/agent-tab.md) for the conversations it will handle, and learn more about [receiving incoming calls](https://www.bolna.ai/docs/inbound/receiving-calls) on Bolna.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.