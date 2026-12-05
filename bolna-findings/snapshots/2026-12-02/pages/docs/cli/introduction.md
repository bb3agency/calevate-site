> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# CLI overview

> Overview of the Bolna CLI for managing agents, calls, phone numbers, and batches from your terminal, and the full-screen dashboard it opens with no arguments.

> [!WARNING]
>
> `bolna-cli` is in **beta** — commands and flags may still change before a stable 1.0 release.

The **Bolna CLI** (`bolna`) is a single Go binary that lets you manage agents, calls, phone numbers, and batches directly from your terminal — no dashboard tab required. Every command maps 1:1 to a tool in the [Bolna MCP server](https://www.bolna.ai/docs/mcp-server.md)'s tool list, so anything an AI assistant can do to your account over MCP, you can run yourself with a direct command.

Run it with no arguments on a real terminal and instead of a help message, it opens a full-screen dashboard — a live, navigable view of your account built on the [Charm](https://charm.sh) TUI stack. Run any command in a script or CI pipe and it behaves like a normal CLI: plain, non-interactive, colorless output.

***

## Benefits of using the Bolna CLI

Developers reach for a CLI because it's **fast, scriptable, and doesn't need a browser**. Instead of clicking through the dashboard, you run one command and move on.

By using the CLI, you can:

* **Script call operations** – Start calls, poll execution status, and pull transcripts from a shell script or CI job.
* **Debug without leaving the terminal** – Pull an agent's config or a call's full transcript with one command instead of navigating the dashboard.
* **Pipe into other tools** – Every list command supports `--json` or `--csv` output, so results feed straight into `jq`, `xargs`, or a spreadsheet.
* **Monitor visually when you want to** – Run `bolna` with no arguments for a full-screen dashboard with a live wallet balance and a guided call-start flow.

***

## What you can do with the Bolna CLI

* **Manage agents** – List, view, create, update, and delete agents.
* **Place and track calls** – Start an outbound call, list call history, and pull a full transcript.
* **Inspect account resources** – List phone numbers and batch campaigns linked to an agent.
* **Check account health** – Confirm authentication, keychain access, and API reachability with `bolna doctor`.
* **Look up the docs without a browser** – Search and read Bolna's documentation with [`docs search`](https://www.bolna.ai/docs/cli/commands/docs-search) and [`docs fetch`](https://www.bolna.ai/docs/cli/commands/docs-fetch) — no login required.

***

## Available commands

### Agents

Manage [agents](https://www.bolna.ai/docs/agent-setup/overview): list, view, create, update, and delete. Also see the [Agent API](https://www.bolna.ai/docs/api-reference/agent/v2/overview).

| Command | Description |
| - | - |
| [`agents list`](https://www.bolna.ai/docs/cli/commands/agents-list) | List agents in the account |
| [`agents view`](https://www.bolna.ai/docs/cli/commands/agents-view) | Get an agent's full config, including prompt and welcome message |
| [`agents create`](https://www.bolna.ai/docs/cli/commands/agents-create) | Create a new agent, interactively or from a JSON file |
| [`agents update`](https://www.bolna.ai/docs/cli/commands/agents-update) | Update an agent's name, prompt, welcome message, or webhook |
| [`agents delete`](https://www.bolna.ai/docs/cli/commands/agents-delete) | Permanently delete an agent |

### Calls

Manage [calls](https://www.bolna.ai/docs/outbound/making-calls): start, list history, and view transcripts. Also see the [Calls API](https://www.bolna.ai/docs/api-reference/calls/overview).

| Command | Description |
| - | - |
| [`call start`](https://www.bolna.ai/docs/cli/commands/call-start) | Place a real outbound call |
| [`calls list`](https://www.bolna.ai/docs/cli/commands/calls-list) | List call history for an agent |
| [`calls view`](https://www.bolna.ai/docs/cli/commands/calls-view) | Get full detail and transcript for one call |

### Resources

| Command | Description |
| - | - |
| [`numbers list`](https://www.bolna.ai/docs/cli/commands/numbers-list) | List phone numbers on the account |
| [`batches list`](https://www.bolna.ai/docs/cli/commands/batches-list) | List batch campaigns for an agent |

### Account

| Command | Description |
| - | - |
| [`login`](https://www.bolna.ai/docs/cli/commands/login) | Authenticate and store an API key |
| [`logout`](https://www.bolna.ai/docs/cli/commands/logout) | Remove the stored API key |
| [`whoami`](https://www.bolna.ai/docs/cli/commands/whoami) | Show the authenticated account, balance, and limits |

### Utility

Unlike every other group above, these commands don't manage account data and don't need `bolna login` or an API key — they help you learn the CLI and Bolna itself directly from the terminal.

| Command | Description |
| - | - |
| [`doctor`](https://www.bolna.ai/docs/cli/commands/doctor) | Check config, keychain, and API health |
| [`docs search`](https://www.bolna.ai/docs/cli/commands/docs-search) | Search Bolna's documentation index for a query |
| [`docs fetch`](https://www.bolna.ai/docs/cli/commands/docs-fetch) | Fetch a documentation page as Markdown in your terminal |
| `version` | Print the installed CLI version, commit hash, and build date |

## Next

> [card] [Quickstart](https://www.bolna.ai/docs/cli/quickstart.md)
>
> Install, log in, and run your first command in under a minute

> [card] [Changelog](https://www.bolna.ai/docs/cli/changelog.md)
>
> Browse CLI releases and updates


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.