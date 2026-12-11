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

# Daily PSTN Dial-out on Pipecat Cloud

> Place outbound calls to PSTN numbers and SIP addresses from Pipecat Cloud agents using Daily's transport and dial-out config.

To initiate outbound calls, you first need to configure your Daily rooms to allow dial-out by setting `enable_dialout` in `dailyRoomProperties`. Then, include the target phone number(s) in the request `body` of `{service}/start`.

In this example, we use the `dialout_settings` array to pass one or more phone numbers for the bot to dial. Each object in the array includes a `phoneNumber` or a `sipUri`, and can specify a `callerId` to control the outbound caller ID.

> [!NOTE]
>
> If no `callerId` is provided, a random phone number will be used to make the
> call. To specify the caller ID, use the [phone number's
> `id`](https://docs.pipecat.ai/pipecat/telephony/daily-phone-numbers#list-all-purchased-phone-numbers)
> as the `callerId`.

```bash theme={null}
curl --request POST \
--url https://api.pipecat.daily.co/v1/public/{service}/start \
--header "Authorization: Bearer $API_KEY" \
--header 'Content-Type: application/json' \
--data-raw '{
    "createDailyRoom": true,
    "dailyRoomProperties": {
        "enable_dialout": true,
        "exp": 1742353929
    },
    "body": {
        "dialout_settings": [
            {"phoneNumber": "+1TARGET", "callerId": "UUID_OF_PURCHASED_NUM"}
        ]
    }
}'
```

> [!NOTE]
>
> The API\_KEY here is Pipecat Cloud's [public API
> key](https://docs.pipecat.ai/pipecat-cloud/fundamentals/accounts-and-organizations.md#api-keys), typically begins
> with "pk\_..."

The bot should begin dialing out as soon as it has joined the room.

Unlike dial-in scenarios where the bot typically speaks first, dial-out calls may require the bot to wait for the remote user to speak. In these cases, you can start listening for the remote user when the `on_dialout_answered` event fires.

This is also a good point to initiate voicemail detection—for example, by analyzing the remote user's audio to determine if the call has reached a voicemail.

```python theme={null}
# The request's "body", as received by bot(runner_args)
dialout_settings = runner_args.body.get("dialout_settings", [])

@transport.event_handler("on_joined")
async def on_joined(transport, data):
    for settings in dialout_settings:
        await transport.start_dialout(settings)

@transport.event_handler("on_dialout_answered")
async def on_dialout_answered(transport, data):
    # The bot waits for the remote user to speak before responding
    logger.info(f"Dial-out answered: {data}")
```

### Examples of `dialout_settings`

Here are various configurations you can use in the `dialout_settings` array:

```json Twilio SIP Address theme={null}
"dialout_settings": [
  { 
    "sipUri": "sip:+1xxxx@domain.sip.twilio.com" 
  }
]
```

```json Phone Number with CallerID theme={null}

"dialout_settings": [
  {
    "phoneNumber": "+1xxx",
    "callerId": "uuid"
  }
]

```

```json Multiple Phone Numbers theme={null}
"dialout_settings": [
  {
    "phoneNumber": "+1xxx",
    "callerId": "uuid-1"
  },
  {
    "sipUri": "sip:+1xxxx@domain.sip.twilio.com"
  },
  {
    "phoneNumber": "+1xxx",
    "callerId": "uuid-1"
  }
]
```

## Troubleshooting

Most dial-out failures come from the room or the Daily account not being set up for outbound calls. The error text tells you which:

| Error | Cause | Fix |
| - | - | - |
| `dial-out not enabled for room. add enable_dialout property to room` | The room was created without `enable_dialout`. | Set `"enable_dialout": true` in `dailyRoomProperties` at room creation (see above). |
| `dial-out to PhoneNumber is not enabled for domain. Contact support to enable it for your domain` | Your Daily domain is not approved for dial-out to phone numbers. | Fill out the [dial-out request form](https://docs.google.com/forms/d/e/1FAIpQLSe3hTnIchbS1NgOsO8HGrzyBk5B1WuwWT_qqfNQde14_L-Y_Q/viewform). Only `+` destinations are gated; `sip:` URIs are not. |
| `property 'enable_dialout' cannot be set to that value with your current plan` | The Daily account behind your key doesn't have dial-out. | Dial-out is a paid Daily feature. Use a pay-as-you-go Daily key and [contact sales](https://www.daily.co/contact/sales). |
| `International dialout not supported. Contact sales to enable it for your domain` | International dial-out is gated for your account's domain. | [Contact sales](https://www.daily.co/contact/sales) to enable international dial-out for your domain. |

> [!NOTE]
>
> Dial-out enablement and plan limits apply to whichever Daily account owns the
> key in use — the Pipecat Cloud-provisioned one, or your own if you bring a
> key. Make sure telephony is enabled on that account.

## Next Steps

After configuring your dial-out functionality, you can implement a Pipecat bot to handle the call interactions:

> [card] [Dial-in/Dial-out Bot Example](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-dial-out)
>
> Complete example of a Pipecat bot implementation that handles both incoming
> (dial-in) and outgoing (dial-out) calls with voicemail detection


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.