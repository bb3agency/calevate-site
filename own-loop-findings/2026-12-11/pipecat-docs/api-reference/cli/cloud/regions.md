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

# pipecat cloud regions

> pipecat cloud regions lists the regions available for deploying agents and manages the lifecycle of self-hosted regions.

The `regions` command shows which regions are available for deploying agents and storing secrets, and — for organizations with [self-hosted regions](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md) — registers and manages regions you host yourself.

## list

List all regions available to your organization, with their codes, display names, and supported CPU architectures.

**Usage:**

```shell theme={null}
pipecat cloud regions list
```

Use the region codes shown here with the `--region` flag in other commands. The **Architectures** and **Default** columns show what each region can run: deploys may declare one of the supported architectures with [`--architecture`](https://docs.pipecat.ai/api-reference/cli/cloud/deploy), and use the default when they do not.

**Example output:**

```
Code              Name                      Architectures   Default
us-west           US West (Oregon)          arm64           arm64
us-east           US East (Virginia)        arm64           arm64
eu-central        Europe (Frankfurt)        arm64           arm64
ap-south          Asia Pacific (Mumbai)     arm64           arm64
uk-south          UK South (London)         arm64           arm64
pce-acme-us-east  Acme US East              amd64, arm64    amd64
```

## register

> [!NOTE]
>
> Available in `pipecatcloud` 1.2.0 or later, for
> organizations with self-hosted regions enabled. See
> [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md).

Register a new self-hosted region, or update an existing one. Registration is an upsert: options you leave out keep their stored values, so the same command updates a single field later.

**Usage:**

```shell theme={null}
pipecat cloud regions register [REGION_KEY] [OPTIONS]
```

**Arguments:**

**region\_key** `string` *required*

The region's key, e.g. `pce-acme-us-east`. Self-hosted region keys start with
`pce-` and are unique within your organization. They must be DNS-safe:
lowercase letters, digits and dashes, at most 63 characters, not ending in a
dash. Use the same key for the life of the region, including across cluster
rebuilds.

**Options:**

**--display-name** `string`

Human-readable name shown in region pickers. Without one, pickers show the
uppercased key. When run interactively without this option, the command asks
for a name (press Enter to skip).

**--workloads-namespace** `string`

The namespace in your cluster where agents run. Must match the
`global.workloadsNamespace` value of the region package install (default
`pipecat-agents`).

**--architectures** `string`

Comma-separated CPU architectures the cluster can schedule, e.g.
`amd64,arm64`. Only declare what your nodes can actually run; deploys are
validated against this list.

**--default-architecture** `string`

The architecture a deploy gets when it does not declare one. Must be one of
`--architectures`.

**--ws-public-endpoint** `string`

Public `wss://` endpoint for WebSocket and telephony transports, as described
in [Pipecat Enterprise WebSockets](https://docs.pipecat.ai/pipecat-cloud/enterprise/websockets.md). Omit
for regions without a WebSocket front door; add or change it later by
re-running `register` with just this option.

**--organization / -o** `string`

Organization to register the region in. If not provided, uses the current
organization from your configuration.

**Examples:**

```shell theme={null}
# Register a new region
pipecat cloud regions register pce-acme-us-east \
  --display-name "Acme US East" \
  --workloads-namespace pipecat-agents \
  --architectures amd64,arm64 \
  --default-architecture amd64

# Later: add a WebSocket endpoint, leaving everything else unchanged
pipecat cloud regions register pce-acme-us-east --ws-public-endpoint wss://ws.acme-us-east.example.com
```

## show

> [!NOTE]
>
> Available in `pipecatcloud` 1.2.0 or later, for
> organizations with self-hosted regions enabled. See
> [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md).

Show a self-hosted region's full record: display name, enrollment status, certificate expiry, architectures, workloads namespace, and WebSocket endpoint.

**Usage:**

```shell theme={null}
pipecat cloud regions show [REGION_KEY] [OPTIONS]
```

**Arguments:**

**region\_key** `string` *required*

The region's key.

**Options:**

**--organization / -o** `string`

Organization the region belongs to. If not provided, uses the current
organization from your configuration.

## enroll-token

> [!NOTE]
>
> Available in `pipecatcloud` 1.2.0 or later, for
> organizations with self-hosted regions enabled. See
> [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md).

Mint a one-time enrollment token for a self-hosted region and print the `kubectl` command that stages it in your cluster. The token is single-use, expires after one hour, and is shown exactly once. See [Set Up a Pipecat Enterprise Region](https://docs.pipecat.ai/pipecat-cloud/enterprise/setup.md).

**Usage:**

```shell theme={null}
pipecat cloud regions enroll-token [REGION_KEY] [OPTIONS]
```

**Arguments:**

**region\_key** `string` *required*

The region's key.

**Options:**

**--organization / -o** `string`

Organization the region belongs to. If not provided, uses the current
organization from your configuration.

> [!TIP]
>
> With `--output json`, the token and the staging command are emitted on stdout
> as `token` and `kubectlCommand`, so a script can stage the token without
> parsing human-readable output.

## delete

> [!NOTE]
>
> Available in `pipecatcloud` 1.2.0 or later, for
> organizations with self-hosted regions enabled. See
> [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md).

Delete (revoke) a self-hosted region. The region's connection to Pipecat Cloud is cut off and it disappears from region pickers. The request is refused while the region still has deployed agents or active sessions — delete or move the agents first. See [Retiring a region](https://docs.pipecat.ai/pipecat-cloud/enterprise/operations.md#retiring-a-region).

**Usage:**

```shell theme={null}
pipecat cloud regions delete [REGION_KEY] [OPTIONS]
```

**Arguments:**

**region\_key** `string` *required*

The region's key.

**Options:**

**--yes / -y** `boolean` (default: false)

Skip the confirmation prompt. This does not bypass the guard on deployed
agents or active sessions.

**--organization / -o** `string`

Organization the region belongs to. If not provided, uses the current
organization from your configuration.

Without `--yes` the command asks for confirmation; when stdin is not a terminal, it exits with code `2` instead of prompting.

## Using regions

Use region codes with other commands:

**Deploy an agent to a specific region:**

```shell theme={null}
pipecat cloud deploy my-agent my-image:latest --credentials my-pull-secret --region eu-central
```

**Create secrets in a specific region:**

```shell theme={null}
pipecat cloud secrets set my-secrets API_KEY=abc123 --region eu-central
```

**List agents in a specific region:**

```shell theme={null}
pipecat cloud project list --region us-east
```

> [!NOTE]
>
> Secrets and image pull secrets must be in the same region as the agents that
> use them. When deploying multi-region applications, create separate secret
> sets for each region. In self-hosted regions, secrets are
> [referenced](https://docs.pipecat.ai/api-reference/cli/cloud/secrets.md#reference) rather than created.

> [!TIP]
>
> Choose a region close to your users for optimal latency and performance.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.