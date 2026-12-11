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

# AGI One Realtime

> Connect Pipecat's built-in realtime client to the AGI One speech-to-speech (S2S) API, choose Standard or Fast, and stream audio.

> [!NOTE]
>
> **Community-maintained integration.** AGI One maintains the hosted speech
> service and this setup guide. Pipecat maintains the [OpenAI Realtime
> client](https://docs.pipecat.ai/api-reference/server/services/s2s/openai.md). See [community
> integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md) for the
> support policy.

[AGI One Realtime](https://realtime.agioneos.com/) accepts microphone audio and returns spoken replies over a WebSocket.
[Try a free voice conversation](https://realtime.agioneos.com/playground#free) or [read the API documentation](https://realtime.agioneos.com/docs).

## Installation

Install Pipecat with the OpenAI extra:

```bash theme={null}
uv add "pipecat-ai[openai]==1.18.0"
```

Create an AGI One API key in the [developer console](https://realtime.agioneos.com/console).
Set `AGIONE_API_KEY` in your Python server environment.

## Configuration

Pass `wss://realtime.agioneos.com/v1/realtime` as the base URL. Pipecat appends the model query parameter.
Use `agione-realtime-1` for Standard or `agione-realtime-1-fast` for Fast. Start a new connection to switch models.
The following configuration requests 24 kHz mono PCM audio in both directions, the `ivy` voice, and server-side turn detection.

```python theme={null}
import os

from pipecat.services.openai.realtime import events
from pipecat.services.openai.realtime.llm import OpenAIRealtimeLLMService

speech = OpenAIRealtimeLLMService(
    base_url="wss://realtime.agioneos.com/v1/realtime",
    api_key=os.environ["AGIONE_API_KEY"],
    settings=OpenAIRealtimeLLMService.Settings(
        model="agione-realtime-1",
        session_properties=events.SessionProperties(
            audio=events.AudioConfiguration(
                input=events.AudioInput(
                    format=events.PCMAudioFormat(),
                    turn_detection=events.SemanticTurnDetection(eagerness="auto"),
                ),
                output=events.AudioOutput(format=events.PCMAudioFormat(), voice="ivy"),
            ),
        ),
    ),
)
```

## Pipeline

With an audio-enabled Pipecat transport, connect its microphone and speaker to the service.
Use a 24 kHz sample rate in both directions when constructing the worker:

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair

user, assistant = LLMContextAggregatorPair(LLMContext())
pipeline = Pipeline([transport.input(), user, speech, transport.output(), assistant])
worker = PipelineWorker(
    pipeline,
    params=PipelineParams(audio_in_sample_rate=24000, audio_out_sample_rate=24000),
)
```

## Compatibility

These examples target Pipecat 1.18.0. Both model configurations have been exercised in local protocol tests with synthetic audio.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.