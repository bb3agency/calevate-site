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

# Kalpa Text-to-Speech

> KalpaTTSService streams TTS over WebSocket, and KalpaHttpTTSService streams audio over HTTP, using the pipecat-kalpa community package.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Kalpa Labs](https://github.com/kalpalabs)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/kalpalabs/pipecat-kalpa)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

[KalpaTTSService](#kalpattsservice) converts text to speech through Kalpa's
streaming WebSocket API. [KalpaHttpTTSService](#kalpahttpttsservice) uses the
HTTP streaming API. Kalpa Labs maintains both services in `pipecat-kalpa`.
For a walkthrough of TTS in a pipeline, see
[Text-to-Speech](https://docs.pipecat.ai/pipecat/learn/text-to-speech.md).

> [card] [Source Repository](https://github.com/kalpalabs/pipecat-kalpa)
>
> Source code, runnable examples, changelog, and issues

> [card] [Kalpa API Documentation](https://docs.kalpalabs.ai/text-to-speech)
>
> Current models, voices, and HTTP and WebSocket API behavior

The [package README](https://github.com/kalpalabs/pipecat-kalpa#readme) is the
source of truth for the integration's examples and release compatibility.

## Installation

Install the community package from PyPI:

```bash theme={null}
uv add pipecat-kalpa
```

## Prerequisites

Create an API key in the
[Kalpa dashboard](https://kalpalabs.ai/dashboard/keys/).

### Required Environment Variables

* `KALPA_API_KEY`: Your Kalpa API key.

Import the service classes from the community package:

```python theme={null}
from pipecat_kalpa import KalpaHttpTTSService, KalpaTTSService
```

## Configuration

### KalpaTTSService

**api\_key** `str` *required*

Kalpa API key. Raises `ValueError` when empty.

**base\_url** `str` (default: wss\://api.kalpalabs.ai)

WebSocket base URL for the Kalpa API.

**text\_aggregation\_mode** `TextAggregationMode` (default: TextAggregationMode.TOKEN)

How incoming text is aggregated before synthesis. `TOKEN` forwards LLM text as
it arrives; `SENTENCE` aggregates sentences first. Import from
`pipecat.services.tts_service`.

**settings** `KalpaTTSService.Settings | None` (default: None)

Runtime-configurable settings. See [Settings](#settings).

### KalpaHttpTTSService

**api\_key** `str` *required*

Kalpa API key. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.kalpalabs.ai](https://api.kalpalabs.ai))

HTTP base URL for the Kalpa API.

**aiohttp\_session** `aiohttp.ClientSession | None` (default: None)

Shared HTTP session. When `None`, the service creates and closes its own
session. You are responsible for closing a session you provide.

**settings** `KalpaHttpTTSService.Settings | None` (default: None)

Runtime-configurable settings. See [Settings](#settings).

### Settings

Pass settings through `KalpaTTSService.Settings(...)` or
`KalpaHttpTTSService.Settings(...)`. Both expose the following settings:

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str \| None` | `"kalpa-tts-1"` | Public model ID. See [Kalpa models](https://docs.kalpalabs.ai/models). |
| `voice` | `str \| None` | `"18c26f49-9f9c-400c-bec9-7467f28e1db5"` | Named voice ID, defaulting to Arjun. Select a voice offered for your model from Kalpa's [voice catalog](https://docs.kalpalabs.ai/text-to-speech#named-voices). |
| `language` | `Language \| str \| None` | `None` | Guides Pipecat's sentence splitting. It is not sent to Kalpa. |

Use a [`TTSUpdateSettingsFrame`](https://docs.pipecat.ai/pipecat/fundamentals/service-settings) to
change settings during a conversation. Updating `model` or `voice` reconnects
the WebSocket service.

## Usage

### Add Kalpa to a Voice Pipeline

Place the service after your LLM and before the transport output. This example
uses your existing transport, STT, LLM, and context aggregators:

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from pipecat_kalpa import KalpaTTSService

tts = KalpaTTSService(api_key=os.getenv("KALPA_API_KEY"))

pipeline = Pipeline(
    [
        transport.input(),
        stt,
        user_aggregator,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ]
)
```

For a complete runnable example, follow the
[voice agent example](https://github.com/kalpalabs/pipecat-kalpa/blob/v0.1.1/examples/voice.py)
and its instructions in the package README.

### Use HTTP Synthesis

Use the HTTP service in the same pipeline position:

```python theme={null}
import os

from pipecat_kalpa import KalpaHttpTTSService

tts = KalpaHttpTTSService(api_key=os.getenv("KALPA_API_KEY"))
```

## Notes

* **Audio format**: Both services produce 24 kHz mono PCM audio. The output
  transport resamples it to the pipeline's output rate.
* **Interruptions**: Use Pipecat's
  [interruption handling](https://docs.pipecat.ai/pipecat/fundamentals/interruptions.md) to stop playback
  when the user interrupts. `KalpaTTSService` cancels the interrupted response
  and reuses the connection for subsequent speech.

## Event Handlers

`KalpaTTSService` supports the standard
[service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | The WebSocket connection is open. |
| `on_disconnected` | The WebSocket connection is closed. |
| `on_connection_error` | A WebSocket connection error occurs. |

## Compatibility

Tested with Pipecat 1.13.0 through 1.16.0 on Python 3.11, 3.12 and 3.13.
Requires Python 3.11 to 3.14 and Pipecat 1.13 or later.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.