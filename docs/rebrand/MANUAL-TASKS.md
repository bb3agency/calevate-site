# WHYB voice: what Umesh does by hand

**Keys, settings and vendor steps left before going live are in `runbooks/founder-go-live.md`, in order.**

The code side is in `docs/REBRAND-MAP.md`. This is the one list of steps only a person can do,
in the order to do them. Tick each off with the date. Never paste a key, password or certificate
number's document into a chat; type secrets into the console or the server yourself.

The new web address is `whybvoice.com` (founder, 12 Dec 2026), with the same hosts as today:
`app.` `admin.` `api.` `hooks.` `status.` `voice.` `www.` and the bare domain.

**Rename day was 18 Dec 2026.** The site, the server and the consoles run as WHYB Voice at
`whybvoice.com`; `runbooks/whyb-cutover.md`, "Record of the 18 Dec 2026 run", says what was done,
what differed from the plan and what is still open. The open items below are unticked.

## Do these first

Updated 18 Dec 2026, after the switch.

| By | Step | Why |
|---|---|---|
| now | C1: send Plivo's business KYC with the WHYB Voice certificate, `UDYAM-AP-04-0159986` | ThinnestAI is closed on our side since 18 Dec, so no agent answers a call until our own call loop runs on Plivo (`runbooks/call-loop-progress.md`) |
| now | The four secrets in "Still open" of the runbook record (Zoho, HubSpot, Meta app secret, WhatsApp verify token) | Until then the Zoho, HubSpot and WhatsApp connect buttons say the service is not available |
| now | A1: search the name | Before more money is spent on the name |
| 23 Dec | Ask Plivo where the KYC stands, if it is not approved | Every day without it is a day no call is answered |
| when Meta answers | B7 and B9 | Our own WhatsApp messages wait on the number and the templates |

## A. Before anything is renamed

- [ ] **A1. Trademark search** for `WHYB` and `WHYB VOICE` at ipindia.gov.in, classes 9
      (software), 38 (telecoms), 42 (software service) and 35 (business service). Then ask the
      lawyer whether to file.
- [x] **A2. `whybvoice.com` bought at Namecheap, 17 Dec 2026** (renews 18 Dec 2027, auto-renew on, privacy on).
      Contact email confirmed by Umesh on 18 Dec 2026. The registrant is a friend of Umesh's, by his
      choice. Optional: and `whybvoice.in` to protect the name. Read from the registries on 12 Dec 2026 (confirm at the registrar):

      | Address | State |
      |---|---|
      | whybvoice.com, whybvoice.in, whybvoice.ai, whybvoice.tech | not registered |
      | whyb.com | taken since 2003, no site answers |
      | whyb.in | taken on 7 Sep 2026 by a registrant in Kerala, on verification hold |
      | whyb.ai | taken |
      | whyb.app | taken, a games site called "Whyb Games" |

- [ ] **A3. Keep `calevate.tech` renewed** for at least 12 months after the switch. Old emails,
      bookmarks and registered callbacks point at it.
- [x] **A4. Udyam: done, 18 Dec 2026.** The Calevate registration (`UDYAM-AP-04-0146106`) was
      cancelled, and the new one is **`UDYAM-AP-04-0159986`**, enterprise WHYB VOICE, Micro, Services,
      NIC 62013, incorporation and commencement 24/08/2026, registered 18/12/2026, same Guntur
      address. The PDF is `D:\Agency\calevate\WHYB Voice Udyam Registration Certificate.pdf`
      (keep a copy somewhere safe; never commit it). The legal pages now print the new number
      (commit f43335633); their "In force from" date is set on launch day.
- [ ] **A5. Social handles and the Google Business profile** in the new name, if wanted.
- [x] **A6. Artwork.** Chosen 14 Dec 2026 and in place everywhere the code shows a logo. For the
      accounts below (Google, Meta, Razorpay, Zoho, HubSpot, social), upload
      `whyb-app-icon-square.png` from `D:\Agency\calevate\whyb-logo` where they want a square, and
      `whyb-full-logo-without-tagline.png` where they want a wide one.

