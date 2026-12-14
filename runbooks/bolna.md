# Bolna (`ENGINE=bolna`), the backup engine

Production runs on our own call loop with Plivo (D-1125, `voice-worker.md`, `carriers.md`). Bolna is
the engine an operator switches to when the loop cannot carry the calls, so it is kept set up, paid and
tested: Keep it ready, below.

Bolna hosts the call. Sarvam hears, our Gemini answers, and the voice is Sarvam (Clear) or Cartesia
(Studio), all on our own keys (D-1097). Vendor facts are from
`bolna-findings/snapshots/2026-12-02/pages/docs/`, read on 2 Dec 2026. The adapter is
`apps/api/engine/bolna.py`.

**Three things to know before switching to it.**

- **Calls run on servers in the United States.** Connecting any key of ours sends a call there
  "regardless of other configuration settings" (`enterprise/indian-server-configuration.md`), and we
  connect three. Whether an Indian number may be carried that way is OPERATIONS gate E-8. Our own loop
  in Mumbai does not raise the question.
- **It has no way to delete one call** through its API (gate E-4). Our erasure job writes to its
  support for us; an operator records the answer.
- **A connected call can be ended, and a held line forwarded by the phone company, only on numbers
  of our own Plivo account.** On numbers Bolna rents the End call button is not shown, and a broken
  agent's callers are handed over by the agent itself, which a broken agent may not do.

## Set it up

1. Make an account at platform.bolna.ai. Add money: **+** beside the wallet, INR, from $10. An unpaid
   account can call only verified numbers, two at a time.
2. Settings, Developers: make an API key. In our ops console, Credentials and keys, save it as
   `bolna_api_key`, after **Test with the vendor**.
3. Save `sarvam_voice_api_key`, `gemini_api_key` and `cartesia_api_key` in our console. We put them into
   Bolna. Press **Check now** on the set-up page: **Our keys in Bolna** names which of Sarvam, Google
   and Cartesia Bolna holds as ours, read from its list of integrations (`GET /providers`,
   `api-reference/providers/get.md`), judged by the end of each key, the only part Bolna shows. With
   one missing or not ours, Bolna uses and bills its own; the hourly check puts ours back, and saving
   the key again does it at once.
4. The phone line. Either connect our Plivo or Exotel account under Integrations in Bolna
   (`carriers.md`), or let Bolna rent numbers. Set **Phone carrier Bolna uses** in our console to match.
   With Plivo, save the same Plivo account's `PLIVO_AUTH_ID` and `PLIVO_AUTH_TOKEN` in our console:
   they are what ends a connected call from the screen and forwards a held line. A different Plivo
   account there reaches none of Bolna's calls.
   An Indian number needs the business's documents approved first; see A client buys its own number.
5. Set **Simultaneous calls on the Bolna account** to the total concurrency on Bolna's Account page.
6. Set **Tell us when the Bolna wallet is low**, in dollars. It is read every hour; 0 switches it off.
   Press **Check now** on the set-up page: it shows the wallet and how many calls Bolna runs at once.
7. Record the rates (`engine-switch.md`, Price per minute). Bolna's own fee is $0.02 a minute while all three legs
   run on our keys (`frequently-asked-questions.md`). Wait a minute before the first
   call: the workers read new rates twice a minute, and a call settled before that has no cost.

## Keep it ready

Once, then whenever something below changes:

1. **Set it up** (above), steps 1 to 7: the account, its key, our three keys in Bolna, the rates.
2. **The phone line**: our Plivo account connected under Integrations in Bolna, and **Phone carrier
   Bolna uses** `plivo`, with the same account's `PLIVO_AUTH_ID` and `PLIVO_AUTH_TOKEN` (step 4). A
   number of a carrier Bolna is not connected to cannot answer an agent on Bolna (`engine-switch.md`,
   section 4).
3. **Money in the wallet**, and **Tell us when the Bolna wallet is low** above 0, so `bolna_wallet_low`
   says when it runs down.
4. **One test agent** of our own account: **Try it with one agent**, OPERATIONS §2 gates E-1 to E-3 on
   it, then **Move back** (`engine-switch.md`, section 2). Do it again after a release that changes
   `apps/api/engine/bolna*.py`.
5. **Before a release**, `uv run python scripts/walk_bolna.py` (Prove the whole path without Bolna, below).
6. **Before it carries a client's call**: Bolna's written answers on deleting one call (gate E-4) and on
   carrying Indian numbers on its United States servers (gate E-8). The public pages already list Bolna
   as the backup, "configured, not enabled", with its United States processing and missing per-call
   deletion stated (sub-processors revision 26, §3.1 and §3.7), so a switch to it needs no new text,
   only the notice DPA clause 5 promises (in an emergency like-for-like replacement, notice within 72
   hours; `docs/legal/DRAFT-engine-switch.md`).

