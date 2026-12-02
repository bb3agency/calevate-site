# Switching the voice engine

`ENGINE` decides where NEW work goes: `thinnest`, `bolna` or `pipecat` (our own call loop). Changing
it moves nothing that already exists (D-1097, TRD §5.0):

- a call in progress finishes, is recorded and is billed on the engine it started on;
- a live agent keeps answering on the engine that made it until it is moved;
- a phone number stays with the engine or carrier that rents it.

**Dates.** ThinnestAI switches off on 31 Dec 2026. After that an agent still on it answers nobody.

## 1. Get the new engine ready

Do all of this while the old engine is still carrying calls. Follow `bolna.md`, or `carriers.md` and
then `voice-worker.md`, for the keys and the set-up. Then, in the ops console:

1. **Addresses** (Platform configuration, Voice engine, Active engine). Webhook base URL and In-call
   actions base URL are public `https://` addresses. On the server, `ENGINE_INTAKE_KEK` is set, and the
   same for api, workers and voice-runtime.
2. **Keys** (Keys and secrets). Press Test on each: the engine's own key, the carrier's, and
   `sarvam_voice_api_key`. `gemini_api_key` and `cartesia_api_key` are the ones used today.
3. **What Google may do with callers' speech** (Language models, In-call data use): `google` is
   confirmed. On both new engines every call is answered through that key.
4. **Rates** (Voice engine, Per-minute rates). Open the new engine's group. Under each rate the vendors'
   published parts are listed with their price pages: add up what **your** invoices or quotes say and
   record it. `Clear minute` is needed before any agent can be published, `Studio minute` before a
   Studio one, `Phone line only` before a call that ends before the agent speaks can be costed. Record
   the number rent too. Cartesia's and Gemini's own prices stay as they are.
5. **The rate card** (Billing and pricing). The card is judged at the engine in use, so look again
   after the switch. Published parts put Clear on Bolna near ₹3.85 a minute before our model.
6. **How many calls at once.** Set the engine's limit to what its vendor, the carrier, Sarvam and
   Cartesia all allow. The smallest is the real one.
7. **Voices.** Refresh the list on the Voices page and add Clear voices for the new engine. Studio
   voices are the same Cartesia voices on every engine.

## 2. Prove it on one test agent

OPERATIONS §2 gates E-1 to E-3 on an agent of our own account. Do not move a client's agent on the
strength of passing tests: the tests use doubles of every vendor.

## 3. The law

The public sub-processor, privacy and DPA pages change on the day of the switch, not before and not
after. The text is in `docs/legal/DRAFT-engine-switch.md`, with what has to be decided first.

## 4. Switch

Use **Ops, Switch engine**. It shows what each engine still lacks, what will move, and which numbers
will not answer on the new engine. Start it, and watch the list: agents move one at a time, each made
and checked on the new engine before the old one is retired. A failure leaves that agent where it
was, working, with the reason beside it and a retry.

**Numbers are the part that needs a person.** A number rented by ThinnestAI cannot answer an agent
on Bolna or on our loop. Rent a replacement, have the client publish it or forward the old one to it,
and only then let the old number go.

## 5. Watch the first hour

- Calls arrive and finish: the Calls list, and `runbooks/calls-stopped.md` if they do not.
- Call results land within a few minutes. `GET /healthz/ready` is green on api and voice-runtime.
- No `engine_minute_rate_unattested` alarm. One means a rate from step 1.4 is missing: record it, and
  know that the calls already metered keep no cost.
- Listen to two recordings from start to end.

## 6. Going back

Switch to the old engine on the same screen. New work goes there at once, and agents already moved are
moved back the same way. Nothing has to be undone by hand, and an agent's old Clear voice returns with
it. **After 31 Dec 2026 ThinnestAI is not somewhere to go back to**: the way back is the other new
engine, so keep its keys, rates and one test agent ready.

## 7. If the engine in use goes down

There is no automatic switch, because moving every client on a vendor's ten-minute outage does more
harm than the outage. The outage alarm names the engine. Check the vendor's status page, and if it
will be hours, do section 4 with the engine you kept ready.
