> This page is for Model APIs.

> For clean Markdown of any page, append `.md` to the page URL.
> For a complete documentation index, see https://docs.sarvam.ai/llms.txt. For a section index, append `/llms.txt` to any section URL (for example https://docs.sarvam.ai/voice-agents/llms.txt).
> For AI client integration (Claude Code, Cursor, etc.), connect to the MCP server at https://docs.sarvam.ai/_mcp/server.

# WebSocket Streaming API

> Stream text in and receive audio chunks over one WebSocket connection. Built for voice agents that send many utterances. Bulbul v4 Flash and v3, 8 audio codecs.

The WebSocket API keeps one connection open for many text-to-speech conversions. You send a config message, then text, and the server returns audio chunks as they are generated. It suits voice agents that stream text from an LLM and play audio back immediately.

|                    |                                                                                                                                                                             |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **URL**            | `wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v4-flash`                                                                                                               |
| **Auth**           | `Api-Subscription-Key: <your key>` header, or `Authorization: Bearer <key>`. In a browser, use the subprotocol `api-subscription-key.<key>`. A query parameter is rejected. |
| **Max text**       | 2,500 characters per text message                                                                                                                                           |
| **Default output** | MP3, 128k bitrate, 22,050 Hz                                                                                                                                                |
| **Audio messages** | JSON with base64-encoded audio                                                                                                                                              |

If you do not need a persistent connection, the [HTTP Streaming API](/api/api-guides-tutorials/text-to-speech/streaming-api/http-stream) is simpler. See [Which API to use](/api/api-guides-tutorials/text-to-speech/which-api-to-use) to compare.

