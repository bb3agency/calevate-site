> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Patch update to voice AI agent API

> Partially update a Bolna voice AI agent: name, welcome message, webhook URL, voice, pronunciation words, calling guardrails, telephony provider and prompts.

Partially update an existing agent. Unlike the [full update](https://www.bolna.ai/docs/api-reference/agent/v2/update.md) (`PUT`), which replaces the entire agent configuration, `PATCH` only touches the attributes you include in the request body — everything else is left unchanged.

Returns HTTP **200** with `{ "message": "success", "state": "updated" }`.

> [!TIP]
>
> Use `PATCH` for small, targeted edits (renaming an agent, swapping a voice, updating a webhook URL). Use [`PUT`](https://www.bolna.ai/docs/api-reference/agent/v2/update) when you need to rewrite tasks, toolchains, or the full prompt structure.

## Updatable attributes

Only the following attributes can be updated via `PATCH`. Any other field in the body is ignored.

| Attribute | Location | Description |
| - | - | - |
| `agent_name` | `agent_config` | Display name of the agent. |
| `agent_welcome_message` | `agent_config` | First message the agent speaks when a call connects. |
| `webhook_url` | `agent_config` | URL that receives the [execution payload](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) as call status changes. Whitelist source IPs `13.203.39.153`, `13.126.9.249` and `13.202.133.53`. Pass `null` to remove it. |
| `synthesizer` | `agent_config` | Text-to-speech configuration (provider, voice, model, [pronunciation words](#pronunciation_rules), etc.). Fields you leave out stay as saved. |
| `ingest_source_config` | `agent_config` | CRM ingestion source for inbound agents (`api`, `csv`, or `google_sheet`). |
| `telephony_provider` | `agent_config` | Telephony provider. Changing it auto-updates the audio format. |
| `calling_guardrails` | `agent_config` | Time-based restrictions for outbound calls. |
| `call_summary_enabled` | `agent_config` | Runs a platform summary pass after each call (boolean, off by default). |
| `agent_prompts` | top-level | Prompts per task, keyed as `task_1`, `task_2`, … |

> [!NOTE]
>
> All agent-config attributes go inside the `agent_config` object. `agent_prompts` is a top-level key, a sibling of `agent_config`.

## pronunciation\_rules

Send `synthesizer.pronunciation_rules` to replace the agent's pronunciation word list. The rest of the voice stays as saved. On a multilingual agent, it replaces the list of the language the agent starts in. Send `[]` to clear it.

```json theme={"system"}
{
  "agent_config": {
    "synthesizer": {
      "pronunciation_rules": [
        { "word": "HDFC", "say_as": "H D F C bank" },
        { "word": "Pune", "say_as": "Poona" }
      ]
    }
  }
}
```

The list is applied to calls a few seconds later, and [Get pronunciation status](https://www.bolna.ai/docs/api-reference/agent/v2/get_pronunciation_status.md) tells you when. See [Pronunciation](https://www.bolna.ai/docs/customizations/pronunciation.md) for limits and per-language lists.

## calling\_guardrails

Restrict when your agent places outbound calls. Calls triggered outside the allowed window are automatically rescheduled to the next allowed start time in the **recipient's** timezone. It accepts two keys:

| Key | Type | Description |
| - | - | - |
| `call_start_hour` | integer (0–23) | Start of the allowed calling window, 24-hour format. |
| `call_end_hour` | integer (0–23) | End of the allowed calling window, 24-hour format. Must be `≥ call_start_hour`. |

```json Update calling guardrails theme={"system"}
{
  "agent_config": {
    "calling_guardrails": {
      "call_start_hour": 9,
      "call_end_hour": 21
    }
  }
}
```

> [!NOTE]
>
> Hours use 24-hour format: `0` = midnight, `9` = 9 AM, `17` = 5 PM, `21` = 9 PM. See the [Calling Guardrails guide](https://www.bolna.ai/docs/outbound/calling-guardrails.md) for rescheduling behavior and regional calling regulations.

## telephony\_provider

Switch the telephony provider the agent uses. When changed, the agent's audio input/output format is updated automatically to match the provider (`wav` for `twilio`/`plivo`/`exotel`/`vobiz`, `linear16` for `trunk`, `ulaw` for `sip-trunk`).

Accepted values: `twilio`, `plivo`, `exotel`, `vobiz`, `trunk`, `sip-trunk`, `default`. `trunk` is the provider for [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview); `sip-trunk` is for Legacy SIP trunks (deprecated).

```json Switch to SIP trunk theme={"system"}
{
  "agent_config": {
    "telephony_provider": "trunk"
  }
}
```

> [!NOTE]
>
> An agent on `trunk` places outbound calls from your trunk's numbers. To answer inbound calls, assign the agent to a trunk number with [`PATCH /trunk/numbers/{number_id}`](https://www.bolna.ai/docs/api-reference/trunks/assign_agent). See [Receive calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/inbound-calls.md).

## Examples

```json Rename + new welcome message theme={"system"}
{
  "agent_config": {
    "agent_name": "Support Agent v2",
    "agent_welcome_message": "Hi! Thanks for calling. How can I help?"
  }
}
```

```json Update webhook URL theme={"system"}
{
  "agent_config": {
    "webhook_url": "https://your-server.com/bolna-webhook"
  }
}
```

```json Change the voice theme={"system"}
{
  "agent_config": {
    "synthesizer": {
      "provider": "elevenlabs",
      "provider_config": {
        "voice": "Angelica",
        "voice_id": "IkSv4tkouLJ6kYsQA7XD",
        "model": "eleven_turbo_v2_5"
      },
      "stream": true,
      "buffer_size": 250,
      "audio_format": "wav"
    }
  }
}
```

```json Update a task prompt theme={"system"}
{
  "agent_prompts": {
    "task_1": {
      "system_prompt": "You are a helpful support agent. Keep replies short."
    }
  }
}
```

You can also combine multiple attributes in a single request:

```json Combined patch theme={"system"}
{
  "agent_config": {
    "agent_name": "Sales Agent",
    "webhook_url": "https://your-server.com/bolna-webhook",
    "telephony_provider": "plivo",
    "calling_guardrails": {
      "call_start_hour": 9,
      "call_end_hour": 21
    }
  },
  "agent_prompts": {
    "task_1": {
      "system_prompt": "You are an outbound sales agent. Be concise and friendly."
    }
  }
}
```

```json 200 Response theme={"system"}
{
  "message": "success",
  "state": "updated"
}
```

## Next steps

> [card] [Full update (PUT)](https://www.bolna.ai/docs/api-reference/agent/v2/update.md)
>
> Replace the entire agent configuration, tasks, and prompts.

> [card] [Calling guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md)
>
> Control outbound call timing and rescheduling.

> [card] [Set inbound agent](https://www.bolna.ai/docs/api-reference/inbound/agent.md)
>
> Map a phone number to an agent for inbound calls.

> [card] [Webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Receive call results without polling.


## OpenAPI

````yaml PATCH /v2/agent/{agent_id}
openapi: 3.1.0
info:
  title: Bolna API
  description: >-
    Use and leverage Bolna Voice AI using APIs through HTTP requests from any
    language in your applications and workflows.
  license:
    name: MIT
  version: 1.0.0
servers:
  - url: https://api.bolna.ai
    description: Production server
security:
  - bearerAuth: []
tags:
  - name: SIP trunks
    description: >-
      Bring-your-own-carrier SIP trunks, their gateways, carrier IPs and
      numbers.
paths:
  /v2/agent/{agent_id}:
    patch:
      description: Patch update an agent
      parameters:
        - in: path
          name: agent_id
          required: true
          schema:
            type: string
            format: uuid
      requestBody:
        description: Update an agent
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/AgentPatchRequest'
        required: true
      responses:
        '200':
          description: agent status response
          content:
            application/json:
              example:
                message: success
                state: updated
        '400':
          description: unexpected error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
    AgentPatchRequest:
      properties:
        agent_config:
          $ref: '#/components/schemas/AgentConfigPatchRequest'
          description: Configuration of the agent
        agent_prompts:
          $ref: '#/components/schemas/AgentPrompt'
          description: >-
            Prompts to be provided to the agent. It can have multiple tasks of
            the form `task_<task_id>`
      type: object
    Error:
      required:
        - error
        - message
      type: object
      properties:
        error:
          type: integer
          format: int32
        message:
          type: string
    AgentConfigPatchRequest:
      type: object
      properties:
        agent_name:
          description: The name of the agent
          type: string
          example: Alfred
        agent_welcome_message:
          description: >-
            Initial welcome message by agent. On a multilingual agent, a
            language's own `welcome_message` replaces it for calls that start in
            that language.
          type: string
          example: How are you doing Bruce?
        webhook_url:
          description: >-
            Webhook URL to receive execution data for all conversations as
            [get_execution API](/api-reference/executions/get_execution). Bolna
            POSTs the execution payload as the call status changes (multiple
            events per call). **Whitelist source IPs `13.203.39.153`,
            `13.126.9.249` and `13.202.133.53`** on your server to ensure
            delivery.
          type: string
          example: null
        synthesizer:
          $ref: '#/components/schemas/Synthesizer'
          type: object
          description: Configuration of Synthesizer model for the agent task
        ingest_source_config:
          $ref: '#/components/schemas/IngestSourceConfig'
        telephony_provider:
          type: string
          description: >-
            The telephony provider to use for this agent. When changed, the
            agent's audio input/output format is automatically updated to match
            the provider: `wav` for twilio/plivo/exotel/vobiz, `linear16` for
            `trunk` ([SIP trunks](/api-reference/trunks/overview)), and `ulaw`
            for `sip-trunk` (Legacy SIP trunks, deprecated).
          enum:
            - twilio
            - plivo
            - exotel
            - vobiz
            - trunk
            - sip-trunk
            - default
          example: trunk
        calling_guardrails:
          type: object
          description: >-
            Time-based restrictions for outbound calls. See the [Calling
            Guardrails guide](/outbound/calling-guardrails) for details.
          properties:
            call_start_hour:
              type: integer
              minimum: 0
              maximum: 23
              description: >-
                Start of allowed calling window in 24-hour format (recipient's
                timezone)
              example: 9
            call_end_hour:
              type: integer
              minimum: 0
              maximum: 23
              description: >-
                End of allowed calling window in 24-hour format (recipient's
                timezone)
              example: 21
        call_summary_enabled:
          type: boolean
          default: false
          description: >-
            Runs a platform summary pass after each call. The summary is written
            to the execution's `summary` field and to `extracted_data` under
            `General > Call Summary` with only a `subjective` value. Disabled
            agents produce no call summary.
    AgentPrompt:
      properties:
        task_1:
          type: object
          properties:
            system_prompt:
              description: The system prompt fed into the agent
              type: string
              example: >-
                What is the Ultimate Question of Life, the Universe, and
                Everything?
          required:
            - system_prompt
      type: object
    Synthesizer:
      properties:
        provider:
          type: string
          description: >-
            Text-to-speech provider. Any other value is rejected with `400
            Invalid value for provider:'<value>' provided`. Each provider takes
            its own `provider_config` shape. See [Supported
            providers](/api-reference/agent/v2/create#synthesizer).
          enum:
            - elevenlabs
            - cartesia
            - sarvam
            - smallest
            - deepgram
            - polly
            - azuretts
            - rime
            - openai
            - gemini
            - maya
            - kalpa
            - soniox
            - navana
          example: elevenlabs
        provider_config:
          description: >-
            Provider-specific voice settings; pick the tab matching your
            `provider`. Resolve a valid `model` and `voice_id` pair with [List
            voices](/api-reference/voice/get_all) first. Most providers also
            require `language` here.
          oneOf:
            - $ref: '#/components/schemas/ElevenLabsConfig'
            - $ref: '#/components/schemas/CartesiaConfig'
            - $ref: '#/components/schemas/SarvamTtsConfig'
            - $ref: '#/components/schemas/SmallestTtsConfig'
            - $ref: '#/components/schemas/DeepgramConfig'
            - $ref: '#/components/schemas/PollyConfig'
            - $ref: '#/components/schemas/AzureTtsConfig'
            - $ref: '#/components/schemas/RimeConfig'
            - $ref: '#/components/schemas/OpenAIConfig'
            - $ref: '#/components/schemas/GeminiTtsConfig'
            - $ref: '#/components/schemas/MayaConfig'
            - $ref: '#/components/schemas/KalpaConfig'
            - $ref: '#/components/schemas/SonioxTtsConfig'
            - $ref: '#/components/schemas/NavanaConfig'
        stream:
          type: boolean
          default: true
        caching:
          type: boolean
          default: true
          description: >-
            Re-use synthesised audio for repeated text (welcome messages, static
            lines) instead of re-synthesising it
        buffer_size:
          type: integer
          default: 250
          example: 250
        audio_format:
          type: string
          default: wav
          enum:
            - wav
        pronunciation_rules:
          type: array
          nullable: true
          maxItems: 100
          description: >-
            Words and how the voice should say them, for brand names, acronyms,
            codes and place names. Used on `elevenlabs`, and on `cartesia`
            `sonic-3` and newer; other providers ignore it. Each word can appear
            once, ignoring capitalization, and an agent can have up to 100 words
            across all its languages. On a multilingual agent, each language has
            its own list under
            `multilingual_config.languages.<code>.synthesizer.pronunciation_rules`,
            and a list set here is used for the language the agent starts in.
            See [Pronunciation](/customizations/pronunciation).
          items:
            $ref: '#/components/schemas/PronunciationRule'
        fallbacks:
          type: array
          nullable: true
          description: >-
            Voices to move to, in order, when this one fails during a call. Each
            is a voice with its own `provider` and `provider_config`, and cannot
            have fallbacks of its own. A custom TTS cannot be a fallback. On a
            multilingual agent, this list covers the language the agent starts
            in; each language sets its own under
            `multilingual_config.languages.<code>.synthesizer.fallbacks`. See
            [Fallback models](/customizations/fallback-models).
          items:
            $ref: '#/components/schemas/Synthesizer'
      type: object
      required:
        - provider
        - provider_config
    IngestSourceConfig:
      type: object
      description: >-
        Configuration for ingestion source used for inbound agents. Required
        fields vary by `source_type`.
      properties:
        source_type:
          type: string
          enum:
            - api
            - csv
            - google_sheet
          description: Type of CRM ingestion source
          example: api
        source_url:
          type: string
          format: uri
          nullable: true
          description: API or Google Sheet URL
          example: https://example.com/api/data
        source_auth_token:
          type: string
          nullable: true
          description: Bearer token for API authentication
          example: abc123
        source_name:
          type: string
          nullable: true
          description: File or sheet name
          example: leads_sheet_june.csv
      allOf:
        - if:
            properties:
              source_type:
                const: api
          then:
            required:
              - source_url
              - source_auth_token
        - if:
            properties:
              source_type:
                const: csv
          then:
            required:
              - source_name
        - if:
            properties:
              source_type:
                const: google_sheet
          then:
            required:
              - source_name
              - source_url
    ElevenLabsConfig:
      title: ElevenLabs
      description: '[ElevenLabs](/elevenlabs-voice) text-to-speech.'
      properties:
        voice:
          type: string
          description: Display name of the voice, exactly as the voice catalogue returns it
          example: Angelica
        voice_id:
          type: string
          description: >-
            ElevenLabs voice id, from [List
            voices](/api-reference/voice/get_all)
          example: IkSv4tkouLJ6kYsQA7XD
        model:
          type: string
          enum:
            - eleven_turbo_v2_5
            - eleven_flash_v2_5
            - eleven_multilingual_v2
            - eleven_v3_conversational
            - eleven_v4_turbo
          example: eleven_turbo_v2_5
        temperature:
          type: number
          format: float
          default: 0.5
        similarity_boost:
          type: number
          format: float
          default: 0.75
        speed:
          type: number
          format: float
          default: 1
        style:
          type: number
          format: float
          default: 0
        clone_strength:
          type: number
          format: float
          nullable: true
          minimum: 0
          maximum: 1
          description: >-
            `eleven_v4_turbo` only. How closely a professional voice clone
            fine-tuned for v4 follows its recordings; ElevenLabs recommends 0.
            Leave it out to use the strength saved on the voice in your
            ElevenLabs account. Any value, 0 included, overrides that. Other
            voices and models ignore it.
          example: 0
        pronunciation_dictionary_locators:
          type: array
          nullable: true
          maxItems: 3
          description: >-
            Pronunciation dictionaries from your own ElevenLabs account, applied
            in order. Only used when your own ElevenLabs key is connected; Bolna
            checks each one exists in that account when you save. For most
            cases, use `pronunciation_rules` on the synthesizer instead.
          items:
            type: object
            required:
              - pronunciation_dictionary_id
              - version_id
            properties:
              pronunciation_dictionary_id:
                type: string
                example: 5xM3yVvZQKV0EfqQpLrJ
              version_id:
                type: string
                example: Tdiw9eBX1Z4oE1fqKD9u
      required:
        - voice
        - voice_id
        - model
    CartesiaConfig:
      title: Cartesia
      description: '[Cartesia](/cartesia) text-to-speech.'
      properties:
        voice:
          type: string
          example: Brooke - Big Sister
        voice_id:
          type: string
          example: e07c00bc-4134-4eae-9ea4-1a55fb45746b
        model:
          type: string
          enum:
            - sonic-3.6
            - sonic-3.5
            - sonic-3
          example: sonic-3.5
        language:
          type: string
          example: en
        speed:
          type: number
          format: float
          default: 1
        pronunciation_dict_id:
          type: string
          nullable: true
          description: >-
            A pronunciation dictionary from your own Cartesia account. Only used
            when your own Cartesia key is connected, on `sonic-3` and newer;
            Bolna checks it exists in that account when you save. For most
            cases, use `pronunciation_rules` on the synthesizer instead.
          example: pdict_4zFfRk2Ux8oWnJb7Qc1aLs
      required:
        - voice
        - voice_id
        - model
        - language
    SarvamTtsConfig:
      title: Sarvam
      description: >-
        [Sarvam](/sarvam-voice) text-to-speech, with the widest coverage of
        Indian languages.
      properties:
        voice:
          type: string
          example: Priya
        voice_id:
          type: string
          example: priya
        model:
          type: string
          example: bulbul:v3
        language:
          type: string
          example: hi
        speed:
          type: number
          format: float
          default: 1
          description: >-
            Speaking rate, mapped to Sarvam's pace control. Shown as **Speed
            rate** in the dashboard. Sarvam's pitch, loudness and temperature
            parameters are not exposed.
      required:
        - voice
        - voice_id
        - model
        - language
    SmallestTtsConfig:
      title: Smallest
      description: '[Smallest](/smallest-voice) text-to-speech.'
      properties:
        voice:
          type: string
          example: Aditi
        voice_id:
          type: string
          example: aditi
        model:
          type: string
          enum:
            - lightning_v3.1
            - lightning_v3.1_pro
          example: lightning_v3.1
        language:
          type: string
          example: en
      required:
        - voice
        - voice_id
        - model
        - language
    DeepgramConfig:
      title: Deepgram
      description: '[Deepgram Aura](/deepgram-voice) text-to-speech.'
      properties:
        voice:
          type: string
          example: Andromeda
        voice_id:
          type: string
          example: andromeda-en
        model:
          type: string
          enum:
            - aura-2
          example: aura-2
      required:
        - voice
        - voice_id
        - model
    PollyConfig:
      title: AWS Polly
      description: '[Amazon Polly](/aws-polly) text-to-speech.'
      properties:
        voice:
          type: string
          example: Matthew
        engine:
          type: string
          description: Polly engine. Polly takes this rather than a `model` key.
          enum:
            - generative
            - neural
            - standard
          example: generative
        language:
          type: string
          description: Polly locale for the voice
          example: en-US
      required:
        - voice
        - engine
        - language
    AzureTtsConfig:
      title: Azure
      description: >-
        [Azure](/azure-voice) neural text-to-speech. The provider value is
        `azuretts`, not `azure`.
      properties:
        voice:
          type: string
          description: Azure neural voice name
          example: en-GB-SoniaNeural
        model:
          type: string
          enum:
            - neural
          default: neural
        language:
          type: string
          example: en-GB
        speed:
          type: number
          format: float
          default: 1
      required:
        - voice
        - model
        - language
    RimeConfig:
      title: Rime
      description: '[Rime](/rime) text-to-speech.'
      properties:
        voice:
          type: string
          example: Abbie
        voice_id:
          type: string
          example: abbie
        model:
          type: string
          enum:
            - mistv2
            - arcana
          example: mistv2
        language:
          type: string
          example: en
      required:
        - voice
        - voice_id
        - model
        - language
    OpenAIConfig:
      title: OpenAI
      description: >-
        OpenAI text-to-speech, using OpenAI's own voice names such as `alloy`,
        `echo` or `nova`. A voice outside that set is rejected with `400
        Provided voice: <voice> is not available for the provider: openai`.
        [List voices](/api-reference/voice/get_all) returns nothing for this
        provider, so its catalogue cannot be browsed through the API. It takes
        no `language` or `voice_id`.
      properties:
        voice:
          type: string
          example: alloy
        model:
          type: string
          example: tts-1
      required:
        - voice
        - model
    GeminiTtsConfig:
      title: Gemini
      description: >-
        Google Gemini text-to-speech. Accepted as a `provider` value, but no
        Gemini TTS model currently resolves. Creation fails with `400 Model
        '<model>' is not available for provider 'gemini'`, and [List TTS
        providers](/api-reference/voice/get_providers) does not return Gemini
        for any language.
      properties:
        voice:
          type: string
        voice_id:
          type: string
          description: Gemini voice name
        model:
          type: string
        language:
          type: string
        style:
          type: string
          nullable: true
          default: null
          description: Feeds Gemini's structured speech metadata
      required:
        - voice
        - voice_id
        - model
        - language
    MayaConfig:
      title: Maya
      description: >-
        [Maya](/maya) Indic-first streaming text-to-speech. One model covers
        every supported language.
      properties:
        voice:
          type: string
          description: >-
            `Ananya` (female) or `Arjun` (male), the only two voices.
            Case-sensitive.
          example: Ananya
        voice_id:
          type: string
          example: Ananya
        model:
          type: string
          enum:
            - Maya 2 Native
          default: Maya 2 Native
        language:
          type: string
          default: en
          description: >-
            One of `hi`, `bn`, `gu`, `kn`, `ml`, `mr`, `or`, `pa`, `ta`, `te`,
            `en` or `auto`. `en` is Indian English; `auto` detects per
            utterance. Region-qualified codes such as `en-IN` reduce to the
            primary subtag.
      required:
        - voice
        - voice_id
        - model
    KalpaConfig:
      title: Kalpa
      description: >-
        [Kalpa](/kalpa) conversational text-to-speech. Every field has a
        default.
      properties:
        voice:
          type: string
          default: Arjun
          example: June
        voice_id:
          type: string
          nullable: true
          default: null
          example: 8636013a-4e31-4cd4-b706-653d854a714b
        model:
          type: string
          enum:
            - kalpa-tts-1
            - kalpa-tts-multilingual-beta-v0.1
            - kalpa-tts-beta-v0.1
          default: kalpa-tts-1
        temperature:
          type: number
          format: float
          nullable: true
          default: null
        acoustic_temperature:
          type: number
          format: float
          nullable: true
          default: null
        max_new_tokens:
          type: integer
          nullable: true
          default: null
        audio_quality:
          type: string
          nullable: true
          default: null
        chunk_length_schedule:
          type: array
          nullable: true
          default: null
          items:
            type: integer
    SonioxTtsConfig:
      title: Soniox
      description: >-
        [Soniox](/soniox-voice) real-time text-to-speech. Built-in voices are
        addressed by name, so `voice` and `voice_id` carry the same value; a
        cloned voice's id goes in `voice_id`.
      properties:
        voice:
          type: string
          description: Built-in voice name
          example: Adrian
        voice_id:
          type: string
          description: The same name for a built-in voice, or a cloned voice's id
          example: Adrian
        model:
          type: string
          enum:
            - tts-rt-v2
          default: tts-rt-v2
        language:
          type: string
          description: >-
            Plain ISO code such as `en` or `hi`. Region-qualified codes such as
            `en-IN` reduce to the primary subtag.
          example: en
        speed:
          type: number
          format: float
          nullable: true
          default: null
          minimum: 0.7
          maximum: 1.3
          description: >-
            Rejected at agent setup outside `0.7`–`1.3`. Omit to use Soniox's
            default.
        reduce_silence:
          type: boolean
          nullable: true
          default: null
          description: Shortens the pauses Soniox inserts between sentences
      required:
        - voice
        - voice_id
        - model
        - language
    NavanaConfig:
      title: Navana
      description: >-
        [Navana](/navana) Indian-language streaming text-to-speech. Every voice
        speaks all ten languages.
      properties:
        voice:
          type: string
          description: Voice display name, e.g. `Default Female` or `Ayesha`.
          example: Default Female
        voice_id:
          type: string
          description: >-
            Navana voice id: `default_female` or a stock voice id such as
            `ayesha`.
          example: default_female
        model:
          type: string
          enum:
            - navana-tts
            - navana-tts-fast
          default: navana-tts
        language:
          type: string
          description: >-
            One of `hi`, `bn`, `gu`, `kn`, `ml`, `mr`, `od`, `ta`, `te` or `en`.
            Region-qualified codes such as `hi-IN` reduce to the primary subtag,
            and `od` is sent to Navana as `or`.
          example: hi
      required:
        - voice
        - voice_id
        - model
        - language
    PronunciationRule:
      type: object
      description: One word and how the voice should say it.
      required:
        - word
        - say_as
      properties:
        word:
          type: string
          minLength: 1
          maxLength: 50
          description: >-
            The word or phrase as it appears in what the agent says. Matching
            ignores capitalization, and phrases such as `Blue Sky` are replaced
            as a whole.
          example: HDFC
        say_as:
          type: string
          minLength: 1
          maxLength: 100
          description: >-
            How the voice should say it. Write it in the script the voice
            speaks.
          example: H D F C bank
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.