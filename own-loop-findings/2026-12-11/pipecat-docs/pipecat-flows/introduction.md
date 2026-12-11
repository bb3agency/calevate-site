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

# Pipecat Flows

> Structure a conversation as a graph of nodes with Pipecat Flows: declarative flow configs, programmatic nodes, and transitions.

Pipecat Flows structures a conversation as a **flow**: a graph of nodes, where each node focuses the LLM on a single task with only the tools it needs.

Flows is part of Pipecat, in the `pipecat.flows` module.

This approach solves a common problem: monolithic prompts with many tools lead to hallucinations and lower accuracy. Pipecat Flows breaks complex tasks into focused steps with clear, specific instructions.

## When to Use Flows

A flow is best suited for use cases where:

* **You need precise control** over how a conversation progresses through specific steps
* **Your bot handles complex tasks** that can be broken down into smaller, manageable pieces
* **You want to improve LLM accuracy** by focusing the model on one specific task at a time

## How Pipecat Flows Builds on the Pipeline

A Pipecat **pipeline** provides your bot's core mechanics — receiving audio, transcribing input, running LLM completions, converting responses to audio, and sending audio back to the user.

**Pipecat Flows** builds on that pipeline to structure the conversation, managing context and tools as it moves from one state to the next. This keeps your conversation logic cleanly separated from the pipeline mechanics.

> [!WARNING]
>
> **Flows needs a text LLM with function calling** in a cascaded STT → LLM → TTS
> pipeline: OpenAI, Anthropic, Google Gemini, AWS Bedrock, or any
> OpenAI-compatible service. Speech-to-speech models such as Gemini Live, OpenAI
> Realtime, Ultravox, and Nova Sonic aren't supported, because Flows moves
> between nodes by rewriting the LLM's context and tools mid-session and those
> APIs don't expose that. See the [supported providers
> table](https://docs.pipecat.ai/api-reference/pipecat-flows/overview.md#llm-provider-support).

## Two Ways to Write a Flow

A flow can be written as data, a **declarative** flow config loaded at runtime, or as Python code, a **programmatic** flow. Both are fully supported, and a node means the same thing in each.

### Declarative

A **declarative flow** separates business logic from code. The graph, the prompts, which tools each node offers, and where each tool leads live in a [flow config](https://docs.pipecat.ai/pipecat/flows/flow-configs.md): a YAML or JSON document loaded at runtime. The **handlers** — the Python that does work when a tool is called — ship with the bot.

Because the flow is data, one deployed bot can run whichever flow a session calls for, loaded from a file, a database, or a CMS. Someone who is not an engineer can change what the bot says or where a step leads without a deploy.

| Lives in the flow config | Lives in Python |
| - | - |
| The nodes and which one starts | The tools, as direct functions that do the work |
| Each node's prompts | Action handlers |
| Which tools each node offers, and where each leads | The pipeline and the `FlowManager` |
| Pre- and post-actions | |
| Functions that only move to another node, with no code at all | |

### Programmatic

A **programmatic flow** builds `NodeConfig` objects in Python. Functions do their work and return the next node directly, so the graph exists only as the code that constructs it. The guides that follow show both forms side by side.

### Choosing

**Start declarative with a flow config.** Move the flow into Python only when one of these is true:

* **A tool needs a strict parameter schema.** A direct function's parameters come from its signature and docstring. If a parameter needs an `enum`, a numeric range, or another JSON Schema constraint, define the tool with [`FlowsFunctionSchema`](https://docs.pipecat.ai/pipecat/flows/functions#advanced-defining-a-function-with-flowsfunctionschema).
* **A node has to be built at runtime.** A config's prompts can read state, but its nodes are fixed. If which tools a node offers, or where it can go next, depends on what has happened in the conversation, build that node in code.
* **Something outside the conversation drives the flow.** A transport event that moves the caller to a new node, a transfer that runs a second pipeline, another worker taking over. Those happen in code, so the flow lives there too.

## Visual Flow Editor

The [Pipecat Flows Visual Editor](https://flows.pipecat.ai/) lets you design conversation flows visually.

## Ready to Build?

> [card] [Quickstart](https://docs.pipecat.ai/pipecat/flows/quickstart.md)
>
> Build your first conversation flow in minutes

> [card] [Flow Configs](https://docs.pipecat.ai/pipecat/flows/flow-configs.md)
>
> Write a flow as data and load it at runtime

> [card] [Examples](https://docs.pipecat.ai/pipecat/flows/examples.md)
>
> Explore real-world examples and use cases

> [card] [API Reference](https://docs.pipecat.ai/api-reference/pipecat-flows/overview.md)
>
> Complete reference docs and technical details


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.