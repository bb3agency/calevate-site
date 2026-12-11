---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# Daily PSTN

> Complete guide to Daily's PSTN capabilities including dial-in, dial-out, and call transfers

## Things you'll need

* An active [Daily](https://www.daily.co) developer account with API key
* At least one phone number purchased through Daily (covered below)
* For local development: ngrok to expose your bot to the Internet

> [card] [Dial-in Example](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-dial-in)
>
> Complete dial-in implementation with the Pipecat development runner

> [card] [Dial-out Example](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-dial-out)
>
> Outbound calling with Daily PSTN integration

> [card] [Cold Transfer Example](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-cold-transfer)
>
> Cold transfer implementation for advanced call routing

## Phone Number Management

Before setting up dial-in or dial-out, you'll need to purchase phone numbers through Daily.

> [card] [Daily Phone Numbers Guide](https://docs.pipecat.ai/pipecat/telephony/daily-phone-numbers.md)
>
> Complete guide to searching, purchasing, and managing phone numbers with
> Daily's REST API

## Dial-in

Dial-in allows users to call your phone number and connect directly to your Pipecat bot.

### How It Works

Here's the sequence of events when someone calls your Daily phone number:

1. **Daily receives an incoming call** to your phone number
2. **Daily calls your webhook endpoint**
3. **The webhook creates a Daily room** with SIP configuration
4. **The webhook starts your bot** with the room details and caller information
5. **The caller is put on hold** with music
6. **The bot joins the Daily room** and signals readiness
7. **Daily forwards the call** to the Daily room
8. **The caller and bot are connected** for the conversation

### Local Development

The Pipecat development runner provides built-in webhook handling for Daily PSTN dial-in, eliminating the need for a separate webhook server.

#### 1. Run your bot with dial-in support

```bash theme={null}
uv run bot.py -t daily
```

This starts a FastAPI server on port 7860 with a `/daily-dialin-webhook` endpoint. The runner mounts the endpoint by default; `--no-dialin` turns it off.

#### 2. Expose your bot to the internet

```bash theme={null}
ngrok http 7860
```

Copy the ngrok URL (e.g., `https://abc123.ngrok.io`).

> [!TIP]
>
> Use `ngrok http 7860 --subdomain your-subdomain` for a reusable URL.

#### 3. Configure your Daily phone number

Set your phone number's `room_creation_api` webhook to:

```
https://your-ngrok-url.ngrok.io/daily-dialin-webhook
```

> [card] [Daily Dial-in Config API](https://docs.daily.co/reference/rest-api/domainDialinConfig)
>
> Instructions for configuring the webhook URL for your phone number

```shell Create pinless dial-in config theme={null}
curl --location 'https://api.daily.co/v1' \
--header 'Content-Type: application/json' \
--header 'Authorization: Bearer YOUR_DAILY_API_KEY' \
--data '{
    "properties": {
        "pinless_dialin": [
            {
                "phone_number": "DAILY_PROVISIONED_NUMBER_HERE",
                "room_creation_api": "https://your-ngrok-url.ngrok.io/daily-dialin-webhook"
            }
        ]
    }
}'
```

> [!WARNING]
>
> Ensure your `DAILY_API_KEY` has the phone number associated with it. This is
> required for the `pinlessCallUpdate` API call that connects the caller to the
> room.

### Configure your Pipecat bot for dial-in

The bot receives dial-in information through `RunnerArguments` containing:

* `room_url`: Daily room URL for the call
* `token`: Daily room token for authentication
* `body`: Contains `DailyDialinRequest` with call details

**Bot Entry Point**:

```python bot.py theme={null}
from pipecat.runner.types import DailyDialinRequest, RunnerArguments
from pipecat.transports.daily.transport import DailyTransport, DailyParams, DailyDialinSettings

async def bot(runner_args: RunnerArguments):
    # Parse dial-in request from runner
    request = DailyDialinRequest.model_validate(runner_args.body)

    # Configure dial-in settings with webhook data
    daily_dialin_settings = DailyDialinSettings(
        call_id=request.dialin_settings.call_id,
        call_domain=request.dialin_settings.call_domain
    )

    # Create transport with dial-in configuration
    transport = DailyTransport(
        runner_args.room_url,
        runner_args.token,
        "Voice Bot",
        DailyParams(
            api_key=request.daily_api_key,
            api_url=request.daily_api_url,
            dialin_settings=daily_dialin_settings,
            audio_in_enabled=True,
            audio_out_enabled=True,
        )
    )

    # Your bot setup and pipeline creation here...

if __name__ == "__main__":
    from pipecat.runner.run import main
    main()
```

> [card] [Complete Bot Implementation](https://github.com/pipecat-ai/pipecat-examples/blob/main/phone-chatbot/daily-pstn-dial-in/bot.py)
>
> See the full bot.py with argument handling, transport setup, and pipeline
> configuration

### Customize Your Bot with Caller Information

Use the caller's phone number to personalize the conversation:

```python theme={null}
async def bot(runner_args: RunnerArguments):
    # Parse dial-in request
    request = DailyDialinRequest.model_validate(runner_args.body)

    # Get caller's phone number
    caller_phone = request.dialin_settings.From

    # Look up customer information from your database
    customer = await get_customer_by_phone(caller_phone)

    # Customize the system prompt
    messages = [
        {
            "role": "developer",
            "content": f"You are a helpful assistant for {customer.name}. "
                      f"Their account status is {customer.status}. "
                      "Keep responses concise and conversational."
        }
    ]

    # Use the customized context in your bot...
```

### Run the Example

> [card] [Complete Setup Instructions](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-dial-in)
>
> See the full README with step-by-step setup, environment variables, and
> troubleshooting tips

## Dial-out

Dial-out allows your bot to initiate calls to phone numbers. Unlike dial-in, your bot starts the call rather than waiting for incoming calls.

> [!WARNING]
>
> Dial-out to a phone number requires approval on your Daily domain. Fill out the
> [dial-out request form](https://docs.google.com/forms/d/e/1FAIpQLSe3hTnIchbS1NgOsO8HGrzyBk5B1WuwWT_qqfNQde14_L-Y_Q/viewform) to request it.
>
> Dial-out to a SIP address does not require this approval. A SIP address is a URI that begins with the ‎`sip:` scheme (for example, ‎`sip:1234@sip.example.com`); you pass it to the `start_dialout` in the ‎`sip_uri` parameter. See
> [Daily SIP](https://docs.pipecat.ai/pipecat/telephony/daily-sip.md).

### How It Works

Here's the sequence of events for dial-out calls:

1. **Your application triggers a dial-out** (via API call or user action)
2. **Server creates a Daily room** with dial-out capabilities enabled
3. **Bot joins the Daily room** and sets up the pipeline
4. **Bot initiates the dial-out call** to the target phone number
5. **Daily connects the call** to the phone number
6. **The recipient answers** and is connected to your bot
7. **The bot handles the conversation** with the called party

### Set up your server for dial-out

The dial-out server is simpler than dial-in since you're initiating calls rather than receiving webhooks. Your server needs to:

1. **Create Daily rooms** with dial-out enabled
2. **Start bot processes** with the target phone number
3. **Handle API requests** to trigger outbound calls

> [card] [Complete Server Implementation](https://github.com/pipecat-ai/pipecat-examples/blob/main/phone-chatbot/daily-pstn-dial-out/server.py)
>
> See the full FastAPI server code with room creation and dial-out triggering

### Configure your Pipecat bot for dial-out

The dial-out bot receives the target phone number and creates a transport without dial-in settings:

**Bot Entry Point**: The `bot()` function receives `RunnerArguments` whose `body` holds the request body your server sent when it started the bot. In the example server, that's:

* `room_url`: Daily room URL for the call
* `token`: Daily room token for authentication
* `dialout_settings.phone_number`: Target phone number to call

**Transport Creation**: These values are used to configure the `DailyTransport`:

```python bot.py theme={null}
from pipecat.transports.daily.transport import DailyTransport, DailyParams

async def bot(args: RunnerArguments):
    body = args.body

    # Create transport for dial-out (no dial-in settings needed)
    transport = DailyTransport(
        body["room_url"],
        body["token"],
        "Voice Bot",
        DailyParams(
            api_url=os.getenv("DAILY_API_URL", "https://api.daily.co/v1"),
            api_key=os.getenv("DAILY_API_KEY"),
            audio_in_enabled=True,
            audio_out_enabled=True,
            video_out_enabled=False,
        )
    )

    # Dial out once the bot has joined the room
    @transport.event_handler("on_joined")
    async def on_joined(transport, data):
        phone_number = body["dialout_settings"]["phone_number"]
        await transport.start_dialout({"phoneNumber": phone_number})

    # Pass transport to your bot pipeline
    # Your bot setup and pipeline creation here...
```

> [card] [Complete Bot Implementation](https://github.com/pipecat-ai/pipecat-examples/blob/main/phone-chatbot/daily-pstn-dial-out/bot.py)
>
> See the full bot.py with dial-out configuration and pipeline setup

### Run the Example

To test dial-out functionality:

1. **Start your server**: Run your FastAPI server
2. **Trigger a call**: Make an API request to start a dial-out call
3. **Answer your phone**: The bot will call the specified number
4. **Talk to your bot**: Have a conversation with your AI agent

> [card] [Complete Setup Instructions](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-dial-out)
>
> See the full README with step-by-step setup, API usage, and configuration
> details

## Call Transfers

Daily supports two transfer patterns:

* **Cold transfer** — the bot hands the caller off to another number and leaves. The caller is connected directly to the destination; the bot is no longer involved.
* **Warm transfer** — the bot stays on the call, dials a specialist, briefs them while the caller is on hold, then bridges everyone together.

> [!NOTE]
>
> The bot leaving does not end the call by itself. A phone leg stays connected
> while at least one participant who is not on the phone (for example, a browser
> user) is in the room, or while two phone legs are connected to each other.
> When one phone leg is left alone in the room, Daily hangs it up (after
> `max_idle_timeout_sec`, if you set it). So the bot can dial a human, connect
> them to the caller, and then leave. To drop the bot and move the caller off
> Daily entirely, use a cold transfer via SIP REFER.

## Cold transfer

A cold transfer hands the caller off to another number and the bot exits.

### How cold transfer works

1. **Bot receives transfer request** (via function call or user input)
2. **Bot informs the caller** about the transfer
3. **Bot initiates SIP call transfer** to the destination number
4. **Daily connects the transfer** to the destination
5. **Bot leaves the call** (cold transfer)
6. **Caller and destination** continue the conversation

### Implementing a cold transfer

Call transfers are typically implemented as LLM function calls that your bot can invoke. The handler pushes the announcement and then a [`DailySIPTransferFrame`](https://docs.pipecat.ai/api-reference/server/services/transport/daily#frames), and the transport transfers the call once the announcement has played:

```python bot.py theme={null}
from pipecat.frames.frames import FunctionCallResultProperties, TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.daily.transport import DailySIPTransferFrame

async def dial_operator(params: FunctionCallParams):
    """Transfer the caller to a supervisor when they ask for a human."""
    operator_number = os.getenv("OPERATOR_NUMBER", "+1234567890")

    announcement = TTSSpeakFrame("I'm transferring you to a supervisor now. Please hold.")
    transfer = DailySIPTransferFrame(settings={"toEndPoint": operator_number})
    # The caller talking over the announcement must not cancel the transfer
    announcement.interruptible = False
    transfer.interruptible = False

    await params.llm.push_frame(announcement)
    await params.llm.push_frame(transfer)

    # The bot has nothing more to say
    await params.result_callback(
        {"status": "transferring"},
        properties=FunctionCallResultProperties(run_llm=False),
    )
```

### Handling Transfer Events

Your bot should handle transfer-related events to manage the call flow:

```python bot.py theme={null}
@transport.event_handler("on_dialout_answered")
async def on_dialout_answered(transport, data):
    logger.info(f"Transfer successful: {data}")
    # Cold transfer: bot leaves, caller and operator continue
    await worker.queue_frames([EndFrame()])
```

> [card] [Complete Transfer Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-cold-transfer)
>
> See the full call transfer example with LLM function calls, event handling,
> and error management

## Warm transfer

A warm transfer connects the caller to a human specialist after the bot briefs that specialist on the call. Unlike a cold transfer, **the bot stays in the room for the entire call and acts as the audio bridge** between the caller and the specialist.

### How warm transfer works

1. **Caller dials in** and talks to the bot.
2. **Caller asks for a specialist.** The bot calls an `initiate_warm_transfer` LLM function with the target and a short summary of the caller's issue.
3. **Bot puts the caller on hold** — it plays a hold message, enables hold music, and gates the caller's audio so they don't hear the briefing.
4. **Bot dials the specialist** with `start_dialout`.
5. **Specialist answers** (`on_dialout_answered`). The bot briefs the specialist while the caller remains on hold.
6. **Everyone is connected.** The bot takes the caller off hold and stays in the room, bridging the audio.
7. **Call ends** when the specialist hangs up after a successful connection, or when a participant leaves — the bot ends its own session with an `EndWorkerFrame`.

### Room configuration

The room only needs dial-out and SIP enabled. No `max_idle_timeout_sec` or other keep-alive setting is required, because the bot stays in the room:

```python server_utils.py theme={null}
from pipecat.transports.daily.utils import DailyRoomProperties, DailyRoomSipParams

room_properties = DailyRoomProperties(
    enable_dialout=True,
    sip=DailyRoomSipParams(display_name=call_data.from_phone),
)
```

### Key components

The example builds the flow from a few reusable pieces:

* **A coordinator processor** (`TransferCoordinator`) — a `FrameProcessor` that drives the transfer as a small state machine: start transfer → hold caller and dial specialist → connect on answer → end on hang-up. Keeping the state in one processor avoids scattering call-flow logic across event handlers.
* **Hold music** via `SoundfileMixer`, toggled with `MixerEnableFrame(True/False)` so the caller hears music while on hold and the specialist's ringing once dial-out connects.
* **Audio gating** with a mute strategy and a `CustomerHoldFrame`, so the caller's audio is held during the briefing and released once everyone is connected.

> [card] [Complete Warm Transfer Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-warm-transfer)
>
> See the full warm transfer example: the transfer coordinator, hold music,
> audio gating, the LLM transfer function, and dial-out event handling.

## Deployment

### Pipecat Cloud

For production deployment without managing your own infrastructure, use Pipecat Cloud. Pipecat Cloud handles all webhook infrastructure, room creation, and bot scaling automatically.

> [card] [Daily Dial-in on Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/daily-dial-in.md)
>
> Complete guide for deploying dial-in bots with automatic webhook handling

> [card] [Daily Dial-out on Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/daily-dial-out.md)
>
> Complete guide for deploying dial-out bots with caller ID management

### Self-Hosted Deployment

For self-hosted production deployment, ensure your servers are:

* Publicly accessible with HTTPS
* Able to handle concurrent requests
* Properly configured with your Daily API credentials

## Next Steps

* Explore the [complete examples](https://github.com/pipecat-ai/pipecat/tree/main/examples) for full implementations
* Learn about [Daily's SIP integration](https://docs.pipecat.ai/pipecat/telephony/twilio-daily-sip.md) for more advanced telephony scenarios
* Check out [Daily's REST API documentation](https://docs.daily.co/reference) for additional configuration options


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.