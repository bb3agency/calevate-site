# WHYB voice: what Umesh does by hand

The code side is in `docs/REBRAND-MAP.md`. This is the one list of steps only a person can do,
in the order to do them. Tick each off with the date. Never paste a key, password or certificate
number's document into a chat; type secrets into the console or the server yourself.

The new web address is `whybvoice.com` (founder, 12 Dec 2026), with the same hosts as today:
`app.` `admin.` `api.` `hooks.` `status.` `voice.` `www.` and the bare domain.

## Do these first: they have dates

Updated 14 Dec 2026. Claude's reminders are set for 16 and 23 Dec at 10:00.

| By | Step | Why |
|---|---|---|
| now | A4: wait for the Udyam portal to confirm the cancellation, then register as WHYB Voice | Plivo's KYC needs the new certificate |
| within 15 days of 17 Dec | Namecheap: click the link in the contact-check email (A2) | Namecheap suspends a domain whose contact email is not confirmed |
| now | A1: search the name | Before money is spent on the name |
| the day the new certificate arrives | C1: send Plivo's business KYC with it | No agent can answer on Plivo without it |
| 16 Dec | If the portal still has not confirmed, phone the Udyam helpline (A4) | Fifteen days left |
| 23 Dec | Ask Plivo where the KYC stands, if it is not approved | Eight days left |
| 31 Dec | Every agent moved to Plivo (`runbooks/call-loop-progress.md`) | ThinnestAI switches off; an agent still on it answers nobody |

## A. Before anything is renamed

- [ ] **A1. Trademark search** for `WHYB` and `WHYB VOICE` at ipindia.gov.in, classes 9
      (software), 38 (telecoms), 42 (software service) and 35 (business service). Then ask the
      lawyer whether to file.
- [x] **A2. `whybvoice.com` bought at Namecheap, 17 Dec 2026** (renews 18 Dec 2027, auto-renew on, privacy on).
      Still to do: confirm the contact email (Namecheap shows ALERT until the link in the email to
      calevate.voice@gmail.com is clicked), and check the owner name on the contacts, which reads
      "Ramu Ja". Optional: and `whybvoice.in` to protect the name. Read from the registries on 12 Dec 2026 (confirm at the registrar):

      | Address | State |
      |---|---|
      | whybvoice.com, whybvoice.in, whybvoice.ai, whybvoice.tech | not registered |
      | whyb.com | taken since 2003, no site answers |
      | whyb.in | taken on 7 Sep 2026 by a registrant in Kerala, on verification hold |
      | whyb.ai | taken |
      | whyb.app | taken, a games site called "Whyb Games" |

- [ ] **A3. Keep `calevate.tech` renewed** for at least 12 months after the switch. Old emails,
      bookmarks and registered callbacks point at it.
- [ ] **A4. Udyam: a new registration as WHYB Voice.** On 14 Dec 2026 Umesh submitted the
      cancellation of `UDYAM-AP-04-0146106`. The portal accepted the request; it has NOT yet confirmed
      that the cancellation is complete.
      1. Wait for the portal's message that it is cancelled. Do not file before it: the portal says
         "No enterprise shall file more than one Udyam Registration", and the new one uses the same PAN.
      2. File the new registration with the enterprise name `WHYB Voice`, and download the certificate.
         NOT KNOWN: whether the same PAN is accepted straight after a cancellation, and how long the
         cancellation takes. Ask the Udyam helpline, +91 8308809334, Monday to Friday, 10:00 to 18:00.
      3. Tell Claude the name, number, date, type, NIC code and city as printed. The website refuses to
         build for the live server until this is done, because the legal pages name the enterprise.
         Claude then enters the details and sets the pages' "In force from" date, which still says
         2 September 2026, to launch day.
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
      Access policy if it is on by then.
- [ ] **B2. Server**: put the new origin certificate and key in place. Claude gives the commands.
- [x] **B2a. Phone traffic past Cloudflare's checks.** Done: the new zone's rule **Machine traffic -
      never challenge** covers `hooks.` and `voice.`.
- [ ] **B3. One mailbox: `support@whybvoice.com`.** It is the sender, the reply address and the
      contact on every legal page (support, grievance, security, data protection). It replaces
      `calevate.voice@gmail.com`.
      Forwarding is ON (18 Dec 2026): mail to it arrives in calevate.voice@gmail.com. Left: set Gmail to send as `support@whybvoice.com`, so replies do not show the Gmail address.
      Test both ways: a mail in, and a reply out.
- [ ] **B4. Resend**: add `whybvoice.com`, add its SPF, DKIM and DMARC records in Cloudflare, wait for
      Verified.
