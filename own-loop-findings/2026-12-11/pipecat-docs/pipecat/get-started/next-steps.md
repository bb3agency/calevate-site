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

# Continue Learning

> Where to go after the Pipecat quickstart: learning paths, examples, and guides for building production voice agents.

Now that you've run your first Pipecat bot, here's how to continue learning and build your own applications.

## Choose Your Path

> [card] [Learn Core Concepts](https://docs.pipecat.ai/pipecat/learn/overview.md)
>
> Understand pipelines, processors, transports, and how to build custom AI
> applications from the ground up.

> [card] [Explore Examples](https://github.com/pipecat-ai/pipecat-examples)
>
> Dive into complete examples including multimodal bots, creative
> applications, and enterprise integrations.

## What's Your Goal?

Choose your path based on what you want to accomplish:

### 🚀 Build a Production Application

Ready to create your own bot? Use the CLI to scaffold a project tailored to your needs.

> [card] [Build Your Next Bot](https://docs.pipecat.ai/pipecat/get-started/build-your-next-bot.md)
>
> Scaffold phone or web/mobile projects with the Pipecat CLI

### ✅ Test Your Agent with Evals

Voice agents fail in ways a unit test won't catch — the model answers the wrong question, the bot talks over the user, a tool never fires. Evals run scripted conversations against your real agent and judge what it actually said.

> [card] [Evals Quickstart](https://docs.pipecat.ai/pipecat/evals/quickstart.md)
>
> Write your first scenario and run it against your agent

> [card] [The Eval Loop](https://docs.pipecat.ai/pipecat/evals/the-eval-loop.md)
>
> Let a coding assistant iterate on your agent until the evals pass

### 🧠 Understand How Pipecat Works

Master the fundamentals to build custom solutions and debug effectively.

> [card] [Core Concepts](https://docs.pipecat.ai/pipecat/learn/overview.md)
>
> Learn about pipelines, processors, transports, and context management

> [card] [Common Features](https://docs.pipecat.ai/pipecat/fundamentals/custom-frame-processor.md)
>
> Function calling, audio recording, transcripts, and custom processors

### 💡 Get Inspired

Explore real-world examples and recipes for common use cases.

> [card] [Browse Examples](https://github.com/pipecat-ai/pipecat-examples)
>
> 30+ production-ready examples including multimodal bots and games

> [card] [Recipes](https://docs.pipecat.ai/pipecat/examples/recipes.md)
>
> Common patterns and solutions for specific use cases

### 🚀 Deploy to Production

Scale your bot with managed hosting or self-hosted infrastructure.

> [card] [Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/introduction.md)
>
> Managed hosting with auto-scaling and built-in WebRTC

> [card] [Self-Hosting](https://docs.pipecat.ai/pipecat/deployment/overview.md)
>
> Deploy on Fly.io, Modal, Cerebrium, or your own infrastructure

## Need Help?

> [card] [Discord Community](https://discord.gg/pipecat)
>
> Get support and share projects with other developers

> [card] [GitHub Issues](https://github.com/pipecat-ai/pipecat/issues)
>
> Report bugs or request features


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.