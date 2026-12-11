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

# Filter Incomplete User Turns

> Use LLM-based detection to suppress responses when users are cut off mid-thought

## Overview

Filter Incomplete Turns is an LLM-powered feature that detects when a user's conversational turn was incomplete (they were cut off or need time to think) and suppresses the bot's response accordingly. Instead of responding to partial input, the bot waits for the user to continue, then automatically re-engages if they remain silent.

This creates more natural conversations by:

* Preventing the bot from responding to incomplete thoughts
* Giving users time to finish speaking without interruption
* Automatically prompting users to continue after pauses

For an LLM that doesn't follow the markers well, a classifier can decide instead. See [`ClassifierUserTurnStrategies`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies#classifieruserturnstrategies).

## How It Works

When enabled, the LLM outputs a turn completion marker as the first character of every response:

| Marker | Meaning | Bot Behavior |
| - | - | - |
| `●` | **Complete** - User finished their thought | Respond normally |
| `◐` | **Incomplete Short** - User was cut off mid-sentence | Suppress response, wait 5s, then prompt |
| `○` | **Incomplete Long** - User needs time to think | Suppress response, wait 10s, then prompt |

The system automatically:

1. Injects turn completion instructions into the LLM's system prompt
2. Detects markers in the LLM's streaming response
3. Suppresses bot speech for incomplete turns
4. Starts a timeout based on the incomplete type
5. Re-prompts the LLM when the timeout expires

When using an `LLMSwitcher`, the startup configuration reaches every LLM the switcher manages, ensuring that whichever LLM becomes active later is already configured to output turn markers.

