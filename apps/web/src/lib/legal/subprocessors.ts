import type { LegalDocument } from "./types";

/**
 * One published category of sub-processor, defined once so the rendered table, the names
 * the page may print, and the coverage guard all read the same rows.
 *
 * `key` is the identifier `docs/legal/SUBPROCESSOR-REGISTER.md` files each named vendor
 * under, and `scripts/check_subprocessor_coverage.py` holds the two together: every vendor
 * the code can reach must be in that register, its category must be a `key` here, and every
 * key here must have at least one vendor behind it. `named` is the short list of companies
 * this page MAY print, and only those; the register marks the same rows "Named publicly".
 */
interface CategoryRow {
  readonly key: string;
  readonly category: string;
  readonly named: readonly string[];
  readonly does: string;
  readonly receives: string;
  readonly location: string;
  readonly status: string;
}

/**
 * The categories, and the one place the public vendor picture exists.
 *
 * ## Why categories and not names (D-679)
 *
 * WHYB Voice does not name its telephony or voice providers publicly. The founder chose the model a competitor already
 * publishes (app.outpero.com/security, read 6 Oct 2026): a table of CATEGORIES, and a named
 * list on request. The named list lives in `docs/legal/SUBPROCESSOR-REGISTER.md`, which is
 * never rendered; the per-vendor evidence classes this header used to carry moved there with
 * it.
 *
 * ## What moving to categories must NOT do
 *
 * Remove a fact. Every disclosure the named rows made is still here, reworded about the
 * category: that call audio and transcripts may leave India; that the extraction
 * provider's own terms permit training on what it receives unless consent is declined; its
 * retention figures; that the "no vendor trains on your data" promise is narrowed to our own
 * conduct;
 * the call recording and our 90-day copy; the language model's United States region;
 * and every NOT VERIFIED location. Where one category holds companies in different states,
 * the cell says which state each is in without naming it. A category that merges two
 * companies' positions must never borrow the better one for both.
 *
 * Names are printed only where naming is unavoidable and harmless to the white label:
 * the payment gateway a client pays through, and services a client connects to its own
 * account itself (so the client necessarily knows the counterparty).
 *
 * ## The `status` column is load-bearing
 *
 * Production runs our own call loop (`ENGINE=pipecat`, D-1125). Each row says which state its
 * companies are in — in the running path, configured but off, selected only if the client
 * turns it on, a contingency nobody has selected, or a former company that may still hold
 * what it received. A former row stays until that company's deletion is recorded
 * (`runbooks/processor-erasure.md` §6), because leaving the list earlier would tell a
 * client its copy is gone before anyone knows it is.
 */
