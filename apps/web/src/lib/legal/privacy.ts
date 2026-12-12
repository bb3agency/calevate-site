import type { LegalDocument } from "./types";

/**
 * The privacy notice. Every factual claim below traces to code, schema or a blueprint
 * document, and `docs/LEGAL-SURFACE.md` carries the trace for each one.
 *
 * Five rules were applied while writing it, and they are what make it different from a
 * template:
 *
 * 1. **Nothing is claimed that the code does not do.** The retention periods are the
 *    numbers `compliance/retention_defaults.DEFAULT_RETENTION_POLICIES` actually installs and
 *    `apps/workers/retention.py` actually enforces — NOT the numbers
 *    SECURITY-COMPLIANCE §4 quotes, which differ. Where the two disagree the notice
 *    states the enforced number and the disagreement is a finding, not a rounding.
 * 2. **There is NO India residency claim left in this notice, and none may be added.**
 *    "Everything stays in India" was never available: object storage is Cloudflare R2 with
 *    no India-only jurisdiction, and the call's speech and model legs (Sarvam and our Gemini,
 *    called by our own call program) make no Indian processing commitment. The
 *    dashboard language leg runs in Azure OpenAI East US 2 (D-449) across three offered
 *    providers (D-456). Post-call extraction is with an INDIAN COMPANY,
 *    which is a different claim from Indian data: that vendor's privacy policy says
 *    personal data "may be transferred to and processed in countries outside India",
 *    naming US cloud infrastructure and EU model and security vendors, and its
 *    India-storage carve-out covers content-studio voice biometrics and payment data
 *    rather than our API traffic — so the transcript may leave India
 *    (VENDOR-PUBLISHED: Sarvam Privacy Policy, "Cross-Border Data Transfers", read by the
 *    founder 27 Aug 2026 and relayed; `sarvam.ai` is egress-blocked here, so a re-fetch
 *    will fail). The application host remains Indian (D-180).
 *
 *    What IS enforced is narrower than "no setting can move it": the SET of providers our
 *    code may reach is pinned in source and `scripts/check_model_residency.py` fails the
 *    build otherwise, but `Settings.azure_openai_resource` is a console field and the
 *    region is a property of the RESOURCE — `platform_config.py`'s own `AppliesRule` says
 *    "a resource in the wrong region is a residency change no code here can detect", which
 *    is why OPERATIONS §2 gate 20 has a person read the resource's Location field. §8 must
 *    describe the setting and the person, never a guarantee neither of them gives.
 * 3. **The training promise is NARROWED to what we can keep, not softened.** "We do not
 *    use client or caller data to train or fine-tune any model — ours or a vendor's" was
 *    a promise about other companies' conduct that one of them does not make. Sarvam ToS
 *    v2.0 (effective 29 July 2026) s.17.5 permits it to use inputs, outputs and usage data
 *    for training, subject to its privacy policy, applicable law and, where required, a
 *    consent that may be declined or withdrawn (declining may restrict access to some
 *    offerings); it does not vary by tier, and s.6.2 makes a signed order form the only
 *    instrument that displaces it — we have none. So OUR undertaking stands unqualified
 *    and the VENDOR position is stated rather than promised away, in §6 here, clause 2 of
 *    the DPA and §3.4 of the sub-processor register.
 * 4. **§1 IDENTIFIES the Data Fiduciary and does not NARRATE it.** A privacy notice's
 *    first job is to say WHO the reader is dealing with and where to reach them, and §1
 *    does that with the three items the
 *    Consumer Protection (E-Commerce) Rules 2020 actually require displayed — the name
 *    (`{{LEGAL_ENTITY_NAME}}`, which the Udyam certificate carries as the enterprise
 *    name), the registration number and the principal place of business. It makes no
 *    statement about the supplier's legal FORM, because none of those rules asks for one
 *    and a document that editorialises about its own author's constitution reads as a
 *    draft. What it must never do instead is claim an incorporation that has not
 *    happened: there is no assertion anywhere in this set that WHYB Voice is a company, a
 *    private limited or the holder of a CIN, and `tests/legal.test.tsx` fails on the
 *    shapes of all three.
 * 5. **The AI-disclosure paragraph describes the toggle, not an always-on greeting.**
 *    Whether the agent announces itself at the start of a call is the client's setting;
 *    that it answers truthfully when asked is enforced server-side and cannot be
 *    overridden by a client's script. The obligation to disclose sits with the client as
 *    Data Fiduciary and Principal Entity, and the notice says so in those words.
 */
/**
 * THE PUBLISHED RETENTION TABLE, as data rather than as prose rows, because a period we
 * enforce and do not publish is not a disclosure — and nothing was checking.
 *
 * `category` is the `retention_policies.data_category` the row describes, and it is the
 * whole reason this is a typed array: `tests/published_retention_test.py` asserts that the
 * set of categories here EQUALS the set `compliance/retention_defaults.DEFAULT_RETENTION_POLICIES` installs,
 * and that each `period` states that category's seeded number. So a category that gains a
 * clock in code and never reaches this page fails the suite, which is exactly how the
 * caller-memory row below came to be missing for as long as it was: it was seeded, it was
 * swept nightly, and the only thing that never happened was telling the person it is about.
 *
 * `consent_log` carries `days: null` — it is an append-only ledger that nothing expires on
 * a timer, which is a published period of "retained" rather than an absent one.
 */
export const PUBLISHED_RETENTION: readonly {
  readonly category: string;
  readonly days: number | null;
  readonly label: string;
  readonly period: string;
  readonly what: string;
}[] = [
  {
    category: "recording",
    days: 90,
    label: "Call recordings (the audio)",
    period: "90 days",
    what:
      "The audio file is deleted from storage and then the link to it is " +
      "cleared, in that order.",
  },
  {
    category: "transcript",
    days: 365,
    label:
      "Transcripts, the summary derived from them, and a call-back an assistant " +
      "promised you",
    period: "365 days",
    what:
      "Every word is replaced with a marker; the shape of the conversation (turn " +
      "count, speakers, timings) is kept so call statistics stay countable. The " +
      "summary is deleted outright. A call-back that was promised and not yet made is " +
      "cancelled, and the number and the note of what you asked for are removed with it.",
  },
  {
    category: "lead",
    days: 1095,
    label:
      "Leads, extracted fields, key moments, the bodies delivered to a client's own " +
      "CRM, and contact lists a client uploads for a campaign",
    period: "1095 days (three years)",
    what:
      "The number is replaced, the name is removed, the extracted fields and key " +
      "moments are emptied, and the stored delivery bodies are deleted from " +
      "object storage. An uploaded contact list is emptied the same way — the number, " +
      "the name and every other column the client pasted beside them — and the entry " +
      "stops being callable, whether or not it was ever dialled.",
  },
  {
    category: "engine_payload",
    days: 90,
    label: "The raw document a voice platform returns for a call, where one does",
    period: "90 days",
    what:
      "The archived object is deleted from storage and the link to it is " +
      "cleared. It carries the caller's number and the transcript, which is " +
      "why it has a clock of its own rather than riding on the transcript's.",
  },
  {
    category: "kb",
    days: 365,
    label: "Superseded versions of knowledge content a client uploads",
    period: "365 days",
    what:
      "Deleted. The version currently in use is never expired by this — a " +
      "client's live answer material is theirs and stays until they change " +
      "it — so the clock runs only on versions no screen shows.",
  },
  {
    category: "copilot_memory",
    days: 180,
    label:
      "What the in-app assistant remembers — the short notes about a business it " +
      "distils from a client user's questions and answers",
    period: "180 days",
    what:
      "Deleted. Shorter than the transcript clock on purpose: nothing depends on " +
      "these records, they are rebuilt by ordinary use, and no client bought " +
      "them. Closing an account deletes every one of them at once, without " +
      "waiting for this clock. The conversation itself is not kept this long: it " +
      "is deleted when the person's last signed-in session ends, and never outlives " +
      "the transcript clock above (section 3.2).",
  },
  {
    category: "caller_memory",
    days: 180,
    label:
      "What an assistant remembers about YOU between calls — a short note of what " +
      "you asked about and any preference you stated",
    period: "180 days",
    what:
      "Deleted, along with the search index built from it. This is the one period on " +
      "this page whose subject is the caller rather than the client's staff, and it is " +
      "shorter than the transcript clock on purpose: it is a note kept so you do not " +
      "have to repeat yourself, not a record anybody bought. An assistant does not " +
      "say on the call that it keeps one; the business's own privacy notice tells you, " +
      "and asking for it to be erased removes it sooner.",
  },
  {
    category: "consent_log",
    days: null,
    label: "Consent, opt-out and audit records",
    period: "Retained",
    what:
      "These are append-only ledgers. Nothing expires them on a timer, because " +
      "they are the evidence that the calls were lawful and that the system was " +
      "used properly.",
  },
];

