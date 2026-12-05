> This page is for Model APIs.

> For clean Markdown of any page, append `.md` to the page URL.
> For a complete documentation index, see https://docs.sarvam.ai/llms.txt. For a section index, append `/llms.txt` to any section URL (for example https://docs.sarvam.ai/voice-agents/llms.txt).
> For AI client integration (Claude Code, Cursor, etc.), connect to the MCP server at https://docs.sarvam.ai/_mcp/server.

# REST API

> Convert text of up to 2,500 characters into speech with one POST request. Returns base64-encoded audio in JSON. Bulbul v4 Flash and v3, 11 languages, 8 audio codecs.

`POST /text-to-speech` converts text into speech and returns the complete audio, base64-encoded inside a JSON response. Use it for text that is known up front and when you need the whole file before you play or store it. To start playback before synthesis finishes, use the [HTTP Streaming API](/api/api-guides-tutorials/text-to-speech/streaming-api/http-stream) or the [WebSocket API](/api/api-guides-tutorials/text-to-speech/streaming-api/web-socket). See [Which API to use](/api/api-guides-tutorials/text-to-speech/which-api-to-use) to compare all three.

|                    |                                                            |
| ------------------ | ---------------------------------------------------------- |
| **Endpoint**       | `POST https://api.sarvam.ai/text-to-speech`                |
| **Auth header**    | `api-subscription-key: <your key>`                         |
| **Max text**       | 2,500 characters per request                               |
| **Default output** | WAV, 22,050 Hz                                             |
| **Response**       | JSON with `request_id` and `audios` (base64-encoded audio) |

## Models

| Model                                             | Voices              | Default `speaker` |
| ------------------------------------------------- | ------------------- | ----------------- |
| `bulbul:v4-flash`                                 | 200+ persona voices | `shubh_enhi_ads`  |
| `bulbul:v3` (API default when `model` is omitted) | 37 speakers         | `shubh`           |

Both models share the same request format, limits and parameters. A `speaker` must belong to the `model` you request. See [Voices](/api/api-guides-tutorials/text-to-speech/voices) for the full list and [Bulbul](/api/api-guides-tutorials/models/bulbul) for model details.

## Quickstart

Set your API key as the `SARVAM_API_KEY` environment variable, then run one of these. Each saves the speech as a WAV file.

#### Python

```python
import os
from sarvamai import SarvamAI
from sarvamai.play import save

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

response = client.text_to_speech.convert(
    text="नमस्ते! Sarvam AI में आपका स्वागत है।",
    language_code="hi-IN",
    model="bulbul:v4-flash",
    speaker="simran_en_customer",
)

save(response, "output.wav")
```

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";
import { writeFileSync } from "fs";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const response = await client.textToSpeech.convert({
  text: "नमस्ते! Sarvam AI में आपका स्वागत है।",
  language_code: "hi-IN",
  model: "bulbul:v4-flash",
  speaker: "simran_en_customer",
});

writeFileSync("output.wav", Buffer.from(response.audios[0], "base64"));
```

#### cURL

```bash
curl -s -X POST https://api.sarvam.ai/text-to-speech \
  -H "api-subscription-key: $SARVAM_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "नमस्ते! Sarvam AI में आपका स्वागत है।",
    "language_code": "hi-IN",
    "model": "bulbul:v4-flash",
    "speaker": "simran_en_customer"
  }' | jq -r '.audios[0]' | base64 --decode > output.wav
```

> **Note**
>
> Always pass `speaker` explicitly. The Python SDK's default speaker is not valid for current models, and the API default depends on `model`.

## Request parameters

| Parameter              | Type    | Required | Default            | Description                                                                                                                 |
| ---------------------- | ------- | -------- | ------------------ | --------------------------------------------------------------------------------------------------------------------------- |
| `text`                 | string  | Yes      | none               | Text to convert. 1 to 2,500 characters. Code-mixed text is supported.                                                       |
| `language_code`        | string  | Yes      | none               | BCP-47 code: `hi-IN`, `bn-IN`, `ta-IN`, `te-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `pa-IN`, `od-IN`, `en-IN`              |
| `model`                | string  | No       | `bulbul:v3`        | `bulbul:v4-flash` or `bulbul:v3`                                                                                            |
| `speaker`              | string  | No       | Depends on `model` | Voice to use. Must be valid for the chosen `model`.                                                                         |
| `pace`                 | number  | No       | `1.0`              | Speech speed, `0.5`–`2.0`                                                                                                   |
| `pitch`                | number  | No       | `0.0`              | Pitch shift, `-0.5`–`0.5`                                                                                                   |
| `loudness`             | number  | No       | `1.0`              | Volume multiplier, `0.1`–`2.5`                                                                                              |
| `temperature`          | number  | No       | `0.6`              | Expressiveness, `0.01`–`1.0`                                                                                                |
| `speech_sample_rate`   | integer | No       | `22050`            | Output sample rate in Hz: `8000`, `16000`, `22050`, `24000`, `32000`, `44100`, `48000`                                      |
| `output_audio_codec`   | string  | No       | `wav`              | `wav`, `mp3`, `aac`, `flac`, `linear16`, `mulaw`, `alaw`, `opus`                                                            |
| `enable_preprocessing` | boolean | No       | `false`            | Normalize English words and numbers before synthesis                                                                        |
| `dict_id`              | string  | No       | none               | ID of a [pronunciation dictionary](/api/api-guides-tutorials/text-to-speech/pronunciation-dictionary) (format `p_xxxxxxxx`) |