## B. Set up beside the old name (nothing a client sees changes yet)

- [x] **B0 and B1, done by Claude on 18 Dec 2026 at Umesh's request.** `whybvoice.com` is on the
      same Cloudflare account (Free plan) and Active; Namecheap points at `lola.ns.cloudflare.com`
      and `ricardo.ns.cloudflare.com`. Copied from `calevate.tech`: every zone setting (SSL Full
      (strict), TLS 1.2 minimum, Always Use HTTPS, and the rest), the three custom rules, the rate-limit
      rule, and the bot and AI-crawler settings. DMARC copied (`p=none`).
      **Not done on purpose:** no address records for the hosts yet, so nothing on the new domain
      reaches the server before rename day. Left for rename day: the proxied A records for the apex,
      `www` `app` `admin` `api` `hooks` `status` and `voice`, the origin certificate (B2), and the
      Access policy if it is on by then: all in runbook step 8a.
- [x] **B2. Server: done 18 Dec 2026.** Cloudflare origin certificate (RSA, `*.whybvoice.com` and
      `whybvoice.com`, valid to 2041) in `/etc/ssl/whyb/origin.pem` and `.key`, and as
      `/etc/ssl/whyb/live/fullchain.pem` and `privkey.pem`.
- [x] **B2a. Phone traffic past Cloudflare's checks.** Done: the new zone's rule **Machine traffic -
      never challenge** covers `hooks.` and `voice.`, and `/hooks/`, `/v1/worker/` and `/healthz` on every host, so
      Razorpay, Meta, Resend, lead forms and the call loop on Pipecat Cloud too (read 19 Dec 2026;
      the expression is in `founder-go-live.md`, step 8a).
- [ ] **B3. One mailbox: `support@whybvoice.com`.** It is the sender, the reply address and the
      contact on every legal page (support, grievance, security, data protection). It replaces
      `calevate.voice@gmail.com`.
      Forwarding is ON (18 Dec 2026, Cloudflare Email Routing on `whybvoice.com`): mail to
      `support@`, `founder@` and `umesh@whybvoice.com` arrives in calevate.voice@gmail.com; the
      catch-all is off, so any other address bounces. Left: set Gmail to send as `support@whybvoice.com`, so replies do not show the Gmail address.
      Test both ways: a mail in, and a reply out.
- [x] **B4. Resend: `whybvoice.com` added and Verified (Claude, 18 Dec 2026).** Tokyo region and
      return path `send`, as the old domain; its records are in Cloudflare. Resend's inbound mail
      record was left out on purpose: it would take `support@` mail away from Gmail.
      **Server key: in place since 18 Dec 2026.** The key in `/var/www/whyb/.env` sends from
      `whybvoice.com`, and `/etc/whyb/alerts.env` carries the same key (runbook record, step 6).
      Whenever the key changes, change it in both files. **Left:** delete the old key,
      `calevate-vps-prod`, in Resend > API keys, after E2.
B5, B6 and B7 must be done BEFORE rename day. From the moment the new version is on the server,
it sends everyone back to `app.whybvoice.com` after "Sign in with Google" or after connecting
Zoho, HubSpot or Google Calendar, even before the console is changed. A provider that does not
know that address yet shows an error instead. Add the new addresses; do not remove the old ones
until E3.

- [x] **B5. Google Cloud, done by Claude on 18 Dec 2026** (project Calevate, the Google account that
      owns it): `whybvoice.com` verified in Search Console; `https://app.whybvoice.com` added to the
      OAuth client's JavaScript origins, and both new return addresses
      (`.../auth/google/callback`, `.../oauth/callback/google`) beside the old ones;
      `whybvoice.com` is an authorised domain; the Google Picker key also allows
      `https://app.whybvoice.com/*`.
      **Left for rename day (D3):** the consent screen's app name, logo, home page and the privacy and
      terms links. They show on the live site's Google sign-in, so they change with it. The app is in
      Testing, so no Google review is triggered.
