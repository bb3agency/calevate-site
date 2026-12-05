---
title: VoiceBot Applet
slug: exotel-agentstream/voicebot-applet
createdAt: 2025-09-27T08:28:35.948Z
---

**Configuring a Bidirectional Stream- Voicebot Applet&#x20;**

::embed[]{url="https://www.youtube.com/embed/SZmL8kxWpRY"}

Bidirectional Streaming

Bidirectional Streams allow two-way flow of voice data over a websocket. Exotel would send the voice data of the caller to a websocket endpoint. The endpoint can return back voice data back on the websocket and Exotel would play it out to the caller. The primary use case for this is to enable building intelligent conversational bots that will help you optimize your workforce WebSocket

You can enable bidirectional streaming on a call flow using the Voicebot Applet.&#x20;

::Image[]{src="https://s3.amazonaws.com/cdn.freshdesk.com/data/helpdesk/attachments/production/3077415727/original/RmqqmACH_9Vh_AMZUxF_Q9IHUMsYBujoiw.png?1647935947" size="62" width="497" height="453" position="center" darkWidth="497" darkHeight="453" showCaption="false"}

The applet takes 6 parameters:

**1. URL-&#x20;**&#x54;his is the URL to which Exotel will stream the voice media. You can either specify a wss endpoint or a https endpoint. If you specify a http/https endpoint, Exotel expects the https endpoint to return a wss url in its response. This is to allow&#x20;

a. Dynamic endpoints for the same call flow
b. Have dynamic custom parameters that can be passed to the websocket endpoint to handle any application-specific customisation.&#x20;

There are two ways to put this:
a. Static method: ws(s) endpoint can be entered here, but it will remain the same for every call that you are going to make using this flow. eg: `ws://127.0.0.1:5001/media`
b. Dynamic method: We can enter http(s) URL which can return different ws(s) endpoints based on the use case.
eg: `https://yourdomain.com` this URL must return a ws(s) endpoint

Example

Exotel calls your URL with a GET request. For example, hitting:

:::BlockQuote
https\://yourdomain.com/resolve-endpoint
:::

returns:

:::BlockQuote
`{"url":"wss://your-ws-handler.yourdomain.com/session/12345"}`
:::

Query string your endpoint will receive

Along with the request, Exotel appends call details as query parameters onto your URL. For example, if your endpoint is:

`https://yourdomain.com/resolve-endpoint`

Exotel will call it as something like:

:::BlockQuote
https\://yourdomain.com/resolve-endpoint?CallSid=abc123xyz\&CallFrom=0741XXXXXXX\&CallTo=0804XXXXXXX\&Direction=incoming\&Created=Tue%2C+01+Sep+2026+14%3A45%3A29\&DialWhomNumber=\&From=0741XXXXXXX\&To=0804XXXXXXX\&CurrentTime=2026-09-01+14%3A45%3A29
:::

Adding your own custom parameters

If you want to pass your own data through (a campaign ID, an agent ID, etc.), append it to your configured URL as a query parameter:

:::BlockQuote
https\://yourdomain.com/resolve-endpoint?CampaignId=campaign12345
:::

Exotel appends the call details after your existing parameters, so you'll receive both together:

:::BlockQuote
https\://yourdomain.com/resolve-endpoint?CampaignId=campaign12345\&CallSid=abc123xyz\&CallFrom=...\&CurrentTime=...
:::

Note: this has been observed to work reliably for straightforward key=value parameters. With some parameter names, the returned key and value have been seen concatenated into a single malformed key with an empty value (paramName=value coming back as paramName\:value=) instead of surviving as paramName=value. Test your specific parameter names on a tool like webhook.site before relying on this in production.

Response format expected from your endpoint

Your endpoint must respond with HTTP 200, Content-Type: application/json, and a JSON body with a single key, url, whose value is the wss endpoint to use for this call:

