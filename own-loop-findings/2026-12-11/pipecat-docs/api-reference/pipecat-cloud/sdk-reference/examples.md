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

# Examples

> Common Pipecat Cloud Python SDK patterns: starting an agent session, and writing bot() entry points for Daily, WebSocket and MoQ.

This page provides examples of common tasks with the Pipecat Cloud Python SDK.

## Starting an Agent Session

This example shows how to start a session with various configurations:

```python theme={null}
import asyncio

from pipecatcloud.exception import AgentStartError
from pipecatcloud.session import Session, SessionParams


async def main():
    try:
        # Create session object
        session = Session(
            agent_name="my-first-agent",
            api_key=API_KEY,  # Replace with your actual API key
            params=SessionParams(
                use_daily=True,  # Optional: Creates a Daily room
                daily_room_properties={"start_video_off": False},
                data={"key": "value"},
            ),
        )

        # Start the session
        response = await session.start()

        # Get Daily room URL
        daily_url = f"{response['dailyRoom']}?t={response['dailyToken']}"
        print(f"Join Daily room: {daily_url}")

    except AgentStartError as e:
        print(f"Error starting agent: {e}")
    except Exception as e:
        print(f"Unexpected error: {e}")


# Run the async function
if __name__ == "__main__":
    asyncio.run(main())
```

> [!NOTE]
>
> The bot entry-point examples below import from `pipecat.runner.types`, which
> `pipecatcloud` treats as an optional dependency. Outside an agent image,
> install it with `uv add "pipecatcloud[pipecat]"`.

## Building a Bot Entry Point with Daily Arguments

```python theme={null}
from loguru import logger
from pipecat.runner.types import DailyRunnerArguments

async def bot(args: DailyRunnerArguments):
    """Main bot entry point compatible with the FastAPI route handler.

    Args:
        room_url: The Daily room URL
        token: The Daily room token
        body: The configuration object from the request body
    """
    logger.info(f"Bot process initialized {args.room_url} {args.token}")

    try:
        await main(args.room_url, args.token)
        logger.info("Bot process completed")
    except Exception as e:
        logger.exception(f"Error in bot process: {str(e)}")
        raise
```

## Building a Bot Entry Point with WebSocket Arguments

```python theme={null}
from loguru import logger
from pipecat.runner.types import WebSocketRunnerArguments

async def bot(args: WebSocketRunnerArguments):
    """Main bot entry point for WebSocket connections.

    Args:
        ws: The WebSocket connection
    """
    logger.info("WebSocket bot process initialized")

    try:
        await main(args.websocket)
        logger.info("WebSocket bot process completed")
    except Exception as e:
        logger.exception(f"Error in WebSocket bot process: {str(e)}")
        raise
```

## Building a Bot Entry Point with MoQ Arguments

Needs `pipecat-ai[moq]` 1.13.0 or newer; see [Media over QUIC](https://docs.pipecat.ai/pipecat-cloud/guides/moq.md).

```python theme={null}
from loguru import logger
from pipecat.runner.utils import create_transport
from pipecat.transports.moq.transport import MOQParams
from pipecatcloud.agent import MOQSessionArguments

async def bot(args: MOQSessionArguments):
    """Main bot entry point for Media over QUIC (MoQ) sessions.

    Args:
        args: The session's relay URL, namespace and participant IDs
    """
    logger.info(f"MoQ bot process initialized for session {args.session_id}")

    try:
        transport = await create_transport(
            args,
            {"moq": lambda: MOQParams(audio_in_enabled=True, audio_out_enabled=True)},
        )
        await main(transport, args.body)
        logger.info("MoQ bot process completed")
    except Exception as e:
        logger.exception(f"Error in MoQ bot process: {str(e)}")
        raise
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.