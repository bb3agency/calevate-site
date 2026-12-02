> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Connect function tools and API integrations

> Add built-in function tools and custom API integrations to your Bolna Voice AI agent — calendar booking, call transfers, web search, and any external API.

The Tools Tab is where you connect external tools and APIs that your agent's LLM can call during live conversations. This lets your agent take real-time actions like booking appointments, transferring calls, or fetching data from your own backend.

![Tools Tab in Agent Studio with a Function Tools for LLM Models card, an Add Tool section listing Calendar Availability, Book Appointment, Transfer Call and Web Search each with an Add button, and an Add a Custom Tool section with a Custom Function row offering Write manually or Generate from cURL](https://mintcdn.com/bolna-54a2d4fe/2pC8R6aWdvENq-qb/images/getting-started/agent-setup/tools-tab-overview.png?fit=max\&auto=format\&n=2pC8R6aWdvENq-qb\&q=85\&s=a63ec698f156fa565de0b613ff7a1517)

Tools Tab with the built-in tools and the Custom Function section

***

## Built-in tools

Bolna provides ready-to-use tools for common voice agent workflows. Click **+ Add** next to any tool to enable it for your agent.

> [card] [Calendar availability](https://www.bolna.ai/docs/tool-calling/fetch-calendar-slots.md)
>
> Check open meeting slots from Cal.com in real-time during a call

> [card] [Book appointment](https://www.bolna.ai/docs/tool-calling/book-calendar-slots.md)
>
> Create calendar bookings directly via Cal.com during the conversation

> [card] [Transfer call](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Route the call to a human agent or another phone number — with an optional [pre-call webhook](https://www.bolna.ai/docs/tool-calling/transfer-calls.md#pre-call-webhook)

> [card] [Web search](https://www.bolna.ai/docs/tool-calling/web-search.md)
>
> Look up current information on the web, such as news, prices and scores, during a call

> [card] [Custom function](https://www.bolna.ai/docs/tool-calling/custom-function-calls)
>
> Connect any external API endpoint with a custom function schema

***

## Custom functions

For integrations beyond the built-in tools, use **Custom Functions** to connect any API endpoint. You can create a custom function in two ways:

![Function Tools for LLM Models card with the Add Tool section above an Add a Custom Tool section, where the Custom Function row offers a Write manually button and a Generate from cURL button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/tool-calling/custom-tool-section.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=e0e9fec7d255b5e34d65cfc77155c999)

Function Tools card with the Add a Custom Tool section at the bottom

### Write manually

Click **Write manually** to open a JSON editor where you define the function schema from scratch. This gives you full control over the function name, description, parameters, and API configuration.

![Your custom function configuration modal with a dark JSON editor showing name, description, pre\_call\_message, a parameters object with startTime and endTime, key set to custom\_task, and a value object with method GET, param, url, api\_token, headers, pre\_call\_webhook\_url and pre\_call\_webhook\_param, plus Cancel and Submit buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/tool-calling/custom-function-config.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=a8974154d74c11bd8861c5679c5821bf)

Your custom function configuration editor with the default schema

> [!NOTE]
>
> The fields `name`, `description`, `key`, and `method` are mandatory. The `key` must always be set to `"custom_task"`. Do not change this value.

### Generate from cURL

Click **Generate from cURL** to paste an existing cURL command. Bolna will parse the request and auto-generate a function schema that you can review and edit before adding it to your agent.

![Generate function from cURL modal with a text area containing a curl GET request to api.bolna.ai carrying an Authorization Bearer header, with Cancel and Generate function buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/tool-calling/curl-to-custom-function.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=6c70848b4f9217bf710d739738673481)

Generate function from cURL dialog with a pasted cURL command

After clicking **Generate function**, Bolna parses the cURL and produces a ready-to-edit function configuration:

![Bolna generated custom function configuration showing name get\_agent, description Called when user asks to get agent details by agent ID, pre\_call\_message One moment while I fetch the details, parameters object, key custom\_task, value with method GET, url https://api.bolna.ai/v2/agent/agent\_id, api\_token, and headers](https://mintcdn.com/bolna-54a2d4fe/Vch3BdKvmDByoJ44/images/tool-calling/curl-generated-result.png?fit=max\&auto=format\&n=Vch3BdKvmDByoJ44\&q=85\&s=59e968597199064f79159ffc8ca89035)

Generated custom function configuration from a cURL command, showing the parsed function with auto-populated name, description, method, URL, and authentication fields

> [!TIP]
>
> The cURL import is a starting point. Always review the generated function name, description, and parameters before submitting. See the [Custom Functions guide](https://www.bolna.ai/docs/tool-calling/custom-function-calls#generate-from-curl) for a detailed walkthrough.

### Pre-call webhook (optional)

Each custom tool also has two optional inputs to fire a [pre-call webhook](https://www.bolna.ai/docs/tool-calling/pre-call-webhooks.md) *before* the tool's main API call runs:

* **Pre-call webhook URL** — the endpoint to notify. If left blank, the agent-level Webhook URL is used.
* **Pre-call webhook parameters** — the JSON body template, with `%(field)s` substitution for the tool's arguments. Leaving this empty disables the pre-call webhook.

Both save with the tool and round-trip on edit.

> [!NOTE]
>
> The built-in [Transfer Call](https://www.bolna.ai/docs/tool-calling/transfer-calls.md#pre-call-webhook) tool supports the same pre-call webhook fields via a **Send a pre-call webhook before transfer** toggle in its configuration modal.

***

## Managing added tools

Once you add a tool, it appears as a configurable card in the Tools Tab.

| Action | How to do it |
| - | - |
| **Configure** | Click the tool card to edit its parameters and API connection |
| **Delete** | Click the delete icon on the tool card to remove it |

***

## Next steps

> [card] [Custom functions guide](https://www.bolna.ai/docs/tool-calling/custom-function-calls)
>
> Full schema reference, examples, and best practices

> [card] [Transfer calls](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Set up call routing to human agents

> [card] [Extractions tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)
>
> Configure webhooks and post-call extractions

> [card] [Context variables](https://www.bolna.ai/docs/prompting/using-context.md)
>
> Pass dynamic data into your function tools


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.