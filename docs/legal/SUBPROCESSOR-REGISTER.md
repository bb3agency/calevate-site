# Sub-processor register — INTERNAL, NAMED

**Not published.** `/legal/subprocessors` lists sub-processors by CATEGORY only and says a
named list is available on request (D-679, founder decision 6 Oct 2026: WHYB Voice does not
name its telephony or voice providers publicly; reference model app.outpero.com/security, read by the founder 6 Oct
2026). This file is that named list. It is what an "on request" answer is built from, and
it is what `scripts/check_subprocessor_coverage.py` reads.

## How this file is enforced

- Every vendor the CODE can reach (a credential-shaped `Settings` field, or a module in
  `apps/api/engine/` or `apps/api/retrieval/`) must have a row in the table below.
- Every category a row names must be a `key` of `SUBPROCESSOR_CATEGORIES` in
  `apps/web/src/lib/legal/subprocessors.ts`, and every published category must have at
  least one row here.
- "Named publicly" is `yes` only where the public page may print the company's name, and
  then the name must be in that category's `named` list on the page. Every alias of a `no`
  row is banned from every published legal document (`apps/web/tests/legalVendorNames.test.ts`).
- A vendor added to the code without a row here fails CI. Adding a COMPANY to an existing
  category is still a sub-processor change notified under DPA clause 5, even though the
  public page does not change.

When answering a request for the named list, send the table plus the per-vendor detail
below for the categories the requester's account uses, and keep the evidence-class notes
internal.

## Register

The table between the markers is machine-read. One row per company per role. Categories
are comma-separated keys; aliases are comma-separated words that would identify the row.