- [x] **B6. Zoho and HubSpot connection apps: created by Claude on 18 Dec 2026, as WHYB Voice.**
      Both accept the current address (`app.calevate.tech`) and the new one, so they work now and
      after rename day. Scopes are the ones our code asks for.
      - Zoho (api-console.zoho.in, client "WHYB Voice", India data centre, US switched on too).
      - HubSpot (developer project `whyb-voice` in account 248428361, files in
        `D:\Agency\whyb-hubspot\app`, uploaded with `npx hs project upload`).
      **Yours:** in the admin console (Ops > Config > Integrations, CRM) enter:

      | Setting | Value |
      |---|---|
      | Zoho CRM OAuth client ID | `1000.3IXCEPZ10DS4DNAM653HOSP7PCFI9R` |
      | Zoho CRM OAuth client secret | copy from Zoho API console > WHYB Voice > Client Secret |
      | Zoho CRM OAuth redirect URL | `https://app.calevate.tech/oauth/callback/zoho` (the whybvoice.com one on rename day) |
      | Zoho accounts server | `https://accounts.zoho.in` |
      | HubSpot OAuth client ID | `a985fd5b-2aed-43ac-8b41-73b7d6fb5d81` |
      | HubSpot OAuth client secret | copy from HubSpot > Development > Projects > whyb-voice > WHYB Voice > Auth |
      | HubSpot OAuth redirect URL | `https://app.calevate.tech/oauth/callback/hubspot` (the whybvoice.com one on rename day) |

      Then connect a test Zoho and a test HubSpot account once from a client's Integrations screen.
      OPERATIONS gate A-3 (which HubSpot token address the app answers on) is checked by that test.
- [ ] **B7. Meta**: mostly done 18 Dec 2026; the full record and what is left are in
      `runbooks/whatsapp-tech-provider.md`, "Where WHYB Voice stands". Left for the founder: the
      app icon, the WhatsApp terms on Production setup, the code for WHYB Voice's own number,
      the console values and secrets, and Meta's verification answer (submitted 18 Dec, "about
      two working days").
- [ ] **B8. Lawyer** reads the revised legal pages once, with the new enterprise on them.
- [ ] **B9. WhatsApp templates on our own account.** Not done by rename day: it waits on WHYB
      Voice's own WhatsApp number being added to the Meta app (B7). The live version uses template
      names starting `whyb_` instead of `calevate_`, and Meta refuses a message under a name it has
      not approved. Approval can take up to a day. Claude gives you the wording of each.
      1. Submit these to Meta under the new names and wait for Approved: `whyb_hot_lead_v1`,
         `whyb_alarm_page_v1`, `whyb_line_notice_v1`, `whyb_line_restored_v1`,
         `whyb_daily_summary_v1`, `whyb_missed_call_follow_up_v1`, `whyb_save_our_number_v1`,
         and, if they were ever approved under the old name, `whyb_account_closed_v1` and
         `whyb_campaign_changed_v1`.
      2. The first five have a setting in the admin console (Ops > Config): "Hot-lead template
         name", "Alarm page template name", "Line affected template name", "Line restored template
         name" and "Daily summary template name". If a new name is still waiting while its OLD
         name is approved on our account, type the old name into its setting, so those messages
         go meanwhile. D5 puts the new name back later.
      3. The last four have no setting: those messages go only once their new names are approved.
      Clients' own WhatsApp accounts need nothing: their approved templates keep their names.


## C. Accounts that carry the business name

- [ ] **C1. Plivo**: do the business KYC in the NEW enterprise's name. It is still to be done
      (`runbooks/plivo-founder-checklist.md` §1). **Use only the new WHYB Voice certificate** (A4).
      Never send the Calevate one: it was cancelled on 18 Dec 2026.
      **ThinnestAI is closed on our side since 18 Dec 2026** (the runbook record, step 0), so no
      agent answers a call until this KYC is approved and the loop is set up
      (`runbooks/call-loop-progress.md`).
