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

# Control Frames

> Reference for ControlFrame types: pipeline lifecycle, response boundaries, service settings, and runtime configuration

ControlFrames signal boundaries, state changes, and configuration updates within the pipeline. They are queued and processed in order alongside DataFrames. ControlFrames are cancelled on `InterruptionFrame` unless their `interruptible` field is False. See the [frames overview](https://docs.pipecat.ai/api-reference/server/frames/overview.md) for base class details and the full frame hierarchy.

## Pipeline Lifecycle

### EndFrame

Signals graceful pipeline shutdown. `EndFrame` is queued with other non-SystemFrames, which allows FrameProcessors to be shut down in order, allowing queued frames ahead of the `EndFrame` to be processed first.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`), so it cannot be cancelled by `InterruptionFrame`.

**reason** `Any | None` (default: None)

Optional reason for the shutdown, passed along for logging or inspection.

### StopFrame

Stops the pipeline but keeps processors in a running state. Like `EndFrame`, `StopFrame` is queued with other non-SystemFrames allowing frames preceding it to be processed first. Useful when you need to halt frame flow without tearing down the entire processor graph.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`).

### OutputTransportReadyFrame

Indicates that the output transport is ready to receive frames. Processors waiting on transport availability can use this as their signal to begin sending.

### HeartbeatFrame

Used for pipeline health monitoring. Processors can observe these to detect stalls or measure latency.

**timestamp** `int`

Timestamp value for the heartbeat.

## Processor Pause/Resume

While a processor is paused, incoming frames accumulate in its internal queue rather than being dropped. Once the processor is resumed, it drains the queue and processes all buffered frames in the order they arrived.

For example, a TTS service created with `pause_frame_processing=True` pauses itself while an audio context is open. If new text frames arrive during playback, they queue up instead of producing overlapping audio. The TTS resumes once every audio context has ended, and the buffered frames are processed in order.

Internally, each processor has two queues: a high-priority input queue for SystemFrames and a process queue for everything else. Pausing blocks the process queue, but SystemFrames continue to flow through the input queue. This is why the typical pattern is for a processor to pause itself and then resume in response to a `SystemFrame`.

### FrameProcessorPauseFrame

Pauses a specific processor. Queued in order, so the processor finishes handling any frames ahead of it before pausing.

**processor** `FrameProcessor`

The processor to pause.

