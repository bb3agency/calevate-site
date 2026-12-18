# WHYB Voice Webhooks — Integration Contract

This is the contract between WHYB Voice and your systems, in both directions:

1. **Events we send you** — signed POSTs from WHYB Voice to your endpoint when a lead
   lands or a call finishes.
2. **Sending leads to us** — your forms/CRM POSTing leads into WHYB Voice for the
   instant-callback flow.

Everything below is generated against the shipping code. Where a feature exists in the
schema but nothing emits it yet, we say so.

---

## 0. Versions and what we promise (D-1047)

**One version today: `2026-12-01`.** Versions are dates. The public API (`/api/v1/**`) and
these webhooks share them.

- **Within a version, changes are additions only.** We may add an endpoint, an optional
  parameter, a field in an answer or an envelope, an event type, or a value of a field that
  lists choices. We never remove or rename a field, change its type, make a field you send
  required, or change what a permission allows. `scripts/check_public_api_snapshot.py`
  fails our build on any of these against `docs/api/public-openapi.json`, so the promise is
  checked, not hoped. Write your code to ignore fields it does not know.
- **A breaking change is a new dated version.** Your integration keeps the version it was
  built on: each API key is pinned to the version current when it was made, and a request
  can name one with the `Whyb-Version` header. An unknown version is refused (`400
  api_version_unknown`). When a second version ships, the first keeps answering in its
  own shape.
- **Every answer says its version** in the `Whyb-Version` response header.
- **Limits are in every answer**, in the IETF `RateLimit-Policy` and `RateLimit` fields
  (draft-ietf-httpapi-ratelimit-headers-11): the key's own per-minute bucket (`"per-key"`)
  and, on a call, the account's calls placed through the API today (`"calls-today"`, IST
  day). A refusal is `429` with `Retry-After`.
- **Keys** are `cvk_live_…`, sent as `Authorization: Bearer`. They work only on
  `/api/v1/`, only from a server (a request carrying `Origin` or a browser's
  `Sec-Fetch-Site` is refused), and never with more than their maker's own permissions.
  They expire after 90 days unless renewed.

`api_version` on every webhook envelope (§1.2) carries the same date.

---

## 1. Events we send you

### 1.1 Event types

| Event                | Fires when                                                                 | Status |
| -------------------- | -------------------------------------------------------------------------- | ------ |
| `lead.created`       | A lead lands: via your ingest webhook, in the same transaction as the lead row and before any call is attempted; or from a call, when the call's number is not yet a lead of that agent, once the call has been filed (its `status` is the one the call moved it to). A later call or form from the same number is a `lead.updated`, never a second `lead.created`. | Live |
| `call.completed`     | The post-call pipeline finishes for a call whose final status is `completed` (summary and extraction already exist when you hear about it). Once per call. | Live |
| `call.updated`       | A call you were told about is read again and what it came to changed: its `outcome` or `business_outcome`. This happens when the first reading failed at the AI provider and the automatic retry, made up to three times within 24 hours of the call, succeeds, and when a call back booked on the call is called off. Same `data` as `call.completed`, with the values as they now stand, under a new delivery `id`. | Live |
| `call.recording_ready` | Our copy of a completed call's recording has been stored, usually a few minutes after the hangup and often AFTER `call.completed` (whose `recording_url` is therefore usually absent). Sent only to an endpoint that also opted into `include_recording_url` (§1.7), once per call per endpoint. Not available for a Google Sheet: the link it carries expires within minutes. | Live |
| `lead.updated`       | A lead's status, name or owner actually changes: an edit in the dashboard (one event per lead per edit, and nothing at all for a re-save that moved no field), or a call that moves the lead's status up (contacted, interested, hot). In the same transaction as the change. | Live |
| `campaign.completed` | An outbound campaign has nothing left to dial and reaches its terminal `completed` status — in the same transaction as that status write. A campaign that REPEATS does not fire this at the end of each run: it is not finished, it is waiting for its next occurrence. | Live |
| `call.not_connected` | We could not reach the person. Either an outbound call ended unanswered, busy, at voicemail or failed (`reason` is that status), once per call; or the dial rules would not ring a campaign contact: `reason: "refused"` when the contact is finished with for good (do-not-call, no consent, erased), `reason: "deferred"` with `opens_at` when the contact waits until a stated time (the per-person daily cap, the campaign's recent-call skip). A refusal that clears within minutes (outside calling hours, a spend cap, a pause) is not sent, and neither is a dial that was never placed (every line in use, our account refused). Never for a test call. | Live |
| `call.inbound_missed` | A call to one of your numbers never connected (no answer, busy, voicemail, failed). Once per call. `call_back` names the Follow-up that will ring the caller back when one is switched on for that line, else `null`. Never for a test call. | Live |
| `campaign.status_changed` | A campaign started, paused, resumed, was stopped, completed, or finished one run of a repeating schedule — in the same transaction as the status write. A paused campaign says why: `owner`, `spend_cap`, `out_of_credit`, `complaint_spike`, `maintenance` or `protection` (our safeguard after a run of broken calls). | Live |
| `lead.consent_changed` | A consent record was written for a number: a call-back, marketing or messaging permission granted, declined or withdrawn (a form opt-in, a portal enquiry, a caller saying "stop calling"). Consent to RECORD a call is not sent: it is written on most calls and says nothing about contacting the person again. | Live |
| `dnc.added` | A number went onto your account's do-not-call list (your upload, a caller's spoken opt-out, a staff entry). Once per number. | Live |

