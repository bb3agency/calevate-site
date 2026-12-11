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

# LLMContextWorker

> LLMContextWorker extends LLMWorker with a built-in conversation context and aggregators for stateful agents.

`LLMContextWorker` extends [`LLMWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-worker) with a built-in `LLMContext` and a context aggregator pair, so it can track its own conversation history without manually wiring an `LLMContextAggregatorPair`. The pipeline is built as `[user_aggregator, llm, assistant_aggregator]` automatically.

Each `LLMContextWorker` gets its own context by default; pass the same `context=` to several workers to give them a shared conversation.

```python theme={null}
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.workers.llm import LLMContextWorker

agent = LLMContextWorker("my_agent", llm=OpenAILLMService(api_key="..."))
```

## Configuration

Inherits `name`, `llm`, `active`, `bridged`, and `defer_tool_frames` from [`LLMWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-worker#configuration), plus:

**context** `LLMContext | None` (default: None)

Optional pre-built `LLMContext`. When omitted, a fresh empty context is
created.

**user\_params** `LLMUserAggregatorParams | None` (default: None)

Optional parameters for the user aggregator.

**assistant\_params** `LLMAssistantAggregatorParams | None` (default: None)

Optional parameters for the assistant aggregator.

\*\***kwargs** `Any`

Additional arguments forwarded to
[`LLMWorker`](https://docs.pipecat.ai/api-reference/server/workers/llm-worker#configuration) and on
to `PipelineWorker`, such as `enable_tracing` or `observers`.

## Properties

| Property | Type | Description |
| - | - | - |
| `context` | `LLMContext` | The `LLMContext` owned by this agent |
| `user_aggregator` | `LLMUserAggregator` | The user-side context aggregator |
| `assistant_aggregator` | `LLMAssistantAggregator` | The assistant-side context aggregator |


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.