import type { LegalDocument } from "./types";

/**
 * The Data Processing Addendum — WHYB Voice as Processor, the client as Fiduciary.
 *
 * Written against the DPDP Act's own vocabulary rather than the GDPR's, because the
 * instrument that binds here is section 8(1)-(2): the Fiduciary is responsible for
 * processing carried out on its behalf and may engage a Processor only under a valid
 * contract, and rule 6 of the DPDP Rules 2025 requires that contract to impose equivalent
 * security safeguards. Annex B is therefore not a marketing list — it is the clause that
 * makes rule 6(f) satisfiable, and every measure in it is one that exists in the code
 * today. Where a measure is aspirational it is absent, and where a limit is real it is in
 * clause 9 or in a callout that names it. (This said "clause 9 or clause 12"; the
 * Addendum has ten clauses and two annexes, so it pointed at nothing.)
 *
 * ## The Processor is a person, and clause 1 names the form
 *
 * Nothing in this Addendum ever identified the Processor at all — it inherited the
 * parties clause from the Terms, which until 26 August 2026 described a company that
 * does not exist (`docs/legal/LEGAL-OPS-PLAYBOOK.md:16`, `:80-96`). A processing
 * contract that does not say who the processor is fails at the first thing rule 6 of the
 * DPDP Rules 2025 is read for, so clause 1 IDENTIFIES the supplier — name, registration
 * number, principal place of business — and states no legal form at all. It used to
 * state one, and explain at length that the DPDP Act's definitions turn on "person"
 * rather than "company" so nothing was owed differently; that narration went on
 * 2 September 2026 (the founder's decision), and what it was defending is better said by
 * the obligations themselves, which is where clause 1 now points. Clause
 * 3 answers the same worry with the assurance and not with our staffing: the controls bind EVERY
 * operator account without exception, which is a property of the code — MFA is required
 * by REALM (`authn/routes.py:298`, `service.MFA_REQUIRED_REALMS`), not by who the
 * operator is. That bullet used to name the headcount ("one individual … the proprietor
 * and anyone he engages") and say the same thing twice; the assurance survived and the
 * composition went (26 Aug 2026, the founder's instruction that these documents stop
 * disclosing our scale and staffing). Do not put it back: the reader's guarantee does
 * not depend on how many of us there are.
 *
 * ## The clause numbers in the prose are CROSS-REFERENCES and were wrong
 *
 * Sub-processors are clause 5. Clause 9 twice, and `/legal/subprocessors` three times,
 * cited "clause 6" — which is the data-principal help clause — for the sub-processor
 * change notice a client's counsel would go and read. Nothing type-checks a clause
 * number, so `tests/legal.test.tsx` now resolves every "clause N" in the set against
 * the numbered headings of the document it points at.
 */
