/**
 * The VERSION of each published document — the browser's copy of a fact the server owns.
 *
 * ## Why this file exists rather than a `version` field on `LegalDocument`
 *
 * A version here is not decoration: `apps/api/legal/` records it in an append-only
 * ledger every time an owner accepts a document, and every outbound gate compares a
 * stored row against the current one to decide whether the account may dial. So the
 * SOURCE OF TRUTH is `apps/api/legal/catalogue.py` — it is read by Postgres-side code on
 * a machine that never runs Node — and this module is the mirror the browser needs.
 * `scripts/check_docs_drift.py` fails CI when the two disagree, which is the same
 * mechanism §4b uses for the TTS rate card and for the same reason: a mirror nothing
 * checks is a mirror that is wrong the first time one side moves.
 *
 * It is a separate module rather than three more fields on `LegalDocument` so the drift
 * check has one small file to parse instead of eight prose modules, and so that editing a
 * document's TEXT and editing its VERSION are visibly different acts in a diff.
 *
 * ## The version carries the review state
 *
 * While `PENDING_LEGAL_REVIEW` (in `placeholders.ts`) stood, every document's current
 * version was `<revision>+pre-review`. It was turned off on 2 September 2026 when the set
 * was published, so every version changed, every acceptance recorded against a
 * `+pre-review` version stopped being current, and the server asked every client to
 * accept again. Nothing special-cased the flip — it falls out of the version string — but
 * it did need the same edit on both sides of the mirror, and the drift check names the
 * side that was missed.
 *
 * ## Adding a revision
 *
 * An edit to a document's OPERATIVE TEXT is a new entry in that document's `revisions`,
 * here AND in `catalogue.py`. `material: true` when somebody who accepted the previous
 * revision must accept again; `material: false` for a correction that changes nothing
 * anybody agreed to. The API decides what each flag DOES; this file only has to say the
 * same thing the API says.
 *
 * ## And the new entry carries a `contentHash`, which is what makes the rule enforceable
 *
 * The drift check could only ever compare IDENTITY — slug, revision, `material`, date —
 * and said so in terms: a clause edited in `terms.ts` with no revision appended left every
 * stored acceptance pointing at words that had changed, and nothing in the tree saw it.
 * `contentHash` is that missing half. It is a hash of the document's operative text as at
 * that revision, written by the person who appends the revision, and
 * `apps/web/tests/legalContentHash.test.ts` fails in both directions: text that moved with
 * no new revision, and a new revision whose words are identical to the one before it (a
 * different mistake — it re-asks every client to accept a document that did not change).
 *
 * Print the value with `pnpm -C apps/web legal:hashes`. Nothing writes this field for you,
 * on purpose: a hash a program refreshes is a checksum of itself.
 */

import { lookup } from "@/lib/lookup";

import { PENDING_LEGAL_REVIEW } from "./placeholders";

/** The suffix a version carries while the documents are still pre-legal-review. */
export const PRE_REVIEW_SUFFIX = "+pre-review";

/** One authored revision. `material` describes the STEP INTO it, not the document. */
export interface LegalRevision {
  readonly revision: string;
  readonly material: boolean;
  /**
   * WHAT THIS REVISION SAYS, as a hash of the document's operative text — the guard that
   * an acceptance row naming this revision still points at the words that were accepted.
   *
   * `sha256:<64 lowercase hex>` over `resolvePlaceholders(textOf(doc))`: every string a
   * reader of `/legal/<slug>` is shown, in document order, with the `{{PLACEHOLDER}}`
   * tokens resolved to their values — and nothing else. Not the module's imports, not its
   * comments, not its TypeScript formatting, not an anchor id, and not this table.
   * `apps/web/tests/legalContentHash.test.ts` computes it, states the definition in full,
   * and is the only thing that reads it; `pnpm -C apps/web legal:hashes` prints it.
   *
   * It is written BY A PERSON, in the same edit that appends the revision. Nothing in the
   * tree patches this field: a hash a guard could refresh is a checksum of itself.
   *
   * ABSENT ON A REVISION AUTHORED BEFORE THE GUARD EXISTED (7 September 2026). The text of
   * revision 3 is not in this repository and cannot be recovered from it, so no honest
   * value exists for it and none is invented (hard rule 11). The CURRENT revision of every
   * document carries one — the guard fails if it does not — so the history heals at the
   * first bump after this landed.
   */
  readonly contentHash?: string;
}

/** What the mirror holds for one document. */
export interface LegalVersionEntry {
  /** Mirrors the document's own `shortTitle`, and the API's `LegalDocumentSpec.title`. */
  readonly title: string;
  /** Does an unaccepted copy of this document stop the account operating? */
  readonly blocking: boolean;
  /** Oldest first; the last entry is current. */
  readonly revisions: readonly LegalRevision[];
  /**
   * The date the document starts binding, ISO-8601, or null while it has none.
   *
   * 18 December 2026 everywhere: the day the set took the WHYB Voice name. The prose spelling of
   * the same day is the `{{EFFECTIVE_DATE}}` placeholder, which the page header renders
   * under "In force from"; this is the machine form, and `catalogue.py` carries the same
   * string or CI says so.
   */
  readonly effectiveDate: string | null;
}

