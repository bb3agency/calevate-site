# Moving to our own call loop: where we are

Started 13 Dec 2026 on release 0.11.0. Tick each step as it is done and delete this file once every
agent has moved. The full runbooks are `voice-worker.md` (the loop), `plivo-founder-checklist.md`
(Plivo) and `engine-switch.md` section 9 (the whole order).

**ThinnestAI is already closed on our side (18 Dec 2026, at the rename, before any client was
live):** the server's `.env` has `ENGINE=pipecat` and no `THINNEST_API_KEY`, and `closed_engines`
is `thinnest` (`whyb-cutover.md`, record, step 0). So no agent answers a call until the steps below
are done. Plivo's business KYC takes the longest and is out of our hands, so send it first.

## Done

- [x] **0.11.0 is live** (13 Dec, commit `7045cf5ce`). Calls still go through ThinnestAI.
- [x] **The WHYB Voice release is live** (18 Dec, commit `84416235b`), with ThinnestAI closed (above).
- [x] **The server has room**: 33 GB of disk and about 2 GB of memory free.
- [x] **The shared secret** is in the console and in `.env.voice` on the server, and our API accepts it.

## Left, in this order

Commands run on the server, logged in as `d_user`. Each is safe to run again.

- [ ] **1. Plivo.** Business KYC, then upgrade, add credit and set the balance emails
      (`plivo-founder-checklist.md`, section 1). Nothing below has to wait for it until step 6.

- [x] **2. The address, in Cloudflare.** DNS, Records, Add record: same type and content as the `api`
      record, name `voice`, **Proxied**. Change no other record.

- [x] **3. Let phone traffic past Cloudflare's checks.** Security rules, the rule
      **Machine traffic - never challenge**: add `or (http.host eq "voice.whybvoice.com")` to its
      expression. A phone company cannot answer a browser challenge, so without this a call could be
      cut off before it starts.

- [ ] **4. Start the loop.** It builds for some minutes.

      ```
      cd /var/www/whyb && sudo -u whyb scripts/vps-deploy.sh --no-pull voice-worker
      ```

- [ ] **5. Open its address.** The first run stops and prints `sudo install` lines for the new nginx file. Run the
      lines it prints, then this same command again.

      ```
      cd /var/www/whyb && sudo -u whyb env ROOT_DOMAIN=whybvoice.com TLS_LIVE_DIR=/etc/ssl/whyb/live ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key CF_ORIGIN_PULL=$(grep -om1 'origin-pull-[a-z]*' /etc/nginx/conf.d/whyb-site.conf | cut -d- -f3) scripts/vps-deploy.sh --no-pull nginx
      ```

      Then check everything. The last line must say `Nothing is missing.` It also opens a
      call's WebSocket at `wss://voice.whybvoice.com/ws/plivo` through Cloudflare and nginx, and
      says which of the two refuses it if one does.

      ```
      cd /var/www/whyb && sudo -u whyb scripts/voice-loop-check.sh
      ```

- [ ] **5b. Prove each layer.** `voice-worker.md`, "Before the first real call", steps 1 to 8: the
      Cloudflare settings nothing on the server can read (Bot Fight Mode off, WebSockets on), then
      DNS, certificates, the WebSocket opening, the loop, its room, and one measured call with no
      carrier. That section also lists what only the first real Plivo call can show.

- [ ] **6. The admin console.** Ops, Switch engine, **Set up** beside Our own call loop: set "Address of
      our call loop" to `wss://voice.whybvoice.com` (set on 18 Dec 2026), fill in the keys and prices it lists (the Plivo ones
      are in `plivo-founder-checklist.md`, section 2), then press **Check now**. Leave
      "Pipecat Cloud name of our call loop" empty: with it filled in, Check now ticks the loop without
      asking it. Leave "Simultaneous calls on our call loop" at 10, which is what this server takes.

- [ ] **7. Numbers.** Admin, New numbers: file the papers for our own number and each client's.
      - Choose **Our own call loop** under "Get new numbers on" if it offers a choice.
      - A client with no number yet is not on that list in 0.11.0. Rent its number in Plivo's console and
        give it from the client's Numbers page, **Add a number**, **One we have**; then it is listed.
      - Buying inside our console stays shut until the reference of our written permission to supply
        numbers is saved (Platform configuration, Credentials and keys, Number Resale Authorization). Without one, rent in Plivo's
        console under the client's application and give it the same way.
      - 0.11.0 prints Plivo's rupee rent with a dollar sign: "$200 a month" is ₹200. What a number costs
        us is counted from the rent you record in Per-minute rates, not from this figure.

- [ ] **8. One test agent.** On the Set up page, **Try it with one agent**, using an agent of ours. One
      real call in and one real call out: answered, heard, in good Telugu, and the recording, summary
      and charge on the call's page. Then **Move back**.

- [ ] **9. Switch everyone**, then the rest of `engine-switch.md` section 9.

**Already done at the rename:** `engine-switch.md` section 9 steps 5 and 6 (ThinnestAI named in
**Engines that are gone**, and `ENGINE` and `THINNEST_API_KEY` in the server's `.env`; run
step 6's `grep` to see the other three lines are gone). Section 9 step 7, the release that drops
ThinnestAI's tables (migration `b09d73b61bbc`), is still to ship (`whyb-cutover.md`, "Still open").

## If something is in doubt

The check in step 5 changes nothing, never prints the secret, and names what is missing.

Never send the secret to anybody. If it is seen, make a new one with the command in `voice-worker.md`,
step 2. Before any call uses the loop that costs nothing.
