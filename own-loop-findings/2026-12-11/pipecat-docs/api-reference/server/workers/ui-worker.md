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

# UIWorker

> LLM agent that observes and drives a client GUI over the RTVI UI channel

`UIWorker` extends [`LLMContextWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-context-worker) with the ability to see and act on whatever the user is looking at. It connects to the client GUI over the RTVI UI channel: it receives the screen as accessibility snapshots, reacts to the user's UI events, and acts on the page by sending commands back to the client.

A `UIWorker` is the screen side of a voice/UI split. The voice agent (the main pipeline's LLM) holds the conversation and does all the talking. When it needs something from the screen, it sends the `UIWorker` a job, and the worker answers with short data, never the whole page. The voice LLM's context stays small and screen-unaware.

The smallest `UIWorker` is the class itself with an LLM:

```python theme={null}
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.workers.ui import UIWorker

ui_worker = UIWorker(
    "ui",
    llm=OpenAILLMService(
        api_key="...",
        settings=OpenAILLMService.Settings(
            system_instruction="Answer questions about the page in one or two sentences.",
        ),
    ),
)
```

It answers two built-in jobs out of the box: [`respond`](#respond), a screen-grounded LLM turn whose reply is the answer, and [`screen`](#screen), which finds, checks, lists and acts on elements with the worker's [classifier](#classifier) and no LLM turn. Subclass it to add your own `@job` handlers, `@ui_event` handlers, or tools.

[`PipelineWorker`](https://docs.pipecat.ai/api-reference/server/pipeline/pipeline-worker) connects a `UIWorker` to the client automatically when RTVI is enabled (the default), with no extra wiring.

> [!NOTE]
>
> The client streams the screen as `ui-snapshot` messages and the worker drives
> it with `ui-command` and `ui-job-group` messages. See [The RTVI
> Standard](https://docs.pipecat.ai/api-reference/standards/rtvi/latest.md#user-interface) for the wire
> protocol and [Controlling the UI](https://docs.pipecat.ai/pipecat/learn/ui-worker.md) for a walkthrough.

## Configuration

Inherits `name` (required here) and `llm` from [`LLMContextWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-context-worker), plus:

**context** `LLMContext | None` (default: None)

Optional pre-built `LLMContext`. Seeded messages are part of the mutable
history and are cleared on each `keep_history=False` reset; put durable
instructions in the LLM's `system_instruction` instead.

**classifier** `BaseClassifier | None` (default: None)

