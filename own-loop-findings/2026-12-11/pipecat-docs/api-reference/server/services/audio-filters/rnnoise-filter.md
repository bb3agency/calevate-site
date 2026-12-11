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

# RNNoise Audio Filter

> RNNoiseFilter suppresses background noise in real-time audio with the RNNoise recurrent neural network.

## Overview

`RNNoiseFilter` is an audio processor that reduces background noise in real-time audio streams using RNNoise, a recurrent neural network for audio noise reduction. It inherits from `BaseAudioFilter` and processes audio frames via the `pyrnnoise` library.

RNNoise is a free, open-source noise suppression solution that requires no API keys or external services.

## Installation

The RNNoise filter requires additional dependencies:

```bash theme={null}
uv add "pipecat-ai[rnnoise]"
```

## Constructor Parameters

**resampler\_quality** `str | None` *deprecated* (default: None)

*Deprecated since 1.16.0, removed in 2.0.0.* Has no effect. No replacement.

## Input Frames

**FilterEnableFrame** `Frame`

Specific control frame to toggle filtering on/off. Queue the frame into the pipeline to toggle the filter used as `audio_in_filter`:

```python theme={null}
from pipecat.frames.frames import FilterEnableFrame

# Disable noise suppression
await worker.queue_frame(FilterEnableFrame(False))

# Re-enable noise suppression
await worker.queue_frame(FilterEnableFrame(True))
```

## Usage Example

```python theme={null}
from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter
from pipecat.transports.daily.transport import DailyTransport, DailyParams

transport = DailyTransport(
    room_url,
    token,
    "Respond bot",
    DailyParams(
        audio_in_enabled=True,
        audio_in_filter=RNNoiseFilter(),  # Enable RNNoise noise suppression
        audio_out_enabled=True,
    ),
)
```

## Notes

* No API key or external service required (fully local processing)
* RNNoise operates at 48kHz internally; automatic resampling is applied for other sample rates
* Handles 16-bit PCM audio format
* Can be dynamically enabled/disabled via `FilterEnableFrame`
* Buffers audio to match RNNoise's required frame length (480 samples)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.