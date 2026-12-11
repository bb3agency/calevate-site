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

# OpenAI GPT-Live

> OpenAILiveLLMService connects Pipecat to OpenAI's GPT-Live API for full-duplex speech-to-speech conversation with delegated tools.

## Overview

`OpenAILiveLLMService` provides full-duplex speech-to-speech conversation using OpenAI's GPT-Live API and the `gpt-live-1` model. The GPT-Live model listens and speaks at the same time: it decides on its own when to answer, stops when the user talks over it, and delegates work that needs search, reasoning, or tools to a backend text model while the conversation continues. The pipeline streams audio in and plays audio out; there is no client-side turn detection or response triggering.

The backend runs in one of two **delegation modes**. In **Responses delegation**, OpenAI hosts the backend: a Responses API model you configure with `OpenAILiveLLMService.ResponsesDelegation`, using the tools from your pipeline's `LLMContext` as normal. In **client delegation**, the backend is any Pipecat LLM service running in a [`BackendLLMWorker`](https://docs.pipecat.ai/api-reference/server/workers/backend-llm-worker) you provide, configured with `OpenAILiveLLMService.ClientDelegation`, with tools of its own.

> [card] [OpenAI GPT-Live API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.openai.live.llm.html)
>
> Pipecat's API methods for GPT-Live integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-openai-live-responses-delegation.py)
>
> Complete GPT-Live conversation example with Responses delegation

> [card] [Client Delegation Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-openai-live-client-delegation.py)
>
> Delegating to a Pipecat backend worker running another LLM

