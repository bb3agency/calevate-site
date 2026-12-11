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

# Worker Bus

> WorkerBus is the abstract base for inter-agent and runner-agent pub/sub messaging in Pipecat's multi-agent framework.

## WorkerBus

Abstract base for inter-agent and runner-agent communication. Provides pub/sub messaging where each subscriber receives messages independently through its own priority queue. System messages (e.g. cancel) are delivered ahead of normal data messages.

```python theme={null}
from pipecat.bus import WorkerBus
```

### Methods

#### start

```python theme={null}
async def start(self) -> None
```

Start dispatch tasks for all registered subscribers.

#### stop

```python theme={null}
async def stop(self) -> None
```

Stop all dispatch tasks.

#### subscribe

```python theme={null}
async def subscribe(self, subscriber: BusSubscriber) -> None
```

Register a subscriber to receive messages from the bus.

| Parameter | Type | Description |
| - | - | - |
| `subscriber` | `BusSubscriber` | The subscriber to register |

#### unsubscribe

```python theme={null}
async def unsubscribe(self, subscriber: BusSubscriber) -> None
```

Remove a subscriber and cancel its dispatch tasks.

| Parameter | Type | Description |
| - | - | - |
| `subscriber` | `BusSubscriber` | The subscriber to remove |

#### send

```python theme={null}
async def send(self, message: BusMessage) -> None
```

Send a message through the bus. Local-only messages are delivered directly to subscribers. All other messages are passed to `publish()` for transport.

