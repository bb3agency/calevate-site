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

# Coval

> AI-native simulation and evaluation platform for voice agents, trusted by QA, Engineering, Operations, AI, and Executive teams.

## Overview

[Coval](https://www.coval.dev) is an AI-native simulation, evaluation, and production monitoring platform for voice agents — trusted by QA, Engineering, Operations, AI, and Executive teams to test and improve voice AI before and after it ships.

![Coval simulations view showing recent runs and voice metrics](https://mintcdn.com/daily/6EgAIFyftUONL7hr/images/coval/sim-light.png?fit=max\&auto=format\&n=6EgAIFyftUONL7hr\&q=85\&s=19a76a0fc41b5c60bdbebd0a870af700)

With Coval, you can:

* Spin up realistic voice simulations against your Pipecat agent and score them on voice-grade metrics
* Drive evals end-to-end from Claude Code, Cursor, or any MCP-compatible client
* Monitor production calls with the same metric suite you use in simulations
* Catch regressions with scheduled runs, CI integration, and live dashboards

## Agent-native by design

Coval is built so your AI coding assistant can run, inspect, and iterate on evals on your behalf, without you stepping out of your editor. Three surfaces work together:

> [card] [CLI](https://docs.coval.dev/cli/overview)
>
> Drive every Coval resource from your terminal with structured JSON output. Built for scripting and CI pipelines.

> [card] [MCP Server](https://docs.coval.dev/mcp/overview)
>
> Expose Coval as MCP tools to Claude Code, Cursor, and any MCP-compatible
> client. Your agent reads state, launches runs, and surfaces failures inline.

> [card] [Agent Skills](https://docs.coval.dev/agents/skills)
>
> Pre-built skills your coding agent invokes to onboard a new Pipecat agent, configure metrics, and triage failing conversations.

![Claude Desktop calling Coval MCP tools to inspect evaluation runs](https://mintcdn.com/daily/6EgAIFyftUONL7hr/images/coval/mcp.png?fit=max\&auto=format\&n=6EgAIFyftUONL7hr\&q=85\&s=e4d7a8bdad5041bd03526af66787cf1a)

In practice, your agent can create personas, launch a run against a new Pipecat build, identify which conversations failed which metrics, fetch transcripts and audio for the failures, and propose prompt fixes — all without you leaving your editor. Prefer a web UI? The same workflows are available in the [Coval dashboard](https://app.coval.dev) for teammates who'd rather click than type.

## Connect your Pipecat agent

Coval supports two paths into Pipecat, depending on how you're deployed:

* **Pipecat Cloud agents** — Coval's first-class [Pipecat Cloud connection](https://docs.coval.dev/concepts/agents/connections/pipecat) authenticates with your Pipecat API key, calls your agent directly, and runs simulations end-to-end. Configuration-only — no code changes required.
* **Self-hosted Pipecat agents** — Expose your agent over a [WebSocket transport](https://docs.coval.dev/concepts/agents/connections/websocket) and point Coval at the endpoint.

Either way, the workflow is the same once you're connected: pick a persona, point at a test set, and launch a run from the dashboard, CLI, MCP, or Agent Skills.

## Personas and scenarios

Realistic voice evaluations need realistic users. Coval ships a [persona system](https://docs.coval.dev/concepts/personas/overview) with configurable voices, background environments, interruption rates, and emotional progression — so you can stress-test your agent against an impatient caller in a noisy café as easily as a calm one in a quiet room.

[Test sets](https://docs.coval.dev/concepts/test-sets/overview) tell your simulated users what to do, say, and how to behave. Author them as freeform prompts for generative simulations, or as exact transcripts and pre-recorded audio for deterministic regression runs.

## Voice-native metrics

Coval's [built-in metric catalog](https://docs.coval.dev/concepts/metrics/built-in-metrics) is purpose-built for voice. Evaluate conversations on:

* **Latency** — LLM, STT, and TTS time-to-first-byte, plus end-to-end turn latency
* **Turn-taking** — interruption rate, agent-fails-to-respond, repeated turns
* **Audio quality** — natural tone detection, pause analysis, speech tempo
* **STT accuracy** — Word Error Rate against a reference transcript
* **Sentiment** — audio sentiment per segment and transcript-level tone
* **Conversation flow** — end-reason classification (completed, hangup, max-turns, error)
* **[Trace metrics](https://docs.coval.dev/concepts/metrics/built-in-metrics#trace-metrics)** — LLM, STT, and TTS span data, tool call counts, and token usage extracted from your OpenTelemetry traces
* **LLM Judge & Composite Evaluation** — behavioral checks against your own criteria
* **[Custom metrics](https://docs.coval.dev/concepts/metrics/prompting) and [custom trace metrics](https://docs.coval.dev/concepts/metrics/custom-trace-metrics)** — author your own LLM-judge criteria or pull numerical values straight from any OTel span

![Coval run results showing the voice metric breakdown for a single conversation](https://mintcdn.com/daily/6EgAIFyftUONL7hr/images/coval/runs-light.png?fit=max\&auto=format\&n=6EgAIFyftUONL7hr\&q=85\&s=914c8b8386134a9722c7b5b51d66acb9)

## CI and scheduled runs

Wire Coval into your release process so every Pipecat change is evaluated before it ships. Coval ships a [GitHub Actions integration](https://docs.coval.dev/getting-started/github-actions-tutorial) for running eval suites on pull requests, pushes, or merges, plus [scheduled runs](https://docs.coval.dev/guides/scheduled-runs) for recurring nightly or weekly regression coverage. Both are driven by the [Coval CLI](https://docs.coval.dev/cli/overview), so the same commands work locally, in CI, and from your AI coding agent.

## Production monitoring and alerts

Coval [monitors](https://docs.coval.ai/agents/overview) live Pipecat traffic with the same metric suite you use in simulations. Push completed conversations — transcript-only or with stereo audio — and Coval scores them automatically. Configure default metrics that run on every call, or conditional rules that fire additional metrics when results or metadata look off. Send [OpenTelemetry traces alongside your monitoring calls](https://docs.coval.dev/concepts/simulations/traces/opentelemetry#tracing-for-monitoring-calls) and the same trace metrics light up on real production traffic.

When a monitor crosses an alert threshold, Coval can notify your team in Slack or Microsoft Teams, open a ticket in Linear for the failing conversation, or POST to any HTTP endpoint via [webhooks](https://docs.coval.ai/welcome). Failing production calls flow straight back into your test sets, so the same regression is covered the next time you ship.

> [!NOTE]
>
> Stereo recordings (agent on the left channel, user on the right) unlock the
> full audio metric set. See [Coval's monitoring
> guide](https://docs.coval.ai/agents/overview) for ingestion options.

## Human review and continuous improvement

Automated metrics catch most issues; the long tail needs a human in the loop. Coval ships a [human review workflow](https://docs.coval.dev/concepts/metrics/human-review/human-review) for QA and Operations teams to label conversations, correct automated scoring, and feed ground truth back into your metrics:

* Manual annotation with binary, numerical, categorical, sentiment, and per-message labels
* Collaborative review queues or per-reviewer assignments, with keyboard shortcuts for high-volume triage
* Programmatic review project creation via the [Human Review API](https://docs.coval.dev/guides/human-review-api)
* Annotated calls flow back into your metric definitions, tightening agreement scores over time

QA, Engineering, Operations, AI, and Executive teams align around a shared feedback loop: automated scoring drives human correction, which improves metrics and strengthens regression coverage.

## Next steps

> [card] [Coval Documentation](https://docs.coval.dev)
>
> Full setup guides, API reference, and configuration options.

> [card] [Pipecat Cloud Connection](https://docs.coval.dev/concepts/agents/connections/pipecat)
>
> Connect a Pipecat Cloud agent to Coval and run end-to-end voice simulations.

> [card] [Coval MCP Server](https://docs.coval.dev/mcp/overview)
>
> Wire up Coval as MCP tools in Claude Code, Cursor, or any MCP client.

> [card] [Human Review](https://docs.coval.dev/concepts/metrics/human-review/human-review)
>
> Label conversations, correct automated scoring, and feed ground truth back into your metrics.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.