`{ "url": "wss://your-ws-handler.yourdomain.com" }`

Query parameters sent to your endpoint

| Parameter      | Description                                                                                                         |
| -------------- | ------------------------------------------------------------------------------------------------------------------- |
| CallSid        | Unique identifier of the call.                                                                                      |
| CallFrom       | Outgoing call: number the call is made from. Incoming call: number the call is received from.                       |
| CallTo         | Outgoing call: number being dialed out. Incoming call: number where the call landed.                                |
| Direction      | incoming or outbound-dial.                                                                                          |
| Created        | Timestamp when the call is created (yyyy-mm-dd hh\:mm\:ss).                                                         |
| DialWhomNumber | Number of the agent who was dialed last. Blank if no dial attempt has happened yet at the point this request fires. |
| From           | Incoming call: caller's number. Outgoing call: number of the first leg.                                             |
| To             | Incoming call: the ExoPhone the call came into. Outgoing call: the number dialed.                                   |
| CurrentTime    | Current server time (yyyy-mm-dd hh\:mm\:ss), at the moment this request is sent.                                    |

****

**2. Authentication Options for WSS Endpoints-&#x20;**&#x57;hen configuring your WSS endpoint for the Voicebot Applet, Exotel supports the following authentication methods:

**IP Whitelisting (Basic Setup)**
&#x20;Secure your WSS connections by whitelisting Exotel’s outbound IP ranges. This avoids the need for credential exchange.

Reach out to hello\@exotel.com to get the range of IPs.

**Basic Authentication**
&#x20;Developers specify credentials in the WSS URL, but Exotel transmits them securely in headers during the connection.

- **WSS URL Configuration (Developer Input):**

