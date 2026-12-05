> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna agents CLI commands and flags

> Reference for the bolna agents CLI commands and flags used to list, view, create, update, and delete agents from your terminal.

Manage [agents](https://www.bolna.ai/docs/agent-setup/overview). Subcommands let you list, view full config, create, update, and delete agents in your account. Each command maps to a tool in the [Bolna MCP server](https://www.bolna.ai/docs/mcp-server.md)'s tool list.

## Syntax

```bash theme={"system"}
bolna agents [command]
```

## Commands

| Command | Description |
| - | - |
| [`agents list`](https://www.bolna.ai/docs/cli/commands/agents-list) | List agents in the account |
| [`agents view`](https://www.bolna.ai/docs/cli/commands/agents-view) | Get an agent's full config |
| [`agents create`](https://www.bolna.ai/docs/cli/commands/agents-create) | Create a new agent |
| [`agents update`](https://www.bolna.ai/docs/cli/commands/agents-update) | Update an agent's name, prompt, welcome message, or webhook |
| [`agents delete`](https://www.bolna.ai/docs/cli/commands/agents-delete) | Permanently delete an agent |

***

## Inherited global flags

This command also supports [Global Flags](https://www.bolna.ai/docs/cli/global-flags.md), such as:

* `-o, --output` – Output format: `table`, `json`, or `csv`
* `--profile` – Credential profile to use
* `-v, --verbose` – Verbose logging
* `-n, --no-color` – Disable color output


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.