export const SUBPROCESSOR_CATEGORIES: readonly CategoryRow[] = [
  {
    key: "telephony",
    category: "Telephony",
    named: [],
    does:
      "The calling numbers and the phone line. A phone carrier where we hold an account " +
      "rents the numbers in your business's name, places and answers the calls, and " +
      "passes their sound to the program that runs the call (the next row).",
    receives:
      "The caller's and the called number, when each call happened and how long it " +
      "lasted, and the sound of the call as it carries it. To rent a number in a " +
      "business's own name: the business's legal name, its GST number and its " +
      "registration or GST certificate; where the backup voice platform in the next row " +
      "rents a number, also the owner's name. We do not ask the carrier to record.",
    location:
      "The carrier we use says in its published documentation that it offers Indian " +
      "numbers only on accounts kept in its India data region, so an account that rents " +
      "them, as ours does, is kept there. Where it keeps its own call records beyond " +
      "that has not been verified. The second carrier is an Indian company whose storage " +
      "location has not been verified.",
    status:
      "Core: every call is carried by the carrier we have chosen. The second carrier is " +
      "configured, not enabled. While the backup voice platform runs calls, it may rent " +
      "numbers itself.",
  },
  {
    key: "voice-platform",
    category: "Voice platform",
    named: [],
    does:
      "RUNS THE CALL. Since December 2026 calls are run by our own call program, which " +
      "answers, listens, thinks, speaks and records with services on our own accounts: a " +
      "speech company turns what the caller says into text and speaks the cheaper of our " +
      "two voice qualities, a language-model provider's model answers (the language-model " +
      "row), and a separate voice-synthesis company speaks the dearer quality (the " +
      "text-to-speech row). The program runs on our own application server (the hosting " +
      "row) or on a cloud service built for such programs, in that service's Mumbai " +
      "region. A hosted voice platform is kept ready as a backup: it runs calls only while " +
      "we have switched them to it, and conducts them with the same speech, model and " +
      "voice services on our own accounts.",
    receives:
      "The speech company receives the caller's live audio. The language-model provider " +
      "receives the words of the conversation, the agent's instructions, the passages of " +
      "your knowledge the agent looks up during the call and, where the account has " +
      "switched caller continuity on, a short note of what a returning caller said " +
      "before. Our program holds the call in memory while it lasts and writes nothing said " +
      "on a call to its logs; where it runs on the cloud service, that service holds the " +
      "call in memory too. The program records the call straight into our own storage, " +
      "where we keep the recording for 90 days. While the backup platform runs calls, it " +
      "receives the caller's live audio both ways, the transcript, the caller's and called " +
      "numbers, the agent's instructions, the details a campaign holds about the person " +
      "called, and a recording, which we copy into our own storage and keep for 90 days.",
    location:
      "Our program: our own application server (the hosting row), or the cloud service's " +
      "Mumbai region. The speech company is an Indian company whose published policy " +
      "allows processing outside India (section 3.4), and the language-model provider " +
      "lets us choose no region, so the sound and the words of a call should be assumed to " +
      "leave India while the call lasts. Where the cloud service keeps its own logs has not " +
      "been established. The backup platform: the United States; its published " +
      "documentation says calls that use our own speech and language accounts are " +
      "processed on its United States servers whatever else is set, and ours always are.",
    status:
      "Core: every call runs on our program. The cloud service is configured, not " +
      "enabled, until we move the program onto it. The backup platform is configured, not " +
      "enabled: it carries calls only while we have switched them to it, and that switch " +
      "is a change under section 5. No data processing agreement is in place with the " +
      "carrier, the cloud service or the backup platform (section 3.7).",
  },
  {
    key: "former-voice-platform",
    category: "Former voice platform",
    named: [],
    does:
      "Ran the whole call from 7 October 2026 until calls moved to our own program in " +
      "December 2026: it answered and placed the calls on numbers it rented to us, " +
      "recognised speech, ran the language model, spoke and recorded. It runs no calls " +
      "now and receives nothing new.",
    receives:
      "Nothing now. It holds what it received for the calls it ran until it deletes it: " +
      "the recordings, transcripts, summaries and collected details of those calls, the " +
      "caller's and called numbers, the agents' instructions and knowledge, and the voices " +
      "our own staff made on it from a consenting speaker's recording — one of our staff " +
      "or someone we engage, never one of your callers.",
    location:
      "Its published privacy policy, read on 6 October 2026, says it stores data with a " +
      "cloud provider in India, and that its language-model step may be processed outside " +
      "India by the model providers it uses; it told us in writing on 7 October 2026 that " +
      "it processes and stores in India, which we report as its statement and not as a " +
      "commitment we hold.",
    status:
      "Former. It may still hold the records of calls it ran before December 2026 until " +
      "it deletes them. We set it to keep each client's calls for no longer than that " +
      "client's own recording and transcript periods, capped by its plan, and asked it to " +
      "delete a call's content when our period for that call ended or an erasure reached " +
      "it, while it ran calls for us. We record its copy as deleted only once it confirms " +
      "the deletion in writing, and this row leaves the list when that is recorded for " +
      "everything it holds for us (section 3.7).",
  },
  {
    key: "post-call-extraction",
    category: "Post-call extraction",
    named: [],
    does:
      "The first pass that reads the transcript after a call and pulls the client's " +
      "fields out of it. The same company is the in-app assistant's standby in the " +
      "language-model row. It also hears every call and speaks the cheaper voice " +
      "quality (the voice-platform and text-to-speech rows).",
    receives:
      "The raw, unredacted transcript. This is the one path that must see raw text: a " +
      "callback-number field needs the actual digits. As the assistant's standby it " +
      "receives only the assistant conversation's text, with phone numbers, email " +
      "addresses and identity numbers replaced by markers — never a file a user " +
      "attached and never anything the assistant read in the client's account.",
    location:
      "An Indian company, and NOT India for the data. Its published privacy policy " +
      "states that personal data may be transferred to and processed in countries " +
      "outside India, and names United States cloud infrastructure and analytics " +
      "providers, European Union model and security vendors, and other jurisdictions as " +
      "necessary to provide the service — with EU Standard Contractual Clauses, adequacy " +
      "decisions and data-processing agreements as the safeguards. Its India-storage " +
      "commitments cover voice biometric data in its content-studio product and payment " +
      "data, not the ordinary API traffic our service generates. So the transcript may be " +
      "processed outside India on this leg.",
    status:
      "Core. Section 3.4 sets out what its own terms permit it to do with what it " +
      "receives, including model training.",
  },
  {
    key: "text-to-speech",
    category: "Text-to-speech",
    named: [],
    does:
      "Turns what an agent says into speech during the call. The cheaper of the two voice " +
      "qualities is spoken by the same speech company that hears the caller (the " +
      "voice-platform row), and the dearer one by a separate voice-synthesis company. Both " +
      "are on our own accounts, and the program that runs the call sends them the agent's " +
      "words.",
    receives:
      "The words the agent speaks, sent as text while it speaks them — which can include " +
      "personal data the caller has given, such as their name or the details of an order, " +
      "wherever the agent says it back. The voice-synthesis company receives nothing " +
      "else. Not the caller's own audio, not the transcript of what the caller said, not " +
      "the recording, and nothing from your dashboard. The speech company for the cheaper " +
      "quality also hears the caller, as the voice-platform row says. The voice-synthesis " +
      "company also holds one voice clone that our own staff made from a staff member's " +
      "own voice, recorded with that person's written consent, which we offer to clients " +
      "as one of the voices they can choose: it is not a caller's or a client's voice, and " +
      "no client data goes into it.",
    location:
      "The cheaper quality: an Indian company whose published policy allows processing " +
      "outside India (section 3.4). The dearer quality: NOT VERIFIED, and we would rather " +
      "say so than name a country. The company's own " +
      "pages cannot be read from our build environment; what we hold is a reading of them " +
      "relayed to us, which records no data-residency commitment and no region we could " +
      "ask for, and records that its published privacy policy says its services “are " +
      "designed for users in the United States only and are not intended for users " +
      "located outside the United States” — a statement about who the service is for " +
      "rather than where data is processed. Assume processing outside India.",
    status:
      "Core for the cheaper quality: the words of every agent on it go to the speech " +
      "company. Enabled for the dearer quality since 11 October 2026, on paid and trial accounts " +
      "alike: whenever an agent on that quality speaks on a call, its words go to this " +
      "company. Section 3.6 is what a client should read before choosing the dearer " +
      "quality.",
  },
  {
    key: "language-models",
    category: "Language models",
    named: [],
    does:
      "The model that answers callers runs on our own account with the third provider in " +
      "this row, which the voice-platform row describes for the call. The providers in " +
      "this row also serve the in-app assistant a client's own people open from their " +
      "dashboard. Three providers, and a client's choice of model is also a choice of " +
      "provider and place (section 3.3). The default is a hyperscale cloud provider's " +
      "service, which is the assistant's fallback for a client whose own model cannot " +
      "serve it, and runs the hourly job that distils durable business facts out of past " +
      "assistant conversations. A second provider can be configured but does NOT serve " +
      "the in-app assistant: nobody here has read that provider's published position on " +
      "what it may do with what an API sends it, and an unread position is not a " +
      "permission. A third serves the assistant only while we hold a recorded " +
      "confirmation that our own account with it is on a plan under which it does not " +
      "train on what is submitted. Since 9 October 2026 that third provider answers the " +
      "in-app assistant FIRST, while that confirmation holds, and the default provider " +
      "answers it when the third cannot. The post-call extraction company is the " +
      "assistant's standby if no other provider can answer; there it answers in prose " +
      "only, is given none of the assistant's look-up tools, cannot read a client's " +
      "leads, calls or campaigns, and cannot fill in a form or propose a change.",
    receives:
      "On a call, the third provider receives what the voice-platform row describes. From " +
      "the in-app assistant, nothing from a client's account until its account owner has " +
      "turned the assistant on. After that, unmasked: what the client's users type; the files they " +
      "attach to a question (pictures, PDFs and the text found in them, and the text of " +
      "text, CSV, Word, Excel and PowerPoint files); and what the assistant reads in that " +
      "client's own account to answer them — leads and contacts with their phone " +
      "numbers and contact details, calls with their full transcripts and summaries, " +
      "campaign and agent names, counts, and the client's own knowledge content " +
      "(section 3.5). The third provider and the default provider receive all of it; " +
      "the standby receives only masked conversation text (the post-call extraction " +
      "row). The second provider is not used. Nothing from the in-app assistant " +
      "reaches it. None of them receives the recording.",
    location:
      "Outside India for all three. The default provider: United States — its East US 2 " +
      "region, by configuration. This has moved twice: until 19 August 2026 the language " +
      "model ran in an Indian cloud region; from 19 August 2026 in a different Indian " +
      "region, in South India; since 22 August 2026 in East US 2. Its endpoint does not " +
      "name its own region, so this is a setting we make and check by hand rather than " +
      "one a build can prove (section 3.2). The second provider: United States, with no " +
      "Indian region to request. The third: global — its developer service names no " +
      "region we can request, so we cannot pin where it processes and do not claim to. " +
      "Because the third answers every caller, the words of every call are processed in " +
      "that unpinned place; and because it answers the in-app assistant first, so is what " +
      "a client's user types into the assistant and what it looks up to answer, while the " +
      "condition above holds.",
    status:
      "Core for the third provider, whose model answers every caller and the in-app " +
      "assistant while the condition above holds; for the assistant, the default " +
      "provider is Core when the condition does not hold or the third cannot answer. Our account with the third " +
      "provider is a paid one, and its published terms for its paid service say it does " +
      "not use prompts, files or responses to improve its products, and keeps them for a " +
      "limited time only to detect misuse of its service. The second provider receives " +
      "nothing.",
  },
  {
    key: "hosting",
    category: "Cloud hosting and database",
    named: [],
    does:
      "Runs the application, the background workers and the PostgreSQL database, and our " +
      "call program unless it runs on the cloud service in the voice-platform row.",
    receives:
      "Everything held in the database: phone numbers, transcripts, summaries, lead " +
      "records, account data. Where our call program runs on it, each call while it " +
      "lasts.",
    location:
      "{{PRIMARY_HOSTING_LOCATION}}. The server has run the service since 7 October 2026.",
    status: "Core.",
  },
  {
    key: "object-storage",
    category: "Object storage and backups",
    named: [],
    does: "Stores files outside the database, including the database's own backups.",
    receives:
      "Call recordings, exports, the archived raw call documents, the bodies delivered " +
      "to client CRMs, database backup segments, and the files a client's user attaches " +
      "to the in-app assistant, kept privately until the conversation ends and 30 days at " +
      "most.",
    location:
      "Outside India. We ask the provider to place the bucket in its Asia-Pacific region. " +
      "That is a preference it honours where it can and not a residency commitment — it " +
      "guarantees a jurisdiction only for the European Union, the United States, and " +
      "United States government workloads, and offers no India-only jurisdiction — so " +
      "this data is stored outside India and may be stored outside Asia. We do not name a " +
      "city: the provider documents this region only as Asia-Pacific and does not publish " +
      "which datacentre serves it.",
    status: "Core.",
  },
  {
    key: "edge-network",
    category: "Website edge network",
    named: [],
    does: "Sits in front of the site: TLS, caching and protection against attack.",
    receives: "Every HTTP request, including IP addresses.",
    location: "Global.",
    status: "Core.",
  },
  {
    key: "email",
    category: "Email delivery",
    named: [],
    does: "Transactional email: lead alerts and account notices to a client, and operator alerts.",
    receives:
      "The recipient's email address; in a lead alert, the lead's name and " +
      "the call summary. The phone number is masked before the email is composed. " +
      "Operator alerts carry identifiers only.",
    location: "United States.",
    status: "Core. An SMTP server of your own choosing is the alternative and is selectable.",
  },
  {
    key: "monitoring",
    category: "Error monitoring and tracing",
    named: [],
    does:
      "Error and performance monitoring for our own services, and performance traces — " +
      "which request went where and how long each step took — when a deployment is set " +
      "to send them to a tracing collector. No company is chosen for the collector: its " +
      "address is a setting, and it can be a service of ours on our own host or a " +
      "monitoring vendor's.",
    receives:
      "Error reports, timing spans and identifiers. Personal data is stripped before " +
      "anything leaves the process: the redaction pair backs the log formatter, the " +
      "error-reporting hook and breadcrumbs, and traces are redacted at the exporter " +
      "rather than at each call site.",
    location:
      "The error-monitoring provider is operated from outside India. The tracing " +
      "collector is wherever it is configured to run, and nothing is configured.",
    status:
      "Configured, not enabled. Error monitoring activates only when its address is set; " +
      "with no collector address there is no tracing at all. If a monitoring vendor is " +
      "ever chosen for tracing, that is a change notified under clause 5 of the Data " +
      "Processing Addendum.",
  },
  {
    key: "payments",
    category: "Payments — Razorpay",
    named: ["Razorpay"],
    does:
      "Card, UPI and netbanking payments for self-serve top-ups, automatic top-ups on a " +
      "UPI Autopay or card approval the client gives, refunds, and chargeback handling.",
    receives:
      "Payer contact details and payment metadata; for automatic top-ups, the approving " +
      "member's name, email and mobile number. Card numbers and UPI details never reach us: " +
      "we keep only the payment provider's customer and approval references.",
    location: "India.",
    status: "Configured, not enabled. No merchant account has been confirmed.",
  },
  {
    key: "identity-verification",
    category: "Identity verification",
    named: [],
    does:
      "Verifies a client business owner's Aadhaar or PAN through DigiLocker, when the " +
      "client chooses that route instead of a manual review.",
    receives:
      "The owner's DigiLocker sign-in happens on the provider's page. We receive the " +
      "record the owner chose and the provider's reference. The record can include the " +
      "date of birth, gender, address and contact details, a photo link and, for a PAN, " +
      "the full number; we read it in memory and keep only the name on it, a masked " +
      "Aadhaar or PAN and the reference. We store no document or image from this route.",
    location: "An Indian company; where it processes is not yet confirmed in writing.",
    status:
      "Configured, not enabled. It activates only when the provider's credentials are " +
      "set; until then a client verifies by manual review.",
  },
  {
    key: "knowledge-search",
    category: "Knowledge search",
    named: [],
    does:
      "Stores and searches the knowledge content a client publishes for their agents, for " +
      "the in-app assistant and the search over your own records in the dashboard. If it were selected, the look-ups an " +
      "agent makes during a call would search it too; today they search our own database " +
      "(the hosting row). A second company is a contingency for " +
      "text embeddings, needed only if the store adopted does not bundle its own.",
    receives:
      "Every passage of the knowledge a client has published — the text of the FAQs, " +
      "price lists, staff names and contact numbers they uploaded — and the questions " +
      "asked of it: what a client's user types into the in-app assistant, what they " +
      "search their own records for, and what an agent looks up for a caller. Never the call audio, never a transcript, and never " +
      "a recording.",
    location:
      "NOT VERIFIED for the store. It is software we intend to run on our OWN server, in " +
      "which case nothing reaches the company that writes it; its address is a setting, " +
      "so an operator could point it at a service that company runs instead. Nobody here " +
      "has read that company's own terms or retention position: its site cannot be " +
      "reached from our build environment. Either way, the store buys the embedding for " +
      "each question from a model vendor on our account, described in the " +
      "language-model row. The contingency embedding company is outside India.",
    status:
      "Configured, NOT SELECTED: the product ships set to a different store and nothing " +
      "of anybody's has reached this one. Two cautions belong with it: switching it on is " +
      "an operator setting that takes effect on the next request with no release, so this " +
      "row can become live without a code change; and when an account is closed, removing " +
      "its knowledge from this store rests on our own reading of how that software " +
      "deletes, which nobody has been able to check against the company's documentation. " +
      "Our own record of exactly what was sent drives the removal, and the erasure is " +
      "refused outright rather than reported as done if the store will not accept it. The " +
      "embedding company is a contingency and is not selected.",
  },
  {
    key: "messaging",
    category: "WhatsApp messaging — Meta, AiSensy, Interakt",
    named: ["Meta", "AiSensy", "Interakt"],
    does:
      "Sends a WhatsApp message to a lead using an approved template — as a post-call " +
      "follow-up, or as an action the agent triggers during the call. Meta's WhatsApp " +
      "Business service directly, or AiSensy or Interakt as alternative WhatsApp Business " +
      "Solution Providers carrying the in-call action on your behalf.",
    receives:
      "The recipient's phone number and the template's variables — whatever your action " +
      "was configured to fill them with. Never the recording or the transcript.",
    location:
      "Meta: global. AiSensy and Interakt: NOT VERIFIED, and we would rather say so than " +
      "name a country — neither company's documentation could be read from our build " +
      "environment. If you are choosing one of them, ask them directly, and ask us to " +
      "fill this in.",
    status:
      "Configured, not enabled for the post-call follow-up: no messaging provider has " +
      "been chosen for it and the code refuses to send until one is. The in-call action " +
      "is client-enabled — it runs on a credential you supply for your own account with " +
      "the provider you choose. Either way a separate, recorded messaging opt-in is " +
      "required for every recipient, and consent to be called never satisfies it.",
  },
  {
    key: "client-integrations",
    category: "Integrations you connect — Google, Meta, Zoho, HubSpot, Razorpay",
    named: ["Google", "Meta", "Zoho", "HubSpot", "Razorpay"],
    does:
      "Services you connect to your own account, which act only on your instruction and " +
      "under your own terms with each company — they are YOUR processors, not ours: Google " +
      "Sheets (writes each new lead, or a caller's answers, into a sheet you own, and " +
      "looks a caller up in it), Google Calendar (reads free time on a calendar you own " +
      "and adds a booking to it as a calendar event), Zoho CRM and HubSpot (look a caller up by their " +
      "number and create or update their record), Razorpay (creates a payment link on " +
      "your own Razorpay account, paid to you, which your agent sends on your WhatsApp), " +
      "and Meta Lead Ads (retrieves the answers a person submitted on your Facebook or " +
      "Instagram lead form, so the agent can call them back). None of them is a model " +
      "request. Your own API, if you connect one, is the same: called with the caller's " +
      "number and the values you configured, from our servers.",
    receives:
      "Sheets: the lead's fields, including name and — depending on the option you choose " +
      "— the phone number in raw or masked form, or the answers your action collects. " +
      "Calendar: the event's start and end time, its title, and the caller's " +
      "number in its description. Zoho CRM and HubSpot: the caller's number and the " +
      "fields your action fills. Razorpay: the amount, your description and the caller's " +
      "number. Lead Ads: the lead form answers, including name and phone number. Never " +
      "the recording or the transcript.",
    location: "Global.",
    status:
      "Client-enabled. Sheets is reached through the Google account you connect, and only " +
      "the spreadsheets you choose in Google's file picker; disconnecting it in WHYB Voice " +
      "or in your Google account withdraws access. Lead Ads works per lead source, only " +
      "where you have supplied the access token for your own Page. Calendar is " +
      "available once WHYB Voice's sign-in app with Google is approved; until then every " +
      "calendar route refuses cleanly. Zoho CRM and HubSpot likewise reach only an account " +
      "you connect yourself by signing in, and disconnecting revokes the access (HubSpot: " +
      "uninstall the app in HubSpot as well). Razorpay uses the API keys you give us for " +
      "your own account, sealed and never shown again. Only the account owner can connect " +
      "any of them.",
  },
];

