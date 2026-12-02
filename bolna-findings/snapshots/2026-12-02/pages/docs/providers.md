> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Connect your provider credentials

> Connect your own telephony, LLM, speech-to-text, text-to-speech and tool accounts to Bolna from Settings → Integrations, and see the keys each provider needs.

> [!NOTE]
>
> We don't charge for any usage for providers that you have connected to Bolna.\\
>
> We store all your provider credentials securely using [Infisical](https://infisical.com/).

Every provider you can bring to Bolna — telephony, LLM, TTS, STT and tools — is connected from a
single place in the dashboard: **Settings → Integrations**.

### Steps to add your own provider credentials:

**1. Log in to the dashboard**

Log in at [platform.bolna.ai](https://platform.bolna.ai)

**2. Open Settings → Integrations**

Navigate to **Settings** from the left menu bar and open the [**Integrations**](https://platform.bolna.ai/providers) page

**3. Find your provider**

Filter by **Telephony**, **LLM**, **TTS**, **STT** or **Tools**, or type the provider's name into **Filter providers...**

**4. Connect it**

Click **Connect** on the provider's card and fill in the credentials it asks for

**5. Save your Provider**

Save the provider. Its card now shows as connected, and the provider becomes selectable on your agents

![Integrations page under Settings in the Bolna dashboard, showing a provider filter box, Telephony, LLM, TTS, STT and Tools category filters, and provider cards such as Ai Sensy, AWS Marketplace, Azure OpenAI, Cal.com, Cartesia, Custom LLM, Deepgram, ElevenLabs and Exotel with Connect buttons](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/settings_integrations_page.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=0b4c4bd64ecca0d71f4a307b9569ab0d)

Settings → Integrations, with the Telephony, LLM, TTS, STT and Tools filters

> [!TIP]
>
> Already-connected providers show their status on the same card, and each card is where you
> disconnect or update credentials later.

We currently have the following providers which you can connect to Bolna.
All these keys **must** be added for the respective provider.

> [tab] Telephony
>
> > [accordion] Twilio
> >
> > | Property | Description |
> > | - | - |
> > | `TWILIO_ACCOUNT_SID` | Twilio account SID |
> > | `TWILIO_AUTH_TOKEN` | Twilio token |
> > | `TWILIO_PHONE_NUMBER` | Twilio phone number |
> >
> > For creating a free Twilio Account you can checkout their blog [How to Work with your Free Twilio Trial Account](https://www.twilio.com/docs/messaging/guides/how-to-use-your-free-trial-account)
>
> > [accordion] Plivo
> >
> > | Property | Description |
> > | - | - |
> > | `PLIVO_AUTH_ID` | Plivo auth ID |
> > | `PLIVO_AUTH_TOKEN` | Plivo auth token |
> > | `PLIVO_PHONE_NUMBER` | Plivo phone number |
>
> > [accordion] Vobiz
> >
> > | Property | Description |
> > | - | - |
> > | `VOBIZ_AUTH_ID` | Vobiz Auth ID |
> > | `VOBIZ_AUTH_TOKEN` | Vobiz Auth Token |
> > | `VOBIZ_PHONE_NUMBER` | Vobiz phone number |
>
> > [accordion] Exotel
> >
> > | Property | Description |
> > | - | - |
> > | `EXOTEL_API_KEY` | Exotel API Key |
> > | `EXOTEL_API_TOKEN` | Exotel API token |
> > | `EXOTEL_ACCOUNT_SID` | Exotel Account SID |
> > | `EXOTEL_DOMAIN` | Exotel Domain |
> > | `EXOTEL_PHONE_NUMBER` | Exotel phone number |
> > | `EXOTEL_OUTBOUND_APP_ID` | Exotel Outbound Application ID |
> > | `EXOTEL_INBOUND_APP_ID` | Exotel Inbound Application ID |

> [tab] LLM
>
> > [accordion] OpenAI
> >
> > | Property | Description |
> > | - | - |
> > | `OPENAI` | Your OpenAI API key |
>
> > [accordion] OpenRouter
> >
> > | Property | Description |
> > | - | - |
> > | `OPENROUTER` | Your OpenRouter API key |
>
> > [accordion] Azure OpenAI
> >
> > | Property | Description |
> > | - | - |
> > | `AZURE_OPENAI_API_KEY` | Your Azure API key |
> > | `AZURE_OPENAI_MODEL` | Your Azure OpenAI model |
> > | `AZURE_OPENAI_API_BASE` | Your Azure URL |
> > | `AZURE_OPENAI_API_VERSION` | Your Azure Model API version |
>
> > [accordion] Google Gemini
> >
> > | Property | Description |
> > | - | - |
> > | `GOOGLE` | Your Google Gemini API key |
>
> > [accordion] Custom LLM
> >
> > To use your own OpenAI-compatible model, or an inference provider such as Groq, Cerebras, Together AI, Fireworks AI, Baseten, Nebius, Simplismart or Modal, see [Custom LLM inference](https://www.bolna.ai/docs/custom-llm-inference).

> [tab] TTS
>
> > [accordion] ElevenLabs
> >
> > | Property | Description |
> > | - | - |
> > | `ELEVENLABS` | Your ElevenLabs API key |
>
> > [accordion] Cartesia
> >
> > | Property | Description |
> > | - | - |
> > | `CARTESIA` | Your Cartesia API key |
>
> > [accordion] Sarvam
> >
> > | Property | Description |
> > | - | - |
> > | `SARVAM` | Your Sarvam API key |
>
> > [accordion] Smallest
> >
> > | Property | Description |
> > | - | - |
> > | `SMALLEST` | Your Smallest API key |
>
> > [accordion] Custom TTS
> >
> > To use your own OpenAI-compatible text-to-speech server, see [Bring your own TTS](https://www.bolna.ai/docs/custom-tts.md).

> [tab] STT
>
> > [accordion] Deepgram
> >
> > | Property | Description |
> > | - | - |
> > | `DEEPGRAM` | Your Deepgram key |
>
> > [accordion] Soniox
> >
> > | Property | Description |
> > | - | - |
> > | `SONIOX` | Your Soniox key |
>
> > [accordion] Gemini
> >
> > | Property | Description |
> > | - | - |
> > | `GOOGLE` | Your Google AI key |

> [tab] Tools
>
> Tool providers are connected from the same **Integrations** page, under the **Tools** filter.
> Click **Connect** on the card and paste the API key you generated in the tool's own dashboard.
>
> > [accordion] Cal.com
> >
> > Connect your [Cal.com](https://platform.bolna.ai/auth/calcom) account so an agent can check and
> > book calendar slots during a live call. Generate the key from
> > [Cal.com → Settings → Developer → API keys](https://app.cal.com/settings/developer/api-keys).
> >
> > See [Book calendar slots](https://www.bolna.ai/docs/tool-calling/book-calendar-slots.md) for the agent-side configuration.
>
> > [accordion] AiSensy
> >
> > Connect your [AiSensy](https://platform.bolna.ai/auth/aisensy) account to send WhatsApp
> > templates from a workflow.

## Other ways to connect

> [card] [All integrations](https://www.bolna.ai/docs/integrations.md)
>
> Browse every Bolna integration, including Zapier, Make.com and viaSocket

> [card] [Bring your own SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview)
>
> Connect your own SIP carrier instead of a supported telephony provider

> [card] [Providers API](https://www.bolna.ai/docs/api-reference/providers/overview)
>
> Add, list and remove provider credentials programmatically

> [card] [Choosing providers](https://www.bolna.ai/docs/concepts/choosing-providers.md)
>
> Compare providers before you connect one


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.