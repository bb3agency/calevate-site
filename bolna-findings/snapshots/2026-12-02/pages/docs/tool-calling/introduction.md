> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Function calling for voice AI agents

> Use function tools in Bolna voice AI agents for calendar booking, call transfers, web search and custom API calls during live conversations.

## What is function calling?

Function calling lets your Voice AI agent execute real-time actions during live conversations. Instead of just responding with text, your agent can transfer calls, book appointments, search the web, fetch data from APIs, or trigger any custom workflow.

![Bolna Tools Tab showing Function Tools for LLM Models with Calendar Availability, Book Appointment, Transfer Call and Web Search cards, and Custom Function section with Write manually and Generate from cURL buttons](https://mintcdn.com/bolna-54a2d4fe/2pC8R6aWdvENq-qb/images/getting-started/agent-setup/tools-tab-overview.png?fit=max\&auto=format\&n=2pC8R6aWdvENq-qb\&q=85\&s=a63ec698f156fa565de0b613ff7a1517)

Tools Tab in Bolna showing built-in function tools for Calendar Availability, Book Appointment, Transfer Call, Web Search, and a Custom Function section with Write manually and Generate from cURL options

> [!NOTE]
>
> Function calling follows the [OpenAI specification](https://platform.openai.com/docs/guides/function-calling), so you can reuse existing function schemas with Bolna.

***

## Available function tools

Bolna provides built-in tools for common use cases. Click **+ Add** next to any tool in the Tools Tab to enable it.

> [card] [Calendar availability](https://www.bolna.ai/docs/tool-calling/fetch-calendar-slots.md)
>
> Check open meeting slots from Cal.com in real-time

> [card] [Book appointment](https://www.bolna.ai/docs/tool-calling/book-calendar-slots.md)
>
> Create calendar bookings via Cal.com during a call

> [card] [Transfer call](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Route the call to a human agent or another number

> [card] [Web search](https://www.bolna.ai/docs/tool-calling/web-search.md)
>
> Look up current information on the web during a call

> [card] [Custom function](https://www.bolna.ai/docs/tool-calling/custom-function-calls)
>
> Connect any external API endpoint with a custom schema

For custom integrations, you can either **write the function schema manually** or **generate it from a cURL command** you already have. See the [Custom Functions guide](https://www.bolna.ai/docs/tool-calling/custom-function-calls) for details.

***

## How it works

**1. LLM Reads Function Definition**

The LLM sees your function's `name` and `description` to understand what the function does

**2. Decides When to Call**

Based on conversation context, the LLM decides if this function should be triggered

**3. Extracts Parameters**

The LLM collects required parameter values from the conversation with the caller

**4. Bolna Executes API Call**

Bolna makes the HTTP request to your API endpoint with the extracted parameters

**5. Response Feeds Back**

The API response is returned to the LLM, which continues the conversation naturally

> [!TIP]
>
> **The description is everything.** The LLM relies heavily on your function description to decide when to trigger it. A vague description leads to unreliable results.

> [!NOTE]
>
> Bolna calls your endpoint from a fixed set of source IPs — `13.203.39.153`, `13.126.9.249` and `13.202.133.53`. Whitelist all three if your API is behind a firewall. See [Source IP whitelist](https://www.bolna.ai/docs/tool-calling/custom-function-calls#source-ip-whitelist).

***

## Context variables

The following variables are automatically available in every conversation and can be passed to function parameters:

| Variable | Description |
| - | - |
| `{{agent_id}}` | The `id` of the agent |
| `{call_sid}` | Unique `id` of the phone call (from Twilio, Plivo, etc.) |
| `{{from_number}}` | Phone number that **initiated** the call |
| `{{to_number}}` | Phone number that **received** the call |
| Custom variables | Any variable you define in the agent prompt |

> [!NOTE]
>
> Variables defined in your agent prompt are automatically substituted in function parameters. Learn more in [Using Context Variables](https://www.bolna.ai/docs/prompting/using-context.md).

***

## Next steps

> [card] [Custom functions](https://www.bolna.ai/docs/tool-calling/custom-function-calls)
>
> Complete guide to building custom API integrations

> [card] [Transfer calls](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Set up call routing to human agents

> [card] [Calendar booking](https://www.bolna.ai/docs/tool-calling/book-calendar-slots.md)
>
> Integrate Cal.com for appointment scheduling

> [card] [Tools tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
>
> Configure tools from the agent setup interface


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.