> [!NOTE]
>
> Resuming is handled by
> [`FrameProcessorResumeFrame`](https://docs.pipecat.ai/api-reference/server/frames/system-frames#frameprocessorresumeframe),
> a `SystemFrame`. It travels the high-priority input queue, so it reaches a
> paused processor regardless of what has piled up in the process queue behind
> it.

## User Turn Proposals

### ProposedUserStoppedSpeakingFrame

Proposes that a user turn has ended. Emitted by a component with its own turn detection, typically an STT or realtime LLM service whose provider reports speech boundaries, and resolved into a `UserStoppedSpeakingFrame` by an [`ExternalUserTurnStopStrategy`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies#externaluserturnstopstrategy).

This is a `ControlFrame` so it stays ordered against the final `TranscriptionFrame`. A service pushes that transcript and then proposes the stop, and the turn strategy needs the text in hand to close the turn on. Its start-of-turn counterpart, [`ProposedUserStartedSpeakingFrame`](https://docs.pipecat.ai/api-reference/server/frames/system-frames#proposeduserstartedspeakingframe), is a `SystemFrame` because resolving it broadcasts an interruption.

## LLM Response Boundaries

These frames bracket LLM output, letting downstream processors (aggregators, TTS services, transports) know when a response starts and ends.

### LLMFullResponseStartFrame

Marks the beginning of an LLM response. Followed by one or more `TextFrame`s and terminated by `LLMFullResponseEndFrame`.

The `skip_tts` attribute (`bool | None`, initially `None`) tells the TTS service to skip the response. It isn't a constructor argument, so set it on the frame after construction.

### LLMFullResponseEndFrame

Marks the end of an LLM response.

The `skip_tts` attribute (`bool | None`, initially `None`) tells the TTS service to skip the response. It isn't a constructor argument, so set it on the frame after construction.

### VisionFullResponseStartFrame

Beginning of a vision model response. Inherits from `LLMFullResponseStartFrame`.

### VisionFullResponseEndFrame

End of a vision model response. Inherits from `LLMFullResponseEndFrame`.

### LLMAssistantPushAggregationFrame

Forces the assistant aggregator to commit its buffered text to context immediately, rather than waiting for the normal end-of-response boundary.

## LLM Context Summarization

Frames that coordinate context summarization: compressing conversation history to stay within token limits.

### LLMSummarizeContextFrame

Triggers manual context summarization. Push this frame to request that the LLM summarize the current conversation context.

**config** `LLMContextSummaryConfig | None` (default: None)

Optional configuration controlling summarization behavior.

### LLMContextSummaryRequestFrame

Internal request from the aggregator to the LLM service, asking it to produce a summary. You typically won't push this yourself — the aggregator creates it in response to `LLMSummarizeContextFrame` or automatic summarization triggers.

**request\_id** `str`

Unique identifier for this summarization request.

**context** `LLMContext`

The conversation context to summarize.

**min\_messages\_to\_keep** `int`

Minimum number of recent messages to preserve after summarization.

**target\_context\_tokens** `int`

Maximum token size of the generated summary, passed to the LLM as
`max_tokens`.

**summarization\_prompt** `str`

Prompt instructing the LLM how to summarize.

**summarization\_timeout** `float | None`

Timeout in seconds for the summarization request. `None` applies a default
timeout of 120 seconds.

### LLMContextSummaryResultFrame

The LLM's summarization result, sent back to the aggregator.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`) to ensure the result is never dropped.

**request\_id** `str`

Matches the originating request.

**summary** `str`

The generated summary text.

**last\_summarized\_index** `int`

Index of the last message included in the summary.

**error** `str | None`

Error message if summarization failed, otherwise `None`.

## LLM Thought Frames

Bracket extended thinking output from LLMs that support it (e.g., Claude with extended thinking enabled).

### LLMThoughtStartFrame

Marks the beginning of LLM extended thinking content.

**append\_to\_context** `bool` (default: False)

Whether to append thought content to the conversation context. Raises
`ValueError` if set to `True` without specifying `llm`.

**llm** `str | None` (default: None)

Identifier for the LLM producing the thought. Required when
`append_to_context` is `True`.

### LLMThoughtEndFrame

Marks the end of LLM extended thinking content.

**signature** `Any` (default: None)

Thought signature, if provided by the LLM. Anthropic models include a
signature that must be preserved when appending thoughts back to context.

## Function Calling

### FunctionCallInProgressFrame

Indicates that a function call is currently executing.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`), ensuring it reaches downstream processors even during interruption.

**function\_name** `str`

Name of the function being called.

**tool\_call\_id** `str`

Unique identifier for this tool call.

**arguments** `Any`

Arguments passed to the function.

**cancel\_on\_interruption** `bool` (default: False)

Whether the function call should be cancelled if the user interrupts. When
`False`, the call is treated as asynchronous: the conversation is not held
while it runs, and a result that arrives after the conversation has moved on
(a new user message, developer message, or intermediate update from the call)
is injected via a developer message. Assistant messages do not defer the
result. A result that arrives before then settles in place like a synchronous
call's.

**group\_id** `str | None` (default: None)

Shared identifier for all function calls from the same LLM response batch.
Used to determine when the last call in a group completes so the LLM can be
triggered exactly once.

## TTS State

### TTSStartedFrame

Signals the beginning of a TTS audio response.

**context\_id** `str | None`

Identifier linking this TTS output to its originating context.

**append\_to\_context** `bool` (default: True)

Whether the spoken text for this response will be appended to the LLM context.
When `True`, the assistant aggregator will track this output as an assistant
turn, firing `on_assistant_turn_started` and `on_assistant_turn_stopped`
events.

### TTSStoppedFrame

Signals the end of a TTS audio response.

**context\_id** `str | None`

Identifier linking this TTS output to its originating context.

## Service Settings

Runtime settings updates for LLM, TTS, STT, and other services. These let you change service configuration mid-conversation without rebuilding the pipeline. Push an `LLMUpdateSettingsFrame`, `TTSUpdateSettingsFrame`, or `STTUpdateSettingsFrame` to update the corresponding service. See the [Changing Service Settings at Runtime](https://docs.pipecat.ai/api-reference/server/frames/overview.md#changing-service-settings-at-runtime) pattern for an example.

### ServiceUpdateSettingsFrame

Base frame for runtime service settings updates.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`).

**settings** `Mapping[str, Any]` *deprecated* (default: \{})

*Deprecated since 0.0.104, removed in 2.0.0.* Use `delta` with a typed
settings object instead.

**delta** `ServiceSettings | None` (default: None)

Typed settings delta. Takes precedence over the `settings` dict when both are
provided.

**service** `FrameProcessor | None` (default: None)

Target a specific service instance. When `None`, the frame applies to the
first matching service in the pipeline.

**reach\_inactive\_services** `bool` (default: False)

Whether these settings should reach every service a `ServiceSwitcher` manages,
rather than only the active one. Set this for provider-neutral settings that
must survive a service switch.

### LLMUpdateSettingsFrame

Update LLM service settings at runtime. Inherits from `ServiceUpdateSettingsFrame`.

### TTSUpdateSettingsFrame

Update TTS service settings at runtime. Inherits from `ServiceUpdateSettingsFrame`.

### STTUpdateSettingsFrame

Update STT service settings at runtime. Inherits from `ServiceUpdateSettingsFrame`.

> [!NOTE]
>
> To read a service's current settings, use the read-only `settings` property on
> the service instance: `service.settings.model`. Settings are changed through a
> `ServiceUpdateSettingsFrame`, which applies the change and keeps the service's
> metrics in sync.

## Audio Processing

### AudioBufferStartRecordingFrame

Instructs `AudioBufferProcessor` to start recording audio. This frame can be pushed through the pipeline to start recording on demand. Alternatively, enable `auto_start_recording` in the constructor.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`).

### AudioBufferStopRecordingFrame

Instructs `AudioBufferProcessor` to stop recording and flush any buffered audio. After flushing, triggers the `on_recording_stopped` event.

This frame is uninterruptible (`interruptible: bool = field(default=False, init=False)`).

### VADParamsUpdateFrame

Update Voice Activity Detection parameters at runtime.

**params** `VADParams`

New VAD parameters to apply.

### FilterControlFrame

Base frame for audio filter control. Subclass this for custom filter commands.

### FilterUpdateSettingsFrame

Update audio filter settings. Inherits from `FilterControlFrame`.

**settings** `Mapping[str, Any]`

Filter settings to update.

### FilterEnableFrame

Enable or disable an audio filter. Inherits from `FilterControlFrame`.

**enable** `bool`

`True` to enable the filter, `False` to disable it.

### MixerControlFrame

Base frame for audio mixer control.

### MixerUpdateSettingsFrame

Update audio mixer settings. Inherits from `MixerControlFrame`.

**settings** `Mapping[str, Any]`

Mixer settings to update.

### MixerEnableFrame

Enable or disable an audio mixer. Inherits from `MixerControlFrame`.

**enable** `bool`

`True` to enable the mixer, `False` to disable it.

### VolumeFrame

Set the volume of the output transport's audio. The volume holds until the next `VolumeFrame` and starts at the transport's `audio_out_volume`. Audio plays at the volume times the gain set by `VolumeGainFrame`. The frame takes effect in order with the audio before it, and an interruption doesn't drop it.

**volume** `float`

Multiplier on the audio's samples. `1.0` leaves the audio unchanged, `0.5`
halves it.

### VolumeGainFrame

Set a gain on the output transport's volume for some audio, without changing the volume set by `VolumeFrame`. For example, push `VolumeGainFrame(0.5)` before a `TTSSpeakFrame` and `VolumeGainFrame(1.0)` after it to play that utterance at half volume. The frame takes effect in order with the audio before it, and an interruption doesn't drop it.

**gain** `float`

Multiplier on the volume. `1.0` leaves it unchanged, `0.5` halves it.

## Service Switching

### ServiceSwitcherFrame

Base frame for service switching operations.

### ManuallySwitchServiceFrame

Request a manual switch to a different service instance. Inherits from `ServiceSwitcherFrame`.

**service** `FrameProcessor`

The service to switch to.

### ServiceSwitcherRequestMetadataFrame

Request that a service re-emit its metadata. Useful after switching services to ensure downstream processors have current configuration.

**service** `FrameProcessor`

The service to request metadata from.

## Pipeline Worker Frames

Pipeline worker frames are handled by the pipeline worker, which converts them into the appropriate downstream frame. Push `WorkerFrame`s downstream (the default) so frames queued ahead of them are processed first; pushing them upstream also works. This indirection lets processors request pipeline-level actions without needing direct access to the pipeline worker.

### WorkerFrame

Base frame for worker control.

### EndWorkerFrame

Request graceful pipeline shutdown. The pipeline worker converts this into an `EndFrame` and pushes it downstream. Inherits from `WorkerFrame` and is uninterruptible (`interruptible: bool = field(default=False, init=False)`).

**reason** `Any | None`

Optional reason for the shutdown request.

### StopWorkerFrame

Request pipeline stop while keeping processors alive. Converted to a `StopFrame` downstream. Inherits from `WorkerFrame` and is uninterruptible (`interruptible: bool = field(default=False, init=False)`).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.