- [ ] **C2. Bank**: current account in the new enterprise name.
- [ ] **C3. Razorpay**: business name, KYC, settlement account, checkout name and logo. Ask
      Razorpay support whether a new enterprise needs a new account before changing anything.
      Payments, refunds and mandates made before the switch still match their client: the code
      reads both the new and the old labels Razorpay keeps on each payment.
- [ ] **C4. Bolna** (backup engine): account and billing name.
- [ ] **C5. Google (Gemini), Sarvam, Cartesia, Azure if used**: organisation and billing name.
- [ ] **C6. Resend, Cloudflare, Hostinger, Sentry, Healthchecks.io, GitHub**: organisation, project
      and billing names.
- [ ] **C7. KYC provider**, if one is signed: entity details.
- [ ] **C8. Vendor agreements (DPAs)**: sign them in the new enterprise's name only.

## D. The switch (one sitting, Claude alongside)

`runbooks/whyb-cutover.md` is the whole server part: the backup, the move to the new names, the
deploy, the checks and the way back. Claude reads each output before the next block.

- [x] **D1. (18 Dec 2026) Pause the automatic deploy before the rename is pushed** (runbook step 0). Without this
      the server would try the new release by itself within two minutes. If GitHub deploys the
      server, also set `VPS_DEPLOY_ENABLED` to `false` there (the runbook shows where).
- [x] **D2. Run the runbook**, steps 1 to 11b. Done 18 Dec 2026; the record is at the end of the
      runbook.
- [ ] **D3. Our admin console** (Ops > Config). Done by Claude on 18 Dec 2026, except: the supplier
      address (left unset: the Udyam address is a home address; it waits on a business address,
      D-532), the operator alert email (still calevate.voice@gmail.com, which is the inbox that
      reads them), and the Plivo command (no client has a number yet). Secrets are yours: see the
      runbook record, "Still open". First, if an operator signs in with an
      `@calevate.tech` address, change it to one that will still receive mail: the sign-in codes go
      there. Then set each of these (runbook step 11b lists every setting that still says
      `calevate`; each one gets fixed):

      | Setting | New value |
      |---|---|
      | Webhook base URL | `https://hooks.whybvoice.com` |
      | In-call actions base URL | `https://api.whybvoice.com` (agents cannot book or look things up during a call until this is right) |
      | Address of our call loop (Ops > Switch engine > Set up) | `wss://voice.whybvoice.com` |
      | Send mail from, Replies go to | `support@whybvoice.com` |
      | Send sign-in and security mail from, Send billing mail from, Send lead and team alerts from, Send operator alerts from | press **Clear** on each, so all mail comes from `support@whybvoice.com` |
      | Operator alert email | an address that still receives mail |
      | Phone alerts contact | `mailto:support@whybvoice.com` |
      | Supplier legal name, Supplier registered address | as printed on the new Udyam certificate: they are on every invoice |
      | Google OAuth redirect URL | `https://app.whybvoice.com/oauth/callback/google` |
      | Google sign-in redirect URL | `https://app.whybvoice.com/auth/google/callback` |
      | Zoho CRM OAuth redirect URL | `https://app.whybvoice.com/oauth/callback/zoho` |
      | HubSpot OAuth redirect URL | `https://app.whybvoice.com/oauth/callback/hubspot` |

      Leave the WhatsApp template names as B9 set them. Then the Plivo command in runbook step
      11b: without it no call reaches us.
- [ ] **D4. Callbacks held by others**, changed to the new address. Until then the old address
      still reaches us through the forwarder (runbook step 11a), so this is not a race, but do
      them the same day:
      - Razorpay webhook: `https://api.whybvoice.com/hooks/v1/razorpay`
      - Meta WhatsApp webhook: `https://api.whybvoice.com/hooks/v1/meta/whatsapp`
      - Resend email webhook (new, D-1130): Resend > Webhooks > Add Webhook,
        `https://api.whybvoice.com/hooks/v1/resend`, the eight events in
        `runbooks/email-bounces.md`; then copy its signing secret into Admin > Platform
        configuration > Credentials and keys > `resend_webhook_secret` yourself
      - Plivo complaints callback: copy it again from Admin > Call complaints
      - KYC provider callback, if one is on
      - Exotel, only if an Exotel flow is used: in Exotel's console, the flow's Voicebot step
        holds `https://hooks.whybvoice.com/hooks/v1/carrier/exotel/answer`
