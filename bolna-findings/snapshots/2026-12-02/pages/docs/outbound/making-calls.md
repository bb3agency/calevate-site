> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Make outbound calls using Bolna voice AI agents

> Make outbound Voice AI calls with Bolna using default or dedicated phone numbers. Integrate telephony providers and automate calls via dashboard and APIs.

## How to make outbound calls with Bolna?

Bolna Voice AI enables you to make outbound calls in three ways: using Bolna's default phone numbers, purchasing dedicated numbers from Bolna, or connecting your own telephony provider. Choose the option that best fits your use case and brand requirements.

## Can I use Bolna's default numbers for outgoing calls?

By default, you can make outbound calls using Bolna's centralized phone numbers.

| Callee country | Phone number prefix |
| - | - |
| 🇺🇸 United States | Callee will receive the phone call from `+1` prefix phone |
| 🇬🇧 United Kingdom | Callee will receive the phone call from `+1` prefix phone |
| 🇦🇺 Australia | Callee will receive the phone call from `+1` prefix phone |
| 🇮🇳 India | Callee will receive the phone call from `+91` prefix phone |
| 🌍 Others | Callee will receive the phone call from `+1` prefix phone |

## How to use your own dedicated phone number?

### Method 1. Purchase a phone number from the [Bolna Dashboard](https://platform.bolna.ai/phone-numbers).

Please refer to a [step by step tutorial for purchasing phone numbers on Bolna](https://www.bolna.ai/docs/buying-phone-numbers).

<video controls src="https://mintcdn.com/bolna-54a2d4fe/CY7jgPn0nDwFgdnc/videos/buying-phone-numbers.mp4?fit=max&auto=format&n=CY7jgPn0nDwFgdnc&q=85&s=f65e21bbd72e2a30c1476d9c2693b64e" />

Purchasing phone numbers on Bolna

### Method 2. Connect your telephony account and use your own phone numbers.

> [card] [Connect your Twilio account](https://www.bolna.ai/docs/twilio/connect-provider.md)
>
> Use your own Twilio phone numbers with Bolna

> [card] [Connect your Plivo account](https://www.bolna.ai/docs/plivo/connect-provider.md)
>
> Use your own Plivo phone numbers with Bolna

> [card] [Connect your Vobiz account](https://www.bolna.ai/docs/vobiz/connect-provider.md)
>
> Use your own Vobiz phone numbers with Bolna

> [card] [Connect your Exotel account](https://www.bolna.ai/docs/exotel/connect-provider.md)
>
> Use your own Exotel phone numbers with Bolna

### Method 3. Connect your own carrier over a SIP trunk.

Place calls through your own SIP carrier with a [SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview). Set the agent's telephony provider to **SIP Trunk** (`trunk` in the API) and call from one of the trunk's numbers. See [Place calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/outbound-calls.md).

***

## How to make outbound calls from the dashboard?

**1. Click "Get a call from agent" in Agent Studio**

Open your agent in [Agent Studio](https://platform.bolna.ai/dashboard) and click **Get a call from agent** in the bottom-right action bar (it is also available under the **Test options** dropdown next to it).

![Agent Studio bottom action bar showing the Save agent button, the Get a call from agent button and the Test options dropdown arrow](https://mintcdn.com/bolna-54a2d4fe/qVTfW-uCbuCJNYsK/images/making_outgoing_calls_step_1.png?fit=max\&auto=format\&n=qVTfW-uCbuCJNYsK\&q=85\&s=1eb7fbaaef06ffc2b9a3123366a29edc)

Get a call from agent button in the Agent Studio action bar

**2. Choose the calling-from number and enter the number to call**

Pick a shared Bolna number or one of your own purchased/connected numbers under **Calls can be made using**, enter the **Testing number** with its country code and click **Call**.

![Place outbound calls dialog with the Calls can be made using dropdown set to a shared Bolna number, a Testing number field with country selector, and the call button](https://mintcdn.com/bolna-54a2d4fe/qVTfW-uCbuCJNYsK/images/making_outgoing_calls_step_2.png?fit=max\&auto=format\&n=qVTfW-uCbuCJNYsK\&q=85\&s=bdea9979aa8ef14efcf21206fd5038a8)

Place outbound calls dialog

> [!NOTE]
>
> If the agent has [outbound call timing restrictions](https://www.bolna.ai/docs/agent-setup/call-tab.md#outbound-call-timing-restrictions) enabled and you are outside the allowed window, the dialog shows a warning and the button becomes **Bypass & Call**.

## How to make outbound calls using APIs?

Use [`/call` API](https://www.bolna.ai/docs/api-reference/calls/make) to place the call to the agent

```curl default-centralized-phone-numbers theme={"system"}

# No need to add `from_phone_number`

curl --request POST \
  --url https://api.bolna.ai/call \
  --header 'Authorization: <authorization>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+10123456789"
}'
```

```curl dedicated-phone-numbers theme={"system"}

# Add your purchased phone number or your own connected phone number in `from_phone_number` field

curl --request POST \
  --url https://api.bolna.ai/call \
  --header 'Authorization: <authorization>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+10123456789",
  "from_phone_number": "+1987654321"
}'
```

## How to make outbound calls using Zapier & Make.com?

> [card] [Create outbound calls on Zapier](https://zapier.com/apps/bolna/integrations)
>
> Connect Zapier to start making outbound calls using Bolna Voice AI agents

> [card] [Create outbound calls on Make.com](https://www.make.com/en/integrations/bolna)
>
> Connect Make.com to start making outbound calls using Bolna Voice AI agents

## Next steps

Ready to start making outbound calls? [Set up your first agent](https://www.bolna.ai/docs/agent-setup/agent-tab.md) or explore related features:

* [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md) for high-volume campaigns
* [Supported telephony providers](https://www.bolna.ai/docs/supported-telephony-providers) for integration options
* [Context variables](https://www.bolna.ai/docs/prompting/using-context.md) to personalize each call
* [Call pricing](https://www.bolna.ai/docs/pricing/call-pricing.md) to understand costs

For receiving calls instead, see how to [handle inbound calls](https://www.bolna.ai/docs/inbound/receiving-calls).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.