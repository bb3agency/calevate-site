# WHYB voice: what Umesh does by hand

The code side is in `docs/REBRAND-MAP.md`. This is the one list of steps only a person can do,
in the order to do them. Tick each off with the date. Never paste a key, password or certificate
number's document into a chat; type secrets into the console or the server yourself.

The new web address is `whybvoice.com` (founder, 12 Dec 2026), with the same hosts as today:
`app.` `admin.` `api.` `hooks.` `status.` `voice.` `www.` and the bare domain.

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
      5. Tell Claude the name, number, date, type, NIC code and city as printed.
- [ ] **A5. Social handles and the Google Business profile** in the new name, if wanted.
- [ ] **A6. Artwork**, transparent PNG. Until it arrives a placeholder of the same shape is shown.

      | File | Size (px) |
      |---|---|
      | Logo, symbol + name | 2172 x 724 (3:1); we cut the 720 x 240 copy |
      | Logo, symbol + name + tagline | 2172 x 724 (3:1); we cut the 720 x 240 copy |
      | Symbol only, if it changes | 1024 x 1024; we cut the favicon, home-screen and alert icons |

## B. Set up beside the old name (nothing a client sees changes yet)

- [ ] **B1. Cloudflare**: add `whybvoice.com`, move its name servers, proxied DNS for every host above,
      SSL Full (strict), a new origin certificate, and the same 5 custom rules, rate-limit rule and
      Access policy as the old zone.
- [ ] **B2. Server**: put the new origin certificate and key in place. Claude gives the commands.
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

- [ ] **D1. Back up** the database and confirm the backup is readable.
- [ ] **D2. Deploy** the release that answers on both domains.
- [ ] **D3. Our admin console**: the webhook base address, the mail sender and reply-to address
      (both `support@whybvoice.com`; leave the four per-purpose senders empty),
      and the Google, Zoho and HubSpot redirect addresses.
- [ ] **D4. Callbacks held by others**, changed to the new address:
      - Razorpay webhook: `https://api.whybvoice.com/hooks/v1/razorpay`
      - Meta WhatsApp webhook: `https://api.whybvoice.com/hooks/v1/meta/whatsapp`
      - Plivo complaints callback: copy it again from Admin > Call complaints
      - KYC provider callback, if one is on
- [ ] **D5. WhatsApp templates**: submit the four client ones and our owner ones under the new names.
      The old ones keep working until Meta approves.
- [ ] **D6. Server names** (account, folders, timers, database) in a maintenance window:
      `INFRA-DEPLOY-ENV.md` §9, one command at a time.
- [ ] **D7. Check by hand**: sign in on both consoles, sign in with Google, one email of each kind
      in Gmail and Outlook, one test call, one ₹100 payment and refund, one WhatsApp message.

## E. Afterwards

- [ ] **E1. Cloudflare**: the old zone redirects to the new one. Keep `api.` and `hooks.` on the old
      domain ANSWERING, not redirecting, until no outside service calls them.
- [ ] **E2. Old mailboxes** forward for a year.
- [ ] **E3. Remove** the old callback addresses from Google, Zoho, HubSpot and Meta.
- [ ] **E4. Tell** every client and tester: new name, new address, same login.
- [ ] **E5. Anything printed or posted**: cards, invoices, decks, social profiles, email signatures.
