# Phone carriers: Plivo and Exotel

Our own call loop (`ENGINE=pipecat`) places and answers calls on a phone carrier account of ours, and Bolna
can use the same account (D-1097). Vendor facts are from `own-loop-findings/2026-12-02/{plivo,exotel}/`,
read on 2 Dec 2026 (putting a caller through on Exotel: `own-loop-findings/2026-12-03/exotel/`). The code is `apps/api/engine/carriers.py`, and the addresses the carrier calls are on
voice-runtime under `/hooks/v1/carrier/`.

**Which one.** Plivo: we make everything it needs through its API, it can put a caller through to a
person, and it publishes its price (₹0.376 a minute in 30-second steps and ₹200 a number a month, on our console's pricing page, 11 Dec 2026). Exotel: one thing is made by
hand, with two more steps in it if callers are to be put through to a person, and its price is on
request.

## Plivo

The steps only a person can take are gathered in `plivo-founder-checklist.md`.

1. **Make the account in the India data region.** Indian numbers are rented only to an organisation in
   that region, and the region cannot be changed later (`plivo/numbers_rent-india-numbers.md`). The wrong
   choice means a new account.
2. Add money and complete the account's own checks.
3. On the console's home page: copy the Auth ID into **Plivo Auth ID** (Platform configuration, Our own call
   loop) and save it. Then put the Auth Token in as `plivo_auth_token` in Credentials and keys, press **Test
   with the vendor**, which needs the ID, and save.
4. **Our own business first.** Plivo reads the first application of an account for our billing address, and
   it must be **signed and carry the company seal**. File it for our own account from **New numbers** (next
   section) with such a copy of the certificate. The clients' follow.
5. Nothing is set by hand for answering: we make one application in the account, point it at our answer
   address and attach each number to it. If somebody deletes or edits it, it is put right the next time a
   number is attached. The application also carries a **fallback answer address**: when our answer
   address errors or is too slow, Plivo asks it, and the caller is put through to their business's phone
   where one is set, or hears the "trouble" line (Ops > How agents speak, English) and is hung up on. Every use
   pages `voice_answer_fallback_used`. An application made before the fallback existed gets it the next
   time a number is rented or attached; to give it at once, attach any number again.
6. **Plivo signs every request it sends us**, with the Auth Token (plivo.com/docs/voice/concepts/
   signature-validation, read 10 Dec 2026). voice-runtime refuses a Plivo request without that signature
   as well as one without our key. The workers hand it the token from step 3 within a minute
   (`workers/carrier_signing`); until they have, every Plivo call is refused and
   `carrier_signing_unavailable` pages. The signature covers the address exactly as Plivo was given it, so
   **Webhook base URL** (`WEBHOOK_BASE_URL`) must be the scheme and host Plivo calls,
   and nginx must pass the path and query through unchanged.
7. **What Plivo tells us besides calls.** Each call's audio stream reports to `/plivo/stream-status`: a
   stream that never reached our call service, or broke, raises `voice_stream_failed` (the caller is
   handed on regardless). A client's business application filed from New numbers carries
   `/plivo/papers` as its callback: when Plivo says its status changed, that client's application is
   read at once rather than at the next quarter hour. Neither needs setting by hand.
8. **Changing the Auth Token.** Make the new token at Plivo, put it in as `plivo_auth_token` and save, wait
   two minutes, then delete the old token at Plivo. While both are active Plivo signs with each, and the old
   one is still accepted here for an hour after it is replaced, so no call is refused on the way.
8. **Calls a second.** Set **Plivo calls started per second** (Platform configuration, Our own call loop)
   to the account's CPS: Console, Organization settings, Account limits. An India Professional account
   has 2; Enterprise is by contract. Our calls out on Plivo are spaced to it across every worker (one
   start every 1/CPS seconds, `engine/dial_pace.py`), because above it Plivo queues the call and rings it
   late (plivo.com/docs/voice/concepts/account-limits, read 11 Dec 2026). A call that would wait more
   than 5 seconds for its turn is not placed and is tried again shortly. Calls in are not paced.
