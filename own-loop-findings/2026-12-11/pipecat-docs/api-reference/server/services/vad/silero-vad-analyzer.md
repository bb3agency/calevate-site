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

# Silero VAD

> SileroVADAnalyzer detects voice activity with the Silero VAD ONNX model for speech detection in Pipecat pipelines.

## Overview

`SileroVADAnalyzer` is a Voice Activity Detection (VAD) analyzer that uses the Silero VAD ONNX model to detect speech in audio streams. It provides high-accuracy speech detection with efficient processing using ONNX runtime.

## Installation

The Silero VAD analyzer is now included as a core dependency:

```bash theme={null}
uv add "pipecat-ai"
```

## Constructor Parameters

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. Must be either 8000 or 16000. When `None`, the
pipeline's input sample rate is used. The pipeline's `audio_in_sample_rate`
must be 8000 or 16000 even when this is set; any other rate raises
`ValueError` when the pipeline starts.

**params** `VADParams` (default: VADParams())

Voice Activity Detection parameters object

**properties**

**confidence** `float` (default: 0.7)

Confidence threshold for speech detection. Higher values make detection more strict. Must be between 0 and 1.

**start\_secs** `float` (default: 0.2)

Time in seconds that speech must be detected before transitioning to SPEAKING state.

**stop\_secs** `float` (default: 0.2)

Time in seconds of silence required before transitioning back to QUIET state.

**min\_volume** `float` (default: 0.6)

Minimum audio volume threshold for speech detection. Must be between 0 and 1.

## Usage Example

```python theme={null}
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)

context = LLMContext(messages)
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
    ),
)
```

## Technical Details

### Sample Rate Requirements

The analyzer supports two sample rates:

* 8000 Hz (256 samples per frame)
* 16000 Hz (512 samples per frame)

Model Management

* Uses ONNX runtime for efficient inference
* Keeps the model state for the whole audio stream and never resets it mid-stream
* Runs on CPU by default for consistent performance
* Includes built-in model file

## Notes

* High-accuracy speech detection
* Efficient ONNX-based processing
* Thread-safe for pipeline processing
* Built-in model file included
* CPU-optimized inference
* Supports 8kHz and 16kHz audio


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.