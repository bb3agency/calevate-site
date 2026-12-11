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

# pipecat cloud organizations

> pipecat cloud organizations manages Pipecat Cloud organizations and API keys: list, select, and manage from the CLI.

The `organizations` command group helps you manage your Pipecat Cloud organizations and API keys. You can list and select organizations, as well as create, list, and manage API keys for use with the platform.

> [!NOTE]
>
> Organization and user management is not available via the CLI. Please use the
> [Pipecat Cloud Dashboard](https://pipecat.daily.co) to manage organizations
> and users.

## list

Lists all organizations that your account has access to, highlighting the currently active one used for CLI operations.

**Usage:**

```shell theme={null}
pipecat cloud organizations list
```

## select

Changes your active organization for CLI operations.

This command either presents an interactive selection menu or directly sets a specified organization as your default. The selection is stored in your local configuration file (defaults to `~/.config/pipecatcloud/pipecatcloud.toml`) and used for all subsequent CLI commands.

**Usage:**

```shell theme={null}
pipecat cloud organizations select [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Bypass prompt by directly specifying a namespace / organization string.

## keys

The `keys` sub-commands manage API keys for authenticating with Pipecat Cloud services.

### keys list

Lists all API keys for the current organization.

**Usage:**

```shell theme={null}
pipecat cloud organizations keys list [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization ID to list keys for. If not provided, the default organization
will be used.

### keys create

Create a new public API key for account / organization. Command will prompt the user to enter
a human-readable name for the key.

**Usage:**

```shell theme={null}
pipecat cloud organizations keys create [OPTIONS]
```

**Options:**

**--name / -n** `string`

Human readable name for the new key. Without it the command prompts, so CI
needs to pass it.

**--organization / -o** `string`

Organization ID to create key for. If not provided, the default organization
will be used.

**--default / -d** `boolean` (default: false)

Set the new key as the active key in your local config.

### keys revoke

Revoke an API key from your organization. Command will prompt the user to select which key they wish to revoke.

**Usage:**

```shell theme={null}
pipecat cloud organizations keys revoke [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization ID to revoke key for. If not provided, the default organization
will be used.

### keys use

Sets a specific API key as your default for CLI operations.

The selected key is stored in the local configuration file (defaults to `~/.config/pipecatcloud/pipecatcloud.toml`) and will be used for all subsequent requests to the Pipecat Cloud API.

Please note that the key must be associated with the same user account or organization as you are making requests to.

If the public key is revoked or deleted via the dashboard, the user will need to re-run this command to select a new key.

**Usage:**

```shell theme={null}
pipecat cloud organizations keys use [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization ID to select default key from. If not provided, the default
organization will be used.

## registry-keys

> [!NOTE]
>
> Available in `pipecatcloud` 1.2.0 or later, for
> organizations with self-hosted regions enabled. See
> [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md).

The `registry-keys` sub-commands manage pull-only registry credentials. A registry key lets `helm` on your workstation fetch the region package for a [self-hosted region](https://docs.pipecat.ai/pipecat-cloud/enterprise/setup.md). Keys are org-scoped, revocable, and shown exactly once at mint.

An organization can hold ten active keys that its members minted. Keys that are revoked or expired do not count toward that limit, and neither do the keys each self-hosted region's cluster holds. Your cluster receives its own key during enrollment; the region renews that key and retires it when the region is deleted. Keys minted with the CLI do not expire, so `expired` belongs to the previous keys a region leaves behind each time it renews.

### registry-keys mint

Mint a registry key and print the matching `helm registry login` command. The printed command logs in to the registry of the environment you minted against and passes the key to `helm` on stdin, so it never appears in the process list. It needs a POSIX shell such as bash or zsh.

**Usage:**

```shell theme={null}
pipecat cloud organizations registry-keys mint --name [NAME] [OPTIONS]
```

**Options:**

**--name** `string`

A label for the key, e.g. `acme-us-east-workstation`, used to tell keys apart
in `list` and to revoke the right one. When run interactively without this
option, the command asks for a name; without a terminal, or with `--output
    json`, it exits 2.

**--organization / -o** `string`

Organization to mint the key in. If not provided, uses the current
organization from your configuration.

> [!TIP]
>
> With `--output json`, the key, the registry username, the registry host and
> the login command are emitted on stdout as `key`, `username`, `registryHost`
> and `helmLoginCommand`, alongside the key's `id` and `name`.

### registry-keys list

List registry keys with their lifecycle metadata. Key material is never shown. The **Region** column names the self-hosted region whose cluster holds a key, and **Status** is `active`, `expired` or `revoked`. Revoked and expired keys are hidden unless you pass `--all`.

**Usage:**

```shell theme={null}
pipecat cloud organizations registry-keys list [OPTIONS]
```

**Options:**

**--all** `boolean` (default: false)

Include revoked and expired keys. The same filter applies to `--output json`,
which also reports how many keys it hid as `hidden`.

**--organization / -o** `string`

Organization to list keys for. If not provided, uses the current organization
from your configuration.

### registry-keys revoke

Revoke a registry key. The command prompts for confirmation; pass `--force` to skip it.

An active key held by a region cannot be revoked on its own while the region exists, because it is the cluster's credential for pulling images: delete the region to revoke it. The expired keys a region leaves behind as it renews can be revoked.

**Usage:**

```shell theme={null}
pipecat cloud organizations registry-keys revoke [KEY_ID] [OPTIONS]
```

**Options:**

**--force / -f** `boolean` (default: false)

Bypass the confirmation prompt.

**--organization / -o** `string`

Organization the key belongs to. If not provided, uses the current
organization from your configuration.

## properties

The `properties` sub-commands manage organization properties such as default region settings.

### properties list

Lists all current property values for your organization.

**Usage:**

```shell theme={null}
pipecat cloud organizations properties list [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization ID to list properties for. If not provided, the default
organization will be used.

### properties schema

Shows available properties with detailed metadata including type information, current values, default values, and available values.

**Usage:**

```shell theme={null}
pipecat cloud organizations properties schema [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization ID to show properties schema for. If not provided, the default
organization will be used.

### properties set

Updates a specific organization property.

**Usage:**

```shell theme={null}
pipecat cloud organizations properties set PROPERTY_NAME VALUE [OPTIONS]
```

**Arguments:**

**PROPERTY\_NAME** `string` *required*

Name of the property to set (e.g., `defaultRegion`)

**VALUE** `string` *required*

Value to set for the property

**Options:**

**--organization / -o** `string`

Organization ID to update property for. If not provided, the default
organization will be used.

**Example:**

```shell theme={null}
pipecat cloud organizations properties set defaultRegion eu-central
```

## default-region

Convenience command to get or set the default region for your organization.

**Usage:**

```shell theme={null}
pipecat cloud organizations default-region [REGION] [OPTIONS]
```

**Arguments:**

**REGION** `string`

Region to set as default. If omitted, displays the current default region and
available regions.

**Options:**

**--organization / -o** `string`

Organization ID to configure. If not provided, the default organization will
be used.

**Examples:**

View current default region:

```shell theme={null}
pipecat cloud organizations default-region
```

Set default region:

```shell theme={null}
pipecat cloud organizations default-region eu-central
```

***

> [card] [More about organizations](https://docs.pipecat.ai/pipecat-cloud/fundamentals/accounts-and-organizations.md)
>
> Managing your account and collaborating on agents as part of a team


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.