/**
 * The company names this page may print, derived from `SUBPROCESSOR_CATEGORIES`. Every
 * other sub-processor is unnamed here and listed in the internal register.
 */
export const PUBLICLY_NAMED_SUBPROCESSORS: readonly string[] = [
  ...new Set(SUBPROCESSOR_CATEGORIES.flatMap((row) => row.named)),
];

export const SUBPROCESSORS: LegalDocument = {
  slug: "subprocessors",
  title: "Sub-processors",
  shortTitle: "Sub-processors",
  summary:
    "Every category of third party that processes personal data on our behalf, what " +
    "reaches it, and where it is processed. A named list is available on request.",
  appliesTo:
    "Clients assessing WHYB Voice, and anyone reading the Privacy Policy or the Data " +
    "Processing Addendum — both of which incorporate this page.",
  sections: [
    {
      id: "how-to-read",
      heading: "1. How to read this page",
      blocks: [
        {
          kind: "para",
          text:
            "A sub-processor is a third party — a company or an individual — that we " +
            "engage to process personal data as part of delivering the service. Under " +
            "clause 5 of the Data Processing Addendum, this page and the named list " +
            "described in section 4 are the authorised list, and they are what we notify " +
            "changes against.",
        },
        {
          kind: "para",
          text:
            "Sub-processors are listed here by CATEGORY. Each row describes every company " +
            "we use in that category: what it does, what reaches it, where it processes, " +
            "and its status. Where the companies in one category differ — one live and " +
            "one switched off, or one whose location we know and one whose location we " +
            "do not — the row says so rather than giving the better answer for both. We " +
            "name a company only where you pay it or connect it to your own account " +
            "yourself. The names of the rest are available on request (section 4).",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "What is running, and what is only configured",
          text:
            "Since December 2026 the service runs its calls on our own call program, " +
            "described in section 2. This page describes the system as built and " +
            "configured, including parts that are not in use, because a buyer needs the " +
            "whole picture before they sign. The Status column tells you which is which, " +
            "and every entry marked otherwise than Core is one that only starts " +
            "processing when a specific decision is taken — by us or by you.",
        },
        {
          kind: "definitions",
          items: [
            {
              term: "Core",
              detail:
                "In the path for every client. Data reaches this category as soon as the " +
                "service runs at all.",
            },
            {
              term: "Client-enabled",
              detail:
                "Only processes data if you switch the corresponding feature on in your " +
                "own account. If you never connect it, it never sees anything of yours.",
            },
            {
              term: "Configured, not enabled",
              detail:
                "The integration exists in the product and is switched off. It refuses " +
                "to send rather than silently working, and turning it on is a deliberate " +
                "act.",
            },
            {
              term: "Former",
              detail:
                "No longer used, and nothing new is sent to it. It may still hold what it received " +
                "until it deletes it, and the row says what and how we follow it up. It " +
                "leaves this page when its deletion is recorded.",
            },
            {
              term: "Contingency",
              detail:
                "An alternative kept ready in case the primary choice fails. Nothing has " +
                "been sent to it and no account exists. If one is ever adopted, that is a " +
                "change notified under clause 5 of the Data Processing Addendum.",
            },
          ],
        },
        {
          kind: "callout",
          tone: "note",
          title: "Some Location cells say NOT VERIFIED, and that is the honest answer",
          text:
            "The Location column says where the companies in a category process the data " +
            "they receive. Where we have read a company's own published position, it says " +
            "so; where a person confirms it by hand against a console rather than a build " +
            "check, the row says that too, and section 3.2 explains which. Some cells say " +
            "NOT VERIFIED. That is not an oversight we forgot to fill in: those are " +
            "companies nobody here has been able to confirm, on a page whose only job is " +
            "telling you where data goes, and inventing a plausible country would be " +
            "worse than the gap. Every one of them is switched off or reached only " +
            "through a choice made for your account, so nothing reaches it unless " +
            "somebody decides it does. The one in use is the dearer voice quality's " +
            "company, which receives an agent's words once that agent is put on that " +
            "quality — and section 3.6 says what we do know about it and what we still " +
            "do not.",
        },
      ],
    },
    {
      id: "register",
      heading: "2. The categories",
      blocks: [
        {
          kind: "table",
          caption: "Sub-processor categories, the data each receives, and where it is processed",
          columns: [
            "Category",
            "What it does for us",
            "Personal data it receives",
            "Location",
            "Status",
          ],
          rows: SUBPROCESSOR_CATEGORIES.map((row) => [
            row.category,
            row.does,
            row.receives,
            row.location,
            row.status,
          ]),
        },
      ],
    },
    {
      id: "cautions",
      heading: "3. Seven things a careful reader should know",
      subsections: [
        {
          id: "call-residency",
          heading: "3.1 Where the call is handled, and why that is not India",
          blocks: [
            {
              kind: "callout",
              tone: "warning",
              title: "Assume the call itself may be handled outside India",
              text:
                "Our program runs on our own application server or in the cloud " +
                "service's Mumbai region. The speech company that hears the caller and the " +
                "provider whose model answers may process outside India, and on the dearer " +
                "voice quality the agent's words also go to a voice-synthesis company whose " +
                "location we have not verified (section 3.6). So a client should not " +
                "assume that the live audio of their calls, or the words of the " +
                "conversation, stay in India while the call is happening. The recording " +
                "goes from our program to our own storage. If the backup platform runs " +
                "calls, they are processed in the United States: its published " +
                "documentation says calls that use our own speech and language accounts " +
                "run on its servers there, and all of ours do.",
            },
            {
              kind: "para",
              text:
                "The hearing, the cheaper voice and the first-extraction work after every " +
                "call are with an Indian company. It does NOT follow that they stay in " +
                "India, and until 27 August 2026 this paragraph let you read it that way. " +
                "That company's own published privacy policy permits it to " +
                "transfer personal data to and process it in countries outside India, " +
                "including on United States cloud infrastructure and with European Union " +
                "model and security vendors; section 3.4 sets that out with what its " +
                "terms allow it to do with the data. What none of it sits alongside any " +
                "more is a language model in India. Until 22 August 2026 this paragraph " +
                "said the model inference itself did not leave the country; since that " +
                "date the in-app assistant's default model is in the United States, and " +
                "the model that answers callers is with a provider that names no region. " +
                "Section 3.2 says what " +
                "moved and what we still promise about it. Our own copy of the recording " +
                "and transcript — the system of record, the one the product reads " +
                "and the one our retention periods govern — is in the storage " +
                "described in the table above.",
            },
          ],
        },
        {
          id: "llm-residency",
          heading: "3.2 The language model is no longer in India or with one vendor, and what we still promise",
          blocks: [
            {
              kind: "callout",
              tone: "warning",
              title: "Two claims we have withdrawn, not narrowed",
              text:
                "Until 22 August 2026 this page told you that the language model ran in " +
                "an Indian region, and that every model we offered ran with one vendor " +
                "from one account resource. Neither is true any more and we are not " +
                "going to keep the sentences alive with qualifiers: on that date the " +
                "default model's region moved to East US 2, in the United States, " +
                "withdrawing the claim that model inference happens in India; and the " +
                "product now offers models from three providers, so a client's choice of " +
                "model is also a choice of provider and place. What replaced both claims " +
                "is set out below, and it is a promise about our code rather than about a " +
                "country or a single vendor.",
            },
            {
              kind: "para",
              text:
                "Until 19 August 2026 the language model ran on an endpoint whose own " +
                "address contained the region it served, so a check in our build could " +
                "read the region out of the code and fail the release if it were ever " +
                "anything else. The provider we run by default now uses an address that " +
                "contains no region at all: the region is a property of the account " +
                "resource the address points at, not of the address. That is a " +
                "genuinely weaker guarantee than the one we could make in July, and it " +
                "was weaker before the region moved — the two changes are separate and " +
                "we would rather you read both here than infer either later.",
            },
            {
              kind: "para",
              text:
                "What the build still proves, in a shape that survived the move to more " +
                "than one provider: the set of providers our code may reach for the " +
                "language leg is fixed in the source, written down once, and no " +
                "configuration field is allowed to carry a region, an endpoint or a " +
                "provider it does not name. So no change to our software can send the " +
                "language leg to a provider or a place the source does not declare; " +
                "only a reviewed change to that declaration can, and the build refuses " +
                "that change until every other file in the tree agrees with it. What " +
                "moved on 22 August 2026 is which region the default provider names, and " +
                "what changed since is that there is now more than one provider to " +
                "choose between — not whether the set of them is pinned in code.",
            },
            {
              kind: "para",
              text:
                "One thing that sentence does not cover, and we would rather write it " +
                "than let you assume it away. For the leg served from the hyperscale " +
                "provider, the address our code builds names an account resource, and " +
                "which resource it names is an operational setting of ours, not a line " +
                "of code — so an operator pointing the service at a resource created in " +
                "another region would move that leg's processing without any check " +
                "above failing. Nothing else about that region is machine-readable " +
                "either, which is why the reading below is done by a person against that " +
                "specific resource. We treat a move like that as a change of processing " +
                "location, notified under clause 5 of the Data Processing Addendum " +
                "before it takes effect, and not as a settings change that happens to " +
                "have a consequence.",
            },
            {
              kind: "callout",
              tone: "warning",
              title: "Facts a person confirms, not the build",
              text:
                "For the leg served from the hyperscale provider: first, that the " +
                "provider account itself was created in the East US 2 region — the same " +
                "attestation as before, aimed at the current region. Second, that the " +
                "model deployment inside it is the regional kind rather than the " +
                "provider's global default, which would process requests wherever there " +
                "is capacity in the world; that one is unchanged by the move and still " +
                "matters, because a global deployment would put your callers' words in a " +
                "country neither of us has named. Both are read from the provider's " +
                "console by a person, dated and filed as evidence, and neither can be " +
                "seen from the endpoint, from the response, or from any check we could " +
                "write. The other providers a client can choose place their processing " +
                "on their own terms, stated in the language-model row above — one of " +
                "them names no region we could pin at all. We say all of this because a " +
                "document that called it machine-enforced would be overstating it.",
            },
          ],
        },
        {
          id: "byok",
          heading: "3.3 You can choose the model, across providers, and what that means",
          blocks: [
            {
              kind: "para",
              text:
                "The model that answers a caller runs on our own account with the third " +
                "provider in the language-model row. What follows describes the models " +
                "we run for the in-app assistant. All of them run under our own accounts " +
                "with each provider, against endpoints our code pins.",
            },
            {
              kind: "para",
              text:
                "You can choose which of the models we run your account uses. This " +
                "section used to say that choosing a model moved " +
                "which model answered and moved nothing about who processed your " +
                "callers' data or where — that every model on the list was served by " +
                "the same vendor, from the same account resource, in the region named " +
                "on this page. That was written when only one provider was on the " +
                "list, and it is no longer true. The models on offer now run with three " +
                "providers in more than one place, so your choice is a choice of which " +
                "provider handles the language leg and where. The single-vendor, " +
                "single-region promise this section used to make is WITHDRAWN, not " +
                "narrowed. What has NOT changed: the set of providers our code may reach " +
                "at all is fixed in code and moves only by a reviewed change to it, " +
                "never by a control on a screen — ours or yours — and the one operator " +
                "setting that can still reach where a given provider processes is the " +
                "account resource named in section 3.2.",
            },
          ],
        },
        {
          id: "speech-vendor-terms",
          heading: "3.4 What the speech company's own terms allow, including model training",
          blocks: [
            {
              kind: "callout",
              tone: "warning",
              title: "Your calls and their transcripts may be processed outside India, and the company's terms permit it to train on what it receives",
              text:
                "We chose an Indian company to hear callers, to speak the cheaper voice " +
                "quality and for post-call extraction, and that is still true of the " +
                "company. Two things in its own published documents are not what an " +
                "Indian company implies, and this page stated both wrongly until " +
                "27 August 2026. First, its privacy policy says personal data may be " +
                "transferred to and processed in countries outside India, and names " +
                "United States cloud infrastructure and analytics providers, European " +
                "Union model and security vendors, and other jurisdictions as necessary " +
                "to provide the service; the safeguards it names are EU Standard " +
                "Contractual Clauses, adequacy decisions and data-processing agreements. " +
                "Its India-storage commitments cover voice biometric data in its " +
                "content-studio product and payment data, not the ordinary API traffic " +
                "our service generates. Second, its terms of service (version 2.0, effective " +
                "29 July 2026) permit it, at their paragraph 17.5, to use inputs, outputs " +
                "and usage data to train its machine-learning models — in accordance with " +
                "its privacy policy and applicable law, and where required subject to a " +
                "consent that may be declined or withdrawn, with access to certain of its " +
                "offerings possibly restricted if it is declined. That clause does not " +
                "vary by plan: free credits, pay-as-you-go and paid accounts are treated " +
                "alike.",
            },
            {
              kind: "para",
              text:
                "Since December 2026 this company receives much more than it did. It hears " +
                "every caller, live, and reads the words of every agent on the cheaper " +
                "voice quality, as well as reading every transcript after the call. Its " +
                "terms permit it to train on what it receives, on every plan it sells, " +
                "unless a signed order form says otherwise, and a live voice cannot be " +
                "masked on its way to it.",
            },
            {
              kind: "para",
              text:
                "We have not signed an order form or enterprise agreement with that " +
                "company. Paragraph 6.2 of its terms gives a signed order form precedence " +
                "over the terms, which is the only route by which we could promise you " +
                "something stronger than the paragraph above — so until we have one we " +
                "will not write the stronger sentence. Clause 2 of the Data Processing " +
                "Addendum states what we do and do not promise about training as a " +
                "result, and if a no-training commitment from this company is a condition of " +
                "your signing, tell us before you sign rather than after.",
            },
            {
              kind: "para",
              text:
                "What that company says about keeping what it receives, so this page is " +
                "complete rather than only corrected. Content submitted through its " +
                "APIs — inputs and outputs — is retained by default for 30 days after " +
                "last access, on a setting it describes as user-configurable; account " +
                "and profile data for the life of the account plus 90 days unless " +
                "earlier deletion is requested in writing; voice samples and models " +
                "until consent is withdrawn plus 30 days; and security incident logs " +
                "for seven years. On a deletion request it says it deletes within " +
                "30 days of verifying the request, except where retention is required " +
                "by law, where the data is needed for ongoing legal proceedings, or " +
                "where technical limitations prevent deletion — in which case it " +
                "anonymises instead. One gap we will not paper over: we have not been " +
                "able to find where in that company's console the 30-day content " +
                "retention is actually changed, so we do not claim to have changed it " +
                "and we do not describe a control we have not found.",
            },
          ],
        },
        {
          id: "in-app-assistant",
          heading: "3.5 What the in-app assistant sends out, and what it keeps",
          blocks: [
            {
              kind: "para",
              text:
                "Section 3 was headed “four things” until 1 September 2026 and " +
                "this is the fifth, added because the assistant inside a client's " +
                "dashboard changed shape and no page a client reads said so. It used to " +
                "do two things: answer questions about the screen in front of it, and " +
                "fill in that screen's fields. It now also looks things up in the " +
                "client's own account — their leads, their recent calls, their " +
                "campaigns, their agents, counts describing how the business is doing, " +
                "and their own knowledge content — and it can propose a small set of " +
                "changes for a person to confirm. Since 9 October 2026 it can also make " +
                "the changes a person asks for: one that can be taken back and reaches " +
                "nobody is made at once with an Undo, and anything that calls someone, " +
                "spends money, publishes, deletes or changes the do-not-call list still " +
                "waits for a person to confirm it. Since 15 October 2026 it is off for " +
                "every client account until that account's owner turns it on, once, by " +
                "ticking a box in the assistant's panel after reading a short statement " +
                "of what it sends; we record who ticked it, when, and which version of " +
                "the statement they saw, and ask again if the statement changes " +
                "materially. Our own staff's assistant in our administration console " +
                "needs no tick and masks nothing.",
            },
            {
              kind: "para",
              text:
                "Once the owner has turned it on, what the language-model providers on " +
                "the assistant leg receive is unmasked, and the language-model row above " +
                "says it: what a person types, the files they attach, and what the " +
                "assistant reads in the account to answer — leads and contacts with " +
                "their phone numbers and contact details, and calls with their full " +
                "transcripts and summaries. Every read of a full transcript writes an " +
                "audit entry. The one exception is the standby, the post-call " +
                "extraction company, whose own terms permit training: it is sent only " +
                "the conversation's text with phone numbers, email addresses and " +
                "identity numbers replaced by markers, never a file and never anything " +
                "the assistant read — a property of the code rather than an " +
                "instruction in a prompt, which matters because a prompt is not an " +
                "access control. As for the assistant, a provider serves it only where somebody here has read " +
                "that provider's " +
                "own published position on training with what it receives, and, where " +
                "the answer depends on which plan our account is on, recorded that " +
                "answer against the account. One offered provider fails that test today " +
                "and the language-model row says so.",
            },
            {
              kind: "para",
              text:
                "The assistant also keeps something. It stores what a client's user " +
                "asked, as they typed it, and what it answered, per person; that record " +
                "is deleted when the user's last signed-in session ends or expires, when " +
                "they start again, when the client's transcript retention period runs " +
                "out, when the account closes, and, for anything containing a caller's " +
                "phone number, when that caller's erasure request runs. An hourly job " +
                "reads a run of those back to a language model to distil short durable " +
                "notes about the business, and the instructions of routines a user " +
                "saves are kept too. Identifiers are stripped before those notes and " +
                "instructions are written; that pass catches numbers, not names. The " +
                "notes are deleted after 180 days and entirely when an account closes. Section 3.2 of the Privacy Policy describes them, " +
                "section 9 carries the period, and section 12.4 states the one thing an " +
                "erasure request does not do with them.",
            },
            {
              kind: "para",
              text:
                "Since 15 October 2026 a client's user can attach up to five files to a " +
                "question: pictures, PDFs, and text, CSV, Word, Excel and PowerPoint files. " +
                "The user's own browser prepares each one — a picture is re-drawn without " +
                "its location and camera details, an Office file is reduced to its text, " +
                "and a PDF goes as it is with the text the browser found in it, read only " +
                "if the PDF itself cannot be — " +
                "and our service streams what arrives into the object-storage provider's " +
                "private storage without opening it, then sends it as it is to the " +
                "language-model provider answering that question, unredacted: a number, " +
                "a name or anything else in an attached file reaches the provider whole, " +
                "and the standby is never sent one. We do not " +
                "review attached files, redact them or scan them for malware. The client, " +
                "as Data Fiduciary, decides what its people may attach and is responsible " +
                "for having the right to share it (Terms of Service, clause 5; Data " +
                "Processing Addendum, clause 2). The files are deleted when the user " +
                "removes one, clears the conversation, or their last signed-in session " +
                "ends or expires; when the account closes; and in any case within 30 days " +
                "by a rule on the storage itself. The conversation keeps only how many " +
                "files a question carried, never their names or contents.",
            },
          ],
        },
        {
          id: "voice-vendor-terms",
          heading: "3.6 What the voice-synthesis company's own terms allow, and what we have not established",
          blocks: [
            {
              kind: "callout",
              tone: "warning",
              title: "It permits training on what it receives and sells its no-retention option only on a plan we cannot buy",
              text:
                "The dearer of the two voice qualities is spoken by a separate " +
                "voice-synthesis company, and a client choosing it should read what that " +
                "company's own published documents say before they do. Our program sends " +
                "the agent's words for the dearer quality to that company, on our own " +
                "account with it. The three things below are all quoted from its documents rather " +
                "than inferred from them. Its privacy policy says it may use information it " +
                "receives to generate output and to train and enhance the models behind " +
                "its services, and offers an opt-out form whose effect is forward-only — " +
                "it stops future use for training and does not reach anything used " +
                "before the day it is submitted. Its zero-retention option, under which " +
                "submitted text and generated audio are not kept at all, is available " +
                "only on its enterprise plan; on the plans we could buy, what it keeps is " +
                "governed by its published data-processing agreement instead, and that " +
                "agreement is where the question is answered rather than by the " +
                "zero-retention option. And its privacy policy states that its services " +
                "“are designed for users in the United States only and are not " +
                "intended for users located outside the United States” — which we " +
                "quote in full because it is an unusual thing for an Indian business's " +
                "supplier to say, and paraphrasing it would soften it.",
            },
            {
              kind: "para",
              text:
                "What we have NOT established, listed rather than left for you to " +
                "assume. We have not established where this vendor processes the text " +
                "we send it: its published documents, as read to us, name no " +
                "region and make no residency commitment, so the Location cell says so " +
                "instead of naming a country. We have not established the retention " +
                "periods that apply on a plan we could actually buy — only that they " +
                "come from the data-processing agreement and not from the zero-retention " +
                "option. We have not established whether that agreement can be entered " +
                "on a self-serve plan without a sales conversation, so we do not tell " +
                "you that one is in place. Each of those is a question with an answer " +
                "somebody can get, and none of them is a gap we would fill with a " +
                "plausible sentence.",
            },
            {
              kind: "para",
              text:
                "Two limits on all of the above. First, it receives anything only for " +
                "agents a client has put on the dearer quality: it has received their " +
                "words since 11 October 2026. Second, it receives only the words your " +
                "agent speaks — never the caller's audio, the transcript, the recording, " +
                "or anything from your dashboard — so the material above bears on what " +
                "your agent says, which can include personal data a caller gave, such as " +
                "a name or the details of an order, where the agent says it back, and not " +
                "on the call as a whole. An agent on the cheaper quality sends nothing to " +
                "this company: its voice is made by the speech company that also hears " +
                "the caller, whose own terms permit it to train on what it receives " +
                "(section 3.4), so that is not a refuge either — only a different " +
                "recipient.",
            },
          ],
        },
        {
          id: "call-runtime",
          heading: "3.7 Our own call program, the backup platform, and the platform we used before",
          blocks: [
            {
              kind: "callout",
              tone: "warning",
              title: "No company runs your calls for us, and the ones that receive part of a call are listed here",
              text:
                "Since December 2026 our own program runs every call. The companies that " +
                "receive something from a call are the phone carrier, the speech company, " +
                "the language-model provider, the voice-synthesis company where an agent " +
                "is on the dearer quality, and the cloud service if we move the program " +
                "onto it. None of them is asked to keep a recording or transcript for us: " +
                "the recording goes to our own storage and the transcript to our own " +
                "database. What the speech company and the language-model provider keep " +
                "of what they receive is set by their own terms (section 3.4 and the " +
                "language-model row). No data " +
                "processing agreement is in place yet with the carrier or the cloud " +
                "service, and clause 5 of the Data Processing Addendum says so.",
            },
            {
              kind: "para",
              text:
                "The backup platform. A hosted voice platform is kept ready to run calls " +
                "if our program cannot, and runs none until we switch calls to it. While " +
                "it does, it runs each call on our own speech, model and voice accounts, " +
                "on its United States servers (section 3.1). Its published documentation " +
                "says it keeps the recording, the transcript and the collected details in " +
                "each call's record. It does not say for how long, it publishes no " +
                "position on training that we have found, and its interface gives us no " +
                "way to delete one call, so a request to erase a person is sent to its " +
                "support in writing and recorded as done only when it confirms it. No data " +
                "processing agreement is in place with it, and we represent nothing beyond " +
                "what it publishes.",
            },
            {
              kind: "para",
              text:
                "The platform we used before. From 7 October 2026 until December 2026 a " +
                "hosted voice platform ran the whole call: it answered on numbers it " +
                "rented to us, heard the caller, ran the model, spoke and recorded. It " +
                "runs no calls now, but it may still hold the recordings, transcripts and " +
                "details of the calls it ran until it deletes them, which is why it is " +
                "still on this page. While it ran calls for us we set it to keep each " +
                "client's calls for no longer than that client's own recording and " +
                "transcript periods, capped by its plan, and asked it to delete a call's " +
                "content when our period for that call ended and for every call of a " +
                "person who asked to be erased or a client whose account was closed. Its " +
                "founder told us in writing on 7 October 2026 that it would sign a data " +
                "processing agreement and how it treats recordings on each of its plans; " +
                "we hold no signed agreement with it, so those are its statements and not " +
                "terms we hold. We record its copy of anything as deleted only once it confirms the " +
                "deletion in writing, and we will not tell a person their records there " +
                "are gone before then.",
            },
          ],
        },
      ],
    },
    {
      id: "named-list",
      heading: "4. The named list",
      blocks: [
        {
          kind: "para",
          text:
            "A named list of our current sub-processors — each company, the category it " +
            "is in, what it receives, where it processes and its status — is available " +
            "on request. Email {{DATA_PROTECTION_CONTACT_EMAIL}}. It carries the same " +
            "facts as the table above, company by company, and it is the list the " +
            "notices in section 5 are given against: a new company in a category already " +
            "on this page is notified exactly as a new category would be.",
        },
      ],
    },
    {
      id: "changes",
      heading: "5. Changes to this list",
      blocks: [
        {
          kind: "para",
          text:
            "We will give clients at least 30 days' notice by email before a new " +
            "sub-processor starts processing their data, or before an existing one moves " +
            "to a materially different location. A client who reasonably objects on data " +
            "protection grounds may raise it with us under clause 5 of the Data " +
            "Processing Addendum, and if we cannot find a workaround they may terminate " +
            "the affected part of the service without penalty for the remainder of the " +
            "term.",
        },
        {
          kind: "para",
          text:
            "The move of the language model from South India to East US 2 on 22 August " +
            "2026 is exactly the event that sentence describes: an existing " +
            "sub-processor moving to a materially different location. It cost nothing, " +
            "and the only reason it cost nothing is that no client account was live, so " +
            "there was nobody owed 30 days' notice and nobody with a right to object. " +
            "We would rather write that than let the change look free. With a client " +
            "live, the same move would have to be notified by email 30 days " +
            "before it took effect, a client could object on data-protection grounds, " +
            "and if we could not offer them a workaround they could terminate the " +
            "affected part of the service without penalty — which is the cost this " +
            "clause is for, and the reason a region is not a thing we change casually.",
        },
        {
          kind: "para",
          text:
            "Replacing an existing sub-processor with one performing the same function in " +
            "an emergency — a vendor outage or a security incident — may happen without " +
            "notice. We will tell affected clients as soon as we reasonably can, and in " +
            "any event within 72 hours.",
        },
      ],
    },
  ],
};