> [card] [OpenAI Documentation](https://developers.openai.com/api/docs/guides/live)
>
> Official GPT-Live documentation

> [card] [OpenAI Platform](https://platform.openai.com/)
>
> Access GPT-Live models and manage API keys

## Installation

To use GPT-Live, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[openai]"
```

## Prerequisites

### OpenAI Account Setup

Before using GPT-Live, you need:

1. **OpenAI Account**: Sign up at [OpenAI Platform](https://platform.openai.com/)
2. **API Key**: Generate an OpenAI API key from your account dashboard
3. **Model Access**: Ensure access to the `gpt-live-1` model
4. **Usage Limits**: Configure appropriate usage limits and billing

### Required Environment Variables

* `OPENAI_API_KEY`: Your OpenAI API key for authentication

### Key Features

* **Full-Duplex Speech-to-Speech**: The model listens while it speaks and handles interruptions itself
* **Delegation**: Tool use and heavier reasoning run on a backend model while the conversation continues
* **Two Backend Modes**: Responses delegation, where OpenAI hosts the backend model, or client delegation, where any Pipecat LLM service runs as the backend in a `BackendLLMWorker`
* **Function Calling**: In Responses delegation mode, the functions registered in your pipeline, written as for any other LLM service; in client delegation mode, the functions registered in the backend worker's pipeline
* **Conversation Seeding**: Prior conversation history is loaded into the session at start

## Configuration

### OpenAILiveLLMService

**api\_key** `str` *required*

OpenAI project API key for authentication.

**base\_url** `str` (default: wss\://api.openai.com/v1/live/sessions)

WebSocket base URL of the GPT-Live API. Override for custom or proxied
deployments.

**settings** `OpenAILiveLLMService.Settings` (default: None)

Runtime-updatable settings. See [Settings](#settings) below.

**delegation** `ResponsesDelegation | ClientDelegation | None` (default: None)

Where the model's delegated work runs. See
[ResponsesDelegation](#responsesdelegation) and
[ClientDelegation](#clientdelegation) below. `None` selects client delegation
with no backend configured, so delegated requests are declined.

\*\***kwargs** `Any`

Additional arguments passed to parent LLMService.

### Settings

Settings passed via the `settings` constructor argument using `OpenAILiveLLMService.Settings(...)`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"gpt-live-1"` | GPT-Live model identifier. *(Inherited from base settings.)* |
| `system_instruction` | `str` | `None` | Instructions for the GPT-Live model. *(Inherited from base settings.)* |
| `voice` | `str` | `None` | Output voice name (for example `"marin"` or `"cedar"`). `None` leaves the choice to the API. |
| `store` | `bool` | `None` | Whether the API keeps the session for 30 days as a stereo recording (`GET /v1/live/sessions/{id}/content`) and as a source a later session can fork from. `False` at the API by default; requires a project whose data policy permits persistence. |

> [!NOTE]
>
> `None` values are omitted, letting the service use its own defaults. The API
> fixes `model`, `voice`, `store` and `system_instruction` when the session
> starts, so a change sent with `LLMUpdateSettingsFrame` is stored, logged as
> unsupported for the session in progress, and applied to the next session
> started by `reset_conversation()`.

### ResponsesDelegation

OpenAI hosts the backend model. Passed as `delegation=OpenAILiveLLMService.ResponsesDelegation(...)`.

**settings** `OpenAIResponsesLLMService.Settings` *required*

Request settings for the backend model, the same object
[`OpenAIResponsesLLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai-responses)
takes. `model` is required. `system_instruction` becomes the backend's
instructions, `max_completion_tokens` its `max_output_tokens`, and `reasoning`
is sent when configured. Fields the GPT-Live API does not accept for a
delegated model (`temperature`, `top_p`, the penalties, `seed`, `top_k`,
`max_tokens`, `user_turn_completion_config`, `filter_incomplete_user_turns`)
are dropped with a warning. `extra` is merged into the delegation
configuration.

**service\_tier** `str | None` (default: None)

Responses API service tier for delegated requests: `"auto"`, `"default"`,
`"flex"` or `"priority"`.

The backend model's tools and `tool_choice` come from the pipeline's `LLMContext`. Its function calls are executed by the service with the handlers registered for those tools, and results go back to the API as soon as they are available. Tools changed with `LLMSetToolsFrame` reach the session as a sparse update.

### ClientDelegation

A Pipecat worker is the backend. Passed as `delegation=OpenAILiveLLMService.ClientDelegation(...)`.

**backend** `BackendLLMWorker | str` *required*

The worker that runs delegated tasks, normally a
[`BackendLLMWorker`](#backendllmworker) wrapping any LLM service. The service
registers it as a child of the pipeline worker at setup, so the pipeline must
run under a `WorkerRunner`. A string names a backend worker registered
elsewhere, in the app or in another process on a shared bus.

**timeout\_secs** `float` (default: 120.0)

How long a delegation may take before it is abandoned. The model is told that
the delegated work could not be completed.

A delegation names no task: the GPT-Live model signals only that it is handing work over. The service sends the backend the transcript of the conversation since the previous delegation, and the backend works out the request from it. Delegations run one at a time: one created while another is in progress waits for it to finish. Each turn the backend's model writes is sent as soon as it is produced and appended to the live session according to its `prefers_spoken` flag: text the backend wants heard is appended as commentary, which the model relays in its own words, and the rest as silent context the model can draw on.

### BackendLLMWorker

`pipecat.workers.llm.BackendLLMWorker` runs an LLM service as the backend a GPT-Live model delegates to. It owns the backend's conversation, an `LLMContext` plus aggregator pair, so multi-step tool calling works as it does in any pipeline.

**llm** `LLMService` *required*

The backend LLM service.

**context** `LLMContext` (default: None)

The backend's context, typically carrying its tools. A fresh empty context
when omitted.

**name** `str` (default: None)

Worker name; auto-generated when omitted. Give one when the backend runs in
another process, where the frontend addresses it by name.

**transform\_output** `Callable[[BackendOutput], Awaitable[BackendOutput | None]]` (default: None)

Called with each [`BackendOutput`](#backendoutput) the model produces before
it is sent, to adjust its text or whether the user may hear it. Return `None`
to send nothing for an output.

**pairing\_instruction** `str` (default: BACKEND\_PAIRING\_INSTRUCTION)

Text appended to the backend LLM's system instruction about working as the
backend of a voice assistant, including how to mark what the user should hear.
Rarely worth replacing: a replacement that leaves out the marking leaves
nothing spoken. To shape what the user hears, use the backend's own system
instruction instead (see [Choosing What the User
Hears](#choosing-what-the-user-hears)).

**user\_params** `LLMUserAggregatorParams` (default: None)

Parameters for the backend's user aggregator. Defaults to
`ExternalUserTurnStrategies`, since the backend has no audio.

**assistant\_params** `LLMAssistantAggregatorParams` (default: None)

Parameters for the backend's assistant aggregator.

`send_output(output, *, apply_transform_output=False)` sends a `BackendOutput` of the app's own, such as from a tool, alongside the model's. It skips `transform_output` unless `apply_transform_output=True`. See [Choosing What the User Hears](#choosing-what-the-user-hears).

### BackendOutput

One piece of output from a backend, on its way to the GPT-Live model.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `text` | `str` | | The text the backend produced. |
| `is_thought` | `bool` | `False` | Whether this is a reasoning summary rather than a response. |
| `prefers_spoken` | `bool` | `True` | Whether the backend would like the user to hear this. A hint: the GPT-Live model takes it into consideration but decides what to speak based on the conversation. |

## Usage

### Responses Delegation Mode

```python theme={null}
import os
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.live.llm import OpenAILiveLLMService
from pipecat.services.openai.responses.llm import OpenAIResponsesLLMService
from pipecat.workers.runner import WorkerRunner


async def get_current_weather(params: FunctionCallParams, location: str, format: str):
    """Get the current weather.

    Args:
        location: The city and state, e.g. "San Francisco, CA".
        format: The temperature unit, "celsius" or "fahrenheit".
    """
    await params.result_callback({"conditions": "nice", "temperature": 75, "format": format})


llm = OpenAILiveLLMService(
    api_key=os.getenv("OPENAI_API_KEY"),
    settings=OpenAILiveLLMService.Settings(
        system_instruction="You are a friendly, concise voice assistant. Delegate when the user asks for current information.",
    ),
    delegation=OpenAILiveLLMService.ResponsesDelegation(
        settings=OpenAIResponsesLLMService.Settings(
            model="gpt-5.6-terra",
            system_instruction="Use the available tools to answer questions about the weather.",
            reasoning=OpenAIResponsesLLMService.ReasoningConfig(effort="low"),
        ),
    ),
)

# The context's tools are the backend model's tools; their handlers run here.
# The trailing developer message asks the model to open the conversation.
context = LLMContext(
    [{"role": "developer", "content": "Greet the user and ask how you can help."}],
    [get_current_weather],
)
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)

pipeline = Pipeline(
    [
        transport.input(),
        user_aggregator,
        llm,
        transport.output(),
        assistant_aggregator,
    ]
)

worker = PipelineWorker(pipeline)
runner = WorkerRunner()
await runner.add_workers(worker)


@transport.event_handler("on_client_connected")
async def on_client_connected(transport, client):
    # Start the GPT-Live session from the context.
    await worker.queue_frames([LLMRunFrame()])


await runner.run()
```

### Client Delegation Mode

Any Pipecat LLM service can be the backend, with its own context and tools:

```python theme={null}
from pipecat.services.anthropic.llm import AnthropicLLMService
from pipecat.workers.llm import BackendLLMWorker

backend = BackendLLMWorker(
    llm=AnthropicLLMService(
        api_key=os.getenv("ANTHROPIC_API_KEY"),
        settings=AnthropicLLMService.Settings(
            system_instruction="You are the backend of a voice assistant. Each message is the recent conversation as a transcript; work out what is being asked and answer it.",
        ),
    ),
    context=LLMContext(tools=[get_current_weather]),
)

llm = OpenAILiveLLMService(
    api_key=os.getenv("OPENAI_API_KEY"),
    settings=OpenAILiveLLMService.Settings(system_instruction=FRONTEND_INSTRUCTIONS),
    delegation=OpenAILiveLLMService.ClientDelegation(backend=backend),
)

# The GPT-Live model's own context: no tools here, they belong to the backend.
context = LLMContext(
    [{"role": "developer", "content": "Greet the user and ask how you can help."}],
)
```

The service adds `backend` to the runner as a child of the pipeline worker, so the pipeline must run under a `WorkerRunner` as in the example above.

### Choosing What the User Hears

The backend's model decides which of what it writes the user hears. It speaks up for a result, a question it cannot proceed without, or news the user should have now, and works through the steps in between in silence. What it chooses to say arrives with `prefers_spoken=True`. To shape that judgment, say in the backend's own system instruction, in plain words, what the user should and should not be told.

When something must be said as given, such as a booking system's confirmation code, a tool can send it itself with `send_output`, whatever the model would have chosen to say:

```python theme={null}
from pipecat.services.llm_service import FunctionCallParams
from pipecat.workers.llm import BackendLLMWorker, BackendOutput


async def rebook_flight(params: FunctionCallParams, flight_number: str):
    booking = await booking_system.rebook(flight_number)
    told = f"You're booked on {booking.flight}. Your confirmation code is {booking.code}."
    backend = params.pipeline_worker
    assert isinstance(backend, BackendLLMWorker)
    await backend.send_output(BackendOutput(text=told))
    await params.result_callback({"status": "confirmed", "user_told": told})
```

The result lets the model know the user has already been told. For code that should see every output the model produces, `transform_output` can drop one, rewrite it, or change whether it is spoken.

### Restoring a Conversation

The GPT-Live API takes conversation history only at session start. To replace the context, for example with a saved conversation, set the messages and start a new session:

```python theme={null}
async def load_conversation(params: FunctionCallParams, filename: str):
    with open(filename) as file:
        params.context.set_messages(json.load(file))
    params.context.add_message(
        {
            "role": "developer",
            "content": "The saved conversation above has just been restored. Briefly tell the user it's loaded.",
        }
    )
    await params.result_callback({"status": "loaded"})
    await params.llm.reset_conversation()
```

## Methods

### reset\_conversation()

```python theme={null}
async def reset_conversation()
```

Drops the session and starts a new one configured from the context as it is now. See [Restoring a Conversation](#restoring-a-conversation).

## Notes

* **Turn taking is the model's**: The service proposes user turn boundaries from the API's transcript stream, and `LLMContextAggregatorPair` resolves them with the recommended `ExternalUserTurnStrategies(enable_interruptions=False)`. No `InterruptionFrame` is broadcast: the model handles being talked over itself, and a delegation keeps running when that happens. As a consequence every tool behaves as `cancel_on_interruption=False`; use `cancellable_by_llm=True` for tools the model should be able to cancel on request.
* **No local VAD**: The model detects the user's turns itself, so the pipeline needs no VAD analyzer and no `realtime_service_mode` on the aggregators. The user aggregator writes each user turn to the context as it ends, before any tool calls it triggers.
* **Session start**: The session starts on the first `LLMContextFrame`, typically queued as an `LLMRunFrame`. The context's leading system message (or `Settings.system_instruction`) becomes the model's instructions and the remaining text messages seed the session as prior conversation. At most 128 messages are kept, dropping the oldest; tool calls, tool results and non-text content have no representation in the startup history and are skipped. Input audio is dropped until the session has started.
* **Opening the conversation**: A trailing developer message in the context is delivered to the model once the session starts, as the request to speak first. Omit it to have the model wait for the user.
* **System instruction precedence**: `system_instruction` from service settings takes precedence over an initial system message in the LLM context. A warning is logged when both are set.
* **Tools belong to the backend**: The GPT-Live model calls no tools of its own. In Responses delegation mode this is invisible to your code: register functions and write their handlers as for any other LLM service, and the backend model calls them through the pipeline. In client delegation mode the `BackendLLMWorker`'s own context carries the tools, and its pipeline runs them.
* **Audio format**: Input audio is resampled to 24 kHz; output is 24 kHz PCM, pushed as `SpeechOutputAudioRawFrame` so the output transport derives bot speaking state from the audio itself.
* **Usage metrics**: GPT-Live usage, in cumulative session seconds, is logged at debug level and not reported as a metric. Token usage metrics come from the backend model's completed responses in Responses delegation.
* **Delegation failures**: When a client delegation fails, the model is told the delegated work could not be completed and the detail is pushed as an `ErrorFrame`. A delegation that times out pushes no `ErrorFrame`. A delegation that finishes without producing any output meant to be spoken is reported to the model as having no answer, so the conversation moves on.

## Event Handlers

| Event | Description |
| - | - |
| `on_session_started` | Called with the session resource once the session is ready for audio |
| `on_delegation_created` | Called with the delegation metadata when the model delegates work |

```python theme={null}
@llm.event_handler("on_session_started")
async def on_session_started(service, session):
    print(f"Session started: {session.id}")

@llm.event_handler("on_delegation_created")
async def on_delegation_created(service, delegation):
    print(f"Delegated to the {delegation.target} backend: {delegation.id}")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.