All eleven fire. `GET /v1/integrations/events` returns the list you may subscribe to.

### 1.2 The envelope

Every delivery is one JSON object with the same top-level keys, regardless of event
type: the six below, `event_id` (see the second point after the example), and `"test":
true` on a test delivery only (§1.5):

```json
{
  "id": "0198c9a4-3f0e-7d21-9b4a-8c2e51d0af37",
  "api_version": "2026-12-01",
  "event": "lead.created",
  "account_id": "0198c2b1-77aa-7b90-8d13-402f9e6c1b55",
  "created_at": "2026-08-11T09:14:03.512345+00:00",
  "data": {
    "lead_id": "0198c9a4-3ef1-7c02-a5d6-1f7b30c88e21",
    "phone": "[redacted]",
    "name": "Ravi Kumar",
    "source": "webhook",
    "status": "new"
  }
}
```

- **`id` is the delivery id, not the object id.** If we retry, the retry carries the
  *same* `id`. Deduplicate on `id` and you deduplicate retries — while two genuine
  updates to the same lead keep distinct ids and both get through. Do not deduplicate
  on `data.lead_id`.
- **`api_version` is the dated version of this shape** (§0). Within a version keys are only
  added, so ignore keys you do not know.
- **`event_id` is the event's id**, the same on every endpoint the event is sent to and
  the `id` the events feed serves it under (§1.8). Use it when you take the same events
  by webhook and by the feed, or at two endpoints. Absent only on a delivery queued before
  28 Nov 2026.
- **`phone` is masked by default** — the literal string `"[redacted]"`. Receiving the
  raw E.164 number is a per-endpoint opt-in you make explicitly with us; it is recorded
  in your endpoint config, not assumed. You can switch it off yourself (Integrations,
  "Change what is sent", or `PATCH /v1/integrations/endpoints/{id}` with
  `"include_raw_phone": false`); from then on every delivery to that endpoint carries the
  masked number, retries and resends of events queued earlier included.
- **`created_at` is when the event happened, not when we posted it.** UTC, ISO-8601, and
  identical on every retry of the same `id`. Order by it if your system applies
  last-write-wins to a lead: deliveries can arrive out of order — a retried event is
  posted minutes after the edit that caused it, and an unrelated later edit may reach you
  first — and this is the field that tells you which one is newer.

A `lead.updated` envelope carries the same `data` keys as `lead.created`, with the values
as they stand AFTER the edit.

A `call.completed` envelope carries in `data`: `call_id`, `lead_id` (may be null),
`direction`, `duration_s`, `outcome`, `sentiment`, `summary`, `business_outcome` and
`business_outcome_label`. `outcome` is what happened on the call, the same for every
business (`missed`, `call_back_booked`, `transferred`, …); `business_outcome` is the key of
the agent's own outcome for your business that the call came to (for example
`wants_to_buy`), and `business_outcome_label` its name as it read when the call was sorted.
Both are null when the call came to none of the agent's own outcomes. On a Google Sheet,
`call.completed` keeps its original seven default columns so a sheet connected before the
two outcome fields existed stays aligned; add them through the endpoint's `columns` mapping.
`call.updated` writes all nine by default.

**Captured details (`fields`).** `call.completed` and `call.updated` can also carry `fields`:
the details the agent captured on the call, keyed by that agent's own lead fields (for
example `{"party_size": 8, "occasion": "Birthday"}` for a restaurant, `{"crop": "cotton"}`
for an agri business), empty answers left out and text answers masked the way the summary
is. They are your customer's answers, so they go only to an endpoint that asked for them:
`include_captured_fields` in its mapping, or a Sheets column, webhook rename or LeadSquared
attribute that names one as `fields.<key>` (a Sheets column `fields.party_size`, a
LeadSquared attribute `mx_Crop` filled from `fields.crop`). Any other endpoint receives the
payload without `fields`, as before. By default the
summary — never the transcript — is what leaves on a webhook. Three **per-endpoint
opt-ins** add more to `call.completed`, and only to the endpoint that asked (§1.7):

- `recording_url` — present only if the endpoint opted into `include_recording_url` **and**
  a recording exists. A **signed, short-lived link** to our copy of the audio (never the
  audio bytes). It expires within minutes — fetch it as soon as you receive the delivery,
  and do not store the URL. If the call has no recording (never made, erased, or aged out
  under retention), the field is **omitted**, not sent as `null`.
