import { BadgeCheck, Clock, Database, ShieldCheck } from "lucide-react";

/**
 * THE LEGALLY LOAD-BEARING MARKETING COPY, HELD IN ONE PLACE SO IT CANNOT DIVERGE.
 *
 * ⚠ **DO NOT REWORD ANYTHING IN THIS FILE.** These sentences may be re-laid-out, shortened
 * by MOVING them behind a disclosure, or linked to. They may not be paraphrased, summarised
 * or "tightened": each has been through a correction round, and a paraphrase of a corrected
 * sentence is a new claim nobody has checked.
 *
 * ## Why a module and not two copies
 *
 * The homepage's trust band and `/security` both carry this text. Two copies of a sentence
 * that has been corrected three times is the drift CLAUDE.md's "one way per problem" rule
 * exists for, with the aggravating factor that the copy which falls behind is a
 * misrepresentation on a public page rather than a stale comment. `publicLanding.test.tsx`
 * pins several of these substrings; with one definition, that guard covers both surfaces.
 *
 * ## The corrections, so the next reader does not undo one
 *
 * - **The AI disclosure card was INVERTED by D-163.** It used to read "Every call says it
 *   is an AI … There is no configuration that turns it off". D-163 made the OPENING
 *   announcement a per-agent toggle, so the page was promising a buyer the exact thing the
 *   product hands their staff a switch for. What survives is narrower and is enforced
 *   rather than documented: `agents.ai_disclosure_line` is NOT NULL and non-blank
 *   (`apps/api/agents/models.py:192,304`), the dial gate refuses an agent without one, and
 *   `compose_engine_prompt` appends the truthful answer above the client's script on every
 *   publish and every drift sweep (hard rule 5).
 * - **The recording card lost its legal attribution.** It used to call 90 days "the TRAI
 *   floor". `docs/SECURITY-COMPLIANCE.md:424-432` records that the floor's own authority is
 *   in doubt and routes the question to counsel rather than answering it, so the page keeps
 *   the ENFORCED floor — the `recording_ttl_floor` CHECK and `RECORDING_FLOOR_DAYS = 90` in
 *   `apps/workers/retention.py:119` — and drops the claim about the outside world.
 * - **The residency paragraph has been narrowed four times and then WITHDRAWN as an India
 *   claim.** Its own comment below carries that history.
 */
export const COMPLIANCE_INVARIANTS: readonly {
  icon: typeof Clock;
  title: string;
  body: string;
}[] = [
  {
    icon: Clock,
    title: "9am to 9pm, always",
    body:
      "Fixed by the platform, not by a setting you can raise. A campaign cannot dial " +
      "outside them.",
  },
  {
    icon: ShieldCheck,
    title: "Do-not-call is checked first",
    body:
      "Scrubbed before every dispatch. Anyone who asks to be removed mid-call is added " +
      "immediately.",
  },
  {
    icon: BadgeCheck,
    title: "It never denies being an AI",
    body:
      "Every agent has an AI disclosure line and cannot go live without one. Whether " +
      "it volunteers that line at the start of a call is your setting; that it answers " +
      "honestly when a caller asks — “I am an AI assistant” — is not, and no " +
      "script can override it.",
  },
  {
    icon: Database,
    title: "Recordings are kept for at least 90 days",
    body:
      "The 90-day floor is enforced by the database itself, so a shorter retention " +
      "policy cannot be set — not by you and not by us.",
  },
];

/**
 * WHERE EACH PART OF A CALL RUNS. VERBATIM, AND PINNED IN BOTH DIRECTIONS.
 *
 * This text renders on the public homepage and on /security, so it is a representation
 * under the Consumer Protection Act 2019, the same class as a price, and names no provider
 * (D-679). Each sentence is one the sub-processor page makes about the same company
 * (`lib/legal/subprocessors.ts`, revision 26): change that page first, then this.
 *
 * - Our own program runs the call (D-1125). It may run on our server or on a cloud service,
 *   which is undecided, so this says only whose program it is.
 * - An Indian COMPANY hears, speaks the cheaper voice and does the first extraction. Its own
 *   privacy policy permits processing outside India (VENDOR-PUBLISHED, read by the founder
 *   27 Aug 2026). The text may say the company is Indian and may NOT let a reader take that
 *   for residency.
 * - The model that answers is on an API that names no region we can request.
 * - The dearer voice is a separate vendor (location NOT VERIFIED).
 * - The backup platform processes our calls in the United States.
 * - The dashboard assistant's model is pinned to Azure OpenAI `eastus2` (D-449): checked by
 *   a person, not proved by a build.
 *
 * `publicLanding.test.tsx` pins the exact substrings in BOTH directions. Deleting a
 * qualifying clause is how the over-claim comes back looking like a tidy-up.
 *
 * DO NOT SPELL THE AZURE HOSTNAME ANYWHERE NEAR THIS TEXT. `scripts/check_model_residency.
 * py` line-scans (no TS AST), and a string naming the watched host reads to it as an
 * endpoint built by hand.
 */