<!-- register:start -->
| Identity | Role | Categories | Named publicly | Aliases |
|---|---|---|---|---|
| ThinnestAI | FORMER (D-1124): ran the whole call from 7 Oct 2026 until calls moved to our own program in December 2026; may still hold the recordings, transcripts, numbers, agent instructions and admin-cloned voices of the calls it ran until it deletes them. Stays until its deletion is recorded (`runbooks/processor-erasure.md` §6) | former-voice-platform | no | ThinnestAI, Thinnest |
| Bolna | Backup hosted voice platform (D-1125): runs the call on our own speech, model and voice keys only while calls are switched to it (`ENGINE=bolna`); configured, not enabled | telephony, voice-platform | no | Bolna |
| Daily.co | Pipecat Cloud, region `ap-south` (Mumbai), which can host our own call program (`ENGINE=pipecat`); configured, not enabled until calls are moved onto it | voice-platform | no | Daily.co, Pipecat |
| Plivo | Phone carrier of our own call program (D-1125), and of Bolna when our account is connected there; rents the numbers in the client business's name and streams each call's sound to our program | telephony | no | Plivo |
| Exotel | The second phone carrier our own call program or Bolna can use (D-1097); configured, not enabled | telephony | no | Exotel |
| Sarvam | Hears the caller and speaks the Clear voice quality on every call our own program runs, and on Bolna while switched to it (D-1097, D-1125) | voice-platform, text-to-speech | no | Sarvam, Saaras, Bulbul |
| Google | Gemini API: answers the caller on every call, on our own model key (D-764, D-1097) | voice-platform, language-models | no | Gemini, Vertex |
| Sarvam | First post-call extraction pass over the raw transcript | post-call-extraction | no | Sarvam, Saaras |
| Sarvam | Standby for the in-app assistant, prose only, no look-up tools | language-models | no | Sarvam |
| Cartesia | Voice synthesis for the Studio voice quality, on our own account, called by our call program (or by Bolna while switched to it) | text-to-speech | no | Cartesia, Sonic |
| Gnani | Voice synthesis for some voices of the Clear quality, on our own account, called by our call program only (D-1141); configured, not enabled until clients have been told | text-to-speech | no | Gnani, Vachana, Inya |
| Microsoft | Azure OpenAI, East US 2: the in-app assistant's default language model | language-models | no | Microsoft, Azure |
| OpenAI | Language model a key can be installed for; serves neither the call nor the in-app assistant | language-models | no | OpenAI |
| Google | Gemini API: the in-app assistant under conditions | language-models | no | Gemini, Vertex |
| Hostinger | Application server and PostgreSQL, and our own call program while it runs there (D-180; the production VPS, deployed 7 Oct 2026) | hosting | no | Hostinger |
| Cloudflare | R2 object storage: recordings, exports, archived call documents, CRM bodies, backup segments | object-storage | no | Cloudflare, R2 |
| Cloudflare | Edge in front of the site: TLS, caching, attack protection | edge-network | no | Cloudflare |
| Resend | Transactional email | email | no | Resend |
| Sentry | Error and performance monitoring | monitoring | no | Sentry |
| Razorpay | Card, UPI and netbanking payments | payments | yes | Razorpay |
| Cashfree | DigiLocker verification of a client business owner's Aadhaar or PAN (D-692); configured, not enabled until its keys are set | identity-verification | no | Cashfree |
| Supermemory | Knowledge store and search outside the call (configured, not selected) | knowledge-search | no | Supermemory |
| Cohere | Text embeddings (contingency) | knowledge-search | no | Cohere |
| Meta | WhatsApp Business messages | messaging | yes | Meta |
| AiSensy | WhatsApp Business Solution Provider, client-enabled | messaging | yes | AiSensy |
| Interakt | WhatsApp Business Solution Provider, client-enabled | messaging | yes | Interakt |
| Google | Sheets API: writes leads to a client's own sheet | client-integrations | yes | Google |
| Google | Calendar API: reads free time and books on a client's own calendar | client-integrations | yes | Google |
| Meta | Lead Ads: retrieves a client's own lead-form answers | client-integrations | yes | Meta |
| Zoho | Zoho CRM: looks a caller up and creates or updates their record in a client's own CRM, on the client's instruction (D-700) | client-integrations | yes | Zoho |
| HubSpot | CRM: looks a caller up and creates or updates their contact in a client's own portal, on the client's instruction (D-700) | client-integrations | yes | HubSpot |
| Razorpay | Payment Links on a client's OWN Razorpay account, with the client's keys, paid to the client (D-700); not our billing | client-integrations | yes | Razorpay |
<!-- register:end -->

Why these five are named publicly: Razorpay is the payment gateway a client pays through
and sees on its own checkout, as Outpero names theirs. Google (Sheets, Calendar), Meta
(Lead Ads, WhatsApp) and the two WhatsApp providers are services a client connects to its
own account with its own consent or credential, so the client necessarily knows the
counterparty and naming it reveals nothing about our supply chain. Every telephony, voice,
speech, model, hosting, storage, email and monitoring vendor is unnamed.

The tracing collector has no row: no company is chosen and nothing is configured. It is
described in the public `monitoring` category; choosing a company for it adds a row here
and is a clause 5 notice.

Since December 2026 (D-1124, D-1125) our own call program runs every call on Plivo, with Sarvam,
our Gemini and Cartesia on our own keys; Bolna is the backup, configured and not enabled until
calls are switched to it, and that switch is a change under DPA clause 5 (an emergency
like-for-like replacement is notified within 72 hours). ThinnestAI ran calls before and is a
FORMER row: it stays until its deletion of what it holds is recorded, because removing it
earlier would tell a client its copy is gone before anyone knows it is. Public pages:
privacy 29, DPA 19, sub-processors 26 (all MATERIAL), terms 20.

## Per-vendor detail

Each section carries what the public page used to say in the vendor's own row. The public
category rows say the same facts without the names. Evidence classes follow hard rule 11.

### ThinnestAI (former voice platform)

- Did: ran the whole call (D-678) from 7 Oct 2026 until calls moved to our own program in
  December 2026: held the agents we configured, answered and placed calls on numbers it rented
  to us, and did its own speech recognition, language model and voice. Studio calls reached
  Cartesia through it on our key.
