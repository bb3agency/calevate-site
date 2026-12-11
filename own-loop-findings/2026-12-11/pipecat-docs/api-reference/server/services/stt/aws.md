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

# AWS Transcribe Speech-to-Text

> AWSTranscribeSTTService streams real-time STT over Amazon Transcribe's WebSocket API, with interim results and multi-language support.

## Overview

`AWSTranscribeSTTService` provides real-time speech recognition using Amazon Transcribe's WebSocket streaming API with support for interim results, multiple languages, and configurable audio processing parameters for enterprise-grade transcription.

> [card] [AWS Transcribe STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.aws.stt.html)
>
> Pipecat's API methods for AWS Transcribe integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-aws.py)
>
> Complete example with AWS services integration

> [card] [AWS Transcribe Documentation](https://docs.aws.amazon.com/transcribe/latest/dg/streaming.html)
>
> Official AWS Transcribe documentation and features

> [card] [AWS Console](https://console.aws.amazon.com/transcribe/)
>
> Access AWS Transcribe services and IAM setup

## Installation

To use AWS Transcribe services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[aws]"
```

## Prerequisites

### AWS Account Setup

Before using AWS Transcribe STT services, you need:

1. **AWS Account**: Sign up at [AWS Console](https://console.aws.amazon.com/)
2. **IAM User**: Create an IAM user with Amazon Transcribe permissions
3. **Credentials**: Set up AWS access keys and region configuration

### Required Environment Variables

* `AWS_ACCESS_KEY_ID`: Your AWS access key ID
* `AWS_SECRET_ACCESS_KEY`: Your AWS secret access key
* `AWS_SESSION_TOKEN`: Session token (if using temporary credentials)
* `AWS_REGION`: AWS region (defaults to "us-east-1")

## Configuration

**api\_key** `str | None` (default: None)

AWS secret access key. If `None`, falls back to environment variables and the
default botocore credential chain (instance profiles, IRSA, ECS task roles,
SSO, etc.). Temporary credentials from the chain are renewed automatically
before they expire.

**aws\_access\_key\_id** `str | None` (default: None)

AWS access key ID. Same fallback behaviour as `api_key`.

**aws\_session\_token** `str | None` (default: None)

AWS session token for temporary credentials.

**region** `str | None` (default: None)

AWS region for the service. If `None`, uses `AWS_REGION` environment variable
(defaults to `"us-east-1"`).

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate. AWS Transcribe only supports `8000` or `16000` Hz. Any other rate is
resampled to `16000` Hz before it's sent.

**language** `Language | None` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AWSTranscribeSTTService.Settings(language=...)` instead.

**settings** `AWSTranscribeSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float | None` (default: AWS\_TRANSCRIBE\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `AWSTranscribeSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str \| None` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Language for transcription. See [AWS Transcribe supported languages](https://docs.aws.amazon.com/transcribe/latest/dg/supported-languages.html). *(Inherited from base STT settings.)* |
| `partial_results_stability` | `"high" \| "medium" \| "low"` | `"high"` | How stable interim results should be, trading accuracy against latency: `"low"` is the most accurate, `"high"` the fastest. AWS binds this to a connection, so updating it at runtime triggers a reconnect. See [AWS partial result stabilization docs](https://docs.aws.amazon.com/transcribe/latest/dg/streaming.html#streaming-partial-result-stabilization). |
| `show_speaker_label` | `bool` | `False` | Enable speaker diarization. Each contiguous speaker run of a final result is pushed as its own frame, with AWS's speaker label (`"0"`, `"1"`, ...) in `speaker.label`. Interim results have no `speaker`. Updating it at runtime triggers a reconnect. |
| `speaker_format` | `str \| None` | `None` | Format string for diarized speaker runs. Use `{speaker}` for the speaker label, `{speaker_number}` for the speaker's order of first appearance (`1`, `2`, ...), and `{text}` for the transcript text, e.g. `"{speaker}: {text}"`. If `None`, the text is not modified. Updating it at runtime does not reconnect. |
| `language_options` | `list[Language] \| None` | `None` | Languages AWS chooses among to identify the spoken language: at least two, one locale per language (`Language.EN_US` and `Language.EN_GB` can't both be listed), and AWS recommends no more than five. When set, any configured `language` is ignored and each transcription frame carries the language AWS identified. Updating it at runtime triggers a reconnect. See [AWS language identification docs](https://docs.aws.amazon.com/transcribe/latest/dg/lang-id-stream.html). |
| `identify_multiple_languages` | `bool` | `False` | Identify the language of each segment, for speakers who switch languages mid-conversation. Requires `language_options`. Updating it at runtime triggers a reconnect. |
| `preferred_language` | `Language \| None` | `None` | The most likely of `language_options`, which helps AWS identify the language sooner. Requires `language_options`. Updating it at runtime triggers a reconnect. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.aws.stt import AWSTranscribeSTTService

stt = AWSTranscribeSTTService(
    api_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    region=os.getenv("AWS_REGION", "us-east-1"),
)
```

### With Custom Language and Sample Rate

```python theme={null}
from pipecat.services.aws.stt import AWSTranscribeSTTService
from pipecat.transcriptions.language import Language

stt = AWSTranscribeSTTService(
    api_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    region="eu-west-1",
    sample_rate=8000,
    settings=AWSTranscribeSTTService.Settings(
        language=Language.ES,
    ),
)
```

### With Language Identification

```python theme={null}
stt = AWSTranscribeSTTService(
    api_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    settings=AWSTranscribeSTTService.Settings(
        language_options=[Language.EN_US, Language.ES_US],
        preferred_language=Language.EN_US,
    ),
)
```

## Notes

* **Pre-signed URL authentication**: The service uses pre-signed URLs for WebSocket authentication rather than passing credentials directly, following AWS best practices.
* **Invalid language identification settings**: `identify_multiple_languages` and `preferred_language` require `language_options`, and `language_options` needs at least two languages, and `preferred_language` must be one of them. The constructor raises `ValueError` on a conflict; a conflicting runtime update is rejected whole with a non-fatal error.

## Event Handlers

AWS Transcribe STT supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to AWS Transcribe WebSocket |
| `on_disconnected` | Disconnected from AWS Transcribe WebSocket |
| `on_connection_error` | Connection error occurred |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(service):
    print("Connected to AWS Transcribe")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.