## Switching to it

There is no automatic switch (`engine-switch.md`, section 8). When our loop is down and will stay down
for hours: Ops, **Switch engine**, Bolna, then sections 4 and 5 of `engine-switch.md`. Agents move one at
a time and each is checked on Bolna before it leaves the loop; one that fails stays where it was. Going
back is the same button (section 6).

## When something is wrong

| What you see | Look at | Do |
|---|---|---|
| Nothing is dialled; `engine_dial_setup_refused` | The reason in the alarm | `insufficient_balance`: add money in Bolna. `caller_id_rejected`: the number is not on this account. `account_suspended`: write to support@bolna.ai |
| `bolna_wallet_low` | The wallet on Bolna's Account page | Add money. With none, Bolna takes a dial and refuses it a moment later. Nobody on a campaign's list loses a try, and no call is placed, until there is money again |
| `bolna_call_limit_lower` | Total concurrency on Bolna's Account page; with a SIP trunk, its channel count | Lower **Simultaneous calls on the Bolna account** to that figure, or ask Bolna for more. A dial Bolna refused for this rang nobody: the person keeps the attempt and is tried again |
| `engine_own_key_not_used` | **Our keys in Bolna** under Check now on the set-up page | A call ran on Bolna's own provider key and Bolna bills it. Save that provider's key in our console again |
| `healer_carrier_forward_refused`, `healer_carrier_forward_not_restored`, `carrier_hold_record_lost` | The number in Plivo's console, and the `calevate-hold-` application | Line protection, below |
| `engine_erasure_request_unconfirmed`, `engine_erasure_request_not_sent` | `/admin/ops#vendor-deletions` | `processor-erasure.md` §3 |
| `engine_agent_settings_repaired` | What it names | Somebody changed an agent on Bolna's screen. Ours was put back within half an hour. A shift beginning or ending is not one of these: the new person is sent to Bolna within five minutes and nothing is raised. If the same agent is named every half hour, Bolna returns a setting in a form we do not expect: tell a developer which |
| Calls end early; `engine_own_key_failed` | Which provider it names | That provider's balance, limit and key. Save a new key in our console, then press Check now on the set-up page |
| Calls finish but no result arrives | voice-runtime's logs for refused events | Bolna signs nothing. An event must come from an address in **Where Bolna's call events come from** and carry the secret in the address we gave the agent. If Bolna announced new addresses, put them in that setting. Results are also read back on a schedule, so none is lost while you look |
| An agent cannot book, look up or opt someone out | The agent's tools in Bolna | Publish the agent again. Our tools are put back on every publish |
| Publishing says the voice is not offered | Whether Bolna lists the voice for the agent's language | Choose another voice. A Bulbul v4 voice speaks one language only |
| Calls wait before dialling | Account page, ongoing calls against the limit | Bolna queues what is above its limit and dials it as calls finish. Lower our setting to its figure |
| The bill is higher than our cost | One call's cost breakdown in Bolna | A charge on the transcriber, model or voice line means that leg ran on Bolna's key. See step 3 of the set-up |

## Someone rings a test number back

With **Answer callers who ring our test numbers back** off (the default), nothing answers the shared
trial number or the forwarding test's second number on Bolna, and Bolna's documents do not say what a
caller then hears. On, an agent of ours named "Calevate test number (automated reply)" is mapped to each
of them our Bolna account holds (`inbound/agent.md`). It says the fixed line (`platform_line.callback`
in `packages/shared/src/calevate_shared/spoken_lines.json`), answers truthfully if asked whether it is
an AI or the call is recorded, and the call ends: after the line, after 6 seconds of silence, or at 60
seconds. Each such call is billed by Bolna per minute (`pricing/call-pricing.md`, "Bolna platform fee")
and runs on our keys; no client pays for it and none sees it.

- Saving the switch or a test number puts it right within a minute; the hourly check does the same, and
  puts back a mapping changed in Bolna's console. Off, or with no test number held there, the agent is
  unmapped and deleted. Deleting it deletes its calls at Bolna too (`agent/v2/delete.md`).
- `bolna_trial_line_failed`: Bolna refused one of those steps. Check the numbers and that agent in
  Bolna's console; the hourly check tries again.
- Do not edit that agent in Bolna's console: the next check writes it back.
- The Telugu and Hindi lines are drafts until the founder approves them, so callers hear English only.

## Changing the key

Make the new key in Bolna, put it in our console, press **Test with the vendor**, save it, then delete the old
one in Bolna. The next request uses the new one. Nothing is restarted.

## A client buys its own number

