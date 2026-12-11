# Phone carriers: Plivo and Exotel

Our own call loop (`ENGINE=pipecat`) places and answers calls on a phone carrier account of ours, and Bolna
can use the same account (D-1097). Vendor facts are from `own-loop-findings/2026-12-02/{plivo,exotel}/`,
read on 2 Dec 2026 (putting a caller through on Exotel: `own-loop-findings/2026-12-03/exotel/`). The code is `apps/api/engine/carriers.py`, and the addresses the carrier calls are on
voice-runtime under `/hooks/v1/carrier/`.

**Which one.** Plivo: we make everything it needs through its API, it can put a caller through to a
person, and it publishes its price (₹0.38 a minute, ₹200 a number a month). Exotel: one thing is made by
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
   number is attached.
6. **Plivo signs every request it sends us**, with the Auth Token (plivo.com/docs/voice/concepts/
   signature-validation, read 10 Dec 2026). voice-runtime refuses a Plivo request without that signature
   as well as one without our key. The workers hand it the token from step 3 within a minute
   (`workers/carrier_signing`); until they have, every Plivo call is refused and
   `carrier_signing_unavailable` pages. The signature covers the address exactly as Plivo was given it, so
   **Webhook base URL** (`WEBHOOK_BASE_URL`) must be the scheme and host Plivo calls,
   and nginx must pass the path and query through unchanged.
7. **Changing the Auth Token.** Make the new token at Plivo, put it in as `plivo_auth_token` and save, wait
   two minutes, then delete the old token at Plivo. While both are active Plivo signs with each, and the old
   one is still accepted here for an hour after it is replaced, so no call is refused on the way.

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
3. Its answer is read every 15 minutes, and once a day after that: an accepted application can be suspended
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
(complaints about calls), never by filing again.

**Sent, and no answer came.** *Check now* looks for our application there and goes on from it. If there is
none it can be sent again; it is never filed twice.

**The documents.** They are the encrypted files of Verify your business. Every opening and every sending is
in the audit log. When an account is erased, **Operations, Deletions to ask for** lists the application for
the phone company to delete, once the number is gone.

## UCC complaints (Plivo)

Under TRAI's rules a person who got a commercial call they did not agree to complains to their own
telecom provider, and Plivo forwards it to us (plivo.com/docs/voice/concepts/ucc-management.md and
plivo.com/docs/numbers/ucc.md, read 11 Dec 2026). What Plivo requires:

- **Proof within 5 business days**: one PDF, PNG or JPEG (at most 10 MB) showing the client's logo,
  the date the person opted in (within 6 months before the complaint) and the person's number.
- **The person is taken off calling at once**, whatever becomes of the proof.
- Escalation is per compliance ID: one complaint with no proof blocks it for 15 days; five different
  complainants in a rolling 10 days suspend it at once; a second time is a year's blacklisting across
  every Indian operator.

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
(`ucc_proof_due_soon`, then `ucc_proof_overdue`). Our deadline counts weekdays in IST and closes as the
fifth business day begins: public holidays are not known to us, so it is earlier than Plivo's, never
later. A complaint about a number no client holds puts the person on the platform-wide list and pages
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
| Calls are refused when busy | The account's limit on calls at once or calls a second | Lower **Simultaneous calls on our call loop**, or ask the carrier to raise it |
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