- [ ] **B5. Google Cloud**: verify `whybvoice.com` in Search Console; OAuth branding (name, logo, home
      page, privacy and terms links, authorised domain); ADD, without removing the old ones,
      `https://app.whybvoice.com/oauth/callback/google` and `https://app.whybvoice.com/auth/google/callback`;
      add the new sites to the browser key's website restriction. A name or logo change can start
      Google's verification again.
- [ ] **B6. Zoho and HubSpot** apps: name, logo, and add `https://app.whybvoice.com/oauth/callback/zoho`
      and `.../hubspot`.
- [ ] **B7. Meta**: business name and verification with the new papers, app name and icon, app
      domains, redirect URIs, WhatsApp display name (Meta approves it).
- [ ] **B8. Lawyer** reads the revised legal pages once, with the new enterprise on them.

## C. Accounts that carry the business name

- [ ] **C1. Plivo**: do the business KYC in the NEW enterprise's name. It is still to be done
      (`runbooks/plivo-founder-checklist.md` §1). **Use only the new WHYB Voice certificate** (A4).
      Never send the Calevate one: it is being cancelled.
      **The limit on waiting: ThinnestAI switches off on 31 Dec 2026**, and nobody's agent can answer
      on Plivo until this KYC is approved (`runbooks/call-loop-progress.md`).
- [ ] **C2. Bank**: current account in the new enterprise name.
- [ ] **C3. Razorpay**: business name, KYC, settlement account, checkout name and logo. Ask
      Razorpay support whether a new enterprise needs a new account before changing anything.
- [ ] **C4. Bolna** (backup engine): account and billing name.
- [ ] **C5. Google (Gemini), Sarvam, Cartesia, Azure if used**: organisation and billing name.
- [ ] **C6. Resend, Cloudflare, Hostinger, Sentry, Healthchecks.io, GitHub**: organisation, project
      and billing names.
- [ ] **C7. KYC provider**, if one is signed: entity details.
- [ ] **C8. Vendor agreements (DPAs)**: sign them in the new enterprise's name only.

## D. The switch (one sitting, Claude alongside)

`runbooks/whyb-cutover.md` is the whole server part: the backup, the move to the new names, the
deploy, the checks and the way back. Claude reads each output before the next block.

- [ ] **D1. Pause the automatic deploy before the rename is pushed** (runbook step 0). Without this
      the server would try the new release by itself within two minutes.
- [ ] **D2. Run the runbook**, steps 1 to 11.
- [ ] **D3. Our admin console.** First, if an operator signs in with an `@calevate.tech` address,
      change it to one that will still receive mail: the sign-in codes go there. Then set the
      webhook base address, the mail sender and the reply-to address (both `support@whybvoice.com`;
      leave the four per-purpose senders empty), and the Google, Zoho and HubSpot redirect addresses.
      In Ops > Switch engine > Set up, "Address of our call loop" becomes `wss://voice.whybvoice.com`.
      Then the Plivo command in runbook step 11: without it no call reaches us.
- [ ] **D4. Callbacks held by others**, changed to the new address:
      - Razorpay webhook: `https://api.whybvoice.com/hooks/v1/razorpay`
      - Meta WhatsApp webhook: `https://api.whybvoice.com/hooks/v1/meta/whatsapp`
      - Plivo complaints callback: copy it again from Admin > Call complaints
      - KYC provider callback, if one is on
- [ ] **D5. WhatsApp templates**: submit the four client ones and our owner ones under the new names.
      The old ones keep working until Meta approves.
- [ ] **D6. Check by hand**: sign in on both consoles, sign in with Google, one email of each kind
      in Gmail and Outlook, one test call, one ₹100 payment and refund, one WhatsApp message.

## E. Afterwards

- [ ] **E1. Cloudflare**: on the old zone, one redirect rule from every `calevate.tech` host to the
      same host and path on `whybvoice.com`. Do it only after D4: a redirect breaks a callback that
      still points at the old address.
- [ ] **E2. Old mailboxes** forward for a year.
- [ ] **E3. Remove** the old callback addresses from Google, Zoho, HubSpot and Meta.
- [ ] **E4. Tell** every client and tester: new name, new address, same login.
- [ ] **E5. Anything printed or posted**: cards, invoices, decks, social profiles, email signatures.
- [ ] **E6. GitHub repository name** (`calevate-site`), if wanted: rename it, then
      `git remote set-url origin` on the server and this PC. GitHub redirects the old address.
- [ ] **E7. This PC**: `docs/DEV-SETUP.md` §2, "Moving a machine to the WHYB Voice names". The folder
      `D:\Agency\calevate` can keep its name: nobody sees it, and moving it breaks every worktree.
- [ ] **E8. Storage buckets** keep their names. A bucket cannot be renamed, only copied to a new one,
      and nobody outside sees it.