The client's Your phone number screen sells numbers on Bolna: verify the
business, have its business details approved, pick a region, see our monthly price, buy. It is
offered only while **Phone carrier Bolna uses** is not `trunk` (`hosted_platform.number_buying_place`), the
written permission to supply numbers is recorded (OPERATIONS gate 47) and a monthly number price is
attested; until then the screen says "Contact us".

- **The business details are ours to send.** Bolna sells an Indian number only under an accepted
  compliance application (`compliance-application/introduction.md`), and the client's verified
  record holds one business certificate where Bolna wants a CIN certificate and a GST certificate,
  PDFs of at most 10 MB, with a GST number that matches the certificate (`api-reference/compliance/
  create.md`). Once a client is verified, submit its application in Bolna (Account, Compliance, or
  `POST /compliance/create`) with its legal name, its GSTIN exactly as on its verified record, and
  both certificates. Review takes 12-24 business hours (`compliance-application/how-to-submit-guide.md`).
- **One record of it.** The application is the client's `number_applications` row for account `bolna`
  (D-1117), the same row the New numbers board, the client's task, the purchase screen and Pip read. One
  made in Bolna's console is found by GSTIN and recorded once, as filed by hand, so nobody files twice.
- **The screen reads the answer from Bolna** (`GET /compliance/list`), matching the application whose
  `gst_number` is the client's verified GSTIN: "being checked" while `submitted`, "approved" once
  `accepted`, Bolna's `rejection_reason` when `rejected`. A client with no GSTIN on record is told it
  needs one. The number is bought under that application's id (`compliance_application_id`,
  `api-reference/phone-numbers/buy.md`), never under ours or another client's.
- **Money.** The client pays the attested monthly price, its first month at purchase and each month
  after through the rental job (`apps/workers/number_rental.py`). Our cost is the number's price in
  Bolna's search, metered every month.
- **Giving it up.** The client may release a number it bought itself; one an operator gave it stays
  the operator's.

## Ending a call from the screen

A test call's End call button asks Bolna for the call (`GET /executions/{id}`). Still waiting to ring:
Bolna stops it. Ringing or connected on a number of our own Plivo account (`hosted_telephony` false,
`provider` plivo): Plivo hangs it up by the id the call names (`provider_call_id`). Anything else is
refused with "Hang up on your phone", and the button is not shown for calls rung from a number Bolna
rents. If the call does not name its Plivo id yet, the owner is told to try again in a few seconds.

## Line protection

When the healer holds a broken agent's line and the client has a backup phone:

- **Every number of the agent's on our own Plivo account** is pointed at an application of ours,
  `calevate-hold-<the number's digits>`, whose answer rings the backup phone. The application's answer
  URL keeps, as `was`, the Plivo application the number answered through before; when the line is
  given back the number is pointed at that one again and the hold application is deleted. If it fails,
  `healer_carrier_forward_not_restored` pages and the line stays held until it succeeds. By hand: point
  the number at the `was` application in Plivo's console and delete the `calevate-hold-` application.
- **The agent itself** is told to greet the caller, give the notices and hand over at once with Bolna's
  transfer tool. This covers numbers Bolna rents and Exotel numbers. It is best effort: a broken model
  may not call the tool. The client's screen says so. The next publish puts the agent back as it was.

## Someone asks to be erased

Our own copies are erased by the ordinary job. For Bolna's copy the job emails support@bolna.ai the call
ids (the part after `bolna:`) itself, once (`getting-help.md`, "General Support"). Watch the Reply-To
mailbox for their answer and record it on `/admin/ops#vendor-deletions`. It is not done until they say so
in writing (`processor-erasure.md`).

## Prove the whole path without Bolna

`uv run python scripts/walk_bolna.py`, between 09:00 and 21:00 IST, with Docker running. It builds our API,
both workers, voice-runtime, Postgres, Redis and the recording store in containers of its own, with a
stand-in for Bolna that refuses any request and any answer Bolna's reference does not describe. Nothing
reaches a real company and no real key is read. It takes about ten minutes, prints one line for each thing
proved and removes everything it made. `--list` names the parts, `--only campaign,care` runs some,
`--keep` then `--again` repeat on the same containers, `--down` removes them.

It proves: the keys and Check now; a call in and a call out, to the rupee; events that come early, late,
twice or never; in-call actions, opt-out and a hand-over; numbers; a campaign; a busy Bolna, an empty
wallet and a lost answer; an agent changed on Bolna's screen; erasure and its emailed request; ending a
connected test call.

Only a real account can prove, grouped as the first test calls meet them (account, call, numbers,
our Plivo account, erasure, drift):

