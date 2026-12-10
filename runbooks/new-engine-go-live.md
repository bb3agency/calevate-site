# Go live on Bolna, before 31 Dec 2026

ThinnestAI switches off on **31 December 2026**, and an agent still on it then answers nobody. This
is everything left, in order, and who it waits for. Each step is done when its last line is true.

**Which engine.** Bolna, the founder's choice (9 Dec 2026, D-1124). Our own call loop on Plivo or
Exotel stays the second engine: switching to it later is one button. Choosing Bolna puts two questions
only Bolna's support can answer on the path: how it deletes one call (gate E-4) and whether calls on
Indian numbers may be carried on its United States servers (gate E-8). `bolna.md` has the rest.

**Start steps 1 and 2 today.** They wait for other companies, and nobody here can say for how long.

| | Step | Waits for |
|---|---|---|
| 1 | Accounts and papers | Bolna, the carrier, the numbers' approval |
| 2 | Agreements | Bolna and Sarvam, your lawyer |
| 3 | Keys and prices | You, about an hour |
| 4 | First real calls | You, half a day |
| 5 | Switch | You, and each client whose number changes |
| 6 | Close ThinnestAI | After the last call there |
| 7 | The second engine | You, when there is time |

## 1. Accounts and papers

- **Bolna**: `bolna.md`, Set it up, steps 1 and 2: the account, money in the wallet, the API key.
- **The phone line.** Connect our Plivo (or Exotel) account under Integrations in Bolna, or let Bolna
  rent numbers (`bolna.md`, Set it up, step 4). For Plivo: `carriers.md`, Plivo, steps 1 to 4. The
  account must be made in the India data region: that cannot be changed later.
- **The numbers.** An Indian number is rented in the name of the business that uses it, with its
  documents. ThinnestAI's numbers do not come with us, so **every client needs a new number**. Start it
  now, calls stay where they are: **New numbers** in the ops console, from top to bottom
  (`carriers.md`, Numbers in each client's name; on Bolna, `bolna.md`, A client buys its own number).
  File our own business first, with a certificate that is signed and sealed, and use its number for the
  tests.
- **Sarvam, Google and Cartesia** accounts with money and enough calls at once (gate E-10).

Done when our own number is rented, and New numbers shows no client waiting for us.

## 2. Agreements

- Sarvam will hear every caller, and its terms let it train on what it hears unless an order form says
  otherwise. Get the form signed, or decide in writing to go on without it (gate E-5).
- A data processing agreement with each company the engine uses, and the public pages' new text read by
  your lawyer: `docs/legal/DRAFT-engine-switch.md` (gate E-6).
- Bolna's answers on deleting one call (gate E-4) and on carrying Indian numbers (gate E-8).

Done when the text is signed off and both gates have Bolna's written answer. The text is published on
the day of step 5, not before.

## 3. Keys and prices

In the ops console: **Switch engine**, then **Set up** beside Bolna, from top to bottom
(`engine-switch.md`, section 1; `bolna.md`, Set it up, steps 3 to 7). Test each key before saving it.
The prices are what your own invoices or quotes say, the phone line included; without a Clear price no
agent can be published.

Done when every step on that page has its tick and **Check now** answers for each account.

## 4. First real calls

On the same page, **Try it with one agent**, with an agent of our own account and the number from step 1.

1. Call it, and have it call you, in Telugu (gate E-2).
2. Ask never to be called again. Book a time. Ask something only the business's knowledge answers. Ask for
   a person. Ask whether it is an AI and whether the call is recorded: it must say yes to both (gate E-3).
3. Listen for what no test of ours can prove. Bolna ignores some agent settings (`docs/ENGINE-PARITY.md`,
   Agent settings a call ignores); the lines marked *own loop* test those and are for step 7.
   - Say "haan ji", "avunu", "hmm" while it talks. It goes on. Say "wait" or "aagandi". It stops.
   - Say your mobile number in two halves. It waits for the rest.
   - Answer with one short "haan" or "no". It hears you.
   - Call from beside a fan, a road and a television, and once with somebody else talking in the room.
     Two voices on one phone cannot be told apart; note what it does.
   - Put the phone on speaker. It does not answer itself.
   - Have it read you a phone number, a price, a date and a time, in Telugu, Hindi and English, on a
     Clear voice and on a Studio one.
   - Change language in the middle. The voice changes with you and nothing is cut off.
   - Listen to the first and the last word of each reply. Neither is clipped.
   - *Own loop:* leave a question unanswered for five seconds. It asks once more, in other words.
   - *Own loop, or Bolna on Plivo:* switch the office sound on for one call. If it does not sound like an
     office, leave it off.
4. Read what the console made of each call: the words, the recording, the minutes, the cost.

Write the results in OPERATIONS §2 beside each gate. Fix what is wrong before step 5. Nothing so far
touches a client.

Done when E-1 to E-3 have passed on Bolna.

## 5. Switch

Aim for **a quiet morning before 24 December**, so a week is left for what turns up.

1. Publish the legal text (step 2).
2. **New numbers**: every client has its number and has confirmed it ("It answers after the switch"). One
   that has not keeps its old number, which works until 31 December and not a day longer.
3. `engine-switch.md`, sections 4 and 5: start the switch, watch the agents move, then the first hour.
4. **New numbers** again: *Write to all*. Each client sends its callers to the new number, forwarding tested,
   and says so.
5. Give up each old number where the list says so. Its rent stops.

Going back is the same button (section 6), and it works only until 31 December.

Done when no agent is left on ThinnestAI and two recordings have been heard from start to end.

## 6. Close ThinnestAI

`engine-switch.md`, sections 7 and 9: copy the recordings and call results of ThinnestAI's calls, then
press **This engine is gone** for it. The release that takes ThinnestAI out of the code (D-1124) deploys
only after both. Copy what you want to keep of its invoices first, and ask about the wallet's balance.

Done when `uv run python -m scripts.check_engine_retired` passes on the server.

## 7. The second engine

Our own call loop is the place to go if Bolna fails. Get it ready once Bolna carries the calls:

- The loop's server: `voice-worker.md`, "Start it on our own server". This says what is missing at any
  point:

  ```
  cd /var/www/calevate
  sudo -u calevate env ROOT_DOMAIN=calevate.tech scripts/voice-loop-check.sh
  ```

  Today's server takes 10 calls at once beside everything else on it. More than that: a server of its
  own, or Pipecat Cloud.
- Its **Set up** page and one test agent, as in steps 3 and 4, including the *own loop* lines.

Done when the check says nothing is missing and E-1 to E-3 have passed on our own loop too.
