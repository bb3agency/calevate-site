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

# Build Your Next Bot

> Scaffold a new Pipecat project and build it with a coding agent or by hand

Ready to build your own bot? The Pipecat CLI takes you from zero to a runnable project, whether you build with an AI coding agent or scaffold it by hand.

> [!NOTE]
>
> **New to Pipecat?** We recommend completing the
> [Quickstart](https://docs.pipecat.ai/pipecat/get-started/quickstart.md) first to understand Pipecat
> basics before scaffolding your own project.

## Install the Pipecat CLI

Install the CLI globally with [uv](https://docs.astral.sh/uv/):

```bash theme={null}
uv tool install "pipecat-ai[cli]"
```

Verify installation:

```bash theme={null}
pipecat --version
```

> [!TIP]
>
> Already have the CLI? Running `uv tool install` again won't upgrade it. Run
> `uv tool upgrade pipecat-ai` so `pipecat init` uses the latest templates. See
> [Upgrading](https://docs.pipecat.ai/api-reference/cli/overview.md#upgrading).

## Start with `pipecat init`

`pipecat init` is the starting point. It writes the Pipecat coding-agent guide (`AGENTS.md` + `CLAUDE.md`) so your coding agent works well with Pipecat, then asks how you want to build:

```bash theme={null}
pipecat init
```

* **Build with a coding agent (recommended).** Let an AI coding assistant (Claude Code, Codex, …) do the building. Continue with [Build with a coding agent](#build-with-a-coding-agent) below.
* **Scaffold a runnable bot now.** Prefer to drive the CLI yourself? Skip to [Scaffold it yourself](#scaffold-it-yourself).

## Build with a coding agent

AI coding tools like Claude Code and Codex write your agent code. The agent follows the `AGENTS.md` guide that `init` wrote, so it uses Pipecat conventions, scaffolds the app for you, and verifies its own work. This path also writes `GETTING_STARTED.md`, a short guide to driving the agent well.

### The Pipecat Context Hub

The Context Hub indexes Pipecat docs, examples, and API source into a local database, so your agent queries live context instead of stale training data. It ships with the CLI, and `init` sets it up for you: it registers the MCP server with the coding agents it finds, then offers to build the index.

The build takes upwards of three minutes and about 900 MB of disk, so `init` asks rather than assuming. If you skipped it, run:

```bash theme={null}
pipecat context-hub refresh
```

If `init` found no coding agent CLI to register with — the case for editors configured by hand, like Cursor, VS Code, and Zed — run `pipecat context-hub install` instead, which prints the config block to paste and builds the index.

Do it before opening your coding session — MCP servers load at session start, and the server won't start against an empty index.

> [card] [Pipecat Context Hub reference](https://docs.pipecat.ai/api-reference/context-hub/overview.md)
>
> Full setup, the tool list, CLI lookups, and MCP config for Cursor and VS Code

### Start a coding session

Open Claude Code or Codex in your project and prompt it to build. The agent follows `AGENTS.md`, queries the Context Hub for accurate APIs, and scaffolds and iterates on your bot.

> [!NOTE]
>
> Prefer to feed context by hand? Pipecat docs support the [llms.txt
> standard](https://llmstxt.org/):
> [`llms.txt`](https://docs.pipecat.ai/llms.txt) is a structured index of all
> pages, and [`llms-full.txt`](https://docs.pipecat.ai/llms-full.txt) is the
> full documentation in a single file, useful for tools that ingest docs in
> bulk.

## Scaffold it yourself

Prefer to drive the CLI directly? When you pick **Scaffold a runnable bot now**, `init` runs an interactive setup wizard that walks you through your platform (phone or web/mobile), transport provider, AI services (STT, LLM, TTS), and deployment target, then scaffolds the project in place alongside `AGENTS.md` + `CLAUDE.md`. The generated README includes Pipecat Context Hub setup, so the project is ready for a coding agent too.

Once scaffolding completes, the CLI provides specific next steps for your generated project:

* How to configure your API keys
* Installing dependencies
* Running your bot locally
* Customizing the bot logic and behavior

## Test with evals

Before deploying, pin down what the agent should do with an eval: a scripted conversation, run against the real pipeline, judged on what the bot actually said. On the coding-agent path above this pays for itself quickly — the assistant can run the evals itself and keep iterating until they pass.

> [card] [Evals Quickstart](https://docs.pipecat.ai/pipecat/evals/quickstart.md)
>
> Write a scenario and run it against your agent

## Deploy to Production

Ready to deploy your bot? Choose between managed cloud hosting or self-hosted infrastructure.

> [card] [Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/introduction.md)
>
> Deploy and manage your agents with the CLI - purpose-built for Pipecat

> [card] [Self-Hosted Options](https://docs.pipecat.ai/pipecat/deployment/overview.md)
>
> Deploy to Fly.io, Modal, AWS, or your own infrastructure

## Learn More

> [card] [Core Concepts](https://docs.pipecat.ai/pipecat/learn/overview.md)
>
> Understand pipelines, processors, and transports

> [card] [Browse Examples](https://github.com/pipecat-ai/pipecat-examples)
>
> 30+ production-ready examples for inspiration


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.