> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Setup Exotel with Bolna for outbound calling

> Create, setup and configure Exotel Application with your account for enabling Outbound calls with Bolna Voice AI Platform

## How to create an Exotel app for outbound calls

To enable outbound calling functionality with Bolna's Voice AI agents through Exotel, you'll need to create and configure a dedicated app in your Exotel dashboard. This app serves as the communication bridge between Bolna's AI voice agents and Exotel's telephony infrastructure for making outbound calls.

### Understanding Exotel apps for voice AI integration

An Exotel app is a customizable workflow that defines how your outbound calls are handled, routed, and connected. For Bolna integration, you'll configure a specialized app that connects the Voicebot functionality with Bolna's API endpoints, enabling seamless AI-powered outbound calling capabilities.

### Prerequisites for creating your Exotel outbound app

Before you begin, ensure you have:

* An active Exotel account with API access
* Access to your Exotel dashboard

### Step 1: Access the Exotel App Bazaar

Navigate to your [Exotel dashboard](https://my.exotel.com/) and locate the **App Bazaar** section under the **Manage** menu. The App Bazaar is where you'll create and configure custom apps for your telephony workflows.

![Exotel dashboard highlighting the App Bazaar menu option under Manage section for creating Bolna Voice AI outbound calling applications](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/setup_exotel_app_for_outbound_calls_step_1.png?fit=max\&auto=format\&n=HwOYKfzp4mnvdMa0\&q=85\&s=2b961531d75b2e3a6de08d51eea605e1)

Exotel App Bazaar location in dashboard

### Step 2: Create a new app for Bolna integration

Click the **Create** button to start building your new app. Give it a descriptive name such as **"Bolna Outbound"** (you can customize this name based on your preference for easy reference in your dashboard).

![Exotel app creation interface showing name input field where users configure Bolna AI outbound calling application settings](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/setup_exotel_app_for_outbound_calls_step_2.png?fit=max\&auto=format\&n=HwOYKfzp4mnvdMa0\&q=85\&s=19277f5eed84249739afc3bc529f48c6)

Creating a new Exotel app for Bolna integration

### Step 3: Add the voicebot app component

Drag the **Voicebot** app from the available components and drop it into the **"Drop app here"** box. This is the primary component that will handle the AI voice interaction.

![Exotel workflow builder showing Voicebot component being dragged into the app canvas to enable Bolna AI voice agent functionality](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/setup_exotel_app_for_outbound_calls_step_3.png?fit=max\&auto=format\&n=HwOYKfzp4mnvdMa0\&q=85\&s=177650e1cb854ee44717402d3959b950)

Adding Voicebot component to Exotel workflows

### Step 4: Configure the voicebot component

Once dropped, a configuration popup will appear for the Voicebot settings:

* In the URL field, copy and paste the following Bolna API endpoint:

```
https://api.bolna.ai/exotel_callback
```

* Enable the **"Record this"** checkbox to record your outbound calls for quality assurance and compliance purposes

![Exotel Voicebot settings showing Bolna API callback URL configuration for outbound AI calling setup](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/setup_exotel_app_for_outbound_calls_step_4.png?fit=max\&auto=format\&n=HwOYKfzp4mnvdMa0\&q=85\&s=719f2566745d65074d5eee57a6de43a2)

Voicebot configuration panel - Setting up Bolna API endpoint and call recording options for AI voice interactions

### Step 5: Configure app for transfer calling

Within the Voicebot popup, you'll notice another **"Drop app here"** section at the bottom. This is where you'll configure the call connection logic.

Drag and drop the **Connect** voice app into this designated area. This component manages the actual phone call connection and routing.

When the Connect app popup opens, you'll need to specify how connection parameters are controlled:

1. Look for the section titled **"How do you want to control your Connect params?"**
2. Select the option: **"Configure parameters dynamically by providing a URL"**
3. In the **Primary URL** field, copy and paste the following Bolna API endpoint:

```
https://api.bolna.ai/exotel_connect_transfer
```

This configuration allows Bolna to dynamically control call parameters while transferring a live call.

![Exotel Connect app settings showing dynamic URL configuration for Bolna call transfer functionality and call routing setup](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/setup_exotel_app_for_outbound_calls_step_5.png?fit=max\&auto=format\&n=HwOYKfzp4mnvdMa0\&q=85\&s=2bf1fb8a8e7b1d0fb0adfa64a3d4e979)

Connect component configuration for call transfers

### Step 6: Save your Exotel app configuration

Click the **Save** button to finalize your app configuration. Your Exotel outbound app is now ready to work with Bolna's Voice AI platform.

![Exotel app configuration complete with Save button highlighted, showing final step of Bolna AI voice agent outbound calling setup](https://mintcdn.com/bolna-54a2d4fe/HwOYKfzp4mnvdMa0/images/setup_exotel_app_for_outbound_calls_step_6.png?fit=max\&auto=format\&n=HwOYKfzp4mnvdMa0\&q=85\&s=706d39c2db66ce01ba71e1e5c9637995)

Saving and completing the Bolna Voice AI outbound calling integration setup

### Obtaining your Exotel app ID

After saving your app, Exotel will generate a unique **App ID** for your configuration. This ID is what you'll use when configuring outbound calling campaigns in Bolna. You can find this ID in your Exotel App Bazaar dashboard next to your newly created app.

### Next steps: using your Exotel app with Bolna

With your Exotel app configured and your App ID obtained, you can now:

* Configure outbound calling campaigns in Bolna using your Exotel App ID
* Launch AI-powered outbound voice campaigns through your Exotel infrastructure
* Monitor call performance and analytics through both Bolna and Exotel dashboards

> [!NOTE]
>
> **Important**: Make sure to test your app configuration with a test call before launching production campaigns to ensure all components are working correctly together.

## Next steps

> [card] [Create an app for inbound calls](https://www.bolna.ai/docs/exotel/setup-app-for-inbound-calls.md)

> [card] [Using Exotel](https://www.bolna.ai/docs/exotel)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.