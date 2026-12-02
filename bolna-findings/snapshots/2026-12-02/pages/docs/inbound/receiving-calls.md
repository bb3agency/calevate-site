> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Handle inbound calls with Bolna voice AI agents

> Set up Bolna Voice AI agents to answer incoming calls. Assign phone numbers, configure settings via the dashboard or API, and enhance customer interactions.

## How to set up inbound calls with Bolna?

To handle incoming calls with your Bolna Voice AI agent, you need to assign a phone number to your agent. When someone calls that number, your agent will automatically answer and have a conversation based on your configured prompts and settings.

> [!NOTE]
>
> You will need to assign a phone number to your Bolna Voice AI agent for automatically answering all incoming calls on that phone number

## What are my options for getting a phone number?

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

Point numbers from your own SIP carrier at Bolna with a [SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview). Trunk numbers appear in the **Inbound number** dropdown below with your other numbers, and you can also assign their agents on the trunk's **Numbers** tab. Over the API, a trunk number is not listed by `/phone-numbers/all`: assign its agent with [`PATCH /trunk/numbers/{number_id}`](https://www.bolna.ai/docs/api-reference/trunks/assign_agent) instead of the API steps below. See [Receive calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/inbound-calls.md).

### Method 4. Connect your WhatsApp Business number (Beta).

Your agent can also answer the WhatsApp voice calls customers place to your WhatsApp Business number, with no telephony provider account needed. WhatsApp Business Calling is in invite-only beta; [contact our sales team](https://www.bolna.ai/book-demo) to request access. See [WhatsApp Business Calling](https://www.bolna.ai/docs/whatsapp.md).

***

## How to set up inbound calls from the dashboard?

Inbound settings live inside **Agent Studio → Calling tab → Inbound Calling** (see the [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md) for the full reference).

**1. Open the Calling tab and turn on Inbound Calling**

Select your agent in [Agent Studio](https://platform.bolna.ai/dashboard), open the **Calling** tab and switch on the **Inbound Calling** toggle.

![Inbound Calling card in the Calling tab of Agent Studio with the toggle switched off](https://mintcdn.com/bolna-54a2d4fe/yntfm5NKe3Jcvkqp/images/receiving_incoming_calls_step_1.png?fit=max\&auto=format\&n=yntfm5NKe3Jcvkqp\&q=85\&s=14aece934cb09462f44e1a6cc09ae5f0)

Inbound Calling toggle in the Calling tab

**2. Choose the phone number to assign to the agent**

Open the **Inbound number** dropdown and pick one of your purchased or connected numbers. If you don't have one yet, choose **Purchase new number**.

![Inbound number dropdown open inside the Inbound Calling card, with a search box and a Purchase new number option](https://mintcdn.com/bolna-54a2d4fe/yntfm5NKe3Jcvkqp/images/receiving_incoming_calls_step_2.png?fit=max\&auto=format\&n=yntfm5NKe3Jcvkqp\&q=85\&s=7501797785d71a70dfa64b99e340464e)

Select an inbound number for the Bolna Voice AI agent

**3. Save the agent**

Optionally configure a caller database and spam prevention below the number, then click **Save agent**. The number now answers calls with this agent.

![Inbound Calling card enabled, showing the Inbound number selector, Database for inbound phone numbers and Spam Prevention Settings](https://mintcdn.com/bolna-54a2d4fe/yntfm5NKe3Jcvkqp/images/receiving_incoming_calls_step_3.png?fit=max\&auto=format\&n=yntfm5NKe3Jcvkqp\&q=85\&s=e9a34302cdbea09d6f5829938f3018e4)

Inbound Calling settings unlocked after enabling the toggle

## How to set up inbound calls using APIs?

#### Step 1. Use [List Phone Numbers API](https://www.bolna.ai/docs/api-reference/phone-numbers/get_all.md) to list all available phone numbers.

```curl request-phone-numbers theme={"system"}
curl --request GET \
  --url https://api.bolna.ai/phone-numbers/all \
  --header 'Authorization: Bearer <token>'
```

```json response-phone-numbers theme={"system"}
[
  {
    "id": "3c90c3cc0d444b5088888dd25736052a",
    "humanized_created_at": "5 minutes ago",
    "created_at": "2024-01-23T05:14:37Z",
    "humanized_updated_at": "5 minutes ago",
    "updated_at": "2024-02-29T04:22:89Z",
    "renewal_at": "17th Dec, 2024",
    "phone_number": "+19876543210",
    "agent_id": "3c90c3cc-0d44-4b50-8888-8dd25736052a",
    "price": "$5.0",
    "telephony_provider": "twilio",
    "rented": true
  }
]
```

#### Step 2. Use [Set Inbound Agent API](https://www.bolna.ai/docs/api-reference/inbound/agent.md) to assign a phone number for Bolna Voice AI agent.

```curl request-set-inbound-agent theme={"system"}
curl --request POST \
  --url https://api.bolna.ai/inbound/setup \
  --header 'Authorization: Bearer <token>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "3c90c3cc-0d44-4b50-8888-8dd25736052a",
  "phone_number_id": "123e4567-e89b-12d3-a456-426614174000"
}'
```

```json response-setup-inbound-agent theme={"system"}
{
  "url": "https://api.bolna.ai/inbound_call?agent_id=3c90c3cc-0d44-4b50-8888-8dd25736052a&user_id=28f9c34b-8eb0-4af5-8689-c2f6c4daec22",
  "phone_number": "+19876543210",
  "id": "3c90c3cc0d444b5088888dd25736052a"
}
```

## Next steps

Ready to start receiving inbound calls? [Configure your agent](https://www.bolna.ai/docs/agent-setup/agent-tab.md) and explore related features:

* [Make outbound calls](https://www.bolna.ai/docs/outbound/making-calls) to complement your inbound setup
* [Supported telephony providers](https://www.bolna.ai/docs/supported-telephony-providers) for integration options
* [Call transfer functions](https://www.bolna.ai/docs/tool-calling/transfer-calls.md) to route to human agents
* [Monitor call status](https://www.bolna.ai/docs/post-call/list-phone-call-status.md) in real-time

For 24/7 automated support, combine inbound calling with [guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md) and [custom prompts](https://www.bolna.ai/docs/agent-setup/agent-tab.md).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.