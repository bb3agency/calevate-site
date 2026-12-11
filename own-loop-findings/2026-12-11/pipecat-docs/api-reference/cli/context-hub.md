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

# pipecat context-hub

> Query the Pipecat Context Hub from the CLI and register it as an MCP server for coding agents with pipecat context-hub install.

Run the [Pipecat Context Hub](https://docs.pipecat.ai/api-reference/context-hub/overview.md) through the Pipecat CLI. `pipecat context-hub install` registers the hub as an MCP server with your coding agent and builds the local index; the query commands print the same JSON the MCP tools return, for one-shot lookups from a shell.

## Installation

`pipecat context-hub` ships with the CLI, so `uv tool install "pipecat-ai[cli]"` is all it takes. The hub also runs standalone, without the Pipecat CLI — see the [Context Hub reference](https://docs.pipecat.ai/api-reference/context-hub/overview.md) for that path, the tool list, and custom sources.

It adds roughly 195 MB on top of the `cli` extra. Bot runtimes are unaffected: `cli` is optional, so a deployment image that doesn't install it stays lean.

> [!TIP]
>
> If `pipecat context-hub` isn't recognized, your CLI predates the command.
> Upgrade it with `uv tool upgrade pipecat-ai`.

> [!TIP]
>
> Every command below also works as `pipecat ch`, e.g. `pipecat ch status`.

## context-hub install

Register the MCP server with a coding agent and build the index. Configures every detected client CLI (Claude Code, Codex) unless `--client` is given, then runs the first refresh.

Clients that ship their own CLI are configured through it, so they own the edit to their config file. For clients configured by hand (Cursor, VS Code, Zed) the command prints the JSON and where it goes rather than writing a file it doesn't own.

Re-running it converges rather than skipping: an entry that already matches is left untouched, and one that doesn't is replaced.

**Exit codes:** `0` when a client was configured, `1` when a client CLI rejected the registration, `3` when nothing was configured automatically and the config was printed to paste instead — the path Cursor, VS Code, and Zed always take, along with any machine that has no client CLI installed — and `4` when replacing a mismatched entry failed and the previous registration couldn't be restored either, leaving that client with nothing registered.

**Usage:**

```shell theme={null}
pipecat context-hub install [OPTIONS]
```

**Options:**

**--client** `string`

Client to configure: `claude-code`, `codex`, `cursor`, `vscode`, or `zed`.
Repeatable. Defaults to every detected client CLI.

**--no-refresh** `flag`

Skip building the index. Run `pipecat context-hub refresh` before your first
query.

**--print-config** `flag`

Only print the MCP config and the server command; change nothing.

> [!TIP]
>
> MCP servers load when your coding tool starts a session, so run this before
> opening the session you want to use it in.

## context-hub refresh

Rebuild the index, skipping unchanged sources when possible. The first run clones the indexed repositories, downloads local embedding models, and embeds roughly 17,000 records — upwards of three minutes and about 900 MB of disk. Later runs re-ingest only the sources whose contents moved, so they usually take one to two minutes.

**Usage:**

```shell theme={null}
pipecat context-hub refresh [OPTIONS]
```

**Options:**

**--force** `flag`

Force a full refresh, ignoring cached state.

**--reset-index** `flag`

Delete local index state before rebuilding. Use this when the persisted index
is unhealthy.

**--framework-version** `string`

Pin the framework repo to a specific git tag. Defaults to the newest release
tag, so results match the release your project runs. Pass a specific tag (e.g.
`v1.7.0`), `latest` (same as the default), or `head` to track the default
branch instead — the right choice when developing Pipecat itself or building
against unreleased code. Also settable with `PIPECAT_HUB_FRAMEWORK_VERSION`.

## context-hub status

Report index health: freshness, record counts, the pipecat version the index was built from, and reranker state. Prints JSON.

**Usage:**

```shell theme={null}
pipecat context-hub status
```

## context-hub serve

Start the MCP server over stdio. `pipecat context-hub start` is an alias. You rarely run this by hand — your coding tool starts it, using the config `pipecat context-hub install` wrote.

Exits `2` if the index is empty or cannot be opened, rather than starting against an index that would answer every query with nothing.

**Usage:**

```shell theme={null}
pipecat context-hub serve
```

## context-hub search-docs

Semantic search over the indexed Pipecat docs.

**Usage:**

```shell theme={null}
pipecat context-hub search-docs [OPTIONS] QUERY
```

**Arguments:**

**QUERY** `string` *required*

What to search for. Use `+` or `&` to search several concepts at once,
e.g. `"TTS + STT"` — each is searched separately and the results interleaved.

**Options:**

**--area** `string`

Docs path prefix, e.g. `guides` or `server/services`.

**--limit** `integer` (default: 10)

Maximum hits to return (1-50).

## context-hub search-api

Search framework internals: classes, signatures, frames, inheritance.

**Usage:**

```shell theme={null}
pipecat context-hub search-api [OPTIONS] QUERY
```

**Arguments:**

**QUERY** `string` *required*

What to search for.

**Options:**

**--module** `string`

Module path prefix, e.g. `pipecat.services`.

**--class-name** `string`

Class name prefix, e.g. `DailyTransport`.

**--chunk-type** `string`

One of `module_overview`, `class_overview`, `method`, `function`,
`type_definition`.

**--is-dataclass** `flag`

Only dataclass types.

**--yields** `string`

Methods yielding a frame type.

**--calls** `string`

Methods calling a specific method.

**--pipecat-version** `string`

Score results for compatibility with this `pipecat-ai` version.

**--compatible-only** `flag`

Exclude results requiring a newer version. Needs `--pipecat-version`.

**--limit** `integer` (default: 10)

Maximum hits to return (1-50).

## context-hub search-examples

Find working Pipecat examples for a capability.

**Usage:**

```shell theme={null}
pipecat context-hub search-examples [OPTIONS] QUERY
```

**Arguments:**

**QUERY** `string` *required*

The capability to find examples for.

**Options:**

**--repo** `string`

Filter by repo slug, e.g. `pipecat-ai/pipecat-examples`.

**--language** `string`

`python` or `typescript` — the only parsed languages.

**--domain** `string`

`backend` (Python bot/pipeline code), `frontend` (JS/TS client), `config`, or
`infra`.

**--tag** `string`

Capability tag. Repeatable.

**--execution-mode** `string`

`local` or `cloud`, inferred from capability tags.

**--pipecat-version** `string`

Score results for compatibility with this `pipecat-ai` version.

**--compatible-only** `flag`

Exclude results requiring a newer version. Needs `--pipecat-version`.

**--limit** `integer` (default: 10)

Maximum hits to return (1-50).

**--foundational-class** `string`

Legacy filter, deprecated. Only pre-reorg examples carry it, so filtering on
it silently excludes new-layout examples. Prefer `--domain` and `--tag`.

## context-hub get-doc

Fetch a full docs page, or one section of it, by ID or path. Use after `search-docs`.

**Usage:**

```shell theme={null}
pipecat context-hub get-doc [OPTIONS]
```

**Options:**

**--doc-id** `string`

Chunk ID from a `search-docs` hit.

**--path** `string`

Docs path, e.g. `/guides/telephony/overview`.

**--section** `string`

Return only this section heading.

## context-hub get-example

Fetch the full source files of an example. Use after `search-examples`.

**Usage:**

```shell theme={null}
pipecat context-hub get-example [OPTIONS] EXAMPLE_ID
```

**Arguments:**

**EXAMPLE\_ID** `string` *required*

Example ID from a `search-examples` hit.

**Options:**

**--no-readme** `flag`

Skip the example's README content.

## context-hub get-code-snippet

Get a targeted code snippet by symbol, by intent, or by path and line range.

**Usage:**

```shell theme={null}
pipecat context-hub get-code-snippet [OPTIONS]
```

**Options:**

**--symbol** `string`

Symbol name, e.g. `DailyTransport.send_dtmf`.

**--intent** `string`

Intent description; searches example code.

**--path** `string`

File path. Combine with `--line-start` for a range lookup.

**--line-start** `integer`

First line of the range.

**--line-end** `integer`

Last line of the range.

**--module** `string`

Module path prefix filter, in symbol mode.

**--class-name** `string`

Class name prefix filter, in symbol mode.

**--content-type** `string`

`source` for framework code, `code` for examples.

**--pipecat-version** `string`

Score results for compatibility with this `pipecat-ai` version.

**--max-lines** `integer` (default: 100)

Maximum lines to return (1-500).

## context-hub check-deprecation

Check whether a module path, class, or method is deprecated. The fastest way to catch a symbol that moved or was replaced.

**Usage:**

```shell theme={null}
pipecat context-hub check-deprecation [OPTIONS] SYMBOL
```

**Arguments:**

**SYMBOL** `string` *required*

Module path, class, or method, e.g. `PipelineTask` or
`pipecat.services.grok.llm`.

**Options:**

**--at-version** `string`

Evaluate the symbol's lifecycle at this version, e.g. `2.0.0`. A symbol can be
current, deprecated, or removed at different versions. Defaults to the version
the index was built from.

## Examples

```shell theme={null}
# Set the hub up for your coding agent, then keep it current
pipecat context-hub install
pipecat context-hub refresh --framework-version latest

# Is this symbol still the right one?
pipecat context-hub check-deprecation PipelineTask

# Find a working example, then read it
pipecat context-hub search-examples "twilio bot" --domain backend
pipecat context-hub get-example <example-id>

# Look up an exact signature
pipecat context-hub search-api "WebsocketServerParams" --limit 3

# Index health, including the pipecat version it was built from
pipecat context-hub status
```

## Next Steps

> [card] [Pipecat Context Hub](https://docs.pipecat.ai/api-reference/context-hub/overview.md)
>
> What the hub indexes, the MCP tool list, custom sources, and setup without the
> Pipecat CLI


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.