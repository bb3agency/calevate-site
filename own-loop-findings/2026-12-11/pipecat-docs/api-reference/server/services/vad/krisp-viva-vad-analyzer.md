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

# Krisp VIVA VAD

> KrispVivaVadAnalyzer detects voice activity (VAD) using the Krisp VIVA SDK for accurate speech boundaries.

## Overview

`KrispVivaVadAnalyzer` is a Voice Activity Detection (VAD) analyzer that uses the Krisp VIVA SDK to detect speech in audio streams. It provides high-accuracy speech detection with support for multiple sample rates.

## Installation

See the [Krisp guide](https://docs.pipecat.ai/pipecat/features/krisp-viva.md) to learn how to install the Krisp VIVA SDK.

## Prerequisites

You need a Krisp VIVA VAD model file (`.kef` extension). Set the model path via:

* The `model_path` constructor parameter, or
* The `KRISP_VIVA_VAD_MODEL_PATH` environment variable

For SDK v1.6.1+, you also need a Krisp API key in the `KRISP_VIVA_API_KEY`
environment variable. The analyzer takes no `api_key` parameter; if another
Krisp component in the same process initializes the SDK first, its key is used.

## Constructor Parameters

**model\_path** `str` (default: None)

Path to the Krisp model file (`.kef` extension). If not provided, uses the
`KRISP_VIVA_VAD_MODEL_PATH` environment variable.

**frame\_duration** `int` (default: 10)

Frame duration in milliseconds. Must be 10, 15, 20, 30, or 32ms.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. Must be 8000, 16000, 32000, 44100, or 48000.

**params** `VADParams` (default: VADParams())

Voice Activity Detection parameters object

**properties**

**confidence** `float` (default: 0.7)

Confidence threshold for speech detection. Higher values make detection more strict. Must
be between 0 and 1.

**start\_secs** `float` (default: 0.2)

Time in seconds that speech must be detected before transitioning to SPEAKING state.

**stop\_secs** `float` (default: 0.2)

Time in seconds of silence required before transitioning back to QUIET state.

**min\_volume** `float` (default: 0.6)

Minimum audio volume threshold for speech detection. Must be between 0 and 1.

## Usage Example

```python theme={null}
from pipecat.audio.vad.krisp_viva_vad import KrispVivaVadAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams

context = LLMContext(messages)
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(
        vad_analyzer=KrispVivaVadAnalyzer(
            model_path="/path/to/model.kef",
            params=VADParams(stop_secs=0.2)
        ),
    ),
)
```

## Technical Details

### Sample Rate Requirements

The analyzer supports five sample rates:

* 8000 Hz
* 16000 Hz
* 32000 Hz
* 44100 Hz
* 48000 Hz

### Model Requirements

* Model files must have a `.kef` extension
* Model path can be specified via constructor or environment variable
* Model is loaded once during initialization

## Notes

* High-accuracy speech detection using Krisp VIVA SDK
* Supports multiple sample rates (8kHz to 48kHz)
* Requires external `.kef` model file
* Thread-safe for pipeline processing
* Automatic session management
* Configurable frame duration


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.