export const WHERE_IT_RUNS =
  "Every call is run by our own program, on services we hold accounts with. An Indian " +
  "COMPANY turns what your caller says into text, speaks for the agent on our cheaper " +
  "voice, and does the first reading of each transcript after the call — which since 27 " +
  "August 2026 we no longer let you read as processing that stays in the country: that " +
  "company’s own published privacy policy permits it to process personal data outside " +
  "India, including on United States cloud infrastructure. The language model that answers " +
  "your caller comes from a provider that lets us choose no region, so assume the sound " +
  "and the words of a call leave India while it lasts. On our dearer voice, the VOICE your " +
  "caller hears is a different vendor again, which has not been established to process in " +
  "India. A hosted voice platform in the United States is kept ready as a backup, and runs " +
  "calls only while we have switched them to it. The sub-processor page says which part is " +
  "where before you sign. The language model behind " +
  "your dashboard assistant, Pip, is not Indian either: it runs on a large cloud " +
  "provider’s paid AI service, which does not train on what it is sent and may process or " +
  "briefly hold it in any country where that provider has facilities. The sub-processor " +
  "page names it.";

/**
 * What happens to a caller's data once the call is over.
 *
 * Each of these is enforced rather than promised: tenant separation is FORCEd row-level
 * security on every query (hard rule 1), transcripts default to `text_redacted` in every
 * API response with raw text behind a role check and an `audit_log` write (hard rule 5),
 * and an erasure produces a signed certificate (`apps/api/compliance/deletion_proof.py`)
 * rather than a confirmation email.
 */
export const DATA_PROMISES: readonly { term: string; detail: string }[] = [
  {
    term: "One business cannot see another",
    detail:
      "Separation is enforced by the database on every query, not by application code " +
      "remembering to filter.",
  },
  {
    term: "Transcripts are masked on screen",
    detail:
      "Call transcripts show with numbers and IDs masked, and seeing the raw text takes " +
      "the right role. If your account owner turns Pip on, Pip reads your data in full " +
      "to answer your team.",
  },
  {
    term: "Deletion produces a certificate",
    detail:
      "If one of your customers asks you to delete what we hold on them, there is a " +
      "button for it and it says what was destroyed and when.",
  },
];

/**
 * The scenarios the test suite runs every change to call reading against (golden
 * transcripts, platform-wide, not per agent) — and, deliberately, NOT how it
 * scored on them.
 *
 * The founder's instruction of 5 Sep 2026: show numeric quality metrics only if they are
 * genuinely measured and defensible, and otherwise show nothing that looks like a score.
 * Checked before rendering: `tests/fixtures/golden_transcripts.json` really does carry a
 * case for each of these (`core5_happy_path`, `core5_interruption`, `wrong_number_call`,
 * `hostile_caller_complaint`, `silent_call`, `core5_compliance`, `telugu_script_booking`),
 * so the LIST is a fact. Nothing publishes a per-scenario pass/fail a client-facing page
 * could read, so no surface may render a rating, a percentage, a dot row or a bar — not
 * even a tick that reads as "passed". D-36 additionally records Telugu extraction quality
 * as UNMEASURED until task #87 scores it.
 */
export const TESTED_SCENARIOS: readonly string[] = [
  "A booking that goes to plan",
  "A caller who talks over the agent",
  "A wrong number",
  "An angry caller",
  "A silent line",
  "Someone asking to be taken off the list",
  "A booking made in Telugu",
];
