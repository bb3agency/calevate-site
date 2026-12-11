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

# Pipecat Enterprise

> Run Pipecat Cloud agents in your own Kubernetes cluster with Pipecat Enterprise: what stays managed, what you operate, what leaves your cluster.

**Pipecat Enterprise** is Pipecat Cloud with your agents running on infrastructure you own. You get it by registering a self-hosted region.

A self-hosted region is a Pipecat Cloud region that runs in a Kubernetes cluster you operate. Pipecat Cloud remains the control plane: you deploy agents, start sessions, and read logs and session records exactly as you do for Daily-hosted regions, while your agents execute on your infrastructure — in your network, next to your data.

The `pipecat cloud` CLI, the REST API, the Python SDK, and the agent image format are identical to Daily-hosted regions; the [introduction](https://docs.pipecat.ai/pipecat-cloud/introduction.md#start-on-cloud-grow-into-enterprise) lists what carries over, and the Fundamentals and Guides cover them for both. The pages in this group cover only what you operate: the cluster, the region package, and the data that stays inside it.

> [!NOTE]
>
> Pipecat Enterprise is enabled per organization. To get started, [contact
> sales](https://www.daily.co/contact/sales).

## What changes

| Area | Daily-hosted regions | Self-hosted regions |
| - | - | - |
| Where agents run | Daily's infrastructure | Your Kubernetes cluster |
| Secrets | Uploaded to Pipecat Cloud as secret sets | Created by you in your cluster and [referenced](https://docs.pipecat.ai/pipecat-cloud/enterprise/secrets.md) by name — values never leave your cluster |
| Agent sizing | Fixed agent profiles | [Explicit CPU and memory, or your own profiles](https://docs.pipecat.ai/pipecat-cloud/enterprise/sizing.md) |
| CPU architecture | `arm64` | Whatever your nodes provide; you [declare](https://docs.pipecat.ai/pipecat-cloud/enterprise/sizing.md#architecture) `amd64`, `arm64`, or both |
| WebSocket endpoint | `wss://api.pipecat.daily.co/ws/…` | A public endpoint [you expose](https://docs.pipecat.ai/pipecat-cloud/enterprise/websockets.md) and register |
| Agent logs | Stored by Pipecat Cloud | Stored in [your own log store](https://docs.pipecat.ai/pipecat-cloud/enterprise/logs.md), optional and off by default |
| Supporting services | Managed | You provide a broker and, optionally, a log store; the package bundles development-grade versions of both |
| Scaling ceiling | Your organization's replica limit | No platform-imposed ceiling — your cluster's capacity |
| Billing | Per agent-minute by profile | Per your enterprise agreement; agent-minutes in self-hosted regions are not metered by profile |

## How your region connects

The region package installs a small set of platform components into your cluster alongside your agents. One of them, the **region agent**, opens an outbound, mutually authenticated TLS connection to Pipecat Cloud and keeps it open. Everything the control plane does in your region — creating deployments, starting sessions, querying logs — travels over that connection. Nothing connects inbound to your cluster, and the certificates involved are issued during enrollment and renewed automatically. Session traffic — WebSocket and telephony audio — goes straight to your region and never touches the control plane. The [architecture page](https://docs.pipecat.ai/pipecat-cloud/enterprise/architecture.md) walks through both planes.

## What leaves your cluster

Running a self-hosted region keeps your data in your region while giving Pipecat Cloud enough to manage it:

* **Always:** session records and per-session metrics (start and end times, outcome, CPU and memory usage), and the region's own health — connected agents, component versions, certificate expiry.
* **By default, on request:** a read-only diagnostic snapshot of the platform components, which Daily support can pull when you ask for help. It never includes secret values or your agents' logs.
* **Only when you enable it:** agent log lines, and only when someone in your organization queries them.
* **Never read from your region:** session media does not pass through the control plane; reference/status and support-bundle responses do not include Secret or ConfigMap values.

Daily WebRTC media uses Daily's media infrastructure. Configuration you submit to Pipecat Cloud, including managed-secret values and deployment settings, reaches the control plane when you submit it. Enabled log queries can also return values if your agents log them.

The full breakdown is on [What Pipecat Cloud Can See](https://docs.pipecat.ai/pipecat-cloud/enterprise/what-daily-can-see.md).

## Getting started

**1. Get enabled**

Pipecat Enterprise is enabled per organization by Daily. [Contact
sales](https://www.daily.co/contact/sales) to get started.

**2. Prepare a cluster**

Check the [requirements](https://docs.pipecat.ai/pipecat-cloud/enterprise/requirements.md) — a
conforming Kubernetes cluster, two platform prerequisites, and outbound
network access.

**3. Register and install**

Follow [Set up a region](https://docs.pipecat.ai/pipecat-cloud/enterprise/setup.md): register the
region, mint an enrollment token, and install the region package with Helm.
You'll need `pipecatcloud` 1.2.0 or later.

**4. Deploy an agent**

Deploy to the new region exactly as you would to any other, and start a
session.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.