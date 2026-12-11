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

# System Frames

> Reference for SystemFrame types: pipeline lifecycle, interruptions, speaking state, input, and diagnostics

SystemFrames have higher priority than DataFrames and ControlFrames and are never cancelled during user interruptions. They are queued and processed in order with other SystemFrames. They carry signals that must always be delivered: pipeline startup and teardown, error notifications, user input, and speaking state changes. See the [frames overview](https://docs.pipecat.ai/api-reference/server/frames/overview.md) for base class details, mixin fields, and frame properties common to all frames.

## Pipeline Lifecycle

### StartFrame

The first frame pushed into a pipeline, marking the point at which frames start flowing. Every processor receives this before any DataFrames or ControlFrames arrive; a processor holds anything that reaches it earlier and delivers it, in arrival order, once the `StartFrame` has passed.

Pipeline configuration reaches processors through [`FrameProcessorSetup`](https://docs.pipecat.ai/pipecat/fundamentals/custom-frame-processor#frameprocessorsetup) in `setup()`, which runs before this frame.

> [!WARNING]
>
> Reading `audio_in_sample_rate`, `audio_out_sample_rate`, `enable_metrics`,
> `enable_tracing`, `enable_usage_metrics`, `report_only_initial_ttfb`, or
> `tracing_context` off a `StartFrame` is deprecated since v1.8.0 and warns.
> These fields are removed in 2.0.0 — read them from the `FrameProcessorSetup`
> passed to `setup()` instead:
>
> ```python theme={null}
> from pipecat.processors.frame_processor import FrameProcessorSetup
>
> async def setup(self, setup: FrameProcessorSetup):
>     await super().setup(setup)
>     self._sample_rate = setup.audio_out_sample_rate
> ```

### CancelFrame

Stops the pipeline immediately, skipping any queued non-SystemFrames. Use this when you need to abort without waiting for pending work to drain. For example, when the user has left the session.

**reason** `Any | None` (default: None)

Optional reason for the cancellation.

## Errors

### ErrorFrame

Carries an error notification, typically pushed upstream so earlier processors can react.

**error** `str` *required*

Human-readable error message. Credentials it quotes (API keys, tokens, signed
URL signatures, auth headers, URL passwords) are replaced with `[REDACTED]`.

**category** `ErrorCategory | None` (default: None)

What kind of failure this was — a rejected API key (`AUTHENTICATION`) versus a
provider outage (`SERVER`), for example. See [Error
Handling](https://docs.pipecat.ai/pipecat/fundamentals/error-handling.md#errorcategory).

**processor** `FrameProcessor | None` (default: None)

The processor that raised the error. Read `processor.is_usable` to tell an
error the processor can carry on from apart from one that has finished it.

**exception** `Exception | None` (default: None)

The underlying exception, if one was caught.

**fatal** `bool` *deprecated* (default: False)

*Deprecated since 1.8.0, removed in 2.0.0.* Check `processor.is_usable`
instead, and set the pipeline's
[`processor_unusable_policy`](https://docs.pipecat.ai/pipecat/fundamentals/error-handling#deciding-what-the-pipeline-does)
to decide what an unusable processor does to the run.

### FatalErrorFrame

> [!WARNING]
>
> Deprecated in v1.8.0, removed in 2.0.0. Report the error with `push_error(...,
>     force_treat_as_permanent=True)` when it leaves its processor unable to work,
> or push an `EndWorkerFrame` after a plain `ErrorFrame` when the pipeline
> should stop for a reason that isn't about a processor's state. See [Migrating
> from fatal
> errors](https://docs.pipecat.ai/pipecat/fundamentals/error-handling.md#migrating-from-fatal-errors).

An unrecoverable error requiring the bot to shut down. The `fatal` field is always `True`.

Inherits from `ErrorFrame`.

## Processor Pause/Resume

Resuming always travels the high-priority input queue, so a paused processor is reached regardless of what has queued up behind the pause. Pausing comes in two forms: [`FrameProcessorPauseFrame`](https://docs.pipecat.ai/api-reference/server/frames/control-frames#frameprocessorpauseframe) is a `ControlFrame` that takes effect in order, after the frames ahead of it, while `FrameProcessorPauseUrgentFrame` takes effect immediately.

### FrameProcessorResumeFrame

Resumes a previously paused processor, releasing all buffered frames for processing in the order they arrived.

**processor** `FrameProcessor` *required*

The processor to resume.

### FrameProcessorPauseUrgentFrame

Pauses a processor immediately, without waiting for queued frames to drain first.

**processor** `FrameProcessor` *required*

The processor to pause.

### FrameProcessorResumeUrgentFrame

Equivalent to `FrameProcessorResumeFrame`. Either resumes a paused processor and releases its buffered frames.

**processor** `FrameProcessor` *required*

The processor to resume.

## Interruptions

### InterruptionFrame

Interrupts the pipeline, discarding pending DataFrames and ControlFrames except uninterruptible ones (`interruptible` is `False`), such as `EndFrame`. Typically triggered when the user starts speaking during a bot response.

## User Speaking State

### UserStartedSpeakingFrame

Indicates that a user turn has begun. By this point, transcriptions are usually already flowing through the pipeline.

### UserStoppedSpeakingFrame

Marks the end of a user turn. A `SpeculationGate` releases whatever speculative response it is holding on this frame, since the turn that response answers has now ended.

### UserTurnResponseCancelFrame

Cancels the speculative response for the current user turn. Emitted when an eager end of turn is withdrawn, because the user resumed speaking or the committed transcript doesn't match the eager one. When the user speaks again after a turn's answer has started but before the turn ended, the user aggregator interrupts the bot, or broadcasts this frame when the turn doesn't interrupt the bot. The LLM service stops generating, and its `SpeculationGate` discards what it was holding — which is everything the response produced, so nothing further down the pipeline has anything to undo.

A system frame so it overtakes the speculative output it cancels.

`EagerEndOfTurnCancelFrame` is a deprecated alias, deprecated since 1.15.0 and removed in 2.0.0. Use `UserTurnResponseCancelFrame` instead. Frames pushed under the old name still cancel.

### ProposedUserStartedSpeakingFrame

Proposes that a user turn has started. Emitted by a component with its own turn detection, typically an STT or realtime LLM service whose provider reports speech boundaries. It is a proposal rather than a decision: an [`ExternalUserTurnStartStrategy`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies#externaluserturnstartstrategy) resolves it into a `UserStartedSpeakingFrame` and broadcasts the interruption.

Its end-of-turn counterpart, [`ProposedUserStoppedSpeakingFrame`](https://docs.pipecat.ai/api-reference/server/frames/control-frames#proposeduserstoppedspeakingframe), is a `ControlFrame`. Resolving a start proposal broadcasts an interruption, which has to reach the pipeline ahead of whatever is queued; resolving a stop proposal has to stay ordered against the final `TranscriptionFrame`, since the strategy needs that text in hand to close the turn on.

### UserSpeakingFrame

Emitted by the VAD processor while the user is actively speaking. Useful for UI feedback or suppressing idle timeouts.

### UserTurnInferenceCompletedFrame

Indicates that the user turn is semantically complete. Emitted by any component that can judge conversational turn completeness — for example an LLM with turn-completion markers, an STT service with built-in turn detection, or a dedicated end-of-turn classifier. [`ExternalUserTurnCompletionStopStrategy`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies#externaluserturncompletionstopstrategy), which is deprecated, finalizes the turn on this frame. An absence of this frame means the turn is not yet considered complete.

### UserTurnCompletionFrame

The LLM's judgment of whether the user's turn is complete. An LLM service that uses turn-completion markers pushes it upstream once per inference.

**kind** `str | None` *required*

`"complete"`, `"short"` (the user will continue shortly), or `"long"` (the
user needs more time). `None` when the response has no marker. A tool call
before any marker counts as `"complete"`.

**marker** `str | None` (default: None)

The marker read, or `None` for a tool call or no marker.

**context\_frame\_id** `int | None` (default: None)

The id of the `LLMContextFrame` that started the inference, or `None` when it
isn't known.

### UserMuteStartedFrame

Broadcast when one or more [user mute strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-mute-strategies.md) activate. User mute temporarily suppresses user input while the bot is speaking to prevent interruptions. While muted, the `LLMUserAggregator` drops incoming user frames (`InputAudioRawFrame`, `TranscriptionFrame`, `InterimTranscriptionFrame`, `EagerTranscriptionFrame`, `UserBackchannelFrame`, `UserStartedSpeakingFrame`, `UserStoppedSpeakingFrame`, `ProposedUserStartedSpeakingFrame`, `ProposedUserStoppedSpeakingFrame`, VAD signals, and `InterruptionFrame`). Lifecycle frames (`StartFrame`, `EndFrame`, `CancelFrame`) are never muted.

### UserMuteStoppedFrame

Broadcast when all active [user mute strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-mute-strategies.md) deactivate, allowing user input to be processed again.

## VAD Events

These frames are emitted directly by the Voice Activity Detection (VAD) processor and carry timing metadata. Higher-level speaking-state frames (`UserStartedSpeakingFrame`, `UserStoppedSpeakingFrame`) are derived from these.

### VADUserStartedSpeakingFrame

VAD confirmed that speech has started.

**start\_secs** `float` (default: 0.0)

The VAD's `start_secs` setting: how many seconds of speech it took to confirm
the start. Not a timestamp.

**timestamp** `float` (default: time.time())

Wall-clock time when the frame was created.

### VADUserStoppedSpeakingFrame

VAD confirmed that speech has ended.

**stop\_secs** `float` (default: 0.0)

The VAD's `stop_secs` setting: how many seconds of silence it took to confirm
the stop. Not a timestamp.

**timestamp** `float` (default: time.time())

Wall-clock time when the frame was created.

### SpeechControlParamsFrame

Broadcast with the current VAD or turn detection parameters at pipeline start and whenever they change at runtime.

**vad\_params** `VADParams | None` (default: None)

Updated VAD parameters.

**turn\_params** `BaseTurnParams | None` (default: None)

Updated turn detection parameters.

## Bot Speaking State

### BotStartedSpeakingFrame

Emitted by the output transport when the bot begins speaking. Broadcast in both directions so processors on either side of the transport can react.

### BotStoppedSpeakingFrame

Emitted by the output transport when the bot finishes speaking. Also broadcast in both directions.

### BotSpeakingFrame

Emitted continuously while the bot is speaking. Processors can use this to suppress idle timeouts or drive visual indicators.

## Connection Status

### BotConnectedFrame

The bot has joined the transport room. Only relevant for SFU-based transports: Daily, LiveKit, HeyGen, and Tavus.

### ClientConnectedFrame

A client or participant has connected to the transport.

## Input Frames

Input frames carry raw data from transport sources into the pipeline. As `SystemFrame`s, they are never discarded during interruptions. Incoming user data must always be processed.

### InputAudioRawFrame

Raw audio received from the transport. Inherits the `audio`, `sample_rate`, `num_channels`, and `num_frames` fields from the [`AudioRawFrame`](https://docs.pipecat.ai/api-reference/server/frames/overview#audiorawframe) mixin.

Inherits from `AudioRawFrame`.

### UserAudioRawFrame

Audio from a specific user in a multi-participant session.

Inherits from `InputAudioRawFrame`.

**user\_id** `str` (default: "")

Identifier for the user who produced this audio.

### InputImageRawFrame

Raw image received from the transport. Inherits `image`, `size`, and `format` from the [`ImageRawFrame`](https://docs.pipecat.ai/api-reference/server/frames/overview#imagerawframe) mixin.

Inherits from `ImageRawFrame`.

### UserImageRawFrame

An image from a specific user, optionally tied to a pending image request.

Inherits from `InputImageRawFrame`.

**user\_id** `str` (default: "")

Identifier for the user who produced this image.

**text** `str | None` (default: None)

Optional text associated with the image.

**append\_to\_context** `bool | None` (default: None)

Whether to append this image to the LLM context.

**run\_llm** `bool | None` (default: None)

Whether appending this image should trigger an LLM completion. `None`
preserves the default behavior of triggering one; only an explicit `False`
suppresses it.

**request** `UserImageRequestFrame | None` (default: None)

The original request frame that triggered this image capture.

### InputFileRawFrame

Raw file received from the transport, usually from an RTVI client. Inherits `file`, `type`, `filename`, and `format` from the [`FileRawFrame`](https://docs.pipecat.ai/api-reference/server/frames/overview#filerawframe) mixin.

Inherits from `FileRawFrame`.

### UserFileRawFrame

A file from a specific user. When `append_to_context` is `True`, the LLM assistant aggregator adds it to the context as a universal `file_base64` or `file_url` message, which each LLM service converts to its provider format. Unsupported MIME types or source combinations raise an error during conversion rather than being dropped; the offending file message is then removed from the context so later requests are not blocked.

Inherits from `InputFileRawFrame`.

**user\_id** `str` (default: "")

Identifier for the user who provided this file.

**text** `str` (default: "")

Text associated with the file.

**append\_to\_context** `bool | None` (default: None)

Whether to append this file to the LLM context.

**custom\_options** `dict | None` (default: None)

Custom LLM-specific options for processing this file, such as `detail` for
OpenAI or `citations` for Bedrock. Not passed to the LLM service, so it has no
effect.

**run\_llm** `bool | None` (default: None)

Whether appending this file should trigger an LLM completion. `None` preserves
the default behavior of triggering one; only an explicit `False` suppresses
it.

### InputTextRawFrame

Text received from the transport, such as a user typing in a chat interface. Inherits the `text` field from `TextFrame`.

Inherits from `TextFrame`.

## DTMF Input

### InputDTMFFrame

A DTMF keypress received from the transport.

Inherits from `DTMFFrame`.

**button** `KeypadEntry` *required*

The DTMF keypad entry that was pressed.

### OutputDTMFUrgentFrame

A DTMF keypress for immediate output, bypassing the normal frame queue. Set `buttons` or `button`; the frame raises `ValueError` when neither is set.

Inherits from `DTMFFrame`.

**button** `KeypadEntry | None` (default: None)

A single DTMF keypad entry to send, equivalent to `buttons=[button]`. Ignored
when `buttons` is set.

**buttons** `list[KeypadEntry] | None` (default: None)

One or more DTMF keypad entries to send.
`OutputDTMFUrgentFrame.from_string("123#")` builds this from a dial string.

## Transport Messages

### InputTransportMessageFrame

A message received from an external transport. The message format is transport-specific.

**message** `Any` *required*

The transport message payload.

### OutputTransportMessageUrgentFrame

An outbound transport message that bypasses the normal queue for immediate delivery.

**message** `Any` *required*

The transport message payload.

## Function Calling

### FunctionCallsStartedFrame

Signals that one or more function calls are about to begin executing.

**function\_calls** `Sequence[FunctionCallFromLLM]` *required*

Sequence of function calls that will be executed.

**group\_id** `str | None` (default: None)

Identifier shared by the tool calls of one LLM response when
`group_parallel_tools` is enabled, and `None` otherwise. The assistant
aggregator uses it to know which calls to wait for before running inference.

### FunctionCallCancelFrame

Signals that a function call was cancelled, typically due to user interruption when the function's `cancel_on_interruption` flag is set.

**function\_name** `str` *required*

Name of the function that was cancelled.

**tool\_call\_id** `str` *required*

Unique identifier for the cancelled function call.

**run\_llm** `bool` (default: False)

Whether to run the LLM after the cancellation. Set only when the call is
cancelled by its own timeout.

### ExternalFunctionCallsStartedFrame

Reports function calls made outside this pipeline, such as by a backend that [`OpenAILiveLLMService`](https://docs.pipecat.ai/api-reference/server/services/s2s/openai-live) delegates to. Nothing in the pipeline acts on the `ExternalFunctionCall*Frame` family; observers such as `RTVIObserver` report them as they report the matching `FunctionCall*Frame`. Each call's later phases arrive as `ExternalFunctionCallInProgressFrame`, `ExternalFunctionCallResultFrame`, and `ExternalFunctionCallCancelFrame`.

**function\_calls** `Sequence[ExternalFunctionCall]` *required*

The calls made. Each `ExternalFunctionCall` has a `function_name` and a
`tool_call_id`.

### ExternalFunctionCallInProgressFrame

An external function call is running.

**function\_name** `str` *required*

Name of the function called.

**tool\_call\_id** `str` *required*

Unique identifier of the call.

**arguments** `Any` *required*

Arguments passed to the function.

### ExternalFunctionCallResultFrame

An external function call produced a result.

**function\_name** `str` *required*

Name of the function called.

**tool\_call\_id** `str` *required*

Unique identifier of the call.

**arguments** `Any` *required*

Arguments passed to the function.

**result** `Any` *required*

The result.

**is\_final** `bool` (default: True)

Whether this result completes the call. `False` marks an intermediate result
in a stream that ends with a final one.

### ExternalFunctionCallCancelFrame

An external function call was cancelled.

**function\_name** `str` *required*

Name of the function called.

**tool\_call\_id** `str` *required*

Unique identifier of the call.

## User Interaction

### UserImageRequestFrame

Requests an image from a specific user, typically to capture a camera frame for vision processing.

**user\_id** `str` *required*

Identifier for the user to capture from.

**text** `str | None` (default: None)

Optional text prompt associated with the image request.

**append\_to\_context** `bool | None` (default: None)

Whether to append the resulting image to the LLM context.

**video\_source** `str | None` (default: None)

Specific video source to capture from.

**function\_name** `str | None` (default: None)

Function name if this request originated from a tool call.

**tool\_call\_id** `str | None` (default: None)

Tool call identifier if this request originated from a tool call.

**result\_callback** `Any | None` (default: None)

Callback to invoke with the captured image result.

### STTMuteFrame

Mutes or unmutes the STT service. While muted, incoming audio is not sent to the STT provider.

**mute** `bool` *required*

`True` to mute, `False` to unmute.

### UserIdleTimeoutUpdateFrame

Updates the user idle timeout at runtime. Setting the timeout to `0` disables idle detection, and setting a positive value enables it. Updates apply immediately: a running idle timer restarts with the new duration, and if the bot is waiting for the user to speak, the timer is armed right away.

**timeout** `float` *required*

New idle timeout in seconds. `0` disables detection.

### UserWaitingTimeoutUpdateFrame

Updates the user waiting timeout at runtime. Setting the timeout to `0` disables waiting detection, and setting a positive value enables it. Updates apply immediately: a running waiting timer restarts with the new duration, and if the user is waiting on background work, the timer is armed right away.

**timeout** `float` *required*

New waiting timeout in seconds. `0` disables detection.

### UserTurnIdleFrame

Broadcast together with the `on_user_turn_idle` event when the user has been idle, with no background work in progress, for the idle timeout.

**quiet\_secs** `float` *required*

How long nothing has been said, in seconds.

### UserWaitingFrame

Broadcast together with the `on_user_waiting` event when the user has waited quietly on background work for the waiting timeout.

**quiet\_secs** `float` *required*

How long nothing has been said, in seconds.

### BackgroundWorkStartedFrame

Marks the start of background work: work the bot runs without blocking the conversation. `LLMService` broadcasts it around an asynchronous function call (`cancel_on_interruption=False`), and `LLMWithBackend` around the work its backend has in flight. A component that dispatches other such work, like a job to another worker, should broadcast the same pair.

**work\_id** `str` *required*

Identifies the work. The matching `BackgroundWorkFinishedFrame` carries the
same ID.

### BackgroundWorkFinishedFrame

Marks the end of background work, whether by result, error, or cancellation.

**work\_id** `str` *required*

The work that finished, as its `BackgroundWorkStartedFrame` named it.

## Diagnostics

### MetricsFrame

Performance metrics collected from processors. Emitted when metrics reporting is enabled in the pipeline configuration.

**data** `List[MetricsData]` *required*

List of metrics data entries.

## Service Metadata

### ServiceMetadataFrame

Base metadata frame broadcast by services at startup, providing information about service capabilities and configuration.

**service\_name** `str` *required*

Name of the service that emitted this metadata.

**user\_turn\_strategies** `UserTurnStrategies | None` (default: None)

The turn strategies the service recommends, when it has an opinion — a service
with its own turn detection uses this to ask for
[`ExternalUserTurnStrategies`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/external-turn-management).

### STTMetadataFrame

Metadata from an STT service, including latency characteristics used for turn detection tuning.

Inherits from `ServiceMetadataFrame`.

**ttfs\_p99\_latency** `float` *required*

P99 latency in seconds for time-to-final-segment. Used by turn detectors to
calibrate wait times.

### LLMServiceMetadataFrame

Broadcast in both directions at pipeline start by an LLM service. Processors on either side, notably `LLMContextAggregatorPair`, read `is_realtime_service` to tell whether a realtime (speech-to-speech) service is in the pipeline and configure themselves accordingly. See [Realtime (Speech-to-Speech) Services](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/external-turn-management.md#realtime-speech-to-speech-services).

Inherits from `ServiceMetadataFrame`.

**is\_realtime\_service** `bool` (default: False)

Whether the broadcasting service is a realtime (speech-to-speech) LLM service.

## RTVI

Frames for the [Real-Time Voice Interface (RTVI)](https://docs.pipecat.ai/api-reference/server/rtvi/introduction.md) protocol, which bridges clients and the pipeline. These frames handle custom messaging between the client and server.

### RTVIServerMessageFrame

Sends a server message to the connected client.

**data** `Any` *required*

The message data to send to the client.

### RTVIFlowNodeEnteredFrame

Tells the connected client that the conversation flow entered a node. Pushed by `FlowManager`; the `RTVIObserver` sends it as a `flow-node-entered` message to clients of RTVI protocol 2.4.0 or later.

**data** `FlowNodeEnteredMessageData` *required*

The node entered (`node`) and how the flow got there: `previous_node`,
`function`, `metadata`, `function_metadata`, and `parent`. Fields with no
value are `None` and left out of the message.

### RTVIClientMessageFrame

A message received from the client, expecting a server response via `RTVIServerResponseFrame`.

**msg\_id** `str` *required*

Unique identifier for the client message.

**type** `str` *required*

The message type.

**data** `Any | None` (default: None)

Optional message data from the client.

### RTVIServerResponseFrame

Responds to an `RTVIClientMessageFrame`. Include the original client message frame to ensure the response is properly correlated. Set the `error` field to respond with an error instead of a normal response.

**client\_msg** `RTVIClientMessageFrame` *required*

The original client message this response is for.

**data** `Any | None` (default: None)

Response data to send to the client.

**error** `str | None` (default: None)

Error message. When set, the client receives an `error-response` instead of a
`server-response`.

## Pipeline Worker Frames

Pipeline worker frames provide a system-priority mechanism for requesting pipeline actions from outside the normal frame flow. They are converted into their corresponding standard frames when processed.

### WorkerSystemFrame

Base class for system-priority worker frames.

### CancelWorkerFrame

Requests immediate pipeline cancellation. Converted to a `CancelFrame` when processed by the pipeline.

Inherits from `WorkerSystemFrame`.

**reason** `Any | None` (default: None)

Optional reason for the cancellation request.

### InterruptionWorkerFrame

Requests a pipeline interruption. Converted to an `InterruptionFrame` when processed.

Inherits from `WorkerSystemFrame`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.