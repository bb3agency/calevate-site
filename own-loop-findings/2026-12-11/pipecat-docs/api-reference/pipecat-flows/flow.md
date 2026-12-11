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

# Flow

> Flow reference for Pipecat Flows: join a FlowConfig to your handlers, resolve tool references, and feed nodes to FlowManager.

## Overview

A `Flow` is a [`FlowConfig`](https://docs.pipecat.ai/api-reference/pipecat-flows/flow-config) joined to the code it names: the config's nodes turned into runnable `NodeConfig` dicts, with every tool reference resolved to a Flows direct function, every `transition_only` function built from the config alone, and every transition wired to the node the config names.

```python theme={null}
import handlers

from pipecat.flows import Flow, FlowConfig, FlowManager

config = FlowConfig.from_file("flow.yaml")
flow = Flow(config, handlers=handlers)

flow_manager = FlowManager(
    worker=worker,
    llm=llm,
    context_aggregator=context_aggregator,
    global_functions=flow.global_functions,
)
await flow_manager.initialize(flow.initial_node)
```

## Constructor

```python theme={null}
Flow(config: FlowConfig, *, handlers)
```

**config** `FlowConfig` *required*

The flow config.

**handlers** `Mapping | module | Sequence` *required*

The Python behind the config: the direct functions that implement its tools
and the callables that implement its actions. A mapping of names to callables,
or any object whose attributes are the callables, typically a module. A list
or tuple of those lets tools and action handlers live in separate modules.
Only the names the config references are looked up.

A name that resolves to different callables in more than one of the handlers is an error rather than a silent choice. The same callable reachable through two of them is one tool, not a conflict.

## Properties

### config

```python theme={null}
flow.config -> FlowConfig
```

The config this flow was constructed from.

### initial\_node

```python theme={null}
flow.initial_node -> NodeConfig
```

The node config the flow starts in, ready to pass to `FlowManager.initialize()`.

### global\_functions

```python theme={null}
flow.global_functions -> list[FlowsFunctionSchema | FlowsDirectFunction]
```

Tools available at every node, for `FlowManager(global_functions=...)`. A fresh list each time, so the caller may extend it with tools defined in code.

## Methods

### node

```python theme={null}
flow.node(name: str) -> NodeConfig
```

The node config for `name`.

**name** `str` *required*

A node name from the config, or `<node>.<subflow node>` for a node of a
subflow. For a node that runs a subflow, this is the subflow's first node.

**Raises** [`FlowError`](https://docs.pipecat.ai/api-reference/pipecat-flows/exceptions#flowerror) if the config has no such node.

## Validation

Constructing a flow validates the references the config could not: each tool exists in the handlers, is callable, and has a valid direct-function signature; each `function` action names a callable. Building continues past each problem so all of them are found, then a single [`FlowReferenceError`](https://docs.pipecat.ai/api-reference/pipecat-flows/exceptions#flowreferenceerror) is raised carrying every [`FlowProblem`](https://docs.pipecat.ai/api-reference/pipecat-flows/exceptions#flowproblem).

`Flow` also logs a warning when a tool's return annotation mentions `NodeConfig`, including `NodeConfig | None` and the `ConsolidatedFunctionResult` alias. Such an annotation says the tool was written for a flow built in Python, where the handler picks the next node.

## Call-Time Contract

Tool return values are checked when the tool is called, not when the flow is built. A tool a config names must return one of:

| Return value | Meaning |
| - | - |
| `(result, TRANSITION_IN_YAML)` | The config's `transition_to` for that entry decides the next node. |
| `(result, NO_RESPONSE)` | Stay on the node, and leave the bot silent rather than responding. |

Anything else raises [`FlowError`](https://docs.pipecat.ai/api-reference/pipecat-flows/exceptions#flowerror): a node name string, a `NodeConfig`, `None`, or a value that isn't a two-element tuple at all. In a flow built from a config, the config owns transitions.

When the entry's `transition_to` is a branch table, the destination is chosen from the named field of `result`. A result that is not a mapping, or has no such field, raises `FlowError`. A value matching no case and no `default` stays on the current node.

`{{ key }}` placeholders in prompts are left in place by the flow; [`FlowManager`](https://docs.pipecat.ai/api-reference/pipecat-flows/flow-manager) fills them from its state when it enters the node.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.