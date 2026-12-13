# WHYB voice: what Umesh does by hand

The code side is in `docs/REBRAND-MAP.md`. This is the one list of steps only a person can do,
in the order to do them. Tick each off with the date. Never paste a key, password or certificate
number's document into a chat; type secrets into the console or the server yourself.

The new web address is `whybvoice.com` (founder, 12 Dec 2026), with the same hosts as today:
`app.` `admin.` `api.` `hooks.` `status.` `voice.` `www.` and the bare domain.

## Do these first: they have dates

Written 13 Dec 2026. Claude's reminders are set for 14, 16 and 23 Dec at 10:00.

| By | Step | Why |
|---|---|---|
| 14 Dec | A4: open the Udyam **Update** page and see whether the business name can be changed. Cancel nothing | Everything else that carries the name waits for this |
| 14 Dec | A1 and A2: search the name, then buy `whybvoice.com` | The name is not ours until it is bought |
| 16 Dec | C1: send Plivo's business KYC. With the new certificate if you have it; if not, with today's. **Umesh has not yet agreed to the second** | Plivo decides how long it takes, and no agent can answer on Plivo without it |
| 23 Dec | Ask Plivo where the KYC stands, if it is not approved | Eight days left |
| 31 Dec | Every agent moved to Plivo (`runbooks/call-loop-progress.md`) | ThinnestAI switches off; an agent still on it answers nobody |

## A. Before anything is renamed

- [ ] **A1. Trademark search** for `WHYB` and `WHYB VOICE` at ipindia.gov.in, classes 9
      (software), 38 (telecoms), 42 (software service) and 35 (business service). Then ask the
      lawyer whether to file.
- [ ] **A2. Buy `whybvoice.com`**, and `whybvoice.in` to protect the name. Read from the registries on 12 Dec 2026 (confirm at the registrar):

      | Address | State |
      |---|---|
      | whybvoice.com, whybvoice.in, whybvoice.ai, whybvoice.tech | not registered |
      | whyb.com | taken since 2003, no site answers |
      | whyb.in | taken on 7 Sep 2026 by a registrant in Kerala, on verification hold |
      | whyb.ai | taken |
      | whyb.app | taken, a games site called "Whyb Games" |

- [ ] **A3. Keep `calevate.tech` renewed** for at least 12 months after the switch. Old emails,
      bookmarks and registered callbacks point at it.
- [ ] **A4. Udyam: UPDATE the existing registration, do not file a second one.** The portal's home
      page (udyamregistration.gov.in, read 12 Dec 2026) says "No enterprise shall file more than one
      Udyam Registration". A proprietorship registers on the proprietor's own PAN, and that PAN already
      holds `UDYAM-AP-04-0146106`.
      1. Open udyamregistration.gov.in > Update/Cancel Udyam Registration.
      2. See whether the enterprise name can be edited. NOT KNOWN: no official page read says it can.
      3. If it can: change it to `WHYB Voice` and download the new certificate.
      4. If it cannot: cancel nothing. Ask the Udyam helpdesk or a CA first.
      5. Tell Claude the name, number, date, type, NIC code and city as printed. The website refuses to
         build for the live server until this is done, because the legal pages name the enterprise.
         Claude then enters the details and sets the pages' "In force from" date, which still says
         2 September 2026, to launch day.
- [ ] **A5. Social handles and the Google Business profile** in the new name, if wanted.
- [ ] **A6. Artwork**, transparent PNG. Until it arrives a placeholder of the same shape is shown.

      | File | Size (px) |
      |---|---|
      | Logo, symbol + name | 2172 x 724 (3:1); we cut the 720 x 240 copy |
      | Logo, symbol + name + tagline | 2172 x 724 (3:1); we cut the 720 x 240 copy |
      | Symbol only, if it changes | 1024 x 1024; we cut the favicon, home-screen and alert icons |

      Claude replaces `apps/web/public/brand/whyb-full-logo-*.png` and runs
      `scripts/generate_brand_assets.py`.

## B. Set up beside the old name (nothing a client sees changes yet)

- [ ] **B0. Umesh's own plan (12 Dec 2026):** after buying the domain, add it to the same Cloudflare
      account as `calevate.tech` (Free plan), put Cloudflare's two nameservers at the registrar, and
      wait for **Active**. Then tell Claude. Until the rename release is live, do NOT point the new
      domain at the server, do not change anything on `calevate.tech`, and do not edit the domain in
      the server's `.env` or nginx files: the live site still runs on the old one.
- [ ] **B1. Cloudflare**: add `whybvoice.com`, move its name servers, proxied DNS for every host above,
      SSL Full (strict), a new origin certificate, and the same 5 custom rules, rate-limit rule and
      Access policy as the old zone.
- [ ] **B2. Server**: put the new origin certificate and key in place. Claude gives the commands.
- [ ] **B2a. Phone traffic past Cloudflare's checks**, on the new zone: the rule **Machine traffic -
      never challenge** must cover the same hosts as the old
      zone's rule, `voice.` included.
- [ ] **B3. One mailbox: `support@whybvoice.com`.** It is the sender, the reply address and the
      contact on every legal page (support, grievance, security, data protection). It replaces
      `calevate.voice@gmail.com`.
      Umesh reads it in Gmail (12 Dec 2026): Cloudflare Email Routing forwards it, set up after B1.
      Then set Gmail to send as `support@whybvoice.com`, so replies do not show the Gmail address.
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
      (`runbooks/plivo-founder-checklist.md` §1), so waiting for A4 avoids doing it twice.
      **The limit on waiting: ThinnestAI switches off on 31 Dec 2026**, and nobody's agent can answer
      on Plivo until this KYC is approved (`runbooks/call-loop-progress.md`). If A4 is not done by
      16 Dec, send the KYC with today's certificate and ask Plivo to change the name afterwards.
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
