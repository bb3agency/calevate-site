> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Configure voice AI agents in Bolna

> Complete guide to configuring Bolna Voice AI agents. Customize prompts, test conversations, and deploy agents for inbound and outbound calls.

## Open Agent Studio

Agent Studio is where you configure and fine-tune your Voice AI agents. Open **Build → Agent Studio** in the [Bolna Platform](https://platform.bolna.ai/dashboard) sidebar, then create or select an agent.

To generate a complete agent from a short description instead of configuring each tab yourself, use [Auto Build](https://www.bolna.ai/docs/agent-setup/studio.md).

![Agent Studio with the Build, Deploy and Monitor sidebar, a Your Agents panel listing agents, the selected agent's header with Voice engine Cascaded and cost per minute, the seven configuration tabs, the Agent Welcome Message and Canvas cards, and Save agent and Get a call from agent buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/overview-full.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=170836ab171205eaabcb9c4a7c7638a5)

Agent Studio on Bolna Platform

***

## Your agents sidebar

The left sidebar shows all your agents and provides quick access to create or import agents.

![Your Agents panel with Import and New Agent buttons, a Search agents box and two agent rows, each with a three-dot menu](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/overview-sidebar.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=326cafcd91a7b2b68a36981f03950703)

Your Agents Sidebar

| Action | Description |
| - | - |
| **New Agent** | Create an agent using **Auto Build**, **Start from Template**, or from scratch |
| **Import** | Import an existing agent configuration using an [agent ID](https://www.bolna.ai/docs/agent-setup/copy-import-agent.md) |
| **Search** | Quickly find agents by name |
| **Agent List** | Click any agent to open its configuration; use the **⋮** menu to Rename, Share, Duplicate or Delete |

> [!NOTE]
>
> New agents are created in **draft** status until you save them.

***

## Agent header

The header bar displays key information and quick actions for your selected agent.

![Agent header with the editable agent name, a Voice engine selector set to Cascaded, copy Agent ID and call history icon buttons, a Cost per min bar split into Agent Cost, Telephony and Platform with a Preferred Price badge and an India routing label](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/overview-header.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=f7ee1931f14b7728bd89bbe8fe6a3cd4)

Agent Header with Status and Actions

| Element | Description |
| - | - |
| **Agent Name** | Your agent's display name — click to edit inline |
| **Voice engine** | Switch between **Cascaded** (separate transcriber, LLM and voice) and other engines |
| **Copy Agent ID** | Copy the agent ID for API integrations |
| **Call history** | Jump to this agent's [call history](https://www.bolna.ai/docs/agent-setup/call-history) |
| **Version** | Shows the version you're on, such as **v1 · Live**. Click it to view, edit, rename, delete or make live a [version](https://www.bolna.ai/docs/agent-setup/agent-versions.md) |
| **Cost per min** | Estimated cost breakdown per minute (Agent Cost, Telephony, Platform), with a **Preferred Price** badge when the agent uses [preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md) |
| **Routing** | Active routing region (e.g., India routing) |

> [!NOTE]
>
> Inbound number assignment now lives inside the **Calling** tab under **Inbound Calling** — see the [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md).

***

## Configuration tabs

Configure every aspect of your agent using the **7 specialized tabs**.

![Row of seven configuration tabs — Agent, Intelligence, Languages, Calling, Engine, Tools and Extractions — with Agent selected](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/overview-tabs.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=2030a61b20d83bc8191e59311bbccd08)

Agent Configuration Tabs

> [card] [Agent](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Prompts & welcome message

> [card] [Intelligence](https://www.bolna.ai/docs/agent-setup/llm-tab.md)
>
> Model & knowledge base

> [card] [Languages](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
>
> Voice & transcription

> [card] [Calling](https://www.bolna.ai/docs/agent-setup/call-tab.md)
>
> Telephony, inbound & call timing

> [card] [Engine](https://www.bolna.ai/docs/agent-setup/engine-tab.md)
>
> Latency & interruptions

> [card] [Tools](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
>
> Functions & APIs

> [card] [Extractions](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)
>
> Webhooks & extraction

> [!NOTE]
>
> The former **Inbound** tab has been merged into **Calling**. Toggle on **Inbound Calling** there to pick an inbound number, match callers to a database and set spam limits — see [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md).

> [!NOTE]
>
> The seven tabs above apply to the **Cascaded** voice engine. **Realtime (Beta)** agents use six tabs: **Agent, Model, Calling, Engine, Tools, Extractions**. Their **Model** tab replaces the separate Intelligence and Languages tabs.

***

## Testing & saving

Test your agent before deploying and save your changes. All actions sit in the bottom-right action bar of the editor: **Save agent**, **Get a call from agent**, and a dropdown arrow that opens the other test options.

![Bottom-right action bar with Save agent and Get a call from agent buttons and an open dropdown listing Chat with agent, Web Call (Beta) and Get a call from agent, each with a one-line description](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/overview-actions.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=3e1613a5827f8c6d92f1e91774d01603)

Save agent button and the Test options dropdown

### Testing options

Click the arrow next to **Get a call from agent** to open the **Test options** dropdown.

| Method | Description | Best For |
| - | - | - |
| **Chat with agent** | Test the agent over text chat | Quick prompt iteration and debugging |
| **Web Call** | Talk to the agent in your browser | Testing voice without using phone minutes |
| **Get a call from agent** | Agent calls your phone number | Real-world voice experience |

> [!TIP]
>
> **Pro tip:** Use "Chat with agent" for quick iterations, then validate with a real phone call before deploying!

### Save & manage

| Action | Description |
| - | - |
| **Save agent** | Save your configuration — changes only take effect after saving! |
| **Save agent as a new version** (arrow next to **Save agent**) | Save your changes as a new [version](https://www.bolna.ai/docs/agent-setup/agent-versions.md) that isn't live |
| **Call history** (header icon) | View [call history](https://www.bolna.ai/docs/agent-setup/call-history), recordings, and transcripts |
| **Agent options** (⋮ in the agent list) | Rename, Share, Duplicate or Delete the agent (use delete with caution) |

> [!WARNING]
>
> **Remember to save!** Your changes won't apply until you click **Save agent**.

***

## Quick links

> [card] [Import an agent](https://www.bolna.ai/docs/agent-setup/copy-import-agent.md)
>
> Import existing agent configurations

> [card] [Buy phone numbers](https://www.bolna.ai/docs/buying-phone-numbers)
>
> Purchase phone numbers for inbound calls

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> View call logs, recordings, and transcripts

***

## Next steps

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Configure prompts and welcome message

> [card] [Intelligence tab](https://www.bolna.ai/docs/agent-setup/llm-tab.md)
>
> Choose your language model and knowledge base

> [card] [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
>
> Set up voice and transcription

> [card] [Knowledge base](https://www.bolna.ai/docs/knowledge-base)
>
> Upload documents for context-aware responses


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.