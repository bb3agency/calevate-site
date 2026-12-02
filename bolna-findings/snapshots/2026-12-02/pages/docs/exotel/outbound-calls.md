> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Make outbound calls with Exotel and Bolna

> Set up & run outbound calling campaigns in India with Bolna Voice AI on Exotel. Follow this step-by-step guide for dashboard setup and seamless API integration.

## Launching outbound calls through the Bolna dashboard

### Step 1: Access your Bolna platform account

Navigate to [https://platform.bolna.ai](https://platform.bolna.ai) and authenticate using your registered account credentials.

![Bolna platform login interface showing authentication process for connecting Voice AI agent dashboard with your Exotel account](https://mintcdn.com/bolna-54a2d4fe/BtSsoIcVmoT1Eun6/images/outbound_exotel_step_1.gif?s=ddd3d133b2291eda399c897765a0568b)

Login to the Bolna Platform

### Step 2: Configure Exotel as your telephony provider

Within your agent configuration settings, select `Exotel` from the available call provider options. This designation tells Bolna to route all outbound calls through Exotel's telephony infrastructure.

![Exotel provider selection in Bolna agent configuration showing call provider setup for outbound Voice AI calling](https://mintcdn.com/bolna-54a2d4fe/BtSsoIcVmoT1Eun6/images/outbound_exotel_step_2.gif?s=a744dc324c625f3044004e2800e5dffb)

Choose Exotel as the agent call provider

### Step 3: Initiate calls to your target recipients

Enter the phone numbers of your intended call recipients in the designated input field. Bolna will automatically initiate calls through your Exotel connection, engaging with each recipient using the voice agents you've configured.

![Outbound call initiation interface in Bolna showing phone number input and call placement process using Exotel integration](https://mintcdn.com/bolna-54a2d4fe/BtSsoIcVmoT1Eun6/images/outbound_exotel_step_3.gif?s=c5a811b5b33dc9e1c313956fd7113618)

Start placing phone calls on Bolna using Exotel

> [!NOTE]
>
> To utilize your own dedicated Exotel phone numbers for outbound calling, you must first establish a connection between your Exotel account and Bolna. Detailed instructions for linking your Exotel account are available in the [providers configuration guide](https://www.bolna.ai/docs/exotel/connect-provider.md).

## Programmatic outbound calling using Bolna APIs

For developers building custom applications or integrating voice AI into existing systems, Bolna provides comprehensive REST APIs for programmatic call management.

### Step 1: Obtain your API authentication key

1. Generate and save your [Bolna API Key](https://www.bolna.ai/docs/api-reference/introduction.md#how-to-generate-an-api-key)

### Step 2: Configure agent with Exotel provider

When creating or updating your Bolna agent through the [`/create` Agent API](https://www.bolna.ai/docs/api-reference/agent/create), specify `exotel` as both the input and output provider within your tools configuration.

```create-agent.json theme={"system"}
...
...
"tools_config": {
    "output": {
        "format": "wav",
        "provider": "exotel"
    },
    "input": {
        "format": "wav",
        "provider": "exotel"
    },
    "synthesizer": {...},
    "llm_agent": {...},
    "transcriber": {...},
    "api_tools": {...}
}
...
...
```

### Step 3: Trigger outbound calls programmatically

Execute the [`/call` API endpoint](https://www.bolna.ai/docs/api-reference/calls/make) to initiate outbound calls to your target recipients. Include your agent ID and the recipient's phone number in E.164 international format. The API will return a call ID that you can use to track call status and retrieve conversation analytics.

```call.json theme={"system"}

curl --request POST \
  --url https://api.bolna.ai/call \
  --header 'Authorization: <authorization>' \
  --header 'Content-Type: application/json' \
  --data '{
  "agent_id": "fd3d9b56-0742-4a39-aaac-50dec1f37d00",
  "recipient_phone_number": "+919876543210"
}'
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.