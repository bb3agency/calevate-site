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

# AWS Polly Text-to-Speech

> AWSPollyTTSService synthesizes TTS through Amazon Polly's standard, neural, and generative engines with configurable voice options.

## Overview

`AWSPollyTTSService` provides high-quality text-to-speech synthesis through Amazon Polly with support for standard, neural, and generative engines. The service offers extensive language support, SSML features, and voice customization options including prosody controls for pitch, rate, and volume.

> [card] [AWS Polly API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.aws.tts.html)
>
> Pipecat's API methods for AWS Polly integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-aws.py)
>
> Complete example with generative engine

> [card] [AWS Polly Documentation](https://docs.aws.amazon.com/polly/)
>
> Official AWS Polly documentation and features

> [card] [Voice Samples](https://docs.aws.amazon.com/polly/latest/dg/voicelist.html)
>
> Browse available voices and languages

## Installation

To use AWS Polly services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[aws]"
```

## Prerequisites

### AWS Account Setup

Before using AWS Polly TTS services, you need:

1. **AWS Account**: Sign up at [AWS Console](https://aws.amazon.com/)
2. **IAM User**: Create an IAM user with Polly permissions
3. **Access Keys**: Generate access key ID and secret access key
4. **Voice Selection**: Choose from available voices in the [voice list](https://docs.aws.amazon.com/polly/latest/dg/voicelist.html)

### Required Environment Variables

* `AWS_ACCESS_KEY_ID`: Your AWS access key ID
* `AWS_SECRET_ACCESS_KEY`: Your AWS secret access key
* `AWS_SESSION_TOKEN`: Session token (if using temporary credentials)
* `AWS_REGION`: AWS region (defaults to "us-east-1")

## Configuration

### AWSPollyTTSService

**api\_key** `str` (default: None)

AWS secret access key. If `None`, falls back to environment variables and the
default botocore credential chain (instance profiles, IRSA, ECS task roles,
SSO, etc.). Temporary credentials from the chain are renewed automatically
before they expire.

**aws\_access\_key\_id** `str` (default: None)

AWS access key ID. Same fallback behaviour as `api_key`.

**aws\_session\_token** `str` (default: None)

AWS session token for temporary credentials.

**region** `str` (default: None)

AWS region for Polly service. Defaults to `us-east-1` if not set via
environment variable.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AWSPollyTTSService.Settings(voice=...)` instead.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate. AWS Polly synthesizes at 8kHz when the rate is 8000 and at 16kHz
otherwise, and the audio is resampled to the target rate.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AWSPollyTTSService.Settings(...)` instead.

**settings** `AWSPollyTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `AWSPollyTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited.)* |
| `voice` | `str` | `"Joanna"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `"en-US"` | Language for synthesis. *(Inherited.)* |
| `engine` | `str` | `None` | Engine type (e.g., "neural", "standard"). |
| `pitch` | `str` | `None` | Pitch adjustment for SSML. |
| `rate` | `str` | `None` | Speaking rate for SSML. |
| `volume` | `str` | `None` | Volume for SSML. |
| `lexicon_names` | `List[str]` | `None` | List of lexicon names for pronunciation. If this doesn't give the results you want, try `replace_text` rules through the `text_transforms` parameter, which Pipecat applies before the text reaches the provider. |

## Usage

### Basic Setup

```python theme={null}
from pipecat.services.aws.tts import AWSPollyTTSService

tts = AWSPollyTTSService(
    settings=AWSPollyTTSService.Settings(
        voice="Joanna",
    ),
)
```

### With Voice Customization

```python theme={null}
import os

from pipecat.transcriptions.language import Language

tts = AWSPollyTTSService(
    api_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    region="us-east-1",
    settings=AWSPollyTTSService.Settings(
        voice="Matthew",
        engine="neural",
        language=Language.EN_US,
        rate="110%",
        volume="loud",
    ),
)
```

## Notes

* **Engine selection**: AWS Polly supports `"standard"`, `"neural"`, and `"generative"` engines. Not all voices support all engines. Check the [AWS voice list](https://docs.aws.amazon.com/polly/latest/dg/voicelist.html) for compatibility.
* **Pitch control**: The service sends `pitch` only when `engine` is set to `"standard"`. With any other engine, or with `engine` unset, `pitch` is dropped.
* **Audio resampling**: Polly synthesizes PCM at 8kHz when the pipeline runs at 8kHz and at 16kHz otherwise. The service automatically resamples to match your pipeline's sample rate.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.