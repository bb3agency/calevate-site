> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna calls CLI commands and flags

> Reference for the bolna call/calls CLI commands and flags used to start calls, list history, and view transcripts from your terminal.

Manage [calls](https://www.bolna.ai/docs/outbound/making-calls). Subcommands let you start an outbound call, list call history for an agent, and view a single call's full detail and transcript. Each command maps to a tool in the [Bolna MCP server](https://www.bolna.ai/docs/mcp-server.md)'s tool list.

## Syntax

```bash theme={"system"}
bolna call start <agent-id> [flags]
bolna calls [command]
```

## Commands

| Command | Description |
| - | - |
| [`call start`](https://www.bolna.ai/docs/cli/commands/call-start) | Place a real outbound call |
| [`calls list`](https://www.bolna.ai/docs/cli/commands/calls-list) | List call history for an agent |
| [`calls view`](https://www.bolna.ai/docs/cli/commands/calls-view) | Get full detail and transcript for one call |

***

## Inherited global flags

This command also supports [Global Flags](https://www.bolna.ai/docs/cli/global-flags.md), such as:

* `-o, --output` – Output format: `table`, `json`, or `csv`
* `--profile` – Credential profile to use
* `-v, --verbose` – Verbose logging
* `-n, --no-color` – Disable color output


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.