- Holds, until it deletes them: the recordings, transcripts, summaries and collected details of
  the calls it ran, the caller and called numbers, the agents' instructions and knowledge, and
  the voice samples our admin uploaded to clone voices (a recording of our staff or someone we
  engage, never a client's caller, held under the two consents it recorded).
- Location: its published privacy policy, read 6 Oct 2026, says it stored data on Google Cloud
  in Mumbai, India, and that the language-model step may be processed outside India by the model
  providers it names. VENDOR-PUBLISHED. Its founder's email of 7 Oct 2026 said processed and
  stored in India. VENDOR-STATED. The public page names no city (D-680).
- Terms: no DPA is recorded as signed (OPERATIONS gate T-5). Its email of 7 Oct 2026
  (VENDOR-STATED) said recordings and transcripts are never used for training on its two higher
  plans and may be on pay-as-you-go unless switched off on request; default retention 180 days.
- Deletion: while we held its key, every client workspace was set to keep calls no longer than
  the tenant's shorter recording or transcript period, capped by the plan (30 days on
  pay-as-you-go), and each call's content was asked deleted when our period ended and on every
  DPDP or tenant erasure (D-798, D-922). Since D-1124 no code reaches it: an open `voice_engine`
  erasure task is the operator's to send to its support and record by hand
  (`runbooks/processor-erasure.md` §6). It announced it shuts down on 31 Dec 2026 (founder-relayed
  screenshot, 2 Dec 2026); that announcement is not a deletion confirmation. Remove this row,
  its public `former-voice-platform` category and `REGISTER_ONLY["ThinnestAI"]` in
  `scripts/check_subprocessor_coverage.py` together, once its written confirmation that it holds
  nothing of ours is filed.

### Bolna (telephony, voice platform)

- Does: runs the whole call when `ENGINE=bolna` (D-1097), the backup engine since D-1125, on our
  own keys: Sarvam hears, our Gemini answers, Sarvam speaks Clear and Cartesia speaks Studio. It
  holds those keys, encrypted (its security page, below). It can rent numbers itself, or use our
  own Plivo or Exotel account.
- Receives: live audio both ways, the transcript, a recording (we copy it and keep ours 90 days),
  caller and called numbers, the agent's instructions, and what a dial fills into them. Not the
  client's knowledge base: an agent asks our own store during the call.
- Location: its security page says it processes calls in the US (AWS us-east-1) by default, and
  its Indian-server page says a call that uses ANY key of ours runs on US servers "regardless of
  other configuration settings". Ours use all three, so every call is processed in the United
  States. Recordings are in an AWS us-east-1 bucket. VERIFIED-VENDOR-DOCS, 2 Dec 2026:
  `bolna-findings/snapshots/2026-12-02/pages/docs/concepts/security.md`,
  `enterprise/indian-server-configuration.md`.
- Retention and deletion: recordings, transcripts and extracted data stay in the call's record;
  for how long, the page says to ask their support. Its published API has no way to delete one
  call's record, so a caller's erasure has to be asked of their support in writing until they say
  otherwise (OPERATIONS gate E-4).
- Terms: no data processing agreement read or signed; no position on training read.
- Status: configured, not enabled.

### Daily, as Pipecat Cloud (voice platform)

- Does: runs our own call program (`apps/voice-worker`) when `ENGINE=pipecat` and the program is
  deployed there rather than on our own server. The call's sound passes through the program's
  memory; Daily's platform starts it, stops it and keeps its logs.
