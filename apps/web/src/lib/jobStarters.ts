/**
 * THE JOBS AN OWNER CAN GIVE AN AGENT, as cards on the home screen (W12.2): six, less any
 * this business has been judged not to do (`businessCapabilities`, the OFFERED reading).
 *
 * Keyed with the ready-made Follow-ups' own keys where one exists (`call_new_leads`,
 * `appointment_reminder`, `payment_reminder`, `apps/api/follow_ups/starters.py`) and the
 * first run's jobs (`answer_calls`), so one job has one name across the screens. The line
 * on a card is this business's own words where the account's written copy has them
 * (`/v1/business-copy`, D-827) and a plain one otherwise. English only: Telugu wording is
 * the founder's to write.
 *
 * Where a card leads depends on the account: with no agent yet it starts the first agent
 * with the job picked (`firstAgent.holdCardPick`); afterwards it opens the screen that sets
 * that job up.
 */

import type { LucideIcon } from "lucide-react";
import { CalendarClock, HandCoins, PackageCheck, PhoneIncoming, RotateCcw, Zap } from "lucide-react";

import { UNKNOWN_CAPABILITIES, callersWord, type BusinessCapabilities } from "@/lib/businessCapabilities";
import type { FirstWorkJob } from "@/lib/firstAgent";

export type JobStarterKey =
  | "call_new_leads"
  | "appointment_reminder"
  | "payment_reminder"
  | "win_back"
  | "confirm_orders"
  | "answer_calls";

export interface JobStarter {
  key: JobStarterKey;
  title: string;
  line: string;
  icon: LucideIcon;
  /** The first run's job this is, for an account with no agent yet. */
  firstJob: FirstWorkJob;
  /** Where it is set up once the account has an agent, under `/c/<slug>`. */
  path: string;
}

/** The business-copy keys a card may take its line from. */
export interface StarterWords {
  outbound_purpose?: string | null;
}

const BASE: readonly JobStarter[] = [
  {
    key: "call_new_leads",
    title: "Call new enquiries",
    line: "Rings each new enquiry within minutes.",
    icon: Zap,
    firstJob: "call_leads",
    path: "/lead-sources",
  },
  {
    key: "appointment_reminder",
    title: "Remind bookings",
    line: "Calls to remind people of what they booked.",
    icon: CalendarClock,
    firstJob: "call_leads",
    path: "/follow-ups",
  },
  {
    key: "payment_reminder",
    title: "Collect payments",
    line: "Reminds people of what is due.",
    icon: HandCoins,
    firstJob: "call_leads",
    path: "/follow-ups",
  },
  {
    key: "win_back",
    title: "Win back old customers",
    line: "Calls people you have not heard from in a while.",
    icon: RotateCcw,
    firstJob: "call_leads",
    path: "/campaigns/new",
  },
  {
    key: "confirm_orders",
    title: "Confirm orders",
    line: "Checks each order before it goes out.",
    icon: PackageCheck,
    firstJob: "call_leads",
    path: "/campaigns/new",
  },
  {
    key: "answer_calls",
    title: "Answer my calls",
    line: "Picks up when people ring, day or night.",
    icon: PhoneIncoming,
    firstJob: "answer_calls",
    path: "/inbound",
  },
];

/**
 * The cards for this business, in its words where its copy has them. A reminder of bookings
 * is left out once the business is judged to take none, and order confirmation once it is
 * judged to take no orders; unjudged, both stay on offer. Old customers are named with the
 * business's own word for the people it calls.
 */
export function jobStarters(
  words: StarterWords | null | undefined,
  caps: BusinessCapabilities = UNKNOWN_CAPABILITIES,
): JobStarter[] {
  return BASE.filter((starter) => {
    if (starter.key === "appointment_reminder") return caps.takesBookings !== false;
    if (starter.key === "confirm_orders") return caps.takesOrders !== false;
    return true;
  }).map((starter) => {
    if (starter.key === "call_new_leads" && words?.outbound_purpose) {
      return { ...starter, line: words.outbound_purpose };
    }
    if (starter.key === "win_back") {
      return { ...starter, title: `Win back old ${callersWord(caps, "customers")}` };
    }
    return starter;
  });
}
