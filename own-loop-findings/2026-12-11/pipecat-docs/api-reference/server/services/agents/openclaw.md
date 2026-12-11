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

# OpenClaw Gateway

> Drive an OpenClaw coding agent from a pipeline with OpenClawGatewayService: start, steer, and abort agent runs.

## Overview

`OpenClawGatewayService` turns OpenClaw Gateway traffic into frames, and frames into Gateway calls. The Gateway is the websocket an OpenClaw agent publishes for other programs to drive it, so a pipeline can start a run, redirect it while it's going, and stop it.

An agent run is not a spoken turn. It can take minutes and it answers in prose, so the service deliberately reads and writes **no conversational frames** — what a run should sound like belongs to whatever wraps it. The usual shape is a voice loop that answers the user itself and forwards real work to the agent, so asking for something that takes ten minutes doesn't cost you the conversation for ten minutes.

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/openclaw-agent)
>
> Voice loop with an OpenClaw agent behind it

## Installation

No extra required — the service is part of the base install.

```bash theme={null}
uv add pipecat-ai
```

## Prerequisites

A running OpenClaw agent with its Gateway enabled. `openclaw gateway status` reports which port it's on and whether it's running.

```bash theme={null}
export OPENCLAW_TOKEN=your_gateway_token
export OPENCLAW_GATEWAY_URL=ws://127.0.0.1:18789   # optional
export OPENCLAW_SESSION_KEY=agent:main:main        # optional
```

The token is `gateway.auth.token` in `~/.openclaw/openclaw.json`.

> [!WARNING]
>
> The token is required even on loopback. Without a shared secret the Gateway
> asks for a paired device identity instead and refuses the connection with
> `NOT_PAIRED`.

> [!NOTE]
>
> A NemoClaw sandbox prints its own token with `nemoclaw <sandbox> gateway-token   --quiet` and republishes the Gateway on port 18790, so a bot running outside
> the sandbox points `OPENCLAW_GATEWAY_URL` at that port.

## Configuration

**url** `str` (default: ws\://127.0.0.1:18789)

The Gateway websocket, or the port a NemoClaw sandbox republishes it on.

**token** `str | None` (default: None)

The Gateway's shared token. Required even on loopback.

**password** `str | None` (default: None)

Gateway password, for a deployment that uses one instead of a token.

**session\_key** `str` (default: agent:main:main)

Which OpenClaw session to run in.

**connect\_timeout** `float` (default: 15.0)

Seconds to wait for the handshake.

**request\_timeout** `float` (default: 30.0)

Seconds to wait for a Gateway method to answer.

**run\_timeout** `float` (default: 300.0)

Seconds the agent is given to finish a run.

**scopes** `list[str] | None` (default: None)

Handshake scopes.

**role** `str` (default: operator)

Handshake role.

**max\_message\_size** `int` (default: 26214400)

Largest websocket frame to accept, in bytes. Defaults to 25 MB.

**reconnect\_on\_error** `bool` (default: True)

Whether to reconnect after the socket fails.

**reconnect\_backoff\_min\_wait** `float` (default: 4.0)

Minimum time, in seconds, to wait between reconnection attempts.

**reconnect\_backoff\_max\_wait** `float` (default: 10.0)

Maximum time, in seconds, to wait between reconnection attempts.

**ws\_close\_timeout** `float` (default: 2.0)

Maximum time, in seconds, to wait for the Gateway to acknowledge the closing
handshake before dropping the connection.

**ws\_send\_timeout** `float | None` (default: 5.0)

Maximum time, in seconds, a single send may wait on a Gateway that has stopped
reading before the connection is dropped. `None` waits indefinitely.

## Properties

### client

```python theme={null}
service.client -> OpenClawGatewayClient
```

The underlying Gateway client, which can also be used on its own without a pipeline.

## Frames

**Sent to the service:**

| Frame | Fields | Effect |
| - | - | - |
| `OpenClawSendFrame` | `message`, `session_key` (optional) | Starts a run |
| `OpenClawSteerFrame` | `message` | Redirects the run in flight |
| `OpenClawAbortFrame` | `reason` (optional) | Stops the run in flight |

**Pushed by the service:**

| Frame | Fields | Meaning |
| - | - | - |
| `OpenClawStartedFrame` | `run_id` | The Gateway accepted a run |
| `OpenClawTextFrame` | `text`, `run_id` | A chunk of the run's answer |
| `OpenClawEndFrame` | `run_id`, `status`, `text` | The run ended, and how |

`status` is `"completed"`, `"cancelled"`, or `"failed"`.

```python theme={null}
from pipecat.services.openclaw.frames import OpenClawSendFrame

await worker.queue_frame(OpenClawSendFrame(message="Add a test for the parser"))
```

## Usage

```python theme={null}
import os

from pipecat.services.openclaw.gateway import OpenClawGatewayService

openclaw = OpenClawGatewayService(token=os.getenv("OPENCLAW_TOKEN"))

pipeline = Pipeline([
    # ... the voice loop ...
    openclaw,
])
```

## Notes

* **One run at a time**: a session runs one turn at a time, so a send arriving while a run is live stops that run first.
* **Paired frames**: every `OpenClawStartedFrame` is followed by exactly one `OpenClawEndFrame`, whatever the outcome.
* **Connects during setup**: the Gateway connection is established in `setup()`, before frames start flowing, rather than on the `StartFrame`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.