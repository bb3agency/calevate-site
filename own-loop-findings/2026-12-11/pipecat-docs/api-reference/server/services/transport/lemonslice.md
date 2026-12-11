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

# LemonSlice Transport

> LemonSliceTransport joins your Pipecat bot to a room with a LemonSlice avatar, layered on the Daily transport.

## Overview

`LemonSliceTransport` enables your Pipecat bot to join the same virtual room as a LemonSlice avatar and human participants. The transport integrates with the [LemonSlice](https://lemonslice.com/) platform to add interactive AI-powered video avatars to Daily rooms. The service handles bidirectional audio streaming, avatar animations, voice activity detection, and conversation interruptions to deliver engaging conversational AI experiences with lifelike visual presence.

When used, the Pipecat bot connects to a Daily room alongside the LemonSlice avatar and user. The bot receives audio input from participants, processes it through your pipeline, and sends TTS audio to the LemonSlice avatar for synchronized video rendering.

## Transport architecture

`LemonSliceTransport` always uses Daily as the underlying WebRTC transport. There is no standalone WebRTC variant. The avatar joins a Daily room, either one you supply via `daily_room_url` or one LemonSlice provisions for you.

**Embedding in a custom UI:** Daily Prebuilt is not required. Use [`@pipecat-ai/client-js`](https://docs.pipecat.ai/api-reference/client/js/overview) or [`@pipecat-ai/client-react`](https://docs.pipecat.ai/api-reference/client/react/overview) to connect to the session and render the avatar participant's video track inside your own modal or component. The Pipecat bot, the LemonSlice avatar, and your custom UI all connect to the same Daily room.

**Combining with other LLM services (e.g. Bedrock AgentCore):** the avatar transport is independent of your LLM choice. Any LLM service that fits in a Pipecat pipeline can drive a `LemonSliceTransport` bot.

> [card] [LemonSliceTransport API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.lemonslice.html)
>
> Pipecat's API methods for LemonSlice video integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-lemonslice-transport.py)
>
> Complete example with interactive avatar

> [card] [LemonSlice Platform](https://lemonslice.com/)
>
> Access interactive avatars and API keys

## Installation

To use LemonSlice services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[lemonslice]"
```

## Prerequisites

### LemonSlice Account Setup

Before using LemonSlice video services, you need:

1. **LemonSlice Account**: Sign up at [LemonSlice Platform](https://lemonslice.com/)
2. **API Key**: Generate an API key from your account dashboard
3. **Avatar Selection**: Choose from available interactive avatars, provide an agent image URL, or upload a local image

### Required Environment Variables

* `LEMONSLICE_API_KEY`: Your LemonSlice API key for authentication

## Configuration

### LemonSliceTransport

**bot\_name** `str` *required*

The name of the Pipecat bot instance.

**session** `aiohttp.ClientSession` *required*

An aiohttp session for making async HTTP requests to the LemonSlice API.

**api\_key** `str` *required*

LemonSlice API key for authentication.

**session\_request** `LemonSliceNewSessionRequest` *required*

Session creation parameters. Exactly one of `agent_id`, `agent_image_url`, or
`agent_image` must be provided. See
[LemonSliceNewSessionRequest](#lemonslicenewsessionrequest) below.

**params** `LemonSliceParams | None` (default: None)

Transport configuration parameters. See [LemonSliceParams](#lemonsliceparams)
below.

**input\_name** `str` (default: None)

Optional name for the input transport processor.

**output\_name** `str` (default: None)

Optional name for the output transport processor.

### LemonSliceNewSessionRequest

Configuration for creating a new LemonSlice session.

**agent\_image\_url** `str` (default: None)

URL to an agent image. Provide exactly one of `agent_image_url`, `agent_id`,
or `agent_image`.

**agent\_id** `str` (default: None)

ID of a LemonSlice agent. Provide exactly one of `agent_image_url`,
`agent_id`, or `agent_image`.

**agent\_image** `PIL.Image.Image` (default: None)

PIL image uploaded as the agent image. Provide exactly one of
`agent_image_url`, `agent_id`, or `agent_image`.

**agent\_prompt** `str` (default: None)

A high-level system prompt that subtly influences the avatar's movements,
expressions, and emotional demeanor.

**idle\_timeout** `int` (default: None)

Idle timeout in seconds for the session.

**audio\_sample\_rate** `int` (default: 24000)

Sample rate in Hz the avatar captures and plays back audio at. One of `16000`,
`22050`, `24000`, `44100`, or `48000`.

**model** `str` (default: None)

The LemonSlice model to run the avatar on. Uses the default model when unset.

**daily\_room\_url** `str` (default: None)

Daily room URL to use for the session. If not provided, LemonSlice will create
a new room.

**daily\_token** `str` (default: None)

Daily token passed to LemonSlice for authenticating with the room. The Pipecat
bot joins the room without a token, so it can't join a room that requires one.

**lemonslice\_properties** `dict` (default: None)

Additional connection properties to pass to the LemonSlice session.

**api\_url** `str` (default: None)

Override the LemonSlice API URL endpoint.

### LemonSliceParams

Inherits from `DailyParams` (which inherits from `TransportParams`) with the
following defaults:

**audio\_in\_enabled** `bool` (default: True)

Whether to enable audio input from participants.

**audio\_out\_enabled** `bool` (default: True)

Whether to enable audio output to participants.

**microphone\_out\_enabled** `bool` (default: False)

Whether to enable microphone output track.

## Usage

LemonSliceTransport creates a three-way conversation between your Pipecat bot, a
LemonSlice avatar, and human participants. The transport manages the LemonSlice
API session and Daily room connectivity automatically.

See the
[complete example](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-lemonslice-transport.py)
for a full implementation including:

* LemonSlice transport configuration with API key and session setup
* Avatar selection and configuration
* Pipeline integration with TTS
* Event handling for participant management

## Event Handlers

LemonSliceTransport provides event handlers for participant connection
lifecycle. Register handlers using the `@event_handler` decorator on the
transport instance.

### Events Summary

| Event | Description |
| - | - |
| `on_client_connected` | Participant (non-avatar) connected to the session |
| `on_client_disconnected` | Participant (non-avatar) disconnected from the session |
| `on_avatar_connected` | LemonSlice avatar connected to the session |
| `on_avatar_disconnected` | LemonSlice avatar disconnected from the session |

> [!NOTE]
>
> The `on_client_connected` and `on_client_disconnected` events are only
> triggered for human participants. The LemonSlice avatar triggers separate
> `on_avatar_connected` and `on_avatar_disconnected` events.

### Connection Lifecycle

#### on\_client\_connected

Fired when a human participant connects to the session. The LemonSlice avatar is
filtered out from this event.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, participant):
    print(f"Client connected: {participant}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `LemonSliceTransport` | The transport instance |
| `participant` | `Mapping[str, Any]` | The participant data |

#### on\_client\_disconnected

Fired when a human participant disconnects from the session.

```python theme={null}
@transport.event_handler("on_client_disconnected")
async def on_client_disconnected(transport, participant):
    print(f"Client disconnected: {participant}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `LemonSliceTransport` | The transport instance |
| `participant` | `Mapping[str, Any]` | The participant data |

#### on\_avatar\_connected

Fired when the LemonSlice avatar connects to the session.

```python theme={null}
@transport.event_handler("on_avatar_connected")
async def on_avatar_connected(transport, participant):
    print(f"Avatar connected: {participant}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `LemonSliceTransport` | The transport instance |
| `participant` | `Mapping[str, Any]` | The participant data |

#### on\_avatar\_disconnected

Fired when the LemonSlice avatar disconnects from the session.

```python theme={null}
@transport.event_handler("on_avatar_disconnected")
async def on_avatar_disconnected(transport, participant, reason):
    print(f"Avatar disconnected: {participant}, reason: {reason}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `LemonSliceTransport` | The transport instance |
| `participant` | `Mapping[str, Any]` | The participant data |
| `reason` | `str` | The reason for the disconnection |

## Notes

* LemonSlice uses Daily as the underlying transport layer, so all Daily features
  and configuration options are available through the inherited `DailyParams`.
* The transport automatically manages interruptions and sends appropriate control
  messages (`interrupt`, `response_started`, `response_finished`) to the
  LemonSlice session.
* The LemonSlice avatar's microphone is automatically muted to prevent audio
  feedback loops.

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in
  Pipecat
* [DailyTransport](https://docs.pipecat.ai/api-reference/server/services/transport/daily.md) - Underlying Daily transport
  documentation
* [TransportParams](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md) - Base transport
  parameters


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.