import type { TeluguCopy } from "@/components/marketing/estate/blocks";

/**
 * THE FIVE JOB PAGES' COPY (master plan W11.3, D-1056). The slugs and labels are
 * `lib/site.JOB_PAGES`; this adds what each page says. Every sentence describes what the
 * product does, checked against the code that does it:
 *
 * - receptionist: inbound lines (`apps/api/inbound`), your existing number forwarded
 *   (`apps/api/forwarding`, D-746), answering never held by verification (D-692);
 * - missed-call call-back: `follow_ups/starters._missed_call_steps` (wait 5 minutes, one
 *   call, no retries) and the per-line switch (`line-missed-call-back`);
 * - lead call: the `call_new_leads` and `qualify_new_leads` starters, lead sources
 *   (`docs/WEBHOOKS.md` §2);
 * - campaigns: the launch check (`campaigns/service`), source and consent date required;
 * - reminders: `follow_ups/starters._reminders` (the day before at 10:00 and three hours
 *   later; a payment date two days before and a day later).
 *
 * `telugu` is null until the founder writes it; nothing is machine-translated.
 */
export interface JobCopy {
  readonly slug: string;
  readonly title: string;
  readonly description: string;
  readonly heading: string;
  readonly lede: string;
  /** What happens, in order. */
  readonly runs: readonly { readonly title: string; readonly body: string }[];
  /** What the owner decides. */
  readonly yours: readonly string[];
  readonly telugu: TeluguCopy | null;
}

export const JOBS: readonly JobCopy[] = [
  {
    slug: "receptionist",
    title: "An AI receptionist for your phone — WHYB Voice",
    description:
      "An agent that answers your business line, asks what you want asked, and writes each " +
      "caller down as a lead. How it runs and what you decide.",
    heading: "An agent that answers your phone",
    lede: "It picks up on your line, answers from what your business knows, asks your questions and writes each caller down for you.",
    runs: [
      {
        title: "A caller rings",
        body:
          "On a number from us, or on the number your customers already have, forwarded to the " +
          "agent. Answering is never held back by the checks outbound calling needs.",
      },
      {
        title: "It answers in your words",
        body:
          "From the facts and documents you gave it, which every agent of your business shares. " +
          "Asked whether it is an AI, it says so.",
      },
      {
        title: "You get the lead",
        body:
          "Name, what they want, a time that suits them and the details your kind of business " +
          "asks for, as a row on your leads list with the call’s summary.",
      },
    ],
    yours: [
      "Its opening line and the questions it asks.",
      "What it knows: your prices, hours, places and policies.",
      "The language it speaks: Telugu, Hindi or English.",
      "Whether a caller you missed is rung back.",
    ],
    telugu: null,
  },
  {
    slug: "missed-call-call-back",
    title: "Call back missed calls automatically — WHYB Voice",
    description:
      "When a call to your line is missed, an agent rings the caller back five minutes later, " +
      "once, inside calling hours and after every check.",
    heading: "Every missed call, rung back",
    lede: "When a call to your line never connects, an agent calls the person back five minutes later.",
    runs: [
      {
        title: "A call is missed",
        body: "No answer, busy, or the line failed: the call ends without anyone speaking.",
      },
      {
        title: "Five minutes later, one call",
        body:
          "The agent rings the caller back once, with no repeat attempts. If it is outside 9am " +
          "to 9pm it waits for the window.",
      },
      {
        title: "The same checks as every call",
        body:
          "A number on your do-not-call list is not rung, and the call counts toward the limit " +
          "on calls to one person in a day.",
      },
    ],
    yours: [
      "Switching it on for a line, in one tap.",
      "Which agent makes the call back.",
      "What it says when the person answers.",
    ],
    telugu: null,
  },
  {
    slug: "lead-call",
    title: "Call every new lead at once — WHYB Voice",
    description:
      "An agent calls each new lead from your website, a portal or an ad form as it arrives, " +
      "and hands the interested ones to your team.",
    heading: "Every new lead, called at once",
    lede: "A lead from your website, a listing portal or an ad form is called as it arrives, inside calling hours.",
    runs: [
      {
        title: "The lead arrives",
        body:
          "Through one of your lead sources: a form, a portal’s push, an ad form or your own system. Each " +
          "source maps its fields and applies its own consent rule before anyone is called.",
      },
      {
        title: "The agent calls",
        body:
          "Straight away, or at the next opening of the calling window, after the do-not-call " +
          "check.",
      },
      {
        title: "Your team gets the interested ones",
        body:
          "Set it to qualify, and an interested lead is assigned to a person and your team is " +
          "told; someone who asks to be called back is called the next day; someone not reached " +
          "can be sent a WhatsApp.",
      },
    ],
    yours: [
      "Which sources call, and with which agent.",
      "What counts as interested.",
      "Who on your team receives the interested ones.",
      "The WhatsApp message, if you send one.",
    ],
    telugu: null,
  },
  {
    slug: "campaigns",
    title: "Call a list with an AI agent — WHYB Voice",
    description:
      "Upload a list and an agent works through it, inside calling hours, with consent, " +
      "do-not-call and a launch check that says every reason it cannot start.",
    heading: "A whole list, called for you",
    lede: "Upload the people to call and launch. The agent works through them in the calling window and stops when you say.",
    runs: [
      {
        title: "Say where the list came from",
        body:
          "A campaign needs its list’s source and the date the people on it agreed to be called. " +
          "Without them, or with consent older than a year, it does not start.",
      },
      {
        title: "Check, then launch",
        body:
          "The launch check lists every reason the campaign cannot start yet. At launch the list " +
          "is checked against do-not-call, and each call is checked again as it goes out.",
      },
      {
        title: "Pause, resume or stop",
        body:
          "Any time. A person who was not reached is tried again later, a set number of times, " +
          "and only between 9am and 9pm.",
      },
    ],
    yours: [
      "The list, and whether the calls are promotional or a service to existing customers.",
      "The script for this campaign.",
      "How many tries, and how far apart.",
      "Which days it runs on.",
    ],
    telugu: null,
  },
  {
    slug: "reminders",
    title: "Reminder calls before a date — WHYB Voice",
    description:
      "A WhatsApp reminder before a date your agent wrote down, then a call. For " +
      "appointments, renewals and payments.",
    heading: "A reminder before the date",
    lede: "When an agent writes down a date, such as a visit or a payment due, a reminder can go out before it, then a call.",
    runs: [
      {
        title: "A date is captured",
        body: "On a call, the agent writes down a date your kind of business asks for.",
      },
      {
        title: "The day before, a message",
        body:
          "A WhatsApp reminder at 10am the day before, then a call three hours later. For a " +
          "payment date, the message goes two days before and the call a day after it.",
      },
      {
        title: "The call keeps the rules",
        body: "Inside calling hours, after the do-not-call check, like every other call.",
      },
    ],
    yours: [
      "Which date a reminder follows.",
      "The WhatsApp message it sends.",
      "The agent that calls, and what it says.",
    ],
    telugu: null,
  },
];
