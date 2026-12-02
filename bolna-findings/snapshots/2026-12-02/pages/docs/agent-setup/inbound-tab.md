> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Set up inbound calls & caller matching

> Configure inbound call settings for Bolna Voice AI. Match callers using CSV, Google Sheets, or API. Set up spam prevention and preload customer data.

## What are the inbound calling settings?

Inbound settings live in the **Calling** tab of your agent, under the **Inbound Calling** toggle (the standalone Inbound tab has been merged into Calling). Toggle it on to pick an inbound number, match callers to your database, preload user data before the call starts, and set up spam prevention to protect your agents from abuse.

![Inbound Calling section toggled on, showing Inbound number selector, Database for inbound phone numbers, and Spam Prevention Settings](https://mintcdn.com/bolna-54a2d4fe/qVTfW-uCbuCJNYsK/images/getting-started/agent-setup/inbound-tab.png?fit=max\&auto=format\&n=qVTfW-uCbuCJNYsK\&q=85\&s=926d372ef83b0b0d36d416c56c2fcb2d)

Inbound Calling section in the Calling tab

**1. Open the Calling tab**

Select your agent in Agent Studio and open the **Calling** tab.

**2. Toggle on Inbound Calling**

Switch on **Inbound Calling** and pick an **Inbound number** from your [phone numbers](https://www.bolna.ai/docs/buying-phone-numbers). The database and spam settings below unlock once a number is selected.

**3. Save agent**

Click **Save agent** for the inbound number to take effect.

> [!NOTE]
>
> Inbound numbers always answer with the live [agent version](https://www.bolna.ai/docs/agent-setup/agent-versions.md). While a version that isn't live is open in the editor, inbound settings are disabled. Switch back to the live version to change them.

***

## Database for inbound phone numbers

Match incoming calls to users and preload their data before the call starts. The **Select data source** dropdown stays disabled until an inbound number is selected; once it is enabled, choose from three data source options:

> [tab] Internal APIs
>
> Connect your own API to fetch user data dynamically when a call comes in. Selecting this option reveals an **Enter API Endpoint URL** field and an **Enter Auth Token** field beside the data source dropdown.
>
> **1. Select Data Source**
>
> Choose **"Use your internal APIs"** from the dropdown.
>
> **2. Enter API Endpoint URL**
>
> Provide your API endpoint that will receive the caller data request.
>
> **3. Add Auth Token**
>
> Enter your Bearer token for secure authentication.
>
> ### Query Parameters
>
> Bolna automatically passes these parameters to your API:
>
> | Parameter | Description |
> | - | - |
> | `contact_number` | The caller's phone number |
> | `agent_id` | Your agent's identifier |
> | `execution_id` | Unique identifier for this call |
>
> > [!WARNING]
> >
> > **Your API must return a JSON response** with user details. Bolna will inject this data directly into your agent's prompt for personalized conversations.
>
> ### Example API Request
>
> ```bash theme={"system"}
> curl -X GET "https://your-api.com/user-data?contact_number=+919876543210&agent_id=abc123&execution_id=xyz789" \
>   -H "Authorization: Bearer YOUR_AUTH_TOKEN" \
>   -H "Content-Type: application/json"
> ```
>
> ### Example API Response
>
> ```json theme={"system"}
> {
>   "user_name": "John Doe",
>   "account_status": "premium",
>   "last_purchase": "2026-01-15"
> }
> ```
>
> > [!NOTE]
> >
> > Authentication uses Bearer token and is stored securely by Bolna.

> [tab] CSV Upload
>
> Upload a CSV file containing your user database. Selecting this option reveals an **Upload CSV File** button beside the data source dropdown.
>
> **1. Select Data Source**
>
> Choose **"Use a CSV"** from the dropdown.
>
> **2. Upload CSV File**
>
> Click **Upload CSV File** and select your file.
>
> > [!WARNING]
> >
> > The CSV file **must include a `contact_number` column** containing phone numbers. These numbers will be matched against the caller's phone number.
>
> ### CSV Format Example
>
> ```csv theme={"system"}
> contact_number,user_name,account_type
> +919876543210,John Doe,premium
> +918765432109,Jane Smith,basic
> ```

> [tab] Google Sheet
>
> Connect a public Google Sheet as your user database. Selecting this option reveals a Google Sheet URL field and a sheet name field beside the data source dropdown.
>
> **1. Select Data Source**
>
> Choose **"Use a public Google Sheet"** from the dropdown.
>
> **2. Enter Google Sheet URL**
>
> Paste the URL of your public Google Sheet.
>
> **3. Enter Sheet Name**
>
> Specify the exact name of the sheet tab to use.
>
> > [!WARNING]
> >
> > The sheet **must be public** and should include a `contact_number` column containing phone numbers.

***

## Call restrictions

> [!NOTE]
>
> Toggle on **Allow incoming phone calls only from the chosen database** to restrict incoming calls to phone numbers found in your chosen database. Unknown callers will be rejected.

***

## Spam prevention settings

Protect your agent from spam and abuse.

| Setting | Description |
| - | - |
| **Maximum calls allowed per Phone Number** | Limit calls from a single number. Set to `-1` for unlimited. |
| **Always-allow list (bypass call limits)** | Phone numbers that bypass all call limits. |

> [!TIP]
>
> Add your support team and VIP customers to the always-allow list to ensure they're never blocked.

***

## Use cases

> [card] Customer verification
>
> Only allow calls from registered customers

> [card] VIP support
>
> Preload customer data for personalized service

> [card] Abuse prevention
>
> Limit repeated calls from the same number

> [card] Dynamic data loading
>
> Fetch real-time customer data via API

***

## Next steps

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Configure prompts and welcome message

> [card] [Calling tab](https://www.bolna.ai/docs/agent-setup/call-tab.md)
>
> Set up telephony and call features

> [card] [Receiving calls guide](https://www.bolna.ai/docs/inbound/receiving-calls)
>
> Complete inbound setup guide

> [card] [Phone numbers](https://www.bolna.ai/docs/buying-phone-numbers)
>
> Purchase and manage phone numbers


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.