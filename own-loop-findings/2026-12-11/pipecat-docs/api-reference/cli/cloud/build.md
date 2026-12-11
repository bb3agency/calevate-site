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

# pipecat cloud build

> pipecat cloud build manages Pipecat Cloud builds: view build logs, check build status, and inspect builds from the CLI.

The `build` command provides tools for managing cloud builds on Pipecat Cloud. You can view build logs, check build status, and list recent builds.

Cloud builds are typically triggered automatically when you run [`pipecat cloud deploy`](https://docs.pipecat.ai/api-reference/cli/cloud/deploy) without specifying an image. These commands help you monitor and manage those builds.

## logs

View logs for a cloud build.

**Usage:**

```shell theme={null}
pipecat cloud build logs [OPTIONS] BUILD_ID
```

**Arguments:**

**build\_id** `string` *required*

The ID of the build to get logs for. You can find build IDs using `pipecat
    cloud build list`.

**Options:**

**--limit / -n** `number` (default: 500)

Number of log lines to retrieve. Maximum is 10000.

**--organization / -o** `string`

Organization to use. If not provided, uses the current organization from your
configuration.

## status

Get the current status of a cloud build.

**Usage:**

```shell theme={null}
pipecat cloud build status [OPTIONS] BUILD_ID
```

**Arguments:**

**build\_id** `string` *required*

The ID of the build to check.

**Options:**

**--organization / -o** `string`

Organization to use. If not provided, uses the current organization from your
configuration.

The status command displays detailed build information including:

* Current status (`pending`, `building`, `success`, `failed`, `timeout`)
* Region, context hash, and Dockerfile path
* Timestamps for creation, start, and completion
* Build duration and context/image sizes
* Error messages (if the build failed)

For a build triggered from a [GitHub-linked agent](https://docs.pipecat.ai/api-reference/cli/cloud/project.md#link),
it also reports the repository, the ref, and the commit the build came from.

## list

List recent cloud builds.

**Usage:**

```shell theme={null}
pipecat cloud build list [OPTIONS]
```

**Options:**

**--limit / -n** `number` (default: 10)

Number of builds to list. Maximum is 100.

**--status / -s** `string`

Filter by build status. Valid values: `pending`, `building`, `success`,
`failed`, `timeout`.

**--region / -r** `string`

Filter by region.

**--organization / -o** `string`

Organization to use. If not provided, uses the current organization from your
configuration.

The listing carries a **Source** column. GitHub-triggered builds show
`owner/repo@commit`; a build from a local context has no commit provenance and
shows nothing there.

## Examples

**List all recent builds:**

```shell theme={null}
pipecat cloud build list
```

**List only failed builds:**

```shell theme={null}
pipecat cloud build list --status failed
```

**View logs for a specific build:**

```shell theme={null}
pipecat cloud build logs abc12345-6789-0abc-def0-123456789abc
```

**Check status of a build:**

```shell theme={null}
pipecat cloud build status abc12345-6789-0abc-def0-123456789abc
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.