> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Initiate outbound calls via Vobiz with Bolna voice AI

> Configure Bolna Voice AI agents to make outbound calls through Vobiz. Learn to set up calls using the dashboard and APIs for effective outreach.

## Making outbound calls from dashboard

1. Login to the dashboard at [https://platform.bolna.ai](https://platform.bolna.ai) using your account credentials

![Bolna platform login interface showing authentication process for connecting Voice AI agent dashboard with your Vobiz account](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/outbound_vobiz_step_1.gif?s=de6327a765174a370db40d833fa48352)

Login to the Bolna Platform

2. Choose `Vobiz` as the Call provider for your agent and save it

![Vobiz provider selection in Bolna agent configuration showing call provider setup for outbound Voice AI calling](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/outbound_vobiz_step_2.gif?s=d6e37cc6b906088fc6375ad07007b386)

Choose Vobiz as the agent call provider

3. Start placing phone calls by providing the recipient phone numbers.
   Bolna will place the calls to the provided phone numbers.

![Outbound call initiation interface in Bolna showing phone number input and call placement process using Vobiz integration](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/outbound_vobiz_step_3.gif?s=9301f8eaef92574c6648da10470e5fd6)

Start placing phone calls on Bolna using Vobiz

> [!NOTE]
>
> You can place calls using your own custom Vobiz phone numbers only if you've connected your Vobiz account.
> You can read more on how to connect your Vobiz account [here](https://www.bolna.ai/docs/providers.md).

## Making outbound calls using APIs

1. Generate and save your [Bolna API Key](https://www.bolna.ai/docs/api-reference/introduction.md#how-to-generate-an-api-key)
2. Set your agent `input` and `output` tools as `vobiz` while using [`/create` Agent API](https://www.bolna.ai/docs/api-reference/agent/create)

```create-agent.json theme={"system"}
...
...
"tools_config": {
    "output": {
        "format": "wav",
        "provider": "vobiz"
    },
    "input": {
        "format": "wav",
        "provider": "vobiz"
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