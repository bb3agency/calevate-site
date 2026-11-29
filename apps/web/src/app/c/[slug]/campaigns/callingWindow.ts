/**
 * The window every dial is held to (the dispatcher's 9am–9pm IST bound, `calevate_shared.
 * calling_window.DEFAULT_WINDOW`). A requested window may only narrow it. Every sentence and
 * time input that states the window reads it from here.
 */
import { clockWords } from "@/lib/clock";

export const PLATFORM_WINDOW = { start: "09:00", end: "21:00" } as const;

/** The platform window as words: `"9am to 9pm"`, or `"9am and 9pm"`, `"9am–9pm"`. */
export function windowWords(joiner: " to " | " and " | "–" = " to "): string {
  return `${clockWords(PLATFORM_WINDOW.start)}${joiner}${clockWords(PLATFORM_WINDOW.end)}`;
}

/** Minutes since midnight, India time: `"09:00"` → 540. */
export function minutesOf(hhmm: string): number {
  const [h = 0, m = 0] = hhmm.split(":").map(Number);
  return h * 60 + m;
}

export function windowRefusal(start: string, end: string): string | null {
  if (start >= end) return "The hours must start before they end.";
  if (start < PLATFORM_WINDOW.start || end > PLATFORM_WINDOW.end) {
    return `Pick hours between ${windowWords(" and ")} IST.`;
  }
  return null;
}

/** A calling day as the API names it (`calling_days`, Leads & hours `days`). */
export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";

export const CALLING_DAYS: readonly { key: Weekday; short: string; long: string }[] = [
  { key: "mon", short: "Mon", long: "Monday" },
  { key: "tue", short: "Tue", long: "Tuesday" },
  { key: "wed", short: "Wed", long: "Wednesday" },
  { key: "thu", short: "Thu", long: "Thursday" },
  { key: "fri", short: "Fri", long: "Friday" },
  { key: "sat", short: "Sat", long: "Saturday" },
  { key: "sun", short: "Sun", long: "Sunday" },
];

const ALL_DAYS: Weekday[] = CALLING_DAYS.map((d) => d.key);

/** The facts a campaign's progress carries about when it calls. */
export interface WindowFacts {
  calling_hours?: { start: string; end: string } | null;
  calling_days?: Weekday[] | null;
  business_hours?: { start: string; end: string; days: Weekday[] } | null;
}

/**
 * When a campaign calls: its own hours and days, else its business's (Leads & hours), else
 * the platform window every day. The server resolves the same way
 * (`apps/api/campaigns/business_window.py`).
 */
export function resolvedWindow(facts: WindowFacts): { start: string; end: string; days: Weekday[] } {
  const hours = facts.calling_hours ?? facts.business_hours ?? PLATFORM_WINDOW;
  return {
    start: hours.start,
    end: hours.end,
    days: facts.calling_days ?? facts.business_hours?.days ?? ALL_DAYS,
  };
}

/** The days in week order, so two lists compare by value. */
export function inWeekOrder(days: readonly Weekday[]): Weekday[] {
  return ALL_DAYS.filter((d) => days.includes(d));
}

export function sameDays(a: readonly Weekday[], b: readonly Weekday[]): boolean {
  return inWeekOrder(a).join() === inWeekOrder(b).join();
}

/** `null` for every day; "Mon to Fri" for an unbroken run of three or more; else "Mon, Wed". */
export function daysWords(days: readonly Weekday[]): string | null {
  const ordered = inWeekOrder(days);
  if (ordered.length === ALL_DAYS.length) return null;
  const indexes = ordered.map((d) => ALL_DAYS.indexOf(d));
  const unbroken = indexes.every((at, i) => i === 0 || at === indexes[i - 1] + 1);
  const short = (d: Weekday) => CALLING_DAYS[ALL_DAYS.indexOf(d)].short;
  if (unbroken && ordered.length >= 3) return `${short(ordered[0])} to ${short(ordered[ordered.length - 1])}`;
  return ordered.map(short).join(", ");
}

/** "9am to 6pm IST", or "9am to 6pm IST, Mon to Fri" when it does not call every day. */
export function whenWords(facts: WindowFacts, joiner: " to " | " and " | "–" = " to "): string {
  const window = resolvedWindow(facts);
  const hours = `${clockWords(window.start)}${joiner}${clockWords(window.end)} IST`;
  const days = daysWords(window.days);
  return days ? `${hours}, ${days}` : hours;
}
