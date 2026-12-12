/**
 * THE THREE COMPARE PAGES' COPY (master plan W11.2, D-1056). HELD BACK: built, not published,
 * until counsel's review of comparative advertising (gate K-3); `lib/site.
 * COMPARE_PAGES_PUBLISHED` is the switch.
 *
 * The rules this copy keeps, and why each row has the shape it has:
 *
 * - No page names another business (decided 28 Nov 2026).
 * - Every "us" cell is true today and says where it is kept (the `/trust` rows it links rest
 *   on the code `app/(public)/trust/page.tsx` names).
 * - NOTHING IS ASSERTED ABOUT THE ALTERNATIVE. No primary source about any alternative was
 *   read for these pages, so the other column is a QUESTION for the reader to ask of it,
 *   never a statement of what it does or costs. A salary, an IVR's price or a tool's policy
 *   would each be a claim about the outside world (hard rule 11).
 * - Dated: `WRITTEN_ON`, rechecked by `RECHECK_BY`, because a comparison ages.
 */
export const WRITTEN_ON = "28 November 2026";
export const RECHECK_BY = "28 December 2026";

export interface CompareRow {
  readonly topic: string;
  /** What WHYB Voice does, true today. */
  readonly us: string;
  /** What to ask of the alternative. A question, never a claim. */
  readonly ask: string;
  readonly source?: { readonly href: string; readonly label: string };
}

export interface ComparePageCopy {
  readonly slug: string;
  /** "a person on the phone" etc.: the alternative, named generically. */
  readonly against: string;
  readonly title: string;
  readonly description: string;
  readonly heading: string;
  readonly lede: string;
  readonly rows: readonly CompareRow[];
  /** When the alternative is the better choice: said plainly, because sometimes it is. */
  readonly whenItWins: readonly string[];
}