- [ ] **D5. WhatsApp template names**: once Meta has approved a new `whyb_` name that B9 pinned to
      its old name, put the new name in its setting.
- [ ] **D6. Check by hand**: sign in on both consoles, sign in with Google, one email of each kind
      in Gmail and Outlook, one test call, one ₹100 payment and refund, one WhatsApp message.

## E. Afterwards

- [x] **E1. (18 Dec 2026, rule `old-domain-to-whybvoice`) Cloudflare**: on the old zone, one redirect rule from every `calevate.tech` host to the
      same host and path on `whybvoice.com`, for people's browsers only. It must leave out the five
      routes of the forwarder in runbook step 11a (`hooks.calevate.tech`, `api.calevate.tech/hooks/`,
      `api.calevate.tech/api/v1/`, and `sw.js` on `app.` and `admin.`), because a redirect breaks
      every lead form, callback and API integration that still points at the old address. Claude
      writes the rule.
- [ ] **E2. Old mailboxes** forward for a year.
- [ ] **E3. Remove** the old callback addresses from Google, Zoho, HubSpot and Meta.
- [ ] **E4. Tell** every client and tester: new name, new address, same login. Also:
      - Everyone signs in again once, at the new address.
      - Phone alerts must be switched on again at the new address: the old switch belonged to the
        old site, and the old one switches itself off.
      - Anyone using our API with a key: the old address keeps working for now; change it to
        `https://api.whybvoice.com`.
      - Lead-form and portal addresses they pasted keep working, but the app now shows new ones;
        paste the new ones when convenient.
      - For anyone whose own system receives our webhooks: we now send `X-Whyb-*` headers, and the
        old `X-Calevate-*` ones still come alongside for now. Switch to the new names.
- [ ] **E5. Anything printed or posted**: cards, invoices, decks, social profiles, email signatures.
- [x] **E6. GitHub repository name**: renamed `calevate-site` to `bb3agency/whyb-voice` on 19 Dec 2026;
      this PC's `origin` points at it and the runner `whyb-vps` stayed attached. Left: on the server,
      `cd /var/www/whyb && sudo -u whyb git remote set-url origin <the same address with whyb-voice>`.
      GitHub redirects the old address until then.
- [ ] **E7. This PC**: `docs/DEV-SETUP.md` §2, "Moving a machine to the WHYB Voice names". The folder
      `D:\Agency\calevate` can keep its name: nobody sees it, and moving it breaks every worktree.
      The machine rulebook (`~/.claude/CLAUDE.md`) still names the `calevate-dev-*`
      containers and the `calevate_shared` check in its success criteria; it is your file, so
      update it when this PC moves (the package is `whyb_shared`, the dev project `whyb-dev`).
- [ ] **E8. Storage buckets** keep their names. A bucket cannot be renamed, only copied to a new one,
      and nobody outside sees it.
- [ ] **E9. Cloudflare, `whybvoice.com`: Email Address Obfuscation off** (find it with the
      dashboard's search box). It rewrites every `mailto:` link in the pages Cloudflare
      serves, so the HTML the browser gets differs from what our server rendered; React error #418
      (a hydration mismatch) shows on `/` and `/legal/privacy` beside it. That the obfuscation
      causes #418 is not proven: after turning it off, open both pages with the browser console
      open and check the error is gone. The addresses are printed on the legal pages on purpose.
- [ ] **E10. DMARC on `whybvoice.com`** is `p=none` with no report address. Add `rua=mailto:` an
      address that receives mail, read a week or two of reports, then move to `p=quarantine`.
