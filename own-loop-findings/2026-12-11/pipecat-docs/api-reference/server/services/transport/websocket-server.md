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

# WebSocket Transports

> SingleClientWebsocketServerTransport and WebsocketClientTransport connect Pipecat to clients over plain WebSockets for real-time audio.

## Overview

WebSocket transports provide both client and server WebSocket implementations for real-time bidirectional communication. These transports support audio streaming, frame serialization, and connection management, making them ideal for prototyping and lightweight client-server applications where WebRTC might be overkill.

> [!WARNING]
>
> WebSocket transports are best suited for prototyping and controlled network environments.
>
> For production client-server applications, we recommend WebRTC-based transports for more robust network handling, NAT traversal, and media optimization.

> [card] [WebSocket Client API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.websocket.client.html)
>
> Client transport methods and configuration

> [card] [WebSocket Server API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.websocket.server.html)
>
> Server transport methods and configuration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/websocket)
>
> Complete client and server WebSocket examples

> [card] [WebSocket Protocol](https://developer.mozilla.org/en-US/docs/Web/API/WebSockets_API)
>
> WebSocket protocol documentation and guides

## Installation

To use WebSocket transports, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[websocket]"
```

## Prerequisites

### WebSocket Application Setup

Before using WebSocket transports, you need:

1. **Server Implementation**: Set up WebSocket server using your preferred framework
2. **Client Implementation**: Configure WebSocket client for browser or application use
3. **Audio Configuration**: Set up audio streaming parameters and formats
4. **Connection Management**: Handle WebSocket lifecycle and error recovery

### Configuration Options

* **Transport Type**: Choose between client or server WebSocket transport
* **Audio Parameters**: Configure sample rates, channels, and audio formats
* **Frame Serialization**: Set up custom frame serializers if needed

### Key Features

* **Bidirectional Communication**: Real-time audio and data streaming
* **Simple Protocol**: Lightweight WebSocket-based communication
* **Flexible Serialization**: Support for custom frame formats and audio codecs
* **Cross-Platform**: Works with any WebSocket-compatible client or server

## Configuration

### SingleClientWebsocketServerTransport

> [!WARNING]
>
> `WebsocketServerTransport` and `WebsocketServerParams` are deprecated since
> v1.4.0 and will be removed in 2.0.0. They remain as aliases for
> `SingleClientWebsocketServerTransport` and
> `SingleClientWebsocketServerParams`, whose names say what they do: the server
> accepts a single client connection.

**params** `SingleClientWebsocketServerParams` *required*

Transport configuration parameters.

**host** `str` (default: localhost)

Host address to bind the WebSocket server to.

**port** `int` (default: 8765)

Port number to bind the WebSocket server to.

**input\_name** `str` (default: None)

Optional name for the input transport processor.

**output\_name** `str` (default: None)

Optional name for the output transport processor.

### SingleClientWebsocketServerParams

Inherits from `TransportParams` with additional WebSocket-specific parameters.

**add\_wav\_header** `bool` (default: False)

Whether to add WAV headers to outgoing audio frames.

**serializer** `FrameSerializer` (default: None)

Frame serializer for encoding/decoding WebSocket messages. There is no
fallback: without a serializer, incoming messages are ignored and nothing is
sent to the client.

**session\_timeout** `int` (default: None)

Timeout in seconds for client sessions. When set, triggers
`on_session_timeout` if the session exceeds this duration. `None` disables the
timeout. Only the first client connection after the transport is created is
timed.

**allowed\_origins** `list[str]` (default: \[])

List of allowed origins for WebSocket connections. Empty list allows all
origins. When set, connections with a missing or disallowed `Origin` header
are rejected before the WebSocket handshake completes. Defaults to
`PIPECAT_ALLOWED_ORIGINS` environment variable (comma-separated).

### WebsocketClientTransport

The transport connects to `uri` when the pipeline starts, with a 10-second
timeout. A timeout is logged as an error and the pipeline runs without a
connection.

**uri** `str` *required*

The WebSocket URI to connect to.

**params** `WebsocketClientParams | None` (default: None)

Client transport configuration parameters. `None` uses
`WebsocketClientParams()`.

### WebsocketClientParams

Inherits from `TransportParams` with additional WebSocket-specific parameters.

**add\_wav\_header** `bool` (default: True)

Whether to add WAV headers to outgoing audio frames.

**additional\_headers** `dict[str, str]` (default: None)

Optional additional HTTP headers to include in the WebSocket handshake.

**serializer** `FrameSerializer` (default: None)

Frame serializer for encoding/decoding WebSocket messages. `None` uses
`ProtobufFrameSerializer()`.

## Usage

WebSocket transports provide simple client-server communication for audio streaming and real-time interaction. They are ideal for prototyping and controlled network environments.

See the [complete examples](https://github.com/pipecat-ai/pipecat-examples/tree/main/websocket) for full implementations including:

* WebSocket server setup and configuration
* Client-side WebSocket integration
* Audio streaming and frame handling
* Connection management and error recovery

## Event Handlers

WebSocket transports provide event handlers for client connection lifecycle and session management. Register handlers using the `@event_handler` decorator on the transport instance.

### SingleClientWebsocketServerTransport Events

#### Events Summary

| Event | Description |
| - | - |
| `on_client_connected` | Client WebSocket connected |
| `on_client_disconnected` | Client WebSocket disconnected |
| `on_session_timeout` | Session timed out |
| `on_websocket_ready` | WebSocket server is ready to accept connections |

#### on\_client\_connected

Fired when a client connects to the WebSocket server.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, websocket):
    print("Client connected")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `SingleClientWebsocketServerTransport` | The transport instance |
| `websocket` | `ServerConnection` | The WebSocket connection object |

#### on\_client\_disconnected

Fired when a client disconnects from the WebSocket server.

```python theme={null}
@transport.event_handler("on_client_disconnected")
async def on_client_disconnected(transport, websocket):
    print("Client disconnected")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `SingleClientWebsocketServerTransport` | The transport instance |
| `websocket` | `ServerConnection` | The WebSocket connection object |

#### on\_session\_timeout

Fired when a client session exceeds the configured `session_timeout` duration. Only fires if `session_timeout` is set in the params. The transport doesn't close the connection or end the pipeline itself.

```python theme={null}
@transport.event_handler("on_session_timeout")
async def on_session_timeout(transport, websocket):
    print("Session timed out")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `SingleClientWebsocketServerTransport` | The transport instance |
| `websocket` | `ServerConnection` | The WebSocket connection object |

#### on\_websocket\_ready

Fired when the WebSocket server has started and is ready to accept client connections.

```python theme={null}
@transport.event_handler("on_websocket_ready")
async def on_websocket_ready(transport):
    print("WebSocket server ready")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `SingleClientWebsocketServerTransport` | The transport instance |

### WebsocketClientTransport Events

#### Events Summary

| Event | Description |
| - | - |
| `on_connected` | Connected to WebSocket server |
| `on_disconnected` | Server closed the connection, or it dropped. Doesn't fire when the pipeline closes it. |

```python theme={null}
@transport.event_handler("on_connected")
async def on_connected(transport, websocket):
    print("Connected to server")

@transport.event_handler("on_disconnected")
async def on_disconnected(transport, websocket):
    print("Disconnected from server")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `WebsocketClientTransport` | The transport instance |
| `websocket` | `ClientConnection` | The WebSocket connection object |

> [!NOTE]
>
> The WebSocket server only supports one client connection at a time. While a
> client is connected, a new connection is closed with code 1013 and the
> existing client is kept.

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in Pipecat


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.