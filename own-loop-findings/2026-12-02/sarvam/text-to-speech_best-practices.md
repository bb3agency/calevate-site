> This page is for Model APIs.

> For clean Markdown of any page, append `.md` to the page URL.
> For a complete documentation index, see https://docs.sarvam.ai/llms.txt. For a section index, append `/llms.txt` to any section URL (for example https://docs.sarvam.ai/voice-agents/llms.txt).
> For AI client integration (Claude Code, Cursor, etc.), connect to the MCP server at https://docs.sarvam.ai/_mcp/server.

# Best Practices (Bulbul:v4-flash)

> Pick the right endpoint, tune pace, pitch and loudness, format text for natural speech, choose a persona by use case, and migrate from Bulbul v3.

This guide covers **`model="bulbul:v4-flash"`** with persona `speaker` IDs in the form `voice_language_style`. For `bulbul:v3` (short speaker names such as `shubh` and `priya`), see [Bulbul v3 best practices](/api/api-guides-tutorials/text-to-speech/bulbul-v3-best-practices).

| I want to...                             | Go to                                                               |
| ---------------------------------------- | ------------------------------------------------------------------- |
| Make my first call                       | [Quick start](#quick-start)                                         |
| Choose REST, HTTP stream or WebSocket    | [Choosing the right endpoint](#choosing-the-right-endpoint)         |
| See every parameter and range            | [Parameter reference](#parameter-reference-v4-flash)                |
| Fix mispronunciations and awkward pauses | [Writing text for natural speech](#writing-text-for-natural-speech) |
| Pick a voice                             | [Recommended voices by use case](#recommended-voices-by-use-case)   |
| Move from `bulbul:v3`                    | [Migrating from Bulbul v3](#migrating-from-bulbul-v3)               |

> **Tip**
>
> Hear the personas before you ship: [Voices](/api/api-guides-tutorials/text-to-speech/voices) lists every v4 Flash persona with audio samples.

---

## What is Bulbul v4 Flash?

Flash is the interactive tier of the v4 family, built for voice agents, IVR and other cases where a listener is waiting. It is served over three transports (HTTP streaming, REST and WebSocket) with the same request contract.

| Capability    | Detail                                                                                                                                             |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| Languages     | 11 codes: `hi-IN`, `bn-IN`, `ta-IN`, `te-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `pa-IN`, `od-IN`, `en-IN`. `en-US` is not accepted; use `en-IN`. |
| Code-mixing   | Hinglish, Tanglish and similar mixes, with each language written in its own script.                                                                |
| Prosody       | `pace`, `pitch`, `loudness` and `temperature`.                                                                                                     |
| Preprocessing | `enable_preprocessing` normalises numbers, dates, currency and mixed-script text before synthesis (default `false`).                               |
| Pronunciation | [Pronunciation dictionaries](/api/api-guides-tutorials/text-to-speech/pronunciation-dictionary) via `dict_id`.                                     |
| Codecs        | `wav`, `mp3`, `aac`, `flac`, `linear16`, `mulaw`, `alaw`, `opus`.                                                                                  |
| Voices        | 224 persona IDs live today (see [roster coverage](#roster-coverage-by-language)).                                                                  |

---

## Choosing the right endpoint

|                                | **HTTP streaming**                | **REST**                                       | **WebSocket**                                  |
| ------------------------------ | --------------------------------- | ---------------------------------------------- | ---------------------------------------------- |
| **Path**                       | `POST /text-to-speech/stream`     | `POST /text-to-speech`                         | `wss://api.sarvam.ai/text-to-speech/ws`        |
| **Returns**                    | Chunked audio bytes               | JSON: `{"request_id", "audios": [base64]}`     | `{"type":"audio"}` messages with base64 chunks |
| **Text limit**                 | 3,500 characters                  | 2,500 characters                               | 2,500 characters per message                   |
| **Sample rates**               | 8000, 16000, 22050, 24000         | 8000, 16000, 22050, 24000, 32000, 44100, 48000 | 8000, 16000, 22050, 24000                      |
| **Default codec**              | `mp3`                             | `wav`                                          | `mp3`                                          |
| **Playable before completion** | Yes                               | No                                             | Yes                                            |
| **Best for**                   | Voice agents, IVR, LLM read-aloud | Offline files, 32 / 44.1 / 48 kHz output       | Many utterances on one connection              |

The default sample rate on every endpoint is 22050.

> **Tip**
>
> If a person is waiting for the first word, use HTTP streaming or WebSocket. REST returns only after the full clip is generated. Reuse HTTP connections (keep-alive or a pooled client) so each call does not pay DNS, TCP and TLS again.

See also [Which API to Use](/api/api-guides-tutorials/text-to-speech/which-api-to-use).

---

## Quick start

Set your key once:

```bash
export SARVAM_API_KEY="your-key"
```

#### HTTP streaming

#### Python

```python
import os
from sarvamai import SarvamAI

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

with open("output.wav", "wb") as f:
    for chunk in client.text_to_speech.convert_stream(
        text="नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
        language_code="hi-IN",
        model="bulbul:v4-flash",
        speaker="aparna_hi_customer",
        speech_sample_rate=24000,
        output_audio_codec="wav",
        enable_preprocessing=True,
    ):
        f.write(chunk)
```

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";
import { writeFileSync } from "fs";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const response = await client.textToSpeech.convertStream({
  text: "नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
  language_code: "hi-IN",
  model: "bulbul:v4-flash",
  speaker: "aparna_hi_customer",
  speech_sample_rate: 24000,
  output_audio_codec: "wav",
  enable_preprocessing: true,
});

writeFileSync("output.wav", Buffer.from(await response.arrayBuffer()));
```

#### cURL

```bash
curl -X POST https://api.sarvam.ai/text-to-speech/stream \
  -H "api-subscription-key: $SARVAM_API_KEY" \
  -H "Content-Type: application/json" \
  --output output.wav \
  -d '{
    "text": "नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
    "language_code": "hi-IN",
    "model": "bulbul:v4-flash",
    "speaker": "aparna_hi_customer",
    "speech_sample_rate": 24000,
    "output_audio_codec": "wav",
    "enable_preprocessing": true
  }'
```

#### REST

The response is JSON. Decode the base64 in `audios[0]` before writing to disk. The SDK's `save` helper does this for you.

#### Python

```python
import os
from sarvamai import SarvamAI
from sarvamai.play import save

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

audio = client.text_to_speech.convert(
    text="नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
    language_code="hi-IN",
    model="bulbul:v4-flash",
    speaker="aparna_hi_customer",
    speech_sample_rate=48000,
    enable_preprocessing=True,
)

save(audio, "output.wav")
```

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";
import { writeFileSync } from "fs";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const response = await client.textToSpeech.convert({
  text: "नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
  language_code: "hi-IN",
  model: "bulbul:v4-flash",
  speaker: "aparna_hi_customer",
  speech_sample_rate: 48000,
  enable_preprocessing: true,
});

writeFileSync("output.wav", Buffer.from(response.audios[0], "base64"));
```

#### cURL

```bash
curl -s -X POST https://api.sarvam.ai/text-to-speech \
  -H "api-subscription-key: $SARVAM_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
    "language_code": "hi-IN",
    "model": "bulbul:v4-flash",
    "speaker": "aparna_hi_customer",
    "speech_sample_rate": 48000,
    "enable_preprocessing": true
  }' | python3 -c "import sys, json, base64; open('output.wav', 'wb').write(base64.b64decode(json.load(sys.stdin)['audios'][0]))"
```

#### WebSocket

Connect once, then send `config`, `text` and `flush` per utterance. Setting `send_completion_event=True` makes the server send a `final` event when the last chunk is out.

#### Python

```python
import asyncio
import base64
import os
from sarvamai import AsyncSarvamAI, AudioOutput, EventResponse

async def main():
    client = AsyncSarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

    async with client.text_to_speech_streaming.connect(
        model="bulbul:v4-flash", send_completion_event=True
    ) as ws:
        await ws.configure(
            target_language_code="hi-IN",
            speaker="aparna_hi_customer",
            speech_sample_rate=24000,
            output_audio_codec="wav",
        )
        await ws.convert("नमस्ते! मैं आपकी कैसे मदद कर सकती हूँ?")
        await ws.flush()

        with open("output.wav", "wb") as f:
            async for message in ws:
                if isinstance(message, AudioOutput):
                    f.write(base64.b64decode(message.data.audio))
                elif isinstance(message, EventResponse) and message.data.event_type == "final":
                    break

asyncio.run(main())
```

> **Note**
>
> In the Python SDK, `configure()` takes `target_language_code` and its default speaker is not valid on v4 Flash, so always pass `speaker`. The raw `config` message uses `language_code`.

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";
import fs from "fs";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const socket = await client.textToSpeechStreaming.connect({
  model: "bulbul:v4-flash",
  send_completion_event: "true",
});
await socket.waitForOpen();

const output = fs.createWriteStream("output.wav");
socket.on("message", (message) => {
  if (message.type === "audio") {
    output.write(Buffer.from(message.data.audio, "base64"));
  } else if (message.type === "event" && message.data.event_type === "final") {
    output.end();
    socket.close();
  }
});

socket.configureConnection({
  type: "config",
  data: {
    language_code: "hi-IN",
    speaker: "aparna_hi_customer",
    speech_sample_rate: 24000,
    output_audio_codec: "wav",
  },
});
socket.convert("नमस्ते! मैं आपकी कैसे मदद कर सकती हूँ?");
socket.flush();
```

Raw protocol: connect to `wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v4-flash` with the `api-subscription-key` header, then send these frames in order per utterance.

```json
{"type": "config", "data": {"speaker": "aparna_hi_customer", "language_code": "hi-IN", "speech_sample_rate": 24000, "output_audio_codec": "wav", "pace": 1.0}}
{"type": "text", "data": {"text": "नमस्ते! मैं आपकी कैसे मदद कर सकती हूँ?"}}
{"type": "flush"}
```

Audio arrives as `{"type":"audio"}` messages with base64 in `data.audio`. Keep the socket open across utterances and send `{"type":"ping"}` on idle connections. `model` is a URL query parameter, not a `config` field.

---

## Parameter reference (v4 Flash)

Out-of-range values return `400`, so validate in your client. Unknown request fields are silently ignored, so a misspelled parameter name has no effect.

| Field                  | Values                                                                                            | Notes                                                                                          |
| ---------------------- | ------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `text`                 | string                                                                                            | Required.                                                                                      |
| `language_code`        | `hi-IN`, `bn-IN`, `ta-IN`, `te-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `pa-IN`, `od-IN`, `en-IN` | Required on REST and HTTP streaming. Also drives number, date and entity reading rules.        |
| `model`                | `bulbul:v4-flash`                                                                                 | Omitting it routes to `bulbul:v3`.                                                             |
| `speaker`              | Persona ID, e.g. `ritu_hi_customer`                                                               | Unknown values return `400` with the valid list. Default if omitted: `shubh_enhi_ads`.         |
| `speech_sample_rate`   | 8000, 16000, 22050, 24000 (plus 32000, 44100, 48000 on REST)                                      | Default 22050.                                                                                 |
| `output_audio_codec`   | `wav`, `mp3`, `aac`, `flac`, `linear16`, `mulaw`, `alaw`, `opus`                                  | On REST, `opus` needs 8000, 16000, 24000 or 48000.                                             |
| `output_audio_bitrate` | 32k to 192k                                                                                       | Documented for MP3 on HTTP streaming.                                                          |
| `pace`                 | 0.5 to 2.0, default `1.0`                                                                         | Speaking rate.                                                                                 |
| `pitch`                | -0.5 to 0.5, default `0.0`                                                                        | Shifts pitch while preserving the voice's identity.                                            |
| `loudness`             | 0.1 to 2.5, default `1.0`                                                                         | Output gain. Prefer it over downstream amplification.                                          |
| `temperature`          | 0.01 to 1.0, default `0.6`                                                                        | Expressiveness.                                                                                |
| `enable_preprocessing` | boolean, default `false`                                                                          | Normalises numbers, dates and mixed script.                                                    |
| `dict_id`              | `p_` plus 8 hex characters                                                                        | [Pronunciation dictionary](/api/api-guides-tutorials/text-to-speech/pronunciation-dictionary). |

### Tuning guidance

Start at the defaults, change one setting at a time and listen.

| Setting             | Where it helps                                           |
| ------------------- | -------------------------------------------------------- |
| `pace` 0.8 to 0.9   | EdTech, wellness, accessibility, instructional content   |
| `pace` 1.0          | Conversational agents (start here)                       |
| `pace` 1.1 to 1.2   | Notifications, news, professional IVR                    |
| `pitch` ±0.1 to 0.2 | Small brand-tone tweaks; audition larger shifts          |
| `loudness` 1.0      | Keep the default unless matching a fixed telephony level |

#### Python

```python
import os
from sarvamai import SarvamAI

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

audio = client.text_to_speech.convert(
    text="आपका payment कल तक पूरा हो जाएगा।",
    language_code="hi-IN",
    model="bulbul:v4-flash",
    speaker="shubh_en_recovery",
    pace=1.1,       # slightly brisk for a payment reminder
    pitch=0.0,      # keep the voice's identity
    loudness=1.0,   # match the platform, not the app
)
```

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const response = await client.textToSpeech.convert({
  text: "आपका payment कल तक पूरा हो जाएगा।",
  language_code: "hi-IN",
  model: "bulbul:v4-flash",
  speaker: "shubh_en_recovery",
  pace: 1.1, // slightly brisk for a payment reminder
  pitch: 0.0, // keep the voice's identity
  loudness: 1.0, // match the platform, not the app
});
```

---

## Writing text for natural speech

Input formatting affects quality more than parameter tweaks.

### Write each language in its own script

Romanised Indic input degrades quality. Write Indic words in native script and English words in Latin script, as a bilingual reader would.

| Language | Use                            | Avoid                           |
| -------- | ------------------------------ | ------------------------------- |
| Hindi    | आपका order confirm हो गया है   | Aapka order confirm ho gaya hai |
| Tamil    | உங்கள் order deliver ஆகிவிடும் | Unga order deliver aayidum      |

For copy that is genuinely mixed English and Hindi, use the `_enhi_` personas (`simran_enhi_customer`, `ishita_enhi_customer`, `shubh_enhi_banking`). Set `language_code` to the language whose number and entity conventions you want in speech.

### Punctuation controls pauses

| Punctuation | Effect                                         |
| ----------- | ---------------------------------------------- |
| `,`         | Short pause                                    |
| `.` or `।`  | Sentence end (use `।` after Indic script)      |
| `!`         | Emphasis and pause                             |
| `…`         | Hesitation; use sparingly, it can sound choppy |
| Line break  | Pause between paragraphs                       |

Keep sentences short. Very long sentences sound unnatural, and v4 Flash does not support SSML.

### Numbers, dates and currency

Set `enable_preprocessing=True` and write numbers, dates and currency the way they appear in print. Standard digit grouping such as `10,000` or `5,00,000` is fine.

```python
audio = client.text_to_speech.convert(
    text="आपका bill ₹5,00,000 है, due date 15/03/2026 है।",
    language_code="hi-IN",
    model="bulbul:v4-flash",
    speaker="shubh_enhi_banking",
    enable_preprocessing=True,
)
```

### Names, brands and acronyms

Use a [pronunciation dictionary](/api/api-guides-tutorials/text-to-speech/pronunciation-dictionary) instead of respelling words in your text.

### Chunk on sentence boundaries

Split long or LLM-generated text at sentence boundaries. A split mid-sentence breaks intonation and is audible as a seam. Buffer LLM tokens until you have a full sentence, then synthesise it. Stay under the per-request limit for your endpoint (see [Choosing the right endpoint](#choosing-the-right-endpoint)).

```python
import re

def sentences(text):
    # Split after ., !, ? or the Indic danda, keeping the punctuation.
    return [s.strip() for s in re.split(r"(?<=[.!?।])\s+", text) if s.strip()]

with open("output.wav", "wb") as f:
    for sentence in sentences(llm_output):
        for chunk in client.text_to_speech.convert_stream(
            text=sentence,
            language_code="hi-IN",
            model="bulbul:v4-flash",
            speaker="aparna_hi_customer",
            output_audio_codec="wav",
        ):
            f.write(chunk)
```

> **Note**
>
> Writing the raw base64 string from a REST response to a file produces corrupted audio. Decode first, or use the SDK's `save` helper.

---

## Speaker ID format

Every v4 Flash ID follows `voice_language_style`.

| ID                     | Meaning                                             |
| ---------------------- | --------------------------------------------------- |
| `ritu_hi_customer`     | Ritu, Hindi, customer care                          |
| `shubh_en_recovery`    | Shubh, English, recovery                            |
| `simran_enhi_customer` | Simran, English and Hindi code-mixed, customer care |

The same voice can appear under several styles (`ritu_hi_customer` and `ritu_hi_reels`) with different energy. Switching style is often better than switching voice. Personas are not equally strong in all languages, so audition cross-language use before production.

---

## Recommended voices by use case

Expert picks for English (`en-IN`) and Hindi (`hi-IN`). Rank 1 is the default; ranks 2–3 are A/B candidates. Browse the full roster on [Voices](/api/api-guides-tutorials/text-to-speech/voices). The style segment (`customer`, `recovery`, `sales`) is a useful guide when your use case is not listed.

### English (`en-IN`)

| Use case                           | Female                                                                       | Male                                                                |
| ---------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| Sales / lead conversion            | 1. `simran_en_sales` · 2. `aparna_hi_customer`                               | 1. `sunny_en_social` · 2. `rohan_en_recovery` · 3. `shubh_hi_ecomm` |
| Collections / payment reminder     | 1. `aparna_hi_kyc` · 2. `sanchita_en_recovery` · 3. `zarina_en_conversation` | 1. `shubh_en_recovery` · 2. `shubh_hi_ecomm`                        |
| Customer care & empathetic support | 1. `aparna_en_companion` · 2. `sanchita_en_companion`                        | 1. `shubh_hi_customer`                                              |
| Appointments / receptionist        | 1. `aparna_hi_customer` · 2. `sanchita_en_insurance`                         | None                                                                |
| EdTech / tutor                     | 1. `aparna_en_edtech`                                                        | None                                                                |

### Hindi (`hi-IN`)

| Use case                           | Female                                           | Male                                                    |
| ---------------------------------- | ------------------------------------------------ | ------------------------------------------------------- |
| Sales / lead conversion            | 1. `aparna_hi_customer`                          | 1. `shubh_hi_customer`                                  |
| Collections / payment reminder     | 1. `simran_hi_recovery`                          | 1. `shubh_hi_ecomm` · 2. `shubh_hi_customer`            |
| Customer care & empathetic support | 1. `aparna_hi_customer` · 2. `aarti_hi_customer` | None                                                    |
| Appointments / receptionist        | 1. `aparna_hi_customer`                          | 1. `shubh_hi_ecomm` · 2. `ratan_hi_customer_expressive` |

### Roster coverage by language

| Language                        | Voices | Speaker IDs | Notes                                                                                       |
| ------------------------------- | ------ | ----------- | ------------------------------------------------------------------------------------------- |
| Hindi `hi`                      | 48     | 116         | Deepest coverage                                                                            |
| English `en`                    | 29     | 62          | Indian accent plus a few other accents                                                      |
| English + Hindi `enhi`          | 6      | 13          | Code-mixed copy                                                                             |
| Marathi `mr`                    | 8      | 9           |                                                                                             |
| Kannada, Punjabi, Tamil, Telugu | 3 each | 4 each      | Narrow; audition carefully                                                                  |
| Bengali, Gujarati               | 3 / 2  | 3 each      |                                                                                             |
| Malayalam, Odia                 | None   | None        | `ml-IN` and `od-IN` are accepted codes, but v4 Flash has no dedicated `ml` or `od` personas |

---

---

## Output formats and sample rates

Pick the codec by destination, then the lowest sample rate your pipeline plays.

| Codec           | Best for                                                                  |
| --------------- | ------------------------------------------------------------------------- |
| `wav`           | Agents, post-processing, archival (uncompressed)                          |
| `mp3`           | Web, mobile, distribution                                                 |
| `aac`           | iOS, adaptive streaming                                                   |
| `flac`          | Lossless archival, smaller than WAV                                       |
| `linear16`      | Raw PCM buffers in real-time agents                                       |
| `mulaw`, `alaw` | PSTN and telephony gateways                                               |
| `opus`          | Compressed real-time audio (on REST: 8000, 16000, 24000 or 48000 Hz only) |

| Rate               | Endpoints | Use case                            |
| ------------------ | --------- | ----------------------------------- |
| 8 kHz              | All       | Telephony, IVR, PSTN legs           |
| 16 kHz             | All       | Voice agents                        |
| 22.05 kHz          | All       | General playback (default)          |
| 24 kHz             | All       | Highest rate on streaming endpoints |
| 32 / 44.1 / 48 kHz | REST only | Broadcast, podcast, offline         |

> **Tip**
>
> Starting points: agents use `wav` at 16 kHz, telephony uses `wav` (or `mulaw`) at 8 kHz. Do not request 48 kHz if a gateway downsamples to 8 kHz; you only add transfer time.

---

## Handling errors

| Status | Meaning                                             | Action                                            |
| ------ | --------------------------------------------------- | ------------------------------------------------- |
| 200    | Success                                             | None                                              |
| 400    | Bad speaker, language, parameter range or `dict_id` | Fix the request; the message lists valid speakers |
| 403    | Missing or invalid API key                          | Check the `api-subscription-key` header           |
| 429    | Throttled                                           | Retry with exponential backoff and jitter         |

On WebSocket, an error usually arrives as `{"type":"error"}` followed by a close. Reconnect before retrying. Log the `request_id` from responses when you contact support.

```python
import os
import time
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

for attempt in range(4):
    try:
        audio = client.text_to_speech.convert(
            text="Hello from Sarvam AI!",
            language_code="en-IN",
            model="bulbul:v4-flash",
            speaker="simran_en_customer",
        )
        break
    except ApiError as e:
        if e.status_code == 429 and attempt < 3:
            time.sleep(2 ** attempt)  # exponential backoff
            continue
        raise
```

---

## Key considerations

* Text limits are per request (REST 2,500 characters, HTTP streaming 3,500) or per message (WebSocket 2,500). Chunk at sentence boundaries.
* v4 Flash does not support SSML. Use `pace`, `pitch`, `loudness`, punctuation and chunking for rhythm.
* Always pass `speaker` explicitly so a default change never alters your voice.
* WebSocket connections close after prolonged inactivity. Send `ping` before that window.

---

## Migrating from Bulbul v3

v4 Flash uses the same endpoints, authentication and request shape as `bulbul:v3`. Migrating usually means changing `model` and `speaker`.

### What changes

|                 | `bulbul:v3`                                 | `bulbul:v4-flash`                                              | Action                                                            |
| --------------- | ------------------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------- |
| `model`         | `bulbul:v3` (also the default when omitted) | `bulbul:v4-flash`                                              | Set explicitly.                                                   |
| `speaker`       | Short names: `shubh`, `priya`, `ritu`       | Persona IDs: `ritu_hi_customer`                                | Required change. Each model rejects the other's names with `400`. |
| Default speaker | `shubh`                                     | `shubh_enhi_ads`                                               | Always pass `speaker`.                                            |
| Languages       | 11 codes                                    | 11 codes; dedicated personas for 9 (none for `ml-IN`, `od-IN`) | Audition Malayalam and Odia before moving them.                   |
| WebSocket       | `?model=bulbul:v3`                          | `?model=bulbul:v4-flash`                                       | `model` is a URL query parameter.                                 |

### What stays the same

* Endpoints, `api-subscription-key` header, base64 `audios` response and the `config`, `text`, `flush` WebSocket sequence.
* `pace`, `pitch`, `loudness`, `temperature`, `enable_preprocessing` and `dict_id`, with the same ranges.
* Sample rates, codecs and text limits.

### Before and after

#### Python

```python
# Before: Bulbul v3
audio = client.text_to_speech.convert(
    text="नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
    model="bulbul:v3",
    language_code="hi-IN",
    speaker="ritu",
)

# After: Bulbul v4 Flash
audio = client.text_to_speech.convert(
    text="नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
    model="bulbul:v4-flash",
    language_code="hi-IN",
    speaker="ritu_hi_customer",
)
```

#### WebSocket

```text
# Before
wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v3
{"type": "config", "data": {"speaker": "ritu", "language_code": "hi-IN"}}

# After
wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v4-flash
{"type": "config", "data": {"speaker": "ritu_hi_customer", "language_code": "hi-IN"}}
```

### Mapping v3 speakers to v4 personas

Each v3 voice has one or more v4 Flash personas. The table gives the closest starting persona, matching the voice's v4 display name in [Speakers & voice](/conversations/build/voice-language#voice-name-changes-from-v3-to-v4). Voices with several personas (Shubh, Ritu, Simran, Ishita, Ratan) often have a better-fitting style for your use case. Browse them on [Voices](/api/api-guides-tutorials/text-to-speech/voices#bulbul-v4-flash-voices).

| v3 `speaker`                                                                      | Start with                                  | Other personas                                                   |
| --------------------------------------------------------------------------------- | ------------------------------------------- | ---------------------------------------------------------------- |
| `shubh`                                                                           | `shubh_enhi_ads`                            | `shubh_hi_customer`, `shubh_hi_ecomm`, `shubh_en_recovery`, …    |
| `ritu`                                                                            | `ritu_hi_customer`                          | `ritu_hi_sales`, `ritu_hi_banking`, `ritu_hi_customer_warm`, …   |
| `simran`                                                                          | `simran_enhi_customer`                      | `simran_en_customer`, `simran_en_sales`, `simran_hi_recovery`, … |
| `ishita`                                                                          | `ishita_enhi_customer`                      | `ishita_hi_banking`, `ishita_hi_edtech`, …                       |
| `priya`                                                                           | `priya_hi_recovery`                         | None                                                             |
| `rohan`                                                                           | `rohan_en_recovery`                         | None                                                             |
| `dev`                                                                             | `dev_en_recovery`                           | `dev_en_conversational`                                          |
| `sunny`                                                                           | `sunny_enhi_customer`                       | `sunny_en_social`, `sunny_hi_ads`, `sunny_hi_reels`              |
| `ratan`                                                                           | `ratan_hi_latenight`                        | `ratan_hi_customer_expressive`, `ratan_hi_documentary`, …        |
| `anand`                                                                           | `anand_hi_news`                             | `anand_hi_documentary`, `anand_pa_customer`, …                   |
| `roopa`                                                                           | `roopa_hi_narration`                        | `roopa_hi_companion`, `roopa_hi_recovery`, …                     |
| `varun`                                                                           | `varun_en_suspense`                         | `varun_en_ads`                                                   |
| `pooja`                                                                           | `pooja_gu_conversational`                   | `pooja_gu_customer`, `pooja_te_conversation`                     |
| `neha`                                                                            | `neha_en_customer`                          | `neha_en_latenight`, `neha_mr_narration`                         |
| `tarun`                                                                           | `tarun_hi_conversational`                   | `tarun_hi_sales`, `tarun_te_narration`                           |
| `aditya`                                                                          | `aditya_hi_conversational`                  | `aditya_hi_sales`                                                |
| `shreya`                                                                          | `shreya_hi_conversational`                  | `shreya_hi_news`                                                 |
| `mani`                                                                            | `mani_hi_conversational`                    | `mani_hi_devotional`                                             |
| `kavitha`                                                                         | `kavitha_te_narration`                      | `kavitha_te_conversation`                                        |
| `rahul`, `kavya`, `amit`, `manan`, `sumit`, `kabir`, `aayan`, `ashutosh`, `mohit` | `<name>_hi_conversational`                  | None                                                             |
| `shruti`                                                                          | `shruti_hi_edtech`                          | None                                                             |
| `suhani` / `rehan`                                                                | `suhani_hi_social` / `rehan_hi_social`      | None                                                             |
| `advait`                                                                          | `advait_hi_character`                       | None                                                             |
| `tanya`                                                                           | `tanya_hi_narration`                        | None                                                             |
| `gokul` / `vijay`                                                                 | `gokul_ta_narration` / `vijay_ta_narration` | None                                                             |
| `soham`                                                                           | `soham_mr_narration`                        | None                                                             |

> **Note**
>
> The same name doesn't guarantee an identical sound. v4 personas are re-recorded per style, so audition the new persona with your own production copy before you switch.

### Rollout checklist

1. Find every call site. Search for `bulbul:v3` and for calls that omit `model` (they default to v3).
2. Swap `model` and `speaker` using the table above.
3. Audition Malayalam (`ml-IN`) and Odia (`od-IN`) on v4 Flash before moving them, since there are no dedicated personas.
4. Write Indic words in native script and English in Latin script (see [Writing text for natural speech](#writing-text-for-natural-speech)).
5. A/B on real traffic: route a slice to v4 Flash and compare listener feedback and pronunciation of names and numbers.
6. Keep v3 as a fallback. Both models share a request shape, so rolling back means changing `model` and `speaker` again.

Need `bulbul:v3` short-name speakers? See [Bulbul v3 best practices](/api/api-guides-tutorials/text-to-speech/bulbul-v3-best-practices).