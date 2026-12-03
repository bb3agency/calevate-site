# Bolna (`ENGINE=bolna`)

Bolna hosts the call. Sarvam hears, our Gemini answers, and the voice is Sarvam (Clear) or Cartesia
(Studio), all on our own keys (D-1097). Vendor facts are from
`bolna-findings/snapshots/2026-12-02/pages/docs/`, read on 2 Dec 2026. The adapter is
`apps/api/engine/bolna.py`.

**Two things to know before choosing it.**

- **Calls run on servers in the United States.** Connecting any key of ours sends a call there
  "regardless of other configuration settings" (`enterprise/indian-server-configuration.md`), and we
  connect three. Whether an Indian number may be carried that way is OPERATIONS gate E-8. Our own loop
  in Mumbai does not raise the question.
- **It has no way to delete one call** through its API (gate E-4).

## Set it up

1. Make an account at platform.bolna.ai. Add money: **+** beside the wallet, INR, from $10. An unpaid
   account can call only verified numbers, two at a time.
2. Settings, Developers: make an API key. In our ops console, Keys and secrets, save it as
   `bolna_api_key` and press Test.
3. Save `sarvam_voice_api_key`, `gemini_api_key` and `cartesia_api_key` in our console. We put them into
   Bolna. **Check** Settings, Integrations in Bolna: Sarvam, Google and Cartesia must all be listed. With
   one missing, Bolna uses and bills its own.
4. The phone line. Either connect our Plivo or Exotel account under Integrations in Bolna
   (`carriers.md`), or let Bolna rent numbers. Set **Phone carrier Bolna uses** in our console to match.
   An Indian number needs the business's documents approved first.
5. Set **Simultaneous calls on the Bolna account** to the total concurrency on Bolna's Account page.
6. Record the rates (`engine-switch.md`, Price per minute). Bolna's own fee is $0.02 a minute while all three legs
   run on our keys (`frequently-asked-questions.md`).

## When something is wrong

| What you see | Look at | Do |
|---|---|---|
| Nothing is dialled; `engine_dial_setup_refused` | The reason in the alarm | `insufficient_balance`: add money in Bolna. `caller_id_rejected`: the number is not on this account. `account_suspended`: write to support@bolna.ai |
| Calls end early; `engine_own_key_failed` | Which provider it names | That provider's balance, limit and key. Save a new key in our console, then check Bolna's Integrations page |
| Calls finish but no result arrives | voice-runtime's logs for refused events | Bolna signs nothing. An event must come from an address in **Where Bolna's call events come from** and carry the secret in the address we gave the agent. If Bolna announced new addresses, put them in that setting. Results are also read back on a schedule, so none is lost while you look |
| An agent cannot book, look up or opt someone out | The agent's tools in Bolna | Publish the agent again. Our tools are put back on every publish |
| Publishing says the voice is not offered | Whether Bolna lists the voice for the agent's language | Choose another voice. A Bulbul v4 voice speaks one language only |
| Calls wait before dialling | Account page, ongoing calls against the limit | Bolna queues what is above its limit and dials it as calls finish. Lower our setting to its figure |
| The bill is higher than our cost | One call's cost breakdown in Bolna | A charge on the transcriber, model or voice line means that leg ran on Bolna's key. See step 3 of the set-up |

## Changing the key

Make the new key in Bolna, save it in our console, press Test, then delete the old one in Bolna. The next
request uses the new one. Nothing is restarted.

## Someone asks to be erased

Our own copies are erased by the ordinary job. For Bolna's copy, write to support@bolna.ai with the call
ids (the part after `bolna:`), and record their answer in the request. It is not done until they say so in
writing (`processor-erasure.md`).