export const COMPARE_COPY: readonly ComparePageCopy[] = [
  {
    slug: "human-telecaller",
    against: "a person on the phone",
    title: "WHYB Voice compared with a person on the phone",
    description:
      "An AI phone agent beside a person answering and making your calls: what each does, and " +
      "the questions to ask before you choose.",
    heading: "An agent, or a person on the phone?",
    lede: "Both can answer your line and call your leads. Here is what the agent does, and what to ask about the person.",
    rows: [
      {
        topic: "What a month costs",
        us: "The minutes the agent talks, at the published rate. A call nobody answers costs nothing.",
        ask: "What does the person cost a month, all in, and how many calls do they handle?",
        source: { href: "/roi", label: "Work it out with your own numbers" },
      },
      {
        topic: "Every call written down",
        us: "Each caller becomes a lead with a summary and the details your business asks for.",
        ask: "Is every call written down, the same way, every time?",
      },
      {
        topic: "Hours",
        us: "Answers the calls your line sends it; places calls only between 9am and 9pm.",
        ask: "Which hours can they take calls, and who covers leave?",
        source: { href: "/trust#on-the-call", label: "Calling hours" },
      },
      {
        topic: "Calls at the same moment",
        us: "Several calls can run at once, up to your account’s limit.",
        ask: "What happens to the second caller while the first is on the line?",
      },
      {
        topic: "Do-not-call",
        us: "Checked before every dial by the product, not remembered by someone.",
        ask: "How does the person know a number asked not to be called?",
        source: { href: "/trust#who-is-called", label: "How it is checked" },
      },
    ],
    whenItWins: [
      "A conversation that needs judgement the agent was not given: a complaint, a negotiation, a sensitive case.",
      "Callers who want a person, and say so.",
      "A business whose calls are so few that no tool is worth setting up.",
    ],
  },
  {
    slug: "ivr",
    against: "a press-one phone menu",
    title: "WHYB Voice compared with a press-one phone menu",
    description:
      "An AI phone agent beside a phone menu callers press keys on: what each does, and the " +
      "questions to ask before you choose.",
    heading: "An agent, or a phone menu?",
    lede: "A menu routes a caller by the keys they press. An agent listens to what they say. Here is the difference, as questions.",
    rows: [
      {
        topic: "How the caller says what they want",
        us: "In their own words, in Telugu, Hindi or English.",
        ask: "Does the caller have to find the right key, and what if no option fits?",
        source: { href: "/telugu", label: "Calls in Telugu" },
      },
      {
        topic: "Questions answered",
        us: "From your prices, hours and policies, which you give it once.",
        ask: "Can it answer a question nobody recorded a menu option for?",
      },
      {
        topic: "What you get afterwards",
        us: "A lead with the caller’s name, what they want and your business’s details.",
        ask: "Is anything the caller said written down for you?",
      },
      {
        topic: "Things done on the call",
        us: "It can book into your calendar, send a WhatsApp or a payment link, and look up the caller.",
        ask: "Can the menu do anything except route and play messages?",
        source: { href: "/at-a-glance#calling", label: "The seven actions" },
      },
      {
        topic: "Calling out",
        us: "It also calls new leads and lists, with consent and do-not-call checked.",
        ask: "Does the menu only answer, or can it call people too?",
      },
    ],
    whenItWins: [
      "A line whose callers always want one of three fixed options and nothing else.",
      "Announcements that must be read word for word, every time.",
    ],
  },
  {
    slug: "calling-software",
    against: "a typical AI calling tool",
    title: "WHYB Voice compared with a typical AI calling tool",
    description:
      "The questions that separate AI calling tools, and WHYB Voice's answer to each, with where " +
      "it is kept.",
    heading: "Choosing an AI calling tool",
    lede: "Most tools can place a call. These are the questions that tell them apart, with our answer to each and where it is kept.",
    rows: [
      {
        topic: "Do-not-call",
        us: "Checked by one rule before every dial: test calls, campaigns, new-lead calls and call-backs alike.",
        ask: "Is do-not-call checked on every way a call goes out, or only on campaigns?",
        source: { href: "/trust#who-is-called", label: "How it is kept" },
      },
      {
        topic: "Calling hours",
        us: "9am to 9pm, fixed by the platform, not a setting.",
        ask: "Can a customer’s setting move the calling window?",
        source: { href: "/legal/acceptable-use#hours", label: "Calling hours" },
      },
      {
        topic: "Asked if it is an AI",
        us: "Added above your script at every publish, and a publish without it is refused.",
        ask: "Is the honest answer enforced, or only suggested in a prompt?",
        source: { href: "/trust#on-the-call", label: "Disclosure" },
      },
      {
        topic: "Where a list came from",
        us: "A campaign does not start without its list’s source and consent date.",
        ask: "Can a list be called with no record of consent?",
        source: { href: "/legal/acceptable-use#consent", label: "Consent" },
      },
      {
        topic: "The price",
        us: "Per minute of talk, from a published rate card, with no GST on top.",
        ask: "Is there a published rate card, and what is added to it?",
        source: { href: "/pricing", label: "The rate card" },
      },
      {
        topic: "Refunds",
        us: "One policy: a mistaken top-up comes back, up to what you have not spent, within 30 days.",
        ask: "Is there one refund policy, and does it match what sales told you?",
        source: { href: "/legal/refunds#refundable", label: "What we refund" },
      },
      {
        topic: "Who else sees your data",
        us: "Every kind of vendor is published, with what it receives and where.",
        ask: "Is there a published list of who processes your callers’ data?",
        source: { href: "/legal/subprocessors", label: "Sub-processors" },
      },
      {
        topic: "When it is down",
        us: "A public status page.",
        ask: "Where would you look to see whether calls are working?",
        source: { href: "/status", label: "Status" },
      },
    ],
    whenItWins: [
      "You need a language we do not offer yet: we offer Telugu, Hindi and English.",
      "You need a certification we do not hold. We hold none, and say so.",
    ],
  },
];
