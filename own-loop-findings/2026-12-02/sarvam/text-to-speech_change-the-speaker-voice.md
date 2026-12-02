> This page is for Model APIs.

> For clean Markdown of any page, append `.md` to the page URL.
> For a complete documentation index, see https://docs.sarvam.ai/llms.txt. For a section index, append `/llms.txt` to any section URL (for example https://docs.sarvam.ai/voice-agents/llms.txt).
> For AI client integration (Claude Code, Cursor, etc.), connect to the MCP server at https://docs.sarvam.ai/_mcp/server.

# Change the speaker voice

> Choose a voice with the speaker parameter. Bulbul v4 Flash has 200+ persona voices and Bulbul v3 has 37 named speakers, with the same request format on both.

The `speaker` parameter selects the voice for the generated speech. Speaker names are lowercase and case-sensitive (`shubh`, not `Shubh`).

| Parameter | Type   | Default                                                       | Models                         | APIs                         |
| --------- | ------ | ------------------------------------------------------------- | ------------------------------ | ---------------------------- |
| `speaker` | string | `shubh_enhi_ads` on `bulbul:v4-flash`, `shubh` on `bulbul:v3` | `bulbul:v4-flash`, `bulbul:v3` | REST, HTTP stream, WebSocket |

> **Tip**
>
> Hear the voices before you choose: the [Voices](/api/api-guides-tutorials/text-to-speech/voices) page has audio samples for every speaker, and you can try your own text in the [playground](https://indus.sarvam.ai/api-playground/text-to-speech?ref=docs).

## Choose a speaker

Each model has its own set of speaker IDs. A speaker from one model is rejected on the other.

|           | `bulbul:v4-flash`                                                                                                                                                                            | `bulbul:v3`                                  |
| --------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------- |
| Voices    | 200+ personas                                                                                                                                                                                | 37 named speakers                            |
| ID format | `<name>_<language>_<style>`, for example `simran_en_customer`. `enhi` marks English and Hindi code-mixed personas.                                                                           | A single lowercase name, for example `shubh` |
| Full list | [v4 Flash voices](/api/api-guides-tutorials/text-to-speech/voices#bulbul-v4-flash-voices), or [featured voices](/api/api-guides-tutorials/text-to-speech/voices#featured-voices) by use case | See below                                    |

The language tag in a v4 persona ID is not a restriction. Any supported [`language_code`](/api/api-guides-tutorials/text-to-speech/how-to/set-the-language) works with any persona.

**Bulbul v3 speakers**

| Gender | Speakers                                                                                                                                                                   |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Male   | shubh (default), aditya, rahul, rohan, amit, dev, ratan, varun, manan, sumit, kabir, aayan, ashutosh, advait, anand, tarun, sunny, mani, gokul, vijay, mohit, rehan, soham |
| Female | ritu, priya, neha, pooja, simran, kavya, ishita, shreya, roopa, tanya, shruti, suhani, kavitha, rupali                                                                     |

## Example

This example uses a `bulbul:v4-flash` persona. For `bulbul:v3`, set `model` to `"bulbul:v3"` and `speaker` to a v3 name such as `"priya"`.

#### Python

```python
import os
from sarvamai import SarvamAI
from sarvamai.play import save

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

response = client.text_to_speech.convert(
    text="Welcome to Sarvam AI!",
    language_code="en-IN",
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
  text: "Welcome to Sarvam AI!",
  language_code: "en-IN",
  model: "bulbul:v4-flash",
  speaker: "simran_en_customer",
});

writeFileSync("output.wav", Buffer.from(response.audios[0], "base64"));
```

#### cURL

```bash
curl -X POST https://api.sarvam.ai/text-to-speech \
  -H "api-subscription-key: $SARVAM_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "Welcome to Sarvam AI!",
    "language_code": "en-IN",
    "model": "bulbul:v4-flash",
    "speaker": "simran_en_customer"
  }' | jq -r '.audios[0]' | base64 --decode > output.wav
```

On WebSocket, set `speaker` in the `configure` message. See the [WebSocket API](/api/api-guides-tutorials/text-to-speech/streaming-api/web-socket).

## Common errors

| Request                                  | Error                                                                                                                       |
| ---------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| Wrong case, such as `Shubh`              | HTTP `400`: `Speaker 'Shubh' is not recognized. Available speakers for bulbul:v4-flash are: ...`                            |
| `shubh` (a v3 name) on `bulbul:v4-flash` | HTTP `400`: `Speaker 'shubh' is not compatible with model bulbul:v4-flash. Available speakers for bulbul:v4-flash are: ...` |

The message lists every valid speaker for the model in the request. On WebSocket, a bad speaker returns a JSON error message with `code` `422`.

## Recommended speakers (Bulbul v3)

Speakers are rated by **Critical Error Rate (CER)**, the percentage of words with critical pronunciation errors. Lower is more reliable. These ratings apply to `bulbul:v3` speakers.

| Tier                  | CER range  | Recommendation                      |
| --------------------- | ---------- | ----------------------------------- |
| **Tier 1: Excellent** | ≤ 0.20%    | First choice for production         |
| **Tier 2: Good**      | 0.21–0.40% | Safe for production use             |
| **Tier 3: Moderate**  | 0.41–0.60% | Acceptable; test per language first |

| Speaker  | Gender | CER   | Quality Tier          |
| -------- | ------ | ----- | --------------------- |
| mani     | Male   | 0.00% | Tier 1: Excellent     |
| priya    | Female | 0.13% | Tier 1: Excellent     |
| ishita   | Female | 0.13% | Tier 1: Excellent     |
| varun    | Male   | 0.06% | Tier 1: Special use ★ |
| roopa    | Female | 0.26% | Tier 2: Good          |
| shubh    | Male   | 0.30% | Tier 2: Good          |
| pooja    | Female | 0.30% | Tier 2: Good          |
| sunny    | Male   | 0.33% | Tier 2: Good          |
| ratan    | Male   | 0.33% | Tier 2: Good          |
| rehan    | Male   | 0.33% | Tier 2: Good          |
| ashutosh | Male   | 0.40% | Tier 2: Good          |
| amit     | Male   | 0.40% | Tier 2: Good          |
| rahul    | Male   | 0.40% | Tier 2: Good          |
| aditya   | Male   | 0.46% | Tier 3: Moderate      |
| simran   | Female | 0.46% | Tier 3: Moderate      |
| suhani   | Female | 0.46% | Tier 3: Moderate      |
| shreya   | Female | 0.46% | Tier 3: Moderate      |
| anand    | Male   | 0.46% | Tier 3: Moderate      |
| rupali   | Female | 0.50% | Tier 3: Moderate      |
| neha     | Female | 0.53% | Tier 3: Moderate      |
| ritu     | Female | 0.53% | Tier 3: Moderate      |
| manan    | Male   | 0.53% | Tier 3: Moderate      |
| dev      | Male   | 0.60% | Tier 3: Moderate      |

> **Warning**
>
> `varun` has a very low CER (0.06%) but a deep, dramatic villain or suspense character. Do not use it as a neutral default. Reserve it for thriller, drama or suspense content.

## Recommended speakers by language

Speakers do not perform equally in every language. Prefer these picks for each language:

| Language  | Code    | Recommended Male | Recommended Female |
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

**Top picks:** `priya` and `ishita` (best female, across Hindi, Telugu, Kannada, Tamil, Marathi, Gujarati and English) · `mani` (best male overall, Punjabi) · `shubh` (best male for hi, te, kn, od, ml) · `ratan` (best male for en, te, kn, ta, mr, gu).