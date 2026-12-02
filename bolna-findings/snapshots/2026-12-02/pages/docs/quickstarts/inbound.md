> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Inbound quickstart

> Point a phone number at a Bolna agent so it answers incoming calls — list your numbers, link an agent, and test the call in a few minutes.

The [API Quickstart](https://www.bolna.ai/docs/quickstarts/api.md) covers *outbound* calls. This guide does the mirror image: make an agent **answer** calls. You'll link one of your phone numbers to an agent so every inbound call is picked up automatically.

> [!NOTE]
>
> You need a phone number on your account first. Buy one from the [dashboard](https://platform.bolna.ai) or via `POST /phone-numbers/buy`, or bring your own through a [SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview). Indian numbers also require [compliance](https://www.bolna.ai/docs/compliance-application/introduction).
>
> Numbers on a SIP trunk are not listed by `/phone-numbers/all` and are not linked with `/inbound/setup`. Assign an agent to them with [`PATCH /trunk/numbers/{number_id}`](https://www.bolna.ai/docs/api-reference/trunks/assign_agent) instead, as shown in [Receive calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/inbound-calls.md).

## Prerequisites

* A Bolna API key (`export BOLNA_API_KEY="bn-xxxx"`)
* An `agent_id` to answer calls (create one via the [API Quickstart](https://www.bolna.ai/docs/quickstarts/api.md) or the dashboard)
* At least one phone number on your account

> [!TIP]
>
> For inbound, give the agent an *inbound-appropriate* welcome message — e.g. "Thanks for calling Acme, how can I help?" — rather than an outbound opener.

**1. Find your phone number's ID**

The link call needs the number's `id`, not the number itself. List your numbers:

```bash curl theme={"system"}
curl https://api.bolna.ai/phone-numbers/all \
  -H "Authorization: Bearer $BOLNA_API_KEY"
```

```python Python theme={"system"}
import os, urllib.request, json
req = urllib.request.Request(
    "https://api.bolna.ai/phone-numbers/all",
    headers={"Authorization": f"Bearer {os.environ['BOLNA_API_KEY']}"},
)
for n in json.load(urllib.request.urlopen(req)):
    print(n["phone_number"], n["id"], n["telephony_provider"])
```

```json Response (array) theme={"system"}
[
  {
    "id": "3c90c3cc0d444b5088888dd25736052a",
    "phone_number": "+19876543210",
    "telephony_provider": "twilio",
    "agent_id": null
  }
]
```

Copy the `id` of the number you want to use.

**2. Link the agent to the number**

Associate your agent with the phone number. After this, inbound calls to that number are answered by the agent.

```bash curl theme={"system"}
curl https://api.bolna.ai/inbound/setup \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_id": "YOUR_AGENT_ID",
    "phone_number_id": "3c90c3cc0d444b5088888dd25736052a"
  }'
```

```python Python theme={"system"}
import os, urllib.request, json
body = json.dumps({
    "agent_id": os.environ["BOLNA_AGENT_ID"],
    "phone_number_id": "3c90c3cc0d444b5088888dd25736052a",
}).encode()
req = urllib.request.Request(
    "https://api.bolna.ai/inbound/setup",
    data=body,
    headers={"Authorization": f"Bearer {os.environ['BOLNA_API_KEY']}",
             "Content-Type": "application/json"},
)
print(json.load(urllib.request.urlopen(req)))
```

```json Response theme={"system"}
{
  "url": "https://api.bolna.ai/inbound_call?agent_id=…&user_id=…",
  "phone_number": "+19876543210",
  "id": "3c90c3cc0d444b5088888dd25736052a"
}
```

**3. Call the number**

Dial the number from any phone — your agent answers with its welcome message and starts the conversation. After the call, retrieve the transcript exactly like outbound: poll [`GET /executions/{id}`](https://www.bolna.ai/docs/api-reference/executions/get_execution) or use a [webhook](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks).

## Optional: IVR routing

For Plivo numbers you can add an `ivr_config` to the same `POST /inbound/setup` request to play a menu and route callers to different agents (by department, language, etc.). See [IVR for Inbound Calls](https://www.bolna.ai/docs/inbound/ivr.md).

## Unlink a number

To stop an agent from answering a number, call [`POST /inbound/unlink`](https://www.bolna.ai/docs/api-reference/inbound/unlink) with the phone number ID.

## Run the setup as a script

The dependency-free helper script automates listing numbers and linking the agent:

```bash theme={"system"}
export BOLNA_API_KEY="bn-xxxx"
export BOLNA_AGENT_ID="your-agent-id"
python3 bolna_inbound_setup.py          # auto-pick your first number
python3 bolna_inbound_setup.py --list   # just list numbers
python3 bolna_inbound_setup.py --dry-run
```

## Next steps

> [card] [Identify callers](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md)
>
> Match incoming numbers to your CRM and preload customer data.

> [card] [Inbound settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md)
>
> Spam prevention, caller matching, and call limits.

> [card] [IVR menus](https://www.bolna.ai/docs/inbound/ivr.md)
>
> Route callers to different agents with a keypad menu.

> [card] [Bring your own SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview)
>
> Use your existing carrier numbers for inbound.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.