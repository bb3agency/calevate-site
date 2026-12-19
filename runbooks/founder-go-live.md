# Going live: the founder's list, in order

Every key, setting and vendor step left before WHYB Voice takes real calls and payments. Work from the
top; tick each line when done. **Secrets are typed by the founder, only into the admin console**: never
in a chat, a file or the server's `.env`. Nothing new goes into `.env`.

State on 19 Dec 2026. "After the next release" means the live version does not have it yet.

## A. The first real call

- [ ] **1. Pipecat Cloud key.** pipecat.daily.co, organisation WHYB Voice: API Keys, **Private**, Create key.
      Save it in admin console > Platform configuration > Credentials and keys > `pipecat_cloud_private_key`, then Test.
- [x] **2. Where calls run** (19 Dec 2026, set together on the call loop's page): where it runs, Pipecat Cloud;
      address `wss://ap-south.api.pipecat.daily.co`; name `whyb-voice-worker.whyb-voice`. The secret set stays at its default.
- [ ] **3. Plivo keys.** From Plivo's home page: Auth ID into the call loop's page, Auth Token into
      `plivo_auth_token` (Credentials and keys), then Test.
- [ ] **4. Sarvam key.** Into `sarvam_voice_api_key`: it hears callers on every call and speaks the Clear voice.
- [ ] **5. Gemini key.** Switch engine named only the Sarvam key as missing on 19 Dec 2026, so `gemini_api_key` is
      already in. Check that it shows as installed; type nothing if so.
- [ ] **6. Cartesia key**, only to sell Studio: `cartesia_api_key`. Check whether it shows as installed first.
- [ ] **6b. Gnani key**, only to sell its Clear voices (after the next release): `gnani_api_key`, then Test. The steps after
      it are in order on the Gnani card of the Voices page (`voice-worker.md`, "Gnani voices"). Keep the Sarvam key.
- [ ] **6c. Hear Gnani on your own phone.** Gnani card, **Test on chosen accounts**: choose an account you own, give one
      of its agents a Gnani voice, publish, ring it. No notice to clients is needed for this, and no other client sees it.
- [ ] **6d. Then, if you want it for everyone**: email clients 30 days before, with the wording waiting for you to approve.
- [ ] **7. Prices**, as Plivo's Pricing tab showed on 19 Dec 2026: line minute `carrier` ₹0.376; number rent
      `carrier_number_month` ₹200. Then the Clear minute, from Sarvam's own price page. Leave **Currency of Plivo's
      price list** unset until the price screen's figures are compared with Plivo's console: the same means
      rupees, about eighty times smaller means dollars.
- [ ] **7a. Right after the deploy: what Plivo counts in.** Platform configuration > Voice engine > Phone carrier:
      **What Plivo's balance is counted in** = US dollars, and **Plivo's rupees for one dollar** = 80. Reason for both:
      "Plivo's API said 12.5 where its console showed ₹1,000 on 19 Dec 2026". Then **What Plivo's number rents are
      counted in** = US dollars; reason: "2.50 from the API for a number Plivo's console rents at ₹200, 19 Dec 2026".
      Until then the balance shows with no currency, no low-balance alarm can ring, and our number's rent reads
      "2.50 (currency not known)". Leave what call charges are counted in unset: no call has proved it yet.
- [ ] **8. Send the loop its secret.** Ops > Pipecat Cloud: **Check the account**, then **Sync secret**.
- [ ] **9. Deploy the call loop** (Claude): `voice-worker.md`, "Start it on Pipecat Cloud", step 5.
- [ ] **10. On the server**, so a deploy never starts a second loop there, and git uses the new address:
      `cd /var/www/whyb && sudo -u whyb mv .env.voice .env.voice.off && sudo -u whyb git remote set-url origin https://github.com/bb3agency/whyb-voice.git`
- [ ] **11. Plivo account.** KYC is approved. Left: upgrade to Professional; add credit and balance alerts; buy one
      number; Organization settings > Voice settings > basic auth for recording URLs.
- [ ] **12. Ask Plivo in writing** whether India calls are billed per 30 or per 60 seconds. On 19 Dec 2026 its plan page
      said "₹0.19 / 30 sec" and its Pricing tab "Billing interval: 60 seconds". We charge clients in 30-second steps.
- [ ] **13. Complaints address.** Admin console > Call complaints > Show the callback address: paste it into Plivo,
      Phone Numbers > UCC.
- [ ] **14. Check now**, then one test agent: one real call in and one out (`voice-worker.md`, "Before the first real call").

## A2. Moving the calls to our own server, before clients go live

Costs a fixed rent instead of Pipecat Cloud's fee on every minute
(`docs/evidence/cost-per-minute-2026-12-19.md`, section 4). Each step's command is in `voice-worker.md`,
"A server of its own", under the same number. Nothing changes for a caller until A2-11.

- [ ] **A2-0. Buy it**: what and where, with prices read on 19 Dec 2026, is `docs/VOICE-WORKER.md`, "What to buy".
- [ ] **A2-1 to A2-3.** Reach it, let it read the code (a read-only deploy key), run the set-up.
- [ ] **A2-4 to A2-6.** Its settings, the certificate Cloudflare signs, and our own Cloudflare only.
- [ ] **A2-7, A2-8.** Point `voice` at it in Cloudflare, proxied. Start the loop. `Nothing is missing.`
- [ ] **A2-9.** Its GitHub runner, then the Variable `VOICE_SERVER_ENABLED` = `true`.
- [ ] **A2-10.** Console, Where our call loop runs: save its address, **Check**, then one test call there.
- [ ] **A2-11. Move calls here.** The same button beside Pipecat Cloud takes them back.
- [ ] **A2-12.** The same day record its rent, and the Clear and Studio minutes again without Pipecat Cloud.

## B. Taking payments

- [ ] **15. Bank account and Razorpay KYC** in the enterprise's name (`docs/rebrand/MANUAL-TASKS.md` C2, C3).
- [ ] **16. Razorpay webhook.** `https://api.whybvoice.com/hooks/v1/razorpay`, never `hooks.`, which answers 404. Choose a
      long secret (never leave it empty) and tick the 17 events, listed under Operations > Webhooks: `payment.authorized`, `payment.captured`,
      `payment.failed`, `order.paid`, `refund.created`, `refund.processed`, `refund.failed`, the four `token.*` and the six
      `payment.dispute.*` events. Keep Customer Fee Bearer off.
- [ ] **17. Razorpay keys in the console**: `razorpay_key_secret`, `razorpay_webhook_secret`, the key ID, mode live
      (`topup-payments.md`, Part A). Operations > Webhooks > Razorpay payments > **Test the address**. Then
      one attended ₹100 payment and refund.
- [ ] **17a. Cloudflare must let reports through to `api.` too.** The rule "Machine traffic - never challenge"
      covers only `hooks.` and `voice.`. On `whybvoice.com`, Security > Security rules, edit it and add:
      `or (http.host eq "api.whybvoice.com" and starts_with(http.request.uri.path, "/hooks/v1/"))`.
      "Something in front of the app answered" on a Test means this is not done.

## C. Connections clients use

- [ ] **18. Zoho.** The client exists and its ID is in the console. Left: its Client Secret, from api-console.zoho.in, into
      `zoho_oauth_client_secret`.
- [ ] **19. HubSpot.** The app exists and its ID is in the console. Left: its Client Secret, into
      `hubspot_oauth_client_secret` (`hubspot-app.md`, steps 5 and 6). **Nothing to upload.**
- [ ] **20. WhatsApp.** `meta_app_secret`, and `whatsapp_webhook_verify_token`: a long text of your own. Then the number,
      the webhook (its address and fields are under Operations > Webhooks) and the templates, in the order of `whatsapp-tech-provider.md`. The number waits on Meta's case or a new SIM.

## D. Email

- [ ] **21. Bounces, after the next release**: in Resend make a key with Full access, then Operations > Webhooks >
      Resend email reports > **Connect Resend**, and delete that key (`email-bounces.md`).
- [ ] **22. DMARC.** Cloudflare DNS, `_dmarc.whybvoice.com`: add a report address (`MANUAL-TASKS.md` E10).