1. That the account's phone number masking is off. With it on, `user_number` arrives as
   `+919*******10` (`agnost.md`, "Phone number masking"); an in-call opt-out reads the phone
   company's number first, but whether the caller lookup's `contact_number` and `telephony_data`
   are masked too is not said, and a masked caller is a stranger to the lookup.
2. Whether `wallet` in `GET /user/me` is dollars, as the low-wallet alarm reads it: `user/info.md`
   names no unit, and every cost on a call is in cents (`post-call/execution-payload.md`). Compare
   it with the balance on Bolna's Account page.
3. Whether Bolna names our own keys in a call's cost the way its example does.
4. Whether the hosted version fills `{"$var": name}` in a tool's request, as its source does.
5. How long Bolna waits for a tool's answer before the agent goes on without it: no page says. A client's
   own action is answered inside about eight seconds (two to read the live call, six for the action),
   and a knowledge search inside about a second and a half.
6. What a caller hears after switching language: each language's entry may carry its own
   `system_prompt` and ours carry none, so the agent's own prompt (with its truthful answers)
   should stay in force, but `customizations/multilingual-config-reference.md` does not say what an
   entry without one runs on. Ask a test call a question in the second language, then whether it
   is an AI.
7. Whether `hangup_after_silence: 0` means "never", as Bolna's open source reads it. The reference
   gives only a default of 10 seconds (`api-reference/agent/v2/create.md`, `ConversationConfig`),
   and an agent with no silence limit set is sent 0. Stay silent on a test call for a minute.
8. Whether `completed` can come before a handed-over leg ends, and whether `conversation_duration` leaves
   that leg out.
9. Whether `stopped` means a call that never rang: the status list says "Manually stopped via API"
   (`api-reference/errors.md`) and the execution page "Call stopped mid-execution"
   (`executions/get_execution.md`), so a stop is counted as prevented only from the stop route's own
   answer, and a call a recall finds already `stopped` is counted as unknown.
10. Which storage address a recording redirects to, and how long its link lasts. The page says the
    endpoint "returns" a link that expires in 24 hours (`changelog/may-2026.md`), not whether as a
    redirect or in a body; we follow a redirect only.
11. Whether a second number on one Exotel account maps to its own agent.
12. On a SIP trunk, who answers a number we took off its agent: the trunk's
    `default_inbound_agent_id`, when one is set on Bolna's screen (`trunks/assign_agent.md`). Leave
    it empty on every trunk.
13. Whether `hosted_telephony` is `false` on a call on a number of our own connected Plivo account.
14. Whether `telephony_data.provider_call_id` is filled while a call rings or talks, or only once it ends,
    and whether on Plivo it is the call's `CallUUID` that "Hang Up a Call" takes (until then End call may
    say "try again" for the whole call).
15. What Plivo's `application` reads on a number Bolna answers on our account (an application, or a
    Zentrunk trunk, which the hold leaves alone), whether pointing it back restores Bolna's answering, and
    whether a publish (`/inbound/setup`) re-points the number by itself during a hold.
16. Whether Plivo shows the caller's own number to the backup phone on a forwarded call, as its `<Dial>`
    default says.
17. Whether Bolna's support acts on an emailed deletion request naming execution ids, and answers in
    writing.
18. Whether Bolna fills in, or rewrites, any setting we send so that the drift check reports it every half
    hour (`engine_agent_settings_repaired` naming the same agent each time).

- that one account may hold accepted compliance applications for several different businesses, and
  that a number bought under a client's application is registered to that business at the phone
  company. The buy page speaks of "multiple approved compliance applications" (`phone-numbers/buy.md`)
  and does not say for whom. Until both are confirmed in writing, numbers stay on our permission to
  supply them (gate 47);
- whether a business without a CIN (a proprietorship, a partnership) can be accepted at all: the
  application requires `cin_file` (`api-reference/compliance/create.md`);
- that `gst_number` in `GET /compliance/list` comes back as it was submitted, so it matches the
  client's GSTIN; and whether `status` ever takes a word beyond `submitted`, `accepted` and `rejected`
  (the screen says "status unclear" for any other);
- whether the number search lists all free numbers or a sample, and whether one number it listed is
  still bought a minute later: the page names no page size (`phone-numbers/search.md`), and a client
  is refused "taken" when the number is no longer in the search at purchase;
- what `region` the search gives an Indian number (the console shows Karnataka (80) and Maharashtra
  (22), `buying-phone-numbers.md`), since the screen lists numbers by it;
- whether Bolna refuses a purchase it cannot pay from the wallet with a 400 (nothing bought) or some
  other status; a 5xx is treated as unclear and read back from `GET /phone-numbers/all`.

Check each on the first test calls (`engine-switch.md`, Try one agent).
