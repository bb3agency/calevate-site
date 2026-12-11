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

# Recipes

> Pipecat code recipes: focused snippets and techniques for common voice agent tasks and pipeline patterns.

## LLM and tools

**Function Calling**

Add function calling to your Pipecat bot. Examples exist for each LLM provider supported in Pipecat.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/getting-started/07-function-calling.py)

**Direct Functions**

Skip the schema boilerplate: pass Python functions straight into the context and let Pipecat derive the tool schema from the signature and docstring.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-direct.py)

**Async Function Calls**

Run long tool calls in the background so the bot keeps talking while the work finishes. Covers `@tool_options`, `on_function_calls_started`, and cancellation on interruption.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-openai-async.py)

**Reasoning Models**

Use a model's thinking/reasoning mode in a voice pipeline, including reasoning alongside function calls. Examples exist for Anthropic, Google, and OpenAI Responses.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/thinking/thinking-anthropic.py)

**Web Search**

Give the agent live web search with `KeenableWebSearch`, so it can answer questions about current events beyond the model's training data.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-keenable-web-search.py)

**MCP Tools**

Use MCP tools to interact with external services.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/mcp/mcp-stdio.py)

**MCP Tools (Streamable HTTP)**

Use MCP tools over Streamable HTTP transport for remote MCP servers.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/mcp/mcp-streamable-http.py)

**Multiple MCP Servers**

Combine tools from multiple MCP servers (stdio and HTTP) in a single bot.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/mcp/mcp-multiple-mcp.py)

## Context and memory

**Summarize Context**

Automatically compress conversation history as it approaches the token limit, preserving in-flight function calls. See [context summarization](https://docs.pipecat.ai/pipecat/fundamentals/context-summarization.md) for configuration, including using a cheaper dedicated LLM for the summary.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/context-summarization/context-summarization-openai.py)

**Persist Context Across Sessions**

Save and restore conversation context so a returning user picks up where they left off. Examples exist for standard LLMs and speech-to-speech models.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/persistent-context/persistent-context-openai.py)

**RAG with Gemini**

Answer questions from a document the model was never trained on, by routing them through a second, cheaper model holding the source in its context window.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/rag/rag-gemini.py)

**Long-Term Memory (Mem0)**

Store and recall memories across conversations with Mem0, so the bot personalizes its greeting and responses based on past interactions.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/rag/rag-mem0.py)

## Speech and audio

**Record Audio**

Collect audio frames from the user and bot for later processing or storage.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/audio/audio-recording.py)

**Play Background Sound**

Play a background sound in your Pipecat bot. The audio is mixed with the transport audio to create a single integrated audio stream.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/audio/audio-bot-background-sound.py)

**Play Sound Effects**

Play sound effects in your Pipecat bot.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/audio/audio-sound-effects.py)

**Speak Text Naturally**

Use `VoiceFormatter` so currency, phone numbers, dates, and acronyms are spoken the way a person would say them — "\$42.50" becomes "forty-two dollars and fifty cents" rather than "dollar sign four two point five zero".

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-voice-formatter.py)

**Custom Text Transforms**

Compose individual text transforms instead of the `VoiceFormatter` bundle, for fine-grained control over which run and in what order.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-text-transforms.py)

**Switch Voices Mid-Response**

Use `PatternPairAggregator` to switch TTS voices inside a single streamed response — a narrator and two characters in one story.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-pattern-pair-voice-switching.py)

**Update Settings at Runtime**

Change STT, TTS, and LLM settings mid-session — voice, model, language, temperature. See [service settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for the API.

[View Recipes →](https://github.com/pipecat-ai/pipecat/tree/main/examples/update-settings)

## Turn management

**Mute User Input**

Specify a strategy for mute to mute user input, allowing the bot to continue without interruption.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-user-mute-strategy.py)

**Wake Phrase**

Use a wake phrase to wake up your Pipecat bot.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-wake-phrase.py)

**Detect an Idle User**

Detect when a user is idle and automatically respond.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-detect-user-idle.py)

