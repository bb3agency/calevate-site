# Switching the voice engine

`ENGINE` decides where NEW work goes: `pipecat` (our own call loop with Plivo, production, D-1125) or
`bolna` (the backup engine, kept ready, `bolna.md`).
Changing it moves nothing that already exists (D-1097, TRD §5.0):

- a call in progress finishes, is recorded and is billed on the engine it started on;
- a live agent keeps answering on the engine that made it until it is moved;
- a phone number stays with the engine or carrier that rents it.

## 1. Get the new engine ready

Do all of this while the engine in use is still carrying calls. Ops console, **Switch engine**, then **Set up**
beside the engine. Each thing it needs is a step on that page, with the keys and settings that finish it.
`bolna.md`, `carriers.md` and `voice-worker.md` say where each value comes from. The call loop's shared
secret is ours: **Make one** on its row, copy it, and put it on the loop's server too.

1. **Account key or phone carrier, and where our call loop runs.** Press **Test with the vendor**
   before saving a key.
2. **Hearing, thinking and voice keys.** `gemini_api_key` and `cartesia_api_key` are the ones used today.
3. **What Google may do with callers' speech.** On both engines every call is answered through that key.
4. **Language model.** The model calls answer with needs its price. Publishing refuses one without, so
   every agent would be left behind.
5. **Our address for call results.** Both addresses are public `https://` ones. On the server,
   `ENGINE_INTAKE_KEK` is set, and the same for api, workers and voice-runtime.
6. **Price per minute.** Under each rate the vendors' published parts are listed with their price pages: add
   up what **your** invoices or quotes say and record it. `Clear minute` is needed before any agent can be
   published, `Studio minute` before a Studio one, `Phone line only` before a call that ends before the agent
   speaks can be costed. On Bolna and our own loop the step is not ready without `Phone line only`: it is
   also what the line costs after a person takes a call over, and such a call has no cost without it. The number rent is on Platform configuration, Per-minute rates.
7. **Clear voices switched on.** Get its voices, then switch on at least one in every language an agent
   speaks: without one the agent speaks it with another language's accent, and the switch preview says so. Studio voices are the same Cartesia voices on every engine.

Then press **Check now**: it asks the phone company or Bolna, our call loop, Sarvam, Google and Cartesia
whether each answers with the key saved here, and on Bolna it also names which of those keys Bolna holds as
ours (`bolna.md`, step 3). A tick on a step says only that something is saved.

**The rate card** (Billing and pricing) is judged at the engine in use, so look again after the switch.
Published parts put Clear on Bolna near ₹3.85 a minute before our model. **How many calls at once** is the
smallest of what the engine's vendor, the carrier, Sarvam and Cartesia allow.

## 2. Prove it on one test agent

On the same page, **Try it with one agent** moves one agent there and leaves every other where it is.
Choose one of our own account, run OPERATIONS §2 gates E-1 to E-3 on it, then **Move back**. Until
then it stays there: saving it, publishing it, a repair or a test call never moves it back by itself. Do not move a client's agent on the
strength of passing tests: the tests use doubles of every vendor.

## 3. The law

The public pages for our own loop are privacy revision 29, DPA revision 19, sub-processors revision 26
and terms revision 20; they ship with the release that removes the retired engine, after the founder
signs them off (`docs/legal/DRAFT-engine-switch.md`, the sign-off record). Bolna is already on them as
the backup, so switching to Bolna needs only the notice DPA clause 5 promises.

## 4. Switch

Nothing has to be edited on the server: an engine chosen here wins over `ENGINE` in `.env` (D-1121).
After the switch, change that line to the new engine all the same: a release from before 0.11.0 goes by it.

Use **Ops, Switch engine**. It shows what each engine still lacks, what will move, and which numbers
will not answer on the new engine. Start it, and watch the list: agents move one at a time, each made
and checked on the new engine before the old one is retired. A failure leaves that agent where it
was, working, with the reason beside it and a retry.

**Numbers are the part that needs a person.** A number Bolna rents cannot answer an agent on our
loop, and a number of a carrier Bolna is not connected to cannot answer one on Bolna. Rent a replacement, have the client publish it or forward the old one to it,
and only then let the old number go. A campaign whose number stayed behind calls from another of the
client's numbers on the new engine; with none there it stops calling, says so on the campaign and in the
client's Needs attention, and goes on by itself once the client has one. The switch screen says
how many clients are not on a new number yet and opens **New numbers**, the one list of who they are and
what is next for each: its documents, the approval, the number, its callers (`carriers.md`).

**The client then confirms the new number** (Verify your business, Calling numbers). Until it does, every
call it would place is refused by law (D-941); its campaign and Needs attention say so, with the button.

**Voices.** Each engine lists its own share of Sarvam's voices. The preview reads that list first and
names every agent whose voice changes; one on a voice the new engine lacks is given the nearest.

## 5. Watch the first hour

- Calls arrive and finish: the Calls list, and `runbooks/calls-stopped.md` if they do not.
- Call results land within a few minutes. `GET /healthz/ready` is green on api and voice-runtime.
- No `engine_minute_rate_unattested` alarm. One means a rate from step 1.6 is missing: record it, and
  know that the calls already metered keep no cost.
- Listen to two recordings from start to end.

## 6. Going back

Switch to the old engine on the same screen. New work goes there at once, and agents already moved are
moved back the same way. Nothing has to be undone by hand, and an agent's old Clear voice returns with
it. Keep the other engine's keys, rates and one test agent ready, so going back is always possible.

## 7. When the old engine is gone for good

