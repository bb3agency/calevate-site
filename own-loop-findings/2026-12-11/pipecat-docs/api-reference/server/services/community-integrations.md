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

# Community Integrations

> Community-maintained service integrations for Pipecat: how to find, install, and contribute them.

Community integrations are Pipecat services built and maintained by developers in the community. They live in their own repositories, ship as separate packages, and extend Pipecat beyond the services the core team maintains.

Browse them on the [Supported Services](https://docs.pipecat.ai/api-reference/server/services/supported-services.md) page — community integrations are marked with a **Community** maintainer badge, and each has its own page with install and usage details.

## Using a community integration

* **Community-maintained.** Built and maintained by their authors, not the Pipecat team. Pipecat does not test, review, or officially support them.
* **Installed separately.** Each ships as its own package (e.g. `uv add pipecat-replicate`), versioned independently of `pipecat-ai`.
* **Support lives on the source repo.** Report issues and request changes on the integration's repository, linked from its service page.
* **Evaluate before depending on it.** Check the repository's activity, changelog, and last tested Pipecat version.

## Building an integration

Anyone can build and publish a Pipecat integration. The program gives you:

* Base classes and patterns to follow for each service type (STT, LLM, TTS, image, vision, telephony, and more)
* Naming and packaging conventions that keep your integration discoverable
* A path to get listed on the Supported Services page, alongside core services

> [card] [Read the Community Integrations Guide](https://github.com/pipecat-ai/pipecat/blob/main/COMMUNITY_INTEGRATIONS.md)
>
> Base classes, examples, naming conventions, and how to submit your integration
> and its docs.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.