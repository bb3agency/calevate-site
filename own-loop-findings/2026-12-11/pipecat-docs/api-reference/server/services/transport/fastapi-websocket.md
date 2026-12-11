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

# FastAPI WebSocket Transport

> FastAPIWebsocketTransport serves Pipecat sessions over WebSockets in FastAPI apps, pairing with telephony FrameSerializers.

## Overview

`FastAPIWebsocketTransport` provides WebSocket support for FastAPI web applications, enabling real-time audio communication over WebSocket connections. It's primarily designed for telephony integrations with providers like Twilio, Telnyx, and Plivo, supporting bidirectional audio streams with configurable serializers.

> [!WARNING]
>
> FastAPIWebsocketTransport is best suited for telephony applications and server-side WebSocket integrations.
>
> For general client/server applications, we recommend using WebRTC-based transports for more robust network and media handling.

> [card] [FastAPI WebSocket API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.websocket.fastapi.html)
>
> Pipecat's API methods for FastAPI WebSocket integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot)
>
> Complete Twilio telephony integration example

> [card] [FastAPI Documentation](https://fastapi.tiangolo.com/advanced/websockets/)
>
> Official FastAPI WebSocket documentation

> [card] [Telephony Serializers](https://docs.pipecat.ai/api-reference/server/services/serializers/introduction.md)
>
> Learn about supported FrameSerializers for telephony providers

## Installation

To use FastAPIWebsocketTransport, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[websocket]"
```

## Prerequisites

### FastAPI Application Setup

Before using FastAPIWebsocketTransport, you need:

1. **FastAPI Application**: Set up a FastAPI web application
2. **WebSocket Endpoint**: Configure WebSocket routes for real-time communication
3. **Telephony Provider**: Set up integration with Twilio, Telnyx, or Plivo
4. **Frame Serializers**: Configure appropriate serializers for your telephony provider

### Configuration Options

* **Serializer Selection**: Choose frame serializer based on telephony provider
* **Audio Parameters**: Configure sample rates and audio formats
* **Connection Management**: Handle WebSocket lifecycle and reconnections

### Key Features

* **Telephony Integration**: Optimized for Twilio, Telnyx, and Plivo WebSocket streams
* **Frame Serialization**: Built-in support for telephony provider audio formats
* **FastAPI Integration**: Seamless WebSocket handling within FastAPI applications
* **Bidirectional Audio**: Real-time audio streaming in both directions

## Configuration

### FastAPIWebsocketTransport

**websocket** `WebSocket` *required*

The FastAPI WebSocket connection instance, already accepted with `await
    websocket.accept()`.

**params** `FastAPIWebsocketParams` *required*

Transport configuration parameters.

**input\_name** `str` (default: None)

Optional name for the input transport processor.

**output\_name** `str` (default: None)

Optional name for the output transport processor.

### FastAPIWebsocketParams

Inherits from `TransportParams` with additional WebSocket-specific parameters.

**add\_wav\_header** `bool` (default: False)

Whether to add WAV headers to outgoing audio frames.

**serializer** `FrameSerializer` (default: None)

Frame serializer for encoding/decoding WebSocket messages. Use a telephony
serializer (e.g., `TwilioFrameSerializer`, `TelnyxFrameSerializer`) for
provider-specific audio formats. Without a serializer, the transport drops
incoming messages and sends nothing.

**session\_timeout** `int` (default: None)

Session timeout in seconds. When set, triggers `on_session_timeout` if the
session exceeds this duration. The transport doesn't close the connection
itself, so end the session in your handler. `None` disables the timeout.

**fixed\_audio\_packet\_size** `int` (default: None)

Optional fixed-size packetization for raw PCM audio payloads. Useful when the
remote WebSocket media endpoint requires strict audio framing (e.g., 640 bytes
for 20ms at 16kHz PCM16 mono).

**ws\_close\_timeout** `float` (default: 0.5)

Maximum time, in seconds, to wait for the WebSocket close handshake during
disconnect. Prevents a dead or half-closed peer (e.g., a telephony call
already torn down on the provider's side) from stalling pipeline shutdown on
the ASGI server's close-handshake timeout. Increase it for high-latency peers
that need longer to complete a graceful close.

**allowed\_origins** `list[str]` (default: \[])

List of allowed origins for WebSocket connections. Empty list allows all
origins. When set, connections with a missing or disallowed `Origin` header
are rejected before the WebSocket handshake completes. Defaults to
`PIPECAT_ALLOWED_ORIGINS` environment variable (comma-separated).

## Usage

FastAPIWebsocketTransport integrates with your FastAPI application to handle telephony WebSocket connections. It works with telephony frame serializers to process audio streams from phone calls.

> [!NOTE]
>
> The transport constructor raises `ValueError` if `params.allowed_origins` is
> set and the connection's `Origin` header is missing or not in the allowed
> list. The caller is responsible for closing the WebSocket in that case.

See the [complete example](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot) for a full implementation including:

* FastAPI WebSocket endpoint configuration
* Telephony provider integration setup
* Frame serializer configuration
* Audio processing pipeline integration

## Event Handlers

FastAPIWebsocketTransport provides event handlers for client connection lifecycle and session management. Register handlers using the `@event_handler` decorator on the transport instance.

### Events Summary

| Event | Description |
| - | - |
| `on_client_connected` | Client WebSocket connected |
| `on_client_disconnected` | Client WebSocket disconnected |
| `on_session_timeout` | Session timed out |

### Connection Lifecycle

#### on\_client\_connected

Fired when the transport starts, once the pipeline is running on the connected WebSocket.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, websocket):
    print("Client connected")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `FastAPIWebsocketTransport` | The transport instance |
| `websocket` | `WebSocket` | The FastAPI WebSocket connection object |

#### on\_client\_disconnected

Fired when the client disconnects from the WebSocket. Not fired when the transport closes the connection itself, such as on `EndFrame` or `CancelFrame`.

```python theme={null}
@transport.event_handler("on_client_disconnected")
async def on_client_disconnected(transport, websocket):
    print("Client disconnected")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `FastAPIWebsocketTransport` | The transport instance |
| `websocket` | `WebSocket` | The FastAPI WebSocket connection object |

#### on\_session\_timeout

Fired when a session exceeds the configured `session_timeout` duration. Only fires if `session_timeout` is set in the params.

```python theme={null}
@transport.event_handler("on_session_timeout")
async def on_session_timeout(transport, websocket):
    print("Session timed out")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `FastAPIWebsocketTransport` | The transport instance |
| `websocket` | `WebSocket` | The FastAPI WebSocket connection object |

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in Pipecat
* [Serializers](https://docs.pipecat.ai/api-reference/server/services/serializers/introduction.md) - Frame serializers for telephony providers


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.