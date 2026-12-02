> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Dynamically identify incoming callers

> Use Bolna Voice AI agents to identify callers in real time via API, CSV, or Google Sheets and personalize calls with automatic user data injection.

## What is caller identification?

Link your inbound phone numbers to custom data sources. When a call comes in, your Bolna Voice AI agent automatically identifies the caller, matches their number, and pulls in relevant details like name, address, preferences, past history, or any data you provide.

Configure this in Agent Studio under **Calling tab → Inbound Calling → Database for inbound phone numbers**: turn on Inbound Calling, select an inbound number, then pick a data source from the **Select data source** dropdown (see the [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md#database-for-inbound-phone-numbers)).

![Inbound Calling section of the Calling tab with the inbound number selector, a Database for inbound phone numbers block containing the Select data source dropdown and the Allow incoming phone calls only from the chosen database toggle, and Spam Prevention Settings](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/identify_incoming_callers.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=17b1ec5034f3de5f30cd0dd6462aad79)

Database for inbound phone numbers, inside Inbound Calling on the Calling tab

The **Select data source** dropdown stays disabled until an inbound number is selected.

This data is seamlessly injected into the agent's prompt, making every interaction personalized and contextual.

***

## Data source options

> [tab] Internal API
>
> **Best for:** Teams with existing databases or CRM systems.
>
> Provide an API endpoint that accepts the caller's phone number. Bolna automatically sends the following parameters:
>
> | Parameter | Description |
> | - | - |
> | `contact_number` | Incoming caller's phone number |
> | `agent_id` | Agent handling the call |
> | `execution_id` | Unique identifier for this call |
>
> Choosing **Use your internal APIs** reveals an endpoint URL field and an auth token field next to the data source dropdown.
>
> **Example request:**
>
> ```
> GET https://api.your-domain.com/api/customers?contact_number=+19876543210&agent_id=06f64cb2-...&execution_id=c4be1d0b-...
> ```
>
> The returned JSON data is automatically merged into the AI prompt before the call begins. Each **top-level key** of the response becomes a variable: flat values fill `{{variable}}` tokens, and nested objects or arrays are reachable with dotted paths (for example `{{account.balance}}` or `{{orders.0.status}}` — see [Nested JSON Variables](https://www.bolna.ai/docs/prompting/using-context.md#nested-json-variables)). Make sure your prompt paths start at a top-level response key and mirror the JSON structure exactly.
>
> > [!NOTE]
> >
> > * The endpoint must be a **GET** endpoint
> > * Supported authentication: **Bearer Token**
>
> > [!WARNING]
> >
> > Your APIs must return a response within **3 seconds**. If a request times out or takes longer, the injected data will not be available and the corresponding variables will remain empty.

> [tab] CSV Upload
>
> **Best for:** Smaller teams who prefer simple, no-code data management.
>
> Upload a CSV file with `contact_number` column (phone numbers with country code) and associated user info. Bolna automatically looks up the incoming number and injects matching row data into the prompt.
>
> ```csv theme={"system"}
> contact_number,first_name,last_name
> +11231237890,Bruce,Wayne
> +91012345678,Bruce,Lee
> +00021000000,Satoshi,Nakamoto
> +44999999007,James,Bond
> ```

> [tab] Google Sheets
>
> **Best for:** Real-time sync with spreadsheet simplicity.
>
> Link a **publicly accessible** Google Sheet with user data. Bolna auto-syncs and looks up the incoming number to pull the latest data. No re-uploads needed.
>
> | contact\_number | first\_name | last\_name |
> | - | - | - |
> | +11231237890 | Bruce | Wayne |
> | +91012345678 | Bruce | Lee |
> | +00021000000 | Satoshi | Nakamoto |
> | +44999999007 | James | Bond |
>
> > [!TIP]
> >
> > Your Google Sheet can be updated at any time. Bolna agents automatically pick up the latest data in real time.

***

## Related features

> [card] [Block incoming callers](https://www.bolna.ai/docs/customizations/block-incoming-callers.md)
>
> Reject spam numbers or prefixes by returning an empty result

> [card] [Inbound call setup](https://www.bolna.ai/docs/inbound/receiving-calls)
>
> Configure inbound calling for your agents

> [card] [Using context](https://www.bolna.ai/docs/prompting/using-context.md)
>
> Pass dynamic data to personalize conversations

> [card] [IVR setup](https://www.bolna.ai/docs/inbound/ivr.md)
>
> Route inbound calls with IVR menus


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.