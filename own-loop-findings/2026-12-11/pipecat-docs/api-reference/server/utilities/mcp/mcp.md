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

# MCPClient

> MCPClient connects Pipecat bots to MCP (Model Context Protocol) servers and registers their tools with your LLM.

## Overview

MCP is an open standard for enabling AI agents to interact with external data and tools. `MCPClient` provides a way to access and call tools via MCP. For example, instead of writing bespoke function call implementations for an external API, you may use an MCP server that provides a bridge to the API. *Be aware there may be security implications.* See [MCP documentation](https://github.com/modelcontextprotocol) for more details.

The client maintains a persistent connection to the MCP server. The connection opens automatically on the first call to `tools()` and closes at pipeline teardown:

```python theme={null}
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.mcp_service import MCPClient

mcp = MCPClient(server_params=...)
context = LLMContext(messages=[...], tools=await mcp.tools())
```

You can also scope the client with `async with MCPClient(...)` or call `start()` and `close()` explicitly.

## Installation

To use `MCPClient`, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[mcp]"
```

`MCPClient` requires MCP SDK 2.x (2.1.1 or later).

You may also need to set environment variables as required by the specific MCP server to which you are connecting.

## Configuration

### Constructor Parameters

You can connect to your MCP server via Stdio, SSE, or Streamable HTTP transport. See [here](https://modelcontextprotocol.io/docs/concepts/transports#built-in-transport-types) for more documentation on MCP transports.

**server\_params** `StdioServerParameters | SseServerParameters | StreamableHttpParameters` *required*

Connection parameters for the MCP server. Must be one of:

* `StdioServerParameters` (from `mcp`): Connects to a local MCP server process via stdio.

```python theme={null}
from mcp import StdioServerParameters

StdioServerParameters(
    command="python",       # Executable
    args=["server.py"],     # Optional command line arguments
    env=None,               # Optional environment variables
)
```

* `SseServerParameters` (from `mcp.client.session_group`): Connects to a remote MCP server via Server-Sent Events.

```python theme={null}
from mcp.client.session_group import SseServerParameters

SseServerParameters(
    url="https://your.mcp.server/sse",  # Server URL
    headers=None,                        # Optional HTTP headers
    timeout=5,                           # Connection timeout in seconds
    sse_read_timeout=300,                # SSE read timeout in seconds
)
```

* `StreamableHttpParameters` (from `mcp.client.session_group`): Connects to a remote MCP server via Streamable HTTP.

```python theme={null}
from mcp.client.session_group import StreamableHttpParameters

StreamableHttpParameters(
    url="https://your.mcp.server/mcp/",  # Server URL
    headers=None,                         # Optional HTTP headers
    timeout=5,                            # Connection timeout in seconds
    sse_read_timeout=300,                 # SSE read timeout in seconds
    terminate_on_close=True,              # Terminate session on close
)
```

**tools\_filter** `List[str] | None` (default: None)

Optional list of tool names to register. If `None`, all tools from the MCP
server are registered. Use this to limit which tools are exposed to the LLM.

**tools\_output\_filters** `Dict[str, Callable] | None` (default: None)

Optional dictionary mapping tool names to filter functions that post-process tool outputs. Each filter function receives the raw tool output and returns the processed output. The filter's return value is delivered to the LLM as-is, whatever its type, including an empty string. If the filter raises, the LLM receives an error message instead.

```python theme={null}
mcp = MCPClient(
    server_params=server_params,
    tools_output_filters={
        "search": lambda result: result[:500],  # Truncate long results
    },
)
```

**tools\_arguments** `Dict[str, Dict[str, Any]] | None` (default: None)

Optional dictionary mapping tool names to fixed arguments that are merged into every call of that tool. Use this for arguments the LLM shouldn't choose — a fixed search mode, an account ID, or a caller-supplied filter. Fixed arguments override any model-supplied values and are hidden from the schema the LLM sees.

```python theme={null}
mcp = MCPClient(
    server_params=server_params,
    tools_arguments={
        "search": {"mode": "realtime"},  # LLM only sees search(query=...), server gets search(query=..., mode="realtime")
    },
)
```

### Input Parameters

See more information regarding server params [here](https://github.com/modelcontextprotocol/python-sdk?tab=readme-ov-file#writing-mcp-clients).

## Usage Examples

### MCP Stdio Transport

```python theme={null}
import shutil

from mcp import StdioServerParameters
from pipecat.services.mcp_service import MCPClient

# Initialize an LLM
llm = ...

# Initialize MCPClient with server parameters
mcp = MCPClient(
    server_params=StdioServerParameters(
        command=shutil.which("npx"),
        args=["-y", "@name/mcp-server-name@latest"],
        env={"ENV_API_KEY": "<env_api_key>"},
    )
)

# Create context with developer message and tools
context = LLMContext(
    messages=[
        {
            "role": "developer",
            "content": "You are a helpful assistant in a voice conversation. You have access to MCP tools. Keep responses concise."
        }
    ],
    tools=await mcp.tools()
)
```

### MCP SSE Transport

```python theme={null}
from mcp.client.session_group import SseServerParameters
from pipecat.services.mcp_service import MCPClient

# Initialize an LLM
llm = ...

# Initialize MCPClient with SSE server parameters
mcp = MCPClient(
    server_params=SseServerParameters(
        url="https://your.mcp.server/sse",
    )
)

# Create context with developer message and tools
context = LLMContext(
    messages=[
        {
            "role": "developer",
            "content": "You are a helpful assistant in a voice conversation. You have access to MCP tools. Keep responses concise."
        }
    ],
    tools=await mcp.tools()
)
```

### MCP Streamable HTTP Transport

```python theme={null}
import os

from mcp.client.session_group import StreamableHttpParameters
from pipecat.services.mcp_service import MCPClient

# Initialize an LLM
llm = ...

# Initialize MCPClient with Streamable HTTP parameters
mcp = MCPClient(
    server_params=StreamableHttpParameters(
        url="https://api.githubcopilot.com/mcp/",
        headers={"Authorization": f"Bearer {os.getenv('GITHUB_PERSONAL_ACCESS_TOKEN')}"},
    )
)

# Create context with tools
context = LLMContext(tools=await mcp.tools())
```

### Tools for LLMs with Construction-Time Tool Parameters

Some LLM services (e.g. Gemini Live) require tools to be passed at construction time. The `tools()` method returns a `ToolsSchema` with handlers already attached, so you can pass it directly to the LLM constructor.

```python theme={null}
from mcp.client.session_group import StreamableHttpParameters
from pipecat.services.mcp_service import MCPClient

# Initialize MCPClient
mcp = MCPClient(
    server_params=StreamableHttpParameters(
        url="https://api.githubcopilot.com/mcp/",
        headers={"Authorization": f"Bearer {os.getenv('GITHUB_PERSONAL_ACCESS_TOKEN')}"},
    )
)

# Get tools schema (handlers are attached automatically)
tools = await mcp.tools()

# Create LLM with tools
llm = GeminiLiveLLMService(
    api_key=os.getenv("GOOGLE_API_KEY"),
    system_instruction="You are a helpful assistant.",
    tools=tools,
)
```

### Multiple MCP Servers

You can combine tools from multiple MCP servers by merging their `ToolsSchema` objects.

```python theme={null}
from mcp import StdioServerParameters
from mcp.client.session_group import StreamableHttpParameters
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.services.mcp_service import MCPClient

# Initialize an LLM
llm = ...

# Set up multiple MCP clients
server_a = MCPClient(
    server_params=StdioServerParameters(
        command=shutil.which("npx"),
        args=["-y", "mcp-server-a"],
        env={"API_KEY": os.getenv("SERVER_A_API_KEY")},
    )
)
server_b = MCPClient(
    server_params=StreamableHttpParameters(
        url="https://api.githubcopilot.com/mcp/",
        headers={"Authorization": f"Bearer {os.getenv('GITHUB_PERSONAL_ACCESS_TOKEN')}"},
    )
)

# Get tools from each server
tools_a = await server_a.tools()
tools_b = await server_b.tools()

# Merge tools into a single schema
all_tools = ToolsSchema(
    standard_tools=tools_a.standard_tools + tools_b.standard_tools
)

# Create context with combined tools
context = LLMContext(tools=all_tools)
```

## Methods

**tools** `async method`

Gets the available MCP tools with handlers attached, ready for LLM
auto-registration. Starts the server connection if needed. The connection
closes automatically at pipeline teardown. This is the recommended way to use
MCP tools — pass the result to `LLMContext(tools=...)` and the handlers
register automatically.

```python theme={null}
async def tools(self) -> ToolsSchema
```

**start** `async method`

Opens a persistent connection to the MCP server and initializes the session.
The session is reused for all subsequent tool calls until `close()` is called.
Idempotent, and called automatically by `tools()`. Can also be used via async
context manager instead of calling this directly.

```python theme={null}
async def start(self) -> None
```

**close** `async method`

Closes the persistent MCP connection. Called automatically at pipeline
teardown once the client's tools have been registered with an LLM service.
Call it directly only to release the connection earlier (e.g. on client
disconnect). Safe to call multiple times, without having called `start()`, and
from a different task than the one that called `start()`.

```python theme={null}
async def close(self) -> None
```

**register\_tools** `async method`

**Deprecated since 1.8.0.** Use `tools()` instead. Discovers available tools
from the active session, converts their schemas to Pipecat format, and
registers them with the LLM service. Will be removed in 2.0.0.

```python theme={null}
async def register_tools(self, llm: LLMService | LLMSwitcher) -> ToolsSchema
```

**get\_tools\_schema** `async method`

**Deprecated since 1.8.0.** Use `tools()` instead. Discovers available tools
from the active session and converts their schemas to Pipecat format. Will be
removed in 2.0.0.

```python theme={null}
async def get_tools_schema(self) -> ToolsSchema
```

**register\_tools\_schema** `async method`

**Deprecated since 1.8.0.** Use `tools()` instead. Registers a previously
obtained `ToolsSchema` with an LLM service. Will be removed in 2.0.0.

```python theme={null}
async def register_tools_schema(self, tools_schema: ToolsSchema, llm: LLMService | LLMSwitcher) -> None
```

## Additional documentation

> [!NOTE]
>
> See [MCP's docs](https://github.com/modelcontextprotocol/python-sdk) for MCP
> related updates.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.