Answers the worker's small questions about the screen without an LLM turn:
which element the user means, whether something is true of the screen, which
elements match a description, and whether a UI event deserves a reply. When
omitted, the worker's own `llm` answers them through an
[`LLMClassifier`](https://docs.pipecat.ai/api-reference/server/classifiers/llm), which works but
costs an LLM call per question. A
[`JevClassifier`](https://docs.pipecat.ai/api-reference/server/classifiers/jev) answers in about a
tenth of a second with calibrated probabilities.

**assistant\_params** `LLMAssistantAggregatorParams | None` (default: None)

Optional assistant-aggregator parameters, e.g. to enable context summarization
for `keep_history=True` workers.

**inject\_events** `bool` (default: True)

When `True` (the default), append each UI event to the context as a
`<ui_event>` developer message. Override `render_ui_event()` to change the
content, or set `False` to disable.

**auto\_inject\_ui\_state** `bool` (default: True)

When `True` (the default), append the latest `<ui_state>` snapshot to the
context before every inference that answers a user turn. Set `False` to inject
manually with `inject_ui_state()`.

**keep\_history** `bool` (default: False)

When `False` (the default), the context is cleared at the start of every
`respond` job, so each turn sees only the current `<ui_state>` and query. When
`True`, history accumulates across jobs so the LLM can resolve multi-turn
references ("the next one", "the Pro version"), at the cost of more tokens.
Pair with context summarization to prune history.

**prompt\_guide** `str | None` (default: UI\_STATE\_PROMPT\_GUIDE)

Wire-format guide appended to the LLM's `system_instruction` so it can parse
the `<ui_state>` and `<ui_event>` messages. Pass a string to override or
`None` to disable. Living in `system_instruction`, it survives context resets.

\*\***kwargs** `Any`

Additional arguments forwarded to
[`LLMContextWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-context-worker) and on
to `PipelineWorker`, such as `enable_tracing` or `observers`.

## Properties

Inherits all properties from [`LLMContextWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-context-worker) (including `context`, `user_aggregator`, `assistant_aggregator`, `llm`).

### snapshot

```python theme={null}
worker.snapshot -> dict[str, Any] | None
```

The latest accessibility snapshot of the page, or `None` before the first one arrives. Read it with plain code when a job needs the page's contents, rather than asking an LLM to parse `<ui_state>`.

### selection

```python theme={null}
worker.selection -> UISelection | None
```

The text the user has selected on the page, or `None` when nothing is selected. A `UISelection` is a named tuple of `ref` (the snapshot ref of the element the selection is in) and `text`.

### classifier

```python theme={null}
worker.classifier -> BaseClassifier
```

The classifier the worker asks its small questions about the screen: the one passed to the constructor, or the `LLMClassifier` built over the worker's `llm`. Custom `@job` handlers can ask it their own questions.

### current\_job

```python theme={null}
worker.current_job -> BusJobRequestMessage | None
```

The `respond` job this worker is processing, or `None` when idle. Lets `@tool` methods inspect the in-flight job without threading the message through every call.

## Built-in jobs

A requester sends a job to the worker by name, typically from a voice LLM tool:

```python theme={null}
async with params.pipeline_worker.job(
    "ui", params=JobParams(name="respond", payload={"query": question}, timeout=30)
) as t:
    pass
await params.result_callback(t.response)
```

### respond

Runs one screen-grounded LLM turn. The worker clears its context (unless `keep_history=True`), appends the query from `payload["query"]` as a user message, and runs its LLM with the latest `<ui_state>` injected. The reply the LLM writes is the answer: the job responds with `{"answer": reply}`, which the requester's voice LLM phrases for the user.

A `@tool` on a subclass can answer instead by calling [`respond_to_job()`](#respond_to_job), for example after acting on the page. A reply that comes with tool calls is treated as a preamble, not the answer.

`respond` jobs are single-flight: the worker runs one at a time, and the next waits until the current one is answered.

### screen

Answers a question about the screen, or acts on it, without an LLM turn. The payload names an `action`, a `target` and, for `fill`, a `value`. Every answer is short data, never the page. [`screen_tools()`](#screen_tools) gives a voice LLM the tool that sends this job.

| `action` | `target` | Answer |
| - | - | - |
| `find` | A description, e.g. "the checkout button" | `{"label", "confidence"}`, with no label when nothing fits confidently |
| `check` | A yes/no question about the screen | `{"yes", "probability"}` |
| `select` | A description, e.g. "dairy products" | `{"matches": [{"label", "probability"}, ...]}`, most likely first |
| `list` | Optional role, e.g. `"checkbox"` | `{"elements": [{"role", "name", "state", "value"}, ...]}` |
| `selection` | None | `{"text"}`, the user's selected text, or `None` when nothing is selected |
| `click`, `scroll_to`, `highlight`, `select_text`, `fill` | A description of the element | `{"done", "label"}` |

`fill` writes `value` into the element. A classifier failure answers the job with `{"error": ...}` and an error status.

## screen\_tools

```python theme={null}
from pipecat.workers.ui import screen_tools
```

```python theme={null}
def screen_tools(worker: str, *, timeout: float = 30.0) -> list
```

The tools that let a voice LLM ask a `UIWorker` about the screen or act on it. One tool, `screen(action, target, value)`, sends the worker's [`screen`](#screen) job and returns its answer to the voice LLM as data. Its description teaches the LLM each action. Hand the tools to the voice LLM's context:

```python theme={null}
context = LLMContext(tools=screen_tools("ui"))
```

| Parameter | Type | Default | Description |
| - | - | - | - |
| `worker` | `str` | | The name of the `UIWorker` to ask. |
| `timeout` | `float` | `30.0` | Seconds to wait for an answer. |

The tool is not cancelled when the user interrupts. If the job fails, the tool returns `{"error": ...}` to the voice LLM.

## UI commands

These helpers send commands to the client. They are plain methods, not LLM tools: call them from a `@job` handler, a `@ui_event` handler, or a `@tool` body. Each is a wrapper around [`send_command`](#send_command) with a typed payload model from [`pipecat.processors.frameworks.rtvi.models`](https://docs.pipecat.ai/api-reference/standards/rtvi/latest#user-interface).

### send\_command

```python theme={null}
async def send_command(self, name: str, payload: Any = None) -> None
```

Send a named UI command to the client. Publishes a `BusUICommandMessage`; when RTVI is enabled, `PipelineWorker` translates it into an `RTVIUICommandFrame` on the pipeline. Client-side handlers subscribed to [`RTVIEvent.UICommand`](https://docs.pipecat.ai/api-reference/client/js/callbacks#user-interface-events) (or React's [`useUICommandHandler`](https://docs.pipecat.ai/api-reference/client/react/hooks#useuicommandhandler)) dispatch on the command name.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `name` | `str` | | App-defined command name (e.g. `"toast"`, `"navigate"`, or any app-specific name). |
| `payload` | `Any` | `None` | A pydantic `BaseModel` or dataclass (converted to a dict), a `dict` (forwarded as-is), or `None` (forwarded as `{}`). |

### scroll\_to

```python theme={null}
async def scroll_to(self, ref: str) -> None
```

Bring an element into view. `ref` is a snapshot ref (e.g. `"e42"`) from the latest snapshot.

### highlight

```python theme={null}
async def highlight(self, ref: str) -> None
```

Briefly flash an element to draw the user's attention.

### select\_text

```python theme={null}
async def select_text(
    self,
    ref: str,
    *,
    start_offset: int | None = None,
    end_offset: int | None = None,
) -> None
```

Select an element's text, to point at content on the page. Selects the whole element by default, or the `start_offset`..`end_offset` character sub-range when both are given.

### click

```python theme={null}
async def click(self, ref: str) -> None
```

Click an element (checkboxes, radios, submit buttons). The standard client handler no-ops on `disabled` targets.

### set\_input\_value

```python theme={null}
async def set_input_value(self, ref: str, value: str, *, replace: bool = True) -> None
```

Fill a text input or textarea. With `replace=True` (the default) the field is overwritten; with `replace=False` the value is appended.

## Screen questions

These methods answer questions about the latest snapshot. All but `list_elements()` ask the worker's [classifier](#classifier), so they cost no LLM turn when the classifier is a `JevClassifier`, and raise `ClassifierError` when it cannot answer. They are what the built-in `screen` job uses, and custom `@job` handlers can call them directly.

### which\_element

```python theme={null}
async def which_element(self, description: str, threshold: float = 0.5) -> str | None
```

Which named element on screen the user means, such as "the blue button". Returns the element's snapshot ref, or `None` when there is no snapshot, no named element, or no match with a probability of at least `threshold`.

### check\_screen

```python theme={null}
async def check_screen(self, criteria: str) -> YesNoResult
```

Whether something is true of the screen, such as "is anything on the list still unchecked?". Returns a [`YesNoResult`](https://docs.pipecat.ai/api-reference/server/classifiers/overview#yesnoresult).

### select\_elements

```python theme={null}
async def select_elements(self, criteria: str) -> list[dict[str, Any]]
```

Which named elements on screen match a description, such as "dairy products". Asks one yes/no question per element, all in one classifier call. Returns the matches as `{"ref", "label", "probability"}` dicts, most likely first, or an empty list when nothing matches or there is no snapshot.

### act

```python theme={null}
async def act(self, action: str, description: str, *, value: str | None = None) -> str | None
```

Find the element a description means with `which_element()`, then act on it. `action` is one of `"click"`, `"scroll_to"`, `"highlight"`, `"select_text"` or `"set_input_value"`; `value` is the text to write for `set_input_value`. Returns the ref of the element acted on, or `None` when no element matched confidently. Raises `ValueError` for an unknown action.

### should\_respond

```python theme={null}
async def should_respond(
    self,
    message: BusUIEventMessage,
    criteria: str = "the assistant should say something about what the user just did",
) -> bool
```

Whether a UI event calls for the assistant to say something. Most clicks and edits need no comment; use this in a `@ui_event` handler to tell the few that do apart without an LLM turn. The question carries the event and the latest `<ui_state>`.

### list\_elements

```python theme={null}
def list_elements(self, role: str | None = None) -> list[dict[str, Any]]
```

The named elements on screen, read from the snapshot with plain code. Each entry has `role`, `name`, its `state` tags and, for an input, its `value`, but no ref. Pass a `role` such as `"checkbox"` to list only those.

## Responding to jobs

### respond\_to\_job

```python theme={null}
async def respond_to_job(
    self,
    answer: str | None = None,
    *,
    tts_speak: bool = False,
    status: JobStatus = JobStatus.COMPLETED,
) -> None
```

Complete the in-flight `respond` job from a `@tool`, instead of letting the LLM's reply answer it. The job responds with `{"answer": answer}` for the requester's voice LLM to phrase, and a falsy `answer` completes the job with no answer, for a turn where the worker acted but has nothing to say. No-op when no job is in flight or it was already answered.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `answer` | `str \| None` | `None` | The worker's answer, handed to the requester's voice LLM to phrase. |
| `tts_speak` | `bool` | `False` | *Deprecated.* Speak `answer` verbatim through the requester's TTS instead. |
| `status` | `JobStatus` | `JobStatus.COMPLETED` | Completion status. |

> [!WARNING]
>
> `tts_speak` is deprecated since 1.12.0 and will be removed in 2.0.0. A UI
> worker should not speak: respond with `answer` and let the requester's voice
> LLM say it.

### render\_query

```python theme={null}
def render_query(self, message: BusJobRequestMessage) -> str
```

Extract the query text from a `respond` job. The default reads `payload["query"]`. Override to read a different payload shape; the returned string is appended to the context as a user message before the LLM runs.

### render\_ui\_state

```python theme={null}
def render_ui_state(self) -> str
```

Render the latest accessibility snapshot as a `<ui_state>` block (Playwright-MCP-style indented text with stable element refs). When the snapshot carries a text selection, a nested `<selection ref="...">...</selection>` block is appended so the LLM can resolve references like "this paragraph". Returns an empty string if no snapshot has been received. Override to customize the rendered form.

### inject\_ui\_state

```python theme={null}
async def inject_ui_state(self) -> None
```

Append the latest `<ui_state>` block to the LLM context manually. No-op when no snapshot has been received. Use this when `auto_inject_ui_state=False`.

### render\_ui\_event

```python theme={null}
def render_ui_event(self, message: BusUIEventMessage) -> str
```

Render a UI event as a string for context injection. The default wraps the event in a single `<ui_event name="...">` tag with a JSON-encoded payload. Override to customize the injected content.

## Job groups

A `UIWorker` fans work out to peer workers with the ordinary [`job_group()`](https://docs.pipecat.ai/api-reference/server/workers/base-worker#job_group) and [`request_job_group()`](https://docs.pipecat.ai/api-reference/server/workers/base-worker#request_job_group). Every group it dispatches is reported to the client as it runs: a card when the group starts, a line per worker's progress and completion, and the close when the group completes, whether normally, by cancellation or by timeout. There is no separate UI-specific call.

Give the group a `label` to title the card, and `cancellable` to say whether the client may stop it. Dispatch from a `@job` handler, so the voice LLM's tool waits on the job while the user watches the progress:

```python theme={null}
from pipecat.bus.messages import BusJobRequestMessage
from pipecat.pipeline.job_context import JobGroupError, JobGroupParams, JobStatus
from pipecat.pipeline.job_decorator import job
from pipecat.workers.ui import UIWorker


class ResearchWorker(UIWorker):
    @job(name="research")
    async def _research(self, message: BusJobRequestMessage) -> None:
        query = (message.payload or {}).get("query", "")
        try:
            async with self.job_group(
                "wikipedia", "news", "scholar",
                params=JobGroupParams(payload={"query": query}, label=f"Research: {query}"),
            ) as group:
                pass
        except JobGroupError as e:
            await self.send_job_response(message.job_id, {"error": str(e)}, status=JobStatus.ERROR)
            return
        await self.send_job_response(message.job_id, {"results": group.responses})
```

Use `request_job_group()` instead to start the work in the background and answer right away.

> [!WARNING]
>
> `ui_job_group()`, `start_ui_job_group()`, and `UIJobGroupContext` are
> deprecated and will be removed in 2.0.0. Use `job_group()`,
> `request_job_group()`, and
> [`JobGroupContext`](https://docs.pipecat.ai/api-reference/server/workers/types#jobgroupcontext)
> instead.

## Handling UI events

### @ui\_event

```python theme={null}
from pipecat.workers.ui import ui_event
```

```python theme={null}
def ui_event(name: str)
```

Mark a worker method as a handler for a named UI event. When the client dispatches an event via `PipecatClient.sendUIEvent(event, payload)`, the matching handler runs in its own task. The handler receives the `BusUIEventMessage` (read `message.payload` for the event data).

```python theme={null}
class MyUIWorker(UIWorker):
    @ui_event("note_click")
    async def on_note_click(self, message):
        ref = (message.payload or {}).get("ref")
        await self.scroll_to(ref)
        await self.select_text(ref)
```

> [!NOTE]
>
> Two handlers can't share the same event name on the same subclass. Overrides
> in subclasses take precedence over base-class definitions.

## ReplyToolMixin

```python theme={null}
from pipecat.workers.ui import ReplyToolMixin
```

> [!WARNING]
>
> `ReplyToolMixin` is deprecated since 1.12.0 and will be removed in 2.0.0. Use
> [`screen_tools()`](#screen_tools) instead: the voice LLM asks the UI worker
> through the `screen` job and says the answer itself.

`ReplyToolMixin` adds a single `reply` tool to a `UIWorker` subclass (`class MyUIWorker(ReplyToolMixin, UIWorker)`). The tool takes a required spoken `answer` plus optional `scroll_to`, `highlight`, `select_text`, `fills` and `click` actions, applies the actions in that order, and then speaks the answer verbatim through the requester's TTS.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.