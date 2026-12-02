> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Choose how to build your voice AI agent

> Compare the six ways to build a Bolna voice agent: Agent Studio, the agent builder, graph agents, workflows, the REST API, and the CLI or MCP server.

There are six ways to build the same thing on Bolna. They all produce an agent that can place and receive phone calls, and you can switch between them later — an agent created in the dashboard is fully editable over the API, and the reverse is also true.

Pick the row that matches how you work.

| You want to | Use | Where to start |
| - | - | - |
| Describe your use case and get a working agent | **Agent Studio** — generates a call-ready agent from a description | [Build your first agent (no code)](https://www.bolna.ai/docs/agent-setup/studio.md) |
| Configure every setting yourself, no code | **Agent builder** — the tabbed dashboard editor | [Agent builder overview](https://www.bolna.ai/docs/agent-setup/overview) |
| Control the conversation as explicit states and transitions | **Graph agents** — a visual node graph | [Graph agents overview](https://www.bolna.ai/docs/graph-agent/introduction) |
| Chain several steps and channels into one automated sequence | **Workflows (beta)** | [Workflows overview](https://www.bolna.ai/docs/workflows/introduction) |
| Create and run agents from your own backend | **REST API** | [Make your first call (API)](https://www.bolna.ai/docs/quickstarts/api.md) |
| Build from Cursor, Claude Code or another AI assistant | **MCP server and skills** | [MCP server](https://www.bolna.ai/docs/mcp-server.md), [Skills](https://www.bolna.ai/docs/skills.md) |
| Work from a terminal | **CLI** | [CLI overview](https://www.bolna.ai/docs/cli/introduction.md) |

***

## How to decide

> [card] Start in the dashboard if you are evaluating
>
> Agent Studio gets you to a real call fastest, and everything it produces is visible and editable in the [agent builder](https://www.bolna.ai/docs/agent-setup/overview).

> [card] Start with the API if calls are triggered by your systems
>
> Anything you can do in the dashboard is available over the [API](https://www.bolna.ai/docs/api-reference/introduction.md), including creating agents, placing calls, and pulling transcripts.

> [card] Choose a graph agent when the flow is strict
>
> Use it when the conversation must follow defined states — verification, eligibility checks, scripted collections. See [Graph agents vs workflows](https://www.bolna.ai/docs/graph-agent/graph-agents-vs-workflows.md).

> [card] Choose a no-code tool when the trigger lives elsewhere
>
> If the call should fire from a spreadsheet or CRM event, use [Make.com, n8n, Zapier, viaSocket or Google Sheets](https://www.bolna.ai/docs/tutorials/introduction) instead of writing a backend.

> [!NOTE]
>
> These are not exclusive. A common pattern is building and tuning the agent in the dashboard, then triggering calls in production over the [Make call API](https://www.bolna.ai/docs/api-reference/calls/make.md) or in bulk with [batches](https://www.bolna.ai/docs/outbound/batch-calling.md).

***

## What every path still needs

Whichever route you take, you will need a phone number and a telephony provider before real calls work. Bolna can sell you a number, or you can bring your own Twilio, Plivo, Exotel or Vobiz account, or your own SIP trunk — see [Choose a telephony setup](https://www.bolna.ai/docs/supported-telephony-providers).

***

## Next steps

> [card] [Build your first agent](https://www.bolna.ai/docs/agent-setup/studio.md)
>
> No code, in the dashboard

> [card] [Make your first call](https://www.bolna.ai/docs/quickstarts/api.md)
>
> Four API calls end to end

> [card] [What it costs](https://www.bolna.ai/docs/get-started/what-it-costs)
>
> Pricing in one screen


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.