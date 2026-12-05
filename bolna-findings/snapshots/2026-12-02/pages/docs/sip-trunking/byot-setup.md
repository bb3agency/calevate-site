> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Set up your SIP trunk on Bolna

> Configure your SIP provider and register your SIP trunk on Bolna, from the dashboard or the API, to run Voice AI calls on your own telephony.

> [!WARNING]
>
> **Legacy SIP trunks (deprecated).** This page covers legacy SIP trunks: the `sip-trunk` telephony provider and the `/sip-trunks` API. Existing legacy trunks keep working. For new setups, use [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview). To move an existing trunk, see [Migrate to SIP trunks](https://www.bolna.ai/docs/migrating-to-sip-trunks/overview.md).

## Prerequisites

Before creating a trunk in Bolna, configure the following on your SIP trunk provider's portal.

### 1. Whitelist Bolna's IP address

Bolna's SIP media server IP is:

```
13.200.45.61
```

You **must** whitelist this IP on your SIP trunk so that Bolna's outbound SIP INVITE and RTP packets are accepted. In most provider portals this is called an **IP whitelist**, **allowed IP**, **trusted IP**, or **ACL**.

If you are using `ip-based` authentication, this is the IP you will add as your identifier -- Bolna will be recognized solely by its source IP.

### 2. Set the origination URL (for inbound calls)

If you want calls to your DID numbers to ring through to Bolna, point your SIP trunk's **origination URI** to one of the following, depending on the transport you've chosen for the trunk:

| Trunk transport | Origination URI |
| - | - |
| UDP or TCP | `sip:sip.bolna.ai:5060` |
| TLS (encrypted signaling) | `sip:sip.bolna.ai:5061;transport=tls` |

In your provider portal this is usually labeled as:

* **Origination URI** or **Origination URL**
* **Inbound SIP URI**
* **SIP Termination Point**
* **Route to** / **Forward to**

Set this for every DID number (or for the trunk as a whole, depending on your provider) that you intend to route to Bolna.

> [!NOTE]
>
> If your provider only accepts an IP, use `sip:13.200.45.61:5060` for UDP/TCP. TLS inbound requires a hostname so the carrier can validate Bolna's TLS certificate.

### 3. Codec configuration

Bolna's SIP layer uses **G.711 u-law (ulaw)** audio by default. Ensure your trunk allows ulaw, or at minimum alaw, in its codec preferences. G.729 and other compressed codecs are not recommended.

### 4. Decide on media encryption (optional)

Bolna supports two media modes for BYOT trunks:

* **Plain RTP (default)** -- works on every transport. No setup needed on your side.
* **SDES (encrypted RTP)** -- supported on the **TLS** transport only, since the encryption keys travel inside the SIP signaling channel. To use SDES, your carrier must also have SDES/SRTP enabled on its end.

If you're not sure, leave this on plain RTP -- most production trunks run unencrypted at the media layer, and you can switch later by editing the trunk.

***

## Create your trunk

Each step below shows the same action in the **Dashboard** (under **SIP Trunks → Create SIP Trunk**, a 5-step wizard) and via the **API** (a single [Create SIP Trunk](https://www.bolna.ai/docs/api-reference/sip-trunks/create.md) request whose fields map 1:1 to the wizard).

> [!NOTE]
>
> **Twilio, Plivo and Vobiz have native Bolna integrations.** We recommend connecting these providers through **Settings → Integrations** rather than configuring them as SIP trunks. See [Using Twilio](https://www.bolna.ai/docs/twilio/connect-provider.md), [Using Plivo](https://www.bolna.ai/docs/plivo/connect-provider.md) or [Using Vobiz](https://www.bolna.ai/docs/vobiz/connect-provider.md).
>
> BYOT still works for these carriers; use it when you want to keep your own trunk, numbers and negotiated rates.

**1. Open the trunk form**

> [tab] Dashboard
>
> Go to **SIP Trunks** in the sidebar (under **Deploy**) and click **Create SIP Trunk**. A wizard opens on the right with five steps: Basics, Authentication, Gateways, Advanced and Review.
>
> ![Bolna SIP Trunks list page with the Create SIP Trunk button in the top right](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/sip_trunks_list_create.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=79c934dad1731520ca2a58130488a50b)
>
> The SIP Trunks page with the Create SIP Trunk button

> [tab] API
>
> All of the settings below go into one `POST /sip-trunks/trunks` request. Generate an API key from [Developers → API Keys](https://platform.bolna.ai/developers) (see [Authentication](https://www.bolna.ai/docs/api-reference/authentication.md)) and send it as a Bearer token:
>
> ```bash theme={"system"}
> curl -X POST https://api.bolna.ai/sip-trunks/trunks \
>   -H "Authorization: Bearer <api_key>" \
>   -H "Content-Type: application/json" \
>   -d '{ ... }'
> ```
>
> The remaining steps build up the JSON body; the complete examples are in [Full API examples](https://www.bolna.ai/docs/sip-trunking/api-examples.md#full-api-examples).

**2. Basics: name and provider**

> [tab] Dashboard
>
> * **Trunk Name** -- a label only you see, e.g. `Twilio Production`.
> * **Provider** -- pick your carrier tile (**Plivo**, **Telnyx**, **Twilio**, **Vobiz**, **Vonage**) or **Custom** for any other carrier. Selecting a provider pre-fills its gateway address and the recommended transport in the later steps.
> * **Description** -- optional, for internal reference.
>
> Click **Continue**.
>
> ![Create SIP Trunk wizard, Basics step, with the trunk name filled in and the Twilio provider tile selected](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_basics.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=ef590be5fd763ba0ec1dcb1a7d390c7d)
>
> Step 1 of the wizard: Basics

> [tab] API
>
> ```json theme={"system"}
> {
>   "name": "Twilio Production",
>   "provider": "twilio",
>   "description": "Main Twilio Elastic SIP trunk"
> }
> ```
>
> `provider` is one of `twilio`, `plivo`, `telnyx`, `vobiz`, `vonage` or `custom`. `name` must be unique per account.

**3. Authentication**

> [tab] Dashboard
>
> Pick how your carrier authenticates Bolna:
>
> * **Username / Password** -- enter the SIP credentials your carrier issued. Works behind NAT.
> * **IP-Based** -- enter one trusted IP or CIDR per line in **Trusted Source IPs / CIDRs**. Your carrier must also whitelist Bolna's IP (see [Prerequisites](#prerequisites)).
>
> Click **Continue**.
>
> ![Create SIP Trunk wizard, Authentication step, with Username / Password selected and username and password fields](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_auth_userpass.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=4088b025dbd79d5f05ddbf95e2188d99)
>
> Step 2: Username / Password authentication
>
> ![Create SIP Trunk wizard, Authentication step, with IP-Based selected and a Trusted Source IPs / CIDRs text area](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_auth_ip.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=0a42013e23d37dc2fc8a3ee3b833327f)
>
> Step 2: IP-Based authentication

> [tab] API
>
> ```json userpass theme={"system"}
> {
>   "auth_type": "userpass",
>   "auth_username": "<your-sip-username>",
>   "auth_password": "<your-sip-password>"
> }
> ```
>
> ```json ip-based theme={"system"}
> {
>   "auth_type": "ip-based",
>   "ip_identifiers": [
>     { "ip_address": "15.207.90.192/31" },
>     { "ip_address": "204.89.151.128/27" }
>   ]
> }
> ```

**4. Gateways**

> [tab] Dashboard
>
> Add at least one gateway -- the SIP host Bolna sends INVITEs to. Each row has a **Gateway Address**, a **Port** (`5060` for UDP/TCP, `5061` for TLS) and a **Priority** (lower = tried first). If you picked a known provider in Basics, the first gateway is pre-filled. Click **Add Gateway** for failover targets, then **Continue**.
>
> ![Create SIP Trunk wizard, Gateways step, showing Gateway 1 with address sip.twilio.com, port 5061 and priority 1, plus an Add Gateway button](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_gateways.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=18245975d3c16fbf490adf3d4eaa1235)
>
> Step 3: Gateways, pre-filled for Twilio

> [tab] API
>
> ```json theme={"system"}
> {
>   "gateways": [
>     { "gateway_address": "your-trunk.pstn.twilio.com", "port": 5060, "priority": 1 }
>   ]
> }
> ```
>
> `port` defaults to `5060` and `priority` to `1`. Add more objects for failover.

**5. Advanced: codecs, transport and encryption**

> [tab] Dashboard
>
> The defaults are correct for most trunks; the fields you're most likely to change are **Transport Protocol** and **Media Encryption**.
>
> **Codecs**
>
> * **Allowed / Disallowed Codecs** -- defaults `ulaw,alaw` and `all`. Always keep `ulaw`.
>
> **Transport & Health**
>
> * **Transport Protocol** --
>   * **UDP** -- the default, used by most carriers.
>   * **TCP** -- avoids UDP fragmentation when SIP INVITEs carry long headers (multiple Diversion / P-Asserted-Identity / Route entries). Pick this if outbound calls intermittently fail to negotiate media.
>   * **TLS (encrypted signaling)** -- encrypts the SIP signaling channel. Required for **SDES (SRTP)** media encryption. Use port `5061` on your gateways.
> * **Media Encryption (SRTP)** -- **Disabled** keeps plain RTP. **SDES (RTP/SAVP, AES-128)** encrypts the audio stream end-to-end with your carrier and requires TLS transport.
> * **SIP OPTIONS Ping Interval** -- how often Bolna pings the carrier for trunk health. Default `60` seconds; `0` disables it.
>
> ![Create SIP Trunk wizard, Advanced step, showing codec fields, Transport Protocol set to TLS and Media Encryption set to SDES](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_advanced_tls_sdes.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=d66653daaed56ad84188a0ffaec22809)
>
> Step 4: Advanced, with TLS transport and SDES media encryption
>
> > [!NOTE]
> >
> > SDES requires the carrier to also be configured for SRTP. Check this in your provider's portal before enabling it.
>
> **NAT & Behavior**
>
> * **RTP Symmetric / Force rport** -- keep enabled for NAT traversal.
> * **Enable Inbound Calling** -- turn on if you want Bolna to receive calls on this trunk.
> * **Prepend + to Outbound Numbers** -- typically on (E.164 dialing).
> * **Trunk Active** -- the master switch; turn off to pause the trunk.
>
> ![Create SIP Trunk wizard, Advanced step scrolled down to the NAT & Behavior toggles: RTP Symmetric, Force rport, Enable Inbound Calling, Prepend + to Outbound Numbers and Trunk Active](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_advanced_behavior.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=a86bcad565c0e9e0d560e010c593055b)
>
> Step 4: NAT & Behavior toggles
>
> Click **Continue**.

> [tab] API
>
> Every advanced field is optional; the values below are the defaults except `transport` / `media_encryption`, shown here for an encrypted trunk:
>
> ```json theme={"system"}
> {
>   "allow": "ulaw,alaw",
>   "disallow": "all",
>   "transport": "transport-tls",
>   "media_encryption": "sdes",
>   "media_encryption_optimistic": false,
>   "qualify_frequency": 60,
>   "rtp_symmetric": true,
>   "force_rport": true,
>   "inbound_enabled": true,
>   "outbound_leading_plus_enabled": true,
>   "is_active": true
> }
> ```
>
> `transport` is one of `transport-udp` (default), `transport-tcp`, `transport-tls`. `media_encryption` is `no` (default) or `sdes`; `sdes` is rejected with a `422` unless `transport` is `transport-tls`. See the [field reference](https://www.bolna.ai/docs/sip-trunking/api-examples.md#create-trunk-field-reference) for every option.

**6. Review and create**

> [tab] Dashboard
>
> The Review step summarizes every section with an **Edit** link back to it. Click **Create Trunk**. Bolna registers the trunk and runs an OPTIONS ping against the first gateway to verify connectivity, then the trunk appears in the SIP Trunks list with its status.
>
> ![Create SIP Trunk wizard, Review step, summarizing Basics, Authentication, Gateways and Advanced with a Create Trunk button](https://mintcdn.com/bolna-54a2d4fe/wYzgc4mEIpXWZEee/images/sip-trunking/create_trunk_review.png?fit=max\&auto=format\&n=wYzgc4mEIpXWZEee\&q=85\&s=7f6734da9b744d75302d85416c3c18c0)
>
> Step 5: Review, before clicking Create Trunk

> [tab] API
>
> Send the assembled body. The response echoes the trunk with a generated `id`:
>
> ```bash request theme={"system"}
> curl -X POST https://api.bolna.ai/sip-trunks/trunks \
>   -H "Authorization: Bearer <api_key>" \
>   -H "Content-Type: application/json" \
>   -d '{
>     "name": "Twilio Production",
>     "provider": "twilio",
>     "auth_type": "userpass",
>     "auth_username": "<your-sip-username>",
>     "auth_password": "<your-sip-password>",
>     "gateways": [
>       { "gateway_address": "your-trunk.pstn.twilio.com", "port": 5060, "priority": 1 }
>     ],
>     "transport": "transport-udp",
>     "inbound_enabled": true
>   }'
> ```
>
> ```json response theme={"system"}
> {
>   "id": "01HQXYZ123ABC456DEF",
>   "name": "Twilio Production",
>   "provider": "twilio",
>   "auth_type": "userpass",
>   "gateways": [
>     {
>       "id": "01HQXYZ111AAA111BBB",
>       "gateway_address": "your-trunk.pstn.twilio.com",
>       "port": 5060,
>       "priority": 1,
>       "created_at": "2026-05-09T10:00:00Z"
>     }
>   ],
>   "transport": "transport-udp",
>   "media_encryption": "no",
>   "inbound_enabled": true,
>   "is_active": true,
>   "created_at": "2026-05-09T10:00:00Z",
>   "updated_at": "2026-05-09T10:00:00Z"
> }
> ```

> [!TIP]
>
> Save the trunk **ID** (the `id` field in the API response, or shown in the SIP Trunks list) -- you'll use it when adding phone numbers and when wiring inbound or outbound calling to your AI agents.

***

## Full API examples and field reference

Complete [Create SIP Trunk](https://www.bolna.ai/docs/api-reference/sip-trunks/create.md) requests for Twilio and Plivo (including a TLS + SDES encrypted trunk), and every field the request accepts, are on [SIP trunk API examples](https://www.bolna.ai/docs/sip-trunking/api-examples.md).

***

## Add phone numbers to your trunk

After creating a trunk, add your DID phone numbers using the [Add Phone Number API](https://www.bolna.ai/docs/api-reference/sip-trunks/add_number.md).

```bash request theme={"system"}
curl -X POST https://api.bolna.ai/sip-trunks/trunks/01HQXYZ123ABC456DEF/numbers \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "phone_number": "919876543210",
    "name": "Mumbai Support Line"
  }'
```

```json response theme={"system"}
{
  "id": "01HQNUMBER111222333",
  "phone_number": "919876543210",
  "byot_trunk_id": "01HQXYZ123ABC456DEF",
  "telephony_provider": "sip-trunk",
  "deleted": false,
  "created_at": "2026-05-09T10:05:00Z",
  "updated_at": "2026-05-09T10:05:00Z"
}
```

> [!TIP]
>
> Save the `id` field -- this is the **phone number ID** used when setting up inbound call routing or making outbound calls.

> [!NOTE]
>
> **Phone number format:** Bolna stores the number exactly as provided. When matching inbound calls, the platform performs a flexible lookup that checks both the number with and without a `+` prefix. Use a consistent format across your trunk and inbound DID configuration.

***

## Verify your trunk

After creating the trunk and adding numbers, verify that everything is configured correctly.

Use the [Get SIP Trunk API](https://www.bolna.ai/docs/api-reference/sip-trunks/get.md) to check your trunk:

```bash theme={"system"}
curl -X GET https://api.bolna.ai/sip-trunks/trunks/<trunk-id> \
  -H "Authorization: Bearer <your-bolna-api-key>"
```

Confirm the following fields in the response:

| Field | Expected Value | What It Means |
| - | - | - |
| `is_active` | `true` | Trunk is active and ready for calls |
| `inbound_enabled` | `true` | Trunk can receive inbound calls |
| `gateways` | Your gateway address | Gateway is correctly configured |
| `phone_numbers` | Your added numbers | All DIDs are registered |

You can also list all phone numbers on the trunk:

```bash theme={"system"}
curl -X GET https://api.bolna.ai/sip-trunks/trunks/<trunk-id>/numbers \
  -H "Authorization: Bearer <your-bolna-api-key>"
```

***

## Troubleshooting

### Inbound calls connect but the caller hears silence (one-way audio)

The most common cause is an SRTP mismatch between Bolna and your carrier. If the trunk has `media_encryption="sdes"` but the carrier has SRTP disabled (or vice versa), the SIP call sets up but the media path never establishes.

* Confirm SRTP is enabled on your provider's side.
* If you need a quick test, set `media_encryption_optimistic=true` -- Bolna will fall back to clear RTP if the carrier does not offer crypto in its SDP.
* If you don't need encrypted media, set `media_encryption="no"` and use UDP or TCP transport.

### `422` from create / update with `media_encryption='sdes' requires transport='transport-tls'`

SDES exchanges its keys inside SDP, so it must travel over an encrypted signaling channel. Either:

* Switch `transport` to `"transport-tls"` (and update the gateway port to `5061`), or
* Set `media_encryption` back to `"no"`.

### Outbound INVITE fails or rings forever on a particular carrier

If your carrier sends large SIP headers (long Diversion, P-Asserted-Identity, multiple Route headers), the INVITE may exceed the UDP MTU and get fragmented or dropped silently.

* Switch `transport` to `"transport-tcp"` -- this avoids UDP fragmentation. You don't need TLS for this; TCP alone is enough.

***

## Next steps

* [Set up inbound calls](https://www.bolna.ai/docs/sip-trunking/byot-inbound-calls.md) to route incoming calls to your AI agents
* [Make outbound calls](https://www.bolna.ai/docs/sip-trunking/byot-outbound-calls.md) from your SIP trunk numbers
* [Manage your trunk](https://www.bolna.ai/docs/api-reference/sip-trunks/overview) using the full SIP Trunk API


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.