> **Info**
>
> For the full message schema, see the [Text-to-Speech API Reference](https://docs.sarvam.ai/api-reference/text-to-speech/convert).

## Quickstart

Set your API key as the `SARVAM_API_KEY` environment variable. These examples synthesize one sentence into `output.mp3` and stop when the server sends the final completion event.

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
        # The SDK names this target_language_code. It is sent as language_code.
        await ws.configure(
            target_language_code="hi-IN",
            speaker="simran_en_customer",
            output_audio_codec="mp3",
        )

        await ws.convert("भारत की संस्कृति विश्व की सबसे प्राचीन संस्कृतियों में से एक है।")
        await ws.flush()

        with open("output.mp3", "wb") as f:
            async for message in ws:
                if isinstance(message, AudioOutput):
                    f.write(base64.b64decode(message.data.audio))
                elif isinstance(message, EventResponse) and message.data.event_type == "final":
                    break


asyncio.run(main())
```

#### JavaScript

```javascript
import { SarvamAIClient } from "sarvamai";
import { createWriteStream } from "fs";

const client = new SarvamAIClient({
  apiSubscriptionKey: process.env.SARVAM_API_KEY,
});

const socket = await client.textToSpeechStreaming.connect({
  model: "bulbul:v4-flash",
  send_completion_event: "true",
});

const out = createWriteStream("output.mp3");

socket.on("message", (message) => {
  if (message.type === "audio") {
    out.write(Buffer.from(message.data.audio, "base64"));
  } else if (message.type === "event" && message.data.event_type === "final") {
    out.end();
    socket.close();
  }
});

socket.on("error", (error) => console.error("WebSocket error:", error));

await socket.waitForOpen();

socket.configureConnection({
  type: "config",
  data: {
    language_code: "hi-IN",
    speaker: "simran_en_customer",
    output_audio_codec: "mp3",
  },
});

socket.convert("भारत की संस्कृति विश्व की सबसे प्राचीन संस्कृतियों में से एक है।");
socket.flush();
```

> **Note**
>
> Always pass `speaker` in the config. The Python SDK's default speaker (`anushka`) is rejected by both current models. The completion event is off unless you set `send_completion_event`. Without it, the server sends audio only and keeps the socket open, so your code must decide when to stop.

## Message flow

1. Open the connection with the `model` and, optionally, `send_completion_event` query parameters. The model is set only in the URL: a `model` field inside the `config` message is ignored.
2. Send a `config` message first. It must include `language_code` and `speaker`.
3. Send one or more `text` messages. Audio chunks start arriving as the buffered text is synthesized.
4. Send `flush` to synthesize any text still in the buffer.
5. Read `audio` messages until the `event` message with `event_type` `final` (if enabled).
6. Reuse the connection for the next utterance, or close it.

### Messages you send

#### config

Sets voice and output options. Send it first. You can send a new `config` later in the session. Text still in the buffer is flushed with the old settings before the new ones apply.

```json
{
  "type": "config",
  "data": {
    "language_code": "hi-IN",
    "speaker": "simran_en_customer",
    "pace": 1.1,
    "output_audio_codec": "mp3",
    "min_buffer_size": 50,
    "max_chunk_length": 150
  }
}
```

| Field                  | Required | Default | Description                                                                                                      |
| ---------------------- | -------- | ------- | ---------------------------------------------------------------------------------------------------------------- |
| `language_code`        | Yes      | none    | BCP-47 code: `hi-IN`, `bn-IN`, `ta-IN`, `te-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `pa-IN`, `od-IN`, `en-IN`   |
| `speaker`              | Yes      | none    | Voice that is valid for the connection's `model`. See [Voices](/api/api-guides-tutorials/text-to-speech/voices). |
| `pace`                 | No       | `1.0`   | Speech speed, `0.5`–`2.0`                                                                                        |
| `pitch`                | No       | `0.0`   | Pitch shift, `-0.5`–`0.5`                                                                                        |
| `loudness`             | No       | `1.0`   | Volume multiplier, `0.1`–`2.5`                                                                                   |
| `temperature`          | No       | `0.6`   | Expressiveness, `0.01`–`1.0`                                                                                     |
| `speech_sample_rate`   | No       | `22050` | `8000`, `16000`, `22050` or `24000` Hz. Higher rates are REST only.                                              |
| `output_audio_codec`   | No       | `mp3`   | `mp3`, `wav`, `aac`, `flac`, `linear16`, `mulaw`, `alaw`, `opus`                                                 |
| `output_audio_bitrate` | No       | `128k`  | `32k`, `64k`, `96k`, `128k`, `192k`                                                                              |
| `enable_preprocessing` | No       | `false` | Normalize English words and numbers before synthesis                                                             |
| `dict_id`              | No       | none    | [Pronunciation dictionary](/api/api-guides-tutorials/text-to-speech/pronunciation-dictionary) ID                 |
| `min_buffer_size`      | No       | `50`    | Characters to buffer before synthesis starts, `30`–`200`                                                         |
| `max_chunk_length`     | No       | `150`   | Maximum length of each sentence chunk, `50`–`500`                                                                |

`opus` fails at the default 22,050 Hz. Set `speech_sample_rate` to `8000`, `16000` or `24000` when you use it.

#### text

Sends text to synthesize. Each message can hold 1 to 2,500 characters. Send as many as you like on the same connection.

```json
{
  "type": "text",
  "data": { "text": "This is an example sentence that will be converted to speech." }
}
```

Text is buffered until it reaches `min_buffer_size` characters, then synthesized. Send `flush` to force the remainder through.

#### flush

Synthesizes whatever is in the buffer now, regardless of `min_buffer_size`. Send it at the end of each utterance.

```json
{ "type": "flush" }
```

#### ping

Keeps the connection alive during pauses. The server closes a connection after 60 seconds without any message, and it does not reply to a ping.

```json
{ "type": "ping" }
```

### Messages you receive

| `type`  | When                                                           | Shape                                                                                                 |
| ------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `audio` | For each chunk of audio                                        | `{"type": "audio", "data": {"request_id": "...", "content_type": "audio/mpeg", "audio": "<base64>"}}` |
| `event` | When synthesis finishes, if `send_completion_event` is enabled | `{"type": "event", "data": {"event_type": "final"}}`                                                  |
| `error` | When a message is rejected                                     | `{"type": "error", "data": {"request_id": "...", "message": "...", "code": 422}}`                     |

Decode each `audio` value from base64 and append the bytes to your file or player. The bytes are in the codec you configured, and `content_type` tells you which one (`audio/mpeg` for `mp3`, `audio/wav` for `wav`, `audio/pcm` for `linear16`, and so on).

## Errors

Rejected messages come back in-band as JSON. The connection stays open unless the server closes it.

| Code  | Cause                                                                                                             |
| ----- | ----------------------------------------------------------------------------------------------------------------- |
| `422` | Invalid `pace`, text longer than 2,500 characters, or a `speaker` that does not belong to the model               |
| `400` | Unsupported `speech_sample_rate` (streaming allows `8000`, `16000`, `22050`, `24000` only)                        |
| `408` | The connection was idle for 60 seconds and the server closed it with a normal close. Send `ping` to keep it open. |
| `500` | The message was not valid JSON                                                                                    |

An invalid key or exceeded rate limit rejects the connection before it opens (HTTP `403` or `429` on the upgrade request). See [Errors & Troubleshooting](/api/getting-started/errors-troubleshooting) and [Credits & Rate Limits](/api/getting-started/pricing#rate-limits).

## Handle disconnects

| Close code | Meaning                          | What to do                                                                               |
| ---------- | -------------------------------- | ---------------------------------------------------------------------------------------- |
| `1000`     | Normal closure                   | You called `close()`. Nothing to do.                                                     |
| `1001`     | Going away                       | The server or client is shutting down. Reconnect.                                        |
| `1006`     | Abnormal closure, no close frame | Network drop. Reconnect with backoff.                                                    |
| `1011`     | Server error                     | Retry with backoff. If it persists, check [status](https://status.sarvam.ai/).           |
| `4xxx`     | Application-specific             | Read the close reason, for example auth or quota, and fix the cause before reconnecting. |

Reconnect with exponential backoff and a small random jitter, resend the `config` message, then resume sending text. Do not blindly retry on `4xxx` closes.

```text
attempt = 0
while not connected and attempt < MAX_ATTEMPTS:
    try: open WebSocket, send config, resume sending text; attempt = 0
    except (close 1006 / 1011 / network error):
        sleep(min(BASE * 2 ** attempt, MAX_DELAY) + jitter); attempt += 1
    on close 4xxx: stop and surface the error
```

## Voice agent barge-in

The TTS WebSocket has no server-side cancel message. The only client messages are `config`, `text`, `flush` and `ping`. Handle an interruption on the client:

1. Stop playback and clear your local audio buffer when your STT detects `speech_start`.
2. Close the TTS socket so the server stops generating. In-flight chunks are discarded on your side.
3. Open a fresh connection for the agent's next reply.

```python
# In your STT speech_start handler:
tts_player.stop()        # 1. stop and clear local playback immediately
await tts_ws.close()     # 2. close the TTS socket to stop generation
# 3. open a new client.text_to_speech_streaming.connect(...) for the next turn
```

Send replies as several shorter `text` messages so an interruption discards less generated audio. See the [STT WebSocket barge-in recipe](/api/api-guides-tutorials/speech-to-text/streaming-api) and the LiveKit and Pipecat voice-agent guides.