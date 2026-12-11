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

# Synap Memory

> The synap-pipecat integration gives Pipecat voice agents persistent, cross-session memory backed by Synap.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [maximem-ai](https://github.com/maximem-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/maximem-ai/maximem_synap_sdk)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

The `synap-pipecat` integration connects [Synap](https://www.maximem.ai/synap),
Maximem AI's long-term memory layer, to Pipecat voice pipelines. It ships two
`FrameProcessor` classes: `SynapMemoryProcessor` injects relevant user memory
into the shared `LLMContext` before the LLM replies, and `SynapRecorder`
captures each user and assistant turn back to Synap so memory persists across
sessions. A `SynapShortTermProcessor` is also provided for injecting short-term
conversation context.

> [card] [Source Repository](https://github.com/maximem-ai/maximem_synap_sdk)
>
> Source code, examples, and issues for the Synap SDK and its Pipecat
> integration (under `packages/integrations/synap-pipecat`)

> [card] [Documentation](https://www.maximem.ai/docs)
>
> Synap documentation from Maximem AI

> [card] [Website](https://www.maximem.ai/synap)
>
> Learn more about Synap and request an API key

> [card] [Dashboard](https://synap.maximem.ai)
>
> Manage your Synap account and API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add maximem-synap-pipecat
```

Requires `pipecat-ai>=0.0.80` and `maximem-synap>=0.2.0`.

## Prerequisites

### Synap Account Setup

Before using the Synap integration, you need:

1. **Synap Account / API Key**: Get one at
   [maximem.ai/synap](https://www.maximem.ai/synap)
2. A configured `MaximemSynapSDK` instance, created with your API key:
   `MaximemSynapSDK(api_key="sk-...")`

## Configuration

### `SynapMemoryProcessor`

Inserted **before** the user context aggregator. On each `TranscriptionFrame`,
fetches user-scoped context from Synap and appends it as a system message to the
shared `LLMContext`.

**sdk** `MaximemSynapSDK` *required*

A configured `MaximemSynapSDK` instance.

**user\_id** `str` *required*

Required — Synap memory is user-scoped.

**customer\_id** `str` (default: "")

Optional customer/org scope. An empty string means customer-less.

**context** `LLMContext` (default: None)

Shared `LLMContext` used by the user/assistant aggregators. When `None`, the
processor is inert (no injection) but still passes frames through.

**mode** `str` (default: "accurate")

Synap fetch mode (`"accurate"` or `"fast"`).

**max\_results** `int` (default: 10)

Cap on `sdk.fetch` results per turn.

**include\_conversation\_context** `bool` (default: False)

Whether to request Synap's recent conversation block alongside the semantic
memory.

### `SynapRecorder`

Inserted **after** the assistant context aggregator. Buffers the latest user
transcription and the streamed assistant response, then records both turns via
`sdk.conversation.record_message` on `LLMFullResponseEndFrame`.

**sdk** `MaximemSynapSDK` *required*

A configured `MaximemSynapSDK` instance.

**user\_id** `str` *required*

Required — Synap conversations are user-scoped.

**customer\_id** `str` (default: "")

Optional customer/org scope. An empty string means customer-less.

**conversation\_id** `str` (default: None)

Stable id for this call. Auto-generated per processor lifetime when absent.

> [!NOTE]
>
> A `SynapShortTermProcessor` is also exported for injecting short-term
> conversation context. See the [source
> repository](https://github.com/maximem-ai/maximem_synap_sdk) for its full
> configuration.

## Usage

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMUserAggregator,
    LLMAssistantAggregator,
)
from maximem_synap import MaximemSynapSDK
from synap_pipecat import SynapMemoryProcessor, SynapRecorder

sdk = MaximemSynapSDK(api_key="sk-...")
context = LLMContext(
    messages=[{"role": "system", "content": "You are a helpful assistant."}]
)

user_agg = LLMUserAggregator(context=context)
asst_agg = LLMAssistantAggregator(context=context)

pipeline = Pipeline([
    transport.input(),
    stt,
    SynapMemoryProcessor(sdk, user_id="alice", customer_id="acme", context=context),
    user_agg,
    llm,
    tts,
    transport.output(),
    asst_agg,
    SynapRecorder(sdk, user_id="alice", customer_id="acme"),
])
```

> [!NOTE]
>
> Reads degrade gracefully — if a Synap fetch fails, the frame continues
> downstream with no context injected so a Synap blip never breaks a live call.
> Write failures surface as a `SynapIntegrationError` pushed upstream as an
> `ErrorFrame`.

## Compatibility

The integration requires `pipecat-ai>=0.0.80`. Check the [source
repository](https://github.com/maximem-ai/maximem_synap_sdk) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.