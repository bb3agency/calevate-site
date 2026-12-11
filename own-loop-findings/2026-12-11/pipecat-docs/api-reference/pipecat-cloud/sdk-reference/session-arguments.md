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

# Session Arguments

> Understand the session arguments Pipecat Cloud passes to your bot entry point at session start, from the Python SDK.

When creating agents with Pipecat Cloud, your `bot()` entry point function receives different types of arguments depending on the session type. These classes represent the structure of those arguments.

> [!WARNING]
>
> These types subclass `pipecat-ai`'s runner argument types, and `pipecat-ai` is
> an optional dependency of `pipecatcloud`. Importing anything from
> `pipecatcloud.agent` without it raises an `ImportError`. Install the extra:
>
> ```bash theme={null}
> uv add "pipecatcloud[pipecat]"
> ```
>
> Agent images built on `pipecat-base` already have `pipecat-ai`; the extra
> matters when you install `pipecatcloud` yourself.

## PipecatSessionArguments

Standard Pipecat Cloud agent session arguments, used for basic sessions.

```python theme={null}
from pipecatcloud.agent import PipecatSessionArguments

def bot(args: PipecatSessionArguments):
    print(f"Session ID: {args.session_id}")
    print(f"Custom data: {args.body}")
```

### Properties

**session\_id** `Optional[str]`

The unique identifier for the current session.

**body** `Any`

The custom data passed to the agent via the session parameters.

## DailySessionArguments

Arguments for sessions that involve Daily WebRTC rooms for voice/video interaction.

```python theme={null}
from pipecat.runner.types import DailyRunnerArguments

def bot(args: DailyRunnerArguments):
    print(f"Session ID: {args.session_id}")
    print(f"Daily room URL: {args.room_url}")
    print(f"Daily token: {args.token}")
    print(f"Custom data: {args.body}")
```

### Properties

**session\_id** `Optional[str]`

The unique identifier for the current session.

**room\_url** `str`

The URL for the Daily room.

**token** `str | None`

The authentication token for the Daily room.

**body** `Any`

The custom data passed to the agent via the session parameters.

## WebSocketSessionArguments

Arguments for sessions that use WebSocket connections for real-time communication.

```python theme={null}
from pipecat.runner.types import WebSocketRunnerArguments

async def bot(args: WebSocketRunnerArguments):
    print(f"Session ID: {args.session_id}")
    await args.websocket.send_text("Hello from the agent!")
```

### Properties

**session\_id** `Optional[str]`

The unique identifier for the current session.

**websocket** `WebSocket`

The FastAPI WebSocket connection used to communicate with the client.

## SmallWebRTCSessionArguments

Session arguments for an agent using `SmallWebRTCTransport`.

```python theme={null}
from pipecatcloud.agent import SmallWebRTCSessionArguments

async def bot(args: SmallWebRTCSessionArguments):
    print(f"Session ID: {args.session_id}")
```

Subclasses `pipecat-ai`'s `SmallWebRTCRunnerArguments`, so it carries that
type's fields alongside `session_id`.

## MOQSessionArguments

Session arguments for a [Media over QUIC](https://docs.pipecat.ai/pipecat-cloud/guides/moq.md) session,
which the agent's transport uses to dial the relay in its region.

```python theme={null}
from pipecatcloud.agent import MOQSessionArguments

async def bot(args: MOQSessionArguments):
    print(f"Session ID: {args.session_id}")
    print(f"Namespace: {args.namespace}")
```

Subclasses `pipecat-ai`'s `MOQRunnerArguments`, so `create_transport` takes its
`"moq"` entry for it. MoQ on Pipecat Cloud needs `pipecat-ai[moq]` 1.13.0 or
newer. With a `pipecat-ai` older than 1.12.0, `MOQSessionArguments` doesn't
exist and importing it raises `ImportError`.

### Properties

**session\_id** `Optional[str]`

The unique identifier for the current session.

**relay\_url** `str | None`

The relay URL the bot dials, with the session's credential in its query
string. It is kept out of the object's `repr`; keep it out of your logs too.

**namespace** `str`

Scopes the session: the bot publishes under `<namespace>/<participant_id>`
and subscribes to `<namespace>/<peer_id>`.

**participant\_id** `str`

The bot's participant ID, `response` on Pipecat Cloud.

**peer\_id** `str`

The browser's participant ID, `request` on Pipecat Cloud.

**body** `Any`

The custom data passed to the agent via the session parameters.

## SessionArguments

The base type the others share. It contributes `session_id` and serves as a
marker, so you can annotate a handler that accepts any session type:

```python theme={null}
from pipecatcloud.agent import SessionArguments

def log_session(args: SessionArguments):
    print(f"Session ID: {args.session_id}")
```

> [!NOTE]
>
> Every concrete type above lists its `pipecat-ai` runner base *first* and
> `SessionArguments` second. That ordering is what lets `pipecat-ai`'s own
> `session_id` win once it defines one, so don't reorder the bases if you
> subclass these yourself.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.