9. **Calls at once.** Set **Simultaneous calls on our call loop** to the account's concurrency limit (50 by
   default on Professional), and lower, not higher, if the 140/160 series have a smaller pool of their
   own. Over it Plivo refuses the call (`403 Concurrency Limit Breached`, or `Series Concurrency Limit
   Breached for 91140/91160`) or drops a queued one with hang-up cause 5030; both are `carrier_lines_busy`
   to us: nothing rang, and a campaign contact is tried again within a minute without spending an
   attempt. Plivo emails the account owner at most once a day when it happens.
10. **Plivo refuses calls from a number** (`400`) for three reasons, each its own alarm, and none spends
    a campaign contact's attempt:
    - `carrier_number_not_on_account`: the caller id is not rented on our Plivo account. Rent it again or
      give the agent or campaign another number.
    - `carrier_number_papers_not_accepted`: the number's compliance application is not accepted. See
      Numbers in each client's name.
    - `carrier_number_papers_suspended` (pages): the business's compliance application is suspended after
      UCC complaints. From then on **every call out from that client's own numbers on Plivo is held** here
      too: its application on New numbers is marked suspended, and the daily reading does not lift it even
      when Plivo does (it raises `number_application_suspension_lifted` instead). Answer the complaints in
      Plivo's UCC dashboard and remove the complainants, tell the client, and once Plivo has lifted it
      press **Check** on the client's New numbers page; that clears the hold. If the client had no
      application recorded, record it by hand there with its id and status accepted. A second suspension
      is TRAI blacklisting of every number for a year.
    A fourth kind comes after Plivo has taken the call: it hangs up before ringing and gives a cause about
    our account. `engine_dial_setup_refused` names it, and nobody's attempt is spent. `Canceled (Out Of
    Credits)`: add money in Plivo's console. `Destination Country Barred`: switch India on under Voice, Geo
    Permissions. `Unknown Caller ID` or `DNO Caller ID`: the calling number is not one this account may
    show; give the agent or campaign another.
11. **Switch on HTTP Auth on recordings** in Plivo's Voice Settings (cx.plivo.com/voice-settings). We never
   ask Plivo to record, but a recording it does hold is public to anyone with its link until this is on
   (plivo.com/docs/voice/api/recordings, read 11 Dec 2026).

12. **Read what Test with the vendor says about the account** in step 3. It names the account type
   (`developer` is a free trial) and the data region if Plivo's answer states one. Plivo's documented
   account answer has no region field (plivo.com/docs/account/api/account, read 11 Dec 2026), so it
   usually says UNKNOWN: then open the organisation switcher in Plivo's console and confirm the
   organisation is in the India region before renting any number.

13. **Warm hand-over (off until proven).** Normally a caller put through to a person is a plain
   transfer: the person hears the caller as soon as they pick up. For a business named in **Accounts
   whose callers are put through warm** (`warm_hand_over_tenant_ids`, Platform configuration, Our own
   call loop) the caller waits in a Multiparty Call room instead, and the person hears who is calling
   and the agent's reason, then presses **Key that takes a warm hand-over** (default 1) to join. Nobody
   pressing in time (ringing plus **Time to take a warm hand-over**) sends the caller back to the agent.
   **Music while a caller waits** is an mp3 or wav address; empty is silence. The words are the
   `whisper` lines in `spoken_lines.json`, spoken in Plivo's English voice. Code:
   `apps/api/engine/plivo_mpc.py`, routes `/plivo/warm-*`, job `settle_warm_hand_over`.
   **Prove it on one real call before adding a client**, with our own phones as caller and person:
   - the caller is moved into the room and hears the music (or silence), not a dead line or a beep;
   - the person's phone shows our number, they hear the whisper (it is fetched as XML, which Plivo's
     pages say for `<Dial>` but not for Multiparty Call), and pressing the key joins them to the caller
     with both hearing each other;
   - the person declining, letting it ring out, or answering and not pressing: the caller is back with
     the agent within about the ringing plus the time to take it, and the agent offers a call-back;
   - the caller hanging up while the person rings: the person's phone stops ringing;
   - after the person hangs up the call ends, and the call's record shows the person's minutes;
   - Plivo's call log: the person's leg is rung once (Add Participant counts as a new call against the
     account's call rate) and nothing is left in the room.
   If any of these fails, take the business out of the list: every caller goes back to the plain
   transfer at once.

14. **Each paying client has its own sub-account (D-1126), made automatically.** Plivo's way for a
    reseller is one sub-account per client: the client's papers are filed for it and its numbers bought
    into it, always with our main Auth ID and token (plivo.com/docs/numbers/rent-india-numbers,
    "Using the API with subaccounts", read 11 Dec 2026). Nothing is made by hand:
    - It is made when the account first pays (a top-up or recorded bank transfer of at least the minimum,
      an operator's conversion, or a super admin's convert-to-paid; a goodwill grant does not count),
      and again before the client's first filing if that failed (`carrier_account_not_created`). A free
      trial never gets one: its test calls ring from our own shared number on the main account.
    - Its name at Plivo is `calevate-<client id>`, nothing about the business. Its token is never kept
      here. Operators see its id and state on the client's **New numbers** page; the client sees nothing
      about it.
    - Each sub-account gets its own `calevate-calls` application, made and repaired like ours (step 5): a
      sub-account's numbers can answer only through its own applications.
    - Once a number is in a client's sub-account under that client's papers it can never move to another
      client or back to the main account; giving it to someone else means releasing it and renting
      another (plivo.com/docs/numbers/account-phone-numbers, Update). A number of our main account given
      to a client is moved into the client's sub-account when it is put in the client's name.
    - Every morning (04:31) each one is checked: one switched off in Plivo's console is switched back on
      and pages `carrier_account_disabled`; one deleted there pages `carrier_account_missing` and the
      client's next filing makes another. **Do not switch a client off at Plivo**: close its account here.
    - When a closed account's grace period is over and every number has left it, the papers still filed
      for it and its applications are deleted, then the sub-account itself, without its contents (anything
      Plivo still held would move to our main account rather than be deleted). If Plivo still holds a
      number in it, nothing is deleted and `carrier_account_still_holds_numbers` asks you to release it.
    - Plivo's refusals about it read in our words: papers of another client's sub-account
      (`carrier_papers_other_account`), a number tied to another client's papers
      (`carrier_number_tied_to_account`), a sub-account Plivo no longer has (`carrier_account_missing`).
    - Papers filed by hand in Plivo's console must be filed for the client's sub-account (choose it under
      **Sub Account**); its id is on the client's New numbers page.
    - Every check of Plivo's account also reads each client's sub-account: the live, queued and
      daily call checks, the number and application check, Plivo-held recordings and UCC complaints
      (each taken once if Plivo lists it in both). Any call on a client's number, either way, is
      placed, read, charged, put through to a person and ended acting as the sub-account that holds
      the number (`carriers.line_of_number`): Plivo documents neither main-account control of a
      sub-account's calls nor a sub-account's number as our caller ID. A number on our main account
      (the trial shared number) stays on it. One sub-account that cannot be read is counted in the
      check's own alarm and does not stop the rest.
    - **To prove on the real account (gate E-7):** that a call placed by a client's sub-account rings
      out and its answer and hang-up callbacks reach us signed (Ma-V3 with our main token), and which
      of our main account's lists already include the sub-accounts' calls, recordings and
      complaints. Plivo's pages do not say.

### Recordings at Plivo

A daily job (`sweep_carrier_recordings`, 06:41) lists what Plivo recorded in the last 29 days, the most
its API lets one listing span. Any recording pages `plivo_recordings_found` with the count and Plivo's call
ids, never a link. Then:

1. Check step 11 above is on.
2. Find what recorded the calls: a `<Record>` in an application, a recording switch in Plivo's console,
   or a new code path. Plivo's call id finds the call in our calls and in Plivo's call log.
3. In the ops console, **Carrier recordings** lists each one. Open it, check it is the one you mean, and
   delete it (step-up, audited). **Deleting is permanent**, so nothing deletes one by itself.

### Plivo's price list

A daily job (`check_carrier_prices`, 06:47) reads Plivo's published India rates and shows them on the
per-minute rates panel beside the carrier minute and number rent you recorded, labelled as Plivo's list
price with the time it was read. It never becomes a cost: minutes and rent are metered only at the
figures you attest.

Plivo's answer does not say which currency it is in. Set **Currency of Plivo's price list for our
account** as "What Plivo's figures are in" below says. Rupees are compared as they are and dollars at
Plivo's own rate; while neither can be done, `plivo_price_not_compared` says why. A figure further than
**How far Plivo's price may move before an alarm** (10%) from yours raises `plivo_price_drift`: read the
latest invoice and record a new rate if it changed.

### Landline check

Plivo's Lookup can say whether a number is a mobile or a landline, for USD 0.004 a number
(plivo.com/docs/lookup/overview, read 11 Dec 2026). Whether it answers for Indian numbers on our account
is not known. **Before switching it on, look up one Indian number in Plivo's console.** If it answers
with a line type, switch on **Check which campaign numbers are landlines** (off by default). Each number
uploaded to a campaign is then checked once and remembered for **Days a checked number is remembered**
(180), and the campaign's people section shows how many are landlines with a button to leave them out.

If Lookup refuses, checking stops by itself and `plivo_lookup_stood_down` says so once. Uploads carry on;
they are just not checked. To start again, switch the setting off and on.

### What Plivo's figures are in

Plivo's API does not count in what its console shows. On 19 Dec 2026 the API said our balance was 12.5
while the console said ₹1,000: dollars, at Plivo's own 80 rupees each. Its documents name dollars for the
balance, an audio stream and a number's rent, and nothing for a call's charge or the price list
(`docs/evidence/money-units-2026-12-19.md`). So each is confirmed by a person, once, in the own call loop's
**Phone carrier** step, with what you compared and the day as the reason:

1. **What Plivo's balance is counted in**: US dollars. **Plivo's rupees for one dollar**: the console's
   balance divided by the API's, 80 on 19 Dec 2026.
2. **What Plivo's call charges are counted in**: leave it unset until the first real call, then do
   OPERATIONS E-14. Setting it from the balance alone is a guess.
3. **Currency of Plivo's price list for our account** (Platform configuration): compare the figures on our
   per-minute rates panel with the console's rupee prices. About 0.0047 beside ₹0.376 is dollars.

Nothing here changes what a call costs us in our books or what a client pays: those come only from the
prices you attest.

### Plivo balance

An Indian Plivo account is never topped up automatically, and Plivo sends no balance notice we can
receive (plivo.com/docs/faq/billing-and-invoices/payments, read 11 Dec 2026). When the balance runs out
every call stops at once with hangup cause 1010. So the workers read it every five minutes
(`workers/carrier_balance`) and the own call loop's set-up page shows the last reading in the Phone carrier
step.

- **Say what it is counted in first** (above). Until then the page shows the bare figure as "Not watched"
  and `carrier_unit_not_confirmed` is raised instead of a balance alarm.
- **Set the two figures**, in rupees, in that step: **Tell us when the Plivo balance is low**
  (`carrier_balance_low`, default 2000) and **Page us when the Plivo balance is nearly gone**
  (`carrier_balance_critical`, default 500). 0 turns either off.
- `carrier_balance_unread`: two readings in a row failed. Press **Check now**; a refused key is fixed in
  step 3.
- **Founder: set Plivo's own balance email alerts as a second line** beside ours. The console offers up
  to three thresholds of your own (and extra recipients) under Payment Settings; they reach you even if
  our workers or Redis are down.

### Plivo charges

Our cost of a call is only ever the attested price (hard rule 7). Plivo's own charge for each call is kept
beside it: the hangup notice's `TotalCost` where Plivo sends one, replaced a few minutes after every
answered call by the call record's `total_amount` plus the `billed_amount` of each of the call's audio
streams, which Plivo bills apart from the call (`workers/carrier_charges`). Each morning at 06:22 IST
yesterday's charges are added up and compared with what the attested **line minute** (the `carrier` price,
the phone line alone) makes of the same calls at our 30-second step.

- `carrier_charges_unchecked`: no line minute is attested. Attest it on the own call loop's price step.
- `carrier_charge_variance`: the two differ by more than **How far Plivo's charges may differ from our line
  price** (default 10%). Read the calls on Plivo's invoice: India billing is documented both as 30-second
  and as 60-second steps, and a 60-second step shows as Plivo charging more for short calls. Correct the
  attested price, never the comparison.
- `carrier_unit_not_confirmed`: the charges were not compared, because their unit is not confirmed or they
  look like the other currency. Compare one call with Plivo's console ("What Plivo's figures are in").
- The day's figures live in Redis for eight days; a day lost with Redis is not checked.

9. **The daily account check** (`workers/plivo_hygiene.sweep_plivo_account`, 07:38 IST). For every
   number of a client on our loop it sets Plivo's **Alias** to our own id for that number (the number's
   id in our console, never a name or a person's number; a number bought from our console is labelled
   at once). To find whose number it is, look that id up in our console. It also:
   - points a number whose agent answers back at `calevate-calls` if something moved it, and pages
     `plivo_number_reattached`. A number that answers nothing (agent off, held, outbound only) is left
     pointing nowhere; one of those pointing at an application we did not make raises
     `plivo_number_foreign_application`;
   - deletes a `calevate-hold-<digits>` application its number no longer points at (the healer's
     forwarding left behind), and a second `calevate-calls` no number uses;
   - raises `plivo_application_unknown`, with the ids, for every other application. It never deletes
     one. Once you know what an application is for (Bolna connected to this account makes its own),
     add its id to **Plivo applications we accept** (`plivo_known_applications`, comma separated).

   Each client's own Plivo sub-account is checked per account: a number there is right on
   that sub-account's `calevate-calls`, is only reported otherwise (never re-pointed or relabelled
   by the check), and a sub-account's applications are never deleted.

   Rent paid for a number nothing here knows about, and our numbers Plivo no longer lists, are the
   number reconciliation's alarms (`number_rented_but_unrecorded`, `number_recorded_but_not_held`).
10. **A client who leaves.** Its numbers are held and then released (D-860). On the first hourly pass
   after the last one is released, its Plivo business application is deleted
   (`DELETE /PhoneNumber/Compliance/{id}`; never earlier, because deleting an accepted application
   unlinks its numbers), the row on New numbers reads as lapsed with the note "Withdrawn when the
   account closed", and the audit log records `number_papers.withdrawn`. Plivo's delete is soft: it
   keeps the record, so erasure at Plivo still needs the data processing terms. If it fails,
   `number_papers_withdrawal_failed` names the tenant and the next pass tries again. A client who
   reopens later files again from New numbers.

## Plivo's calls against ours

Three worker jobs compare what Plivo holds with our records (`apps/workers/carrier_reconcile.py`,
`apps/api/engine/plivo_calls.py`; plivo.com/docs/voice/api/calls, read 11 Dec 2026). They run only while
the Plivo keys are saved, whichever engine is selected.

- **Live calls, every five minutes** (`sweep_plivo_live_calls`). A call Plivo has live holds one of the
  account's calls at once and is charged. It is hung up when our records closed it at least **Wait before
  hanging up a call the phone company kept open** ago (default 10 minutes), or when it is on no number of
  ours and has been seen that long. One on a number of ours with no record of ours gets four hours more, the
  longest a call can last, because it may be a call our call service never saw. Never hung up: a call our
  records hold open, any call sharing a number with one (a person a caller was put through to is a second
  Plivo call), and a call on a number another engine answers. **Hang up calls the phone company kept open**
  off reports them in `plivo_orphan_call` instead.
- **Queued dials, every minute** (`sweep_plivo_queued_calls`). Plivo queues dials over the account's calls
  a second instead of refusing them, so one can ring late. A queued dial is cancelled when it has waited
  **Longest a dial may wait at the phone company** (default 5 minutes, at most 14, under the 15 after which
  our records give a dial up), when the person may no longer be called (the compliance gate's person checks:
  do-not-call, consent withdrawn), when the calling window is closed (the platform's 9am to 9pm IST,
  narrowed by the campaign's own hours), or when our records already closed its call. The call's reason
  then starts with queue_cancelled and says which. A queued dial that matches no call of ours is reported and left.
- **Yesterday's records, each morning** (`reconcile_plivo_calls`, 07:41 to 10:41 IST, each run continuing
  where the last stopped). Every Plivo call record that ended yesterday (IST) is matched to a call of ours.
  Plivo keeps records for 90 days, so a day missed is found only by running the job again within that time:
  `plivo_reconcile_incomplete` says when one was. A call on no number of ours (`plivo_call_from_nowhere`,
  pages) was not placed by our system: **change the Auth Token at once** (step 7 above) and read Plivo's call
  log for who placed it. Calls on our numbers with no record of ours (`plivo_call_unrecorded`) usually came
  in while voice-runtime was unreachable. Answered calls of ours with no Plivo record
  (`plivo_call_record_missing`) are checked against Plivo's invoice.

What is not known yet, and what it would change: whether a queued call's id is our dial's `request_uuid`
(dials are also matched by their numbers, so either works); which fields Plivo's v2 live-call list adds (the
v1 list is used); and in which time zone Plivo reads a record search's times (the search is widened by six
hours and each record placed by its own stated time).

## Exotel

1. Make the account and finish its KYC. From API settings copy the account SID, API key and API token, and
   the server for the account's region (Mumbai is `api.in.exotel.com`).
2. In our console set **Exotel account SID** and **Exotel API address**, and save `exotel_api_key` and
   `exotel_api_token`. They are checked as a pair, so save the first and press **Test with the vendor** on the
   second before saving it.
3. **Make the flow by hand.** Its API cannot. On Switch engine, open **Our own call loop**, then Phone
   carrier, choose Exotel there, and press **Show our addresses**. They hold a secret, so paste them into Exotel and nowhere
   else.

   In Exotel's App Bazaar make a flow with one **Voicebot** step and give that step the address. Put the
   flow's number, from its address in the browser, into **Exotel flow that answers calls**.
4. Rent the number in Exotel (an ExoPhone). We attach it to the flow.
5. **To put callers through to a person**, add two steps to the same flow:
   1. After the Voicebot step, a **Connect** step. Set it up by URL and give it the second address.
   2. Under the Connect step's **If nobody answers**, another **Voicebot** step with the first address
      again. Leave **After the call conversation ends** and **We didn't dial anyone** empty: both end
      the call, and every ordinary call ends through the second one.

   Then turn on **The Exotel flow can put a caller through** (Platform configuration, Voice engine) and
   publish again the agents that hand over. Turned on without those steps, a caller who asks for a
   person is cut off. The same Connect step rings the business's own phone when our loop cannot take a
   caller, so without it those callers hear the call end. Test it with your own phone: let it ring out once and answer it once.

## Numbers in each client's name

An Indian number is rented for the business that uses it, after the phone company has accepted that
business's documents. **New numbers** (`/admin/new-numbers`) lists every client, whose turn it is and the
one thing to press.

**On our own loop with Plivo nobody has to press anything (D-1134).** A client pays, is verified, and the rest
goes by itself:

- Its sub-account is made at the first payment, and its certificate is sent for that sub-account as soon as it
  has paid **and** is verified **and** holds a certificate, whichever comes last. A free trial files nothing. A
  client that was ready before this, or whose job was lost, is picked up by the quarter-hourly check.
- Plivo says when it has decided, usually within minutes. Approved: the client gets one email and a bell note
  and chooses and buys its own number on its Phone numbers page, at our price, into its own sub-account and
  under its own papers. The list then says **Client's turn**. You can still get it one yourself.
- Turned down: you get `number_application_turned_down`, and the client is asked for a fresh certificate. That
  certificate is sent by itself. The same papers are never sent again by themselves, and neither are suspended
  or lapsed ones.
- The drawer says who sent each one: *Sent by itself*, *Sent by one of us*, *Filed by hand*.
- To stop it, switch off **Send clients' certificates by itself** (Platform configuration, Voice engine). It
  acts at once; every client then waits for your press.
- The client can buy only while our written permission to supply numbers and a client monthly price are both
  recorded. Without either, an approved client stays **Our turn**.

Everywhere else, and whenever you want to step in, by hand:

1. **Write to the client.** It gets one email and a bell note about its own next step: verify the business,
   send a certificate, confirm the number, or send its callers to it. *Write to all* takes only the clients
   on the screen that were not told yet.
2. **Send its documents.** The drawer shows exactly what leaves and to whom. It asks for your code.
3. Its answer is read every 15 minutes (on Plivo also as soon as Plivo says it changed), and once a day after that: an accepted application can be suspended
   later, and its number is then refused every call (`number_application_turned_down`). **Check now** asks at
   once.
4. **Get its number.** Bought or given on the client's Numbers page, always under its own application. Buying
   from our console needs our written permission to supply numbers in **Platform configuration**; without
   it, rent the number in the carrier's console under the client's application and give it from the list.
5. The client confirms it. After the switch it answers, the client moves its callers, and only then can the
   old number be given up.

The old number works all along, and the client pays one rent while it has both.

**A client's last number stays.** Every way of giving a number up (New numbers, the client's Numbers page,
its own Phone numbers page, Pip, **This engine is gone**) refuses a number its callers ring until another
one answers and the client has said its callers have it. An operator can go on with **Give it up anyway**,
which asks for its own confirmation and is marked in the audit log. A client cannot.

| | Plivo | Bolna's own numbers | Exotel |
|---|---|---|---|
| Documents | Any one of GST, incorporation or Udyam by its guide for our kind of account (`plivo.com/docs/numbers/india-kyc-platform-partners`, read 19 Dec 2026); its request page lists a registration certificate **and** GST. We send what we hold of the list, each file once, and it decides | Certificate of incorporation **and** GST certificate, as PDFs, GST number, owner's first and last name. No sole proprietor without a company | Its check is of **our account's** company. Numbers stay Exotel's and cannot be put in a client's name |
| From our console | Yes | Yes | No: file there, then record the result |
| How long, by their pages | Usually 5 minutes for 080 and 022 numbers | 12 to 24 hours | 1 to 3 working days |
| Numbers for service calls | 080, 022 and other landlines. Not 140 (promotions) or 160 (banks) | The same, through Plivo | Landline or mobile. Toll-free cannot call out |

Read on 3 Dec 2026: `own-loop-findings/2026-12-03/{plivo,exotel}/` and `bolna-findings/snapshots/2026-12-02/`.
Because Exotel rents nothing in the client's own name, use it only when Plivo cannot serve a client.

**Turned down.** The drawer has the phone company's reason. Usual ones: the name differs from the
certificate, a blurred or cropped file, a lapsed registration. *Ask the client for a certificate* opens an
upload on its Phone numbers page, for that one paper, without opening its verification again. Then send
again (on Plivo its certificate goes by itself): a rejected application is corrected, a lapsed one replaced. A **suspended** one is lifted at Plivo
(complaints about calls), never by filing again, and holds the client's calls out until you press
**Check** after Plivo lifts it (Plivo, step 10).

**Sent, and no answer came.** *Check now* looks for our application there and goes on from it. If there is
none it can be sent again; it is never filed twice.

**The documents.** They are the encrypted files of Verify your business. Every opening and every sending is
in the audit log. When an account is erased, **Operations, Deletions to ask for** lists the application for
the phone company to delete, once the number is gone.

## UCC complaints (Plivo)

Under TRAI's rules a person who got a commercial call they did not agree to complains to their own
telecom provider, and Plivo forwards it to us (plivo.com/docs/voice/concepts/ucc-management.md and
plivo.com/docs/numbers/ucc.md, read 18 Dec 2026). What Plivo requires:

- **Proof within 7 days** of the day Plivo records the complaint: one PDF, PNG or JPEG (at most
  10 MB) showing the client's logo, the date the person opted in and the person's number. Plivo's
  page asked for an opt-in within 6 months before the complaint until at least July 2026; it no
  longer says so, and a grant inside it is still the safer proof.
- **The person is taken off calling at once**, whatever becomes of the proof.
- Escalation is per compliance ID: one complaint with no accepted proof by the end of day 7
  suspends it on day 8, and every number under it stops calling out; Plivo reinstates it once no
  complaint on it is overdue. One still overdue at the end of the 15th day after the suspension gets
  it revoked on day 24 and reported to TRAI, for good: the business cannot pass KYC again. Until at
  least July 2026 Plivo also quoted TRAI's five complainants in a rolling 10 days (suspension at once,
  a second time a year's blacklisting across every Indian operator); the current page does not.

**Set up once.** In the admin console open **Call complaints** and press **Show the callback
address** (it asks you to confirm, and the showing is audited: the address carries our callback key).
In Plivo's console, **Phone Numbers → UCC** (cx.plivo.com/phone-numbers/ucc), set the UCC callback URL
to that address, which is `<webhook base>/hooks/v1/carrier/plivo/ucc?callback_key=…`. One URL serves
the whole account. Plivo signs each callback, so the step 6 conditions above apply. After changing the
intake key (below) show the address again and set it again.

**What happens by itself.** Each complaint is recorded on the client whose call or number it was, the
complainant goes on that client's do-not-call list (source `regulator`, which the client cannot
remove), you are paged (`ucc_complaint_received`) and the owner gets a bell item and an email that
names no provider. A sweep at 06:41 IST reads every complaint Plivo registered in the last 30 days,
in case a callback was lost; every hour at :23 complaints whose proof is nearly due page
(`ucc_proof_due_soon`, then `ucc_proof_overdue`). Our deadline counts calendar days in IST and closes as
day 7 begins, a day earlier than Plivo's, never later. A complaint about a number no client holds puts the person on the platform-wide list and pages
`ucc_complaint_unowned`: answer that one on Plivo's dashboard.

**Answering one.** On **Call complaints**, open the complaint. It lists the consent we recorded for that
number at that client, with the date and how it was given; a grant inside the six months is marked.
Get the client's own record of the opt-in (the form, the message, the page with their logo), make the
proof from it, and upload it there. We never write a proof. If Plivo turns it down
(`ucc_proof_rejected`), the reason is on the same page; upload a better one inside the same window.

## Point our loop at the carrier

On the same page, set **Phone carrier for new numbers**, **Address of our call loop** and, on Pipecat Cloud, its **Pipecat
Cloud name** (`voice-worker.md`). Then attach one number to a test agent and ring it.

## When something is wrong

| What you see | Cause | Do |
|---|---|---|
| A call rings, is picked up, and there is silence | The carrier could not open the loop's address | Check **Address of our call loop** starts with `wss://` and the loop's `/healthz` answers. On Pipecat Cloud, check the name and that the agent is deployed in that region |
| The caller hears the carrier's own message, or the call ends at once | The carrier got no usable answer from us | voice-runtime's logs. A refusal there means the `callback_key` in the carrier's address is not ours: attach the number again (Plivo), or correct the flow (Exotel). On Plivo the alarm's detail may instead say the request did not carry Plivo's signature: check `WEBHOOK_BASE_URL` (step 6), and that the token in the console is the account's current one. `carrier_signing_unavailable` means voice-runtime holds no token: step 6 |
| Nothing is dialled; "not set up" names a key | A credential is missing for the carrier that holds the calling number, which may not be the one new numbers are rented on | Keys and secrets, then `/healthz/ready` |
| Plivo ends a call with hang-up cause 2070, Violates Media Anchoring (4590 on SIP trunking; plivo.com/docs/voice/concepts/india-calling, read 10 Dec 2026) | The call's sound is ending outside India | It must end on a server in India. Run the loop in Mumbai (`ap-south`), or on our own Indian server |
| Number cannot be rented | The business's documents are not accepted there | Numbers in each client's name |
| Calls are refused when busy (`carrier_lines_busy`) | The account's limit on calls at once | Lower **Simultaneous calls on our call loop** to the carrier's limit (Plivo, step 9), or ask the carrier to raise it |
| Calls out ring a few seconds late, or `dial_pace_backlog` in the logs | More calls a second than the account allows | Check **Plivo calls started per second** matches the account (Plivo, step 8); ask Plivo for a higher CPS |
| A call finished but has no transcript | The loop died before it reported | The call is closed from the carrier's own record after a grace period and is marked as having no transcript. See `voice-worker.md` |

