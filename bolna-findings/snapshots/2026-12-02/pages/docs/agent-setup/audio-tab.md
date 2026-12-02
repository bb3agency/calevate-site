> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Configure languages, voice and transcription settings

> Set up languages, voice, and transcription for your Bolna Voice AI agent. Pick providers, select voices, clone custom voices, and tune audio quality.

The **Languages** tab (previously labeled **Audio**) controls how your agent listens and speaks. Pick the language you are configuring, then set its voice and transcription providers and tune audio quality. For multilingual agents, you can select **different transcription and voice providers and hand-in messages per language**.

![Languages Tab with Settings for English and Hindi (Default), Voice section showing ElevenLabs provider, Eleven Multilingual v2 model and a voice selector with Advanced settings, and Transcription section with deepgram nova-3, Keywords and Context fields](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/audio-tab.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=8ee118b46771a48e0628da8fcd326471)

Languages Tab showing per-language Voice (ElevenLabs) and Transcription (Deepgram) settings

***

## Languages

The strip at the top of the tab, labeled **Settings for**, selects which language the voice and transcription settings below apply to. The language marked `(Default)` is the one your agent opens every conversation in.

![Settings for strip with an English tab and a selected Hindi (Default) tab, and the summary line Starts in Hindi, can move to English when requested or auto detected](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-language.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=42d72981384dde403d72396296eb6f08)

Settings for strip with Hindi as the default language and English as the additional language, and the switching-condition dropdown below

> [!NOTE]
>
> Languages are **added, removed, and promoted to default** in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md). On this tab the strip only switches between the languages you already configured there.

### When the agent switches language

