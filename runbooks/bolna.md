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
6. Set **Tell us when the Bolna wallet is low**, in dollars. It is read every hour; 0 switches it off.
   Press **Check now** on the set-up page: it shows the wallet and how many calls Bolna runs at once.
7. Record the rates (`engine-switch.md`, Price per minute). Bolna's own fee is $0.02 a minute while all three legs
   run on our keys (`frequently-asked-questions.md`). Wait a minute before the first
   call: the workers read new rates twice a minute, and a call settled before that has no cost.

## When something is wrong

| What you see | Look at | Do |
|---|---|---|
| Nothing is dialled; `engine_dial_setup_refused` | The reason in the alarm | `insufficient_balance`: add money in Bolna. `caller_id_rejected`: the number is not on this account. `account_suspended`: write to support@bolna.ai |
| `bolna_wallet_low` | The wallet on Bolna's Account page | Add money. With none, Bolna takes a dial and refuses it a moment later. Nobody on a campaign's list loses a try, and no call is placed, until there is money again |
| `bolna_call_limit_lower` | Total concurrency on Bolna's Account page; with a SIP trunk, its channel count | Lower **Simultaneous calls on the Bolna account** to that figure, or ask Bolna for more. A dial Bolna refused for this rang nobody: the person keeps the attempt and is tried again |
| `engine_own_key_not_used` | Settings, Integrations in Bolna | A call ran on Bolna's own provider key and Bolna bills it. Save that provider's key in our console again |
| `engine_agent_settings_repaired` | What it names | Somebody changed an agent on Bolna's screen, or who takes the calls changed. Ours was put back within half an hour. If the same agent is named every half hour, Bolna returns a setting in a form we do not expect: tell a developer which |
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

## Prove the whole path without Bolna

`uv run python scripts/walk_bolna.py`, between 09:00 and 21:00 IST, with Docker running. It builds our API,
both workers, voice-runtime, Postgres, Redis and the recording store in containers of its own, with a
stand-in for Bolna that refuses any request and any answer Bolna's reference does not describe. Nothing
reaches a real company and no real key is read. It takes about ten minutes, prints one line for each thing
proved and removes everything it made. `--list` names the parts, `--only campaign,care` runs some,
`--keep` then `--again` repeat on the same containers, `--down` removes them.

It proves: the keys and Check now; a call in and a call out, to the rupee; events that come early, late,
twice or never; in-call actions, opt-out and a hand-over; numbers; a campaign; a busy Bolna, an empty
wallet and a lost answer; an agent changed on Bolna's screen; erasure.

Only a real account can prove:

- which storage address a recording redirects to, and how long its link lasts. The page says the
  endpoint "returns" a link that expires in 24 hours (`changelog/may-2026.md`), not whether as a
  redirect or in a body; we follow a redirect only;
- whether the hosted version fills `{"$var": name}` in a tool's request, as its source does;
- whether Bolna names our own keys in a call's cost the way its example does;
- whether `completed` can come before a handed-over leg ends, and whether `conversation_duration` leaves
  that leg out;
- whether a second number on one Exotel account maps to its own agent;
- how long Bolna waits for a tool's answer before the agent goes on without it: no page says. A client's
  own action is answered inside about eight seconds (two to read the live call, six for the action),
  and a knowledge search inside about a second and a half;
- that the account's phone number masking is off. With it on, `user_number` arrives as
  `+919*******10` (`agnost.md`, "Phone number masking"); an in-call opt-out reads the phone
  company's number first, but whether the caller lookup's `contact_number` and `telephony_data`
  are masked too is not said, and a masked caller is a stranger to the lookup;
- what a caller hears after switching language: each language's entry may carry its own
  `system_prompt` and ours carry none, so the agent's own prompt (with its truthful answers)
  should stay in force, but `customizations/multilingual-config-reference.md` does not say what an
  entry without one runs on. Ask a test call a question in the second language, then whether it
  is an AI;
- whether `hangup_after_silence: 0` means "never", as Bolna's open source reads it. The reference
  gives only a default of 10 seconds (`api-reference/agent/v2/create.md`, `ConversationConfig`),
  and an agent with no silence limit set is sent 0. Stay silent on a test call for a minute;
- whether `wallet` in `GET /user/me` is dollars, as the low-wallet alarm reads it: `user/info.md`
  names no unit, and every cost on a call is in cents (`post-call/execution-payload.md`). Compare
  it with the balance on Bolna's Account page;
- whether `stopped` means a call that never rang: the status list says "Manually stopped via API"
  (`api-reference/errors.md`) and the execution page "Call stopped mid-execution"
  (`executions/get_execution.md`), so a stop is counted as prevented only from the stop route's own
  answer;
- on a SIP trunk, who answers a number we took off its agent: the trunk's
  `default_inbound_agent_id`, when one is set on Bolna's screen (`trunks/assign_agent.md`). Leave
  it empty on every trunk.

Check each on the first test calls (`engine-switch.md`, Try one agent).
