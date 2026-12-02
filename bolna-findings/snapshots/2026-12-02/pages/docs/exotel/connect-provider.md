> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Connect your Exotel account to Bolna

> Securely connect your Exotel account with Bolna. Enable your Voice AI agents to utilize Exotel phone numbers for managing inbound and outbound calls.

## Connecting your Exotel account for AI-Powered calling

Linking your personal or business Exotel account to Bolna gives you complete ownership and control over your telephony infrastructure. Once connected, all voice calls initiated by Bolna's AI agents will route through your Exotel account, utilizing your provisioned phone numbers and billing directly to your Exotel subscription.

This approach ensures transparency in call costs, maintains your existing phone number reputation, and provides full visibility into call analytics through both Bolna and Exotel dashboards.

## Step-by-step integration process

### Step 1: Open Settings → Integrations

Begin by logging into your Bolna platform account and opening **Settings → Integrations** from the left navigation menu. Filter by **Telephony** and click **Connect** on the **Exotel** card to initiate the account linking process.

![Settings → Integrations page in the Bolna dashboard filtered to Telephony, showing the Connect button on the Exotel card for integrating Exotel telephony with Voice AI agents](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/connect_exotel_account_step_1.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=525def6ed0f45a0f93230da4603c9999)

The Exotel card on Settings → Integrations

### Step 2: Create your Exotel app for outbound calls

Please refer [this guide for creating your exotel app for outbound calls](https://www.bolna.ai/docs/exotel/setup-app-for-outbound-calls.md).

### Step 3: Create your Exotel app for inbound calls

Please refer [this guide for creating your exotel app for inbound calls](https://www.bolna.ai/docs/exotel/setup-app-for-inbound-calls.md).

### Step 4: Enter your Exotel authentication credentials

You'll need your Exotel API credentials to complete this integration. Gather the following from your Exotel account dashboard:

| Credential | Description |
| - | - |
| `API_KEY` | Your Exotel API key |
| `API_TOKEN` | Your Exotel API token |
| `ACCOUNT_SID` | Your Exotel account SID |
| `DOMAIN` | Your Exotel account domain (e.g., `api.exotel.com`) |
| `EXOTEL_OUTBOUND_APP_ID` | App ID configured for outbound calls in previous step |
| `EXOTEL_INBOUND_APP_ID` | App ID configured for inbound calls in previous step |
| `PHONE_NUMBER` | The Exotel phone number (ExoPhone) you'll use for calls |

These credentials allow Bolna to securely communicate with Exotel's API on your behalf.

![Exotel account connection form in Bolna showing Exotel API key, API token, account SID, domain, phone number, and outbound and inbound app ID fields](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/connect_exotel_account_step_2.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=7bd03e9ec1f80afdd52550a697fbf4c3)

Provide Exotel details

### Step 5: Finalize the connection

After entering your credentials click the **connect button** to establish the secure link between your Exotel account and Bolna's Voice AI platform. The system will validate your credentials and establish the integration.

![Exotel account connection confirmation screen in Bolna showing connect button to finalize telephony provider integration](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/connect_exotel_account_step_3.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=4979d14cd6e4d7dedb761f9d311e9fa3)

Connect your account

### Step 6: Verify successful integration

Upon successful connection, you'll receive a confirmation message indicating that your Exotel account is now active on Bolna.

From this point forward, all AI-powered voice calls initiated through Bolna cab be utilized with your Exotel infrastructure, phone numbers, and account balance. You can now configure your AI agents to make outbound calls or handle inbound calls using your Exotel telephony resources.

![Successful Exotel account connection status in Bolna platform showing secure integration completion for Voice AI telephony services](https://mintcdn.com/bolna-54a2d4fe/wIpB5OkGp1ynJQZw/images/connect_exotel_account_step_4.png?fit=max\&auto=format\&n=wIpB5OkGp1ynJQZw\&q=85\&s=4bbdf3d57a5c9ec433b0f12ce828a61d)

Your Exotel account is now securely connected

## Next steps

> [card] [Create an app for outbound calls](https://www.bolna.ai/docs/exotel/setup-app-for-outbound-calls.md)

> [card] [Using Exotel](https://www.bolna.ai/docs/exotel)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.