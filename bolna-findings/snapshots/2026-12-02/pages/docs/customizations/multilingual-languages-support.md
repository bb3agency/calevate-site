> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Set up multilingual voice AI agents

> Deploy Bolna Voice AI agents in multiple languages. Configure per-language prompts, language switching, hand-in messages, and multilingual knowledge bases.

Bolna supports multiple languages, letting you deploy voice agents globally. Language support is integrated across all components: transcription, LLM processing, and voice synthesis.

![Bolna Languages Tab configuration showing English marked as the default language, with Dutch and Hindi alongside it](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-language.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=42d72981384dde403d72396296eb6f08)

Language selection in the Languages Tab showing English as the default language, with Dutch and Hindi alongside it

***

## How multilingual agents work

A multilingual agent can understand and respond in multiple languages within a single call. Here is how the pieces fit together:

> [card] Languages
>
> Add languages in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md). The [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) shows the same set for per-language audio settings.

> [card] Per-language prompts
>
> Each language gets its own prompt tab. With the [Single Prompt view (Beta)](https://www.bolna.ai/docs/agent-setup/single-prompt-view.md), new agents share one prompt and you mark the lines to translate.

> [card] Language switching
>
> A dropdown in the Languages Tab controls when the agent is allowed to switch mid-call.

***

## Setting up languages

Setting up a multilingual agent touches two tabs: languages are added, defaulted, and prompted per-language in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md#managing-languages), and each language gets its own voice, transcription, and [hand-in message](https://www.bolna.ai/docs/agent-setup/audio-tab.md#hand-in) in the [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md). See the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md#managing-languages) guide for the step-by-step walkthrough of adding, defaulting, and removing languages.

***

## Language switching

### When the agent may switch

In the [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md), the summary under the language strip — "Starts in **English**, can move to **Hindi**, **Dutch** when ..." — ends in a dropdown that sets when a switch is allowed:

| Option | What it means |
| - | - |
| **requested or auto detected** | The agent switches when the caller asks, and also when it detects the caller speaking another configured language. This is the default. |
| **the caller requested for it** | The agent only switches when the caller explicitly asks for another language. |

> [!TIP]
>
> For exactly what counts as "the caller speaking another language" — and why a stray English word or a read-out order number won't trip a switch — see [How Language Switching Works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md). It's best not to write language-switching instructions into your prompt; the system handles switching itself.

### Starting a call in another language

Every call starts in the default language unless you choose otherwise. To start a particular call in another configured language, pass `agent_data.language` on the Call API, or an `agent_language` variable in a batch CSV, inbound caller data, or a workflow. The call then opens with that language's own welcome message when one is set. See [Start a Call in a Chosen Language](https://www.bolna.ai/docs/customizations/start-call-in-language.md).

### Auto-switching system messages

Beyond the conversation itself, Bolna's built-in system messages (user-online check, hangup, tool-call wait) also follow the agent's active language automatically. See [Auto-Switch Languages](https://www.bolna.ai/docs/customizations/auto-switch-multilingual-messages.md) for the full guide.

***

## Per-language configuration

Each language you add gets its own independent configuration:

![Canvas with English marked as the default language, Hindi and Dutch language tabs, prompt editor showing Personality and Identity sections](https://mintcdn.com/bolna-54a2d4fe/wRPUSRR7s2gkvTws/images/getting-started/agent-setup/agent-prompt.png?fit=max\&auto=format\&n=wRPUSRR7s2gkvTws\&q=85\&s=3a7fe1676390e61b15b0bc9aad675827)

Canvas with English as the default language and Hindi and Dutch language tabs

| What | Where | Scope |
| - | - | - |
| **Prompt** | Agent Tab, language tabs | Per language |
| **[Welcome message](https://www.bolna.ai/docs/agent-setup/agent-tab.md#welcome-message-per-language)** | Agent Tab, Translations button in Agent Welcome Message | Per language, optional |
| **Agent name** | Languages Tab, Hand-in | Per language |
| **Hand-in message** | Languages Tab, Hand-in | Per language |
| **Language switch trigger** | Languages Tab | Shared across all |
| **Voice** | Languages Tab | Per language |
| **Transcription** | Languages Tab | Per language |

Each language can use a different transcription and voice provider. For example, use **Deepgram** for English transcription and **Sarvam** for Hindi, or **ElevenLabs** for English voice and **Sarvam** for Hindi voice. Select a language in the [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) to configure its providers independently.

> [!NOTE]
>
> Settings are independent per language. The agent name, hand-in message, transcription provider, and voice provider for Hindi do not affect English.

***

## Configuration best practices

A few configuration choices make a bigger difference than they might seem:

* **Give every language a distinct, native voice.** Never reuse one language's voice for another — an English voice on a Hindi or Tamil slot is one of the most common reasons an agent sounds "off" in that language, even when the words themselves are correct.
* **Match your TTS and transcription provider to the language.** Coverage and quality vary by provider and language; if one provider sounds noticeably worse on a specific language, try a different provider for just that language slot rather than the whole agent.
* **Set the language switch trigger deliberately**, rather than leaving it at the default. See [When the Agent May Switch](#when-the-agent-may-switch) above for what each option changes.
* **Consider a graph agent for multi-stage multilingual flows.** A [graph agent](https://www.bolna.ai/docs/graph-agent/introduction)'s conversation flow (the nodes and routing) stays identical across languages — only the spoken line inside each node changes per language — so one graph can cleanly serve every language your agent supports, instead of duplicating logic per language.
* **Keep temperature low for scripted, per-language lines.** Once the wording is pre-written and the flow is deterministic, a lower `temperature` keeps the model from paraphrasing away from the exact lines you wrote — see [Best Practices for Production-Grade Multilingual Prompts](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md#best-practices-for-production-grade-multilingual-prompts) for more on writing those lines.

***

## Supported languages

See [Supported languages](https://www.bolna.ai/docs/customizations/supported-languages) for every language and code you can add to an agent, and which ones support automatic mid-call detection.

### Indian languages by provider

Each Indian language needs a transcriber and a voice that both support it. This table lists the providers whose own pages in these docs list that language. A provider not listed for a language may still work, but its page doesn't confirm it, so place a test call first.

| Language | Code | Transcribers (speech-to-text) | Voices (text-to-speech) |
| - | - | - | - |
| [Hindi](https://www.bolna.ai/docs/customizations/hindi-voice-agent.md) | `hi` | [Sarvam](https://www.bolna.ai/docs/sarvam-transcriber.md), [Soniox](https://www.bolna.ai/docs/soniox.md), [Gemini](https://www.bolna.ai/docs/gemini-transcriber.md), [AssemblyAI](https://www.bolna.ai/docs/assemblyai.md), [Deepgram](https://www.bolna.ai/docs/deepgram-transcriber.md) `nova-2`, [Smallest AI](https://www.bolna.ai/docs/smallest-transcriber.md), [OpenAI](https://www.bolna.ai/docs/openai-transcriber.md) | [Sarvam](https://www.bolna.ai/docs/sarvam-voice.md), [Maya](https://www.bolna.ai/docs/maya.md), [Soniox](https://www.bolna.ai/docs/soniox-voice.md), [Navana](https://www.bolna.ai/docs/navana.md), [Kalpa Labs](https://www.bolna.ai/docs/kalpa.md), [Cartesia](https://www.bolna.ai/docs/cartesia.md), [ElevenLabs](https://www.bolna.ai/docs/elevenlabs-voice.md) |
| [Bengali](https://www.bolna.ai/docs/customizations/languages/bengali.md) | `bn` | Sarvam, Soniox, Gemini | Sarvam, Maya, Soniox, Navana, ElevenLabs |
| [Tamil](https://www.bolna.ai/docs/customizations/languages/tamil.md) | `ta` | Sarvam, Soniox, Gemini, Smallest AI | Sarvam, Maya, Soniox, Navana, ElevenLabs |
| [Telugu](https://www.bolna.ai/docs/customizations/languages/telugu.md) | `te` | Sarvam, Soniox, Gemini, Smallest AI | Sarvam, Maya, Soniox, Navana, ElevenLabs |
| [Marathi](https://www.bolna.ai/docs/customizations/languages/marathi.md) | `mr` | Sarvam, Soniox, Gemini, AssemblyAI | Sarvam, Maya, Soniox, Navana, ElevenLabs |
| [Gujarati](https://www.bolna.ai/docs/customizations/languages/gujarati.md) | `gu` | Sarvam, Soniox, Gemini | Sarvam, Maya, Soniox, Navana, ElevenLabs |
| [Kannada](https://www.bolna.ai/docs/customizations/languages/kannada.md) | `kn` | Sarvam, Soniox, Gemini, Smallest AI | Sarvam, Maya, Soniox, Navana, ElevenLabs |
| [Malayalam](https://www.bolna.ai/docs/customizations/languages/malayalam.md) | `ml` | Sarvam, Soniox, Gemini, Smallest AI | Sarvam (`bulbul:v3` only), Maya, Soniox, Navana, ElevenLabs |
| [Punjabi](https://www.bolna.ai/docs/customizations/languages/punjabi.md) | `pa` | Sarvam, Soniox | Sarvam, Maya, Soniox, ElevenLabs |
| [Odia](https://www.bolna.ai/docs/customizations/languages/odia.md) | `od` | Sarvam | Sarvam (`bulbul:v3` only), Maya, Navana |
| Assamese | `as` | Sarvam | None confirmed |
| [Urdu](https://www.bolna.ai/docs/customizations/languages/urdu.md) | `ur` | AssemblyAI | Soniox |

Notes from the provider pages:

* **Sarvam** transcription does not accept Urdu through Bolna yet. Sarvam TTS has no Assamese voice, even though an Assamese synthesizer config passes validation. Malayalam and Odia have no `bulbul:v4-flash` voices, so they use `bulbul:v3`.
* **ElevenLabs** `eleven_v4_turbo` and `eleven_v3_conversational` support Hindi, Tamil, Bengali, Marathi, Gujarati, Kannada, Malayalam, Telugu and Punjabi, per the [September 2026](https://www.bolna.ai/docs/changelog/september-2026.md) and [August 2026](https://www.bolna.ai/docs/changelog/august-2026.md) changelogs. Older ElevenLabs models are not confirmed for these languages.
* **Maya** lists Odia under the code `or`.
* **Navana** voices each speak all ten of its languages. Set Odia as `od`; Bolna sends it to Navana as `or`.
* **Kalpa Labs** speaks Hindi, English and code-switched Hinglish from one model, with no `language` setting.
* **Cartesia** `sonic-3.6` lists Hindi; Odia and Urdu are not yet selectable in Bolna.
* **Gladia** handles English and Hindi code-switching, and **Soniox** has a multilingual option for callers who mix English and an Indian language in one sentence.

Building an agent in one of these languages? Each language name in the table links to its guide, with recommended settings and an API example. See the [languages overview](https://www.bolna.ai/docs/customizations/languages/overview) for all of them.

***

## Writing effective multilingual prompts

> [card] Use native script
>
> Write prompts in the language's native script, not phonetic English. "नमस्ते" not "Namaste".

> [card] Include accented characters
>
> Use proper accents for European languages. "Cómo estás?" not "Como estas?"

> [!TIP]
>
> Read the full [guide for writing prompts in non-English languages](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md) for native-script examples and detailed best practices.

***

## Multilingual knowledge bases

If your agent uses knowledge bases with non-English documents, enable **multilingual** support when creating the knowledge base. This supports 100+ languages, allowing your agent to retrieve information regardless of document or query language.

> [!NOTE]
>
> Learn more in the [Knowledge Base documentation](https://www.bolna.ai/docs/knowledge-base/add-sources.md#multilingual-knowledge-bases).

***

## Next steps

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Add languages and configure per-language prompts

> [card] [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
>
> Set up voices, transcription, and hand-in messages

> [card] [How language switching works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)
>
> The decision engine behind mid-call switching, and what triggers it

> [card] [Auto-switch languages](https://www.bolna.ai/docs/customizations/auto-switch-multilingual-messages.md)
>
> Auto-detect and switch system messages by language

> [card] [Non-English prompts guide](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md)
>
> Best practices for writing multilingual prompts

> [card] [Multilingual agent quickstart](https://www.bolna.ai/docs/quickstarts/multilingual.md)
>
> Build the same setup over the API instead


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.