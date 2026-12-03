# Go live on a new engine, before 31 Dec 2026

ThinnestAI switches off on **31 December 2026**. After that an agent still on it answers nobody. This
is everything left, in order, and who it waits for. Each step is done when its last line is true.

**Which engine.** Our own call loop on Plivo, with Bolna as the spare. The loop's server is in India
(the AI companies it calls may not be), and two
questions that only Bolna's support can answer (gates E-4 and E-8) do not arise. Both can be got ready,
and switching between them later is one button.

**Start steps 1 and 2 today.** They wait for other companies, and nobody here can say for how long.

| | Step | Waits for |
|---|---|---|
| 1 | Accounts and papers | The carrier, the numbers' approval |
| 2 | Agreements | Sarvam, your lawyer |
| 3 | The call loop's server | You, about an hour |
| 4 | Keys and prices | You, about an hour |
| 5 | First real calls | You, half a day |
| 6 | Switch | You, and each client whose number changes |
| 7 | Close ThinnestAI | After the last call there |

## 1. Accounts and papers

- **Plivo**: `carriers.md`, Plivo, steps 1 to 4. The account must be made in the India data region: that
  cannot be changed later.
- **The numbers.** An Indian number is rented in the name of the business that uses it, with its
  documents. ThinnestAI's numbers do not come with us, so **every client needs a new number**. Start it
  now, calls stay where they are: **New numbers** in the ops console, from top to bottom
  (`carriers.md`, Numbers in each client's name). File our own business first, with a certificate that is
  signed and sealed, and use its number for the tests.
- **Sarvam, Google and Cartesia** accounts with money and enough calls at once (gate E-10).
- **Bolna**, as the spare: `bolna.md`, steps 1 and 2.

Done when our own number is rented, and New numbers shows no client waiting for us.

## 2. Agreements

- Sarvam will hear every caller, and its terms let it train on what it hears unless an order form says
  otherwise. Get the form signed, or decide in writing to go on without it (gate E-5).
- A data processing agreement with each company the engine uses, and the public pages' new text read by
  your lawyer: `docs/legal/DRAFT-engine-switch.md` (gate E-6).

Done when the text is signed off. It is published on the day of step 6, not before.

## 3. The call loop's server

`voice-worker.md`, "Start it on our own server". This says what is missing at any point:

```
cd /var/www/calevate
sudo -u calevate env ROOT_DOMAIN=calevate.tech scripts/voice-loop-check.sh
```

Today's server takes 10 calls at once beside everything else on it. More than that: a server of its own,
or Pipecat Cloud.

Done when the check says nothing is missing.

## 4. Keys and prices

In the ops console: **Switch engine**, then **Set up** beside the engine, from top to bottom
(`engine-switch.md`, section 1). Test each key before saving it. The prices are what your own invoices
or quotes say, the phone line included; without a Clear price no agent can be published.

Done when every step on that page has its tick and **Check now** answers for each account.

## 5. First real calls

On the same page, **Try it with one agent**, with an agent of our own account and the number from step 1.

1. Call it, and have it call you, in Telugu (gate E-2).
2. Ask never to be called again. Book a time. Ask something only the business's knowledge answers. Ask for
   a person. Ask whether it is an AI and whether the call is recorded: it must say yes to both (gate E-3).
3. Read what the console made of each call: the words, the recording, the minutes, the cost.

Write the results in OPERATIONS §2 beside each gate. Fix what is wrong before step 6. Nothing so far
touches a client.

Done when E-1 to E-3 have passed on the engine you will switch to.

## 6. Switch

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

## 7. Close ThinnestAI

`engine-switch.md`, section 7. Copy what you want to keep of its invoices first, and ask about the wallet's
balance. Keep the spare engine's keys, prices and one test agent ready: from then on it is the only other
place to go.
