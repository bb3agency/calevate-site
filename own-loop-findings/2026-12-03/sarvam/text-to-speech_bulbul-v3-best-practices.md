> This page is for Model APIs.

> For clean Markdown of any page, append `.md` to the page URL.
> For a complete documentation index, see https://docs.sarvam.ai/llms.txt. For a section index, append `/llms.txt` to any section URL (for example https://docs.sarvam.ai/voice-agents/llms.txt).
> For AI client integration (Claude Code, Cursor, etc.), connect to the MCP server at https://docs.sarvam.ai/_mcp/server.

# Best Practices (Bulbul:v3)

> Choose a transport, tune pace, and pick a short-name speaker for Bulbul v3, the default TTS model.

This page covers **Bulbul v3** (`model="bulbul:v3"`, or omit `model` to get it by default). It has 37 short-name speakers such as `shubh` and `priya`. For persona-based voices, see the [Best Practice Guide for Bulbul v4 Flash](/api/api-guides-tutorials/text-to-speech/best-practices).

| I want to...                        | Go to                                                           |
| ----------------------------------- | --------------------------------------------------------------- |
| Pick REST, HTTP stream or WebSocket | [Choosing the right API mode](#choosing-the-right-api-mode)     |
| Tune pace                           | [Pace](#pace)                                                   |
| Pick a speaker for my language      | [Speaker selection by language](#speaker-selection-by-language) |
| Start from a preset                 | [Use-case presets (v3)](#use-case-presets-v3)                   |

> **Info**
>
> Moving to v4 Flash? See [Migrating from Bulbul v3](/api/api-guides-tutorials/text-to-speech/best-practices#migrating-from-bulbul-v3) for the parameter changes and a v3-to-v4 speaker mapping. To hear v3 speakers, see [Voices](/api/api-guides-tutorials/text-to-speech/voices#bulbul-v3-male-voices).

---

## Choosing the right API mode

v3 shares one request contract across all three transports.

|                  | **REST**                               | **HTTP streaming**            | **WebSocket**                           |
| ---------------- | -------------------------------------- | ----------------------------- | --------------------------------------- |
| **Endpoint**     | `POST /text-to-speech`                 | `POST /text-to-speech/stream` | `wss://api.sarvam.ai/text-to-speech/ws` |
| **Text limit**   | 2,500 characters                       | 3,500 characters              | 2,500 characters per message            |
| **Output**       | JSON with base64 `audios`              | Chunked audio bytes           | Incremental base64 chunks               |
| **Sample rates** | 8000 to 48000                          | 8000, 16000, 22050, 24000     | 8000, 16000, 22050, 24000               |
| **Best for**     | Short known text, batch, notifications | Voice agents, IVR             | Many utterances on one connection       |

> **Tip**
>
> For voice agent pipelines (LLM to TTS), prefer HTTP streaming or WebSocket. REST returns only after the full clip is generated, which adds silence before playback.

A minimal v3 call:

#### Python

```python
import os
from sarvamai import SarvamAI
from sarvamai.play import save

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

audio = client.text_to_speech.convert(
    text="नमस्ते! आपका order 2 दिन में deliver हो जाएगा।",
    language_code="hi-IN",
    model="bulbul:v3",
    speaker="priya",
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
  model: "bulbul:v3",
  speaker: "priya",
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
    "model": "bulbul:v3",
    "speaker": "priya"
  }' | python3 -c "import sys, json, base64; open('output.wav', 'wb').write(base64.b64decode(json.load(sys.stdin)['audios'][0]))"
```

---

## Pace

Start with the defaults, then tune for your use case.

| Parameter     | Range       | Default |
| ------------- | ----------- | ------- |
| `pace`        | 0.5 to 2.0  | 1.0     |
| `temperature` | 0.01 to 1.0 | 0.6     |
| `pitch`       | -0.5 to 0.5 | 0.0     |
| `loudness`    | 0.1 to 2.5  | 1.0     |

| Pace       | Effect  | Use case                    |
| ---------- | ------- | --------------------------- |
| 0.8 to 0.9 | Relaxed | EdTech, wellness, tutorials |
| **1.0**    | Natural | Conversational agents       |
| 1.1 to 1.2 | Brisk   | Notifications, IVR, news    |

> **Note**
>
> `pitch` and `loudness` are accepted on v3 and behave the same way as on `bulbul:v4-flash`.

---

## Speaker selection by language

Use short-name speakers (`shubh`, `priya`, and so on) with `bulbul:v3`. v4 persona IDs are rejected with `400`, and the error lists the valid v3 speakers.

| Language  | Code    | Recommended male | Recommended female |
| --------- | ------- | ---------------- | ------------------ |
| English   | `en-IN` | ratan            | ishita             |
| Hindi     | `hi-IN` | shubh, ashutosh  | priya, suhani      |
| Telugu    | `te-IN` | shubh, ratan     | neha, priya        |
| Kannada   | `kn-IN` | shubh, ratan     | neha, ishita       |
| Bengali   | `bn-IN` | rehan            | roopa, suhani      |
| Tamil     | `ta-IN` | ratan, rohan     | ishita, ritu       |
| Odia      | `od-IN` | shubh            | ritu, pooja        |
| Malayalam | `ml-IN` | shubh            | pooja              |
| Marathi   | `mr-IN` | ratan            | priya, ritu        |
| Punjabi   | `pa-IN` | mani             | roopa, suhani      |
| Gujarati  | `gu-IN` | ratan            | priya, ritu        |

> **Warning**
>
> `varun` is a dramatic character voice, not a neutral default. Reserve it for thriller or suspense content.

---

## Use-case presets (v3)

| Use case          | Language     | Speaker(s)       | Pace | Sample rate |
| ----------------- | ------------ | ---------------- | ---- | ----------- |
| Voice agent       | hi-IN        | priya / shubh    | 1.0  | 16 kHz      |
| IVR / telephony   | hi-IN, en-IN | ratan / ishita   | 1.1  | 8 kHz       |
| EdTech            | hi-IN, ta-IN | shubh / ishita   | 0.9  | 22.05 kHz   |
| BFSI notification | hi-IN, en-IN | ashutosh / ratan | 1.1  | 22.05 kHz   |

---

## Output formats

| Format          | Best for                 |
| --------------- | ------------------------ |
| `wav`           | Agents, archival         |
| `mp3`           | Web and mobile           |
| `linear16`      | Real-time agent buffers  |
| `mulaw`, `alaw` | PSTN and 8 kHz telephony |

`aac`, `flac` and `opus` are also available. Limits and the full codec list are on the [Bulbul model page](/api/api-guides-tutorials/models/bulbul). For input formatting, preprocessing and pronunciation dictionaries, the guidance in the [v4 Flash guide](/api/api-guides-tutorials/text-to-speech/best-practices#writing-text-for-natural-speech) applies to v3 as well.