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

# Pipecat Flows Examples

> Pipecat Flows examples grouped by form: declarative flow configs with handlers, and flows written in Python where code is needed.

Each example exists to show one thing. The **declarative** ones are a folder of three files — `bot.py` runs the pipeline, `flow.yaml` is the graph, and `handlers.py` is the Python the graph names. The **programmatic** ones are a single file, and each is in Python for a specific reason.

## Declarative

Start here. `hello_world` exists in both forms, so the two can be read side by side.

> [card] [Hello World](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/hello_world)
>
> The smallest possible flow: two nodes and one tool. Read this first.

> [card] [Food Ordering](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/food_ordering)
>
> The full-featured flow: branching between pizza and sushi, a pre-action, a
> global function, and transition-only entries.

> [card] [Restaurant Reservation](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/restaurant_reservation)
>
> A branch table keyed on a tool's result, and the shim pattern: flow-agnostic
> business logic under a thin tool that reports its outcome as a `status`
> field.

> [card] [Patient Intake](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/patient_intake)
>
> Data-capture tools, a branch on a boolean result, and session facts such as
> the practice and patient names read from state.

> [card] [Insurance Quote](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/insurance_quote)
>
> Prompts built from computed values: the handlers store each quote in state,
> the results node reads it with a placeholder, and adjusting the coverage
> re-enters the node with the new figures.

> [card] [Podcast Interview](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/podcast_interview)
>
> A node that transitions back to itself.

> [card] [Clinic Appointments](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/clinic_appointments)
>
> A subflow: the steps that verify a caller are written once and run by two
> nodes, one returning to booking and the other to cancelling.

## Programmatic

Each of these is in Python because something about it needs code. See [when to write a flow in code](https://docs.pipecat.ai/pipecat/flows/introduction.md#choosing).

> [card] [Hello World in Code](https://github.com/pipecat-ai/pipecat/blob/main/examples/flows/python/hello_world.py)
>
> The smallest possible flow, in code; the pair of the declarative
> `hello_world`.

> [card] [Food Ordering in Code](https://github.com/pipecat-ai/pipecat/blob/main/examples/flows/python/food_ordering.py)
>
> The food-ordering flow in code, showing node and edge functions; the base
> for the schema variant below.

> [card] [Advanced Function Schemas](https://github.com/pipecat-ai/pipecat/blob/main/examples/flows/python/food_ordering_advanced_functionschema.py)
>
> The same flow with `FlowsFunctionSchema`s: an `enum` on the pizza size and
> type and a numeric range on the sushi count, which a direct function can
> only hint at in prose.

> [card] [Warm Transfer](https://github.com/pipecat-ai/pipecat/blob/main/examples/flows/python/warm_transfer.py)
>
> A flow driven by transport events: the bot transfers the caller to a human
> agent, briefs the agent while the caller hears hold music from a parallel
> pipeline, then drops out (DailyTransport only).

> [card] [Multi-Worker Handoff](https://github.com/pipecat-ai/pipecat/blob/main/examples/flows/python/multi_worker_handoff.py)
>
> A flow living inside a worker: a structured reservation worker hands off to
> and from a free-form `LLMWorker` router over the bus, sharing one
> conversation context.

> [card] [LLM Switching](https://github.com/pipecat-ai/pipecat/blob/main/examples/flows/python/llm_switching.py)
>
> Switching between LLM providers during a conversation; the flow is
> incidental to the `LLMSwitcher`.

> [!TIP]
>
> All examples are available in the [Pipecat repository on
> GitHub](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows), whose
> README covers setup and how to run them.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.