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

# HeyGen Transport

> HeyGenTransport joins your Pipecat bot to the same virtual room as a HeyGen avatar for interactive avatar sessions.

## Overview

`HeyGenTransport` enables your Pipecat bot to join the same virtual room as a HeyGen avatar and human participants. The transport integrates with the HeyGen [LiveAvatar](https://www.liveavatar.com/) platform to create interactive AI-powered video avatars that respond naturally in real-time conversations. The service handles bidirectional audio/video streaming, avatar animations, voice activity detection, and conversation interruptions to deliver engaging conversational AI experiences with lifelike visual presence.

When used, the Pipecat bot connects to a LiveKit room alongside the HeyGen avatar and user. The bot receives audio input from participants, processes it through your pipeline, and sends TTS audio to the HeyGen avatar for synchronized video rendering.

> [card] [HeyGen Trasnport API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.heygen.html)
>
> Pipecat's API methods for HeyGen video integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-heygen-transport.py)
>
> Complete example with interactive avatar

> [card] [HeyGen Documentation](https://docs.liveavatar.com/)
>
> Official HeyGen API documentation and guides

> [card] [HeyGen Platform](https://www.liveavatar.com/)
>
> Access interactive avatars and API keys

## Installation

To use HeyGen services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[heygen]"
```

## Prerequisites

### HeyGen Account Setup

Before using HeyGen video services, you need:

1. **HeyGen Account**: Sign up at [HeyGen Platform](https://app.liveavatar.com/signin)
2. **API Key**: Generate an API key from your account dashboard
3. **Avatar Selection**: Choose from available interactive avatars
4. **Streaming Setup**: Configure real-time avatar streaming capabilities

### Required Environment Variables

* `HEYGEN_LIVE_AVATAR_API_KEY`: Your HeyGen LiveAvatar API key for authentication

## Configuration

### HeyGenTransport

**session** `aiohttp.ClientSession` *required*

An aiohttp session for making async HTTP requests to the HeyGen API.

**api\_key** `str` *required*

HeyGen API key for authentication.

**params** `HeyGenParams | None` (default: None)

Transport configuration parameters.

**input\_name** `str` (default: None)

Optional name for the input transport processor.

**output\_name** `str` (default: None)

Optional name for the output transport processor.

**session\_request** `LiveAvatarNewSessionRequest | NewSessionRequest` (default: None)

Configuration for the HeyGen session, including avatar selection and settings.
See [LiveAvatar video
settings](https://docs.pipecat.ai/api-reference/server/services/video/heygen.md#liveavatar-video-settings)
for encoding and quality options.

**service\_type** `ServiceType` (default: None)

Service type for the avatar session: `ServiceType.LIVE_AVATAR` or
`ServiceType.INTERACTIVE_AVATAR`. `None` uses
`ServiceType.INTERACTIVE_AVATAR`, so set `ServiceType.LIVE_AVATAR` to use a
LiveAvatar API key.

### HeyGenParams

Inherits from `TransportParams` with the following defaults changed:

**audio\_in\_enabled** `bool` (default: True)

Whether to enable audio input from participants.

**audio\_out\_enabled** `bool` (default: True)

Whether to enable audio output to participants.

## Usage

HeyGenTransport creates a three-way conversation between your Pipecat bot, a HeyGen avatar, and human participants. The transport manages the HeyGen API session and room connectivity automatically.

See the [complete example](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-heygen-transport.py) for a full implementation including:

* HeyGen transport configuration with API key and session setup
* Avatar selection and streaming configuration
* Pipeline integration with TTS
* Event handling for participant management

## Event Handlers

HeyGenTransport provides event handlers for participant connection lifecycle. Register handlers using the `@event_handler` decorator on the transport instance.

### Events Summary

| Event | Description |
| - | - |
| `on_connected` | Bot connected to the LiveKit room |
| `on_client_connected` | Participant (non-avatar) connected to the session |
| `on_client_disconnected` | Participant (non-avatar) disconnected from the session |

> [!NOTE]
>
> The HeyGen avatar participant is automatically filtered out from these events.
> Only human participant connections trigger the event handlers.

### Room Lifecycle

#### on\_connected

Fired when the bot connects to the LiveKit room.

```python theme={null}
@transport.event_handler("on_connected")
async def on_connected(transport):
    print("Bot connected to LiveKit room")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `HeyGenTransport` | The transport instance |

### Connection Lifecycle

#### on\_client\_connected

Fired when a human participant connects to the session. The HeyGen avatar is filtered out from this event.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, participant):
    print(f"Client connected: {participant}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `HeyGenTransport` | The transport instance |
| `participant` | `str` | The participant identifier |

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
| `transport` | `HeyGenTransport` | The transport instance |
| `participant` | `str` | The participant identifier |

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in Pipecat


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.