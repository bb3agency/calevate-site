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

# Starting Pipecat Cloud Sessions

> Start on-demand Pipecat Cloud agent sessions: how sessions are created per request and scaled by your deployment configuration.

Once you have made a successful deployment, you can start on-demand sessions to begin interacting with your agent.

An active session is a running instance of your agent code that connects with you or your end-users.
Sessions are created in response to a request and scaled up or down based on your deployment configuration (see [Scaling](https://docs.pipecat.ai/pipecat-cloud/fundamentals/scaling.md)).

> [!NOTE]
>
> You must have an active billing account to start sessions. Usage is billed for
> the duration of each session, please refer to
> [pricing](https://www.daily.co/pricing/pipecat-cloud) for more information.

Starting active sessions can be achieved programmatically via the REST API and Python library or directly via the CLI.

## Running an agent

Requests to start an agent requires passing a [public API key](https://docs.pipecat.ai/pipecat-cloud/fundamentals/accounts-and-organizations.md#api-keys). Keys are used to ensure that only authorized users or apps can start sessions and can be cycled or revoked at any time.

### Development pattern

A typical application will start a session in response to a user request (via a web UI, mobile app, phone call or other client). Pipecat Cloud takes care of your session infrastructure and scaling, so you can focus on building your application logic.

Developers should:

1. Provide a secure endpoint to receive requests that keeps your API key secret

2. Pass any required data to the agent when starting a session (such as pipeline configuration, transport session data, etc.)

3. Handle any errors that may occur during the start process

### Using REST

The Pipecat Cloud REST API provides an endpoint to start a session with your agent over HTTP:

```bash cURL theme={null}
curl --location --request POST 'https://api.pipecat.daily.co/v1/public/{agent_name}/start' \
  --header 'Authorization: Bearer PUBLIC_API_KEY' \
  --header 'Content-Type: application/json' \
  --data-raw '{
    "createDailyRoom": true,
    "body": {"custom": "data"}
  }'
```

```python Python theme={null}
endpoint = "https://api.pipecat.daily.co/v1/public/{service}/start"
agent_name = "my-first-agent"
api_key = "pk_..."

async with aiohttp.ClientSession() as session:
    response = await session.post(
        f"{endpoint.format(service=agent_name)}",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "createDailyRoom": True,  # Creates a Daily room
            "body": {"custom": "data"}  # Data to pass to your agent
        }
    )
```

> [!TIP]
>
> `createDailyRoom: true` makes Pipecat Cloud create a Daily room and hand it to
> the bot. To start a bot in a Daily room you **already created**, pass the room
> URL and token in `body` instead — see [Joining an existing Daily
> room](https://docs.pipecat.ai/pipecat-cloud/guides/daily-webrtc.md#joining-an-existing-daily-room).

### Using Python

The Pipecat Cloud Python library (`uv add pipecatcloud`) provides helper methods to start a session with your agent:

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

### Using the CLI

To start an agent via the command line interface:

```shell theme={null}
pipecat cloud project start my-first-agent --api-key pk_...
```

You can select and use a default API key for the agent start command:

```shell theme={null}
pipecat cloud organizations keys use
```

The command lists the organization's keys and prompts you to pick one, so it needs an interactive terminal. See the [CLI reference](https://docs.pipecat.ai/api-reference/cli/cloud/project.md#start) for more information.

## Passing data

Most agents will require some initial data, such pipeline configuration, transport session credentials, etc.

For sensitive data, we recommend using [secrets](https://docs.pipecat.ai/pipecat-cloud/fundamentals/secrets.md) to store and access your data securely.

You pass a data blob through to the start request (please note that the data must be JSON-serializable):

```bash theme={null}
pipecat cloud project start my-first-agent --data '{"room": "my-room"}'

# or from a file
pipecat cloud project start my-first-agent --data "$(cat data.json)"
```

Data passed to your session can be accessed in your agent code via the `bot()` method, which receives session arguments:

> [tab] Standard Session
>
> ```python theme={null}
> # bot.py
> from pipecat.runner.types import RunnerArguments
>
> async def bot(args: RunnerArguments):
>     # Access the session ID
>     logger.info(f"Session started with ID: {args.session_id}")
>
>     # Access the custom data passed to the session
>     logger.info(f"Session data: {args.body}")
>
>     # ...
> ```

> [tab] Daily Voice Session
>
> ```python theme={null}
> # bot.py for voice agent
> from loguru import logger
> from pipecat.runner.types import DailyRunnerArguments
>
> async def bot(args: DailyRunnerArguments):
>     """Main bot entry point compatible with the FastAPI route handler.
>
>     Args:
>         room_url: The Daily room URL
>         token: The Daily room token
>         body: The configuration object from the request body
>     """
>     logger.info(f"Bot process initialized {args.room_url} {args.token}")
>     logger.info(f"Custom data: {args.body}")
>     logger.info(f"Session ID: {args.session_id}")
>
>     try:
>         await main(args.room_url, args.token)
>         logger.info("Bot process completed")
>     except Exception as e:
>         logger.exception(f"Error in bot process: {str(e)}")
>         raise
> ```

> [tab] WebSocket Session
>
> ```python theme={null}
> # bot.py for WebSocket agent
> from loguru import logger
> from pipecat.runner.types import WebSocketRunnerArguments
>
> async def bot(args: WebSocketRunnerArguments):
>     """Main bot entry point for WebSocket connections.
>
>     Args:
>         ws: The WebSocket connection
>     """
>     logger.info("WebSocket bot process initialized")
>     logger.info(f"Custom data: {args.body}")
>     logger.info(f"Session ID: {args.session_id}")
>
>     try:
>         await main(args.websocket)
>         logger.info("WebSocket bot process completed")
>     except Exception as e:
>         logger.exception(f"Error in WebSocket bot process: {str(e)}")
>         raise
> ```

For more advanced data requirements, your application should run its own data fetching logic before a session request is made.

If you require your agent to fetch it's own data, be mindful of any blocking requests that could slow down the start process.

### Size limits

The maximum body size depends on the transport:

* `transport: "daily"`, `"webrtc"` or `"moq"` — **1 MB of JSON**
* `transport: "websocket"` — **4 KB of JSON**

Requests exceeding the per-transport limit are rejected with `413 Payload Too Large` before any bot is started.

> [!NOTE]
>
> For `transport: "websocket"`, the smaller 4 KB cap reflects the URL length constraint on the WebSocket upgrade — the body travels as a base64-encoded `?body=` query parameter that your client URL-encodes and appends to the returned `wsUrl`. The 4 KB is measured on the JSON, before either encoding. See [Passing parameters to the bot](https://docs.pipecat.ai/pipecat-cloud/guides/generic-websocket.md#passing-parameters-to-the-bot) for the client-side construction.
>
> Having `/start` encode the body for you also requires the service to be deployed with `websocket_auth = "token"` (see [WebSocket Authentication](https://docs.pipecat.ai/pipecat-cloud/guides/websocket-authentication.md)). A `/start` call with a `body` and `websocket_auth = "none"` is rejected with `400 Bad Request`.

## Agent capacity

Deployments have an upper limit for the number of sessions that can be started concurrently.
This helps developers implement cost control and workload management and can be adjusted per deployment.

Each agent instance runs a single session at a time (one bot per instance, regardless of the [compute profile](https://docs.pipecat.ai/pipecat-cloud/fundamentals/scaling.md#instances) you choose). This means your total concurrency equals your instance-pool capacity: to run more sessions at once, you raise the pool size, not the per-instance load.

See [Scaling](https://docs.pipecat.ai/pipecat-cloud/fundamentals/scaling.md) for more on how the pool grows, and [Capacity Planning](https://docs.pipecat.ai/pipecat-cloud/guides/capacity-planning.md) for sizing warm and reserved capacity.

> [!WARNING]
>
> If you don't set `max-agents`, a deployment can run **10 active sessions** at
> once. The most you can set `max-agents` or `min-agents` to is 50, except in
> self-hosted regions, which have no cap. If you require more capacity, fill out
> the [concurrency increase request
> form](https://docs.google.com/forms/d/e/1FAIpQLSffPYOsJQ_FWun5wh7dHCLbbaSrEjiRCPnfdBe_KefdGWaDqQ/viewform).
> You can also reach us at [help@daily.co](mailto:help@daily.co) or via
> [Discord](https://discord.gg/dailyco).

Developers are responsible for handling capacity errors when starting sessions. When your instance pool is at capacity, the start request will fail with a `429` status and the code [`PCC-AGENT-AT-CAPACITY`](./error-codes#pcc-agent-at-capacity). Sessions on the generic WebSocket endpoint are closed with code `1011` instead (see [Generic WebSocket](https://docs.pipecat.ai/pipecat-cloud/guides/generic-websocket.md#when-a-session-cannot-start)).

Here is a simple example of how to handle a capacity error:

```bash REST theme={null}
curl --location --request POST 'https://api.pipecat.daily.co/v1/public/{agent_name}/start' \
--header 'Authorization: Bearer PUBLIC_API_KEY' \
--header 'Content-Type: application/json' \
--data-raw '{}'

>> {
>>	"error": "Service maximum instances reached",
>>	"code": "PCC-AGENT-AT-CAPACITY"
>> }
```

```python Python theme={null}
from pipecatcloud import Session, SessionParams
from pipecatcloud.exception import AgentStartError

try:
    session = Session(
        agent_name="my-first-agent",
        api_key="pk_...",
        params=SessionParams(
            use_daily=False,
            data={}
        )
    )
except AgentStartError as e:
    # This will catch capacity errors and other start failures
    print(f"Error starting agent: {e}")
except Exception as e:
    print(f"Unexpected error: {e}")
```

A `429` with the message `Rate limit exceeded. Please try again later.` is a different error. It means you sent too many requests to the Pipecat Cloud API in a short time, not that your instance pool is full. Wait a moment and try again.

## Logging and monitoring

Session observability can be accessed via the [Dashboard ](https://pipecat.daily.co) or from the CLI.

### Active sessions

To view active sessions via the CLI:

```shell theme={null}
pipecat cloud project sessions [my-first-agent]
```

This command will list all active sessions for the specified agent, alongside a session ID.

### Session logs

To view individual session logs, use the following command:

```shell theme={null}
pipecat cloud project logs [my-first-agent] --session-id [session-id]
```

For more information, see [Logging and Observability](https://docs.pipecat.ai/pipecat-cloud/fundamentals/logging.md).

## Stopping sessions

You can issue a termination request to stop an active session. This will immediately stop the instance so be aware of disrupting any ongoing user interactions.

```shell theme={null}
pipecat cloud project stop my-first-agent --session-id [session-id]
```

Deleting an agent deployment will block any new sessions from starting, but will not stop any active sessions. You must stop each session individually.

## Session duration limits

Every service has a maximum session duration. When a session reaches this limit, the session is stopped: your `bot()` function is cancelled.

This is a platform-level safeguard, not a polite signal. If your bot runs its pipeline through `WorkerRunner`, the runner absorbs the cancellation and unwinds the pipeline for you, so each processor's `cleanup()` still runs. Otherwise your `bot()` simply sees a `CancelledError` wherever it is currently awaiting, and any cleanup is up to you. Either way the bot gets no opportunity to say anything before the session ends — if you want it to say goodbye, implement your own timer in bot code that fires slightly earlier.

> [!NOTE]
>
> Enforcing the limit inside the bot process requires **base image 0.1.27 or
> later**. On older base images the limit only closes the platform's own request
> to your bot. A bot whose session is started by an HTTP request connects its
> own media transport (a Daily room, for example), so closing that request tells
> it nothing and the session keeps running past its limit. If your agent relies
> on that, raise `maxSessionDuration` before upgrading.

By default, sessions are capped at **7200 seconds (2 hours)**. You can configure this per service between **60 seconds** and **14400 seconds (4 hours)**:

* **Increase** the limit for agents that routinely run long (e.g. interview, tutoring, or support calls that legitimately last 3+ hours).
* **Decrease** the limit as a cost safety net — for example, if your application is meant to have 60-second calls, capping sessions at 120s protects you from runaway sessions caused by bugs in your agent code.

> [tab] CLI
>
> ```shell theme={null}
> pipecat cloud deploy my-agent your-docker-repository/my-agent:0.1 --credentials my-pull-secret --max-session-duration 300
> ```
>
> See [`--max-session-duration`](https://docs.pipecat.ai/api-reference/cli/cloud/deploy#param-max-session-duration) for details.

> [tab] REST API
>
> ```bash theme={null}
> curl -X POST 'https://api.pipecat.daily.co/v1/agents/my-agent' \
>   -H 'Authorization: Bearer PRIVATE_API_KEY' \
>   -H 'Content-Type: application/json' \
>   -d '{"maxSessionDuration": 300}'
> ```
>
> See the [agent update endpoint](https://docs.pipecat.ai/api-reference/pipecat-cloud/rest-reference/endpoint/agent-update.md) for the full schema.

> [tab] Dashboard
>
> Set the **Max session duration** field on your service's settings page in the [Dashboard ](https://pipecat.daily.co).

> [!NOTE]
>
> Changing the max session duration triggers a new deployment of your service,
> which replaces all running pods. Existing sessions running under the previous
> configuration will continue to their original cap.

## Usage

You are charged for the duration of each session, see [pricing](https://www.daily.co/pricing/pipecat-cloud).

The exact duration of session is calculated based on:

* Time spent instantiating the agent
* Time spent running the agent
* Time spent tearing down the agent

You can monitor your usage on your [Dashboard ](https://pipecat.daily.co).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.