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

# pipecat cloud spend-limit

> pipecat cloud spend-limit sets, shows, and clears an organization's spending cap, blocking new sessions once the cap is reached.

The `spend-limit` command group caps what an organization can spend in a billing period. Once the cap is reached, new sessions are blocked; sessions already running are not interrupted.

It's the backstop for a misconfiguration — a runaway `min-agents`, a loop that starts sessions — rather than a substitute for [right-sizing your deployment](https://docs.pipecat.ai/pipecat-cloud/fundamentals/scaling.md).

## show

Show the current spend limit and usage.

**Usage:**

```shell theme={null}
pipecat cloud spend-limit show [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization to query. If not provided, uses the current organization from
your configuration.

**--json** `boolean` *deprecated* (default: false)

Deprecated alias for `--output json`. Use the [global output
mode](https://docs.pipecat.ai/api-reference/cli/cloud/output.md) instead.

Reports the limit, current spend, the billing period it covers, and whether the
organization is currently blocked. An organization with no limit set shows
`no limit set` rather than an error.

## set

Set or update the spend limit.

**Usage:**

```shell theme={null}
pipecat cloud spend-limit set [ARGS] [OPTIONS]
```

**Arguments:**

**amount** `string` *required*

Limit in dollars, as a non-negative number with at most two decimal places —
`50` or `12.34`. More precision than that is rejected.

**Options:**

**--organization / -o** `string`

Organization to update. If not provided, uses the current organization from
your configuration.

**--yes / -y** `boolean` (default: false)

Skip the confirmation prompt.

```shell theme={null}
pipecat cloud spend-limit set 250
```

### When it asks for confirmation

Raising a limit, or setting one for the first time, applies without a prompt.
Two cases prompt because they block new sessions immediately:

* **Setting the limit to `0`**, which blocks everything until you raise it.
* **Setting a limit below current spend**, which blocks new sessions for the
  rest of the period.

> [!TIP]
>
> Only those two cases need `--yes` in CI. A script that raises a limit works
> non-interactively without it.

## clear

Remove the spend limit.

**Usage:**

```shell theme={null}
pipecat cloud spend-limit clear [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization to update. If not provided, uses the current organization from
your configuration.

**--yes / -y** `boolean` (default: false)

Skip the confirmation prompt.

New sessions stop being capped. This always prompts, so `--yes` is required to
run it non-interactively.

## More Information

> [card] [Scaling and capacity](https://docs.pipecat.ai/pipecat-cloud/fundamentals/scaling.md)
>
> Right-size `min-agents` and `max-agents` so the cap stays a backstop

> [card] [Output modes and exit codes](https://docs.pipecat.ai/api-reference/cli/cloud/output.md)
>
> Read the limit programmatically with `--output json`


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.