## Changing carriers

**Phone carrier for new numbers** decides only where a number is searched and rented. Every number stays
on the carrier that rents it, and its handle says which (`pipecat:plivo:…`, `pipecat:exotel:…`): a call
from it is placed there, a caller is put through there, and it is given back there. A call coming in is
answered whichever carrier it arrives from. So both carriers can hold numbers at once, and changing the
setting moves nothing.

- Keep the old carrier's keys saved for as long as it holds a live number. The daily number check lists
  every carrier whose keys are saved; a number on a carrier whose keys were removed raises
  `carrier_numbers_without_credentials`, and its calls fail until the keys are back.
- To leave a carrier for good: rent the replacement numbers on the new one, move each agent and campaign
  to them, release the old numbers, and only then delete the old keys.
- On Exotel the hand-made flow must stay in place while any Exotel number is live.

## Changing a carrier key

Make the new one at the carrier, put it in our console, press **Test with the vendor**, save it, then delete
the old one. The next request uses it. Calls in progress are not touched: the loop holds no carrier key.

## Changing the intake key

`ENGINE_INTAKE_KEK` makes the secret in every address a carrier or Bolna calls. After a rotation, keep the
old value in `ENGINE_INTAKE_KEK_RETIRED` until every number has been attached again, every Bolna agent
published again and the Exotel flow's address corrected. Events carrying the old secret are refused as soon
as it is removed.