- `transcript` — present only if the endpoint opted into `include_transcript`. The
  **redacted** transcript: a JSON array of turns, each `{ "speaker", "text", "lang",
  "start_ms", "play_from_ms", "start_approximate" }`, in call order, with personal details
  (numbers, IDs, OTPs) masked — the same text a dashboard reader with `calls:read` sees.
  Times are milliseconds from when the call was answered, as the dashboard shows them.
  **`start_ms` may be `null`**: the voice platform records a caller's line only once the
  caller has finished, so nothing says where that line began, and we do not guess.
  `play_from_ms` is where to play the recording from to hear the line (for a line with no
  start, the start of the line before it); it is `null` only when the line has no time at
  all. `start_approximate` is `true` when the time is the platform's estimate rather than a
  point measured in the audio.
- `raw_transcript` — present only if the endpoint opted into `include_raw_transcript`. The
  **unredacted** transcript, same array shape as `transcript`. This is your customer's
  personal data in the clear, so it is gated harder — see §1.7.

A `call.updated` envelope carries the same `data` keys as `call.completed`, with the values
as they stand after the call was read again, and none of the three opt-in fields. Join it
to the `call.completed` you already have on `call_id`, and order the two by `created_at`.
It is never a second `call.completed`: that event already reached you under its own `id`.

