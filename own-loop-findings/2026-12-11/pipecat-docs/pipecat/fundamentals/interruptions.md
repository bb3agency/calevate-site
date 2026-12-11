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

# Interruptions

> How Pipecat stops the bot when the user speaks, what happens to in-flight LLM and TTS output, and how to control it.

Interruptions (also called barge-in) let the user talk over the bot. When the user starts speaking while the bot is talking, the bot stops immediately, in-flight work is cancelled, and the pipeline is ready for the new user input.

Interruptions are **enabled by default**. This page explains how they work under the hood, what ends up in the conversation context, and how to configure or trigger them yourself.

> [!TIP]
>
> Looking for how Pipecat decides *when* a user turn starts and ends? See
> [Speech Input & Turn Detection](https://docs.pipecat.ai/pipecat/learn/speech-input.md) and [User Turn
> Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md).
> This page covers what happens *after* an interruption is triggered.

## What happens when the user interrupts

When a [user turn start strategy](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#start-strategies) triggers with `enable_interruptions=True` (the default), the user aggregator broadcasts an `InterruptionFrame` both upstream and downstream through the pipeline. From there:

**1. Every processor cancels its current work**

`InterruptionFrame` is a
[SystemFrame](https://docs.pipecat.ai/api-reference/server/frames/system-frames.md), so each processor
handles it immediately instead of waiting behind queued frames. Each
processor cancels its processing task and discards queued `DataFrame`s and
`ControlFrame`s. Frames with `interruptible=False` (like
`FunctionCallResultFrame` and `EndFrame`) are preserved and still processed.

**2. The LLM stops generating**

The in-flight LLM completion is cancelled mid-stream. Any registered
function calls with `cancel_on_interruption=True` are cancelled and emit a
`FunctionCallCancelFrame`. See [Function
Calling](https://docs.pipecat.ai/pipecat/learn/function-calling.md) for details.

**3. TTS clears its buffers**

The TTS service stops synthesizing, clears its text aggregation and word
timestamps, and drops pending output.

**4. The transport flushes unplayed audio**

The output transport drains its audio queue, discarding audio that was
generated but not yet played. If a background audio mixer is active, the
transport drains only the bot's speech so the background audio keeps playing
without a gap.

The result: the bot goes silent within roughly one audio write, and the pipeline is clean and ready for the user's new turn.

The bot can also start answering before a turn ends: the LLM runs to check the turn when [filtering incomplete turns](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/filter-incomplete-turns.md), and to answer an [eager end of turn](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies). If the user speaks again before the turn ends, that answer is void, so the user aggregator broadcasts an `InterruptionFrame` and cancels it the same way. A turn started with `enable_interruptions=False` broadcasts a [`UserTurnResponseCancelFrame`](https://docs.pipecat.ai/api-reference/server/frames/system-frames#userturnresponsecancelframe) instead, which withdraws an eager answer.

## What ends up in the context

A common question: if the bot is cut off mid-sentence, what does the LLM context contain?

**Only the words that were actually spoken.** As the bot speaks, the output transport pushes `TTSTextFrame`s downstream in sync with audio playback. Text that never played never reaches the assistant context aggregator. On interruption, the aggregator commits the partial, spoken-so-far text to the context as the assistant message.

This means the LLM's next completion sees an accurate transcript of the conversation: the bot's message ends where the user cut it off, not where the LLM's generation ended.

You can observe this with the `on_assistant_turn_stopped` event, which reports the committed text and whether the turn was interrupted:

```python theme={null}
@assistant_aggregator.event_handler("on_assistant_turn_stopped")
async def on_assistant_turn_stopped(aggregator, message):
    if message.interrupted:
        print(f"Bot was cut off after saying: {message.content}")
```

### Interruptions with no transcript

When the user interrupts but nothing is transcribed — a cough, background noise, or speech the STT could not recognize — the bot stops talking but the context has no new user message. By default, the aggregator runs the LLM once, so the bot asks the user to repeat or picks up where it left off. This prevents the conversation from stalling mid-response.

Configure this behavior with the [`empty_user_turn`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies#param-empty-user-turn) parameter on `LLMUserAggregatorParams`. Set it to `None` to leave such turns unanswered, or customize the prompts with `EmptyUserTurnConfig`.

## Controlling interruptions

**Let the bot finish speaking** with [user input muting](https://docs.pipecat.ai/pipecat/fundamentals/user-input-muting.md). Mute strategies block user audio, transcriptions, and interruption signals while active, so speech over the bot is discarded rather than answered later. Use `AlwaysUserMuteStrategy` to mute whenever the bot is speaking, or `FirstSpeechUserMuteStrategy` to protect just the introduction:

```python theme={null}
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.turns.user_mute import AlwaysUserMuteStrategy

user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_mute_strategies=[AlwaysUserMuteStrategy()],
    ),
)
```

**Require a minimum number of words** so short utterances like "okay" or "yeah" don't interrupt the bot. This is configured on the [user turn start strategy](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#start-strategies):

```python theme={null}
from pipecat.turns.user_start import MinWordsUserTurnStartStrategy

start_strategy = MinWordsUserTurnStartStrategy(min_words=3)
```

**Filter out backchannels with a model.** The [Krisp VIVA Interruption Prediction strategy](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#krispvivaipuserturnstartstrategy) distinguishes genuine interruptions from acknowledgments like "uh-huh".

**Disable interruptions** so in-flight work is never cancelled:

```python theme={null}
from pipecat.turns.user_start import VADUserTurnStartStrategy

start_strategy = VADUserTurnStartStrategy(enable_interruptions=False)
```

When an STT service with built-in turn detection drives turns, it routes its own `should_interrupt` setting to the strategies it requests, so pass `should_interrupt=False` to the service instead. See [External Turn Management](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/external-turn-management.md#external-services).

> [!WARNING]
>
> Disabling interruptions does not ignore the user. Speech over the bot is still
> transcribed and processed as a normal user turn — the bot's reply is queued
> and plays as soon as the current speech finishes. If you want the bot to
> finish speaking *and* discard what the user said over it, use mute strategies
> instead.

## Triggering an interruption yourself

Sometimes the bot should stop itself: a timeout fires, an external event arrives, or your own logic decides the current response is no longer relevant.

From inside a custom `FrameProcessor`, broadcast the interruption directly:

```python theme={null}
await self.broadcast_interruption()
```

From code that has a reference to a processor or the worker, you can also push an `InterruptionWorkerFrame`. The pipeline worker converts it into an `InterruptionFrame` and sends it through the whole pipeline:

```python theme={null}
from pipecat.frames.frames import InterruptionWorkerFrame

await worker.queue_frame(InterruptionWorkerFrame())
```

Both approaches run the same interruption flow described above: the bot stops speaking, in-flight work is cancelled, and the spoken-so-far text is committed to context.

## Speech-to-speech services

Realtime speech-to-speech services (like Gemini Live and OpenAI Realtime) handle interruption detection on the provider side. In these pipelines, the service emits the speaking events and Pipecat's aggregators follow along using [external turn strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstartstrategy). The provider decides when the user barged in; Pipecat still flushes local audio output so the bot goes silent right away.

## Related

* [Speech Input & Turn Detection](https://docs.pipecat.ai/pipecat/learn/speech-input.md) - how user turns are detected
* [User Turn Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md) - full strategy reference
* [User Input Muting](https://docs.pipecat.ai/pipecat/fundamentals/user-input-muting.md) - suppress user input while the bot speaks
* [System Frames](https://docs.pipecat.ai/api-reference/server/frames/system-frames.md) - `InterruptionFrame` reference


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.