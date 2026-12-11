---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# Pipecat Cloud Generic WebSocket

> Connect any WebSocket client to Pipecat Cloud agents: telephony providers, server-to-server links, or custom integrations.

The generic WebSocket endpoint is a protocol-agnostic way to connect a WebSocket client to your Pipecat Cloud agent. Unlike the provider-specific endpoints (`/ws/twilio`, `/ws/plivo`, etc.), it imposes no protocol requirements. Messages are relayed directly between the client and your bot without validation or transformation.

## When to Use

* **Telephony providers**: Connect any telephony provider that supports WebSocket audio streaming.
* **Server-to-server integrations**: Connect your own backend or a third-party platform over WebSocket.
* **Custom WebSocket clients**: Any client that can establish a WebSocket connection.

> [!NOTE]
>
> **Web and mobile clients**: Browsers and mobile apps can connect via
> WebSocket, but we recommend WebRTC instead. WebRTC handles varying network
> conditions, media quality, and reconnect behavior better than raw WebSocket.
> See the [Daily WebRTC guide](https://docs.pipecat.ai/pipecat-cloud/guides/daily-webrtc.md) or the
> SmallWebRTC [client SDKs](https://docs.pipecat.ai/api-reference/client/js/overview.md) for recommended
> web and mobile options.

## Endpoint

```
wss://{region}.api.pipecat.daily.co/ws/generic/{agentName}.{organizationName}
```

The service host (`{agentName}.{organizationName}`) can also be provided as a query parameter:

```
wss://{region}.api.pipecat.daily.co/ws/generic?serviceHost={agentName}.{organizationName}
```

## Authentication

The generic endpoint supports optional HMAC token authentication, controlled by the `websocket_auth` setting on your agent. See the [WebSocket Authentication guide](https://docs.pipecat.ai/pipecat-cloud/guides/websocket-authentication.md) for details on how to configure and use token authentication.

When `websocket_auth` is set to `none`, clients can connect directly without a token:

```bash theme={null}
wscat -c "wss://us-west.api.pipecat.daily.co/ws/generic/my-agent.my-org"
```

## Message Format

The generic endpoint supports both text and binary WebSocket frames. Your bot receives messages exactly as sent by the client — no protocol-specific parsing or transformation is applied.

Your bot code is responsible for handling the client's message format. Use the appropriate [serializer](https://docs.pipecat.ai/api-reference/server/services/serializers/introduction.md) for your client's protocol, or implement custom message handling for non-standard clients.

## Passing parameters to the bot

You can pass arbitrary JSON to your bot at session start via a `?body=` query parameter on the WebSocket URL. The value must be base64-encoded JSON, URL-encoded when you add it to the URL: base64 can contain `+`, which a query string reads as a space. In Python, `urllib.parse.urlencode` does this; in JavaScript, `URLSearchParams` or `encodeURIComponent`. Your bot receives the decoded original through `args.body` — the same way it works for the `daily`, `webrtc` and `moq` transports. See [Passing data](https://docs.pipecat.ai/pipecat-cloud/fundamentals/active-sessions.md#passing-data) for examples in your bot code.

How you assemble the URL depends on your service's `websocket_auth` setting.

### With `websocket_auth = "token"`

The `/start` call returns your body base64-encoded as a convenience, alongside the token and `wsUrl`. URL-encode it and add it to the URL when you connect. If `wsUrl` already has a query string, for example because you attach the token as a query parameter, add `body` with `&` rather than a second `?`:

```python theme={null}
from urllib.parse import urlencode, urlsplit

import requests
import websockets

resp = requests.post(
    "https://api.pipecat.daily.co/v1/public/my-agent/start",
    headers={"Authorization": "Bearer pk_your_public_key"},
    json={"transport": "websocket", "body": {"caller_id": "abc123", "greeting": "こんにちは"}},
).json()

ws_url = resp["wsUrl"]
if resp.get("body"):
    # This body's base64 contains "+", which urlencode sends as %2B.
    separator = "&" if urlsplit(ws_url).query else "?"
    ws_url = f"{ws_url}{separator}{urlencode({'body': resp['body']})}"

async with websockets.connect(
    ws_url,
    additional_headers={"Authorization": f"Bearer {resp['token']}"},
) as ws:
    ...
```

### With `websocket_auth = "none"`

There's no `/start` call in this mode — base64-encode the JSON yourself and connect directly to the WebSocket endpoint:

```python theme={null}
import base64
import json
from urllib.parse import urlencode

import websockets

body = {"caller_id": "abc123", "greeting": "こんにちは"}
encoded = base64.b64encode(json.dumps(body, ensure_ascii=False).encode()).decode()
url = f"wss://us-west.api.pipecat.daily.co/ws/generic/my-agent.my-org?{urlencode({'body': encoded})}"

async with websockets.connect(url) as ws:
    ...
```

> [!NOTE]
>
> Maximum body size is **4 KB of JSON**, measured before base64 and URL-encoding. That is smaller than the 1 MB cap for the `daily`, `webrtc` and `moq` transports because the body travels as a URL query parameter on the WebSocket upgrade, which is bounded by the receiving server's URL-length limit. The same cap applies whether the body is encoded by `/start` or by your own client code.
>
> A long body made mostly of certain non-ASCII characters, such as half-width katakana or full-width letters, can encode longer than an agent accepts. The connection then closes with code `1009` and a reason stating the length the agent accepts. Redeploying the agent on pipecat-base 0.1.14 or later raises that length to cover the whole cap.
>
> Including a `body` on a `/start` call against a service that has `websocket_auth = "none"` is rejected with `400 Bad Request` — the `/start` body-encoding convenience is only available for token-authed services. Encode the body yourself instead.

## When a session cannot start

If your agent's instance pool is full, the WebSocket connection is closed with code `1011` and the reason `Concurrency limit reached`. This matches the `429` [`PCC-AGENT-AT-CAPACITY`](https://docs.pipecat.ai/pipecat-cloud/fundamentals/error-codes#pcc-agent-at-capacity) error from `/start`. A new connection works once a session ends or you raise your capacity.

If Pipecat Cloud can't accept the session for a short time, the connection is closed with code `1013` and the reason `Service temporarily unavailable`. Your client can retry the connection.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.