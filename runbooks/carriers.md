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
   where one is set, or hears the "trouble" line (Ops > Call lines, English) and is hung up on. Every use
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

11. **Each paying client has its own sub-account (D-1126), made automatically.** Plivo's way for a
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
    - Every morning (04:41) each one is checked: one switched off in Plivo's console is switched back on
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
one thing to press. Nothing is sent to a client or a phone company without a press.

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
| Documents | One of GST, incorporation or Udyam by its guide; its request page lists a registration certificate **and** GST. We send what we hold of the list and it decides | Certificate of incorporation **and** GST certificate, as PDFs, GST number, owner's first and last name. No sole proprietor without a company | Its check is of **our account's** company. Numbers stay Exotel's and cannot be put in a client's name |
| From our console | Yes | Yes | No: file there, then record the result |
| How long, by their pages | Usually 5 minutes for 080 and 022 numbers | 12 to 24 hours | 1 to 3 working days |
| Numbers for service calls | 080, 022 and other landlines. Not 140 (promotions) or 160 (banks) | The same, through Plivo | Landline or mobile. Toll-free cannot call out |

Read on 3 Dec 2026: `own-loop-findings/2026-12-03/{plivo,exotel}/` and `bolna-findings/snapshots/2026-12-02/`.
Because Exotel rents nothing in the client's own name, use it only when Plivo cannot serve a client.

**Turned down.** The drawer has the phone company's reason. Usual ones: the name differs from the
certificate, a blurred or cropped file, a lapsed registration. *Ask the client for a certificate* opens an
upload on its Phone numbers page, for that one paper, without opening its verification again. Then send
again: a rejected application is corrected, a lapsed one replaced. A **suspended** one is lifted at Plivo
(complaints about calls), never by filing again, and holds the client's calls out until you press
**Check** after Plivo lifts it (Plivo, step 10).

**Sent, and no answer came.** *Check now* looks for our application there and goes on from it. If there is
none it can be sent again; it is never filed twice.

**The documents.** They are the encrypted files of Verify your business. Every opening and every sending is
in the audit log. When an account is erased, **Operations, Deletions to ask for** lists the application for
the phone company to delete, once the number is gone.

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