- Receives: what the program handles while the call lasts (sound both ways, the words, the
  agent's instructions, the provider keys for that one call). Our program writes nothing of the
  conversation to its logs, and `PCC_WITHHOLD_CONTENT=true` keeps transcripts and tool values out
  of what the platform publishes about a session
  (`own-loop-findings/2026-12-02/pipecat/pipecat-cloud_fundamentals_agent-images.md`).
- Location: we choose the region; `ap-south` is Mumbai (`pipecat-cloud_guides_regions.md`). Where
  the platform keeps its own logs: NOT ESTABLISHED.
- Terms: not read; no agreement signed. Status: configured, not enabled.

### Plivo (telephony)

- Does: rents Indian numbers, places and answers calls, and streams their sound to our program.
- Receives: both phone numbers, when and how long, and the call's sound as it carries it. We do
  not ask it to record.
- Location: Indian numbers exist only on an organisation in its India data region, chosen when the
  account is made and not changeable later (`own-loop-findings/2026-12-02/plivo/
  numbers_rent-india-numbers.md`). VERIFIED-VENDOR-DOCS, 2 Dec 2026. The business that uses a
  number is checked with its own documents.
- Terms: not read; no agreement signed. Status: Core, the carrier of every call our own program
  runs (D-1125).

### Exotel (telephony)

- The same work and the same data as Plivo, on an Exotel account. An Indian company; where it
  keeps data is NOT VERIFIED. Terms not read. Status: configured, not enabled.

### Sarvam (in-call hearing and the Clear voice)

- Does, on Bolna and on our own call program: turns the caller's speech into text as they talk,
  and speaks every Clear agent's words.
- Receives: the caller's live audio, and the agent's words as text. On these calls it is a much
  larger recipient than the extraction pass below.
- Location, terms (training permitted unless a signed order form says otherwise) and retention:
  as the next section. NO ORDER FORM IS SIGNED, so every call sends callers' live speech to a
  company whose terms permit training on it. Sub-processors 26 §3.4, privacy 29 §6 and DPA 19
  clauses 2 and 5 say so; signing the order form is the founder's (OPERATIONS gate E-5), and the
  passages change when it is signed.
- Status: Core.

### Sarvam (post-call extraction, assistant standby)

- Does: the first extraction pass over the transcript (`SARVAM_API_KEY` is required);
  standby for the in-app assistant if no other provider can answer, where it answers in
  prose only, is given no look-up tools, cannot read leads, calls or campaigns and cannot
  fill a form or propose a change. It also hears every call and speaks the Clear voice (the
  section above).
- Receives: the raw, unredacted transcript (a callback-number field needs the digits). As the
  assistant's standby (D-788): only the conversation's text with phone numbers, email addresses
  and identity numbers replaced by markers; never an attached file, never a tool result.
- Location: India for the COMPANY; not India for the data. Its privacy policy ("Cross-Border
  Data Transfers") says personal data may be transferred to and processed outside India,
  naming US cloud infrastructure (AWS, GCP, Azure) and analytics providers, EU model and
  security vendors, and other jurisdictions as necessary, under EU SCCs, adequacy decisions
  and DPAs. Its India-storage commitments cover content-studio voice biometrics and payment
  data, not API traffic.
- Terms: ToS v2.0, effective 29 Jul 2026, s.17.5 permits training on inputs, outputs and
  usage data, per its privacy policy and applicable law and, where required, subject to a
  consent that may be declined or withdrawn (declining may restrict some offerings). Does
  not vary by plan. s.6.2: only a signed order form displaces it; we have none.
- Retention: content 30 days after last access by default, described as user-configurable
  (nobody has located where that setting is changed, so we do not say we changed it);
  account data account life + 90 days; voice samples until consent withdrawal + 30 days;
  security incident logs 7 years; deletion within 30 days of verifying a request, except
  legal retention, live proceedings or technical limits (then anonymised).
- EVIDENCE: VENDOR-PUBLISHED, read by the founder at www.sarvam.ai on 27 Aug 2026 and
  relayed. sarvam.ai is egress-blocked from the build container.
- Status: Core.

### Cartesia (text-to-speech, Studio)

- Receives the words the agent is about to speak, as text a turn at a time (can include a
  detail the caller just gave, repeated back). Not caller audio, not the transcript, not the
  recording, nothing from the dashboard.
- Its privacy policy says it may use information it receives to generate output and to
  train and enhance its models, with a forward-only opt-out form; zero-retention is
  enterprise-only, otherwise retention is governed by its published DPA (periods NOT
  ESTABLISHED; whether the DPA is self-serve signable NOT ESTABLISHED). Its policy says its
  services "are designed for users in the United States only and are not intended for users
  located outside the United States". Processing location NOT VERIFIED.
- EVIDENCE: VENDOR-PUBLISHED, RELAYED (`docs/evidence/cartesia-tts-verification-2026-09-06.md`
  §A5); cartesia.ai is egress-blocked here. Certification claims recorded there are
  marketing lines, not certificates, and are not repeated publicly.
- Path: our own call program sends a Studio agent's words to Cartesia on OUR Cartesia key, and
  Cartesia bills our account directly. Bolna, while switched to, does the same with the key it
  holds for us.
- Status: ENABLED since 11 Oct 2026. Production usage that day records a Studio call on a
  trial account (a `tts_kchars` usage row, 0.806 kchars): the agent's spoken text, which can
  include personal data a caller gave (a name, order details), reached Cartesia. Studio is
  open to trial accounts (D-727). No DPA with Cartesia is recorded as entered (DPA clause 5
  exception still stands). Public page: sub-processors revision 20; privacy 21 and DPA 13
  say the same. All three revisions are MATERIAL.
- Also holds one voice clone made by WHYB Voice staff from a staff member's own voice,
  recorded with that person's written consent, offered to clients as a voice option. Not a
  caller's or a client's voice; no client data goes into it (founder, 11 Oct 2026; disclosed
  on the public page from sub-processors revision 20).

### Gnani (text-to-speech, some Clear voices)

- Receives the words the agent is about to speak, as text a sentence at a time (can include a detail
  the caller just gave, repeated back). Not caller audio, not the transcript, not the recording,
  nothing from the dashboard.
- Training on what it receives, retention, processing location and a data agreement: UNKNOWN. Its
  documentation page "Data Retention & Privacy" was empty on 19 Dec 2026
  (docs.gnani.ai/data-retention-and-privacy) and its terms have not been read.
- Status: configured, not enabled. The console switch needs an operator to record that clients have
  been told (`gnani_disclosed`), because the DPA promises 30 days' notice. Accounts of ours, or ones that agreed, may
  be named to test it before that (`gnani_test_tenant_ids`). The public page does not
  mention it yet.

### Microsoft — Azure OpenAI (language models)

- The in-app assistant (including the fallback for a client whose own model cannot serve
  the assistant, and the daily memory distillation job). The in-call model is our Gemini, so
  Microsoft receives no call turns.
- Receives (D-788, 15 Oct 2026): nothing from a client account until its owner ticks the
  assistant's consent box; after that, UNMASKED: what a user types, files they attach (D-781),
  and look-up results (leads and contacts with phone numbers and contact details, calls with
  full raw transcripts and unredacted summaries, campaign and agent names, counts, knowledge).
  Each raw-transcript read writes an audit entry. The admin console's assistant is never
  masked and needs no tick. Public page: privacy 24, terms 18, DPA 16, sub-processors 23, all
  MATERIAL (`docs/evidence/pip-consent-2026-10.md`).
- Location: United States, East US 2, by configuration. Vertex asia-south1 until 19 Aug
  2026; Azure South India 19-22 Aug 2026; East US 2 since 22 Aug 2026 (D-449). The endpoint
  names no region; gates 20/20c are human attestations.

### OpenAI (language models)

- A key can be installed (`openai_api_key`), but nothing sends it data: the call's model is our
  Gemini, and the in-app assistant refuses this provider because
  nobody here has read its data-use position (`DASHBOARD_TERMS_UNREAD`). United States; no
  Indian region to request.

### Google — Gemini API (language models)

- The in-app assistant only while a recorded confirmation holds that our Google account is
  on a no-training plan with nothing opted back in. Receives the same as Microsoft's
  dashboard leg, unmasked after the owner's tick (D-788); never a recording.
  Location: global; the developer API names no region. Its terms say paid-service prompts
  "may be stored transiently or cached in any country in which Google or its agents maintain
  facilities".
- Terms: ai.google.dev/gemini-api/terms (last updated 2026-04-28, effective 23 Mar 2026): for
  Paid Services Google does not use prompts (including system instructions, cached content and
  files) or responses to improve its products; it logs them for a limited time only to detect
  Prohibited Use Policy violations; processing is under its processor data processing terms.
  EVIDENCE: VERIFIED-VENDOR-DOCS, read by the lead and relayed 15 Oct 2026. That the production
  key belongs to a paid, billing-enabled Google Cloud project is FOUNDER-ATTESTED (15 Oct 2026).

### Hostinger (hosting)

- Application, workers and PostgreSQL, and our own call program while it runs here rather than on
  Pipecat Cloud. Receives everything in the database, and each call while it lasts when the
  program runs here. A Hostinger VPS (D-180), deployed to production on 7 Oct 2026. Which data
  centre, and so which country, the provisioned VPS is in is NOT RECORDED in this repository;
  D-180 chose India, and the public pages print the placeholder value
  `PRIMARY_HOSTING_LOCATION` ("a data centre in India"). Confirm the data centre in the Hostinger
  panel and put the city in that placeholder.

### Cloudflare (object storage, edge network)

- R2: recordings, exports, archived raw call documents, bodies delivered to client CRMs,
  database backup segments. We ask for the Asia-Pacific location hint; R2 guarantees a
  jurisdiction only for the EU, the US and US government workloads, with no India-only
  option, so the data is outside India and may be outside Asia. No city is published.
- Edge: every HTTP request including IP addresses. Global. Core.

### Resend (email)

- Hot-lead notifications (recipient address; lead name and call summary; phone masked) and
  operator alerts (identifiers only). United States. Core; a client-chosen SMTP server is
  selectable instead.

### Sentry (monitoring)

- Error reports and traces, redacted before leaving the process. Operated from outside
  India. Configured, not enabled (activates only when a DSN is set).

### Razorpay (payments)

- Payer contact details and payment metadata; card numbers never reach us. India.
  Configured, not enabled; no merchant account confirmed.

### Supermemory (knowledge search)

- Knowledge store and search outside the call (assistant and dashboard search); the live
  call's knowledge look-ups search the configured store too, so selecting it would also send it
  callers' questions. Would receive every published
  knowledge passage and the questions asked of it. Intended to be self-hosted on our server,
  but its address is an operator setting that takes effect with no release. Its terms and
  delete surface are unread (supermemory.ai egress-blocked, 14 Sep 2026); erasure rests on
  our reading of the software and is refused rather than reported done if the store will
  not accept it. It buys query embeddings from a model vendor on our account. Configured,
  not selected.

### Cohere (knowledge search)

- Embeddings, only if the retrieval service adopted does not bundle its own. Outside India.
  Contingency; appears nowhere in the code.

### Meta, AiSensy, Interakt (messaging); Google, Meta (client integrations)

- WhatsApp via Meta: post-call follow-up is configured, not enabled (no provider chosen);
  the in-call action runs on a credential the client supplies. AiSensy and Interakt are
  alternative BSPs for the in-call action on the client's own credential; their locations
  are NOT VERIFIED (both hosts egress-blocked; `apps/api/actions/whatsapp.py` is REPORTED).
  A separate recorded messaging opt-in is required for every recipient.
- Google Sheets: lead fields (phone raw or masked by option), never recording or
  transcript; access by sharing a sheet with our service account. Google Calendar: start,
  end and the mapped title (commonly the caller's name); configured, not enabled (no OAuth
  client). Meta Lead Ads: lead-form answers including name and phone, per lead source on the
  client's own page token. All global.