> [!NOTE]
>
> The public
> [`on_user_turn_stopped`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/turn-events#on_user_turn_stopped)
> event fires only after the LLM confirms the turn is complete (`●`). The
> detector that ends speech (e.g. smart turn) instead runs LLM inference.
> Observers, transcript appenders, and UI indicators that should react to a
> finalized turn stay quiet on `◐` / `○` markers. A turn marked `◐` or `○` stays
> open until the user is re-prompted, after `incomplete_short_timeout` or
> `incomplete_long_timeout`, rather than ending on `user_turn_stop_timeout`.

## Configuration

Enable the feature by passing `FilterIncompleteUserTurnStrategies` as the `user_turn_strategies` on `LLMUserAggregatorParams` when creating an `LLMContextAggregatorPair`:

```python theme={null}
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

context = LLMContext(messages)
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_turn_strategies=FilterIncompleteUserTurnStrategies(),
    ),
)
```

### FilterIncompleteUserTurnStrategies

`FilterIncompleteUserTurnStrategies` is a [`UserTurnStrategies`](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies) specialization. It keeps your detector chain (the defaults, or any strategies you pass via `start`/`stop`) and appends an `LLMTurnCompletionUserTurnStopStrategy` that gates the public `on_user_turn_stopped` event on the LLM's `●` verdict. Once the detector stop strategies have decided the user stopped, the turn's inference runs and the LLM gate decides from it. It works with either `stop_mode`.

To use it on top of the stop strategies a service recommends, such as an STT service's own turn detection, pass `UserTurnStrategiesParams(stop_merge_mode=MergeMode.EXTEND)` as `user_turn_strategies_params`. With an eager end of turn, the speculative answer goes out once the transcript commits and the LLM marks the turn complete, in either order, and `◐` or `○` withdraws it.

**config** `UserTurnCompletionConfig | None` (default: None)

Optional configuration object for customizing turn completion behavior
(instructions, incomplete-turn timeouts, and re-prompts). If not provided,
default values are used.

**start** `list[BaseUserTurnStartStrategy] | None` (default: None)

Start strategies for detecting when the user begins speaking. `None` uses the
standard start strategies.

**stop** `list[BaseUserTurnStopStrategy] | None` (default: None)

Detector stop strategies that decide the user stopped, which runs the turn's
inference. The LLM gate is appended after them. `None` uses AI-powered smart
turn detection.

### Deprecated parameters

The following `LLMUserAggregatorParams` fields predate `FilterIncompleteUserTurnStrategies`. They still work for one release — setting either auto-translates to `FilterIncompleteUserTurnStrategies` and emits a `DeprecationWarning` — but new code should configure the feature via `user_turn_strategies` instead.

**filter\_incomplete\_user\_turns** `bool` *deprecated* (default: False)

*Deprecated since 1.2.0, removed in 2.0.0.* Use
`user_turn_strategies=FilterIncompleteUserTurnStrategies()` instead. Setting
only this field turns on the markers but doesn't re-prompt a user who goes
quiet after `◐` or `○`.

**user\_turn\_completion\_config** `UserTurnCompletionConfig` *deprecated* (default: None)

*Deprecated since 1.2.0, removed in 2.0.0.* Pass the config directly to
`FilterIncompleteUserTurnStrategies(config=...)` instead.

The same two fields on `LLMSettings` are deprecated since 1.7.0 and removed in 2.0.0. A settings update that sets either one warns, and installs or configures the `LLMTurnCompletionLLMExtension` (`pipecat.turns.user_stop.llm_turn_completion`) on the service. Use `FilterIncompleteUserTurnStrategies` instead.

## UserTurnCompletionConfig

Use `UserTurnCompletionConfig` to customize timeouts, prompts, and instructions. Pass it to `FilterIncompleteUserTurnStrategies` via `config`:

```python theme={null}
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_turn_strategies=FilterIncompleteUserTurnStrategies(
            config=UserTurnCompletionConfig(
                incomplete_short_timeout=5.0,
                incomplete_long_timeout=10.0,
                incomplete_short_prompt="Custom prompt for short pauses...",
                incomplete_long_prompt="Custom prompt for long pauses...",
                instructions="Custom turn completion instructions...",
            ),
        ),
    ),
)
```

### Parameters

**complete\_marker** `str` (default: ●)

Marker the LLM emits when the user turn is complete. It is generated before
any speakable text, so prefer a character that is a single token in the
model's tokenizer.

**incomplete\_short\_marker** `str` (default: ◐)

Marker for a turn cut off mid-thought.

**incomplete\_long\_marker** `str` (default: ○)

Marker for a user who needs more time.

**incomplete\_short\_timeout** `float` (default: 5.0)

Seconds to wait after detecting `◐` (incomplete short) before re-prompting the
LLM. Use shorter values for more responsive re-engagement.

**incomplete\_long\_timeout** `float` (default: 10.0)

Seconds to wait after detecting `○` (incomplete long) before re-prompting the
LLM. Use longer values to give users more time to think.

**incomplete\_short\_prompt** `str` (default: ...)

System prompt sent to the LLM when the short timeout expires. Should instruct
the LLM to generate a brief, natural prompt encouraging the user to continue.

**incomplete\_long\_prompt** `str` (default: ...)

System prompt sent to the LLM when the long timeout expires. Should instruct
the LLM to generate a friendly check-in message.

**instructions** `str` (default: ...)

Complete turn completion instructions appended to the system prompt. Override
this to customize how the LLM determines turn completeness. If not provided,
the default instructions are rendered from the configured markers.

## Markers Explained

### Complete (●)

The user has provided enough information for a meaningful response:

```
User: "I'd go to Japan because I love the culture and food."
LLM: "● Japan is a wonderful choice! The blend of ancient traditions..."
```

The `●` marker tells the system to push the response normally. The marker itself is persisted to the conversation context (so the LLM stays consistent on later turns) but is not spoken or included in transcripts.

### Incomplete Short (◐)

The user was cut off mid-sentence and will likely continue soon:

```
User: "I'd go to Japan because I love"
LLM: "◐"
```

The `◐` marker suppresses the bot's response entirely. After 5 seconds (configurable), the LLM is prompted to re-engage with something like "Go ahead, I'm listening."

### Incomplete Long (○)

The user needs more time to think or explicitly asked for time:

```
User: "That's a good question. Let me think..."
LLM: "○"
```

The `○` marker also suppresses the response, but waits 10 seconds (configurable) before prompting. This handles cases like:

* "Hold on a second"
* "Let me think about that"
* "Hmm, that's interesting..."

## Usage Examples

### Basic Usage

Enable turn completion with default settings:

```python theme={null}
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

messages = [
    {
        "role": "developer",
        "content": "You are a helpful assistant...",
    }
]

context = LLMContext(messages)
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_turn_strategies=FilterIncompleteUserTurnStrategies(),
    ),
)
```

> [!NOTE]
>
> You don't need to modify your system prompt. Turn completion instructions are
> automatically appended when `FilterIncompleteUserTurnStrategies` is
> configured.

### Custom Timeouts

Adjust timeouts for your use case:

```python theme={null}
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_turn_strategies=FilterIncompleteUserTurnStrategies(
            config=UserTurnCompletionConfig(
                incomplete_short_timeout=3.0,  # More responsive
                incomplete_long_timeout=20.0,  # More patient
            ),
        ),
    ),
)
```

### Custom Prompts

Customize what the LLM says when re-engaging:

```python theme={null}
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_turn_strategies=FilterIncompleteUserTurnStrategies(
            config=UserTurnCompletionConfig(
                incomplete_short_prompt="""The user paused briefly.
Generate a contextual prompt to encourage them to continue.
Respond with ● followed by your message.""",
                incomplete_long_prompt="""The user has been quiet for a while.
Generate a friendly check-in.
Respond with ● followed by your message.""",
            ),
        ),
    ),
)
```

> [!WARNING]
>
> Custom prompts must instruct the LLM to respond with `●` followed by the
> message. This ensures the re-engagement message is spoken normally.

### With Smart Turn Detection

Combine with smart turn detection for better end-of-turn detection:

Smart turn detection is the default detector chain, so `FilterIncompleteUserTurnStrategies()` already uses it. To configure the analyzer explicitly, pass it as a `stop` strategy — it's wrapped as an inference trigger automatically:

```python theme={null}
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        user_turn_strategies=FilterIncompleteUserTurnStrategies(
            stop=[
                TurnAnalyzerUserTurnStopStrategy(
                    turn_analyzer=LocalSmartTurnAnalyzerV3()
                )
            ],
        ),
    ),
)
```

> [!TIP]
>
> Smart turn detection helps determine when the user stops speaking, while turn
> completion filtering determines whether to respond. They work well together
> for natural conversations.

## Transcripts

Turn completion markers are automatically stripped from assistant transcripts emitted via the `on_assistant_turn_stopped` event. Your transcript handlers will receive clean text without markers:

```python theme={null}
@assistant_aggregator.event_handler("on_assistant_turn_stopped")
async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
    # message.content will be "Japan is a wonderful choice!"
    # NOT "● Japan is a wonderful choice!"
    # Markers are automatically stripped from transcripts
    if message.content:
        print(f"Assistant: {message.content}")
    if message.interrupted:
        print("(Turn was interrupted)")
```

## Supported LLM Services

Turn completion detection works with any LLM service that inherits from `LLMService`:

* OpenAI (`OpenAILLMService`)
* Anthropic (`AnthropicLLMService`)
* Google Gemini (`GoogleLLMService`)
* AWS Bedrock (`AWSBedrockLLMService`)
* And other compatible services

Realtime speech-to-speech services (such as OpenAI Realtime, Gemini Live, and AWS Nova Sonic) also inherit from `LLMService`, but they never read the turn markers, so the feature doesn't work with them.

## Graceful Degradation

If the LLM fails to output a turn marker:

1. The system logs a warning indicating markers were expected but not found
2. The buffered text is pushed normally to avoid losing the response
3. The conversation continues without interruption

This ensures the feature doesn't break conversations if the LLM occasionally disobeys instructions.

## Related

* [User Turn Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md) - Configure turn detection
* [Smart Turn Detection](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/smart-turn-overview.md) - AI-powered end-of-turn detection
* [Transcriptions](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/transcriptions.md) - Working with conversation transcripts
* [Wait Reassurance](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/wait-reassurance.md) - Keep the conversation from going silent during background work


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.