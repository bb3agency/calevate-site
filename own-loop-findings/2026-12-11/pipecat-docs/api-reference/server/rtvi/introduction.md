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

# RTVI (Real-Time Voice Interaction)

> Build real-time voice and multimodal applications with Pipecat’s RTVI protocol

Pipecat's RTVI (Real-Time Voice Interaction) protocol provides a standardized communication layer between clients and servers for building real-time voice and multimodal applications. It handles the synchronization of user and bot interactions, transcriptions, LLM processing, and text-to-speech delivery.

This page provides an overview of RTVI from the server's perspective and how to use it in your bot applications.

> [card] [RTVI Protocol](https://docs.pipecat.ai/api-reference/standards/rtvi-standard)
>
> A complete specification of the RTVI protocol for client-server communication.

## Architecture

RTVI operates with two primary components:

1. [**RTVIProcessor**](https://docs.pipecat.ai/api-reference/server/rtvi/rtvi-processor.md) - A frame processor residing in the pipeline that serves as the entry point for sending and receiving messages to/from the client.

2. [**RTVIObserver**](https://docs.pipecat.ai/api-reference/server/rtvi/rtvi-observer.md) - An observer that monitors pipeline events and translates them into client-compatible messages, handling:
   * Speaking state changes
   * Transcription updates
   * LLM responses
   * TTS events
   * Performance metrics

> [!NOTE]
>
> RTVI is enabled by default. When you create a `PipelineWorker`, it
> automatically adds `RTVIProcessor` to the start of your pipeline and registers
> an `RTVIObserver`. The default `on_client_ready` handler calls
> `set_bot_ready()` automatically.

## Basic Example

With automatic RTVI setup, your pipeline code can focus on core functionality:

```python theme={null}
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.workers.runner import WorkerRunner

pipeline = Pipeline(
    [
        transport.input(),
        stt,
        context_aggregator.user(),
        llm,
        tts,
        transport.output(),
        context_aggregator.assistant(),
    ]
)

# Add the RTVIObserver to your pipeline worker
worker = PipelineWorker(
    pipeline,
    params=PipelineParams(
        enable_metrics=True,
        enable_usage_metrics=True,
    ),
)

# Access the RTVI processor via worker.rtvi
@worker.rtvi.event_handler("on_client_ready")
async def on_client_ready(rtvi):
    # set_bot_ready() is called automatically, add custom logic here
    await worker.queue_frames([LLMRunFrame()])

# Handle participant disconnection
@transport.event_handler("on_participant_left")
async def on_participant_left(transport, participant, reason):
    await worker.cancel()

# Run the pipeline
runner = WorkerRunner()
await runner.add_workers(worker)
await runner.run()
```

## Customizing RTVI

You can customize RTVI behavior through `PipelineWorker` parameters:

```python theme={null}
from pipecat.processors.frameworks.rtvi import RTVIProcessor, RTVIObserverParams

worker = PipelineWorker(
    pipeline,
    rtvi_processor=RTVIProcessor(),  # Provide your own processor
    rtvi_observer_params=RTVIObserverParams(...),  # Customize observer
)
```

To disable RTVI entirely:

```python theme={null}
worker = PipelineWorker(pipeline, enable_rtvi=False)
```

## Protocol Flow

1. Client connects and sends a `client-ready` message
2. Server responds with `bot-ready`, which includes the bot's `capabilities` (`audio_in`, `audio_out`, `video_in`, `screen_in`, `video_out`, `metrics`) so clients can show only the UI that applies, such as hiding video panels for a voice-only bot. A field the bot can't determine is omitted, and the client keeps its default.
3. Client and server exchange real-time events:
   * Speaking state changes (`user/bot-started/stopped-speaking`)
   * Transcriptions (`user-transcription/bot-output`)
   * LLM processing (`bot-llm-started/stopped`, `bot-llm-text`, `llm-function-call`)
   * TTS events (`bot-tts-started/stopped`, `bot-tts-text`, `bot-tts-audio`)

## Key Components

> [card] [RTVIProcessor](https://docs.pipecat.ai/api-reference/server/rtvi/rtvi-processor.md)
>
> Handle client messages and the client-ready handshake

> [card] [RTVIObserver](https://docs.pipecat.ai/api-reference/server/rtvi/rtvi-observer.md)
>
> Translate internal pipeline events to standardized client messages

## Client Integration

RTVI is implemented in Pipecat client SDKs, providing a high-level API to interact with the protocol. Visit the Pipecat Client SDKs documentation:

> [card] [Client SDKs](https://docs.pipecat.ai/client/introduction.md)
>
> Learn how to implement RTVI on the client-side with our JavaScript, React, and
> mobile SDKs


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.