export const DPA: LegalDocument = {
  slug: "dpa",
  title: "Data Processing Addendum",
  shortTitle: "Data Processing Addendum",
  summary:
    "The contract term that governs how WHYB Voice processes your callers' personal data " +
    "as your Data Processor.",
  appliesTo:
    "Every WHYB Voice client. It forms part of the Terms of Service and applies " +
    "automatically — you do not need to sign a separate copy, though we will sign one if " +
    "your procurement requires it.",
  sections: [
    {
      id: "roles",
      heading: "1. Roles, scope and precedence",
      blocks: [
        {
          kind: "para",
          text:
            "In this Addendum \"we\" means {{LEGAL_ENTITY_NAME}} (Udyam registration " +
            "number {{ENTITY_REGISTRATION_NUMBER}}, principal place of business " +
            "{{REGISTERED_ADDRESS}}), and \"you\" means the client named on the " +
            "account. Every obligation below — the security measures in Annex B, the " +
            "48-hour breach clock in clause 7, the audit right in clause 10 — binds us, " +
            "and clause 14 of the Terms of Service is the only thing that limits what we " +
            "owe you under them.",
        },
        {
          kind: "para",
          text:
            "This Addendum applies whenever we process personal data on your behalf. For " +
            "that data you are the Data Fiduciary and we are your Data Processor within " +
            "the meaning of the Digital Personal Data Protection Act 2023. Section 8(1) of " +
            "that Act makes you responsible for compliance in respect of processing carried " +
            "out on your behalf; this Addendum is the contract section 8(2) requires " +
            "before you may engage us at all.",
        },
        {
          kind: "list",
          items: [
            "As Data Fiduciary you, not we, are responsible for: having a lawful basis " +
              "for, and giving the notice the law requires to, the people whose data you " +
              "put into WHYB Voice — your callers, leads and contacts; what you and your " +
              "people type into the in-app assistant, attach to it or ask it to read; " +
              "turning the assistant on, because the account owner's tick is your " +
              "instruction to process that data with AI models (clause 2); and your own " +
              "use of the answers it gives.",
            "WHYB Voice is not responsible for: that data, how it was collected and your " +
              "lawful basis for it; your notices to and consents from your callers, leads " +
              "and contacts; your instructions, including turning the assistant on; what " +
              "your people enter into the assistant; and the decisions you take on what " +
              "the assistant or an agent produces. You warrant those matters, and the " +
              "indemnity in clause 14.2 of the Terms of Service covers them.",
            "What we are responsible for, and do: we process your data lawfully and only " +
              "on your documented instructions, keep it secure (clause 4), delete it on " +
              "schedule (clause 8), notify you of a personal data breach as clause 7 and " +
              "the law require, and use only the sub-processors we disclose (clause 5). " +
              "Nothing in this Addendum limits a duty the law places on us as your Data " +
              "Processor that cannot be limited by contract.",
          ],
        },
        {
          kind: "para",
          text:
            "For your own account data — the identities of your users, your organisation " +
            "record, your billing and tax details — we are the Data Fiduciary, this " +
            "Addendum does not apply, and the Privacy Policy governs.",
        },
        {
          kind: "para",
          text:
            "Where this Addendum conflicts with the Terms of Service on the handling of " +
            "personal data, this Addendum governs.",
        },
      ],
    },
    {
      id: "instructions",
      heading: "2. Processing on your instructions",
      blocks: [
        {
          kind: "para",
          text:
            "We process your callers' personal data only on your documented instructions, " +
            "and for no other purpose. Your instructions are: these documents, the " +
            "configuration you set in the product (your agents, their prompts, your " +
            "extraction schema, your retention periods, your integrations, which " +
            "of the AI models we run your agents use, and which of your own people you " +
            "allow to curate the knowledge your agents answer from), the changes one of " +
            "your people confirms in the product — including a change the in-app " +
            "assistant proposed and they accepted — and any " +
            "further written instruction we accept.",
        },
        {
          kind: "list",
          items: [
            "We do not use your callers' personal data for our own purposes.",
            "We do not use it to train, fine-tune or evaluate any model. That is our " +
              "own undertaking and it is unqualified.",
            "What a VENDOR may do with what we send it is a different promise, and we " +
              "will not make one we cannot keep. Until 27 August 2026 this clause said " +
              "our vendor arrangements were selected so that submitted content is not " +
              "used to improve a vendor's products. For the vendor that hears every " +
              "caller live, speaks the cheaper voice quality and reads the transcript " +
              "first after every call, that is not what the vendor's terms say. The terms of service governing its APIs (version 2.0, effective " +
              "29 July 2026) permit it, at their paragraph 17.5, to use inputs, outputs and " +
              "usage " +
              "data to train its machine-learning models, in accordance with its privacy " +
              "policy and applicable law and, where required, subject to a consent that " +
              "may be declined or withdrawn — and it states that declining may restrict " +
              "access to certain of its offerings. That clause applies to every plan it " +
              "sells, and their paragraph 6.2 gives a signed order form " +
              "precedence over it, which is the only route to a stronger commitment. We " +
              "have not signed one, and we would rather tell you that than repeat a " +
              "sentence we cannot stand behind. Section 3.4 of the sub-processor page " +
              "carries the detail; if a no-training commitment from it is a condition " +
              "of your signing, tell us before you sign.",
            // The SECOND vendor with a published training permission, added 7 September
            // 2026 with the second voice quality. Sourced from
            // `docs/evidence/cartesia-tts-verification-2026-09-06.md` §A5 — evidence
            // class VENDOR-PUBLISHED, RELAYED, because that vendor's pages are
            // egress-blocked from our build environment and nobody here has opened them.
            // So every clause is what its documents SAY; the two flat statements
            // (what it receives, and that it has since 11 October 2026) come from this
            // repository's own code and production usage. No company is named: a voice quality is a product choice, and the
            // sub-processor register is where a name belongs.
            "The same is true on the voice-synthesis leg, which is not that vendor's. " +
              "An agent speaks in one of two voice qualities: the cheaper is spoken by the " +
              "same Indian company that hears the caller and reads the transcript, under " +
              "the terms described above, and the dearer by a separate company on our own " +
              "account, to which our call program sends the agent's words. That company has a published privacy policy that " +
              "says it may use the information it receives to generate output and to " +
              "train and enhance the models behind its services, with an opt-out form " +
              "whose effect is forward-only — it does not reach anything used before the " +
              "day it is submitted. Its no-retention option is sold only on its " +
              "enterprise plan; on the plans we could buy, retention is governed by its " +
              "published data-processing agreement instead, and we have not established " +
              "what those periods are. What reaches it is the words your agent speaks, " +
              "as text — which can include personal data a caller has given, such as a " +
              "name or the details of an order, where the agent says it back — and never " +
              "the caller's audio, the transcript, the recording or anything from your " +
              "dashboard. Since 11 October 2026 it receives those words for every agent " +
              "you put on the dearer quality. An agent on the cheaper quality is spoken " +
              "by the company whose terms permit training, so no voice quality is spoken " +
              "by a company whose terms rule training out. Section 3.6 of the sub-processor page describes the dearer " +
              "quality's company and carries the rest.",
            "A backup voice platform runs calls only while we have switched them to it. " +
              "It publishes no position on training that we have found, and no " +
              "data-processing agreement with it is in place, so we promise nothing on " +
              "its behalf. The hosted voice platform calls ran on until December 2026 " +
              "told us in writing that recordings and transcripts are never used for " +
              "training on its two higher paid plans, and on its pay-as-you-go plan may " +
              "be unless switched off on request; we hold no signed data-processing " +
              "agreement with it, so that is its statement and not a term we hold.",
            "We do not pool it across clients, sell it, or share it for anyone's marketing.",
            "The in-app assistant we provide inside your dashboard reads your account to " +
              "answer your own people's questions about it, and it can PROPOSE a small " +
              "set of changes — a lead's status, adding a number to your suppression " +
              "list, pausing a campaign, adding an entry to your knowledge. It never " +
              "makes one: a proposal is shown to the person who asked, and it is their " +
              "confirmation, subject to the same permission checks and the same " +
              "compliance gates as the equivalent button, that carries it out. Anything " +
              "it does on your account is therefore your instruction and not ours.",
            "The assistant is off for your account until your account owner turns it " +
              "on by ticking a box in its panel, once, for the whole account; we record " +
              "who ticked it, when, and the version of the statement they were shown, " +
              "and ask again if that statement changes materially. That tick is your " +
              "documented instruction to send, unmasked, to the language-model providers " +
              "that answer the assistant: what your people type, the files they attach, " +
              "and what it reads in your account to answer them — your callers', leads' " +
              "and contacts' phone numbers and contact details, and full call transcripts " +
              "with their summaries. Every read of a full transcript writes an audit " +
              "entry. The provider that answers first does so on a paid service whose " +
              "published terms say it does not use prompts, files or responses to " +
              "improve its products. The standby that answers only when no other " +
              "provider can — the post-call extraction company, whose terms permit " +
              "training (above) — is sent only the conversation's text with phone " +
              "numbers, email addresses and identity numbers replaced by markers, and " +
              "never a file or anything the assistant read in your account.",
            "Files your users attach to the in-app assistant are your instruction too. We " +
              "store each one privately, for the user who attached it, and send it as it is " +
              "to the assistant's language-model provider to answer the question it was " +
              "attached to, and for nothing else. An attached file is not redacted, and " +
              "we do not review it or scan it for malware. As Data Fiduciary you are responsible for what is " +
              "attached and for having a lawful basis, and any notice and consent the law " +
              "requires, for the personal data in it; please ask your users not to attach " +
              "personal data a question does not need. Our own obligations are unchanged: " +
              "we keep the files secure (clause 4) and delete them when the conversation " +
              "ends, on account closure, and within 30 days at most (clause 8).",
            "If we believe an instruction of yours breaks the law, we will tell you and " +
              "may decline to act on it. Several such refusals are automatic — the " +
              "compliance gates described in the Acceptable Use Policy — and they are not " +
              "waivable, including for testing.",
          ],
        },
      ],
    },
    {
      id: "confidentiality",
      heading: "3. Confidentiality and personnel",
      blocks: [
        {
          kind: "list",
          items: [
            "Everyone we allow near your data is bound by confidentiality obligations that " +
              "survive their engagement.",
            "The controls in this clause bind every operator account without " +
              "exception, including ours, and that is a property of how they are built " +
              "rather than a promise about conduct: the second-factor requirement " +
              "attaches to the operator sign-in realm and not to the person signing in, " +
              "so there is no account it does not apply to, and the audit entries below " +
              "are written by the same code whoever triggers them.",
            "Every WHYB Voice administrator and staff member who works on the service can " +
              "see all of your data — calls, recordings, transcripts, leads, contacts and " +
              "your people's conversations with the in-app assistant — including through " +
              "our own staff's assistant in our administration console, which reads it " +
              "unmasked. That access is not limited to particular people or particular " +
              "clients. It is bound by the confidentiality above, it is recorded, and we " +
              "use it only to run, support, secure and fix the service. The map from " +
              "every endpoint to the permission it requires is asserted when the service " +
              "starts rather than reviewed by eye.",
            "Viewing your own screens as you see them is read-only, in order to support " +
              "you. It requires multi-factor authentication enforced by the server, plus " +
              "a short-lived signed grant naming that one person and your account, and " +
              "it cannot make changes. Two audit entries are written: one when the " +
              "authority is issued, one when data is actually read.",
            "Reading an unredacted transcript, or the exact body delivered to your own " +
              "system, is a higher permission and always writes an audit entry.",
            "Setting your account up and administering it is a different thing from that " +
              "access, and it does change your configuration: we build your agents with " +
              "you, and an operator can set your plan, your limits and which of the AI " +
              "models your agents run. That is done on your instruction or with your " +
              "agreement, never through the support access above, and each of those " +
              "changes writes an audit entry naming the operator, your account and what " +
              "changed. It is stated here because the bullet above, read on its own, " +
              "would tell you we can change nothing on your account.",
          ],
        },
      ],
    },
    {
      id: "security",
      heading: "4. Security",
      blocks: [
        {
          kind: "para",
          text:
            "We implement and maintain the technical and organisational measures set out " +
            "in Annex B, which are designed to meet the standard rule 6 of the DPDP Rules " +
            "2025 describes: securing personal data by encryption, obfuscation or masking; " +
            "controlling access to the systems that hold it; keeping logs and monitoring so " +
            "that unauthorised access can be detected, investigated and prevented from " +
            "recurring; and being able to continue processing if confidentiality, integrity " +
            "or availability is compromised.",
        },
        {
          kind: "para",
          text:
            "We may change a measure, provided the overall level of protection is not " +
            "reduced.",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "No certification is claimed",
          text:
            "WHYB Voice holds no ISO 27001 certificate, no SOC 2 report and no equivalent " +
            "third-party attestation, and has not been independently penetration-tested. " +
            "The backup and restore mechanism exists and its restore drill has not yet " +
            "been passed. This clause is the commitment; Annex B is what stands behind it; " +
            "neither is a certificate and we will not describe them as one.",
        },
      ],
    },
    {
      id: "subprocessors",
      heading: "5. Sub-processors",
      blocks: [
        {
          kind: "para",
          text:
            "You authorise us to engage the sub-processors in the categories listed on " +
            "the sub-processor page, which is incorporated into this Addendum, and named " +
            "in the list of current sub-processors that page makes available to you on " +
            "request. Each one is engaged under a " +
            "written contract imposing data protection obligations equivalent to these, " +
            "and we remain responsible to you for their performance.",
        },
        {
          // Clause 5's first paragraph is a warranty about EVERY row of the register, and
          // a row was added on 7 September 2026 for which we cannot make it: §A5 of the
          // relayed reading records that whether that vendor's data-processing agreement
          // can be entered on a self-serve plan is UNKNOWN. The choice was between
          // narrowing the warranty here and letting a client read a contract we have not
          // established exists — so it is narrowed, in the clause itself rather than in a
          // note, and it names the condition that closes it.
          kind: "para",
          text:
            "Exceptions to the paragraph above, stated rather than left for you to " +
            "discover. No data-processing agreement is in place yet with the phone " +
            "carrier, with the cloud service our call program can run on, or with the " +
            "backup voice platform, which runs calls only while we have switched them to " +
            "it; we do not represent to you that one is in place with any of them. The " +
            "speech company that hears every caller, speaks the cheaper voice quality and " +
            "reads every transcript acts on its published terms, under which it may " +
            "train on what it receives (clause 2), and no order form displacing them is " +
            "signed. The hosted voice platform calls ran on until December 2026 told us " +
            "in writing that it would sign a data-processing agreement under Indian " +
            "data-protection law; until it is signed we do not represent to you that one " +
            "is in place with it, and what it has told us about training and retention " +
            "is its statement rather than a term we hold (section 3.7 of the " +
            "sub-processor page). The last is the dearer voice quality's " +
            "voice-synthesis vendor, added to the register on 7 September 2026, which since " +
            "11 October 2026, receives the words of every agent you put on the dearer " +
            "voice quality. Its " +
            "data-processing agreement is published, and whether it can be " +
            "entered on a plan we could actually buy — without an enterprise contract — " +
            "is a question we have not settled, so we do not represent to you that one " +
            "is in place. It will not be in place because this clause implies it: it " +
            "will be in place when somebody has established that it can be and it has " +
            "been entered. " +
            "Section 3.6 of the sub-processor page states this gap and the others " +
            "beside it.",
        },
        {
          kind: "para",
          text:
            "We will give you at least 30 days' notice by email before a new sub-processor " +
            "begins processing your data, or before an existing one moves to a materially " +
            "different location. You may object on reasonable data protection grounds " +
            "within that period. If we cannot offer a workaround you may terminate the " +
            "affected part of the service without penalty for the remainder of the term, " +
            "and we will refund prepaid unused fees for it. A like-for-like replacement " +
            "made in an emergency may happen without notice, and we will tell you within " +
            "72 hours.",
        },
      ],
    },
    {
      id: "rights",
      heading: "6. Helping you answer your callers",
      blocks: [
        {
          kind: "para",
          text:
            "The rights of a data principal are exercised against you, not against us. We " +
            "will help you answer them, and the help is built into the product rather than " +
            "being a support ticket:",
        },
        {
          kind: "list",
          items: [
            "A subject access export, keyed to a phone number, containing the call " +
              "records, the redacted transcripts, the lead record and the consent entries " +
              "held about that person. Recordings are reported as present or absent rather " +
              "than as a link, and phone-shaped values belonging to other people are masked " +
              "so that honouring one person's right does not disclose another's data.",
            "An erasure request that locates the person across calls, transcript turns, " +
              "extractions, leads, campaign contact lists, the bodies delivered to your own " +
              "systems and the archived raw call documents, carries out the erasure, and " +
              "produces a certificate recording what was done, where and when. The " +
              "evidence on it is at two levels of detail and the certificate says which " +
              "is which: a per-record hash for every CALL RECORD and every LEAD RECORD " +
              "it cleared, so a later audit can check exactly which rows were reached " +
              "without the certificate itself carrying anyone's number; and a COUNT for " +
              "everything else it touched — transcript turns, extracted fields, " +
              "recordings, uploaded campaign contact rows, the payload bodies delivered " +
              "to your own systems, the archived raw call documents, and knowledge-base " +
              "matches. The certificate is yours to hand to the person who asked.",
            "Correction: you can edit a lead record directly.",
          ],
        },
        {
          kind: "para",
          text:
            "If a data principal contacts us directly we will not act on their instruction " +
            "— we have no authority to — but we will pass it to you promptly and tell them " +
            "we have done so.",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "What an erasure does not reach, stated here and on every certificate",
          text:
            "Append-only consent, billing and audit ledgers are retained, and the consent " +
            "ledger carries the number, because it is the evidence the calls were lawful. " +
            "Call rows survive with their personal fields cleared so billed minutes stay " +
            "countable. A recording younger than the 90-day retention floor is not " +
            "destroyed early: the link to it is cleared at once, a destruction date is " +
            "fixed when the request runs, and the audio is destroyed on that date without a " +
            "second request. Copies of the calls held by a voice platform the calls ran " +
            "on — the backup platform for calls it ran, and the platform calls ran on " +
            "until December 2026 — are asked deleted in writing, and the erasure task " +
            "records a platform's copy as deleted only once it confirms the deletion in " +
            "writing. A person's erasure is not passed to the speech company or the " +
            "language-model provider our own program uses, which keep what they receive " +
            "on their own terms (section 3.4 of the sub-processor page). " +
            "Knowledge content you uploaded is SEARCHED for the " +
            "subject's number and the number of matching documents is reported on the " +
            "certificate, but none of it is edited or deleted — this callout said it was " +
            "not searched at all, which was wrong and is corrected rather than dropped; " +
            "clause 8 states the same limit and why it is deliberate. " +
            "Backups age out on their own 35-day cycle.",
        },
      ],
    },
    {
      id: "breach",
      heading: "7. Personal data breach",
      blocks: [
        {
          kind: "list",
          items: [
            "We will notify you without undue delay, and in any event within 48 hours of " +
              "becoming aware of a personal data breach affecting your data. The window is " +
              "shorter than your own 72-hour reporting obligation to the Data Protection " +
              "Board on purpose: you need time to act on what we tell you.",
            "The notification will describe what happened, when, which categories of data " +
              "and roughly how many data principals are affected, the likely consequences, " +
              "what we have done and what we propose to do, and a contact for further " +
              "questions. Where we do not yet know something we will say so and follow up " +
              "rather than delay the first notification.",
            "We will help you meet your own obligations to the Board and to affected data " +
              "principals, including with the forensic record: the audit chain, the " +
              "delivery log and the access records.",
            "We will not make a public statement identifying you without your agreement, " +
              "unless the law requires it.",
          ],
        },
      ],
    },
    {
      id: "retention",
      heading: "8. Retention, return and deletion",
      blocks: [
        {
          kind: "para",
          text:
            "We retain your callers' personal data for the periods configured on your " +
            "account, and a nightly job enforces them. The defaults and what happens at the " +
            "end of each period are set out in the Privacy Policy, section 9. Call recordings " +
            "are kept for 90 days; the database refuses a shorter period.",
        },
        {
          kind: "para",
          text:
            "On termination, and for {{DATA_RETURN_WINDOW_DAYS}} days afterwards, you may " +
            "export your data through the product. After that we erase it on your written " +
            "instruction, and on our own initiative if you give none. The end-of-engagement " +
            "erasure has its own certificate, which enumerates what it does not erase " +
            "rather than leaving it to inference.",
        },
        {
          kind: "para",
          text:
            "The in-app assistant keeps its own record of what your people asked it and " +
            "what it answered, held per person and kept as typed, so it can contain your " +
            "callers' personal data. That record is deleted when the person's last " +
            "signed-in session ends or expires, when they start again, when your " +
            "transcript retention period runs out, when your account is closed, and, for " +
            "any stored question or answer containing a caller's phone number, when that " +
            "caller's erasure request runs. The short notes about your business it " +
            "distils from those conversations, and the instructions of routines your " +
            "people save, have identifiers stripped before they are written, are held " +
            "per person, are deleted after 180 days on the same nightly job as " +
            "everything else, and are all deleted when your account is closed. Section 9 " +
            "of the Privacy Policy carries the periods alongside the others, and section " +
            "12.4 states the one thing an erasure request does not do with the notes.",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "The two stores that used to have no clock, and the one limit that remains",
          text:
            "This callout used to say that the archived raw call document and your " +
            "uploaded knowledge content reached no retention period. Both are now " +
            "categories on the same nightly job as everything else — the archived " +
            "document for 90 days by default, superseded knowledge versions for 365 — " +
            "and the correction is made here rather than left to run in our favour. The " +
            "limit that remains, and it is deliberate: an erasure request SEARCHES your " +
            "knowledge content for the subject's number and reports the count on the " +
            "certificate, but never edits or deletes it. That material is yours, and a " +
            "processor rewriting a controller's own documents on its own initiative " +
            "would be the larger wrong; acting on the count is your call.",
        },
      ],
    },
    {
      id: "transfers",
      heading: "9. Where processing happens",
      blocks: [
        {
          kind: "para",
          text:
            "Stated as at 22 August 2026, and dated because two of the three instruments " +
            "below change on a known date. Section 16 of the DPDP Act permits transfer of " +
            "personal data outside India except to a country the Central Government " +
            "notifies as restricted, and no such notification has been made. It is a " +
            "permission by absence rather than by grant, and it is not yet in force. " +
            "The date is DERIVED and we would rather show the derivation than state a " +
            "day as though the Act contained one: rule 1 of the DPDP Rules 2025 " +
            "commences the substantive provisions — sections 3 to 17 of the Act, which " +
            "include section 16 — eighteen months after those Rules were published in " +
            "the Official Gazette. Published on 13 November 2025, that is 13 May 2027; " +
            "published on 14 November, it is a day later. We have not read the gazette " +
            "copy ourselves and our sources differ by that one day, so read it as the " +
            "middle of May 2027, and note that nothing in this clause turns on which. " +
            "So section 16 neither permits nor " +
            "restricts these transfers today — it forecloses a restriction that has not " +
            "been made, and we would rather write that than let a shorter sentence read " +
            "as a statutory authorisation we do not yet have.",
        },
        {
          kind: "para",
          text:
            "What governs today is the Information Technology Act 2000 and the 2011 " +
            "sensitive-personal-data rules made under it, which do carry a transfer test: " +
            "personal data may be transferred outside India only to a recipient that " +
            "maintains the same level of protection those rules require, and only where " +
            "the transfer is necessary for the performance of a contract or the person " +
            "has consented to it. Every transfer described below is necessary to perform " +
            "this contract — the service is the calls, and the calls run on these " +
            "suppliers. Whether each recipient's protection is equivalent is a judgement " +
            "we make on that supplier's own published terms, and clause 10 entitles you " +
            "to see the basis of it. No sub-processor agreement has been signed yet; " +
            "the sub-processor page says so on its face rather than in a footnote.",
        },
        {
          kind: "para",
          text:
            "Two provisions of the DPDP Rules 2025 sit behind that and neither reaches us " +
            "today. Rule 15 affirms that transfer is permitted and creates a power to " +
            "impose conditions on making personal data available to a foreign State or an " +
            "entity a foreign State controls; no such condition has been imposed on us, " +
            "and we will observe any that is. Rule 13(4) is the one a localisation " +
            "question should actually be asked about: it lets the Government require a " +
            "Significant Data Fiduciary to keep specified categories of personal data — " +
            "and the traffic data describing their flow — inside India. It is dormant for " +
            "us on three counts at once: we have not been notified as a Significant Data " +
            "Fiduciary, no class covering a voice-AI processor has been notified, and no " +
            "category has been specified. If any of those three changes, it is a change " +
            "to where this service can run, and clause 5 is how you will hear about it.",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "One question about call recordings that has no settled answer, and that expires in May 2027",
          text:
            "The 2011 rules define biometric information to include voice patterns, and " +
            "they treat sensitive personal data more strictly than ordinary personal " +
            "data, on transfer among other things. Whether the recording of an ordinary " +
            "business telephone call is biometric information for that purpose has never " +
            "been decided by an Indian court or by a regulator, and the definition reads " +
            "as though it was written for authentication rather than for a call " +
            "recording. We are not willing to put our own answer to an undecided question " +
            "into a contract. So we do the thing that is right under either answer: call " +
            "audio is treated as though it may be sensitive personal data, every place it " +
            "goes is listed by category on the sub-processor page, and the question is on the " +
            "list for " +
            "the advocate whose review this document is waiting on. Read it as a question " +
            "about the LIVE call and not only about the stored file: the audio goes " +
            "while the call is happening to a speech provider that turns it into text " +
            "and may process it outside India under its own published policy, and the " +
            "words reach a model whose provider lets us choose no region, turn by turn " +
            "as they are spoken. If the answer is yes, the stricter transfer test applies to " +
            "the conversation itself, which is why the question is worth more to you than " +
            "its age suggests. It stops mattering when the DPDP Act replaces the " +
            "sensitive-data tier with a single category — the same middle-of-May-2027 " +
            "commencement derived in the first paragraph of this clause — and it is live " +
            "until then, which is the whole window in which your first calls happen. That " +
            "is why it is in the contract and not in a note, and why the privacy notice " +
            "(section 8) and the acceptable use policy (section 2.6) both send you back " +
            "to this callout rather than each writing their own version of it.",
        },
        {
          kind: "para",
          text:
            "The sub-processor page states, for each category of sub-processor, where it " +
            "processes. The " +
            "material facts, stated here so they are in the contract and not only in a " +
            "notice: our own program runs the call, on our own application server or in " +
            "a cloud service's Mumbai region, on numbers a phone carrier rents to us; the " +
            "speech company that hears the caller may process outside India and the " +
            "provider whose model answers lets us choose no region, so the sound and the " +
            "words of a call should not be assumed to stay in India while it lasts, and " +
            "the recording goes from our program to our own storage; a backup voice " +
            "platform, while it runs calls, processes them in the United States; the " +
            "speech company that hears the caller and makes the first pass that " +
            "reads the transcript after the call is an Indian provider — a " +
            "statement about the COMPANY " +
            "and not about the country, which this clause used to let you read as the " +
            "same thing. That provider's published privacy policy permits it to transfer " +
            "personal data to and process it in countries outside India, including on " +
            "United States cloud infrastructure and with European Union model and " +
            "security vendors, under standard contractual clauses, adequacy decisions " +
            "and data-processing agreements, so the transcript may be processed outside " +
            "India on that leg as well; the cheaper voice quality is spoken by that " +
            "provider, and the dearer by a separate company to which our program sends " +
            "the agent's words, and where that company processes is a " +
            "thing we have not established — its published documents as read to us name " +
            "no region and make no residency commitment, and rather than name a " +
            "plausible country the register's location cell for it says so; it has " +
            "received the words of agents on the dearer voice quality since " +
            "11 October 2026; " +
            "the in-app assistant's language model runs on one " +
            "of several providers, " +
            "each described on the sub-processor page with where it processes — the one we " +
            "run by default is a hyperscale provider's service configured for a United " +
            "States region, which our build constrains but cannot prove — see the " +
            "paragraphs below, which are part of this clause; for object storage we ask " +
            "the provider to place the bucket in " +
            "its Asia-Pacific region, which is a placement preference and not a " +
            "residency commitment, and that provider offers no India-only jurisdiction, " +
            "so that data is stored outside India; the application host is at " +
            "{{PRIMARY_HOSTING_LOCATION}}, where it has run since 7 October 2026; and " +
            "transactional email and error monitoring " +
            "are operated from outside " +
            "India. Sign-in is ours and runs on the application host.",
        },
        {
          kind: "para",
          text:
            "The model that answers a caller runs on our own account with a provider " +
            "named by category on the sub-processor page; what follows is about the " +
            "models a client can choose, which serve the in-app assistant. This clause used to tell you " +
            "the choice was not a choice of " +
            "where: while every model ran with one vendor, from one account resource, " +
            "in the region named above, picking one moved which model answered and " +
            "nothing about who processed your callers' data or in which country. That " +
            "is no longer true, and we will not keep the sentence alive with " +
            "qualifiers. The models we now offer run with more than one provider and in " +
            "more than one place — each described, with where it processes, on the " +
            "sub-processor page — so a choice of model is also a choice of which " +
            "provider handles the language leg and where it runs. The single-vendor, " +
            "single-region promise this clause used to make about that leg is " +
            "WITHDRAWN, not narrowed. The first " +
            "pass that reads your transcript is unaffected BY THE MODEL CHOICE: it " +
            "stays with the same Indian provider, whose own locations and terms are set " +
            "out above and on the sub-processor page — and an Indian provider is not the " +
            "same as processing in India, which this clause used to let you read as one " +
            "claim. Voice synthesis is unaffected by the model choice too; it follows " +
            "the VOICE QUALITY you set on an agent, and choosing between the two " +
            "qualities is a choice about which company hears what your agent says. " +
            "What the figure beside each model is, and whether choosing a " +
            "model changes what you pay, is set out in clause 6.1 of the Terms of " +
            "Service.",
        },
        {
          kind: "callout",
          tone: "warning",
          title: "What we warrant about the language model, and what we do not",
          text:
            "As at 22 August 2026 our declared residency posture offers the language " +
            "leg from more than one provider, in more than one place; until 19 August " +
            "2026 it was a single Indian region, and this clause said the language leg " +
            "ran in India. Both promises — that the leg runs with one vendor in one " +
            "region, and that the region is India — are WITHDRAWN, not narrowed: we are " +
            "not going to keep either alive with qualifiers, and you should read the " +
            "warranty here as a promise about our code rather than about a country or a " +
            "single vendor. The change is recorded in our decision log and is the " +
            "sub-processor location change clause 5 governs. " +
            "What we DO warrant: our software cannot send a language-model request to a " +
            "provider or a place our source code does not declare, without a change to " +
            "our source code that declares a different residency posture in a named " +
            "constant — a change our build rejects until every other file agrees with " +
            "that declaration, and which we record in our decision log. Under that " +
            "posture the set of providers we may reach is fixed in code, written down " +
            "once, and no configuration setting may carry a region, an endpoint or a " +
            "posture; that set is not a value any setting, console control or " +
            "environment variable holds, and only a reviewed commit can change it. " +
            "What we DO NOT warrant, and this clause used to imply: that those " +
            "providers are one, that those places are one, or that any of them is " +
            "India. Which provider handles a given call is your model choice; where " +
            "each provider processes is on the sub-processor page. The paragraph below " +
            "is the part this warranty does not reach.",
        },
        {
          kind: "para",
          text:
            "We do NOT " +
            "warrant any of this as machine-proved at the provider, and we will not let " +
            "a shorter sentence imply that we do. Take the leg served from the " +
            "hyperscale provider's United States region: that provider's endpoint " +
            "address contains no region — the region belongs to the account resource " +
            "that address points at. WHICH resource we point at is an operational " +
            "setting our own operators can change, as is which model deployment inside " +
            "it answers, so the warranty above is a warranty about our source code and " +
            "not the whole story: a resource created in another region would move that " +
            "leg's processing without any of it becoming false. That is why the two " +
            "facts that leg's region actually depends on are held by a person and not " +
            "by the build — that the resource we are configured to use is in the United " +
            "States region stated on the sub-processor page, and that its model " +
            "deployment is the regional kind rather than the provider's worldwide " +
            "default. Both are confirmed by a named person against the provider's " +
            "console, dated and retained as evidence, and available to you under clause " +
            "10. The other providers you can choose place their processing differently " +
            "again — one of them names no region we could pin at all — and the " +
            "sub-processor page states, for each, where it runs and what we can and " +
            "cannot prove about it. Moving any leg to a resource or a provider in " +
            "another place is a change of processing location, notified to you under " +
            "clause 5 before it takes effect; it is not something we treat as a " +
            "settings adjustment because the setting is where it happens to live.",
        },
        {
          kind: "para",
          text:
            "If your own sector regulator requires data localisation beyond this, tell us " +
            "before you sign. It is worth saying where such a duty comes from, because it " +
            "is not the law described above: a bank, an NBFC or an insurer is required to " +
            "pass localisation and audit terms down its outsourcing chain, so the duty " +
            "reaches us through YOUR contract rather than through data-protection law, " +
            "and it binds us whatever the DPDP position is. We will tell you honestly " +
            "whether we can meet it — and on the evidence on the sub-processor page, a " +
            "requirement that the call itself stay in India is one we cannot meet today, " +
            "and since 22 August 2026 neither is a requirement that the language model " +
            "stay in India — and since 27 August 2026 we no longer say the speech leg " +
            "meets one either: that provider is an Indian company, its own published " +
            "policy permits it to process outside India, and a localisation duty is " +
            "about where the processing happens rather than about the flag on the " +
            "vendor — and since 7 September 2026 the second voice quality is " +
            "synthesised by a company whose processing location we have not " +
            "established at all, so an agent set to it is one we could not answer a " +
            "localisation question about even in principle. The application database " +
            "is hosted at {{PRIMARY_HOSTING_LOCATION}} on the decision recorded above, " +
            "and has run there since 7 October 2026. If your duty can be met by those alone, " +
            "say so and we will put it in writing.",
        },
      ],
    },
    {
      id: "audit",
      heading: "10. Audit and information rights",
      blocks: [
        {
          kind: "list",
          items: [
            "We will make available the information you reasonably need to demonstrate " +
              "compliance with this Addendum — Annex B, the sub-processor list, our " +
              "retention configuration, and our answers to a reasonable security " +
              "questionnaire.",
            "You may audit our compliance once in any twelve-month period, on 30 days' " +
              "written notice, during business hours, without disrupting the service, and " +
              "subject to confidentiality. You may use an independent auditor who is not a " +
              "competitor of ours. You bear the cost unless the audit finds a material " +
              "breach of this Addendum, in which case we bear our own.",
            "Additional audits may be carried out where a regulator requires one, or " +
              "following a personal data breach affecting your data.",
            "An audit must not expose another client's data. Where a request would, we " +
              "will offer the equivalent evidence in a form that does not.",
          ],
        },
      ],
    },
    {
      id: "annex-a",
      heading: "Annex A — Details of the processing",
      blocks: [
        {
          kind: "table",
          caption: "Subject matter, duration, nature, purpose, data and data principals",
          columns: ["Item", "Detail"],
          rows: [
            [
              "Subject matter",
              "Providing the WHYB Voice AI telephone agent service to the Client.",
            ],
            [
              "Duration",
              "For the term of the Terms of Service, plus the retention periods configured " +
                "on the account and the exit window in clause 8.",
            ],
            [
              "Nature of the processing",
              "Answering and placing telephone calls; recording; speech recognition; " +
                "generating conversational responses; transcription; redaction; extraction " +
                "of Client-defined fields; storage; retrieval; display; export and " +
                "delivery to Client-configured destinations; suppression-list management; " +
                "metering; erasure. It also includes the in-app assistant inside the " +
                "Client's dashboard, which reads the Client's own records — leads, " +
                "calls, campaigns, agents and knowledge content — to answer the " +
                "questions the Client's own users put to it, and which proposes changes " +
                "for one of those users to confirm. It runs only after the Client's " +
                "account owner has turned it on (clause 2). From then on, what a user " +
                "types, the files they attach (pictures, PDFs and the text found in them, " +
                "and the text of text, CSV, Word, Excel and PowerPoint files) and what the " +
                "assistant reads in the account — including phone numbers, contact details " +
                "and full call transcripts with their summaries — are sent unmasked to the " +
                "language-model providers that answer it, except its standby, which " +
                "receives only masked conversation text, as clause 2 describes.",
            ],
            [
              "Purpose",
              "The Client's own purpose in operating a telephone line — handling enquiries, " +
                "capturing leads, following up contacts — as configured by the Client.",
            ],
            [
              "Categories of personal data",
              "Phone numbers; call metadata; call audio recordings; raw and redacted " +
                "transcripts; call summaries; timestamped key moments; the fields the " +
                "Client's extraction schema defines (which may include name, location, " +
                "budget, stated requirement, preferred time, callback number and " +
                "anything else the Client chooses); lead records and their history; consent " +
                "and opt-out records; contact rows uploaded by the Client, including any " +
                "additional columns in the Client's file. Whatever a Client's user types into the " +
                "in-app assistant or puts in a file they attach to it, which the Client " +
                "decides, and the assistant's answers.",
            ],
            [
              "Special categories",
              "Not intentionally processed. Because a conversation is open-ended, a caller " +
                "may volunteer health, financial or other sensitive information, and it " +
                "will be present in the recording and the transcript. Agents are configured " +
                "not to ask for government identifiers, and the redaction pass masks " +
                "Aadhaar, PAN, card and one-time-password patterns from the default view.",
            ],
            [
              "Categories of data principals",
              "People who call the Client's number; people the Client asks us to call; " +
                "people whose details the Client uploads or forwards from a lead form. " +
                "Anyone whose details appear in a file a Client's user attaches to the " +
                "in-app assistant. " +
                "Staff of the Client named in onboarding answers as transfer or escalation " +
                "contacts.",
            ],
            [
              "Sub-processors",
              "As listed on the sub-processor page, which forms part of this Annex.",
            ],
          ],
        },
      ],
    },
    {
      id: "annex-b",
      heading: "Annex B — Technical and organisational measures",
      subsections: [
        {
          id: "annex-b-separation",
          heading: "B.1 Separation between clients",
          blocks: [
            {
              kind: "list",
              items: [
                "Every table holding Client data carries the tenant identifier and forced " +
                  "row-level security in PostgreSQL. The application connects with a " +
                  "database role that cannot bypass those policies.",
                "The tenant context is set from the verified session, never from a request " +
                  "parameter, and fails closed.",
                "A cross-tenant read returning zero rows is asserted by test for every " +
                  "such table, and a build check refuses a new table that ships without " +
                  "its policy.",
              ],
            },
          ],
        },
        {
          id: "annex-b-access",
          heading: "B.2 Access control",
          blocks: [
            {
              kind: "list",
              items: [
                "Two separate authentication realms — client and operator — with separate " +
                  "session modules, separate cookies and no shared session logic. " +
                  "Authentication is first-party: no identity vendor holds an account " +
                  "identity or a credential for this system.",
                "Multi-factor authentication is mandatory for operator accounts and is " +
                  "enforced in the token verifier on every request, including reads. A " +
                  "token that does not evidence a second factor is refused; so is one that " +
                  "says nothing about one.",
                "Role-based permissions. Client roles are owner and staff; staff cannot " +
                  "reach billing, organisation settings, unredacted transcripts on a screen, " +
                  "or exports containing unredacted data. The endpoint-to-permission map is asserted " +
                  "at start-up in four directions, including that every declared permission " +
                  "is actually held by some role.",
                "Two capabilities inside a Client account are stated separately because " +
                  "they moved. Staff may open the in-app assistant once the account owner " +
                  "has turned it on, which spends the account's AI allowance and is " +
                  "therefore treated as a change-making permission rather than a read; it " +
                  "reads full transcripts to answer whoever asks it, and each such read is " +
                  "audited. Staff may curate the knowledge the " +
                  "Client's agents answer from ONLY in an account whose owner has " +
                  "switched that on; it is off for every account until an owner turns " +
                  "it on, staff cannot turn it on for themselves, and an operator " +
                  "viewing the account cannot turn it on either.",
                "Every WHYB Voice administrator and staff member who works on the service " +
                  "can see all of a Client's data (clause 3). Viewing a Client's own screens " +
                  "is read-only, requires a short-lived signed grant bound to that person " +
                  "and that Client, is revoked instantly by sign-out or role change, and is " +
                  "audited twice.",
                "Invitations are single-use, expire in 72 hours, are stored hashed, and are " +
                  "burned on use.",
              ],
            },
          ],
        },
        {
          id: "annex-b-data",
          heading: "B.3 Protecting the data itself",
          blocks: [
            {
              kind: "list",
              items: [
                "Transcripts are stored with a redacted copy alongside the raw text, and " +
                  "the redacted copy is what every screen, export and notification uses. " +
                  "The redaction covers Aadhaar (Verhoeff-checked), PAN, card numbers " +
                  "(Luhn-checked) and one-time-password patterns, plus a model-assisted " +
                  "pass for numbers spoken digit by digit.",
                "Recordings are held in our own object storage, encrypted at rest, in " +
                  "buckets where public access is blocked at the account level, and " +
                  "reached only through a signed link that expires. A recording's link " +
                  "is sized to the recording it opens rather than given a flat window: " +
                  "twice the call's own duration, so that a listener who pauses, rewinds " +
                  "and scrubs is not cut off part-way through, with a floor of five " +
                  "minutes for a short call and a ceiling of two hours and five minutes " +
                  "— twice the longest call an agent may be configured to run, plus that " +
                  "floor. Every other file we sign a link for gets the flat five " +
                  "minutes: the signature is itself the credential, so the window is " +
                  "widened only for the one artefact whose own length justifies it, and " +
                  "never across the board.",
                "Credentials are encrypted at rest with a per-secret key wrapped by a " +
                  "master key that lives only in the process environment and never in the " +
                  "database. Key rotation is supported with an overlap period.",
                "Consent, usage, billing and audit records are insert-only, enforced by " +
                  "database triggers. Corrections are compensating entries; nothing is " +
                  "rewritten. Audit entries are chained with a keyed hash so a removal or " +
                  "edit is detectable.",
                "Phone numbers, transcript text and extracted fields are never written to " +
                  "application logs. The same redaction pair backs the log formatter, the " +
                  "error-reporting event hook and breadcrumbs, and every operator alert " +
                  "body; traces are redacted at the exporter rather than at each call site.",
              ],
            },
          ],
        },
        {
          id: "annex-b-transport",
          heading: "B.4 Transport and integrations",
          blocks: [
            {
              kind: "list",
              items: [
                "TLS everywhere, with HSTS.",
                "The phone carrier's callbacks are accepted only at addresses carrying a " +
                  "secret only it was given, and with its signature where it signs. Each " +
                  "call our program takes carries a signed ticket for that one call.",
                "Outgoing webhooks to your systems are signed with a per-endpoint secret, " +
                  "retried on transport failures and specific server errors only, and " +
                  "logged.",
                "Client-facing ingest endpoints have a per-endpoint secret, validate their " +
                  "payload against a schema, are rate limited, and treat payloads as " +
                  "untrusted data rather than as instructions.",
              ],
            },
          ],
        },
        {
          id: "annex-b-resilience",
          heading: "B.5 Resilience, monitoring and development",
          blocks: [
            {
              kind: "list",
              items: [
                "Background jobs are idempotent, keyed, retried a bounded number of times " +
                  "and then routed to a dead-letter queue rather than lost silently.",
                "Per-client rate and spend ceilings, plus a global switch that halts all " +
                  "outbound dialling at once.",
                "Continuous write-ahead-log archiving plus a nightly encrypted base backup, " +
                  "held with our object-storage provider and retained 35 days. The restore " +
                  "procedure is documented and includes " +
                  "replaying erasures that completed after the recovery point.",
                "Static analysis, type checking, dependency and secret scanning, and a test " +
                  "suite including cross-tenant isolation tests, run on every change. " +
                  "Authentication, billing and compliance modules require a second review.",
                "Staging and production are separated, with separate agents and separate " +
                  "numbers; promoting configuration to production is an explicit audited " +
                  "action.",
              ],
            },
            {
              kind: "callout",
              tone: "warning",
              title: "Stated honestly",
              text:
                "The backup mechanism exists and the restore drill has not yet been run " +
                "successfully. Until it has, treat backup and recovery as designed rather " +
                "than as proven. We will tell clients when the first drill passes.",
            },
          ],
        },
      ],
    },
    {
      id: "annex-c",
      heading: "Annex C — Sub-processors",
      blocks: [
        {
          kind: "para",
          text:
            "The authorised list is the sub-processor page, which is incorporated into " +
            "this Addendum and is maintained as a single register rather than restated " +
            "here. It lists sub-processors by category; the named list of current " +
            "sub-processors is available to you on request from the contact below, and a " +
            "new company in an existing category is a change under clause 5 exactly as a " +
            "new category is. Clause 5 governs changes to both.",
        },
      ],
    },
    {
      id: "dpa-contact",
      heading: "Contact",
      blocks: [
        {
          kind: "para",
          text:
            "Notices under this Addendum, including breach notifications you send us and " +
            "audit requests, go to {{DATA_PROTECTION_CONTACT_NAME}} at " +
            "{{DATA_PROTECTION_CONTACT_EMAIL}}, with security matters copied to " +
            "{{SECURITY_CONTACT_EMAIL}}.",
        },
      ],
    },
  ],
};