export const PRIVACY_POLICY: LegalDocument = {
  slug: "privacy",
  title: "Privacy Policy",
  shortTitle: "Privacy Policy",
  summary:
    "What personal data WHYB Voice handles, why, where it goes, how long it is kept, and " +
    "who to contact about it.",
  appliesTo:
    "Visitors to whybvoice.com, people who use a WHYB Voice client account, and people " +
    "whose call is handled by an agent a WHYB Voice client operates.",
  sections: [
    {
      id: "who-we-are",
      heading: "1. Who we are, and what this notice covers",
      blocks: [
        {
          kind: "para",
          text:
            "WHYB Voice is a product operated by {{LEGAL_ENTITY_NAME}} (Udyam " +
            "registration number {{ENTITY_REGISTRATION_NUMBER}}), whose principal " +
            'place of business is {{REGISTERED_ADDRESS}}. In this notice "we", "us" and ' +
            '"WHYB Voice" mean that business; "you" means whichever of the three groups ' +
            "below you fall into.",
        },
        {
          kind: "para",
          text:
            "WHYB Voice supplies AI telephone agents to businesses in India. A business " +
            "that buys WHYB Voice — we call them the client — configures an agent that " +
            "answers their incoming calls and, if they have the registrations to do it, " +
            "calls a list they upload. This notice covers three different relationships, " +
            "and the answer to almost every question depends on which one you are in.",
        },
        {
          kind: "definitions",
          items: [
            {
              term: "You are visiting whybvoice.com",
              detail:
                "Section 3.1 is your section. The public pages set no cookies, load no " +
                "analytics and send nothing to a third party beyond the ordinary " +
                "request logging described there.",
            },
            {
              term: "You use a WHYB Voice client account",
              detail:
                "You signed in to a dashboard at app.whybvoice.com, or somebody invited " +
                "you to one. For your own account data we are the Data Fiduciary and " +
                "this notice is our notice to you. Sections 3.2, 5, 10 and 12 apply.",
            },
            {
              term: "You spoke to an agent on the phone",
              detail:
                "The business you were calling — or that called you — is the Data " +
                "Fiduciary for that conversation. We hold and process it for them, as " +
                "their Data Processor. Section 2 explains what that means for you and " +
                "section 12.3 tells you where to send a request.",
            },
          ],
        },
      ],
    },
    {
      id: "roles",
      heading: "2. The two roles, and why the difference matters to you",
      blocks: [
        {
          kind: "para",
          text:
            "The Digital Personal Data Protection Act 2023 splits responsibility between " +
            'a "Data Fiduciary", who decides why and how personal data is processed, and ' +
            'a "Data Processor", who processes it on the Fiduciary\'s behalf and on its ' +
            "instructions. WHYB Voice sits on both sides of that line depending on whose " +
            "data is in question.",
        },
        {
          kind: "table",
          caption: "Who is responsible for which data",
          columns: ["Data", "Data Fiduciary", "Our role"],
          rows: [
            [
              "Your WHYB Voice account: your name, work email, phone, role, the settings " +
                "you change, your billing and tax details.",
              "WHYB Voice",
              "We decide why we hold it, and this notice is our notice to you.",
            ],
            [
              "A caller's conversation with a client's agent: the phone number, the " +
                "recording, the transcript, and whatever the client's agent was " +
                "configured to write down.",
              "The client business whose agent handled the call",
              "Data Processor. We act on that client's instructions and on nobody " +
                "else's, and we do not use their callers' data for our own purposes.",
            ],
            [
              "A list of contacts a client uploads for an outbound campaign.",
              "The client business that uploaded it",
              "Data Processor. The client is also responsible for having a lawful basis " +
                "for every number on it.",
            ],
          ],
        },
        {
          kind: "callout",
          tone: "note",
          title: "If you spoke to one of these agents and want something done",
          text:
            "Ask the business you were dealing with. They are the Data Fiduciary, the " +
            "law makes them responsible for what is done on their behalf, and the " +
            "product gives them a screen that files an access request or an erasure " +
            "request against their own records and returns a certificate. If you cannot " +
            "identify the business or they do not respond, section 12.3 is our backstop.",
        },
      ],
    },
    {
      id: "what-we-collect",
      heading: "3. What personal data is involved",
      subsections: [
        {
          id: "visitors",
          heading: "3.1 If you only visit whybvoice.com",
          blocks: [
            {
              kind: "para",
              text:
                "The public pages — the home page and these legal pages — set no cookies " +
                "of any kind, carry no analytics or advertising tags, embed no third-party " +
                "fonts or scripts, and have no contact form. There is nothing to consent to " +
                "and no profile is built.",
            },
            {
              kind: "para",
              text:
                "What is unavoidably recorded is the ordinary web request: your IP " +
                "address, the page requested, the time, the referring page and your " +
                "browser's user-agent string, in the logs of our web server and of the " +
                "edge network provider that sits in front of the site and provides TLS " +
                "and protection against attack. Those logs exist to keep the site up and to " +
                "investigate abuse. They are not used to profile you and they are not " +
                "combined with anything else.",
            },
            { kind: "para", text: "The cookie notice sets this out in full." },
          ],
        },
        {
          id: "client-users",
          heading: "3.2 If you use a WHYB Voice client account",
          blocks: [
            {
              kind: "para",
              text: "We hold, as Data Fiduciary, the following about you and your business:",
            },
            {
              kind: "definitions",
              items: [
                {
                  term: "Identity and sign-in",
                  detail:
                    "Your name, work email address and (if you give one) your phone " +
                    "number, together with your role in the account. Your WHYB Voice session " +
                    "is ours end to end. If you choose \"Continue with Google\", Google " +
                    "tells us your name, email address, whether Google has verified that " +
                    "address, and a fixed identifier for your Google account, which we keep " +
                    "to recognise you next time; Google learns that you signed in to " +
                    "WHYB Voice, under Google's own privacy policy. We receive no Google " +
                    "password and no access to anything else in your Google account unless " +
                    "you separately connect Google Calendar or Google Sheets. If you choose " +
                    "a password instead, we store it only as an Argon2id hash and never in " +
                    "a form anyone here can read.",
                },
                {
                  term: "Information from your Google account",
                  detail:
                    "We use what Google gives us only for the feature you chose it for. " +
                    "\"Continue with Google\" gives us your name, email address and account " +
                    "identifier, to sign you in. Connecting Google Calendar lets your agent " +
                    "see when you are free and add the bookings callers make to it. " +
                    "Connecting Google Sheets lets us read and add rows only in the " +
                    "spreadsheets you pick in Google's file picker. We do not sell this " +
                    "information, use it for advertising, or use it to train AI models, and " +
                    "people here read it only with your permission, for security, or where " +
                    "the law requires. WHYB Voice's use and transfer of information received " +
                    "from Google APIs adheres to the Google API Services User Data Policy, " +
                    "including the Limited Use requirements. You can disconnect Google at " +
                    "any time from Integrations, or remove WHYB Voice in your Google account " +
                    "settings.",
                },
                {
                  term: "Your business's own details",
                  detail:
                    "The organisation name, the URL slug, the billing email, the GSTIN " +
                    "you give us for invoicing, the state you are registered in, and the " +
                    "commercial terms agreed with you.",
                },
                {
                  term: "The answers you give during onboarding",
                  detail:
                    "Opening hours, branches, prices, services and the names and " +
                    "escalation numbers of staff the agent may need to transfer to. " +
                    "These are the facts that get compiled into what your agent knows. " +
                    "Some of them are personal data about your staff, and you are " +
                    "responsible for having told them.",
                },
                {
                  term: "Identity verification (KYC)",
                  detail:
                    "Before an account places outbound calls or rents a phone number: your " +
                    "business's legal name, whether it is GST-registered and its GSTIN, and " +
                    "one business registration document (a GST, incorporation or Udyam " +
                    "certificate). We keep that document, encrypted in our application with " +
                    "a key of its own, for as long as the account is open, and we destroy it " +
                    "when the account is erased. To have a phone number rented in your " +
                    "business's name we send your legal name, GST status and that " +
                    "document to the phone carrier that provides the number, and where a " +
                    "backup voice platform rents it, the owner's name as well. You " +
                    "also verify the owner, by one of two routes. If you upload the " +
                    "owner's PAN card, our team reviews it: they enter the PAN, the name " +
                    "and the date of birth on the card into the Income Tax Department's " +
                    "own \"Verify Your PAN\" service to confirm they match, and we delete " +
                    "the file as soon as they decide, or after 30 days if nobody has. We do " +
                    "not accept a copy of an Aadhaar card for this review. If you verify " +
                    "through DigiLocker, you authenticate on a licensed intermediary's " +
                    "page, not ours. We receive the record you chose from the intermediary " +
                    "— which can include the date of birth, gender, address and contact " +
                    "details, a photo link and, for a PAN, the full number — read it in " +
                    "memory, and keep only the name on it, whether that name matches the " +
                    "owner you named, and the masked number; we store no document or " +
                    "image. By either route we keep only the type of document, the masked " +
                    "number (a PAN with its first five and last characters hidden, or, " +
                    "from DigiLocker, the last four digits of an Aadhaar), the name the " +
                    "DigiLocker record carries, the name check, the intermediary's " +
                    "reference, a note that the PAN check matched with who checked it and " +
                    "when, your consent and the date. We never store the date of birth, " +
                    "and we never store a full Aadhaar " +
                    "number: section 29 of the Aadhaar (Targeted Delivery of Financial and " +
                    "Other Subsidies, Benefits and Services) Act 2016 restricts what may be " +
                    "done with Aadhaar information once it is held, and not holding it is " +
                    "the simplest way to stay outside that.",
                },
                {
                  term: "The outbound pledge",
                  detail:
                    "When the account owner accepts the no-cold-calls pledge: who " +
                    "accepted it, when, which version, a fingerprint of its text and the " +
                    "IP address it was accepted from. Kept as a record that cannot be " +
                    "edited.",
                },
                {
                  term: "What you did in the product",
                  detail:
                    "An audit record of significant actions — who did what, to which " +
                    "record, when, and from which IP address. Some of these entries are " +
                    "required evidence: reading an unredacted transcript, for instance, " +
                    "always writes one.",
                },
                {
                  term: "Billing and usage",
                  detail:
                    "Minutes used, charges, credits, top-ups and invoices. Payments are " +
                    "taken by a payment gateway; card numbers never reach us.",
                },
                {
                  term:
                    "What you ask the in-app assistant, and what it remembers about your " +
                    "business",
                  detail:
                    "The dashboard carries an assistant you can open on any screen. It is " +
                    "off for every account until the account owner turns it on, once, " +
                    "for the whole account, by ticking a box in the assistant's panel " +
                    "after reading a short statement of what it sends; until then nobody " +
                    "in the account can use it. We record who ticked it, when, and which " +
                    "version of that statement they were shown, and if the statement " +
                    "changes in a way that matters we ask the owner again. Once it is on, " +
                    "three things go to the language-model providers that answer it " +
                    "(section 8) as they are, with nothing masked: what a person types; " +
                    "the files they attach (below); and what the assistant reads in your " +
                    "own account to answer them — your leads and contacts, including their " +
                    "phone numbers and contact details, your calls, including the full " +
                    "transcript and its summary, your campaigns, your agents and your " +
                    "knowledge content. Every time it reads a full transcript for " +
                    "somebody, an audit entry is written, as it is when a person opens " +
                    "one on screen. It keeps a record of what you asked it and what it " +
                    "answered, as you typed it, held per person — a colleague's " +
                    "conversation is not shown to you and yours is not shown to them. " +
                    "That record is deleted when your last signed-in session ends or " +
                    "expires, when you start again, when the transcript clock in " +
                    "section 9 runs out, when the account closes, and when a caller whose " +
                    "phone number appears in it asks for their data to be erased " +
                    "(section 12.4). Separately, an hourly background job reads a run of " +
                    "those records back to a language model to distil short, durable " +
                    "notes about how your business works, so it does not have to be told " +
                    "the same thing every week, and the instructions of any routine you " +
                    "save are kept too. Before those notes and instructions are written " +
                    "we run the same redaction pass the rest of the product uses, so " +
                    "phone numbers, email addresses, Aadhaar, PAN, card numbers and " +
                    "one-time passwords are replaced with markers rather than stored. " +
                    "That pass recognises identifiers and not names: a customer's first " +
                    "name can remain in a note, which is why the notes expire on their " +
                    "own clock (section 9) and why closing an account deletes every one " +
                    "of them outright.",
                },
                {
                  term: "Files you attach to the in-app assistant",
                  detail:
                    "Since 15 October 2026 you can attach up to five files to a question: " +
                    "pictures, PDFs, and text, CSV, Word, Excel and PowerPoint files. Your " +
                    "browser prepares each one before it leaves your device: a picture is " +
                    "re-drawn without its location and camera details, an Office file is " +
                    "turned into its plain text, and a PDF is sent as it is together with the " +
                    "text your browser finds in it, which is read only if the PDF itself " +
                    "cannot be. We store what arrives privately, under a random " +
                    "name, for you alone, and send it as it is to the language-model " +
                    "provider that answers the assistant, with the question you attached it " +
                    "to (section 8). An attached file is not redacted: a phone number, a " +
                    "name or anything else in it reaches that provider whole. The standby " +
                    "described in section 8 is never sent a file. We do not review attached files, scan " +
                    "them for malware or redact them, so please attach only what you are " +
                    "entitled to share and what your question needs; the business whose " +
                    "account you use is responsible for having the right to share it. The " +
                    "files are deleted when the conversation ends (you remove one, start " +
                    "again, or your last signed-in session ends or expires), when the " +
                    "account closes, and in any case within 30 days. The conversation keeps " +
                    "only how many files a question carried, never their names or contents.",
                },
              ],
            },
          ],
        },
        {
          id: "callers",
          heading: "3.3 If a client's agent handled your call",
          blocks: [
            {
              kind: "para",
              text:
                "We process the following on behalf of the client whose agent you spoke " +
                "to. This list is itemised rather than summarised, because the client's " +
                "own notice to you has to be able to reproduce it accurately.",
            },
            {
              kind: "definitions",
              items: [
                {
                  term: "Your phone number",
                  detail:
                    "In international format, on the call record, on any lead record " +
                    "created from the call, on any consent-ledger entry, and — if the " +
                    "client uploaded you to a campaign list — on the campaign contact row.",
                },
                {
                  term: "Call metadata",
                  detail:
                    "Direction, start and end time, duration, how the call ended, the " +
                    "outcome the agent recorded, an automatic sentiment label, and which " +
                    "agent and campaign it belonged to.",
                },
                {
                  term: "The audio recording",
                  detail: "If recording was on for that call. See section 4.",
                },
                {
                  term: "The transcript",
                  detail:
                    "Stored twice: the raw text of what was said, and a redacted copy in " +
                    "which identifier patterns have been masked. The redacted copy is " +
                    "what the product shows by default, everywhere. See section 4.",
                },
                {
                  term: "A written summary of the call",
                  detail: "Generated from the transcript.",
                },
                {
                  term: "Whatever the client's agent was configured to find out",
                  detail:
                    "Each client defines their own list of fields — a name, an area, a " +
                    "budget, a question about a product, a preferred time, a callback number " +
                    "— and those become the columns of their CRM. We cannot list them " +
                    "here because the client chooses them; the client's own notice must.",
                },
                {
                  term: "Timestamped key moments",
                  detail:
                    "Short labels marking where in the recording something notable " +
                    'happened, including quotations of what you said (for example, "the ' +
                    'caller asked not to be called again").',
                },
                {
                  term: "Consent and suppression records",
                  detail:
                    "Any opt-out you gave, any messaging opt-in, and whether your " +
                    "number is on the " +
                    "client's do-not-call list. These are kept on an append-only ledger " +
                    "and are deliberately NOT erased on request — see section 12.4. " +
                    "This list used to open with whether you granted or declined " +
                    "recording consent; nothing captures that today, and section 4.1 " +
                    "says why.",
                },
                {
                  term: "Copies that leave our database",
                  detail:
                    "If the client has connected their own CRM or a Google Sheet, we " +
                    "keep the exact body we sent them, so that a dispute about what was " +
                    "delivered can be answered with evidence rather than a " +
                    "reconstruction. Where a voice platform returns a raw document for a " +
                    "call, we archive that too; it carries your number and the transcript. " +
                    "The program that runs the call returns one with each call's " +
                    "results.",
                },
                {
                  term: "Anything else you volunteer",
                  detail:
                    "A conversation is open-ended. If you say something about your " +
                    "health, your finances or another person, it is in the recording and " +
                    "the transcript. Agents are configured not to ask for identifiers " +
                    "such as Aadhaar, PAN or card numbers, and the redaction pass masks " +
                    "them from the default view if they are spoken anyway — but the raw " +
                    "transcript retains what was said until it is aged out.",
                },
              ],
            },
            {
              kind: "callout",
              tone: "note",
              title: "What we do not do with it",
              text:
                "A client's caller data is used to run that client's service and for " +
                "nothing else. WE do not use it to train models — and section 6 says " +
                "exactly what two of our vendors' own terms permit, because a promise " +
                "wider than we can keep is worse than the true sentence. It is not " +
                "pooled across " +
                "clients, it is not sold, and it is not used to market to callers. The " +
                "database enforces the separation on every single query, not the " +
                "application code: each client's rows are isolated by row-level security " +
                "in PostgreSQL, and the application connects with a database role that " +
                "cannot bypass it.",
            },
          ],
        },
      ],
    },
    {
      id: "recordings",
      heading: "4. Recordings, transcripts and who can hear or read them",
      subsections: [
        {
          id: "recording-default",
          heading: "4.1 Recording",
          blocks: [
            {
              kind: "para",
              text:
                "Calls handled by a client's agent are recorded. Neither the client nor " +
                "we can switch that off: what a client chooses is whether the agent " +
                "ANNOUNCES the recording at the start of the call, and an agent asked " +
                "outright whether it is being recorded always answers yes, whatever the " +
                "announcement is set to and whatever script the client wrote.",
            },
            {
              kind: "callout",
              tone: "warning",
              title:
                "What a caller cannot do today: stop the recording during the call",
              text:
                "This notice used to say that a caller who declines recording has the " +
                "recording stopped, the call continued, and the refusal written to our " +
                "consent ledger. That is the intended behaviour and it is not built: no " +
                "agent has a way to stop a recording mid-call, and nothing in the call " +
                "records a per-call recording decision. The claim is " +
                "withdrawn rather than softened. What a caller can do instead is ask the " +
                "business they were speaking to for the recording to be erased — section " +
                "12.3 — which clears the link at once and fixes a destruction date for " +
                "the audio, and section 12.4 says what an erasure does not reach.",
            },
            {
              kind: "para",
              text:
                "The audio is stored in our own object storage, not a vendor's, " +
                "and that copy is the system of record. The storage bucket blocks public " +
                "access at the account level and objects are encrypted at rest, so the " +
                "only way to reach a recording is a signed link that expires on its own. " +
                "How long one lasts is worked out from the recording, not fixed: twice " +
                "the length of the call, so that somebody who pauses or rewinds is not " +
                "cut off part-way through, with a floor of five minutes for a short call " +
                "and a ceiling of two hours and five minutes however long the call was. " +
                "A twenty-minute call therefore has a link good for forty minutes. Five " +
                "minutes is what every other kind of signed link on this service gets, " +
                "and that is deliberate: the link is the key, so a longer one is issued " +
                "only where the thing it opens is itself long.",
            },
          ],
        },
        {
          id: "redaction",
          heading: "4.2 The redacted transcript is the default, everywhere",
          blocks: [
            {
              kind: "para",
              text:
                "After a call, an automated pass masks identifier patterns in the " +
                "transcript: Aadhaar numbers (checked against the Verhoeff checksum), " +
                "PAN numbers, card numbers (Luhn), and one-time-password patterns, plus " +
                "a language-model pass for numbers that were spoken out digit by digit. " +
                "The result is a second copy of the transcript, and it is the copy every " +
                "screen, export and notification shows.",
            },
            {
              kind: "para",
              text:
                "Reading the unredacted text is a separate, higher permission that only " +
                "an account owner holds — staff members do not — and every single read " +
                "writes an audit entry naming who read it and when. The same rule covers " +
                "the exact body delivered to a client's own CRM.",
            },
            {
              kind: "para",
              text:
                "The in-app assistant is the one thing in a client's account that reads " +
                "the full transcript for anyone who asks it, and it does so only after " +
                "the account owner has turned it on for the account (section 3.2). It " +
                "sends the full text to its language-model provider to answer, and its " +
                "answer can repeat what the transcript says. Each of those reads writes " +
                "the same audit entry.",
            },
          ],
        },
        {
          id: "who-can-access",
          heading: "4.3 Who inside WHYB Voice can reach it",
          blocks: [
            {
              kind: "para",
              text:
                "Every WHYB Voice administrator and staff member who works on the service " +
                "can see all of a client's data: calls, recordings, full transcripts, " +
                "leads, contacts and the client's conversations with the in-app " +
                "assistant. That includes our own staff's version of the assistant in " +
                "our administration console, which reads that data without masking " +
                "anything. Access is not limited to particular people or particular " +
                "clients. What is true instead: everyone with that access is bound by " +
                "confidentiality, every sign-in to it needs multi-factor authentication " +
                "enforced by the server, access is recorded, and we use it only to run, " +
                "support, secure and fix the service.",
            },
            {
              kind: "para",
              text:
                "Viewing a client's own screens works the same way for every one of us: " +
                "it is read-only, needs a short-lived signed grant issued for that one " +
                "person and that one client, and writes two audit entries — one when the " +
                "grant is issued, one when data is actually read — so the record " +
                'distinguishes "permission was granted" from "data was looked at".',
            },
          ],
        },
      ],
    },
    {
      id: "ai-disclosure",
      heading:
        "5. The agent is an AI, and what gets said about that on the call",
      blocks: [
        {
          kind: "para",
          text:
            "Every WHYB Voice agent is an artificial voice running a language model. It is " +
            "not a person, and it is not a recording of a person.",
        },
        {
          kind: "para",
          text:
            "Whether the agent announces that at the start of a call — and whether it " +
            "announces that the call is being recorded — is a setting on each agent that " +
            "the client controls, on both incoming and outgoing calls. A client may turn " +
            "either announcement off.",
        },
        {
          kind: "callout",
          tone: "note",
          title: "What a client cannot switch off",
          text:
            "If a caller asks whether they are speaking to a machine, an AI, a bot or a " +
            "recording, the agent answers truthfully. If a caller asks whether the call " +
            "is being recorded, the agent answers truthfully. This is enforced on our " +
            "side of the system, above the client's own script, so a client cannot " +
            "instruct their agent to deny it or to deflect the question. There is no " +
            "setting that turns it off and no plan to add one.",
        },
        {
          kind: "para",
          text:
            "The legal duty to disclose, where one applies, is the client's. They are the " +
            "Data Fiduciary for the conversation and the sender of the call under the " +
            "telecom regulations; the obligation to give notice, to have a " +
            "lawful basis, and to comply with any rule requiring an automated call to " +
            "identify itself attaches to them, not to us. Our Acceptable Use Policy says " +
            "so in terms, and our terms require the client to comply with it. We provide " +
            "the mechanism and the evidence — whether the disclosure line was actually " +
            "spoken is measured against each call's transcript and shown on the call " +
            "record — and we do not, and cannot, decide whether a particular client's " +
            "calls need it.",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "This is an area of live regulatory change",
          text:
            "As at the date of this notice no notified Indian regulation requires a " +
            "commercial voice call to announce that it is AI-generated, but TRAI has a " +
            "draft third amendment to the commercial-communications regulations out for " +
            "consultation, and the EU AI Act's transparency duty for AI systems that " +
            "interact with people applies from 2 August 2026 to systems in scope there. " +
            "If a rule changes what the product must say, the product changes.",
        },
      ],
    },
    {
      id: "why",
      heading: "6. Why we process it",
      blocks: [
        {
          kind: "table",
          caption: "Purposes, and the basis on which each is done",
          columns: ["Purpose", "Whose data", "Basis"],
          rows: [
            [
              "Providing the service a client bought: answering their calls, running " +
                "their campaigns, extracting their leads.",
              "Client users and their callers",
              "For client users, performance of our contract with them. For callers, the " +
                "client's own basis — we act on their documented instructions and do not " +
                "hold a basis of our own.",
            ],
            [
              "Keeping evidence that a call was lawful: the consent ledger, the " +
                "suppression lists, the audit record.",
              "Callers",
              "Compliance with a legal obligation and the client's instruction. This is " +
                "why the consent ledger survives an erasure.",
            ],
            [
              "Billing, invoicing, tax and credit control.",
              "Client users",
              "Contract, and compliance with tax law.",
            ],
            [
              "Security, abuse prevention, incident investigation and keeping the service " +
                "up.",
              "All groups",
              "Our legitimate operational need as the operator of the system, and our " +
                "obligation as a Processor to protect what we hold.",
            ],
            [
              "Quality review: a sample of calls is reviewed each week against a " +
                "compliance checklist.",
              "Callers",
              "The client's instruction and our contract with them. Reviewers see the " +
                "redacted transcript unless they hold the higher permission, and the read " +
                "is audited.",
            ],
            [
              "Answering support questions from a client, including after they have left.",
              "Client users and their callers",
              "Contract, and the client's instruction.",
            ],
            [
              "Running the in-app assistant a client opens from their own dashboard: " +
                "answering their questions about their own account, filling in the " +
                "fields on the screen they are looking at, making the changes they ask " +
                "for, and keeping what it learned so the next conversation starts " +
                "further along.",
              "Client users, and their callers' records where the client asks a question " +
                "about them",
              "Performance of our contract with the client for their own account data, " +
                "and the client's own instruction for anything it looks up about their " +
                "callers. That instruction is given by the account owner turning the " +
                "assistant on for the account, and nothing is sent before they do. It acts " +
                "only when a person asks. A change that can be taken " +
                "back and reaches nobody — such as giving a lead to a colleague — is made " +
                "at once and can be undone for a day; anything that calls someone, " +
                "spends money, publishes, deletes or changes the do-not-call list waits " +
                "until a person confirms it. It never accepts terms or uploads identity " +
                "documents for anyone.",
            ],
          ],
        },
        {
          kind: "para",
          text:
            "We do not sell personal data and we do not share it for anyone else's " +
            "marketing. On training we are going to be exact, because this sentence used " +
            "to be wider than we could keep: WE do not use client or caller data to " +
            "train, fine-tune or evaluate any model. What a vendor may do with what we " +
            "send it is that vendor's own term, and one of them says something we have " +
            "to pass on rather than promise away. The provider that reads every " +
            "transcript first after the call publishes terms of service " +
            "(version 2.0, effective 29 July 2026) which permit it, at their paragraph " +
            "17.5, to " +
            "use inputs, outputs and usage data to train its machine-learning models, in " +
            "accordance with its privacy policy and applicable law and, where required, " +
            "subject to a consent that may be declined or withdrawn, with access to some " +
            "of its offerings possibly restricted if it is declined. That clause is the " +
            "same on every plan it sells, and only a signed order form under paragraph 6.2 " +
            "of those terms could displace it. We have not signed one. Section 3.4 of " +
            "the sub-processor page carries the detail, and clause 2 of the Data " +
            "Processing Addendum is the operative text.",
        },
        {
          // THE CALL'S SPEECH LEG AND THE VOICE-SYNTHESIS VENDOR. The speech company is the one
          // whose training term the paragraph above quotes; the dearer quality's vendor is
          // VENDOR-PUBLISHED, RELAYED (`docs/evidence/cartesia-tts-verification-2026-09-06.md`
          // §A5). None is NAMED here: the names belong in the sub-processor register.
          kind: "para",
          text:
            "Calls are run by our own program, which uses speech and language services on " +
            "our own accounts. The Indian company whose terms are quoted above also turns " +
            "what you say into text while you speak and speaks for agents on the cheaper " +
            "of the two voice qualities, so the training permission in its terms reaches " +
            "your live voice as well as the transcript; a live voice cannot be masked on " +
            "its way to it. The model that answers you is run on our paid account with a " +
            "language-model provider, whose terms for paid accounts say it does not use " +
            "what is sent to improve its products. The dearer quality is " +
            "synthesised by a separate company, on our own account with it, to which our " +
            "program sends the agent's words. That company is not the one that reads " +
            "your transcript. Its published privacy policy says it may use the " +
            "information it receives to generate output and to " +
            "train and enhance the models behind its services, with an opt-out form " +
            "whose effect is forward-only — it stops future use for training and does " +
            "not reach anything used before the day it is submitted; its no-retention " +
            "option, under which submitted text and generated audio are not kept at all, " +
            "is sold only on its enterprise plan, and on the plans we could buy what it " +
            "keeps is governed by its published data-processing agreement instead, and " +
            "we have not established what those periods are.",
        },
        {
          kind: "para",
          text:
            "What reaches that company is narrower than the word voice " +
            "suggests, and it is worth being exact: the words the agent speaks, sent as " +
            "text while it speaks them, which can include personal data you have given, " +
            "such as your name or the details of an order, where the agent says it back. " +
            "Not your own audio, not the transcript of what you said, not the recording, " +
            "and nothing from a client's dashboard. Since 11 October 2026 the company " +
            "that synthesises the dearer quality receives those words on every call " +
            "answered or made by an agent a client has put on that quality. An agent on " +
            "the cheaper quality is spoken by the Indian company described above, whose " +
            "terms permit training, so no choice of voice keeps synthesis with a company " +
            "whose terms rule training out. Section 3.6 of the " +
            "sub-processor page describes that company and carries the rest, including " +
            "what nobody has established about it.",
        },
      ],
    },
    {
      id: "sharing",
      heading: "7. Who else handles it",
      blocks: [
        {
          kind: "para",
          text:
            "We use a small number of specialist suppliers to run the service. Each of " +
            "them is a sub-processor. The sub-processor page lists them by category, with " +
            "what data reaches each category and where it is processed, and that page is " +
            "part of this notice. A named list of the companies currently in each " +
            "category is available on request from the contact in section 14.",
        },
        {
          kind: "para",
          text:
            "Beyond those suppliers we disclose personal data only: to the client whose " +
            "data it is; to a destination the client themselves configured, such as their " +
            "own CRM endpoint or their own Google Sheet; to our professional advisers " +
            "under confidentiality; and where we are compelled by law, in which case we " +
            "will tell the affected client unless we are prohibited from doing so.",
        },
        {
          kind: "para",
          text:
            "A client can also have its agent act in the client's own accounts during " +
            "your call: look you up in its CRM or spreadsheet by your number so it can " +
            "greet you by name, check its calendar and make your booking, save your " +
            "details to its CRM (Zoho CRM or HubSpot) or spreadsheet, send you a WhatsApp " +
            "message from its own WhatsApp Business account, send you a payment link from " +
            "its own Razorpay account, or ask its own systems a question. Each of those " +
            "goes to an account the client holds and connected itself, under the client's " +
            "own terms with that company, and only on the client's instruction: those " +
            "companies are the client's processors, not ours. What reaches them is your " +
            "number and the details you gave on the call that the client chose to send; " +
            "never the recording. A WhatsApp message or payment link is sent only if you " +
            "have agreed to receive WhatsApp messages from that business and your number " +
            "is not on its do-not-call list.",
        },
      ],
    },
    {
      id: "where",
      heading: "8. Where it is processed",
      blocks: [
        {
          kind: "para",
          text:
            "This section is written narrowly on purpose, and so is what it says about " +
            "the law. Section 16 of the DPDP Act permits transfer outside India except " +
            "to countries the Central Government notifies as restricted, and no such " +
            "list has been notified — but that section does not commence until the " +
            "middle of May 2027 (section 12.1 explains why we give that as a period " +
            "rather than a day), so it is the absence of a restriction rather than a " +
            "permission you can point at today. Until then the Information Technology Act 2000 and the " +
            "2011 sensitive-personal-data rules govern, and they do carry a transfer " +
            "test: comparable protection at the destination, plus either consent or " +
            "necessity for a contract. The Data Processing Addendum sets out how we meet " +
            "it. What follows is where the data actually goes, which is the part you " +
            "should not have to discover for yourself.",
        },
        {
          kind: "callout",
          tone: "warning",
          title:
            "Is the recording of your call biometric information? Nobody has decided, and it matters",
          text:
            "This is the largest unanswered question about this product and we would " +
            "rather you met it here than found it in a clause. The 2011 rules define " +
            "biometric information to include VOICE PATTERNS, and they treat sensitive " +
            "personal data more strictly than ordinary personal data — including on " +
            "transfer outside India. Whether the recording of an ordinary business " +
            "telephone call, never used to identify anyone by their voice, is biometric " +
            "information for that purpose has never been decided by an Indian court or " +
            "by a regulator, and the definition reads as though it was written for " +
            "authentication rather than for a call recording. If the answer is yes, the " +
            "stricter test applies to every leg described below, including the live " +
            "conversation as it happens — your voice reaches a speech company whose " +
            "published policy allows processing outside India while you are still " +
            "speaking, the words reach a language model turn by turn from a provider " +
            "that lets us choose no region, and the same speech company reads the " +
            "transcript after the call. We will not put our own answer to an " +
            "undecided question in front of you. We do the thing that is right under " +
            "either answer: call audio is handled as though it may be sensitive personal " +
            "data, every category of recipient it reaches is on the sub-processor page, and the " +
            "question is on the list for the advocate whose review these documents are " +
            "waiting on. Clause 9 of the Data Processing Addendum states it in the " +
            "operative contract text, and it is the same question, not a second one.",
        },
        {
          kind: "definitions",
          items: [
            {
              term: "Your voice is heard and your transcript first read by an Indian COMPANY, which is not the same as staying in India; the dearer voice is spoken by another company; the language models are outside India, and where depends on the model",
              detail:
                "Calls are run by our own program; the entry on the call itself, below, " +
                "says where. An Indian provider turns what you say into text while you " +
                "speak, speaks for agents on the cheaper voice quality, and after the " +
                "call makes the first pass that reads your transcript and pulls the " +
                "fields out of it. The dearer voice quality is spoken by a separate " +
                "company with an entry of its own below, because we cannot tell you " +
                "where it processes. " +
                "Calling the provider Indian names the COMPANY, not the country " +
                "the processing happens in, and until 27 August 2026 this notice let you " +
                "read it as both. That provider's published privacy policy says personal " +
                "data may be transferred to and processed in countries outside India, " +
                "and names United States cloud infrastructure and European Union model " +
                "and security vendors, under Standard Contractual Clauses, adequacy " +
                "decisions and data-processing agreements; the India-storage commitments " +
                "it does make cover voice biometric data in its content-studio product " +
                "and payment data, not the ordinary API traffic our service generates. " +
                "So your transcript may leave India after every call, and we have " +
                "withdrawn the sentence that implied otherwise rather than qualifying it. " +
                "Section 3.4 of the sub-processor page sets out what that vendor's terms " +
                "permit. The language model we run ourselves — the in-app assistant a " +
                "client opens from their own dashboard — runs on one of three providers: " +
                "a hyperscale cloud provider's service (configured for its East US 2 " +
                "region, in the United States, and the one we run by default), a second " +
                "provider in the United States, or a third whose developer service names " +
                "no region we can request. The assistant runs only on a provider whose " +
                "published position on training with what it receives someone here has " +
                "actually read and, where the answer turns on which plan our own account " +
                "is on, recorded against that account. The second of those is not one of " +
                "them today, so it receives nothing. Since 9 October 2026 the in-app " +
                "assistant runs first on the third provider — so what you type into the " +
                "assistant, what you attach, and what it looks up in your account to " +
                "answer, unmasked, may be processed anywhere that provider operates — " +
                "and only while we hold a recorded confirmation that our own account " +
                "with it is on a plan under which it does not train on what is " +
                "submitted. Our account with it is a paid one, and that provider's " +
                "published terms for its paid service say it does not use prompts, " +
                "files or responses to improve its products; it keeps them for a " +
                "limited time only to detect misuse of its service. When it cannot " +
                "answer, the hyperscale provider in East US 2 answers instead, unless we " +
                "switch that fallback off, and it receives the same unmasked content. " +
                "If neither can answer, the post-call extraction company described " +
                "above stands in, and it is sent only the conversation's text, with " +
                "phone numbers, email addresses and identity numbers replaced by " +
                "markers: never a file and never anything the assistant looked up. " +
                "Until 22 August 2026 the default service was " +
                "configured for the South India region and this notice said so; the " +
                "claim that the language model runs in India is withdrawn, not reworded. " +
                "What the build enforces: the set of providers our code may reach for " +
                "the language model is fixed in the source, it appears there once, no " +
                "setting anyone can edit may carry a region, an endpoint or a provider, " +
                "and the release fails if any of that stops being true — so no code we " +
                "ship can send the model request to a provider or a place the source " +
                "does not declare, and that set moves only by a reviewed code change. " +
                "What it cannot enforce, stated plainly because the distinction is real: " +
                "for the hyperscale provider, the endpoint address does not name its own " +
                "region, and the region belongs to the account resource that address " +
                "points at — which resource that is, is an operational setting of ours. " +
                "So that the account we are configured to use, and its model deployment, " +
                "are genuinely in East US 2 is confirmed by a person against the " +
                "provider's console and filed as dated evidence, not proved by a build " +
                "check. The other providers place their processing on their own terms. " +
                "See the sub-processor page, section 3.2.",
            },
            {
              // The one entry in this section that names NO country, deliberately. §A5 of
              // the relayed reading records no region and no residency commitment
              // anywhere in that vendor's documents, and this is the section a reader
              // comes to for exactly that answer — so the gap is stated as a gap. The
              // United-States sentence quoted here is about who the service is FOR, and
              // is quoted rather than paraphrased so it cannot be read as a location.
              term:
                "The dearer voice quality is spoken by a company we cannot place, and we " +
                "would rather say so than name a country",
              detail:
                "An agent speaks in one of two voice qualities. The cheaper one is spoken " +
                "by the Indian provider described above. The dearer one is " +
                "synthesised by a different company, and " +
                "we have not established where it processes: its published documents, " +
                "as read to us, name no region and make no data-residency commitment, " +
                "and our build environment cannot reach its pages for us to check. So " +
                "the sub-processor register's location cell for it says NOT VERIFIED, " +
                "and this notice will not fill that in with a plausible country. Assume " +
                "processing outside India. Its privacy policy does say that its " +
                "services \u201care designed for users in the United States only and " +
                "are not intended for users located outside the United States\u201d — a " +
                "statement about who the service is for rather than about where the " +
                "processing happens, which is why it is quoted here rather than " +
                "summarised into a location. What reaches it is the words the agent " +
                "speaks, as text, and section 6 sets out both that and what its terms " +
                "permit it to do with them. It has received them since 11 October 2026, " +
                "for agents a client has put on that quality. Section 3.6 of the sub-processor page describes the dearer " +
                "quality's company and lists what nobody here has established about it.",
            },
            {
              term:
                "What the in-app assistant sends to a language model, once the account " +
                "owner has turned it on",
              detail:
                "Nothing, until the account owner turns the assistant on (section 3.2). " +
                "After that, the assistant looks things up in the account to answer: the " +
                "client's leads and contacts, their calls, their campaigns, their " +
                "agents, a count-based summary of how the business is doing, and their " +
                "own knowledge content. What it reads goes to the model as it is, with " +
                "nothing masked: phone numbers and contact details as digits and words, " +
                "and a call's full transcript and its summary in full. What a person " +
                "types into the assistant goes too, unmasked, and so does a file a " +
                "person attaches to a question (section 3.2). On the hourly job " +
                "described in section 3.2, a run of earlier questions and answers is " +
                "read back to the model to distil durable notes. All of it runs on the " +
                "language-model providers described above and in the same places, with " +
                "the one limit stated there: the standby that stands in when neither " +
                "of the others can answer is sent only the conversation's text with " +
                "identifiers replaced by markers, and never a file or anything the " +
                "assistant looked up.",
            },
            {
              term: "The application and the database",
              detail:
                "Run on a single virtual server at {{PRIMARY_HOSTING_LOCATION}}, with " +
                "PostgreSQL on the same host. This is the store that holds phone numbers, " +
                "transcripts, summaries and lead records, and it has run the service " +
                "since 7 October 2026. Our own call program runs on it too, unless we " +
                "move the program to the cloud service described in the entry on the " +
                "call itself.",
            },
            {
              term: "Recordings, exports and archived call documents",
              detail:
                "Stored with an object-storage provider. We ask it to place the bucket in " +
                "its Asia-Pacific region — that is a placement preference the provider " +
                "applies where it can, not a residency commitment, and it does not " +
                "offer an India-only jurisdiction. So this data is stored outside " +
                "India, and asking for Asia-Pacific does not change that. The provider " +
                "publishes no datacentre for that region, so we do not name a country " +
                "for it either.",
            },
            {
              term: "The call itself",
              detail:
                "Our own program runs the call, on our own application server or in a " +
                "cloud service's Mumbai region, on numbers a phone carrier rents to us. " +
                "Your voice goes to an Indian speech company whose policy allows " +
                "processing outside India, and the words go to a language-model provider " +
                "that lets us choose no region, so they should not be assumed to stay in " +
                "India while the call is happening. On the dearer voice quality the " +
                "agent's words also go to the separate company described above. We " +
                "record the call into our own storage, and our own copies are the system " +
                "of record, held as described above. If a backup voice platform runs " +
                "calls, they are processed in the United States: it documents that calls " +
                "using our own speech and language accounts run on its servers there. " +
                "From 7 October 2026 until December 2026 calls ran on a different hosted " +
                "voice platform, which may still hold records of those calls until it " +
                "deletes them; it told us in writing that it processes and stores in " +
                "India, which we report as its statement and not as a term we hold. The " +
                "sub-processor page carries the detail.",
            },
            {
              term: "Transactional email and error monitoring",
              detail:
                "Our email-delivery and error-monitoring providers are operated from " +
                "outside India. The first receives email addresses; the second receives " +
                "error reports that pass through a redaction hook before they leave the " +
                "process. Sign-in is no longer on " +
                "this list: it used to be operated by an overseas provider and is now " +
                "ours, running on the same server as the rest of the application.",
            },
          ],
        },
        {
          kind: "callout",
          tone: "warning",
          title: "One claim you may have seen elsewhere",
          text:
            "If any WHYB Voice page, deck or proposal tells you that all data stays in " +
            "India, it is stating an intention rather than the enforced position, and " +
            "this section overrides it. That now includes anything of ours written " +
            "before 22 August 2026 which said the language model runs in an Indian " +
            "region: it did, it does not any more, and the sentence is withdrawn rather " +
            "than qualified. What is enforced today is the model-endpoint pinning " +
            "described above — one declared region, moved only by a reviewed code " +
            "change — and that region is in the United States.",
        },
      ],
    },
    {
      id: "retention",
      heading: "9. How long it is kept",
      blocks: [
        {
          kind: "para",
          text:
            "Retention is set per client and per category of data, and a nightly job " +
            "enforces it. The periods below are the defaults a new client account " +
            "receives; a client can lengthen them, and the product refuses to shorten the " +
            "recording period below the floor described underneath.",
        },
        {
          kind: "table",
          caption:
            "Default retention periods and what happens at the end of them",
          columns: ["Category", "Default period", "What happens"],
          rows: PUBLISHED_RETENTION.map((row) => [
            row.label,
            row.period,
            row.what,
          ]),
        },
        {
          kind: "para",
          text:
            "Our copies of call recordings are kept for 90 days and then deleted. The " +
            "database refuses to store a shorter recording period, and the retention job " +
            "refuses to act on one if it somehow existed. Our own program leaves no " +
            "recording or transcript with anyone else; the speech company and the " +
            "language-model provider keep what they receive on their own terms (section " +
            "8, and the sub-processor page). A backup voice platform, while it runs calls, " +
            "keeps the recording and transcript in its own record of each call; it " +
            "publishes no period for this and gives us no way to delete one call " +
            "ourselves, so a deletion is asked of it in writing. The voice platform calls " +
            "ran on until December 2026 was set to keep both for no longer than the " +
            "shorter of the client's recording and transcript periods, capped by its " +
            "plan, and may hold them until it deletes them. Clients in " +
            "regulated sectors — banking, insurance, securities — may be subject to " +
            "longer minimums set by their own regulator, and are responsible for " +
            "configuring accordingly.",
        },
        {
          kind: "callout",
          tone: "warning",
          title:
            "What an erasure does to knowledge content, and what it deliberately does not",
          text:
            "This callout used to say that the two stores above reached no retention " +
            "period at all and that an erasure never looked at knowledge content. Both " +
            "have been built since, and a public document that is wrong about our own " +
            "controls is a defect even when the error runs in your favour, so it is " +
            "corrected rather than quietly dropped. What is true now: both stores are on " +
            "the same nightly job as everything else, with the periods in the table " +
            "above. An erasure request SEARCHES a client's knowledge content for the " +
            "person's number and reports how many documents mention it — and does not " +
            "edit or delete any of it. That is a deliberate limit, not a gap: the " +
            "material is the client's own writing, and a processor silently rewriting a " +
            "client's documents would be the larger wrong. The count is on the erasure " +
            "certificate so the client can act on it.",
        },
        {
          kind: "para",
          text:
            "Backups are kept for 35 days. For up to 35 days after data is erased, a copy " +
            "may still exist in a backup; that copy is not accessible to the product, is " +
            "not used for any purpose, and ages out on its own. If a backup ever has to " +
            "be restored, replaying any erasures that completed after the restore point " +
            "is a mandatory step of the restore procedure.",
        },
        {
          kind: "para",
          text:
            "Client account data — your identity, your organisation record, your " +
            "invoices — is kept for as long as the account exists and afterwards for as " +
            "long as tax and limitation law requires the underlying records.",
        },
      ],
    },
    {
      id: "security",
      heading: "10. How it is protected",
      subsections: [
        {
          id: "controls",
          heading: "10.1 What is actually in place",
          blocks: [
            {
              kind: "list",
              items: [
                "Each client's data is isolated at the database level by forced row-level " +
                  "security. The application connects with a role that cannot bypass it, " +
                  "and a cross-client read returns zero rows. Tests assert this for every " +
                  "table that holds client data.",
                "Two entirely separate sign-in realms — one for clients, one for our " +
                  "operators — with separate applications, separate cookies and no shared " +
                  "session logic.",
                "Multi-factor authentication is mandatory for operator accounts and is " +
                  "enforced by the server on every request, including reads. A token that " +
                  "does not evidence a second factor is refused; a token that says nothing " +
                  "about one is also refused.",
                "Role-based permissions, with the map from every endpoint to its required " +
                  "permission asserted when the service starts, so a route cannot ship " +
                  "without a declared lock behind it.",
                "Our staff can see all of a client's data (section 4.3). Viewing a " +
                  "client's own screens is read-only, requires a short-lived signed grant " +
                  "naming that person and that client, and is audited twice.",
                "The audit record and the consent, billing and usage ledgers are " +
                  "insert-only, enforced by database triggers rather than by convention. " +
                  "Corrections are compensating entries; nothing is rewritten. Audit " +
                  "entries are chained with a keyed hash so a removal or an edit is " +
                  "detectable.",
                "Transcripts are redacted by default on every screen, export and " +
                  "notification. Besides the account owner's audited read (section 4.2), two " +
                  "processes read the full text, and sections 3.2 and 8 say where it goes: the first pass after each call, and the in-app " +
                  "assistant once the account owner has turned it on. The redaction " +
                  "pair also backs the log formatter, the error-reporting hook and every " +
                  "operator alert. Traces are redacted at the exporter rather than at each " +
                  "call site.",
                "Phone numbers, transcript text and extracted fields are never written to " +
                  "application logs. Identifiers only.",
                "Credentials are encrypted at rest with a per-secret key wrapped by a " +
                  "master key that exists only in the process environment and never in the " +
                  "database.",
                "TLS everywhere with HSTS; object storage buckets block public access at " +
                  "the account level; every signed link we issue expires, and all but " +
                  "one kind expires in five minutes. The exception is a link to a " +
                  "recording, which is sized to that recording — twice the call's " +
                  "duration, never less than five minutes and never more than two hours " +
                  "and five minutes — so that it outlives the audio it opens. Section " +
                  "4.1 says why.",
                "The phone carrier's callbacks are accepted only at addresses carrying a " +
                  "secret only it was given, and with its signature where it signs. Each " +
                  "call our program takes carries a signed ticket for that one call. " +
                  "Outgoing webhooks to a client's own systems are signed.",
                "Per-client spend and rate ceilings, and a global switch that halts all " +
                  "outbound dialling at once.",
              ],
            },
          ],
        },
        {
          id: "no-certification",
          heading: "10.2 What we do not claim",
          blocks: [
            {
              kind: "callout",
              tone: "warning",
              title: "No certification, and no pretence of one",
              text:
                "WHYB Voice holds no ISO 27001 certificate, no SOC 2 report and no other " +
                "third-party security certification, and has not been independently " +
                "penetration-tested. The backup and restore mechanism is built but the " +
                "restore drill has not yet been run successfully. If a certification " +
                "matters to your procurement, ask us — do not assume one from the " +
                "controls listed above.",
            },
          ],
        },
        {
          id: "breach",
          heading: "10.3 If something goes wrong",
          blocks: [
            {
              kind: "para",
              text:
                "We run a documented incident procedure: classify, contain, investigate " +
                "using the audit and delivery records, and notify. Where a breach affects " +
                "a client's caller data, we notify that client without undue delay so that " +
                "they, as the Data Fiduciary, can meet their own notification duties to " +
                "the Data Protection Board and to affected people. Where it affects a " +
                "client's own account data, we notify the client and the Board as " +
                "required. The Data Processing Addendum states the operative commitment.",
            },
          ],
        },
      ],
    },
    {
      id: "children",
      heading: "11. Children",
      blocks: [
        {
          kind: "para",
          text:
            "WHYB Voice is a business tool. It is not directed at children, we do not " +
            "knowingly create accounts for anyone under 18, and no part of the product is " +
            "designed to be used by a child.",
        },
        {
          kind: "para",
          text:
            "A child may nonetheless telephone a business and reach an agent. India's law " +
            "puts additional obligations on the Data Fiduciary where a child's personal " +
            "data is processed, including verifiable parental consent and a prohibition " +
            "on tracking or behavioural advertising directed at children. Those duties sit " +
            "with the client, who knows their own customer base; a client whose service " +
            "is aimed at or commonly reaches children should say so and take advice before " +
            "recording calls. We do not build profiles of callers and we do not carry out " +
            "behavioural advertising for anyone.",
        },
      ],
    },
    {
      id: "rights",
      heading: "12. Your rights, and how to use them",
      subsections: [
        {
          id: "rights-list",
          heading: "12.1 What the rights are",
          blocks: [
            {
              kind: "para",
              text:
                "Under the Digital Personal Data Protection Act 2023 a data principal has " +
                "the right to a summary of the personal data being processed and of the " +
                "processing activities, the right to correction, completion, updating and " +
                "erasure, the right to nominate someone to exercise the rights on their " +
                "behalf, and the right to grievance redressal. Those rights are exercised " +
                "against the Data Fiduciary.",
            },
            {
              kind: "callout",
              tone: "note",
              title:
                "The phased commencement, and why we give it as a period rather than a date",
              text:
                "The rights above come from an Act that is passed but mostly not yet " +
                "operative. The DPDP Rules 2025 phase it in, and rule 1 of those Rules " +
                "does it by COUNTING FROM THEIR OWN PUBLICATION rather than by naming " +
                "days: the Data Protection Board framework on publication, the Consent " +
                "Manager provisions twelve months after it, and the substantive " +
                "obligations — notice, consent, data principal rights and grievance " +
                "redressal — eighteen months after it. Eighteen months lands in the " +
                "middle of May 2027, and we are not going to print a day we have not " +
                "checked: we have not read the gazette copy ourselves, the sources we " +
                "have read give the publication date as either 13 or 14 November 2025, " +
                "and the derived date moves with it. Nothing on this page turns on which " +
                "of the two it is. Until that point the Information Technology Act 2000 " +
                "and the 2011 sensitive-personal-data rules remain the operative law. We " +
                "are not waiting for 2027: the rights below are already implemented and " +
                "already honoured. We describe the timetable so that you can tell what is " +
                "a legal entitlement today from what is a commitment we have chosen to " +
                "make early.",
            },
          ],
        },
        {
          id: "rights-client",
          heading: "12.2 If you are a client user, about your own account data",
          blocks: [
            {
              kind: "para",
              text:
                "Write to {{DATA_PROTECTION_CONTACT_EMAIL}}. We will verify that you are " +
                "who you say you are before acting — an unverified request is itself a " +
                "route to a breach — and respond within 30 days, and in any event within " +
                "the 90-day outer limit the DPDP Rules set for grievance redressal. Most " +
                "of your account data you can also see and correct yourself in the " +
                "dashboard.",
            },
          ],
        },
        {
          id: "rights-caller",
          heading: "12.3 If you were a caller",
          blocks: [
            {
              kind: "para",
              text:
                "Ask the business whose agent handled your call. They are the Data " +
                "Fiduciary and it is their record. The product gives them two things they " +
                "can use immediately:",
            },
            {
              kind: "list",
              items: [
                "A subject access export, keyed to your phone number, containing the call " +
                  "records, the redacted transcripts, the lead record, the consent " +
                  "entries, any do-not-call entry, the calling lists your number is on, " +
                  "call-backs promised to you, the notes an agent wrote when it passed " +
                  "your call to a person, anything an agent remembers about you " +
                  "between calls, the details each call captured and the objections you " +
                  "raised on it, and the automated follow-ups your number is in. Recordings are reported as present or absent " +
                  "rather than as a link, because a link in an emailed document is a " +
                  "working key to the audio. Other people's numbers appearing inside a " +
                  "summary are masked: honouring your right must not disclose somebody " +
                  "else's data.",
                "An erasure request, which locates you across calls, transcripts, " +
                  "extractions, leads, campaign lists, stored delivery bodies and archived " +
                  "call documents, carries out the erasure, and produces a certificate " +
                  "recording what was done and when. Two levels of evidence sit on it, " +
                  "and it tells you which is which: for each call record and each lead " +
                  "record cleared, a one-way hash of that record, so an auditor can " +
                  "check which rows were reached without the certificate carrying your " +
                  "number; for everything else it touched — transcript turns, extracted " +
                  "fields, recordings, campaign list rows, delivered payload bodies, " +
                  "archived call documents and knowledge-base matches — a count. The " +
                  "certificate states its own limits rather than overclaiming.",
              ],
            },
            {
              kind: "para",
              text:
                "If you do not know which business it was, or they will not act, contact " +
                "{{DATA_PROTECTION_CONTACT_EMAIL}}. We will identify the client from the " +
                "number and the date, pass the request on, and tell you we have done so. " +
                "We cannot erase a client's records on your instruction alone — as their " +
                "Processor we act on their instructions — but we can and will make sure " +
                "the request reaches somebody who can.",
            },
          ],
        },
        {
          id: "rights-limits",
          heading: "12.4 What an erasure does not remove, and why",
          blocks: [
            {
              kind: "para",
              text:
                "Every certificate we issue states these limits, with the single " +
                "exception marked below, which is new and is being added to the " +
                "certificate. They are listed here so " +
                "that nobody has to file a request to find out.",
            },
            {
              kind: "list",
              items: [
                "Consent-ledger entries are kept, and they carry the number. They are the " +
                  "append-only proof that the calls were lawful; destroying them would " +
                  "destroy the evidence that consent existed.",
                "Billing records are kept. They carry no personal data and deleting them " +
                  "would rewrite a closed billing period.",
                "Call rows survive with their personal fields cleared, rather than being " +
                  "deleted, so the minutes that were billed stay countable.",
                "A recording younger than the 90-day floor WHYB Voice applies to all " +
                  "recordings as a platform policy is not " +
                  "destroyed early. It is scheduled: the link to it is cleared " +
                  "immediately so nothing in the product can reach, play or export it, a " +
                  "destruction date is fixed at the moment the request runs, and the audio " +
                  "is destroyed automatically on that date without a second request. The " +
                  "certificate states the date.",
                "Copies of the calls held by a voice platform the calls ran on: the " +
                  "backup platform, for calls it ran, and the platform calls ran on until " +
                  "December 2026. We ask it in writing to delete what it holds of your " +
                  "calls, and we report its copy as deleted only once it confirms the " +
                  "deletion in writing. A person's erasure is not passed to the speech " +
                  "company or the language-model provider our own program uses, which keep " +
                  "what they receive on their own terms: the speech company by default for " +
                  "30 days after it was last accessed (the sub-processor page, section " +
                  "3.4).",
                "Knowledge content a client uploaded is SEARCHED for the number, and the " +
                  "number of matching documents is reported on the erasure certificate — " +
                  "but nothing in it is edited or deleted. This list said the content was " +
                  "not searched at all, which was wrong in the client's favour and is " +
                  "corrected here rather than dropped. So if your details are in a " +
                  "document a client uploaded for their agent to answer from, the client " +
                  "is told how many of their documents mention you, and removing them is " +
                  "manual work on their side.",
                "Backups age out on their own 35-day cycle.",
                "A client's conversations with the in-app assistant are searched for " +
                  "the number, and every stored question or answer that contains it is " +
                  "deleted. The notes the assistant distils from those conversations are " +
                  "NOT searched, and that is NOT YET ON THE CERTIFICATE: identifiers are " +
                  "stripped from those notes before they are written, but the pass that " +
                  "strips them recognises phone numbers and document numbers, not names, " +
                  "so a first name typed into a question can survive in one. They are " +
                  "deleted at 180 days whether or not anybody asks, and entirely when the " +
                  "account closes. We would rather tell you that the erasure does not " +
                  "reach them than let the list imply it does.",
              ],
            },
          ],
        },
      ],
    },
    {
      id: "changes",
      heading: "13. Changes to this notice",
      blocks: [
        {
          kind: "para",
          text:
            "We will update this notice when what the product does changes. Material " +
            "changes affecting clients are notified by email to the account owner before " +
            "they take effect. The version in force is always the one published here, and " +
            "the date it took effect is shown at the top.",
        },
      ],
    },
    {
      id: "contact",
      heading: "14. Contact, and how to complain",
      blocks: [
        {
          kind: "definitions",
          items: [
            {
              term: "Questions about how your personal data is processed",
              detail:
                "{{DATA_PROTECTION_CONTACT_NAME}}, {{DATA_PROTECTION_CONTACT_EMAIL}}. " +
                "This is the contact rule 9 of the DPDP Rules 2025 requires us to " +
                "publish, and we repeat it in every reply to a rights request.",
            },
            {
              term: "Complaints",
              detail:
                "{{GRIEVANCE_OFFICER_NAME}}, {{GRIEVANCE_OFFICER_DESIGNATION}}, " +
                "{{GRIEVANCE_OFFICER_EMAIL}}. The grievance redressal page sets out the " +
                "timetable and what to include.",
            },
            {
              term: "Suspected security problems",
              detail: "{{SECURITY_CONTACT_EMAIL}}.",
            },
            {
              term: "Who you are dealing with",
              detail:
                "{{LEGAL_ENTITY_NAME}}, Udyam registration number " +
                "{{ENTITY_REGISTRATION_NUMBER}}, principal place of business " +
                "{{REGISTERED_ADDRESS}}. Telephone {{CONTACT_PHONE}}. That address " +
                "identifies the Data Fiduciary; we do not operate a postal channel.",
            },
          ],
        },
        {
          kind: "para",
          text:
            "If we do not resolve your complaint you may take it to the Data Protection " +
            "Board of India. You do not need our permission and you do not lose any other " +
            "remedy by complaining to us first.",
        },
      ],
    },
  ],
};
