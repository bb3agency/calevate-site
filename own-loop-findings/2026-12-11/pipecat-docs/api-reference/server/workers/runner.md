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

# WorkerRunner

> WorkerRunner orchestrates the lifecycle of Pipecat multi-agent systems: starting, supervising, and stopping workers.

## Overview

`WorkerRunner` runs agents to completion and acts as the host for a multi-agent session. It owns the shared [`WorkerBus`](https://docs.pipecat.ai/api-reference/server/bus/bus#workerbus) and [`WorkerRegistry`](https://docs.pipecat.ai/api-reference/server/workers/types#workerregistry) that back the whole session, and responds to bus messages for lifecycle coordination.

```python theme={null}
from pipecat.workers.runner import WorkerRunner
```

> [!NOTE]
>
> `PipelineRunner` is a deprecated alias for `WorkerRunner`; existing code that
> uses it keeps working but should migrate to `WorkerRunner`.

```python theme={null}
runner = WorkerRunner()

agent = MyAgent("my_agent", ...)
await runner.add_workers(agent)

await runner.run()
```

Adding an agent with `add_workers()` attaches it to the runner's bus and registry, so agents do not take a bus in their constructor.

## Configuration

**name** `str | None` (default: None)

Unique name for this runner. Defaults to a UUID-based name. Must be unique
across all runners in a distributed setup.

**bus** `WorkerBus | None` (default: None)

The [`WorkerBus`](https://docs.pipecat.ai/api-reference/server/bus/bus#workerbus) instance. Creates
an [`AsyncQueueBus`](https://docs.pipecat.ai/api-reference/server/bus/bus#asyncqueuebus) if not
provided.

**handle\_sigint** `bool` (default: True)

Whether to handle SIGINT by cancelling the runner, as [`cancel()`](#cancel)
does.

**handle\_sigterm** `bool` (default: False)

Whether to handle SIGTERM by cancelling the runner, as [`cancel()`](#cancel)
does.

**force\_gc** `bool` (default: False)

Whether to force garbage collection after the main worker completes.

**check\_dangling\_tasks** `bool` (default: True)

Whether to warn about tasks left running on the shared task manager once every
worker has finished.

**task\_manager** `BaseTaskManager | None` (default: None)

Optional task manager for handling asyncio tasks. If `None`, a default
`TaskManager` is created with the current running loop.

**loop** `asyncio.AbstractEventLoop | None` (default: None)

Event loop to use. If `None`, uses the current running loop.

> [!WARNING]
>
> Deprecated since 1.5.0. Use `task_manager` (which owns its own loop) instead.
> This parameter will be removed in 2.0.0.

## Properties

### bus

```python theme={null}
runner.bus -> WorkerBus
```

The bus this runner hosts, shared across all added agents.

### registry

```python theme={null}
runner.registry -> WorkerRegistry
```

The shared agent registry this runner owns.

## Methods

### add\_workers

```python theme={null}
async def add_workers(self, *workers: BaseWorker) -> None
```

Add one or more agents to this runner. Each agent is attached to the runner's bus and registry and started in the background. Can be called before or after `run()`. When called after `run()` has started, each agent starts immediately; otherwise agents are queued and started during run setup.

| Parameter | Type | Description |
| - | - | - |
| `*workers` | [`BaseWorker`](https://docs.pipecat.ai/api-reference/server/workers/base-worker) | One or more agents to add |

### get\_worker

```python theme={null}
def get_worker(self, name: str) -> BaseWorker | None
```

Return an agent added to this runner, by name.

| Parameter | Type | Description |
| - | - | - |
| `name` | `str` | Name of the agent to find |

**Returns:** The agent, or `None` if this runner has none by that name.

Only agents on the same runner have a local instance to return. One on another runner is addressable over the bus but has no object to hand back, so this returns `None` for it.

```python theme={null}
async def research(params: FunctionCallParams, query: str):
    ui_jobs = params.worker_runner.get_worker("ui-jobs")
```

### run

```python theme={null}
async def run(self, worker: BaseWorker | None = None, *, auto_end: bool = True) -> None
```

Run all added agents and block until the runner is stopped. By default (`auto_end=True`), the runner ends once every root agent has finished. For long-lived hosts that add and remove agents over many sessions, pass `auto_end=False` so the runner does not exit when no agents are left.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `worker` | `BaseWorker \| None` | `None` | Optional agent to run. Deprecated -- register with `add_workers()` before calling `run()` instead. |
| `auto_end` | `bool` | `True` | When `True`, the runner ends once every root agent has finished. When `False`, it blocks until `end()` or `cancel()` is called. |

### end

```python theme={null}
async def end(self, reason: str | None = None) -> None
```

Gracefully end all agents and shut down. Sends end messages to root agents; parent agents propagate shutdown to their children automatically. The messages go out as the runner exits, carrying the reason given here. Idempotent.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `reason` | `str \| None` | `None` | Human-readable reason for ending. Reaches each worker on the end message sent as the runner exits. |

### cancel

```python theme={null}
async def cancel(self, reason: str | None = None) -> None
```

Signals shutdown, which `run()` answers by cancelling every worker still going and waiting for it. The messages go out as the runner exits, carrying the reason given here. Idempotent; subsequent calls are ignored.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `reason` | `str \| None` | `None` | Human-readable reason for cancelling. Reaches each worker on the cancel message sent as the runner exits. |

## Event Handlers

```python theme={null}
@runner.event_handler("on_ready")
async def on_ready(runner):
    print("All agents started")
```

| Event | Description |
| - | - |
| `on_ready` | Fired after the runner has finished setup and any added agents have started |


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.