After its last day, or once our account there is closed, what moved agents left behind can never be
cleared up by asking it. Move every agent first, then open that engine's **Set up** page and press
**This engine is gone**. It refuses while a client would be left with no number that answers: finish those
under **New numbers** first. If the engine is dead already and nothing can be saved, **Give it up anyway**
goes on, with a confirmation of its own. It closes what is left in our records (agents, knowledge copies, numbers) and
clients stop paying for those numbers. The vendor is not told: give up any number it still rents us in its
own console first.
Recordings we have not copied yet go with it, and are no longer asked for: clear any missing-copy alarm first.

Our checks stop asking it from then on, whatever key is still saved: its name is on **Engines that are gone**
(`closed_engines`, Platform configuration). Trying it with an agent or switching to it takes it off again. Its
key can go when convenient (Platform configuration). Removing a key alone also stops the number charges, but
leaves the records.

## 8. If the engine in use goes down

There is no automatic switch, because moving every client on a vendor's ten-minute outage does more
harm than the outage. Each engine has its own outage: the healer judges every engine an agent, line or
campaign is still on, opens one incident per engine (`engine_outage:<engine>`) and holds only the
answering agents on the engine that failed, so agents still on another engine keep answering. The admin
healer screen names the engine. Check the vendor's status page, and if it will be hours, do section 4
with the engine you kept ready.

## 9. From the server's release to the one without ThinnestAI

**Where this stands.** With no client live, the 18 Dec 2026 rename closed ThinnestAI outright
instead of steps 3 and 4: `closed_engines` is `thinnest`, and the server's `.env` has
`ENGINE=pipecat` and no `THINNEST_API_KEY` (`whyb-cutover.md`, "Record of the 18 Dec 2026 run",
step 0). The record does not say whether the other three lines step 6 names are gone; step 6's
`grep` answers it before step 7. Production runs the rename
release, `84416235b`. Step 7, the release with migration `b09d73b61bbc` re-chained onto
`d1f7b3e95a20`, and step 8 are what is left.

The release with D-1124 has no ThinnestAI engine: a handle ThinnestAI issued resolves to no engine
there and is left as it is in our records. So it may reach production only once nothing of ours still
runs on ThinnestAI, and production goes there in **two** deploys. Production runs 0.10.1 (`35401a454`),
which cannot make the switch:

| Needed | 0.10.1 | 0.11.0 (`7045cf5ce`) |
|---|---|---|
| The switch button while `.env` names `ENGINE` | refused: there the line wins over the console | yes (D-1121) |
| **New numbers** | not there | yes |
| **This engine is gone** saves that it was pressed (`closed_engines`) | no | yes |

In this order. A push to `production` deploys at once, so each push is the founder's to say.

1. **Deploy 0.11.0**, leaving `.env` as it is (it still needs `ENGINE=thinnest` and
   `THINNEST_API_KEY`): `git push origin 7045cf5ce:refs/heads/production`. Nothing moves: every call stays
   on ThinnestAI.
2. **Get our own call loop ready and prove it** (sections 1 and 2) on 0.11.0. What only the release after
   it has is marked in `plivo-founder-checklist.md`; none of it is needed for the switch. Run the loop
   on our own server: 0.11.0 has no **Where the call loop runs** and no Pipecat Cloud page.
3. **Switch** (sections 4 and 5), with every client on a number of ours that answers on the loop. Do this
   and the steps below close together: the public pages that name the new companies come with step 7,
   and after the switch ThinnestAI is only somewhere to go back to until step 5.
4. **Wait for ThinnestAI's last calls to settle and their recordings to be copied** into our own store,
   and clear every missing-copy alarm: step 5 stops asking ThinnestAI for them.
5. **Press This engine is gone for ThinnestAI** (section 7). If its page has no such button, its last
   agents and numbers are already closed and there is nothing to press. The next deploy still wants it
   said: Platform configuration, **Engines that are gone**, type `thinnest`, save.
6. **Then edit the server's `.env`**: set `ENGINE=pipecat`, and delete `THINNEST_API_KEY`,
   `THINNEST_API_BASE_URL`, `THINNEST_DEVELOPER_WORKSPACE_ID` and `THINNEST_ACTION_SOURCE_IPS`. The new
   release refuses to boot with any of the four. The running containers read `.env` only when a deploy
   makes them again, so the edit changes nothing until step 7.

   ```
   sudo -u whyb nano /var/www/whyb/.env
   sudo -u whyb grep -cE '^(ENGINE=thinnest|THINNEST_(API_KEY|API_BASE_URL|DEVELOPER_WORKSPACE_ID|ACTION_SOURCE_IPS)=)' /var/www/whyb/.env
   ```

   The second line must print `0`.
7. **Deploy the new release**: push its commit to `production`.
8. **Straight after it**, call one of our numbers and have it call you. From this release voice-runtime
   refuses a Plivo request without Plivo's signature (`carriers.md`, Plivo, step 6), which no test has
   proved on the real account. Then do the rest of `plivo-founder-checklist.md`.

The deploy in step 7 refuses to go ahead otherwise, before migrations and before any container is
swapped. Nothing has changed then but the checkout: put right what it names and run the deploy again
(Actions, Deploy, Re-run).

- `scripts/check_deploy_env.py` refuses `ENGINE=thinnest` (`engine_retired`) and any of the four lines
  (`retired_env_key`).
- `scripts/check_engine_retired.py` reads the database and refuses while the engine saved on Switch engine
  is `thinnest`, while ThinnestAI left records and `closed_engines` does not name it, or while a
  ThinnestAI call has not settled. It also prints how many answered ThinnestAI calls have no copied
  recording; it cannot tell a missing copy from a call that was never recorded, so that count does not
  stop the deploy. The `migrate` service of `compose.prod.yml` runs it, so the deploy script 0.11.0 left on
  the server runs it too.

**Going back** after step 7: to 0.11.0 and no further (`deploy-failed.md` 4b). Calls stay on our own loop.
