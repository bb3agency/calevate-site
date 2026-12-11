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

# pipecat cloud github

> pipecat cloud github connects an organization to GitHub, inspects the App installation, and lists visible repositories and branches.

The `github` command group connects a Pipecat Cloud organization to GitHub by installing the Pipecat Cloud GitHub App. Once connected, agents can be built from a repository instead of an image — see [`project link`](https://docs.pipecat.ai/api-reference/cli/cloud/project#link) and [`deploy --repo`](https://docs.pipecat.ai/api-reference/cli/cloud/deploy).

The connection is per organization, not per agent. One installation covers every agent in the organization.

> [card] [Deploy from GitHub](https://docs.pipecat.ai/pipecat-cloud/guides/deploy-from-github.md)
>
> The full walkthrough, from connecting an account to deploying on push

## connect

Install the Pipecat Cloud GitHub App on a GitHub account and link it to your organization, or link an installation that's already on GitHub.

**Usage:**

```shell theme={null}
pipecat cloud github connect [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization to connect. If not provided, uses the current organization from
your configuration.

**--existing** `boolean` (default: false)

Link an installation already on GitHub instead of installing the App: one you
installed or had an owner approve, while still a member of the GitHub
organization it is on, or one on your personal account or a GitHub
organization you own. Requires `pipecatcloud` 1.4.0 or later.

The command opens the GitHub App install page in your browser and then waits until the organization is connected — there is nothing to copy back into the terminal. After the install, GitHub returns you to the Pipecat Cloud dashboard, where you authorize the App on GitHub and the link completes. If the dashboard asks you to sign in, sign in as the same Pipecat Cloud user the CLI is logged in as. If it shows an error, press Ctrl+C and follow what it says.

With `--existing`, the command opens GitHub's authorization page instead, and you confirm the installation to link on the dashboard. Use it when an owner approved your request to install the App, when the App was installed from GitHub directly, or to reconnect after [`github disconnect`](#disconnect). See [Link an existing installation](https://docs.pipecat.ai/pipecat-cloud/guides/deploy-from-github.md#link-an-existing-installation) for who can link one.

If you can't install the App on the GitHub account, GitHub sends an owner a request instead, and the dashboard shows **Request sent**. Press Ctrl+C; once they approve it, run `github connect --existing`.

If the browser can't be opened, the URL is printed for you to open manually. The command gives up after 26 minutes, or 14 with `--existing`; if you finished in the browser after that, `github status` will show it. It stops waiting sooner, and prints the error, if Pipecat Cloud refuses the CLI's sign-in or its access to the organization.

Connecting an organization that's already connected is not an error — the command reports the existing installation and leaves it alone. To connect a different GitHub account, run [`github disconnect`](#disconnect) first.

## status

Show the organization's GitHub connection.

**Usage:**

```shell theme={null}
pipecat cloud github status [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization to inspect. If not provided, uses the current organization from
your configuration.

Reports the connected GitHub account and type, the installation ID, whether the App is active or suspended, and a link to manage it on GitHub. If the organization isn't connected, it says so and points at `github connect`, or `github connect --existing` for an installation already on GitHub.

> [!WARNING]
>
> A suspended installation stops deploys. `status` flags it; reinstate the App
> from GitHub to resume.

## disconnect

Disconnect the organization from GitHub.

**Usage:**

```shell theme={null}
pipecat cloud github disconnect [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization to disconnect. If not provided, uses the current organization
from your configuration.

**--yes / -y** `boolean` (default: false)

Skip the confirmation prompt.

Pipecat Cloud stops using the installation and removes **every repository link in the organization**, so linked agents stop auto-deploying. What is already running is not touched.

The App itself stays installed on GitHub. Uninstall it there to revoke access entirely, or reconnect it later with [`github connect --existing`](#connect).

## repos

List the repositories the GitHub App can access.

**Usage:**

```shell theme={null}
pipecat cloud github repos [OPTIONS]
```

**Options:**

**--organization / -o** `string`

Organization to list repositories for. If not provided, uses the current
organization from your configuration.

Shows each repository's full name, default branch, and visibility. The list reflects what you granted the App on GitHub — if a repository is missing, widen the App's repository access from GitHub rather than from here.

## branches

List branches for a repository.

**Usage:**

```shell theme={null}
pipecat cloud github branches [ARGS] [OPTIONS]
```

**Arguments:**

**repo** `string` *required*

Repository as `owner/repo`. Any other form is rejected before the request is
made.

**Options:**

**--query / -q** `string`

Prefix to search for. Runs a server-side search, which reaches branches past
the plain list's cap — use it on repositories with many branches.

**--organization / -o** `string`

Organization to list branches for. If not provided, uses the current
organization from your configuration.

```shell theme={null}
pipecat cloud github branches my-org/my-bot --query release/
```

## More Information

> [card] [Link an agent](https://docs.pipecat.ai/api-reference/cli/cloud/project.md#link)
>
> Point an existing agent at a repository and branch

> [card] [Create from a repository](https://docs.pipecat.ai/api-reference/cli/cloud/deploy.md)
>
> `deploy --repo` builds a new agent from GitHub


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.