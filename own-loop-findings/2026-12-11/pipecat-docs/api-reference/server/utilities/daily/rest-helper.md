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

# DailyRESTHelper

> Classes and methods for interacting with the Daily API to manage rooms and tokens

> [card] [Daily REST API Documentation](https://docs.daily.co/reference/rest-api)
>
> For complete Daily REST API reference and additional details

## Classes

### DailyRoomSipParams

Configuration for SIP (Session Initiation Protocol) parameters.

**display\_name** `string` (default: sw-sip-dialin)

Display name for the SIP endpoint

**video** `boolean` (default: false)

Whether video is enabled for SIP

**sip\_mode** `string` (default: dial-in)

SIP connection mode

**num\_endpoints** `integer` (default: 1)

Number of SIP endpoints

```python theme={null}
from pipecat.transports.daily.utils import DailyRoomSipParams

sip_params = DailyRoomSipParams(
    display_name="conference-line",
    video=True,
    num_endpoints=2
)
```

### RecordingsBucketConfig

Configuration for storing Daily recordings in a custom S3 bucket.

**bucket\_name** `string` *required*

Name of the S3 bucket for storing recordings

**bucket\_region** `string` *required*

AWS region where the S3 bucket is located

**assume\_role\_arn** `string` *required*

ARN of the IAM role to assume for S3 access

**allow\_api\_access** `boolean` (default: false)

Whether to allow API access to the recordings

```python theme={null}
from pipecat.transports.daily.utils import RecordingsBucketConfig

bucket_config = RecordingsBucketConfig(
    bucket_name="my-recordings-bucket",
    bucket_region="us-west-2",
    assume_role_arn="arn:aws:iam::123456789012:role/DailyRecordingsRole",
    allow_api_access=True
)
```

### DailyRoomProperties

Properties that configure a Daily room's behavior and features.

**exp** `float`

Room expiration time as Unix timestamp (e.g., time.time() + 300 for 5 minutes)

**enable\_chat** `boolean` (default: false)

Whether chat is enabled in the room

**enable\_prejoin\_ui** `boolean` (default: false)

Whether the prejoin lobby UI is enabled

**enable\_emoji\_reactions** `boolean` (default: false)

Whether emoji reactions are enabled

**eject\_at\_room\_exp** `boolean` (default: false)

Whether to eject participants when room expires

**enable\_dialout** `boolean`

Whether dial-out is enabled

**enable\_recording** `string`

Recording settings ("cloud", "cloud-audio-only", "local", or "raw-tracks")

**geo** `string`

Geographic region for room

**max\_participants** `number`

Maximum number of participants allowed in the room

**recordings\_bucket** `RecordingsBucketConfig`

Configuration for custom S3 bucket recordings

**sip** `DailyRoomSipParams`

SIP configuration parameters

**sip\_uri** `dict`

SIP URI configuration (returned by Daily)

**start\_video\_off** `boolean` (default: false)

Whether the camera video is turned off by default

The class also includes a `sip_endpoint` property that returns the SIP endpoint URI if available.

`enable_recording` also supports `cloud-audio-only`, which records the call server-side and produces an audio-only MPEG-4 file with `.m4a` file extension and content type as `audio/mp4`. This recording setting behaves like `cloud`, except the `layout` options do not apply because there are no video tracks. Note: you can retrieve the resulting `.m4a` recordings via the [Daily REST API](https://docs.daily.co/reference/rest-api/recordings), in the same way you fetch `cloud` recording assets.

> [!TIP]
>
> If you're already using `enable_recording="cloud"` and want to switch to
> audio-only without changing your code, you can set
> `force_audio_only_recording: 1` on your Daily domain. This forces all cloud
> recordings to be audio-only (`.m4a` instead of `.mp4`) and skips recording
> video tracks even if they are present. This is useful when you want to
> transition to audio-only recordings immediately while avoiding an application
> redeploy. Switching `force_audio_only_recording: 0` will allow recording video
> tracks.

```python theme={null}
import time
from pipecat.transports.daily.utils import (
    DailyRoomProperties,
    DailyRoomSipParams,
    RecordingsBucketConfig,
)

properties = DailyRoomProperties(
    exp=time.time() + 3600,  # 1 hour from now
    enable_chat=True,
    enable_emoji_reactions=True,
    enable_recording="cloud-audio-only",
    geo="us-west",
    max_participants=50,
    sip=DailyRoomSipParams(display_name="conference"),
    recordings_bucket=RecordingsBucketConfig(
        bucket_name="my-bucket",
        bucket_region="us-west-2",
        assume_role_arn="arn:aws:iam::123456789012:role/DailyRole"
    )
)

# Access SIP endpoint if available
if properties.sip_endpoint:
    print(f"SIP endpoint: {properties.sip_endpoint}")
```

### DailyRoomParams

Parameters for creating a new Daily room.

**name** `string`

Room name (if not provided, one will be generated)

**privacy** `string` (default: public)

Room privacy setting ("private" or "public")

**properties** `DailyRoomProperties`

Room configuration properties

```python theme={null}
import time
from pipecat.transports.daily.utils import (
    DailyRoomParams,
    DailyRoomProperties,
)

params = DailyRoomParams(
    name="team-meeting",
    privacy="private",
    properties=DailyRoomProperties(
        enable_chat=True,
        exp=time.time() + 7200  # 2 hours from now
    )
)
```

### DailyRoomObject

Response object representing a Daily room.

**id** `string`

Unique room identifier

**name** `string`

Room name

**api\_created** `boolean`

Whether the room was created via API

**privacy** `string`

Room privacy setting

**url** `string`

Complete room URL

**created\_at** `string`

Room creation timestamp in ISO 8601 format

**config** `DailyRoomProperties`

Room configuration

```python theme={null}
from pipecat.transports.daily.utils import (
    DailyRoomObject,
    DailyRoomProperties,
)

# Example of what a DailyRoomObject looks like when received
room = DailyRoomObject(
    id="abc123",
    name="team-meeting",
    api_created=True,
    privacy="private",
    url="https://your-domain.daily.co/team-meeting",
    created_at="2024-01-20T10:00:00.000Z",
    config=DailyRoomProperties(
        enable_chat=True,
        exp=1705743600
    )
)
```

### DailyMeetingTokenProperties

Properties for configuring a Daily meeting token.

**room\_name** `string`

The room this token is valid for. If not set, token is valid for all rooms.

**eject\_at\_token\_exp** `boolean`

Whether to eject user when token expires

**eject\_after\_elapsed** `integer`

Eject user after this many seconds

**nbf** `integer`

"Not before" timestamp - users cannot join before this time

**exp** `integer`

Expiration timestamp - users cannot join after this time

**is\_owner** `boolean`

Whether token grants owner privileges

**user\_name** `string`

User's display name in the meeting

**user\_id** `string`

Unique identifier for the user (36 char limit)

**enable\_screenshare** `boolean`

Whether user can share their screen

**start\_video\_off** `boolean`

Whether to join with video off

**start\_audio\_off** `boolean`

Whether to join with audio off

**enable\_recording** `string`

Recording settings ("cloud", "cloud-audio-only", "local", or "raw-tracks")

**enable\_prejoin\_ui** `boolean`

Whether to show prejoin UI

**start\_cloud\_recording** `boolean`

Whether to start cloud recording when user joins

**permissions** `dict`

Initial default permissions for a non-meeting-owner participant

### DailyMeetingTokenParams

Parameters for creating a Daily meeting token.

**properties** `DailyMeetingTokenProperties`

Token configuration properties

```python theme={null}
from pipecat.transports.daily.utils import (
    DailyMeetingTokenParams,
    DailyMeetingTokenProperties,
)

token_params = DailyMeetingTokenParams(
    properties=DailyMeetingTokenProperties(
        user_name="John Doe",
        enable_screenshare=True,
        start_video_off=True,
        enable_recording="cloud-audio-only",
        start_cloud_recording=True,
        permissions={"canSend": ["video", "audio"]}
    )
)
```

> [!WARNING]
>
> Recording type: `cloud` will produce files with a `.mp4` extension, while
> `cloud-audio-only` will produce files with a `.m4a` extension.

### DailySIPClientParams

Parameters for creating a SIP client: plain SIP credentials on your Daily domain that any SIP user agent, such as a [SIP transport](https://docs.pipecat.ai/api-reference/server/services/transport/sip.md) bot, can register with to receive and place calls. This is distinct from `DailyRoomSipParams`, which configures a room's SIP interconnect.

**username** `string` *required*

SIP username. Follows the room naming rules, with an optional `.<n>` suffix
(for example `"support.1"`). At most 64 characters.

**password** `string | None` (default: None)

Password, 12-64 characters with at least one letter and one digit.
Auto-generated when omitted.

**expires\_in\_seconds** `int | None` (default: None)

Time to live in seconds (60-2592000). The client is deleted automatically when
it expires. Never expires when omitted.

### DailySIPClientObject

A SIP client returned by the API.

**username** `string`

SIP username

**domain** `string`

SIP domain to register with (for example `"mydomain.sip-us.daily.co"`)

**sip\_uri** `string`

The client's dialable SIP URI

**password** `string | None`

SIP password. Only present in create and rotate responses; it cannot be
retrieved later, only rotated.

**expires\_at** `string | None`

Expiration timestamp in ISO 8601 format, or `None` if the client never expires

### DailySIPClientPage

A page of SIP clients returned by `list_sip_clients()`.

**sip\_clients** `list[DailySIPClientObject]`

The clients in this page (passwords never included)

**total** `int`

Total number of SIP clients on the domain

**limit** `int`

Page size used for this response

**offset** `int`

Offset used for this response

## Initialize DailyRESTHelper

Create a new instance of the Daily REST helper.

**daily\_api\_key** `string` *required*

Your Daily API key

**daily\_api\_url** `string` (default: [https://api.daily.co/v1](https://api.daily.co/v1))

The Daily API base URL

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp client session for making HTTP requests

```python theme={null}
helper = DailyRESTHelper(
    daily_api_key="your-api-key",
    aiohttp_session=session
)
```

## Create Room

Creates a new Daily room with specified parameters.

**params** `DailyRoomParams` *required*

Room configuration parameters including name, privacy, and properties

```python theme={null}
# Create a room that expires in 1 hour
params = DailyRoomParams(
    name="my-room",
    privacy="private",
    properties=DailyRoomProperties(
        exp=time.time() + 3600,
        enable_chat=True
    )
)
room = await helper.create_room(params)
print(f"Room URL: {room.url}")
```

## Get Room From URL

Retrieves room information using a Daily room URL.

**room\_url** `string` *required*

The complete Daily room URL

```python theme={null}
room = await helper.get_room_from_url("https://your-domain.daily.co/my-room")
print(f"Room name: {room.name}")
```

## Get Token

Generates a meeting token for a specific room.

**room\_url** `string` *required*

The complete Daily room URL

**expiry\_time** `float` (default: 3600)

Token expiration time in seconds. Ignored if `params` sets `exp`.

**eject\_at\_token\_exp** `bool | None` (default: None)

Whether to eject the user when the token expires. If unset, the value in
`params` is kept; if that is unset too, the field is left out so the room's
`eject_at_room_exp` setting applies. Setting it to `True` or `False` overrides
the room's ejection settings for this token.

**owner** `bool` (default: True)

Whether the token should have owner privileges. Ignored if `params` sets
`is_owner`.

**params** `DailyMeetingTokenParams`

Additional token configuration. `room_name` is always taken from `room_url`.
`exp` and `is_owner` set in `params` are kept; otherwise `expiry_time` and
`owner` are used. The object you pass is not modified.

```python theme={null}
# Basic token generation
token = await helper.get_token(
    room_url="https://your-domain.daily.co/my-room",
    expiry_time=1800,  # 30 minutes
    owner=True,
    eject_at_token_exp=True
)

# Advanced token generation with additional properties
token_params = DailyMeetingTokenParams(
    properties=DailyMeetingTokenProperties(
        user_name="John Doe",
        start_video_off=True
    )
)
token = await helper.get_token(
    room_url="https://your-domain.daily.co/my-room",
    expiry_time=1800,
    owner=False,
    eject_at_token_exp=True,
    params=token_params
)
```

## Delete Room By URL

Deletes a room using its URL.

**room\_url** `string` *required*

The complete Daily room URL

```python theme={null}
success = await helper.delete_room_by_url("https://your-domain.daily.co/my-room")
if success:
    print("Room deleted successfully")
```

## Delete Room By Name

Deletes a room using its name.

**room\_name** `string` *required*

The name of the Daily room

```python theme={null}
success = await helper.delete_room_by_name("my-room")
if success:
    print("Room deleted successfully")
```

## Get Name From URL

Extracts the room name from a Daily room URL.

**room\_url** `string` *required*

The complete Daily room URL

```python theme={null}
room_name = helper.get_name_from_url("https://your-domain.daily.co/my-room")
print(f"Room name: {room_name}")  # Outputs: "my-room"
```

## Create SIP Client

Creates a SIP client on the Daily domain and returns a `DailySIPClientObject` that includes the password. The response is the only place the password is returned. Raises an exception when the domain's SIP client limit is reached (403) or the username already exists (409).

**params** `DailySIPClientParams` *required*

SIP client configuration

```python theme={null}
client = await helper.create_sip_client(DailySIPClientParams(username="bot"))
print(client.sip_uri)
```

## List SIP Clients

Returns a `DailySIPClientPage` of the domain's SIP clients.

**limit** `int | None` (default: None)

Maximum clients per page (1-100). The Daily API default of 50 applies when
unset.

**offset** `int | None` (default: None)

Number of clients to skip. The Daily API default of 0 applies when unset.

```python theme={null}
page = await helper.list_sip_clients(limit=20)
for client in page.sip_clients:
    print(client.username, client.sip_uri)
```

## Get SIP Client

Returns the `DailySIPClientObject` for a username, without its password. Raises an exception when the client does not exist.

**username** `string` *required*

SIP username

```python theme={null}
client = await helper.get_sip_client("bot")
```

## Delete SIP Client

Deletes a SIP client and returns `True`. Deleting a client that does not exist also returns `True`.

**username** `string` *required*

SIP username

```python theme={null}
await helper.delete_sip_client("bot")
```

## Rotate SIP Client Password

Sets a new password and returns the `DailySIPClientObject` with it. The client's URI and expiration are unchanged. Raises an exception when the client does not exist.

**username** `string` *required*

SIP username

**password** `string | None` (default: None)

New password, 12-64 characters with at least one letter and one digit.
Auto-generated when omitted.

```python theme={null}
client = await helper.rotate_sip_client_password("bot")
print(client.password)
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.