| Parameter | Type | Description |
| - | - | - |
| `message` | [`BusMessage`](https://docs.pipecat.ai/api-reference/server/bus/messages) | The bus message to send |

#### publish

```python theme={null}
@abstractmethod
async def publish(self, message: BusMessage) -> None
```

Publish a message to the transport. Subclasses implement this for the specific transport (e.g. in-process queue, Redis pub/sub).

| Parameter | Type | Description |
| - | - | - |
| `message` | [`BusMessage`](https://docs.pipecat.ai/api-reference/server/bus/messages) | The bus message to publish |

#### on\_message\_received

```python theme={null}
def on_message_received(self, message: BusMessage) -> None
```

Deliver a message to all local subscribers via their priority queues. Called by bus implementations when a message arrives (either from a local `send()` or from a network transport).

## AsyncQueueBus

In-process bus that delivers messages via priority queues. This is the default bus used by [`WorkerRunner`](https://docs.pipecat.ai/api-reference/server/workers/runner) when no bus is provided.

```python theme={null}
from pipecat.bus import AsyncQueueBus

bus = AsyncQueueBus()
runner = WorkerRunner(bus=bus)
```

Suitable for single-process setups where all agents run in the same Python process.

## RedisBus

Distributed agent bus backed by Redis pub/sub for cross-process communication.

> [!NOTE]
>
> Requires the redis extra: `uv add "pipecat-ai[redis]"`

```python theme={null}
from redis.asyncio import Redis
from pipecat.bus.network.redis import RedisBus

redis = Redis.from_url("redis://localhost:6379")
bus = RedisBus(redis=redis, channel="my-session")
runner = WorkerRunner(bus=bus)
```

### Configuration

**redis** `Redis` *required*

A `redis.asyncio.Redis` client instance.

**serializer** `MessageSerializer | None` (default: None)

The
[`MessageSerializer`](https://docs.pipecat.ai/api-reference/server/bus/serializers#messageserializer)
for encoding/decoding messages. Defaults to
[`JSONMessageSerializer`](https://docs.pipecat.ai/api-reference/server/bus/serializers#jsonmessageserializer).

**channel** `str` (default: pipecat:bus)

The Redis pub/sub channel name.

## PgmqBus

Distributed agent bus backed by PGMQ (PostgreSQL Message Queue). Implements pub/sub fan-out on top of PGMQ's point-to-point queue semantics by giving each bus instance its own queue and broadcasting on publish.

> [!NOTE]
>
> Requires the pgmq extra: `uv add "pipecat-ai[pgmq]"`

PgmqBus supports two backend modes:

* **DirectPgmqBackend**: Calls `pgmq.*` directly with prefix-based peer discovery. Suitable when bus peers trust each other (single-tenant deployments, internal services).
* **IsolatedPgmqBackend**: Uses SECURITY DEFINER Postgres wrappers for isolation. Suitable when bus peers should be isolated and the channel name is the bus capability. Pipecat doesn't create the wrappers: the database must define the `public.bus_join`, `public.bus_publish`, `public.bus_subscribe`, `public.bus_archive`, and `public.bus_leave` functions before the bus starts.

### DirectPgmqBackend example

```python theme={null}
from pgmq.async_queue import PGMQueue
from pipecat.bus.network.pgmq import PgmqBus

pgmq = PGMQueue(
    host="localhost",
    port="5432",
    database="postgres",
    username="postgres",
    password="...",
    pool_size=4,
)
await pgmq.init()
bus = PgmqBus(pgmq=pgmq, channel="pipecat_acme")
```

### IsolatedPgmqBackend example

```python theme={null}
import asyncpg
from pipecat.bus.network.pgmq import PgmqBus
from pipecat.bus.network.pgmq_backends import IsolatedPgmqBackend

pool = await asyncpg.create_pool(
    host="localhost",
    port=5432,
    database="postgres",
    user="postgres",
    password="...",
    min_size=2,
    max_size=4,
)
backend = IsolatedPgmqBackend(pool=pool)
bus = PgmqBus(backend=backend, channel="pipecat_acme")
```

### Configuration

**pgmq** `PGMQueue | None` (default: None)

An initialized `PGMQueue` client (call `await pgmq.init()` before passing).
Selects DirectPgmqBackend. Pass exactly one of `pgmq` and `backend`; the
constructor raises `ValueError` otherwise.

**backend** `PgmqBackend | None` (default: None)

A backend instance (e.g. `IsolatedPgmqBackend` or custom). Mutually exclusive
with `pgmq`.

**serializer** `MessageSerializer | None` (default: None)

The
[`MessageSerializer`](https://docs.pipecat.ai/api-reference/server/bus/serializers#messageserializer)
for encoding/decoding messages. Defaults to
[`JSONMessageSerializer`](https://docs.pipecat.ai/api-reference/server/bus/serializers#jsonmessageserializer).

**channel** `str` (default: pipecat\_bus)

Channel name. With DirectPgmqBackend this is sanitized into a queue-name
prefix. With IsolatedPgmqBackend it is the bus capability passed to every
wrapper call.

**visibility\_timeout** `int` (default: 30)

Seconds a read message stays invisible before redelivery.

**batch\_size** `int` (default: 10)

Maximum messages to fetch per read.

**poll\_interval\_ms** `int` (default: 100)

Long-poll check interval in milliseconds. Backend may ignore if it doesn't
expose this knob.

**max\_poll\_seconds** `int` (default: 5)

Maximum seconds the reader blocks per poll cycle.

> [!NOTE]
>
> Prefer a session-mode pooler when available. Transaction-mode pooling works for direct `pgmq.*` calls but is fragile around the long-poll inside the SECURITY DEFINER `bus_subscribe` wrapper used by IsolatedPgmqBackend.
>
> The underlying connection pool must allow at least two concurrent connections (one for the reader's long-poll, one for publishes).

## BusBridgeProcessor

Bidirectional mid-pipeline bridge between a Pipecat pipeline and the bus. Placed in a transport or session agent's pipeline to exchange frames with other agents via the `WorkerBus`.

```python theme={null}
from pipecat.bus import BusBridgeProcessor

bridge = BusBridgeProcessor(
    bus=runner.bus,
    worker_name="session",
    bridge="voice",
)

pipeline = Pipeline([transport.input(), bridge, transport.output()])
```

### Configuration

**bus** `WorkerBus | None` (default: None)

The `WorkerBus` to exchange frames with. When omitted, the bridge uses the bus
of the worker running its pipeline, so it can be built before the worker is
added to a runner.

**worker\_name** `str | None` (default: None)

Name of the owning worker, used as message source. When omitted, the bridge
uses the name of the worker running its pipeline.

**target\_worker** `str | None` (default: None)

When set, only exchange frames with this worker.

**target\_task** `str | None` (default: None)

**Deprecated.** Use `target_worker` instead. When set, only exchange frames
with this worker.

> [!WARNING]
>
> Deprecated since 1.8.0. Use `target_worker` instead. Will be removed in
> 2.0.0.

**bridge** `str | None` (default: None)

Optional bridge name for routing. When set, outgoing frames are tagged with
this name and only incoming frames with the same bridge name are accepted.

**exclude\_frames** `tuple[type[Frame], ...] | None` (default: None)

Extra frame types that should never cross the bus (on top of lifecycle frames
which are always excluded).

## BusSubscriber

Mixin for objects that receive messages from a `WorkerBus`. Implementors override `on_bus_message()` to handle incoming messages. Concrete subscribers must provide a `name` property (typically inherited from `BaseObject`) that uniquely identifies the subscriber on the bus.

```python theme={null}
from pipecat.bus.subscriber import BusSubscriber

class MySubscriber(BusSubscriber):
    @property
    def name(self) -> str:
        return "my_subscriber"

    async def on_bus_message(self, message: BusMessage) -> None:
        ...
```

### Properties

**name** `str` *required*

Unique name identifying this subscriber on the bus. Built-in subscribers
inherit this from `BaseObject`; custom implementations that extend
`BusSubscriber` directly must provide one.

### Methods

**on\_bus\_message** `async (message: BusMessage) -\> None`

Override to handle an incoming bus message.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.