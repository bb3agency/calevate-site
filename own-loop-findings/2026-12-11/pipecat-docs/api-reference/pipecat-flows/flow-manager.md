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

# FlowManager

> FlowManager orchestrates Pipecat Flows conversations: node transitions, function registration, and flow state.

## Overview

`FlowManager` orchestrates conversation flows by managing state transitions, function registration, and message handling across different LLM providers. It drives both forms of flow: nodes built in Python, and nodes a [`Flow`](https://docs.pipecat.ai/api-reference/pipecat-flows/flow) produced from a [flow config](https://docs.pipecat.ai/api-reference/pipecat-flows/flow-config.md).

### Placeholder Rendering

On entering a node, the manager fills `{{ key }}` placeholders in the node's prompts from [`state`](#state), before anything is sent to the LLM. It renders the node's `role_message`, the `content` of each of its `task_messages`, and the `text` of any `tts_say` action.

Rendering happens on **every** entry, not once at load, so a prompt sees whatever handlers have stored by then — including after a context reset, and again each time a node is re-entered. `{{ order.size }}` walks into a stored mapping, values are rendered with `str()`, and `\{{ key }}` is left as the literal `{{ key }}`. A placeholder naming a key that is not in `state` raises [`FlowError`](https://docs.pipecat.ai/api-reference/pipecat-flows/exceptions#flowerror) on entry.

## Configuration

All parameters are keyword-only.

**worker** `PipelineWorker` *required*

Pipeline worker instance used for queueing frames into the pipeline.

**task** `PipelineWorker` *deprecated*

**Deprecated:** Use `worker` instead. This parameter is deprecated and will be
removed in 2.0.0.

Pipeline worker instance used for queueing frames into the pipeline.

**llm** `LLMService | LLMSwitcher` *required*

LLM service instance or an `LLMSwitcher` for switching between providers at
runtime. Any `LLMService` subclass is supported, including OpenAI-compatible
services (Groq, Together, Cerebras, DeepSeek, etc.), Anthropic, Google Gemini,
and AWS Bedrock.

**context\_aggregator** `Any` *required*

Context aggregator for managing conversation context. Typically created using
`LLMContextAggregatorPair` from
`pipecat.processors.aggregators.llm_response_universal`.

**context\_strategy** `ContextStrategyConfig` (default: ContextStrategyConfig(strategy=ContextStrategy.APPEND))

Default context strategy for managing conversation context during node
transitions. Can be overridden per-node via
[`NodeConfig.context_strategy`](https://docs.pipecat.ai/api-reference/pipecat-flows/types#nodeconfig).
See
[ContextStrategyConfig](https://docs.pipecat.ai/api-reference/pipecat-flows/types.md#contextstrategyconfig).

**transport** `BaseTransport` (default: None)

Transport instance for communication (e.g., `DailyTransport`). When provided,
accessible via the `transport` property in function and action handlers.

**global\_functions** `list[FlowsFunctionSchema | FlowsDirectFunction]` (default: None)

Functions that will be available at every node. These are registered once
during initialization and automatically included alongside node-specific
functions. Useful for capabilities like "transfer to human" that should be
accessible from any conversation state.

With a flow config, pass
[`flow.global_functions`](https://docs.pipecat.ai/api-reference/pipecat-flows/flow#global_functions),
which holds the config's `global_functions` already resolved to your
handlers. It is a fresh list each time, so you can extend it with functions
defined in code.

## Properties

### state

```python theme={null}
flow_manager.state -> dict[str, Any]
```

Shared state dictionary that persists across node transitions. Use this to store and retrieve conversation data such as user preferences, collected information, or any data that needs to be accessible across different nodes.

```python theme={null}
# Store data
flow_manager.state["user_name"] = "Alice"

# Retrieve data
name = flow_manager.state.get("user_name", "Unknown")
```

### transport

```python theme={null}
flow_manager.transport -> BaseTransport | None
```

The transport instance provided during initialization, or `None` if not set. Use this to interact with the communication platform (e.g., mute participants, access room info).

```python theme={null}
async def my_handler(args, flow_manager):
    transport = flow_manager.transport
    if transport:
        participants = transport.participants()
```

### current\_node

```python theme={null}
flow_manager.current_node -> str | None
```

The identifier of the currently active conversation node. Returns `None` before initialization or if no node has been set. For a node of a subflow, the name is `<node>.<subflow node>`, where everything before the dot is the node that runs the subflow.

```python theme={null}
async def my_handler(args, flow_manager):
    if flow_manager.current_node == "collecting_payment":
        await setup_secure_session(flow_manager)
```

### worker

```python theme={null}
flow_manager.worker -> PipelineWorker
```

The pipeline worker instance used for frame queueing. Use this for advanced flow control such as queuing custom frames.

```python theme={null}
async def my_handler(args, flow_manager):
    from pipecat.frames.frames import TTSUpdateSettingsFrame
    from pipecat.services.settings import TTSSettings
    await flow_manager.worker.queue_frame(
        TTSUpdateSettingsFrame(delta=TTSSettings(voice="new-voice-id"))
    )
```

### task

> [!WARNING]
>
> **Deprecated:** Use `worker` instead. This property is deprecated and will be
> removed in 2.0.0.

```python theme={null}
flow_manager.task -> PipelineWorker
```

Alias for `worker`. Maintained for backward compatibility.

## Methods

### initialize

```python theme={null}
await flow_manager.initialize(initial_node: NodeConfig | None = None) -> None
```

Initialize the flow manager. Must be called before any node transitions can occur.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `initial_node` | `NodeConfig` | `None` | Initial node configuration. Can also be set later via `set_node_from_config()`. |

**Raises:** `FlowInitializationError` if initialization fails.

```python theme={null}
flow_manager = FlowManager(worker=worker, llm=llm, context_aggregator=context_aggregator)
await flow_manager.initialize(initial_node=create_initial_node())
```

With a flow config, the starting node comes from the flow:

```python theme={null}
flow = Flow(FlowConfig.from_file("flow.yaml"), handlers=handlers)

flow_manager = FlowManager(
    worker=worker,
    llm=llm,
    context_aggregator=context_aggregator,
    global_functions=flow.global_functions,
)
await flow_manager.initialize(flow.initial_node)
```

Set any state the config's prompts refer to as `{{ key }}` before calling `initialize()`, since the initial node is rendered as it is entered.

### set\_node\_from\_config

```python theme={null}
await flow_manager.set_node_from_config(node_config: NodeConfig) -> None
```

Transition to a new conversation node. Used to manually trigger node transitions. The node name is taken from the `name` field in the config, or a UUID is generated if not provided.

| Parameter | Type | Description |
| - | - | - |
| `node_config` | `NodeConfig` | Configuration for the new node. |

**Raises:** `FlowTransitionError` if the manager is not initialized. `FlowError` if node setup fails.

> [!NOTE]
>
> In most cases, prefer returning the next node from a consolidated function
> handler instead of calling this method directly.

```python theme={null}
await flow_manager.set_node_from_config({
    "name": "collect_email",
    "task_messages": [{"role": "developer", "content": "Ask the user for their email."}],
    "functions": [collect_email_function],
})
```

### get\_current\_context

```python theme={null}
flow_manager.get_current_context() -> list[dict]
```

Get the current conversation context as a list of messages, including developer messages, user messages, and assistant responses.

**Raises:** `FlowError` if the context aggregator is not available.

```python theme={null}
messages = flow_manager.get_current_context()
```

### register\_action

```python theme={null}
flow_manager.register_action(action_type: str, handler: Callable) -> None
```

Register a handler for a custom action type. The handler can be either a modern handler `(action, flow_manager)` or a legacy handler `(action)`. Legacy single-argument handlers are deprecated and will be removed in 2.0.0.

| Parameter | Type | Description |
| - | - | - |
| `action_type` | `str` | String identifier for the action (e.g., `"notify_slack"`). |
| `handler` | `Callable` | Async function that handles the action. |

```python theme={null}
async def notify_slack(action: dict, flow_manager: FlowManager):
    channel = action.get("channel", "#general")
    text = action.get("text", "")
    await slack_client.post_message(channel=channel, text=text)

flow_manager.register_action("notify_slack", notify_slack)
```

Once registered, the action can be used in node `pre_actions` or `post_actions`:

```python theme={null}
node_config = NodeConfig(
    task_messages=[...],
    pre_actions=[{"type": "notify_slack", "channel": "#support", "text": "New session started"}],
)
```

## Event Handlers

| Event | Description |
| - | - |
| `on_node_entered` | Called each time the flow enters a node, including the first node and a node it re-enters. |

### on\_node\_entered

Called with the manager and a [`NodeEntered`](https://docs.pipecat.ai/api-reference/pipecat-flows/types#nodeentered). Handlers run in order before the node's LLM response starts, so they must be fast; create a task for slow work.

```python theme={null}
@flow_manager.event_handler("on_node_entered")
async def on_node_entered(flow_manager, entered: NodeEntered):
    logger.info(f"{entered.previous_node} -> {entered.node}")
```

### RTVI Message

On entering a node, the manager also tells an RTVI client with a [`flow-node-entered`](https://docs.pipecat.ai/api-reference/standards/rtvi/latest#flow-node-entered) message, pushed in the pipeline as an `RTVIFlowNodeEnteredFrame`. `node` is always present; the other fields are those of `NodeEntered`, left out when they have no value.

```json theme={null}
{
  "node": "booking.find_slot",
  "previous_node": "start",
  "function": "begin",
  "metadata": { "step": 2 },
  "function_metadata": { "exit": "chosen" },
  "parent": "booking"
}
```

The message is sent to clients of RTVI protocol 2.4.0 or later, and to any client before it sends `client-ready`, so keep anything the end user should not see out of node names, function names, and metadata. Metadata that is not a JSON object is left out of the message, with a warning; `on_node_entered` handlers still receive it.

## Usage

### Using Global Functions

```python theme={null}
from pipecat.flows import FlowManager, NodeConfig

async def transfer_to_human(flow_manager: FlowManager) -> tuple[None, NodeConfig]:
    """Transfer the conversation to a human agent."""
    return None, create_human_agent_node()

flow_manager = FlowManager(
    worker=worker,
    llm=llm,
    context_aggregator=context_aggregator,
    global_functions=[transfer_to_human],  # available at every node
)
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.