> **Note**
>
> `opus` fails with a 400 at the default 22,050 Hz. Set `speech_sample_rate` to `8000`, `16000`, `24000` or `48000` when you use it. Unknown request fields are ignored without an error.

For how `pace`, `pitch` and `loudness` sound in practice, see the [pace](/api/api-guides-tutorials/text-to-speech/how-to/adjust-the-speed), [pitch](/api/api-guides-tutorials/text-to-speech/how-to/adjust-the-tone) and [loudness](/api/api-guides-tutorials/text-to-speech/how-to/adjust-the-loudness) guides.

## Response

```json
{
  "request_id": "20241115_12345678-1234-5678-1234-567812345678",
  "audios": ["UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAAB9AAACABAAZGF0YQAAAAA..."]
}
```

| Field        | Type             | Description                                                                          |
| ------------ | ---------------- | ------------------------------------------------------------------------------------ |
| `request_id` | string           | Unique ID for the request. Include it when you contact support.                      |
| `audios`     | array of strings | Base64-encoded audio in the codec you requested. Decode `audios[0]` to get the file. |

The audio is base64 text, not binary. Decode it before you save or play it, and use a file extension that matches `output_audio_codec` (for example `.mp3` for `mp3`).

#### Python

```python
import base64

with open("output.wav", "wb") as f:
    f.write(base64.b64decode(response.audios[0]))
```

#### JavaScript

```javascript
import { writeFileSync } from "fs";

writeFileSync("output.wav", Buffer.from(response.audios[0], "base64"));
```

In a browser, build a playable URL from the base64 string:

```javascript
const audio = new Audio("data:audio/wav;base64," + response.audios[0]);
audio.play();
```

## Customize the output

This example speaks Tamil text slightly faster, as 24 kHz MP3.

#### Python

```python
import base64
import os
from sarvamai import SarvamAI

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

response = client.text_to_speech.convert(
    text="வணக்கம்! சர்வம் ஏஐக்கு வரவேற்கிறோம்.",
    language_code="ta-IN",
    model="bulbul:v4-flash",
    speaker="simran_en_customer",
    pace=1.1,
    speech_sample_rate=24000,
    output_audio_codec="mp3",
)

with open("output.mp3", "wb") as f:
    f.write(base64.b64decode(response.audios[0]))
```

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";
import { writeFileSync } from "fs";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const response = await client.textToSpeech.convert({
  text: "வணக்கம்! சர்வம் ஏஐக்கு வரவேற்கிறோம்.",
  language_code: "ta-IN",
  model: "bulbul:v4-flash",
  speaker: "simran_en_customer",
  pace: 1.1,
  speech_sample_rate: 24000,
  output_audio_codec: "mp3",
});

writeFileSync("output.mp3", Buffer.from(response.audios[0], "base64"));
```

#### cURL

```bash
curl -s -X POST https://api.sarvam.ai/text-to-speech \
  -H "api-subscription-key: $SARVAM_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "வணக்கம்! சர்வம் ஏஐக்கு வரவேற்கிறோம்.",
    "language_code": "ta-IN",
    "model": "bulbul:v4-flash",
    "speaker": "simran_en_customer",
    "pace": 1.1,
    "speech_sample_rate": 24000,
    "output_audio_codec": "mp3"
  }' | jq -r '.audios[0]' | base64 --decode > output.mp3
```

## Errors

Errors return a JSON `error` object with `message`, `code` and `request_id`. The full code table, retry guidance and SDK exception reference are on [Errors & Troubleshooting](/api/getting-started/errors-troubleshooting).

| Status | Cause                                                    | Fix                                                                                                 |
| ------ | -------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `400`  | `text` is longer than 2,500 characters                   | Split the text and send several requests                                                            |
| `400`  | `speaker` does not belong to `model`                     | The error message lists the valid speakers for that model                                           |
| `400`  | Invalid `language_code`                                  | The error message lists the valid codes                                                             |
| `400`  | Unsupported `speech_sample_rate`, or `opus` at 22,050 Hz | Use a rate from the parameter table                                                                 |
| `429`  | Rate limit exceeded                                      | Wait and retry with backoff. See [Credits & Rate Limits](/api/getting-started/pricing#rate-limits). |

#### Handle errors in Python

```python
import os
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

try:
    response = client.text_to_speech.convert(
        text="Welcome to Sarvam AI!",
        language_code="en-IN",
        model="bulbul:v4-flash",
        speaker="simran_en_customer",
    )
except ApiError as e:
    print(f"Error {e.status_code}: {e.body}")
```

> **Note**
>
> See the [API Reference](/api-reference/text-to-speech/convert) for the full endpoint spec.

> **Note**
>
> Need help? Contact us on [Discord](https://discord.com/invite/5rAsykttcs).