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

# Azure Speech-to-Text

> AzureSTTService runs continuous real-time STT on the Azure Cognitive Services Speech SDK, with custom endpoints and broad language support.

## Overview

`AzureSTTService` provides real-time speech recognition using Azure's Cognitive Services Speech SDK with support for continuous recognition, extensive language support, and configurable audio processing for enterprise applications.

> [card] [Azure STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.azure.stt.html)
>
> Pipecat's API methods for Azure Speech integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-azure.py)
>
> Complete example with Azure services integration

> [card] [Azure Speech Documentation](https://docs.microsoft.com/en-us/azure/cognitive-services/speech-service/speech-to-text)
>
> Official Azure Speech Service documentation and features

> [card] [Azure Portal](https://portal.azure.com/)
>
> Create Speech Services resource and get API keys

## Installation

To use Azure Speech services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[azure]"
```

## Prerequisites

### Azure Account Setup

Before using Azure STT services, you need:

1. **Azure Account**: Sign up at [Azure Portal](https://portal.azure.com/)
2. **Speech Services Resource**: Create a Speech Services resource in Azure
3. **API Credentials**: Get your API key and region from the resource

### Required Environment Variables

* `AZURE_SPEECH_API_KEY`: Your Azure Speech API key
* `AZURE_SPEECH_REGION`: Your Azure Speech region (required unless using `private_endpoint`)

## Configuration

**api\_key** `str` *required*

Azure Cognitive Services subscription key.

**region** `str` (default: None)

Azure region for the Speech service (e.g., `"eastus"`, `"westus2"`). Required
unless `private_endpoint` is provided.

**language** `Language` *deprecated* (default: Language.EN\_US)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AzureSTTService.Settings(...)` instead.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**private\_endpoint** `str` (default: None)

Private endpoint for STT behind firewall. Enables use in private networks.
When provided, `region` becomes optional (takes priority if both are
specified). See [Azure Speech private link
documentation](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-private-link?tabs=portal)
for setup details.

**endpoint\_id** `str` (default: None)

Custom model endpoint ID. Use this for custom speech models deployed in Azure.

**settings** `AzureSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float` (default: AZURE\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `AzureSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`; a change to `language`, `profanity`, `segmentation_silence_timeout_ms`, or `post_processing_option` restarts recognition. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN_US` | Language for speech recognition. *(Inherited from base STT settings.)* |
| `profanity` | `"raw" \| "masked" \| "removed"` | `None` | How Azure handles profanity in transcripts. `"raw"` returns text as recognized with no masking, `"masked"` replaces profane words with `****` (Azure default), `"removed"` drops profane words. Default `None` keeps Azure SDK default (`"masked"`). Use `"raw"` for non-English deployments where Azure's profanity filter over-eagerly masks ordinary words. |
| `segmentation_silence_timeout_ms` | `int` | `None` | How much silence Azure allows inside a phrase, in milliseconds, before it finalizes the recognition and emits a transcript. Azure accepts 100–5000; its default is 500. Lower values finalize sooner, at the cost of splitting phrases that contain pauses; higher values keep slow or hesitant speech in one transcript. See [phrase segmentation](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-recognize-speech#change-how-silence-is-handled) for configuration details. |
| `post_processing_option` | `"TrueText" \| "PostRefinement"` | `None` | Post-processing Azure applies to results; only one applies at a time. `"TrueText"` applies display formatting. `"PostRefinement"` replaces each segment's final transcript with a more accurate one built from broader audio context, leaving interim results untouched; very short phrases often come back unchanged. `None` keeps Azure's default. See [post-processing](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-post-processing). |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.azure.stt import AzureSTTService

stt = AzureSTTService(
    api_key=os.getenv("AZURE_SPEECH_API_KEY"),
    region=os.getenv("AZURE_SPEECH_REGION"),
)
```

### With Custom Language

```python theme={null}
from pipecat.services.azure.stt import AzureSTTService
from pipecat.transcriptions.language import Language

stt = AzureSTTService(
    api_key=os.getenv("AZURE_SPEECH_API_KEY"),
    region="westus2",
    settings=AzureSTTService.Settings(
        language=Language.FR,
    ),
)
```

### With Profanity Filtering

```python theme={null}
from pipecat.services.azure.stt import AzureSTTService

# Disable profanity masking for non-English deployments
stt = AzureSTTService(
    api_key=os.getenv("AZURE_SPEECH_API_KEY"),
    region="westus2",
    settings=AzureSTTService.Settings(
        profanity="raw",  # No masking
    ),
)
```

## Notes

* **SDK-based (not WebSocket)**: Unlike most other STT services in Pipecat, Azure STT uses the Azure Cognitive Services Speech SDK rather than a raw WebSocket connection. Recognition callbacks run on SDK-managed threads and are bridged to asyncio via `asyncio.run_coroutine_threadsafe`.
* **Continuous recognition**: The service uses Azure's `start_continuous_recognition_async` for always-on transcription. It provides both interim (`recognizing`) and final (`recognized`) results automatically.
* **Finalized transcripts**: Azure's `RecognizedSpeech` events are marked as finalized (`TranscriptionFrame(finalized=True)`). This enables downstream user-turn stop strategies (e.g., `SpeechTimeoutUserTurnStop`) to take their fast-path instead of waiting for VAD events, which may not arrive on short utterances.
* **Custom endpoints**: Use the `endpoint_id` parameter to point to a custom speech model deployed in your Azure subscription for domain-specific accuracy improvements.
* **Region vs private endpoint**: Either `region` or `private_endpoint` must be provided. If both are specified, `private_endpoint` takes priority and a warning is logged. If neither is provided, a `ValueError` is raised.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.