A `call.recording_ready` envelope carries in `data`: `call_id`, `lead_id` (may be null:
the lead may not be resolved yet when the recording lands; join on `call_id` with the
`call.completed` you receive for the same call), `duration_s` (the call's, in seconds) and
`recording_url` — the same signed, short-lived link to our copy as on `call.completed`,
signed when each delivery is made. No phone number. If the recording is erased, or the
endpoint's `include_recording_url` is switched off, after the event was queued, the
delivery is recorded `skipped` with the reason (`recording_unavailable` or
`recording_opt_in_withdrawn`) and nothing is posted.

A `campaign.completed` envelope carries in `data`: `campaign_id`, `name` (the campaign's,
not a person's), `contacts_total`, `contacts_reached` and `completed_at`. **It is the one
event that carries no personal data at all** — aggregates only, no per-contact roster —
which is also why it is the one event whose delivered body we do not retain a copy of:
there is no data subject in it for a deletion request to find. `contacts_reached` counts
the contacts a call actually connected to, not the contacts dialled.

The five failure-state and compliance events carry a `phone` masked like a lead's
(`"[redacted]"` unless your endpoint receives full numbers). Their `data`:

- `call.not_connected`: `call_id` (null for a dial that was refused before it rang),
  `lead_id` (may be null), `phone`, `campaign_id` (may be null), `reason` (`no_answer`,
  `busy`, `voicemail`, `failed`, `refused` or `deferred`), `rule` (the dial rule behind a
  `refused` or `deferred`, e.g. `dnc`, `no_consent`, `person_contact_pacing`,
  `recently_called`; else null), `opens_at` (when a `deferred` person can be rung; else
  null) and `occurred_at`.
- `call.inbound_missed`: `call_id`, `lead_id` (may be null), `phone` (the caller),
  `inbound_line_id`, `status` (the call's), `call_back` (`{"follow_up_id": …}` or null) and
  `occurred_at`.
- `campaign.status_changed`: `campaign_id`, `name` (the campaign's), `status` (as it now
  stands), `change` (`started`, `paused`, `resumed`, `stopped`, `completed` or
  `run_finished`), `reason` and `changed_at`. No personal data, so no copy of its body is
  kept, as for `campaign.completed`.
- `lead.consent_changed`: `lead_id` (the most recent lead with that number, or null),
  `phone`, `purpose` (`callback`, `marketing` or `messaging`), `status` (`granted`,
  `declined` or `withdrawn`), `source`, `call_id` (may be null), `expires_at` (may be null)
  and `recorded_at`.
- `dnc.added`: `phone`, `lead_id` (may be null), `source` and `added_at`.

An optional per-endpoint field mapping can rename our `data` keys to yours (e.g.
`lead_id` → `LeadRef`). When a mapping is configured, **only mapped fields are sent**,
and a mapped field absent from a given event is omitted rather than sent as `null`.
Ask us to set this up if your CRM needs fixed column names.

### 1.3 Headers on every delivery

| Header                 | Value |
| ---------------------- | ----- |
| `Content-Type`         | `application/json` |
| `X-Whyb-Signature` | `t={timestamp},v1={hmac_hex}`, with a second `,v1={hmac_hex}` during a secret rotation — see §1.4 and §1.6 |
| `X-Whyb-Timestamp` | Unix seconds, same value as `t` in the signature |
| `X-Whyb-Event`     | The event type, e.g. `lead.created` |
| `X-Whyb-Delivery`  | The delivery id (same as the envelope `id`) |
| `User-Agent`           | `Whyb-Webhooks/1` |

The four `X-Whyb-*` headers are also sent as `X-Calevate-Signature`, `X-Calevate-Timestamp`,
`X-Calevate-Event` and `X-Calevate-Delivery`, with the same values, for receivers built before
the product was renamed. Those copies will stop; read the `X-Whyb-*` names.

### 1.4 Verifying the signature

The signature is HMAC-SHA256, keyed with your endpoint's secret, over the string
`"{timestamp}.{body}"` — the Unix timestamp, a literal dot, then the **raw request body
bytes exactly as received**. Do not re-serialize the JSON before verifying (we send it
compact, with no spaces after separators).

```python
import hashlib, hmac, time


def verify(secret: str, signature_header: str, raw_body: bytes) -> bool:
    pairs = [p.split("=", 1) for p in signature_header.split(",") if "=" in p]
    timestamps = [value for key, value in pairs if key == "t"]
    signatures = [value for key, value in pairs if key == "v1"]
    if len(timestamps) != 1 or not signatures:
        return False
    ts = timestamps[0]
    if abs(int(time.time()) - int(ts)) > 300:  # reject > 5 min skew
        return False
    signed = ts.encode() + b"." + raw_body
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest().encode()
    # Constant-time, and on bytes: a str holding a non-ASCII character raises. Accept the
    # delivery when ANY v1 matches: during a rotation there is one per secret (§1.6).
    return any([hmac.compare_digest(expected, s.encode()) for s in signatures])
```

Four rules that matter:

- **Accept any matching `v1`.** Outside a rotation there is exactly one; during one there
  are two, the new secret's first, so a receiver holding either secret keeps verifying.

- **Reject timestamps older or newer than 300 seconds.** The timestamp is inside the
  signed string, so an attacker cannot move a captured signature onto a fresh timestamp.
- **Compare in constant time** (`hmac.compare_digest` or your language's equivalent),
  never with `==`.
- Retries are **re-signed with a fresh timestamp** at send time, so the 5-minute window
  never rejects a legitimate retry.

### 1.5 Delivery rules

- **Only a 2xx response counts as delivered.** **Redirects are not followed**: we will
  not chase a signed body to a host you did not register, so a 3xx is a failure.
- **Timeout is 10 seconds** per attempt. Respond fast and process async on your side.
- **Retry schedule: 8 attempts over about 27½ hours.** After a failed attempt we wait
  **5 seconds, then 5 minutes, 30 minutes, 2 hours, 5 hours, 10 hours and 10 hours**
  (the first six steps of the Standard Webhooks recommended schedule). While it waits the
  delivery shows as `retrying` with its `next_attempt_at`; the wait is kept in our
  database, so a restart on our side loses none of them. After the 8th failed attempt the
  delivery is marked `failed`, we stop, and our on-call is alerted that your integration
  is broken. A Google Sheets destination keeps a shorter schedule: 3 attempts, 30 seconds
  then 2 minutes apart.
- **Send again.** A `failed` delivery can be sent once more from the Integrations screen,
  or with `POST /v1/integrations/deliveries/{id}/resend` (`202`): same envelope `id`, same
  body, same `created_at`, so a receiver that already processed it deduplicates it. `409
  delivery_not_failed` if it is not failed; `422` if its destination was deactivated or we
  no longer hold its body (kept 90 days, destroyed by an erasure request).
  `GET /v1/integrations/deliveries` says which ones can be (`resendable`).
- **Not every failure is retried, and that is deliberate.** A timeout, a connection or
  TLS failure, a 5xx, a 408, a 425 or a 429 gets the full ladder. **Any other 4xx stops
  immediately** and is recorded as rejected with your status code: a 401, 404 or 422 is
  your endpoint telling us the request itself is wrong, and repeating it three times
  would only delay that verdict and treble the load on a host that is already unhappy.
  If you want a delivery retried, do not answer 4xx — answer 429 or 503.
- Design for **at-least-once**: dedupe on the envelope's `id` (§1.2), which stays the
  same across retries.
- **One forensic row per delivery** (not per attempt): retries update the same row's
  attempt count and status. `GET /v1/integrations/deliveries` shows the last 50 (up to
  `?limit=200`) with `status` (`delivered` / `retrying` / `failed` / `skipped`),
  `attempts`, `first_at`, `last_at`, `next_attempt_at` and `resendable` — so "did it
  reach my CRM?" needs no support ticket.
- An event queued for an endpoint you deactivated before it was sent is recorded as
  `skipped`, not retried.
- **Paused after three days of failures, nothing dropped.** When every delivery to an
  endpoint since it last accepted one has failed, the first of those failures is at least
  72 hours old, the latest within the last day and they span at least 12 hours, we pause
  the endpoint (`paused_at` and `failing_since` on `GET /v1/integrations/endpoints`). It is
  not deactivated: new deliveries for it are kept with status `held`. We email the
  account's owners and billing address once per pause and post a notice to the bell.
  `POST /v1/integrations/endpoints/{id}/resume` (or Resume on the Integrations screen)
  sends every held delivery, and every delivery that failed since `failing_since`, oldest
  first, each under its own envelope `id`; it answers `{"resumed", "replayed"}` and is
  idempotent. Test deliveries never count toward a pause.
- **Test delivery.** `POST /v1/integrations/endpoints/{id}/test` with an optional
  `{"event": "lead.created"}` (default: the endpoint's first subscription) answers `202`
  with a `delivery_id` and sends one signed delivery in that event's `data` shape with
  made-up values and `"test": true` in the envelope. It is tried once, never retried and
  never resendable, and it shows in the delivery log with `is_test: true`. It works while
  the endpoint is paused, so you can check a fix before Resume. Webhook endpoints only
  (`422 endpoint_test_webhook_only` for a Google Sheet or LeadSquared).
- **Filters.** `GET /v1/integrations/deliveries?endpoint_id=&status=&event=` narrows the
  log to one endpoint, one status (`delivered`, `retrying`, `failed`, `skipped`, `held`) or
  one event; each row also names its `endpoint_id`.

### 1.6 Managing endpoints and rotating a secret

- `POST /v1/integrations/endpoints` with `{"url": "https://…", "events": ["lead.created"]}`
  registers an endpoint (http(s) URLs only, at least one event) and returns the signing
  secret **exactly once**, in that response. Store it in your secrets manager
  immediately — no later API call ever returns it again. The body also accepts the three
  `call.completed` opt-ins (§1.7), all defaulting to `false`:
  `include_recording_url`, `include_transcript`, `include_raw_transcript`. The response and
  `GET /v1/integrations/endpoints` echo all three so you can confirm what an endpoint is
  set to receive. Subscribing to `call.recording_ready` requires
  `include_recording_url: true` in the same request, or it is refused with
  `422 recording_ready_requires_recording_url`: the event exists to carry that link.
  Registering an endpoint asks for a code entered for that act (D-730), because it starts
  the account's lead data leaving WHYB Voice: `POST /v1/auth/client/step-up` emails a code,
  `POST /v1/auth/client/step-up/verify` takes it with `"action": "create_endpoint:<account
  slug>"`, and the create is sent again with `X-Confirm-Action` naming the same action.
  Without it the answer is `reauthentication_required`, whose `remediation` names the
  action.
- **`"events": ["*"]` is every event that exists when you save the endpoint**, expanded
  to the list then (without `call.recording_ready` unless `include_recording_url` is on).
  An event we add later is not sent to it, because your receiver has never seen its shape,
  unless you also send `"auto_subscribe_new_events": true`, which is accepted only with
  `["*"]` and only for a webhook. On a `PATCH`, leaving it out keeps it while `events`
  stays `["*"]`.
- **An API key with the `webhooks:manage` scope** can create endpoints through `/api/v1`
  (`managed_by_api_key: true` on the list). Such an endpoint carries no recording link and
  no transcript and cannot subscribe to `call.recording_ready`: switching any of those on is
  a person's act, with the emailed code. A key can remove only an endpoint a key created.
- `PATCH /v1/integrations/endpoints/{id}` replaces an active endpoint's `events` and its
  three opt-ins. The address cannot be changed: a new destination is a new endpoint.
  Changing events or switching an opt-in off needs no code; switching the recording link
  or a transcript ON asks for a code the same way, for the action `endpoint_opt_in:<account
  slug>`. Refused with `endpoint_inactive` for a deactivated endpoint and
  `sheets_endpoint_events_only` when a Google Sheets destination is asked to carry a
  recording or transcript.

**Where an endpoint may live.** Your URL must resolve to an address on the public
internet and listen on port **80 or 443**. We resolve the hostname and refuse anything
that answers with a loopback, link-local, private (RFC 1918 / RFC 4193), multicast,
reserved or otherwise non-routable address, with `422 webhook_url_not_public` naming
which it was; a port other than 80 or 443 is `422 webhook_url_port_not_allowed`, and a
hostname we cannot resolve is `422 webhook_url_unresolvable`. A URL whose destination is
not the same under two standards-compliant readings of it — in practice a non-ASCII
domain name, where IDNA 2003 and IDNA 2008 disagree about what it spells — is
`422 webhook_url_ambiguous`; send the punycode (`xn--…`) form of the host instead, which
is unambiguous. If your receiver runs
inside your own network, publish it through the reverse proxy or load balancer you
already use — we cannot deliver to an address only you can reach, and a delivery
attempted into a private range is an attack against our infrastructure whoever asked
for it.

**The check is repeated at delivery, not only at registration**, so an endpoint that
was public when you registered it and later resolves to a private address stops
receiving leads: the attempt is recorded `failed` on your delivery screen with the same
reason code and is **not** retried, because the next attempt would resolve identically.
Redirects are never followed (§1.5), so moving an endpoint means registering the new
URL, not returning a `3xx` from the old one.
- `GET /v1/integrations/endpoints` shows each endpoint with a `secret_fingerprint`
  (first 8 hex characters of the secret's SHA-256) so you can confirm *which* secret
  you hold without anyone re-displaying it.
- `DELETE /v1/integrations/endpoints/{id}` **deactivates** the endpoint — it is kept,
  not deleted, so its delivery history stays readable. It is idempotent (RFC 9110
  §9.2.2): deactivating an already-inactive endpoint is `204`, so a retry after a lost
  response is safe. `404` means only that no endpoint of yours has that id.

**To rotate a secret:** `POST /v1/integrations/endpoints/{id}/rotate-secret` (or "New
signing secret" on the Integrations screen) issues a new secret, returned once. For the
next `grace_minutes` (default and maximum 1440, one day) every delivery carries **two**
`v1` signatures, the new secret's first and the old one's second, so a receiver that
accepts any matching `v1` (§1.4) keeps verifying while you deploy the new secret;
`previous_secret_expires_at` in the response and on `GET /v1/integrations/endpoints` says
when the old one stops signing. Send `grace_minutes: 0` to stop the old secret signing at
once, which is what a leaked secret needs. The endpoint, its id, its deliveries and their
ids are unchanged. A Google Sheets destination has no signing secret (`422
endpoint_secret_not_rotatable`); deactivating an endpoint ends its rotation window.

### 1.7 Getting the recording and transcript on `call.completed`

By default a `call.completed` webhook carries the summary and the outcome, not the
transcript and not the recording — the transcript is the most sensitive thing we hold. If
your system needs more, you opt in **per endpoint**, at registration, with three booleans
on `POST /v1/integrations/endpoints` (all default `false`):

| Field                    | Adds to `call.completed.data`                | Gate |
| ------------------------ | -------------------------------------------- | ---- |
| `include_recording_url`  | `recording_url` — a signed, short-TTL link to our copy of the audio, omitted when there is no recording | `org:manage` |
| `include_transcript`     | `transcript` — the REDACTED transcript, as an array of turns | `org:manage` |
| `include_raw_transcript` | `raw_transcript` — the UNREDACTED transcript, same array shape | `org:manage` **and** `calls:read_raw` |

Three rules govern them:

- **The recording link is short-lived and is not the audio.** It points at our own copy
  and expires within minutes. Fetch it as soon as the delivery arrives; do not store the
  URL. It is omitted entirely for a call that has no recording. Because the recording
  usually lands after `call.completed` is sent, subscribe to `call.recording_ready` as
  well if you need the link reliably: it is sent once our copy exists, with this same
  opt-in.
- **`include_raw_transcript` is a SECOND opt-in on top of `include_transcript`**, not a
  standalone one — the request is refused (`raw_transcript_requires_transcript`) if you
  ask for raw without redacted. The unredacted transcript contains every phone number, ID
  and OTP spoken on the call, in the clear, so it also requires the same permission as
  reading a raw transcript in the dashboard (`calls:read_raw`); a caller without it is
  refused. And **every delivery that carries a raw transcript is written to your audit
  log** — the same control that governs reading a raw transcript or a delivered payload on
  screen (hard rule 5).
- **These do not change the retained delivery body or its gating.** As with any delivery,
  we keep a copy of what we sent (§1.5 / the payload view), still behind `calls:read_raw`
  and still audited on read. Opting in widens what your endpoint receives, not who may
  read the forensic copy.

### 1.8 The events feed: pull instead of push

If your system cannot accept a webhook (it sits behind a firewall), read the same events
by pulling them with an API key holding `events:read`, under `/api/v1`:

- `GET /api/v1/events?after=<event_id>&type=<event>&limit=` — events after a known one,
  oldest first, up to 100 per page; `next_after` in the answer is the `after` for the next
  page. Without `after`, from the oldest event still kept.
  A key limited to certain agents reads only those agents' events, and cannot add or
  remove destinations.
- `GET /api/v1/events/next?type=&limit=` — the events after this key's own cursor.
  Reading does not move the cursor; `POST /api/v1/events/next/ack` with
  `{"event_id": …}` moves it to that event, forward only (an older ack changes nothing).
  Acknowledge what you processed and you read every event once, even across restarts.
- Each item is the webhook envelope (§1.2) with `id` equal to `event_id`, so an event you
  also received by webhook has the same `event_id` in both. The phone is masked unless the
  key may read full numbers; transcripts and recording links are never in the feed.
- Events are kept **30 days**, and a person's are removed by an erasure request. An
  unknown `after` or `ack` (older than 30 days, erased, or not your account's) is `404
  feed_event_unknown`.
- An event appears once every transaction that began before it has finished, normally
  within a second. That ordering is what lets a cursor never skip an event.

---

## 2. Sending leads to us

### 2.1 The ingest endpoint

```
POST https://api.whybvoice.com/hooks/v1/ingest/{webhook_id}
X-Ingest-Secret: <your lead-source secret>
Content-Type: application/json

{"full_name": "Ravi Kumar", "phone_number": "9876543210", "may_call": "yes"}
```

- `{webhook_id}` is the UUID we issue when your lead source is created.
- Authentication is the **`X-Ingest-Secret` header**, compared in constant time. No
  session, no OAuth — this endpoint is for machines.
- The body must be a **JSON object**. Non-JSON bodies are rejected with 422
  (`ingest_not_json`). Form-encoded bodies are not accepted.

On success you get **202 Accepted**:

```json
{"status": "accepted", "lead_id": "0198…", "dispatched": true}
```

`dispatched: false` plus a `"blocked"` field means the lead was **saved but not
called** — see consent and compliance below.

### 2.2 Field mapping

Each lead source carries a mapping from your field names to ours, e.g.
`{"phone": "phone_number", "name": "full_name"}` (ours → yours). When a mapping is
configured, **only mapped fields survive** into the lead; unmapped keys are dropped —
unknown data from an external party does not land in a lead row. With no mapping, your
payload is taken as-is and we look for `phone` / `phone_number` and `name`. The mapping
can be replaced later (`PUT /v1/lead-sources/{id}/mapping`, checked as at creation); leads
already received keep what they were saved with.

The phone is normalized to E.164. Bare 10-digit Indian mobiles (starting 6–9) get
`+91`; anything we cannot confidently normalize is rejected with 422
(`ingest_no_phone`) rather than dialled on a guess.

### 2.3 Consent (`consent_field`)

If your lead source names a `consent_field` (e.g. `may_call`), the payload must affirm
it: the value, trimmed and lowercased, must be one of `true`, `yes`, `1`, `on`.
Anything else — including the field being absent — means **the lead is saved but the
call is refused**, and the response says so:

```json
{"status": "accepted", "lead_id": "0198…", "dispatched": false, "blocked": "no_form_consent"}
```

This is deliberate: your form asserting permission to call is a compliance fact we
record, not one we assume.

### 2.4 Retries and duplicates

Form vendors and Zapier retry on timeouts. We deduplicate on a hash of the JSON body
(key order does not matter) per lead source: an identical retried submission returns
`{"status": "duplicate"}` with 202, and the customer's phone rings **once**. A payload
that differs in any field value is a new submission.

### 2.5 Error responses

Errors are RFC-9457 `application/problem+json`. A wrong or missing `X-Ingest-Secret`:

```json
{
  "type": "https://whybvoice.com/problems/unauthorized",
  "title": "Unauthorized",
  "status": 401,
  "detail": "This lead source rejected the credentials.",
  "kind": "auth",
  "retryable": false,
  "instance": "/hooks/v1/ingest/0198c2b1-77aa-7b90-8d13-402f9e6c1b55",
  "trace_id": "8f3a1c…"
}
```

- **401** `unauthorized` — bad or missing `X-Ingest-Secret`.
- **404** `not_found` — unknown **or deactivated** webhook id (deliberately
  indistinguishable to a probing sender).
- **422** `ingest_not_json` (body is not JSON), `ingest_no_phone` (no dialable number;
  includes a `fields` array naming `phone`), `ingest_no_agent` (no agent calls new leads
  yet — choose one in the "Call new leads" Follow-up).

`retryable` tells you whether retrying can possibly help; for all of the above it is
`false` — fix the request instead.

### 2.6 Meta Lead Ads (native)

A lead source whose `source` is `meta_lead_ads` gets a second endpoint, spoken in
Meta's own protocol rather than ours:

```
GET|POST https://api.whybvoice.com/hooks/v1/ingest/meta/{webhook_id}
```

- `POST /v1/lead-sources/{webhook_id}/meta/setup` (org-manage) returns the **callback path**,
  the **`hub.verify_token`** to paste into the Meta App Dashboard, and the field to
  subscribe the Page to (`leadgen`). The verify token is *derived* from the endpoint's
  app secret, so it is per-endpoint and rotates with the secret; we never store a
  second one.
- **Subscription handshake**: Meta GETs the URL with `hub.mode=subscribe`,
  `hub.verify_token` and `hub.challenge`. We echo the challenge as `text/plain` with
  200 when both match, and answer **403** otherwise. Nothing is written either way.
- **Authenticity**: every POST must carry `X-Hub-Signature-256: sha256=<hex>` — the
  HMAC-SHA256 of the **raw body bytes**, keyed with your **Meta App Secret** (which is
  what `secret_ref` holds for this source; it is *not* the verify token and *not* a
  Page access token). Verified before the body is parsed, compared in constant time.
  A missing or wrong signature is **401** and writes nothing at all.
- **Duplicates and order**: Meta retries with backoff for hours and guarantees no
  ordering, so we deduplicate on the **`leadgen_id`** — one lead, one unit of work —
  not on the delivery body. A re-batched retry is still a duplicate; a genuinely new
  lead sharing the delivery is still processed.
- **Consent**: a lead-ad fill is not permission to be telephoned. Unless the source's
  mapping names a `consent_field` that the form's own answers affirm, the lead is
  saved and the call is refused (`no_consent_field_configured` / `no_form_consent`).

**What is not built, and will not be pretended:** the webhook is a change notification
and carries no answers. Fetching them is `GET /{leadgen_id}?fields=field_data` with a
Page access token holding `leads_retrieval`, and this deployment has no Meta app
credentials. So a verified delivery is acknowledged (200 — a permanent refusal must not
make Meta retry for 36 hours and then unsubscribe your Page), recorded against its
`leadgen_id` with the reason `meta_lead_retrieval_unavailable` (or
`meta_page_token_not_configured` where an adapter exists and your source has no token
yet), and shown in `GET /v1/lead-sources/activity` as **rejected** with
`recoverable: true`.

**It is not lost, and it stays recoverable after Meta gives up.** Meta redelivers for
about 36 hours and then unsubscribes the Page; while it is still redelivering, attaching
the credential is enough — the recorded refusal is re-claimable and the next redelivery
lands the lead. After that window, `POST /v1/lead-sources/{webhook_id}/meta/redrive`
(`org:manage`, audited) re-runs those recorded refusals for that source through the same
path a live delivery takes, compliance gate included. It answers counts:
`candidates`, `accepted`, `duplicate`, `refused`, `deferred` — where `deferred` means we
could not reach Meta just now and those leads are still waiting, so press it again.

A lead is called only within thirty minutes of the person sending the form, measured from
Meta's `created_time` (for a recovered lead, from when Meta first told us). One that reaches
us later is saved and not called, with the rule `outside_transactional_window`, and the
consent on file counts from when they gave it.

### 2.7 IndiaMART, property portals and LeadSquared (push addresses)

These senders post to an address and cannot add a header, so their source (kinds
`indiamart`, `99acres`, `magicbricks`, `housing`, `leadsquared`) gets ONE address with the
secret in it, shown once when the source is created (or when a new one is issued):

```
POST /hooks/v1/ingest/push/{webhook_id}?token=<secret>
```

- **Body**: JSON or `application/x-www-form-urlencoded`. IndiaMART's envelope
  (`RESPONSE`) and LeadSquared's (`Current`, else `After`) are unwrapped for you. The
  `X-Ingest-Secret` header is accepted as well as the `token`.
- **Fields**: each kind starts on a preset mapping (IndiaMART's `SENDER_MOBILE`,
  `SENDER_NAME`, `QUERY_MESSAGE`, …; LeadSquared's `Phone`, `FirstName`, `DoNotCall`, …).
  99acres, MagicBricks and Housing.com publish no format, so ask the account manager to
  send `name`, `phone`, `email`, `city`, `project`, `message` and `lead_id`, or change the
  mapping to what they send.
- **Answer**: always `200` with counts (`received`, `accepted`, `duplicate`, `refused`)
  once the token is right, including for leads we cannot use, which appear in the delivery
  log with the reason. IndiaMART switches a push off after 48 hours of other answers.
- **Duplicates**: deduplicated on the sender's own id (`UNIQUE_QUERY_ID`, `ProspectID`,
  `lead_id`), so a retry is one lead and one call.
- **Calls**: a portal enquiry addressed to you is called and recorded as your permission
  to call for seven days from the enquiry. A bought lead or catalogue view (IndiaMART
  `QUERY_TYPE` `B`/`BIZ`), an enquiry more than seven days old, and a LeadSquared lead
  marked Do Not Call are saved and not called.

The other direction, writing leads and call results INTO LeadSquared, is a destination:
`POST /v1/integrations/endpoints/leadsquared` with the API host, access key and secret key
(sealed, never returned) and the events.

### 2.8 Dry-run tester

```
POST /v1/lead-sources/{webhook_id}/test
{"payload": {"full_name": "Test", "phone_number": "9876543210", "may_call": "yes"}}
```

This runs your sample through the **real** decision chain — field mapping, phone
normalization, consent check, and the live compliance/DNC gate — and reports each step,
**without writing a lead, claiming a dedupe slot, or placing a call**:

```json
{"would_call": true, "steps": [{"step": "field_mapping", "ok": true, "…": "…"}]}
```

It requires a signed-in user with org-manage rights (it lives on the dashboard API, not
the machine surface). `GET /v1/lead-sources/activity` shows every real inbound delivery
as accepted / deduplicated / rejected, with per-source duplicate counts.