**Smart Turn Detection**

Detect when a user has finished speaking and automatically respond. Learn more about [smart-turn model](https://github.com/pipecat-ai/smart-turn).

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-smart-turn-local.py)

**Interruption Strategies**

Learn how to configure interruption strategies for your Pipecat bot.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-interruption-config.py)

**Filter Incomplete Turns**

Use the LLM to detect when the user was cut off mid-thought, suppress the response, and re-engage after a timeout instead of answering half a sentence.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-filter-incomplete-turns.py)

**Classifier Turn Completion**

Use a classifier to keep the turn open when the user was cut off mid-thought or asked for time, so the LLM only answers complete turns.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-classifier-turn-completion.py)

**Custom Turn-Stop Strategy**

Extend a turn-detecting STT's timing with your own stop strategy — hold the turn open for a beat after Deepgram Flux proposes the end, so afterthoughts land in the same user message.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-custom-external-turn-strategy.py)

**User and Bot Turn Events**

Handle user and bot end of turn events to add custom logic after a turn.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-turn-tracking-observer.py)

## Multilingual

**Switch Languages**

A ParallelPipeline example showing how to dynamically switch languages.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-switch-languages.py)

**Live Translation**

Translate the user's speech into another language and speak it back in real time.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-live-translation.py)

## Telephony

**DTMF Keypad Menu**

Build a keypad-driven phone menu with no STT in the pipeline: `DTMFAggregator` turns each key sequence into a transcription the LLM reacts to. See [IVR navigation](https://docs.pipecat.ai/pipecat/fundamentals/ivr.md) for the other direction.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-dtmf-menu.py)

## Vision and video

**Describe Video**

Pass a video frame from a live video stream to a model and get a description.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/vision/vision-openai.py)

**Custom Video Tracks**

Output more than one video track at once — the default camera track plus a second processed track sent to a custom destination.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-processing/video-processing-custom-video-track.py)

## Pipeline and reliability

**Custom Frame Processor**

Write your own `FrameProcessor` to inspect or transform frames as they move through the pipeline. See [custom frame processors](https://docs.pipecat.ai/pipecat/fundamentals/custom-frame-processor.md) for the walkthrough.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-custom-frame-processor.py)

**Switch Services at Runtime**

Put two providers behind a `ServiceSwitcher` and move work between them mid-session, manually or on failure.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-service-switcher.py)

**Handle Service Failures**

React to processor health with `is_usable` and `on_usable_changed`: fall back to a second TTS provider when the first stops working, and end the bot only when the last one is gone.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-processor-usable.py)

**Share App Resources**

Pass database handles, HTTP clients, or per-user state through `PipelineWorker(app_resources=...)` and read them from tool handlers and custom processors.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-app-resources.py)

## Debugging and observability

**Capture Transcripts**

Capture user and bot transcripts for later processing or storage.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/turn-management/turn-management-user-assistant-turns.py)

**Collect Emails**

Parse user email from the LLM response.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-user-email-gathering.py)

**Debug with an Observer**

Learn how to debug your Pipecat bot with an Observer by observing frames flowing through the pipeline.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/observability/observability-observer.py)

**Pipeline Heartbeats**

Enable heartbeat frames to detect a stalled or blocked pipeline in production.

[View Recipe →](https://github.com/pipecat-ai/pipecat/blob/main/examples/observability/observability-heartbeats.py)

**Live Debugger (Whisker)**

A live graphical debugger for the Pipecat voice and multimodal conversational AI framework. It lets you visualize pipelines and debug frames in real time — so you can see exactly what your bot is thinking and doing.

[View Recipe →](https://github.com/pipecat-ai/whisker)

***

## 💡 Need Help Getting Started?

> [card] [More Recipes](https://github.com/pipecat-ai/pipecat/tree/main/examples)
>
> Browse all recipes on GitHub

> [card] [Examples](https://docs.pipecat.ai/pipecat/examples/overview.md)
>
> Browse complete applications

> [card] [Discord Community](https://discord.gg/pipecat)
>
> Get help from the community


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.