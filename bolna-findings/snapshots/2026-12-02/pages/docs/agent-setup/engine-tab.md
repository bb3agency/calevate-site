> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Configure voice AI latency and interruptions

> Fine-tune your Bolna Voice AI agent's performance. Configure transcription accuracy, interruption thresholds, response latency, and user detection.

## What is the Engine tab?

The Engine Tab controls the core performance settings of your voice AI agent. Fine-tune transcription accuracy, interruption behavior, response timing, and user presence detection for optimal conversation quality.

![Engine Tab in Agent Studio showing a Response Latency card with Response Rate Custom, Endpointing 150 ms and Linear delay 250 ms, a Transcription & Interruptions card with the interruption word count set to 2, a User Online Detection card with English and Hindi message tabs, and Final Call Message and Call Management cards](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/engine-tab-overview.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=9777bd7f1486bf4ef88d498796191af2)

Engine Tab with the Response Latency, Transcription & Interruptions, User Online Detection, Final Call Message and Call Management cards

***

## Configuration options

### Transcription & interruptions

Control how speech is captured and processed during conversations.

![Transcription & Interruptions card with the Number of words to wait for before interrupting slider set to 2, beside the Response Latency card](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/engine-transcription.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=c18a04518d4909e2c9d30ec9905b2321)

Transcription & Interruptions card

> [card] Interruption threshold
>
> **Number of words to wait for before interrupting** — how many words the user must say before the agent treats it as an interruption and stops speaking.

> [!NOTE]
>
> **Stopwords like "Stop", "Wait", "Hold On"** will always pause the agent immediately, regardless of the interruption threshold.

***

### Response latency

Configure how quickly your agent responds to user input.

![Response Latency card with Response Rate set to Custom, Endpointing at 150 ms and Linear delay at 250 ms, next to the Transcription & Interruptions card](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/engine-latency.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=0952c6d43ac66fbd4f0dfc0085001c9e)

Response Latency card with the Custom response rate sliders

| Setting | Description | Impact |
| - | - | - |
| **Response Rate** | Choose a preset or **Custom** | Presets tune latency automatically; Custom exposes the sliders below |
| **Endpointing (ms)** | Wait time before generating response | Lower = faster but may cut off user |
| **Linear Delay (ms)** | Accounts for mid-sentence pauses | Prevents premature responses |

> [!NOTE]
>
> The **Endpointing** slider only appears for transcribers that use it: Deepgram (except Flux models), ElevenLabs, Gladia, OpenAI and Gemini. Other transcribers, including [Deepgram Flux](https://www.bolna.ai/docs/deepgram-flux.md), detect the end of a turn on their own, so the slider is hidden and a note under Response Latency explains why. **Linear Delay** still applies to every transcriber.

> [!WARNING]
>
> **Lower latency isn't always better!** Setting values too low may cause the agent to interrupt users mid-sentence. Start with defaults and adjust based on testing.

> [!TIP]
>
> For **natural conversations**, use Endpointing around 200-300ms and Linear Delay around 400-500ms.

***

### User online detection

Detect when users go silent and automatically re-engage them.

![User Online Detection card with the toggle enabled, English and Hindi tabs above a message box reading Hello, are you still there?, and an Invoke message after slider set to 8 seconds](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/engine-user-detection.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=18f303984b73444e2767a838ebb4c22b)

User Online Detection card with the re-engagement message and timer

**1. Enable Detection**

Toggle **User Online Detection** to check if the user is still on the call.

**2. Set the Message**

Customize the prompt (e.g., "Hello, are you still there?") per language using the language tabs.

**3. Configure Timing**

Set **Invoke message after (seconds)** to control when the check triggers.

> [!TIP]
>
> Set the timer between **8-15 seconds** to give users enough time to respond without seeming impatient.

***

### Final call message & call management

Configure the last message your agent says before disconnecting, and how and when calls should end.

![Final Call Message card with English and Hindi tabs, a closing message reading The call will now disconnect. Goodbye! and an Allow interruption toggle, beside a Call Management card with Hangup on User Silence enabled at 13 seconds and Total Call Timeout at 820 seconds](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/call-management.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=0de211a98408d96e51428545cf3efaa0)

Final Call Message and Call Management cards

**Final Call Message** — select a language, write a warm closing (e.g., "Thank you for your time. Goodbye!"), and repeat for each language your agent speaks.

**Allow interruption** lets the caller speak over the agent's goodbye. When the agent decides the conversation is over and starts to say goodbye, a caller who cuts in with a last question ("wait, one more thing") stops the goodbye, the hangup is canceled, and the conversation carries on. The agent can still end the call later. Off by default, so the goodbye plays through and the call ends.

![Final Call Message card with the Allow interruption toggle switched on below the closing message, beside the Call Management card](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/allow-interruption.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=1ef3f617f5ebd2604a0f750041e33978)

Allow interruption switched on under Final Call Message

> [!NOTE]
>
> Allow interruption applies when the agent ends the call through [Hangup using a prompt](https://www.bolna.ai/docs/agent-setup/agent-tab.md#hangup-using-prompt). Hangup on user silence, total call timeout, call transfers and voicemail hangups are never interruptible. A caller can reopen the conversation at most twice per call; after that the goodbye plays through.

| Setting | Description | Recommended |
| - | - | - |
| **Hangup on User Silence** | Auto-hangup after X seconds of silence | 6-10 seconds |
| **Total Call Timeout** | Maximum call duration in seconds | 300s (5 min) for support, higher for sales |

> [!WARNING]
>
> **Set reasonable timeouts** to manage costs and prevent stuck calls. Very long calls can indicate issues or abandoned calls.

***

## Best practices

> [card] Start with defaults
>
> Use default settings initially and adjust based on real call feedback

> [card] Test extensively
>
> Make test calls to experience the timing and interruption handling

> [card] Consider use case
>
> Customer support may need longer pauses; sales may prefer faster responses

> [card] Monitor analytics
>
> Review call recordings to identify timing issues

***

## Next steps

> [card] [Calling tab](https://www.bolna.ai/docs/agent-setup/call-tab.md)
>
> Configure telephony and call features

> [card] [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
>
> Set up voice and transcription providers

> [card] [Intelligence tab](https://www.bolna.ai/docs/agent-setup/llm-tab.md)
>
> Configure language model settings

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> Review call logs and recordings


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.