# Client in-call actions (D-700)

What a client's agent does in the client's own systems during a call: know the caller, find
free times and book, send a WhatsApp or a payment link, save the caller to their CRM or
sheet, call their own API. Built in `apps/api/actions/`; synced to the engine agent by
`apps/api/reliability/engine_actions.py`; reached mid-call through
`POST /v1/worker/engine-actions/{engine}/client/{name}`, which ends in
`actions/in_call.run_in_call_action`.

## Before the first client uses one

1. OPERATIONS gates A-1..A-3: the Google, Zoho and HubSpot apps registered and their three
   settings each saved in the ops console. Until then each connect button reads "Not
   available yet" and nothing else breaks.
2. Google Sheets (D-703): OPERATIONS gate G-2 — the Sheets and Picker APIs enabled, the
   `drive.file` scope added, a website-restricted picker key and the project number saved.
   Each client then connects Google Sheets on their own Google account and picks each
   spreadsheet in Google's picker; nothing is shared by hand.
3. `ENGINE_ACTIONS_BASE_URL` is the API's public https address (the same one our four
   platform actions use).
4. Run gate A-7: one client action, end to end, on a real call.

Caller lookup: on calls the agent places it runs before the phone rings (`actions/pre_dial.py`); on calls that come in it is the agent's first action after its greeting (gate A-11).

## A client says "the agent said it can't do that"

1. Integrations → Connected accounts → **Test** on the account the action uses. When the
   account refused us, the row says **Needs reconnecting** and its one button is
   **Reconnect**: signing in again renews that same connection, so every action using it
   works again with nothing to set up. A key is replaced with **Replace**.
2. Agent → Actions → the action → **Runs**. The outcome of every run is listed: `Account not
   connected`, `Account refused the connection`, `Caller has not agreed to WhatsApp`, `Took
   too long` and so on.
3. Needs-attention shows "Action needs a connection" for an action whose connection is
   gone or whose latest run failed on it.
4. `Caller has not agreed to WhatsApp` is the law working: the caller has no messaging
   consent on file (`/c/<slug>/messaging-consent`). Not a fault.
5. `Calendar was busy, try again`: two calls booked the same calendar within a second or
   two. Each booking holds the calendar while it reads free times and writes the event
   (`execution._lease`), so the second waits up to two seconds and then tells the agent to
   ask again. Repeated, it means Redis keys `actions:lease:*` are not expiring.
6. A booking asked for twice on one call is made once: its event id comes from the call,
   the action and the slot (`calendar.booking_event_id`), and the second ask finds it.

## Zoho CRM and HubSpot: what a push and a lookup do

- The caller is found by number in every spelling a person types (`+91…`, `91…`, `0…`, ten
  digits, with spaces or a dash), in Zoho's `Phone` or `Mobile` and HubSpot's `phone` or
  `mobilephone` (`actions/crm.py`).
- A push updates the record found (the most recently changed one, when several match) with
  only the fields the client mapped, or adds one; then, after the call, it adds a note with
  the call's redacted summary. A note that fails leaves the record saved; the run's result
  carries `note: not_added`.
- A lookup with several matches under different names gives the agent no name.
- An access token the CRM refuses mid-action is renewed once; a second refusal (or a 403,
  a missing scope) is `Account refused the connection`, which asks the client to reconnect.
  A busy CRM (429, Zoho's `TOO_MANY_REQUESTS`, a token endpoint over its rate) is retried
  by the background job and never asks the client to reconnect.
- Connections made before the notes scope was added hold the old scopes: their notes fail
  until the owner presses **Reconnect** once.

## Zoho CRM: founder steps to go live

1. Zoho API console (`https://api-console.zoho.in`) → the server-based client **WHYB
   Voice** → Client Secret. Copy it, and in the ops console → Integrations → CRM save it
   as the Zoho client secret. Type it yourself; never paste it into a chat.
2. Same screen: check **Authorized Redirect URIs** is exactly
   `https://app.whybvoice.com/oauth/callback/zoho`, and the ops console's **Zoho CRM OAuth
   redirect URL** is the same address.
3. **Settings → Multi DC**: US is on. Zoho's multi-DC page says the secret "differs from
   one DC to another" for web-based clients and says nothing for server-based ones. Open
   the US entry: if it shows a different secret, tell us — we hold one secret, so until a
   per-data-centre secret is added only India-DC Zoho accounts can connect. The same page
   says multi-DC authorization should start at `https://accounts.zoho.com`; the ops console
   setting **Zoho accounts server** is `https://accounts.zoho.in` today. Leave it until the
   first US-DC client tries; if their sign-in fails, switch it to `https://accounts.zoho.com`
   and test an India-DC account again.
4. The scopes the consent page asks for are in `oauth.ZOHO_SCOPES`; nothing to set in Zoho.
5. On a test account: Integrations → Zoho CRM → **Connect Zoho CRM** → allow → **Test**
   ("connected and we can read it"). Add a "Save to CRM" action on a test agent, call it,
   and check in Zoho that the lead was added with a note of the call; call again and check
   it was updated, not duplicated. Add a "Know the caller" lookup and check the agent
   greets you by the lead's name. Then **Disconnect**: Zoho → My Account → Connected Apps
   no longer lists WHYB Voice.

## HubSpot: founder steps to go live

`runbooks/hubspot-app.md`.

## The agent never uses a new action

1. Is the master switch on and the action on? Only the owner can switch either on.
2. Is the agent live? A switched-on action reaches a live agent at once; a draft agent gets
   it when it is published.
3. More than four actions on one agent are refused by name (`client_actions_over_limit`,
   gate A-6).
4. The alarm `client_actions_not_synced` means the engine agent could not be updated; the drift
   sweep retries. Republishing the agent converges it at once.

## Disconnecting, archiving, closing

Disconnecting an account re-syncs every agent using it, so its actions leave the live
agents in the same request, and asks Google, Zoho or HubSpot to revoke our access.
Pausing or archiving an agent removes all its
actions, ours and the client's (`retire_agent_actions`). What happens at the engine when an account
closes is in `runbooks/processor-erasure.md`.

## What is never done

- No action uses WHYB Voice's own Razorpay keys: a payment link is created on the client's
  account with the client's keys, and no money touches ours.
- No WhatsApp goes to a number without the dispatch gate (DNC) and the caller's messaging
  consent, and never as free text: always an approved template.
- No SMS (WhatsApp only, founder decision; SMS needs DLT).
- Payment links do not run on a free-trial account (D-697).

## Not built yet: helpdesk tickets (Zendesk, Freshdesk)

A client who wants a support ticket opened when a caller reports a problem can do it today
without new code: send the call's lead through a signed webhook (Integrations) to Zapier,
Make or Pabbly, and let that create the ticket in Zendesk or Freshdesk. A direct helpdesk
action is deferred by the founder (9 Oct 2026) until a client asks for one; build it then
as one more action kind on the same executor (`actions/execution.py`), with the client's
own helpdesk credentials.
