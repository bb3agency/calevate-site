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

# Output Modes and Exit Codes

> Render pipecat cloud output as rich, plain, or json, read its exit codes, and run it non-interactively in CI.

Every `pipecat cloud` command shares one output contract and one set of exit codes. Both matter most in CI, where there's no terminal to read and the exit status is the only signal your pipeline gets.

## Output modes

`--output` is a global option, so it goes before the subcommand:

```bash theme={null}
pipecat cloud --output json agent list
```

| Mode | What you get |
| - | - |
| `rich` | Panels, spinners, and tables. The default on a terminal. |
| `plain` | Line-oriented: no boxes, no spinners, no truncation. The default when output is piped or redirected. Listings are tab-separated, and long values are never wrapped or shortened. |
| `json` | One machine-parseable JSON object on stdout. |

In `json` mode, stdout carries nothing but the JSON payload — every
human-facing message, including errors and progress, moves to stderr. That
means you can pipe stdout straight into a parser without filtering:

```bash theme={null}
pipecat cloud --output json agent list | jq -r '.agents[].name'
```

> [!TIP]
>
> Piping already gets you `plain`, so scripts that just need stable, untruncated
> text don't have to pass anything. Reach for `json` when you want to read
> specific fields.

### Setting it once

The mode resolves in this order, first match winning:

1. The `--output` flag
2. The `PIPECAT_OUTPUT` environment variable, or the `output` key in your CLI config file
3. Auto-detection: `rich` on a terminal, `plain` otherwise

So a CI job can set it once for every step:

```yaml theme={null}
env:
  PIPECAT_OUTPUT: json
```

An unrecognized mode is a usage error — the CLI names the valid modes and exits 2.

## Exit codes

| Code | Meaning |
| - | - |
| `0` | The command completed. |
| `1` | The command ran and failed: an API error (including a request that couldn't reach Pipecat Cloud), a validation failure, a missing agent, or a confirmation you declined. |
| `2` | The command was called wrong, or it needed to prompt and couldn't. Unknown flags, invalid option values, and an unrecognized `--output` mode land here, as does any prompt reached without a terminal on stdin. |

Declining a confirmation exits 1 rather than 0: an aborted deploy is a failed
step, not a successful no-op. The exception is `organizations keys revoke`: when
the key you pick is your local default, it asks for confirmation, then clears
the default and revokes the key whatever you answer.

## Running non-interactively

Rather than let a prompt hang or misread a closed stdin, a command that would
prompt checks for an interactive terminal first and exits 2 with the flag that
skips the prompt:

```
Confirmation required but input is not a terminal.
Pass --yes to run non-interactively.
```

This applies to every prompt, so the rule to script by is: if running a command
by hand asks you a question, the CI version of that command needs the
corresponding flag.

| Command | Flag |
| - | - |
| `deploy` | `--yes` (or `--force`, implies it) |
| `project start` / `stop` / `delete` / `unlink` | `--force` |
| `secrets set` / `unset` / `delete` | `--skip` |
| `secrets image-pull-secret` | `--skip`, plus the `credentials` argument |
| `docker build-push` | `--yes` |
| `spend-limit set` / `clear` | `--yes` |
| `organizations select` | `--organization` |
| `organizations keys create` | `--name` |
| `organizations registry-keys mint` | `--name` |
| `organizations registry-keys revoke` | `--force` |
| `github disconnect` | `--yes` |
| `regions delete` | `--yes` |

`organizations keys use` and `organizations keys revoke` always present a
picker, with no flag to bypass it. Use `--organization` on the individual
command instead of selecting one first, and set `PIPECAT_TOKEN` rather than
authenticating interactively.

> [!NOTE]
>
> These flags skip the *prompt*, not the *check*. `agent delete --force` still
> refuses to delete an agent that doesn't exist, and `deploy --yes` still fails
> on an invalid config.

## More Information

> [card] [Personal access tokens](https://docs.pipecat.ai/pipecat-cloud/guides/personal-access-tokens.md)
>
> Authenticate a CI job with PIPECAT\_TOKEN

> [card] [CI with GitHub Actions](https://docs.pipecat.ai/pipecat-cloud/guides/ci-with-github-actions.md)
>
> A full deployment pipeline


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.