:::BlockQuote{indent="1"}
<u></u><u>[wss://\<API\_KEY>:\<API\_TOKEN>@stream.yourdomain.com/\<stream-path>](wss://\<API_KEY>:\<API_TOKEN>@stream.yourdomain.com/\<stream-path>)</u>
:::

- **What Exotel Sends (Header):**

:::BlockQuote{indent="1"}
**Authorization: Basic base64 (API\_KEY\:API\_TOKEN)**
:::

This approach ensures compatibility and prevents credentials from being exposed in transit URLs.

**3. WSS Sample Rate Parameters-**&#x59;our WSS endpoint should support configurable sample rates. Exotel’s Voicebot Applet can define the required rate as a query parameter.

- **8 kHz (Standard PSTN Quality – Default):**
  - wss\://your-domain.com/?sample-rate=8000&#x20;
- **16 kHz (Enhanced Quality):**
  - wss\://your-domain.com/?sample-rate=16000&#x20;
- **24 kHz (HD Quality):**
  - wss\://your-domain.com/?sample-rate=24000

**Default Behaviour:** If no sample rate is explicitly defined, Exotel will use **8 kHz** as the default.

**Best Practice:** Use 16 kHz for most voicebot integrations (balanced quality vs. bandwidth). Use 8 kHz only when interworking with legacy PSTN and 24 kHz for HD audio experiences.

**4. Custom parameters(Optional)&#x20;**- Custom params along with the endpoint. There are some validations that need to follow while providing custom params. &#x20;

a. Maximum number of custom params that are allowed is 3.&#x20;

b. Format of these params will like :&#x20;

`ws://127.0.0.1:5001/media?param1=value1&param2=value2&param3=value3` (In Dynamic case, http(s) should return ws(s) URL in above format)  &#x20;

c. Total length of the params( bold part in above url ) shouldn’t be more than 256 characters.&#x20;

**5. Record&#x20;**- The checkbox gives an option to record the conversation and generate a recording URL available in passthru applet after voicebot applet.&#x20;

&#x36;**. Next Applet** - In the case of a Bi-Directional Stream. The stream can end if the call is disconnected or the websocket is closed or the stream is explicitly stopped by the client. In the case of Bi-Directional Stream you do not need to add a explicit “Stop” Stream applet since the stream is automatically closed before executing the next Applet. The call flow proceeds to the next applet configured.

**Video WalkThrough**

You can find a quick walkthrough of a sample flow here.

**Protocol&#x20;**&#x20;

Communication between Exotel and customer endpoint happens over websocket connection.&#x20;

**Websocket messages - From Exotel**

Each message in the websocket will be sent/received as a JSON string. Following are the types of messages that are sent:

- \- Connected &#x20;
- \- Start
- \- Media&#x20;
- \- DTMF&#x20;
- \- Stop&#x20;
- \- Mark (Only in Bidirectional)&#x20;
- \- Clear&#x20;

**Connected message:**

**After websocket connection is established, this message will be sent.**&#x20;

```json
{
"event" : "connected", 
}
```


**Start message:**

Start message will contain information about the stream parameters. It will be sent only once, right after the connected message. The custom parameters are picked from the URL configured in the Stream Applet. If you had mentioned the URL as&#x20;

`wss://yourstream.service.com?queuename=premium&product=radio `

queuename and product would be passed in as keys with premium and radio as values.

```json
{
"event" : "start", 
"sequence_number" : 1, 
"stream_sid" : "<stream sid>", 
"start" : { 
"stream_sid" : "<>", 
"call_sid" : "", 
"account_sid" : "",
"from" : "", 
"to" : "",
"custom_parameters" : { 
"Key1" : "value1", 
"key2" : "value2" 
},
"media_format" : { 
"encoding" : "<>", 
"sample_rate" : "<>", 
“bit_rate” : “<>” 
}
}} 
```

&#x20;&#x20;

**Media message:**

This message encapsulates the audio packets.&#x20;

```json
{
 "event" : "media",
"sequence_number" : 3, 
"stream_sid" : "<stream sid>", 
"media" : { 
"chunk" : 2, "timestamp" : "10", "payload" : "<>" 
}
```

media.chunk : chunk of the message
media.timestamp : Timestamp in milliseconds from the start of the stream.

Media in the payloads are sent in raw/slin (16-bit, 8kHz, mono PCM (little-endian)) encoded in base64. The same is expected from the client in the case of bi-directional streams (In the case of a Voice Bot) to be played back to the human.&#x20;

**DTMF message:**

DTMF message is sent when the digits are pressed by the user once the connection with websocket is established. This is supported only for bidirectional streaming in voicebot applet.&#x20;

```json
{ 
"event" : "dtmf", 
"sequence_number" : 1,
"stream_sid" : "<stream sid>", 
"dtmf" : { 
"duration" : "<duration in ms>”,  "digit": <>, } 
}  
```

**Stop message:**

Stop message is sent when the stream is stopped or the call has ended.&#x20;

```json
{
 "event" : "stop", 
"sequence_number" : 10, 
"stream_sid" : "<stream sid>", 
"stop" : { 
"call_sid" : “<>”,
"account_sid" : "<>",
 “reason” : “stopped or callended" 
}
}
```

**Mark Message:**

Mark message is used only in bidirectional streaming to track media when it is completed.&#x20;

```json
{"event" : "mark", 
"sequence_number" : 15, 
"stream_sid" : "<stream sid>",
"mark" : { 
"name" : "<label>”, } 
}
```

**Websocket messages - To Exotel**

These messages will be used only in bidirectional streaming.&#x20;

**Mark Message:**

Mark message is used only in bidirectional streaming to track media when it is completed. You can send a mark event message after sending a media message to request a notification when the audio that you have sent has been processed. You'll receive a mark event message with a matching name from Exotel when the audio is processed.&#x20;

```json
{"event" : "mark", 
"sequence_number" : 15, 
"stream_sid" : "<stream sid>",
"mark" : { 
"name" : "<label>”, } 
}  
```

**Media message:**

This message encapsulates the audio packets.

```json
{
 "event" : "media", 
"sequence_number" : 3, 
"stream_sid" : "<stream sid>", 
"media" : { 
"chunk" : 2, "timestamp" : "10", "payload" : "<>" 
}
```

**Clear message:**

Clear message is used to clear the audio data that was sent before but not yet played. An example situation wherein it will be useful,&#x20;

Developing human-like bots which can guess what he/she is going to say and send audio accordingly even before he/she completes it. When the guess goes wrong, we can clear that audio using a clear message.&#x20;

`{ "event": "clear", "stream_sid": "<stream sid>",}`

Note: For Clear Event to work effectively, it is advisable to send media in smaller chunks. For instance, if two media messages of 5 seconds are sent to us, followed by Clear Event at the 3rd second, and the first message has already been picked up and played, the Clear event will only apply to the second media message. Therefore, sending media in smaller chunks can help prevent confusion and ensure that Clear Event works as intended.

**Media Format**

Media in the payloads are sent in raw/slin (16-bit, 8kHz, mono PCM (little-endian)) encoded in base64. The same is expected from the client in the case of bi directional streams to be played back to the caller.&#x20;

**Event Struct - Field Reference Table**

| **Field Name** | **Type** | **JSON Key**     | **Optional?** | **Description / Notes**                                       |
| -------------- | -------- | ---------------- | ------------- | ------------------------------------------------------------- |
| Event          | string   | event            | No            | Type of the event: "start", "media", "stop", "dtmf", etc.     |
| StreamSID      | \*string | stream\_sid      | Yes           | Unique identifier for the stream session                      |
| SequenceNumber | \*string | sequence\_number | Yes           | Ordering number for incoming media chunks                     |
| Start          | \*Start  | start            | Yes           | Present when the event is a start event                       |
| Media          | \*Media  | media            | Yes           | Present when the event is a media event (contains audio data) |
| Stop           | \*Stop   | stop             | Yes           | Present when the event is a stop event                        |
| Mark           | \*Mark   | mark             | Yes           | Present when the event is a mark event                        |
| Dtmf           | \*Dtmf   | dtmf             | Yes           | Present when the event is a dtmf (key press) event            |

**Sample Code**

https\://github.com/exotel/Agent-Stream and&#x20;

https\://github.com/exotel/Agent-Stream-echobot

**Simulator to make streaming calls with dummy bot**

https\://github.com/exotel/voice-streaming/commit/d4696f3cb13fb5d75ac46bed2aaaa2afababa10f#diff-217ed82f87b78b399e304b07a159b27dff327c0f83adf4a2fc30b03bcbf84b01



**Chunk size window for Bidirectional streaming use case:**

Minimum chunk size: 3.2k \[100ms data]&#x20;

Maximum chunk size: 100k&#x20;

Chunk size should always be in multiple of 320 bytes.&#x20;

1\. If the size is less than the minimum size, we may face audio issues due to network jitters.&#x20;

2\. If the size is greater than 100k, it might result in timeouts&#x20;

3\. if the size X \[for ex 4096] which is not in multiple of 320 Bytes: In this case, the last packet will be of lesser size than 320 Bytes, & platform will wait for 20ms before sending next chunk. i.e. sending less amount of data than wait time, then this might result into audio gaps in between.



**Limitations**

1\) When you start a Unidirectional Stream, the stream is forked immediately. In case you have a Connect applet post this, the audio stream, even when Exotel dials out multiple agent,s would be relayed (ringing). The client will have to handle this to filter only relevant parts of the stream. This limitation will be fixed in future releases&#x20;

2\) The number of Custom Parameters that can be passed in the START message is 3&#x20;

3\) The stream is sent as a mono-channel raw audio format, and the client will have to handle speaker diarization&#x20;

If you have any questions or concerns, please connect with us using the chat widget on your Exotel Dashboard or WhatsApp us on 08088919888.
