> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Auto-detect and switch languages in Bolna voice AI

> Learn how Bolna Voice AI detects the caller's language and switches system messages like hangup, user-online checks, and tool-call messages to match.

Bolna Voice AI automatically detects the language your callers speak and switches system messages to match. No manual intervention needed. The agent analyzes the conversation and delivers the right message in the right language.

> [card] User online check
>
> "Are you still there?" plays in the caller's detected language

> [card] Call hangup
>
> Farewell message delivered in the detected language

> [card] Tool call wait
>
> "Please wait" messages during API calls adapt to the language

***

## How detection works

**1. Conversation Begins**

The agent starts in the primary language configured in the [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md).

**2. The Agent Switches Language**

Bolna's language-switching engine decides, turn by turn, whether the caller has genuinely moved to a different configured language. See [How Language Switching Works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md) for exactly what triggers this.

**3. System Messages Follow**

These system messages simply follow whatever language the agent is currently speaking — when it switches mid-call, they switch with it too, near-instantly, falling back to English if a variant is missing.

> [!NOTE]
>
> There's no separate detection pass for system messages — they always match the agent's current active language.

***

## Supported message types

### User online check message

When the agent checks if a caller is still on the line after a period of silence, it sends a configurable message. Under **Engine → User Online Detection**, click a language chip to add a variant per language and Bolna picks the right one automatically.

![User Online Detection card in the Engine tab with Hindi and English language chips, a message field and the Invoke message after slider](https://mintcdn.com/bolna-54a2d4fe/8jDnjX_l2tK5UC80/images/auto_switch_language_check_user_online.png?fit=max\&auto=format\&n=8jDnjX_l2tK5UC80\&q=85\&s=ddd8ba4b03fbab7e9cdeff0f451e1601)

Multilingual user online check messages with Hindi and English language chips

```json theme={"system"}
{
  "check_user_online_message": {
    "en": "Hey, are you still there?",
    "hi": "क्या आप अभी भी वहाँ हैं?",
    "ta": "வணக்கம், நீங்கள் இன்னும் இணைப்பில் இருக்கிறீர்களா?",
    "bn": "নমস্কার, আপনি কি এখনও লাইনে আছেন?"
  }
}
```

***

### Call hangup message

When the agent ends a call, it delivers a closing message. Under **Engine → Final Call Message**, configure multilingual variants so callers hear a natural farewell in their language.

![Engine tab showing the Final Call Message card with a Hindi language chip and message input, next to Call Management](https://mintcdn.com/bolna-54a2d4fe/8jDnjX_l2tK5UC80/images/auto_switch_language_hangup_message.png?fit=max\&auto=format\&n=8jDnjX_l2tK5UC80\&q=85\&s=899ed0b6ea5b7a8ba92d8b4e8106c72b)

Final Call Message with a per-language chip in the Engine tab

```json theme={"system"}
{
  "call_hangup_message": {
    "en": "Thank you for calling. Goodbye!",
    "hi": "कॉल करने के लिए धन्यवाद। अलविदा!",
    "bn": "কলটি এখন কেটে যাবে। ধন্যবাদ এবং নমস্কার!"
  }
}
```

***

### Function tool call messages

When the agent executes a tool or API call, it plays a brief "please wait" message. This message can also be configured per language: in the **Tools** tab, under **Add a Custom Tool**, click **Write manually** and turn `pre_call_message` into an object keyed by language code.

![Your custom function configuration modal with a JSON editor where pre\_call\_message is an object holding en and hi variants, above Cancel and Submit buttons](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/auto_switch_language_function_tools.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=2650dfb71134fe0a61987799722c6733)

Multilingual pre-call messages for custom function tools in English and Hindi

```json theme={"system"}
{
  "pre_call_message": {
    "en": "Just give me a moment, I'll be back with you.",
    "hi": "कृपया थोड़ा समय दीजिए, मैं पता करके बताता हूँ।"
  }
}
```

***

## Fallback behavior

When selecting a message, Bolna follows a three-step fallback:

| Priority | What happens |
| - | - |
| **1. Detected language** | Uses the message in the caller's detected language |
| **2. English** | Falls back to the `en` variant if the detected language is not configured |
| **3. First available** | Uses the first language in the configuration if neither is found |

> [!TIP]
>
> Always configure an `en` (English) variant as a safe fallback for every message type.

***

## Supported languages

System messages follow the same language the agent itself is speaking, so they cover whatever your agent supports. Automatic mid-call detection — the part that decides *when* the agent's active language changes — is tuned for a specific set of languages; see [Supported Languages for Automatic Detection](https://www.bolna.ai/docs/customizations/language-switching-behavior.md#supported-languages-for-automatic-detection) for that exact list, and the [Multilingual Support](https://www.bolna.ai/docs/customizations/supported-languages) guide for the full set of languages Bolna can be configured with.

***

## Best practices

> [card] Consistent coverage
>
> Add message variants for every language your agent supports. Gaps lead to unexpected fallbacks.

> [card] Culturally appropriate
>
> Write messages that feel natural in each language. Avoid direct translations.

> [card] Native script
>
> Always use the language's native script. "धन्यवाद" not "Dhanyavaad".

> [card] Test with speakers
>
> Verify messages sound natural by testing with native speakers of each language.

***

## Next steps

> [card] [Multilingual support](https://www.bolna.ai/docs/customizations/multilingual-languages-support)
>
> Full guide to setting up multilingual agents

> [card] [How language switching works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)
>
> What triggers a switch, and what doesn't

> [card] [Non-English prompts](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md)
>
> Best practices for writing prompts in native scripts

> [card] [Custom function calls](https://www.bolna.ai/docs/tool-calling/custom-function-calls)
>
> Configure pre-call messages for API tools

> [card] [Engine tab](https://www.bolna.ai/docs/agent-setup/engine-tab.md)
>
> Configure user online detection and timeouts


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.