export const LEGAL_VERSIONS: Readonly<Record<string, LegalVersionEntry>> = {
  privacy: {
    title: "Privacy Policy",
    blocking: true,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: true },
      { revision: "3", material: true },
      { revision: "4", material: false },
      { revision: "5", material: false },
      // D-547. The second voice quality brought a second speech vendor, and the notice
      // now says so in the three places a reader would look: what it receives and what
      // its own terms let it do with that (§6), that we cannot say where it processes
      // (§8), and that voice synthesis is no longer wholly on the Indian provider. A NEW
      // RECIPIENT of caller-derived text is a new disclosure under the notice's own
      // §7 promise, so material.
      {
        revision: "6",
        material: true,
        contentHash:
          "sha256:468d870b16d23499b66f47ca14609601e99b9512b31a483012986df88ac12af0",
      },
      // §9 now publishes two retention periods this notice had never disclosed and one it
      // enforced in silence. `campaign_contacts` (an uploaded name and number for someone
      // who may never have been dialled) and `scheduled_callbacks` (a number plus a
      // model-written note about what one caller asked for) previously aged out NEVER;
      // they now expire on the lead and transcript clocks. And `caller_memory` — what an
      // agent remembers about a CALLER between calls — was enforced at 180 days and
      // appeared in no published table at all, which is the one omitted category whose
      // subject is the caller rather than the client's own staff.
      //
      // MATERIAL, AND THE JUDGEMENT IS THE CONSERVATIVE ONE ON PURPOSE. Nothing here is a
      // new use of anyone's data and every period either shortens a retention or names one
      // that was already running, so a case could be made that it only makes the notice
      // more honest. But the question this flag asks is "must somebody who accepted
      // revision 6 accept again", and a reader of revision 6 could not have known we held
      // an uploaded contact list indefinitely or remembered their callers for six months.
      // Learning what is kept about you is exactly the kind of thing a person agrees to,
      // so this re-asks rather than assuming the answer would be the same.
      {
        revision: "7",
        material: true,
        contentHash:
          "sha256:9cf7f8394aa1e973e0f83ffcff3f796b4d321df30fc9fd56fca77a637f459e87",
      },
      // D-629. SARVAM NO LONGER SYNTHESISES THE AGENT'S VOICE. It still hears every call
      // and still reads the first pass over the transcript, so nothing this notice says
      // about what it receives or what its terms permit changed; what changed is that the
      // cheaper voice quality passed to a third company (Gnani) and BOTH qualities are now
      // spoken by companies we cannot place. Two sentences a reader of revision 7 relied on
      // are WITHDRAWN rather than reworded: that voice synthesis ran on the Indian provider
      // for agents on the first quality (§6, §8), and that a client who would rather an
      // unplaceable synthesiser did not touch their callers could keep every agent on the
      // other quality (§6, §8). There is no such quality now.
      //
      // MATERIAL. A reader of revision 7 was told where their agent's voice was made and
      // was given a way to keep it with a company whose position we had read; both are
      // gone, and the company that takes over is one whose own pages nobody here has been
      // able to open. That is a change in who receives caller-derived text and in what we
      // promise about it — the same class of change revision 6 was material for.
      {
        revision: "8",
        material: true,
        contentHash:
          "sha256:fd0560de83acd3a964437e33c4bf23ab6fe5ef6a7f8ee026a566edb87e47ceca",
      },
      // D-635. A client may now verify their own identity through DigiLocker with a
      // licensed intermediary, so §4's KYC entry says what that route collects: the
      // intermediary handles the Aadhaar, we receive the confirmation, their reference,
      // the name they confirmed and the date, and the difference between a sole
      // proprietorship and a company is stated because the outcomes differ.
      //
      // MATERIAL, and the question is not whether the promise got weaker — it did not.
      // We still hold no Aadhaar number and no identity document, the section 29
      // reasoning is unchanged and the twelve-digit refusal now covers three more
      // fields. What a reader of revision 8 could not have known is that an INTERMEDIARY
      // may come to stand between them and us on this path, and a new party in a data
      // flow is a new disclosure — the same class of change revisions 6 and 8 were
      // material for, and the conservative reading is the right one on a notice.
      {
        revision: "9",
        material: true,
        contentHash:
          "sha256:7a16c3496d10e82c2eba428605eac34a21db1f27e4f1d53afe6d914028c9689b",
      },
      // D-639 deleted Bolna, and the notice still described its voice platform: where the
      // call runs, the raw document it returned, its webhooks and its copies. Each now
      // describes the owned runtime — our program on Pipecat Cloud, the carrier Vobiz —
      // and states no residency it cannot support. NOT material, the founder's call
      // (2 Oct 2026): factual vendor wording only; no right or obligation moves.
      {
        revision: "10",
        material: false,
        contentHash:
          "sha256:ee8c4deb6e3f627c35de1c8484c6cd18c5cd72976f7bce5cace63c5074760999",
      },
      // D-668: Vobiz records the call, our copy is kept 90 days and Vobiz's is deleted a
      // day after ours is saved. NOT material, the founder's call (3 Oct 2026).
      {
        revision: "11",
        material: false,
        contentHash:
          "sha256:7817a076d32b7135ec7e80cab9d8e6245aad79ff74d109e987997718fc54b24c",
      },
      // D-679: vendor names removed; sub-processors described by category with a named
      // list on request, every disclosure kept without the name, and the hosted voice
      // platform's storage and language-model location added. How recipients are
      // disclosed changed, so material.
      {
        revision: "12",
        material: true,
        contentHash:
          "sha256:542b86b2eb71834f804a630b6fcf0491cd85acf33455ca3460faae8001f0117c",
      },
      // D-687 (8 Oct 2026): calls run on the hosted voice platform, so §6 and §8 describe
      // it as the live path, with its own India and no-training statements reported as its
      // statements (VENDOR-STATED email, 7 Oct 2026) — including that it may train on its
      // pay-as-you-go plan unless switched off; the speech provider reads transcripts after
      // the call and hears calls only on our own program; the cheaper voice is the
      // platform's own and the dearer one a separate company; the platform's recording
      // retention. MATERIAL: a reader of revision 12 was told the call ran on our own
      // program, and a recipient's training position is the class revisions 6 and 8 were
      // material for. The founder may decide otherwise; this is the conservative reading.
      {
        revision: "13",
        material: true,
        contentHash:
          "sha256:ba11f924af7771e39ad73dacdd28ed3ee2c160bf7cdc089c2918036fdd792afc",
      },
      // D-692: section 4's KYC entry now says what verification keeps: the business document
      // (encrypted, kept while the account is open), the owner ID file until review or 30
      // days, the masked number, the name check and the provider reference; the outbound
      // pledge record replaces the DLT registration row. MATERIAL: a stored document class
      // that revision 13 said we never hold.
      {
        revision: "14",
        material: true,
        contentHash:
          "sha256:9f71baee2e9036d8741ba9aeef83be392796f5c0fefa9c4177bdf494dc30bbfb",
      },
      // Section 4's DigiLocker route said we read back only the name, the match and the
      // masked number, and that the name was matched against the business. We receive the
      // whole record (date of birth, gender, address, contact details, photo link, the full
      // PAN), read it in memory and keep the name on it, the match against the OWNER the
      // client named and the masked number; the kept list gains that name. MATERIAL: a
      // reader learns we receive more than revision 14 said.
      {
        revision: "15",
        material: true,
        contentHash:
          "sha256:4da94cb8561dce14548bcba0abd6fe352ad78b6a69ac98d786fc6c7853f5eea2",
      },
      // D-696: section 4's upload route takes the owner's PAN card only, no longer an Aadhaar
      // copy (Aadhaar regulation 16C(1)), and says the reviewer matches the PAN, name and date
      // of birth at the Income Tax "Verify Your PAN" service; the kept list gains that the
      // PAN check matched, who checked and when, and says the date of birth is never stored.
      // NOT MATERIAL: we collect less than revision 15 described and keep only a yes with
      // its reviewer, so nobody who accepted revision 15 needs to accept again.
      {
        revision: "16",
        material: false,
        contentHash:
          "sha256:a4648bc3e93619b2a4e9954e569759318378ca59607f09c7ae9af69749e7f11c",
      },
      // D-694 G-1 and D-698: the in-app assistant now runs first on the provider whose
      // developer service names no region (only while its no-training plan is recorded),
      // with the East US 2 provider as its fallback; and it now MAKES the changes a person
      // asks for — reversible ones at once with an Undo, anything that calls, spends,
      // publishes, deletes or touches do-not-call only on a confirm. MATERIAL: a new place
      // where what a client types is processed, and "nothing it suggests takes effect on
      // its own" stopped being true.
      {
        revision: "17",
        material: true,
        contentHash:
          "sha256:680e898191e19c0ed9edbc3b873b3649a121d220cce9295a9d315e670b87bdee",
      },
      // D-700: section 7 says a client can have its agent act in the client's own accounts
      // during a call, that those companies are the client's processors acting on its
      // instruction, what reaches them, and that WhatsApp needs messaging consent. NOT
      // MATERIAL: nothing we do on our own account changed.
      {
        revision: "18",
        material: false,
        contentHash:
          "sha256:dded3c6a96adf51add128fb3b68362d90258c2c61888a80f44021dd6c401230e",
      },
      // D-703: a person may sign in with Google; what Google tells us and that Google
      // learns of the sign-in. NOT MATERIAL: an option, nothing changes for anyone else.
      {
        revision: "19",
        material: false,
        contentHash:
          "sha256:6c498fc129e6f34f178edb16f1285617012f4af99094a1e09f47b5bb7b27896b",
      },
      // Google's Limited Use statement and what each Google feature uses (OAuth app
      // verification). NOT MATERIAL: it narrows how we may use data we already described.
      {
        revision: "20",
        material: false,
        contentHash:
          "sha256:2830baec1a2a90641a62572cc10611206a2b43a9b5ea5b606c5a7ef91b2f3f64",
      },
      // D-727: the dearer voice quality's company has received the agent's spoken words
      // since 11 Oct 2026 (revision 20 said nothing had been sent). Also business-neutral
      // examples. MATERIAL: caller personal data reaches a company said to receive nothing.
      {
        revision: "21",
        material: true,
        contentHash:
          "sha256:fe0b85ce047cbfd5847ec6b8c2d5e0459427dfe0dadb5cdc2b7e34045b48df22",
      },
      // D-763: sections 3, 6, 8, 9, 10.1 and 12.4 drop our own call program, its carrier,
      // its hosting platform and the second voice-synthesis company, none of which the
      // live deployment used; callbacks are the voice platform's signed ones. NOT MATERIAL:
      // fewer recipients, and nothing anybody receives changes.
      {
        revision: "22",
        material: false,
        contentHash:
          "sha256:12ffac75d7a30ee35ef052bb455e50a5c96ee2c52c487fd34c04e1486b4e9f8c",
      },
      // D-781: section 3.2 says a person can attach files to the in-app assistant, that
      // they are sent whole and unredacted to the assistant's language-model provider, not
      // reviewed or scanned, and deleted with the conversation and within 30 days; section 8
      // says they go to the same providers and places. MATERIAL: new personal data reaches
      // a provider, unredacted.
      {
        revision: "23",
        material: true,
        contentHash:
          "sha256:d15b3abc63479617a378bdeccab61ee52a6d40625b7f52f3077defdc84cdf073",
      },
      // D-788: sections 3.2, 4.2, 4.3, 6, 8, 9, 10 and 12.4 say the in-app assistant is off
      // until the account owner turns it on, then sends what is typed, attached and read in
      // the account (numbers, contacts, full transcripts) unmasked, its standby masked; that
      // erasure deletes stored turns holding the number; that all our staff see all client
      // data. MATERIAL: caller personal data reaches providers unmasked.
      {
        revision: "24",
        material: true,
        contentHash:
          "sha256:d8d860f9ede05b1d1c3bc9c01487ba06fa8dc0c85caa34418a03efc66406f4df",
      },
      // D-798: sections 9 and 12 say the hosted voice platform keeps its copy of a call no
      // longer than the client's shorter recording or transcript period, capped by its plan,
      // that each call's content is asked deleted when our period ends and on an erasure, and
      // that a person's contact entry there is erased only in the client's own workspace. NOT
      // MATERIAL: less is kept, and there is no new recipient or use.
      {
        revision: "25",
        material: false,
        contentHash:
          "sha256:1acfc7d15ebb27ae192293729a229d3b9db96425269f3502a7e4a8fb67f015b7",
      },
      // Section 12.3 lists everything the subject access export now carries: the
      // do-not-call entry, calling lists, promised call-backs, hand-off notes and caller
      // memories. NOT MATERIAL: the person is told more of what is already held.
      {
        revision: "26",
        material: false,
        contentHash:
          "sha256:1c05140f119ae7641f3628ebffdc52774ba1117debe08d3fd8450fed4cd2abba",
      },
      // D-971: section 9's caller-memory row says an assistant does not announce on the call
      // that it keeps a note, and that the business's own privacy notice says so. NOT
      // MATERIAL: nothing new is kept, used or shared.
      {
        revision: "27",
        material: false,
        contentHash:
          "sha256:80e0b1dc6471213cc1075dc9dd147273693c06b729a5e3896167211e581eb422",
      },
      // Section 12.3 adds what the subject access export now also carries: the details
      // each call captured, the objections raised on it, and the person's automated
      // follow-ups. NOT MATERIAL: the person is told more of what is already held.
      {
        revision: "28",
        material: false,
        contentHash:
          "sha256:e69c7892e38c7a74e63c04fc3d5a67ac5ee3b4cb02a7eb84345503b7b7e419e3",
      },
      // D-1124/D-1125: calls run on our own call program, so sections 6, 8, 9, 10 and 12 say the
      // speech company hears every caller live and speaks the cheaper voice, our model
      // answers on our account, a backup voice platform runs calls only while switched to,
      // and the former platform may hold past calls until it deletes them. MATERIAL: an
      // existing sub-processor receives the caller's live voice, and the carrier is new.
      {
        revision: "29",
        material: true,
        contentHash:
          "sha256:7961b767dab923670b9271af3f467b253d5f710498cec6f8707d1b3b1c171dfd",
      },
      // D-1127: the product and the supplier are named WHYB Voice, and every contact address is
      // the one mailbox on the new domain. MATERIAL: who the client contracts with, and how to
      // reach them, are named differently.
      {
        revision: "30",
        material: true,
        contentHash: "sha256:084b7f584a43cedc20eade193cfc6cc9121852cde3e269597777ea65de6b76ee",
      },
    ],
    effectiveDate: "2026-12-18",
  },
  terms: {
    title: "Terms of Service",
    blocking: true,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: true },
      { revision: "3", material: true },
      { revision: "4", material: false },
      { revision: "5", material: false },
      // D-547. Clause 6.1 gains the credit-lot promise: each purchase of credit is
      // priced at the rates shown when it was made, one per voice, those rates hold
      // until that purchase is spent, credit does not expire, and credit is spent
      // oldest purchase first. A new operative fee term — what somebody agreed to
      // about what they pay changes — so material.
      {
        revision: "6",
        material: true,
        contentHash:
          "sha256:370891051573708df7f01e26bce83cc4ae85fc09ce1a5cdd329b9769fea96573",
      },
      // Clause 5 now places two obligations on the client that revision 6 did not
      // mention: the advance autodialler notice to their own access provider, and the
      // per-number sender confirmation before an ordinary ten-digit line may dial. Both
      // stop their outbound until met, and clause 4 widens to say a withdrawn notice
      // stops it too.
      //
      // MATERIAL, and not a close call. A client who accepted revision 6 agreed to a
      // document that never named the one thing that now refuses every outbound call
      // they make — they could not have known what they were agreeing to.
      {
        revision: "7",
        material: true,
        contentHash:
          "sha256:08da8ec4267eb694e62c808b635e0437124eee0907aa3f65f13202ca3edb47df",
      },
      // D-658. The staff-curation paragraph says what staff add goes to the agents once
      // read, without review by the owner or by us. Non-material: the terms never
      // promised a review, and curation by staff is still the owner's switch.
      {
        revision: "8",
        material: false,
        contentHash:
          "sha256:7706c8531b181e6e579cf419ac34c91f957e550aaa8c1598a59c547ae947454f",
      },
      // D-639. "Engine", the dependency sentence and the erasure sentence stop describing
      // a third-party voice platform. NOT material, the founder's call (2 Oct 2026).
      {
        revision: "9",
        material: false,
        contentHash:
          "sha256:3d7ff2d729c78c4d2a8bd8d0b6b8654db609541f44aa1558ab6bee5b2d86d8ce",
      },
      // D-679 and D-681, folded into this unreleased revision (no commit carries the earlier
      // hash, so nobody accepted those words). MATERIAL: section 6.1 now states that call time is billed in
      // 30-second steps, which changes how calls are charged. The supplier wording
      // (listed by category, named list on request) moved no right on its own.
      {
        revision: "10",
        material: true,
        contentHash:
          "sha256:0b5f11cc9369da17234929ece0e6108ea267b5e53a1edc908a015f8d5664fcf0",
      },
      // D-687: "Engine" and clause 9's dependency sentence name the hosted voice platform
      // that runs calls since 7 Oct 2026 as well as our own call program. NOT material: a
      // definition and a description, no right or obligation moves.
      {
        revision: "11",
        material: false,
        contentHash:
          "sha256:3797db2fafabcbb66c415b4fe0b8336279262b54f21616d4203b466205792ee3",
      },
      // D-692: outbound calling rests on verification and the no-cold-calls pledge, not DLT
      // registrations; WHYB Voice is no longer described as the client's telemarketer; numbers
      // rented through WHYB Voice are described, and released on closure. MATERIAL: the
      // client's outbound obligations change.
      {
        revision: "12",
        material: true,
        contentHash:
          "sha256:69167dddcd65f840aba69236f6bb13b02db594a08f45d7743f86e68849faedc9",
      },
      // D-699: clause 11 says unused credit is forfeited when the account closes, and clause
      // 6.3 adds auto-recharge (one approval, a monthly limit, notice before each charge)
      // and what a payment dispute pauses. MATERIAL: a client loses money they might have
      // expected back.
      {
        revision: "13",
        material: true,
        contentHash:
          "sha256:b2b9b68886a69169bfd0bc8aad01ff9fb010a47643b04d45a558fb59bb8b289a",
      },
      // D-707: clause 6.1 puts every account on one pricing model (prepaid credit at the
      // published card, no setup fee) and adds the optional monthly platform fee, paid
      // separately, whose non-payment pauses outbound after seven days; invoices under
      // earlier arrangements are honoured. Clause 11 drops the managed engagement.
      // MATERIAL: what a client pays changes.
      {
        revision: "14",
        material: true,
        contentHash:
          "sha256:890f24739803639c4e237b56078dabd9f65a91a7df1fd7bdd4f2d444a9ab159f",
      },
      // D-762: clause 5 no longer asks the client to notify its access provider of
      // automated dialling, and clause 4 no longer stops outbound on a withdrawn notice;
      // clause 5 points to the disclosure accepted with the pledge (AUP 2.9). NOT
      // MATERIAL: the client is asked for less, and the disclosure is accepted through
      // pledge version 2.
      {
        revision: "15",
        material: false,
        contentHash:
          "sha256:e317d730b43e1be8b1c114ac1d387c9a62e46eba786a804fdc9911e741f5ad31",
      },
      // D-763: the "Engine" definition names only the hosted voice platform, and the
      // erasure exceptions name its copies instead of a telephone carrier's. NOT
      // MATERIAL: our own call program, which the definition also named, is removed.
      {
        revision: "16",
        material: false,
        contentHash:
          "sha256:e5e16c9bfab38133cef4da4457a34253eb5d6a87b1c5c62d543fb43113f77984",
      },
      // D-781: clause 5 makes the client responsible for files its people attach to the
      // in-app assistant (the right to share, notice and consent), says they are not
      // reviewed or scanned and are sent as they are; clause 14.2 adds them to the client's
      // indemnity. MATERIAL: a new obligation and a wider indemnity.
      {
        revision: "17",
        material: true,
        contentHash:
          "sha256:a3f2ef1e614924b27b9f63e20be853ce3982854f66369360097756ad5ca4b503",
      },
      // D-788: clause 4 and 5 make the owner's tick the client's instruction to send assistant
      // content unmasked, list what the client is responsible for and what WHYB Voice is not,
      // with our own duties; clause 7 discloses that all our staff see all client data;
      // clause 14.2 widens the indemnity. MATERIAL: new obligations and a wider indemnity.
      {
        revision: "18",
        material: true,
        contentHash:
          "sha256:b9fe2e2a915c756b2350e141c88a49ebb0599801a183bd300cb6a52cd4f240d8",
      },
      // D-897 switches on D-840 (founder, 27 Oct 2026): clause 6.1 says credit bought from 27 Oct
      // 2026 lasts 12 months from the day it is added, unused credit then lapses and is not
      // refunded, the date is shown at purchase and on the Billing page; credit bought before
      // keeps its terms and does not expire; free credit does not lapse; corrections of a
      // lapsed purchase. MATERIAL: credit a client buys can now be lost.
      {
        revision: "19",
        material: true,
        contentHash:
          "sha256:9e3be81bf964127556c88897cd180619856f74964fc5342f7d425f864a2ce103",
      },
      // D-1125: "Engine", the rented-number sentence, clause 9 and the exit clause name our own
      // call program, a backup voice platform and a telephone carrier. NOT MATERIAL, as for
      // revisions 11 and 16: a definition and a description; no right or obligation moves.
      {
        revision: "20",
        material: false,
        contentHash:
          "sha256:0f442e720123ce87cd36278bb7969b925c823252b14f8bb7fa0af854ae5fc3ca",
      },
      // D-1127: the product and the supplier are named WHYB Voice, and every contact address is
      // the one mailbox on the new domain. MATERIAL: who the client contracts with, and how to
      // reach them, are named differently.
      {
        revision: "21",
        material: true,
        contentHash: "sha256:f375bf4c0f4c9d93cb822cf34c96ca8ca1f39949b2d2f18d94db67ccb6cbda92",
      },
      // D-1131: clause 6.2 names the monthly document an invoice, not a bill of supply (CGST
      // Rule 49 is for registered suppliers), and drops the address and tax-estimate lines the
      // document never printed. NOT MATERIAL: no right, price or obligation moves.
      {
        revision: "22",
        material: false,
        contentHash: "sha256:7ff6f377c665c7a48d60b547063bc141fb22646f1dbb8590674cc974761cbd88",
      },
    ],
    effectiveDate: "2026-12-19",
  },
  "acceptable-use": {
    title: "Acceptable Use",
    blocking: true,
    revisions: [
      { revision: "1", material: true },
      {
        revision: "2",
        material: false,
        contentHash:
          "sha256:9d7c9cc2998214112f9c0f2e93f02e5e399fd541dccb2c8844356cddab901b26",
      },
      // Section 2.9 adds a precondition to ALL outbound dialling that the policy never
      // carried — the sender's own advance notice to their access provider. Section 2.10
      // adds the thirty-minute limit on a call placed off a lead delivery. Section 2.2
      // now refuses a transactional campaign outright, where it previously described
      // transactional as a classification a client could choose, and conditions dialling
      // from an ordinary ten-digit number on a per-number sender confirmation.
      //
      // MATERIAL: each is a new obligation on the client rather than a clarification of
      // an old one, and 2.2's old wording told them to do something the product now
      // refuses.
      {
        revision: "3",
        material: true,
        contentHash:
          "sha256:116c73a400c7d37265f0371317b5bdb2c0b772383f95855e7f1136f3e6436dd8",
      },
      // D-692: section 2.1 replaces the three DLT registrations with business verification
      // and the no-cold-calls pledge, and section 2.2 drops the number-series and
      // sender-confirmation rules. MATERIAL: what the client must do before an outbound call
      // changes.
      {
        revision: "4",
        material: true,
        contentHash:
          "sha256:898212624fa7874985731e6be44175bb14bb1239084847bb5e5569e862f54542",
      },
      // D-696: section 2.1's upload route takes the owner's PAN card only, no longer an
      // Aadhaar copy. NOT MATERIAL: the client is asked for less, and no obligation moves.
      {
        revision: "5",
        material: false,
        contentHash:
          "sha256:d9330bea74147681ac340051ea1b6ac4ab9b5cf1311c4b1658d32092ac13ef4c",
      },
      // D-762: section 2.9 stops requiring the client's own notice to its access provider
      // and instead discloses how automated calls are placed and what is kept for each,
      // the same words the owner accepts with pledge version 2. NOT MATERIAL: the client
      // is asked for less, and the disclosure is accepted through the pledge.
      {
        revision: "6",
        material: false,
        contentHash:
          "sha256:23c376a4c06538da724c7752091e2a5a42ea6b3754851c343b39c45d5b8e1b84",
      },
      // D-783: section 2.8 no longer says a person reviews the first campaign of a
      // self-serve or trial account before it runs; that review was removed. NOT MATERIAL:
      // it described a step on our side, and the client is asked for nothing new.
      {
        revision: "7",
        material: false,
        contentHash:
          "sha256:ebd7a5a42392e395540fcddb7b9f78907ac602e3743804bd631833903c007c1d",
      },
      // D-1127: the product and the supplier are named WHYB Voice, and every contact address is
      // the one mailbox on the new domain. MATERIAL: who the client contracts with, and how to
      // reach them, are named differently.
      {
        revision: "8",
        material: true,
        contentHash: "sha256:298d69186d20e8417d3522f343a4d3dad7b24e8104cbb8af9b7321978ad1317f",
      },
    ],
    effectiveDate: "2026-12-18",
  },
  dpa: {
    title: "Data Processing Addendum",
    blocking: true,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: true },
      { revision: "3", material: true },
      { revision: "4", material: false },
      { revision: "5", material: false },
      // D-547. Clause 2 gains the second vendor whose published terms permit training,
      // clause 5 narrows its own warranty for the one register row whose data-processing
      // agreement nobody has established can be entered, and clause 9 stops saying voice
      // synthesis is wholly on the Indian provider. A narrowed warranty and a new
      // recipient are both changes to what somebody agreed to, so material.
      {
        revision: "6",
        material: true,
        contentHash:
          "sha256:a342c58ebf25971b113f7c5c2f0d22b5dd856c1a157cab7ab15d9d2a32222f9e",
      },
      // D-629. Clause 2's voice-synthesis bullet no longer names the company that hears
      // the call: it was removed from the synthesis leg and the cheaper voice quality
      // passed to a third company, of whose published position we have read NOTHING —
      // every one of its sites refuses a connection from the environment this is built in.
      // Clause 5's warranty gains a SECOND exception for that company, on the stronger
      // ground that we cannot even say whether it offers a data-processing agreement.
      // Clause 9 stops saying voice synthesis runs on the Indian provider for the first
      // voice quality, and WITHDRAWS the sentence that keeping your agents on that quality
      // kept your callers' data away from an unplaceable vendor — there is no longer a
      // quality that does.
      //
      // MATERIAL. A narrowed warranty and a withdrawn assurance both change what somebody
      // agreed to, which is exactly what revision 6 was material for.
      {
        revision: "7",
        material: true,
        contentHash:
          "sha256:ecc9cb2a327bc7d77345551267d67d7f87704e51afbbbb8ec20a2cb068d3f4cb",
      },
      // Three sentences said we had read NOTHING AT ALL of the company that speaks the
      // cheaper voice quality. It does publish a price list and it has now been read, so
      // the claim narrows to what is true. This is a not-finding that had been written
      // down as a vendor fact and had reached a client-facing document — the failure
      // hard rule 11 exists for, corrected rather than quietly reworded.
      //
      // NOT material: no obligation, warranty or representation moves. The operative
      // words are verbatim — we still represent nothing about a data-processing
      // agreement, still name no country, and its training and retention position is
      // still not stated. Nobody who accepted revision 7 is bound any differently.
      {
        revision: "8",
        material: false,
        contentHash:
          "sha256:08efa002d942839ef344446454f00fcf426cfbea94bee96583138e63a00a5e75",
      },
      // D-639. Clause 9, the erasure paragraph and Annex B.4 stop describing the deleted
      // voice platform and describe the owned runtime and the carrier. NOT material, the
      // founder's call (2 Oct 2026): factual vendor wording only.
      {
        revision: "9",
        material: false,
        contentHash:
          "sha256:c0995c617c7a9e860c24e207304d0bf00a87c794d4d247488ac0052d314457ed",
      },
      // D-668: the carrier's recordings are deleted through its published deletion and
      // call recordings are kept 90 days. NOT material, the founder's call (3 Oct 2026).
      {
        revision: "10",
        material: false,
        contentHash:
          "sha256:5caca198d30b5bdd5fc1406a6f4d1e1b6fcdd21d190a7e87702b5ba2ec1e13ea",
      },
      // D-679: clause 5 and Annex C authorise sub-processors by category plus a named
      // list on request, and a new company in an existing category is notified like a
      // new category. The authorisation clause changed, so material.
      {
        revision: "11",
        material: true,
        contentHash:
          "sha256:9c3a0900ee0184dd0caf6c259ffe39352cb3eb618a60a367f28827ffa8993e2f",
      },
      // D-687: clause 5's warranty that every sub-processor is under a written contract
      // gains an exception for the hosted voice platform that now runs every call, whose
      // data-processing agreement is offered and not recorded as signed; clause 2 relays
      // its training statement as its own; clause 9 describes it as the live call path.
      // MATERIAL: a narrowed warranty, the class revisions 6 and 7 were material for.
      {
        revision: "12",
        material: true,
        contentHash:
          "sha256:e33de3746cd3d2aaaefe1362c30986740b77a5863e483f21276240200dfbeaec",
      },
      // D-727: clauses 2, 5 and 9 say the dearer voice quality's company has received
      // agents' words since 11 Oct 2026, still with no agreement represented; Annex A says
      // "preferred time". MATERIAL: a sub-processor without a recorded agreement now
      // processes the Client's personal data.
      {
        revision: "13",
        material: true,
        contentHash:
          "sha256:57bfecf301319d618516161a2b05138a6291985513c2a6e6d1fab67ae14642c4",
      },
      // D-763: clauses 2, 5, 6 and 9 drop our own call program, its carrier, its hosting
      // platform and the second voice-synthesis company (not used on the live deployment), and the
      // callback bullet describes the voice platform's signed callbacks. NOT MATERIAL:
      // fewer sub-processors, and no warranty narrows.
      {
        revision: "14",
        material: false,
        contentHash:
          "sha256:57ed15672a01edf16c110670810792de08e3be96d17f649ab7094446d858d4a4",
      },
      // D-781: clause 2 and Annex A say attached files are the client's instruction, sent
      // whole and unredacted to the assistant's language-model provider, not reviewed or
      // scanned, the client responsible as Data Fiduciary, our security and deletion duties
      // unchanged. MATERIAL: the description of the processing and the client's duties.
      {
        revision: "15",
        material: true,
        contentHash:
          "sha256:1d2122279cbbb42f454ed660e700055ade60624d9ae41b6192f59ab2c1452a0b",
      },
      // D-788: clause 1 lists the client's responsibilities, what WHYB Voice is not responsible
      // for and our own duties; clause 2 makes the owner's tick the instruction to send
      // assistant content unmasked (standby masked); clause 3 replaces need-to-know with all
      // staff seeing all data; clause 8, Annexes A and B follow. MATERIAL: the processing.
      {
        revision: "16",
        material: true,
        contentHash:
          "sha256:a3890a3d7bd58f741d0308a276f3329594a95ad8a4ac9ecb19c1f8fa5ed9a761",
      },
      // D-798: the erasure callout says each call's content is asked deleted at the hosted
      // voice platform, the person's contact entry is erased only in the client's own
      // workspace there, and the copy is recorded as deleted once the platform confirms. NOT
      // MATERIAL: the processor deletes more, and nothing the client agreed to moves.
      {
        revision: "17",
        material: false,
        contentHash:
          "sha256:a3c14ba0e4f96e8bd3513b57c8562d1f1f3a56a560814e9e048020394efd0727",
      },
      // D-927: Annex B.5 says backups are WAL archiving plus a nightly encrypted base backup
      // with the object-storage provider, not an offsite dump. NOT material, the founder's
      // call (29 Oct 2026): the offsite dump never ran, and B.5 already said backup and
      // recovery are designed rather than proven.
      {
        revision: "18",
        material: false,
        contentHash:
          "sha256:cbe01fb62e3dbb64373d8c4c023b9ac1a576b0731d5e1fbe1c5c83f2cefaa7eb",
      },
      // D-1124/D-1125: clauses 2, 5, 7, 8 and Annex B describe our own call program, the
      // speech company hearing callers and speaking the cheaper voice, a backup voice
      // platform and the former one; clause 5's exceptions name the carrier, the cloud
      // service, the backup platform and the speech company. MATERIAL: sub-processors
      // receive the caller's live voice without a data-processing agreement.
      {
        revision: "19",
        material: true,
        contentHash:
          "sha256:a9a12f733383518653091aec07688c69cca3aba9a232cfd946d83b648586c0cd",
      },
      // D-1127: the product and the supplier are named WHYB Voice, and every contact address is
      // the one mailbox on the new domain. MATERIAL: who the client contracts with, and how to
      // reach them, are named differently.
      {
        revision: "20",
        material: true,
        contentHash: "sha256:0bd742dd89254f4977864784d80c1806403ec8050736de593dac1830f288d307",
      },
    ],
    effectiveDate: "2026-12-18",
  },
  subprocessors: {
    title: "Sub-processors",
    blocking: false,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: true },
      { revision: "3", material: true },
      // D-547. Cartesia joins the register as the voice-synthesis vendor for the second
      // voice quality, in its own row beside the contingency row it already had, with
      // section 3.6 for what its published documents permit and what we have not
      // established. A NEW SUB-PROCESSOR is the event clause 5 of the Data Processing
      // Addendum notifies against and a client may object to, so material.
      {
        revision: "4",
        material: true,
        contentHash:
          "sha256:a5f2af022ed41b32b8f51980dd49d51af7f5edc47e826df44788dc4f79f77bd8",
      },
      // D-615. THE PLATFORM THAT RUNS THE CALL WAS NOT IN THE REGISTER. D-592 moved the
      // conversation into a container of ours on Pipecat Cloud, which puts a new company
      // on the path the caller's AUDIO travels — the one category on that page that
      // cannot be redacted, masked or summarised on its way past — and no row named it.
      // Added with its own row and section 3.7, which lists what nobody here has
      // established about it (the operating entity, where `ap-south` is, its terms, its
      // retention, whether a DPA can be entered, its own sub-processors) rather than
      // filling any of it in: both of that vendor's hosts refuse a connection from this
      // build environment, re-measured 15 September 2026. The carrier row is widened in
      // the same revision, because under the same design the carrier now carries the
      // AUDIO and not only the numbers and the call records. A NEW SUB-PROCESSOR on the
      // call path is the event clause 5 of the Data Processing Addendum notifies against
      // and a client may object to, so material.
      {
        revision: "5",
        material: true,
        contentHash:
          "sha256:79ccad03ddd6d6819fd99939cc5e35b1e575a252236ec83fac4aa8a986d14470",
      },
      // 18 Sep 2026. THREE RECIPIENTS THAT WERE IN THE CODE AND ON NO PAGE, found by
      // auditing from the tree outwards rather than by re-reading the rows —
      // `scripts/check_subprocessor_coverage.py` is that audit turned into a gate, and
      // `docs/evidence/subprocessor-register-code-audit-2026-09-18.md` is the working.
      // Supermemory: two complete adapters whose settings the ops console can change at
      // runtime, so an operator selects it and the next question is served from it, at
      // which point it holds every published knowledge passage — FAQs, price lists, staff
      // names and contact numbers. Gnani: a THIRD voice-synthesis vendor, selectable per
      // agent, receiving the words the agent speaks. And an unnamed row for a tracing
      // collector, which is an address an operator sets and could point at a monitoring
      // vendor. All three are off, and "off" is not "undisclosed": a register that omits
      // a recipient a setting away from being live is the failure clause 5 exists for.
      // MATERIAL — new sub-processors are exactly what a client may object to.
      {
        revision: "6",
        material: true,
        contentHash:
          "sha256:1affe0b1386b062917def21846a17309e31a3b98fa18f09d7feccf96c2290ea3",
      },
      // D-629. No row is added and none is removed — what MOVED is which vendor does
      // what. The speech vendor's `does` cell loses "voice synthesis": it still hears
      // every call and still reads the transcript first, and nothing in its Location
      // cell, its Receives cell or section 3.4 narrowed by a word. The Gnani row, added
      // one revision ago as a third quality nobody could choose, becomes the vendor of
      // the CHEAPER of two qualities. And section 3.6 — written for one vendor — now
      // covers both, which is where the change bites: its closing assurance that a client
      // could keep every agent on the other voice quality and that this vendor would then
      // receive nothing of theirs is WITHDRAWN, because both qualities are now spoken by
      // companies whose position nobody here has read.
      //
      // MATERIAL. A register that re-assigns the most sensitive leg in the product from a
      // vendor whose terms are set out in section 3.4 to one whose pages cannot be opened
      // at all is telling a client something new about who processes what — the same
      // question they are entitled to object to under the notification clause, even
      // though the company itself was disclosed a revision earlier.
      {
        revision: "7",
        material: true,
        contentHash:
          "sha256:2c900be7085a14c8fea4aee922afa81775ecbb9064e3d33c3425f3d1a8394cbd",
      },
      // The Gnani row and section 3.6 said that company publishes no price. It does; the
      // page had not been found, and the not-finding was written down as a fact about
      // the vendor. The correction is stated in the cell itself, as this register states
      // its other corrections, because a client may have read revision 7. The true
      // reason the rung still cannot be sold is restated: a list price is not an invoice.
      //
      // NOT material: no row is added or removed, nothing about who receives what
      // changes, no assurance is withdrawn, and there is nothing here for a client to
      // object to under the notification clause. The page gets strictly more accurate
      // about how much we have read.
      {
        revision: "8",
        material: false,
        contentHash:
          "sha256:6faa2c4930308a89495a2269fe9f2d12e760fb1ae12f9e47c887d08bc8eae82d",
      },
      // The carrier row names Vobiz as the carrier in use with Plivo as a fallback, and
      // drops Exotel (no adapter) and the "not settled" sentences; the Bolna row leaves on
      // the Clerk pattern (D-639) and section 3.1 describes the owned runtime. NOT
      // material, the founder's call (2 Oct 2026): no new sub-processor is added.
      {
        revision: "9",
        material: false,
        contentHash:
          "sha256:a747f2aa468b503c5c0ac0803abf4f2849c289394a86ab9c895e44cbd36aa45a",
      },
      // D-668: the Vobiz row says it records the call and we copy the recording. NOT
      // material, the founder's call (3 Oct 2026): no new sub-processor is added.
      {
        revision: "10",
        material: false,
        contentHash:
          "sha256:30a8cf0b2e2d89e53aa9ac5a32e93cec079e621f4f4169375a179a8ed7bf8d1f",
      },
      // D-678: the hosted voice platform joins as the one that runs the whole call on a deployment
      // switched to it. A NEW SUB-PROCESSOR is what clause 5 of the Data Processing
      // Addendum notifies against, so material.
      {
        revision: "11",
        material: true,
        contentHash:
          "sha256:d33423b4d36da59ff081ce2ce2dc8a18ffe430ceccba2f27e757a1160e8463f1",
      },
      // D-679: the page becomes a table of categories naming only the payment gateway
      // and services a client connects itself, with the named list on request. The
      // form of the authorised list changed, so material.
      // Amended BEFORE RELEASE (D-680), so the hash moved rather than the revision: no
      // city is named for any location, only India — nobody has accepted these words yet.
      {
        revision: "12",
        material: true,
        contentHash:
          "sha256:bc64d4f987d47f68b5687b4e1f501e07e7490dd22c7bca97a26d03786343e29e",
      },
      // D-687: the Status column follows the live deployment (the hosted voice platform is
      // Core; the carrier on our own account, live speech recognition and the in-call
      // language models are configured, not enabled); the platform's written DPA and
      // training statements are reported as its statements; it holds our admin-cloned
      // voices; the dearer voice reaches its company through the platform on our account.
      // NOT material: no company is added, and the founder decided D-639/D-668's status
      // changes the same way. Flagged for the founder.
      {
        revision: "13",
        material: false,
        contentHash:
          "sha256:aa9cf51213205f2f5a50e094c51789c79a73688536231dd7ca5b52788e36c64d",
      },
      // D-692: adds the identity-verification category (DigiLocker), configured, not enabled
      // until its credentials are set. MATERIAL: a new sub-processor.
      {
        revision: "14",
        material: true,
        contentHash:
          "sha256:c7f067f1456e649fcf610b02a9f13efb2f5ae2690d35034f7912a1fb4036c952",
      },
      // The identity-verification row said we receive the name, a masked number and the
      // reference. We receive the whole record the owner chose (date of birth, gender,
      // address, contact details, photo link, the full PAN), read it in memory and keep
      // the name, a masked number and the reference. MATERIAL: we receive more than
      // revision 14 said.
      {
        revision: "15",
        material: true,
        contentHash:
          "sha256:c4d692949406d4046bf367655044adef26e7df046930acf034bcc6dd9a1775ed",
      },
      // D-694 G-1 and D-698: the language-model row now says the in-app assistant runs
      // first on the provider that names no region (while its no-training plan is
      // recorded) with the default provider as fallback, and section 3.5 says the assistant
      // can make changes. MATERIAL: a new place where assistant traffic is processed.
      {
        revision: "16",
        material: true,
        contentHash:
          "sha256:145a167f9a4868077624169bfa8fa4c772390c6ae35f9f570647ac3b79aca1f5",
      },
      // D-699: the payments row says Razorpay also takes automatic top-ups on an approval
      // the client gives, refunds and chargebacks, and receives the approving member's name,
      // email and mobile for automatic top-ups; we keep only its references. MATERIAL: a
      // sub-processor receives personal data for a new purpose.
      {
        revision: "17",
        material: true,
        contentHash:
          "sha256:8d2b19994743ca66edc60076b1f364c741992fd7d657d889abad7b97cf6a4f7b",
      },
      // D-700: the integrations row names Zoho, HubSpot and Razorpay as services a client
      // connects to its own account, as the client's processors, and what each receives.
      // NOT MATERIAL: no company processes data for us that did not before.
      {
        revision: "18",
        material: false,
        contentHash:
          "sha256:d0a735cd00ff2ddb75153bd1d045d68757942312daaf619dfe039000c521537f",
      },
      // D-703: Sheets through the client's own Google account and only the sheets it picks.
      // NOT MATERIAL: the client's own processor, with narrower access than before.
      {
        revision: "19",
        material: false,
        contentHash:
          "sha256:2aefcc7f92c580d5860d5c8d19e4b37bbacb7c4f9f326a463836de7507bb2773",
      },
      // D-727: text-to-speech ENABLED for the dearer quality since 11 Oct 2026; the staff
      // voice clone (written consent, no caller or client data); a calendar booking.
      // MATERIAL: caller personal data reaches a company said to receive nothing.
      {
        revision: "20",
        material: true,
        contentHash:
          "sha256:3dbec85e06c9a9097567a832884171a7661de4834f8c7717a8265ac99d814635",
      },
      // D-763: removes the speech-to-text category, the carrier on our own account and
      // its fallback, the container hosting platform, the contingency voice platform and
      // the second voice-synthesis company; section 3.7 covers only the hosted voice
      // platform. NOT MATERIAL: none was used on the live deployment, and nobody who stays
      // receives more.
      {
        revision: "21",
        material: false,
        contentHash:
          "sha256:b39d1f7093279d33024a67e753264b85b4ed531ad2decee91a55d2f111c4a4b2",
      },
      // D-781: the object-storage and language-model rows and section 3.5 say files a
      // client's user attaches to the assistant are stored privately and sent whole and
      // unredacted, not reviewed or scanned, and deleted within 30 days. MATERIAL: a
      // sub-processor receives personal data for a new purpose.
      {
        revision: "22",
        material: true,
        contentHash:
          "sha256:3727f6cd6a032814141da766e136bd924431f7d032ef9a42a791ac1850c6bc22",
      },
      // D-788: the language-model and post-call extraction rows and section 3.5 say the
      // assistant sends unmasked numbers, contacts and full transcripts once the owner turns
      // it on, its standby only masked text, and the first provider's paid terms do not use
      // content to improve its products. MATERIAL: providers receive more personal data.
      {
        revision: "23",
        material: true,
        contentHash:
          "sha256:a40cd614549c6004ffc29f5d63add14c462cde7ee2488cb7c7be90135aca4398",
      },
      // D-798: the voice-platform row and section 3.7 say its call retention is set to the
      // client's shorter recording or transcript period, capped by its plan, and each call's
      // content is asked deleted when our period ends and on an erasure. NOT MATERIAL: the
      // platform keeps less, and there is no new recipient or use.
      {
        revision: "24",
        material: false,
        contentHash:
          "sha256:a67231a82975a7be843fbac0a9cf9b0648dde4f494d9564a00282df16ee08adf",
      },
      // The email row names lead alerts and account notices, not a hot-lead notification.
      // NOT MATERIAL: the same recipient receives the same data for the same purpose.
      {
        revision: "25",
        material: false,
        contentHash:
          "sha256:aba15cc10ee9079fa22a113b9f39a0b98fccd05959c782d427b09a1c4d0bd149",
      },
      // D-1124/D-1125: our own call program runs every call; the telephony, voice-platform,
      // text-to-speech, post-call extraction, language-model, hosting and knowledge rows and
      // sections 3.1, 3.3, 3.4, 3.6 and 3.7 say who receives what; the backup platform is
      // configured, not enabled; the former platform is a "Former" row until its deletion is
      // recorded. MATERIAL: new sub-processors and more data to an existing one.
      {
        revision: "26",
        material: true,
        contentHash:
          "sha256:55e173811bfbbcb5c60dff17fd8bf51c6579671deff3395729916de07285a635",
      },
      // D-1127: the product and the supplier are named WHYB Voice, with the one mailbox on the
      // new domain. NOT MATERIAL: no company receives data it did not receive before.
      {
        revision: "27",
        material: false,
        contentHash: "sha256:40b3e690d2df7dfe2426b54b68fb0e8bf593ce306236049596a6302b0f8c1f8f",
      },
    ],
    effectiveDate: "2026-12-18",
  },
  refunds: {
    title: "Refunds & Cancellation",
    blocking: false,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: false },
      { revision: "3", material: false },
      // D-547. Section 1's description of a self-serve account gains the same promise
      // clause 6.1 of the Terms now makes: each top-up carries its own per-minute
      // rates, one per voice quality, fixed at purchase; credit does not expire and is
      // spent oldest purchase first. It changes what an unused balance MEANS in a
      // policy about money, so it is material rather than a correction.
      {
        revision: "4",
        material: true,
        contentHash:
          "sha256:d500936af9ef837489e89ff5bde191d2d6667361bfc0d7aed1b1f22499086cd2",
      },
      // D-699: unused credit is forfeited on closure (also on an Acceptable Use termination)
      // instead of refunded; a top-up taken in error is refundable up to its unspent part;
      // section 6 says what a dispute pauses and holds. MATERIAL: a client loses money they
      // might have expected back.
      {
        revision: "5",
        material: true,
        contentHash:
          "sha256:81ed76eaa163b78a969a1cfb0242e0ad5faea8fa626b3cb7ea3f4513d93f0f06",
      },
      // D-707: section 1 describes one way of paying (prepaid credit) and the optional
      // monthly platform fee; the managed engagement and its cancellation clause go.
      // MATERIAL: what a client pays changes.
      {
        revision: "6",
        material: true,
        contentHash:
          "sha256:714e543d04509af4b063f4745878e58e95d22ccdd8d1b7f6bd1c3cc95294b812",
      },
      // D-897 switches on D-840: section 1 says credit bought from 27 Oct 2026 lapses 12 months
      // after it is added, and section 4 lists lapsed credit as not refunded. MATERIAL: what
      // an unused balance means changes.
      {
        revision: "7",
        material: true,
        contentHash:
          "sha256:5058e0670ca4ec8124e48ecc3520a3907ae95018635cfa21f67eede09e9689de",
      },
      // D-1127: the product and the supplier are named WHYB Voice, with the one mailbox on the
      // new domain. NOT MATERIAL: no term about money changes.
      {
        revision: "8",
        material: false,
        contentHash: "sha256:fe40f13c9186c37ade63d4beaecaa134a86a0a221839fdaf00cf4812768dd212",
      },
      // D-1131: a refund's corrected document is a corrected invoice, not a bill of supply.
      // NOT MATERIAL: no term about money changes.
      {
        revision: "9",
        material: false,
        contentHash: "sha256:dc9658523cd8af464e5532c72552656b9e787406e8bcb36a9a0afdfac7546483",
      },
    ],
    effectiveDate: "2026-12-19",
  },
  grievance: {
    title: "Grievance Redressal",
    blocking: false,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: false },
      {
        revision: "3",
        material: false,
        contentHash:
          "sha256:a89df0e1ea88c1eb4bbfb00a285628857cd71a4a563ce61247fd5f6f9ef4d4d4",
      },
      // D-1127: the product and the supplier are named WHYB Voice, with the one mailbox on the
      // new domain. NOT MATERIAL: the same officer answers, at a new address.
      {
        revision: "4",
        material: false,
        contentHash: "sha256:718fdab5dd85aa74d98538d5978b7e8ff3f0aa91333a9b1edd8d360147b43a39",
      },
    ],
    effectiveDate: "2026-12-18",
  },
  cookies: {
    title: "Cookies & Tracking",
    blocking: false,
    revisions: [
      { revision: "1", material: true },
      { revision: "2", material: false },
      // D-539. The client session cookie now carries a lifetime bounded by its own
      // session row, so it survives a browser close; revision 2 said it did not. A
      // correction to a factual description in a non-blocking notice — nobody accepted
      // anything that this changes — so `material: false`.
      {
        revision: "3",
        material: false,
        contentHash:
          "sha256:db63c997aedfa1276ee079ecac3eb539f0625fb8624ea5695ac92d5c87be176c",
      },
      // D-679: the edge network is described by its role rather than named.
      {
        revision: "4",
        material: false,
        contentHash:
          "sha256:a5ce994ffd4e54fcbab9b43be47f1c3e99bcf03a10e2d6a1bf99954f88de25ce",
      },
      // D-766: an operator may switch "Stay signed in" on for their own account, and the
      // admin cookie then persists like the client one. Describes operator sessions only;
      // nothing a client accepted changes, so `material: false`.
      {
        revision: "5",
        material: false,
        contentHash:
          "sha256:e82ec50aa55fb674639c98a3c553e267559c8c484e8ed00ffcc1c06520a867d6",
      },
      // The notice said the session mark was the only browser storage on the service;
      // the dashboards also keep dismissals, opt-ins, caller-notice blanks and in-progress
      // steps. Section 3 now lists them. No tracking was added and nothing a client
      // accepted changes, so `material: false`.
      {
        revision: "6",
        material: false,
        contentHash:
          "sha256:e578759f084b5a8f5776ceaedad8742a42abe1a95d3c7af8de7e24584123a32e",
      },
      // D-1127: the product and the supplier are named WHYB Voice, with the one mailbox on the
      // new domain. NOT MATERIAL: the same cookies and stored items, under new names.
      {
        revision: "7",
        material: false,
        contentHash: "sha256:512b95403b2eefd81303d4ff15b5db9ae55903a5d968d766ac2bdd7922d0dfa5",
      },
    ],
    effectiveDate: "2026-12-18",
  },
};

/**
 * The version string a reader of `/legal/<slug>` is looking at, or null for a slug the
 * mirror does not carry.
 *
 * `lookup` rather than an index, for the reason `legalDocument` gives: the argument comes
 * off a URL, and a keyed read with such a value is the prototype hazard `lib/lookup.ts`
 * exists to refuse.
 */
export function documentVersion(slug: string): string | null {
  const entry = lookup(LEGAL_VERSIONS, slug);
  if (entry === undefined || entry.revisions.length === 0) return null;
  const revision = entry.revisions[entry.revisions.length - 1].revision;
  return PENDING_LEGAL_REVIEW ? `${revision}${PRE_REVIEW_SUFFIX}` : revision;
}
