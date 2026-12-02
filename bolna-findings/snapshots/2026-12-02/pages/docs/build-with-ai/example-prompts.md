> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Example prompts

> Real prompts you can copy into an AI assistant, from creating an agent to running a batch campaign, each mapped to the Bolna Skill it triggers.

Once [Bolna Skills are installed and set up](https://www.bolna.ai/docs/build-with-ai/setup.md), just ask your AI assistant what you need in plain English. The right skill loads automatically based on your request.

> [accordion] Create an agent
>
> ```
> Create a Hindi voice agent for appointment booking using Plivo and Sarvam.
> ```
>
> Uses the `create-agent` skill — configures LLM, TTS, STT, telephony, and system prompt in one shot.

> [accordion] Make a test call
>
> ```
> Place a test call to +91XXXXXXXXXX and pass customer_name: Priya as user_data.
> ```
>
> Uses the `make-call` skill — places an outbound call with dynamic variables.

> [accordion] Run a batch campaign
>
> ```
> Upload leads.csv as a Bolna batch campaign and monitor it until done.
> ```
>
> Uses the `create-batch` skill — creates a CSV-driven campaign with scheduling and monitoring.

> [accordion] Debug a call
>
> ```
> My Bolna call has a long silence before each response — debug it.
> ```
>
> Uses the `debug-bolna-calls` skill — runs a symptom-to-fix diagnostic using execution logs.

> [accordion] Build a graph agent
>
> ```
> Build a graph agent for payment confirmation with real-time event injection.
> ```
>
> Uses the `bolna-graph-agents` skill — creates node-based call flows with deterministic routing.

> [accordion] Set up inbound IVR
>
> ```
> Set up an inbound IVR that routes sales, support, and billing to three different agents.
> ```
>
> Uses the `setup-inbound` skill — wires phone numbers to agents with IVR menus and caller identification.

Looking for the skill behind any of these? See the full [Skills Reference](https://www.bolna.ai/docs/skills-reference.md).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.