For multilingual agents, a summary under the strip recaps the setup — for example "Starts in **English**, can move to **Hindi**, **Dutch** when ..." — and ends in a dropdown that controls when a switch is allowed: **requested or auto detected** (the default) or **the caller requested for it**. See [When the Agent May Switch](https://www.bolna.ai/docs/customizations/multilingual-languages-support#when-the-agent-may-switch) for what each option means, and [How Language Switching Works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md) for exactly what counts as "the caller speaking another language" — why a stray English word or a read-out order number won't trip a switch.

### Supported languages

See the [Supported languages](https://www.bolna.ai/docs/customizations/supported-languages) page for the full list of languages Bolna can be configured with.

***

## Voice

Controls how your agent sounds when speaking to the caller. For multilingual agents, each language can have its own voice provider, model, and voice. Select a language in the strip above to configure its voice settings independently.

![Bolna Voice settings showing ElevenLabs provider, Eleven Multilingual v2 model, Tripti - Calm and Clear voice selected, a play preview button and a collapsed Advanced settings panel](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-tts.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=f60fae6f7e642fbcea095fcc6c1b10d5)

Voice configuration with ElevenLabs as provider, Eleven Multilingual v2 as model, and the Tripti voice selected, with the Advanced settings panel collapsed

### Provider, model, and voice

**1. Select a Provider**

Choose from **AzureTTS**, **Cartesia**, **ElevenLabs**, or **Sarvam**.

**2. Pick a Model**

Select the model that fits your latency and quality needs (e.g., ElevenLabs `eleven_turbo_v2_5` for low latency).

**3. Choose a Voice**

Click the **Voice** dropdown to browse all voices for the selected provider and model.

### Browsing voices

Click the Voice dropdown to see a searchable list of all available voices. Filter by gender using the **All**, **Male**, **Female**, and **Neutral** tabs. Each voice shows a **play button** so you can preview it before selecting.

![Bolna voice selector dropdown with a Search voices box, gender filter tabs for All Male Female and Neutral, voices including Anika, Raju, Aakash Aryan and Tripti with play buttons, and an Add new voice link at the bottom](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-voice-selector.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=36561a4a2cf8ae34e447dddfcddfb557)

Voice selector dropdown showing a searchable list of voices with gender filter tabs and play preview buttons

### Preview welcome message

Click the **play button** next to the Voice dropdown to hear the selected voice speak your agent's welcome prompt (configured in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)). This lets you test how the voice sounds before going live.

### Voice tuning parameters

Fine-tune your agent's voice using the sliders under **Advanced settings**, below the voice selector. Available parameters may vary by provider.

| Parameter | What it controls |
| - | - |
| **Buffer Size** | Audio buffered before playback begins. Higher values produce smoother audio but increase delay. Values between 150 and 250 work well for real-time conversations. |
| **Speed Rate** | Speaking speed. `1` is natural pace, above `1` is faster, below `1` is slower. |
| **Similarity Boost** | How closely the output matches the original voice sample. Higher values are more faithful but may reduce naturalness. |
| **Stability** | Voice consistency across sentences. Higher values keep tone steady, lower values add expressive variation. |
| **Style Exaggeration** | Emphasis on stylistic characteristics. `0` is neutral, higher values add more personality. |
| **Clone Strength** | ElevenLabs v4 Turbo only. How closely a professional voice clone follows its recordings. Higher stays closer, lower sounds more versatile, and ElevenLabs recommends `0`. Until you move the slider, calls use the strength saved on the voice in ElevenLabs. Other voices ignore it. |

> [!WARNING]
>
> High **Buffer Size** improves quality but adds latency. If callers notice a delay before the agent speaks, lower this value.

#### Extra request params

With a [custom TTS](https://www.bolna.ai/docs/custom-tts.md) voice selected, **Advanced settings** also shows **Extra request params**. Switch it on to send your server any request fields it supports as JSON, such as a speaking speed, a language or delivery instructions: `{"speed": 1.2, "language": "English"}`. The example button fills in a speed. See [Extra request params](https://www.bolna.ai/docs/custom-tts.md#extra-request-params).

![Voice settings with Custom as provider and model and a blurred custom voice name, and the Advanced settings panel open with Buffer Size, the Extra request params toggle switched on, a JSON box containing speed set to 1.8, and a Speed 1.2x example button](https://mintcdn.com/bolna-54a2d4fe/TekekJjlDmGwfel7/images/getting-started/agent-setup/tts-extra-request-params.png?fit=max\&auto=format\&n=TekekJjlDmGwfel7\&q=85\&s=3134bbe333eb0bb6d00b3dec4d894e3e)

Extra request params under the voice's Advanced settings, shown when a custom TTS voice is selected

### Pronunciation

On ElevenLabs voices, and Cartesia `sonic-3` and newer, the **Pronunciation** section below the voice settings lists words and how the agent should say them, such as `HDFC` as "H D F C bank". Each language has its own list. Add words one by one or import a CSV or JSON file. See [Pronunciation](https://www.bolna.ai/docs/customizations/pronunciation.md).

![Languages tab with English (Default), Gujarati and Hindi in the Settings for strip, the Voice section with ElevenLabs, Eleven Multilingual v2 and the Chef DJ voice, and below it the Pronunciation section with Word and Pronounce as fields, an Add word button and an Import button](https://mintcdn.com/bolna-54a2d4fe/4URLMQEyjDev1TMf/images/getting-started/agent-setup/audio-pronunciation.png?fit=max\&auto=format\&n=4URLMQEyjDev1TMf\&q=85\&s=def3419cbaeb2d77b7fc1d57c1a76e94)

The Pronunciation section below the Voice settings, for the English voice of a multilingual agent

***

## Adding and cloning voices

Open the **Voice** dropdown and click **Add new voice** at the bottom to add a custom voice by ID or clone one from an audio sample. This opens the **Add Voice** dialog.

> [!NOTE]
>
> Custom voice uploads are **only available for ElevenLabs and Cartesia**.

### Add a voice by ID

Use this when you already have a voice ID from your provider's voice library.

![Bolna Add Voice modal with the Add by ID tab active, ElevenLabs selected as provider, a Voice ID field with placeholder pNInz6obpgDQGcFmaJgB, a link to the ElevenLabs voice library, and a blue Add voice button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-add-voice.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=50d838241e15eed016212e65c7c504dd)

Add Voice dialog with the Add by ID tab selected, ElevenLabs as provider, and a Voice ID input field

**1. Select the Add by ID tab**

Make sure the **Add by ID** tab is selected in the dialog.

**2. Choose a Provider**

Select **ElevenLabs** or **Cartesia**.

**3. Enter the Voice ID**

Paste the voice ID from your provider. For ElevenLabs, find IDs in the [ElevenLabs voice library](https://elevenlabs.io/voice-library).

**4. Click Add voice**

The voice will appear in the Voice dropdown for all your agents.

### Clone a voice

Create a new voice by uploading an audio recording. Useful for maintaining a consistent brand voice or using a specific person's voice (with their permission).

![Bolna Add Voice modal on the Clone Voice tab with ElevenLabs selected as provider, Voice name placeholder Sales Assistant Voice, Description placeholder Warm male Indian accent, Sample language Hindi (hi), and a drag-and-drop upload area for audio files up to 10 MB](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-clone-voice.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=2889db23870db3ec3baffe64d7ad6893)

Clone Voice tab with fields for Provider, Voice name, Description, Sample language, and a file upload area

**1. Select the Clone Voice tab**

Switch to the **Clone Voice** tab in the dialog.

**2. Choose a Provider**

Select **ElevenLabs** or **Cartesia**.

**3. Enter Voice Details**

Add a **Voice name** (e.g., "Sales Assistant Voice") and **Description** (e.g., "Warm male Indian accent").

**4. Select Sample Language**

Choose the language of your audio sample.

**5. Upload an Audio Sample**

Drag and drop your audio file or click **click to browse**. Audio files only, maximum 10 MB.

**6. Click Clone voice**

The platform processes your sample and adds the new voice to the Voice dropdown.

### Supported languages for voice cloning

Both ElevenLabs and Cartesia support cloning in the same [languages Bolna supports](https://www.bolna.ai/docs/customizations/supported-languages), plus an additional **Indian Multilingual** sample-language option.

> [!TIP]
>
> For best results, use a clean recording with no background noise, a single speaker, and at least 30 seconds of continuous speech.

***

## Transcription

Controls how your agent converts the caller's spoken words into text before the LLM processes them. For multilingual agents, each language can have its own transcription provider and model. Select a language in the strip above to configure its transcription settings independently.

> [!NOTE]
>
> Different languages may perform better with different providers — see [Per-Language Configuration](https://www.bolna.ai/docs/customizations/multilingual-languages-support#per-language-configuration) for a worked example.

![Bolna transcription settings showing Provider set to deepgram, Model set to nova-3, a Keywords field listing Bolna, account number, customer service, and a Context field](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/audio-stt.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=6b001b0a7a345bb1a4e0fe37c504f0e6)

Transcription configuration with Deepgram nova-3 selected, plus Keywords and Context fields

### Provider and model

Choose a transcription provider from the **Provider** dropdown, then pick the specific model from the **Model** dropdown.

| Provider | What it offers |
| - | - |
| **Deepgram** | High-accuracy, low-latency transcription; reads the Keywords field |
| **Deepgram Flux** | Turn detection inside the model; lowest latency and most accurate barge-in |
| **AssemblyAI** | Universal-3.6 Pro: 32 languages with code-switching, strong on short answers and noisy lines |
| **Azure** | Microsoft Azure Speech Services |
| **ElevenLabs** | Scribe realtime; also reads the Keywords field (first 50 terms) |
| **Gemini** | Google Gemini streaming speech-to-text |
| **Gladia** | Multilingual transcription with code-switching |
| **Google** | Google Cloud Speech-to-Text |
| **OpenAI** | GPT Realtime transcription with built-in VAD |
| **Sarvam** | Optimized for Indian languages like Hindi, Tamil, and Telugu |
| **Smallest** | Lightweight, fast transcription provider |
| **Soniox** | Multilingual with native mid-sentence code-switching |

### Keywords

Boost recognition accuracy for specific words the transcriber might miss, such as brand names, product names, or technical terms. Enter one term per entry, comma-separated (e.g., `Bruce, Acme, Meesho`).

> [!NOTE]
>
> Not every transcriber reads this field,When your
> selected transcriber or model can't use it, the box is shown disabled. See
> [provider support](https://www.bolna.ai/docs/customizations/asr-keywords-and-context.md#provider-support) for which providers
> read it and their limits.

> [!WARNING]
>
> The boost value is not passed through to the transcriber. Deepgram receives the terms as `keyterm` on
> `nova-3` and Flux and as `keywords` on `nova-2` and earlier; ElevenLabs receives them as keyterms.
> None of those carry weights, and agents created through the
> [Create Agent API](https://www.bolna.ai/docs/api-reference/agent/v2/create.md) have the `:boost` suffix stripped before storage.
> Enter plain terms such as `Bruce` rather than `Bruce:100`.

### Advanced settings

Some transcribers have settings of their own, under **Advanced settings** below the Keywords and Context fields. The section is collapsed by default and only appears for a provider that has such settings.

![Bolna Transcription settings with Provider set to assembly and Model set to universal-3-6-pro, Keywords and Context fields, and an expanded Advanced settings panel showing Mode set to Balanced, VAD threshold set to 0.2 and Longest pause in a turn set to 1280](https://mintcdn.com/bolna-54a2d4fe/aqfv3Q6JZJEwm63M/images/getting-started/agent-setup/audio-stt-assemblyai-advanced.png?fit=max\&auto=format\&n=aqfv3Q6JZJEwm63M\&q=85\&s=735080f09935e57a111a09531062eee9)

AssemblyAI transcription with Advanced settings expanded, showing Mode, VAD threshold and Longest pause in a turn at AssemblyAI's defaults

| Provider | Settings |
| - | - |
| **AssemblyAI** | **Mode**, **VAD threshold** and **Longest pause in a turn**. Mode applies to the Universal-3 models only |
| **Deepgram Flux** | **EndOfTurn Threshold**, **EndOfTurn Timeout** and **Eager EndOfTurn** |
| **OpenAI** | **Transcription Delay** and **Noise Reduction** |

Each AssemblyAI setting opens on the value AssemblyAI uses when you leave it alone, so you can see what you are changing from. Raise **Longest pause in a turn** if callers get cut off while reading out numbers or addresses, and raise **VAD threshold** if line noise interrupts the agent. See [AssemblyAI session settings](https://www.bolna.ai/docs/assemblyai.md#session-settings) for what each does and the settings available over the API.

***

## Hand-in

Shown only when the agent has more than one language. These two fields cover how the agent moves **into** the language selected in the strip above.

| Field | Description |
| - | - |
| **Agent name** | How the agent introduces itself while switching to this language, e.g. `Maya`. |
| **Hand-in message** | What the agent says while transitioning into this language, for example `Connecting you to Maya, who speaks Hindi.` |

> [!NOTE]
>
> Both are **optional** — leave them blank and the agent switches without a spoken hand-in line. These fields used to live under **Advanced Settings** in the Agent Tab, where they were called Agent Name and Handoff Message. They are still per language — the values set for Hindi do not affect English.

***

## Next steps

> [card] [Engine tab](https://www.bolna.ai/docs/agent-setup/engine-tab.md)
>
> Configure interruption handling, endpointing, and latency

> [card] [Multilingual support](https://www.bolna.ai/docs/customizations/multilingual-languages-support)
>
> Set up agents that speak multiple languages in a single call

> [card] [How language switching works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)
>
> The detection engine behind mid-call switching

> [card] [Clone voices](https://www.bolna.ai/docs/clone-voices.md)
>
> Create a custom voice from an audio sample

> [card] [Deepgram provider](https://www.bolna.ai/docs/deepgram-transcriber.md)
>
> Explore Deepgram transcription models and keyword boosting


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.