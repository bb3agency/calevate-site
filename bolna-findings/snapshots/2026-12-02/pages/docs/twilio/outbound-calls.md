> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Make outbound calls via Twilio with Bolna voice AI

> Set up Bolna Voice AI agents to place outbound calls through Twilio. Learn dashboard configurations and API methods for efficient call management.

## Making outbound calls from dashboard

1. Login to the dashboard at [https://platform.bolna.ai](https://platform.bolna.ai) using your account credentials

![Bolna platform login interface showing authentication process for accessing Voice AI agents with Twilio](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/outbound_twilio_step_1.gif?s=b10c3b9a30fbb39d976468346f11c7ad)

Login to the Bolna Platform

2. Choose `Twilio` as the Call provider for your agent and save it

![Twilio provider selection in Bolna configuration showing call provider setup for outbound callings with Bolna Voice AI agents](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/outbound_twilio_step_2.gif?s=4008391e69c5b34f0abafea99d76ac28)

Choose Twilio as the agent call provider

3. Start placing phone calls by providing the recipient phone numbers.
   Bolna will place the calls to the provided phone numbers.

![Outbound call initiation interface in Bolna showing phone number input and call placement process using Twilio integration](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/outbound_twilio_step_3.gif?s=5c651cd80372b39497bcdc2f0e066946)

Start placing phone calls on Bolna using Twilio

> [!NOTE]
>
> You can place calls using your own custom Twilio phone numbers only if you've connected your Twilio account.
> You can read more on how to connect your Twilio account [here](https://www.bolna.ai/docs/providers.md).

## Making outbound calls using APIs

1. Generate and save your [Bolna API Key](https://www.bolna.ai/docs/api-reference/introduction.md#how-to-generate-an-api-key)
2. Set your agent `input` and `output` tools as `twilio` while using [`/create` Agent API](https://www.bolna.ai/docs/api-reference/agent/create)

```create-agent.json theme={"system"}
...
...
"tools_config": {
    "output": {
        "format": "wav",
        "provider": "twilio"
    },
    "input": {
        "format": "wav",
        "provider": "twilio"
    },
    "synthesizer": {...},
    "llm_agent": {...},
    "transcriber": {...},
    "api_tools": {...}
}
...
...
```

3. Use [`/call` API](https://www.bolna.ai/docs/api-reference/calls/make) to place the call to the agent

```call.json theme={"system"}

curl --request POST \
  --url https://api.bolna.ai/call \
  --header 'Authorization: <authorization>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+10123456789"
}'
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.