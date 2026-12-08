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
   loop) and save the Auth Token as `plivo_auth_token` in Keys and secrets. Save the ID first, because Test
   needs both. Press Test.
4. **Numbers are in the name of the business that uses them.** File the business's documents (GST
   certificate, certificate of incorporation or Udyam), wait for "Approved", then rent the number. An
   application that is not approved refuses the rental, and calls from the number.
5. Nothing is set by hand for answering: we make one application in the account, point it at our answer
   address and attach each number to it. If somebody deletes or edits it, it is put right the next time a
   number is attached.

## Exotel

1. Make the account and finish its KYC. From API settings copy the account SID, API key and API token, and
   the server for the account's region (Mumbai is `api.in.exotel.com`).
2. In our console set **Exotel account SID** and **Exotel API address**, and save `exotel_api_key` and
   `exotel_api_token`. Each is tested together with the other, so save both and then press Test.
3. **Make the flow by hand.** Its API cannot. On Switch engine, open **Our own call loop**, then Phone
   carrier, and press **Show our addresses**. They hold a secret, so paste them into Exotel and nowhere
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
   person is cut off. Test it with your own phone: let it ring out once and answer it once.

## Point our loop at the carrier

On the same page, set **Phone carrier for new numbers**, **Address of our call loop** and, on Pipecat Cloud, its **Pipecat
Cloud name** (`voice-worker.md`). Then attach one number to a test agent and ring it.

## When something is wrong

| What you see | Cause | Do |
|---|---|---|
| A call rings, is picked up, and there is silence | The carrier could not open the loop's address | Check **Address of our call loop** starts with `wss://` and the loop's `/healthz` answers. On Pipecat Cloud, check the name and that the agent is deployed in that region |
| The caller hears the carrier's own message, or the call ends at once | The carrier got no usable answer from us | voice-runtime's logs. A refusal there means the `callback_key` in the carrier's address is not ours: attach the number again (Plivo), or correct the flow (Exotel) |
| Nothing is dialled; "not set up" names a key | A credential is missing for the carrier that holds the calling number, which may not be the one new numbers are rented on | Keys and secrets, then `/healthz/ready` |
| Plivo refuses a call with hang-up code 4590 | The call's sound is ending outside India | It must end on a server in India. Run the loop in Mumbai (`ap-south`), or on our own Indian server |
| Number cannot be rented | The business's documents are not approved | Step 4 of Plivo |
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

Make the new one at the carrier, save it in our console, press Test, then delete the old one. The next
request uses it. Calls in progress are not touched: the loop holds no carrier key.

## Changing the intake key

`ENGINE_INTAKE_KEK` makes the secret in every address a carrier or Bolna calls. After a rotation, keep the
old value in `ENGINE_INTAKE_KEK_RETIRED` until every number has been attached again, every Bolna agent
published again and the Exotel flow's address corrected. Events carrying the old secret are refused as soon
as it is removed.
