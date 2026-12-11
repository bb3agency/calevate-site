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

# Pipecat Cloud and Enterprise Hosting

> Hosted infrastructure for Pipecat agents: Pipecat Cloud runs them in Daily-hosted regions, Pipecat Enterprise in your own VPC.

Pipecat Cloud and Pipecat Enterprise are hosted infrastructure for deploying and scaling Pipecat agents in production. Both share one control plane, CLI, and API; they differ in where your agents run.

> [card] [Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/introduction.md)
>
> **Multi-tenant and fully managed.** Your agents run in Daily-hosted regions
> and Daily operates everything.

> [card] [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md)
>
> **Single-tenant and hybrid.** Pipecat Cloud stays the control plane; your
> agents run in a Kubernetes cluster in your VPC.

Start with the [introduction](https://docs.pipecat.ai/pipecat-cloud/introduction.md) to compare the two, see what carries over between them, and deploy your first agent.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.