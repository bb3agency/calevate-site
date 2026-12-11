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

# Tavus Transport

> TavusTransport joins your Pipecat bot to the same virtual room as a Tavus avatar for conversational video sessions.

## Overview

TavusTransport enables your Pipecat bot to join the same virtual room as a Tavus avatar and human participants. The transport integrates with the Tavus platform to create conversational AI applications where a Tavus avatar provides synchronized video and audio output while your bot handles the conversation logic.

When used, the Pipecat bot connects to a Daily room alongside the Tavus avatar and user. The bot receives audio input from participants, processes it through your pipeline, and sends TTS audio to the Tavus avatar for synchronized video rendering.

> [card] [Tavus Transport API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.tavus.transport.html)
>
> Pipecat's API methods for Tavus platform integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-tavus-transport.py)
>
> Complete Tavus avatar conversation example

> [card] [Tavus API Documentation](https://docs.tavus.io/api-reference/phoenix-replica-model/create-replica)
>
> Tavus official API reference and replica creation

> [card] [Client SDK Integration](https://docs.pipecat.ai/api-reference/client/js/transports/daily.md)
>
> Connect using Pipecat Client SDK with Daily transport

## Installation

To use TavusTransport, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[tavus]"
```

## Prerequisites

### Tavus Platform Setup

Before using TavusTransport, you need:

1. **Tavus Account**: Sign up at [Tavus.io](https://tavus.io)
2. **API Key**: Generate a Tavus API key for authentication
3. **Replica ID**: Create or obtain a Tavus replica model ID
4. **Persona Configuration**: Set up a persona (optional, defaults to Pipecat TTS voice)

> [!TIP]
>
> Use `persona_id="pipecat0"` (the default) to have Tavus use your Pipecat bot's
> TTS voice instead of a Tavus persona voice.

### Required Environment Variables

* `TAVUS_API_KEY`: Your Tavus API key for authentication
* `TAVUS_REPLICA_ID`: ID of the Tavus replica model to use

## Key Features

* **Avatar Integration**: Seamlessly integrates Tavus avatars with Pipecat conversations
* **Synchronized Audio/Video**: Tavus avatar renders video synchronized with bot's TTS output
* **Multi-participant Rooms**: Supports bot, avatar, and human participants in the same session
* **Conversation Management**: Handles Tavus conversation lifecycle through API
* **Real-time Streaming**: Bidirectional audio streaming with video avatar output

## Configuration

### TavusTransport

**bot\_name** `str` *required*

The name of the Pipecat bot instance.

**session** `aiohttp.ClientSession` *required*

An aiohttp session for making async HTTP requests to the Tavus API.

**api\_key** `str` *required*

Tavus API key for authentication.

**replica\_id** `str` *required*

ID of the Tavus replica model to use for voice generation.

**persona\_id** `str` (default: pipecat0)

ID of the Tavus persona. Defaults to `"pipecat0"`, which signals Tavus to use
the TTS voice of the Pipecat bot instead of a Tavus persona voice, and to
expect audio over the `conversation.echo` app message API.

**params** `TavusParams | None` (default: None)

Transport configuration parameters.

**input\_name** `str` (default: None)

Optional name for the input transport processor.

**output\_name** `str` (default: None)

Optional name for the output transport processor.

### TavusParams

Inherits from `DailyParams` with the following defaults changed:

**audio\_in\_enabled** `bool` (default: True)

Whether to enable audio input from participants.

**audio\_out\_enabled** `bool` (default: True)

Whether to enable audio output to participants.

**microphone\_out\_enabled** `bool` (default: False)

Whether to enable microphone output track.

**audio\_out\_faster\_than\_realtime** `bool` (default: True)

Whether to send bot audio app messages as fast as possible instead of paced to
real playback time. Enabled by default: it hands Tavus a larger rendering
buffer, since TTS audio is typically generated well faster than realtime and
pacing it throttles delivery to 1x. Set to `False` when a downstream processor
(e.g. `AudioBufferProcessor`) needs bot audio to arrive at the pipeline at
roughly real time.

## Usage

TavusTransport creates a three-way conversation between your Pipecat bot, a Tavus avatar, and human participants. The transport manages the Tavus API integration and Daily room connectivity automatically.

### How the conversation flow works

When the pipeline starts, TavusTransport handles room creation behind the scenes:

1. Calls the Tavus API to create a new conversation (using your `replica_id` and `persona_id`)
2. Tavus returns a `conversation_url`, which is a Daily room URL
3. The bot automatically joins this room
4. The Tavus avatar also joins the same room
5. A human participant can join the room using the same URL

The `conversation_url` is consumed internally by the transport. To retrieve the room URL (for example, to share it with a frontend client), use the `on_connected` event handler:

```python theme={null}
@transport.event_handler("on_connected")
async def on_connected(transport, data):
    room_name = data.get("callConfig", {}).get("roomName")
    conversation_url = f"https://tavus.daily.co/{room_name}"
    logger.info(f"Conversation URL: {conversation_url}")
```

> [!TIP]
>
> For local development, set the `TAVUS_SAMPLE_ROOM_URL` environment variable to
> skip the Tavus API call and use a pre-existing Daily room URL instead.

See the [complete example](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-tavus-transport.py) for a full implementation including:

* Tavus transport configuration
* Avatar and replica setup
* Pipeline integration with TTS
* Event handling for participant management

### Facial emotion

With `PipelineParams(enable_expressive_conversation=True)`, the transport sets the replica's facial emotion from each `TTSTextFrame.delivery`, as the frame's words are heard, and sends `conversation.set_emotion` when the emotion changes. Each delivery in `TAVUS_DELIVERY_EMOTIONS` maps to a `TavusEmotion` (for example `warm` to `happiness` and `angry` to `anger`); any other delivery shows `neutral`. A delivery in the expression policy with no matching emotion is logged as a warning at startup.

## Event Handlers

TavusTransport provides event handlers for participant connection lifecycle. Register handlers using the `@event_handler` decorator on the transport instance.

### Events Summary

| Event | Description |
| - | - |
| `on_connected` | Bot connected to the room |
| `on_client_connected` | Participant (non-avatar) connected to the session |
| `on_client_disconnected` | Participant (non-avatar) disconnected from the session |

> [!NOTE]
>
> The Tavus replica participant is automatically filtered out from these events.
> Only human participant connections trigger the event handlers. The transport
> also automatically unsubscribes from the Tavus replica's microphone to prevent
> audio feedback.

### Room Lifecycle

#### on\_connected

Fired when the bot connects to the Daily room. The `data` dict contains room configuration from Daily, including `callConfig` with the `roomName` field. This is useful for constructing the conversation URL that frontend clients need to join the session.

```python theme={null}
@transport.event_handler("on_connected")
async def on_connected(transport, data):
    # Extract the room name to build the conversation URL
    room_name = data.get("callConfig", {}).get("roomName")
    conversation_url = f"https://tavus.daily.co/{room_name}"
    logger.info(f"Conversation URL: {conversation_url}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `TavusTransport` | The transport instance |
| `data` | `dict` | Join event data from Daily. Contains `callConfig` (with `roomName`), participant info, etc. |

### Connection Lifecycle

#### on\_client\_connected

Fired when a human participant connects to the session. The Tavus replica is filtered out from this event.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, participant):
    print(f"Client connected: {participant}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `TavusTransport` | The transport instance |
| `participant` | `dict` | Participant data from Daily (includes `id`, `info` with `userName`, etc.) |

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
| `transport` | `TavusTransport` | The transport instance |
| `participant` | `dict` | Participant data from Daily |

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in Pipecat
* [Client SDK Integration](https://docs.pipecat.ai/api-reference/client/js/transports/daily.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.