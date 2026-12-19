"use client";

import { Section } from "@/components/console/section";
import type { CallDetail } from "@/lib/api/client";
import { lookup } from "@/lib/lookup";
import { useLook } from "@/lib/look";

/**
 * "How it ended", for an operator viewing the account: what ended the call, what failed and why,
 * how long the caller waited before our call service had them, and whether the client paid. The
 * API sends it to nobody else. A row with nothing to say is left out, and a code this screen has
 * no words for is shown as it is, so a new one is never hidden.
 */

export const ENDING_TITLE = "How it ended";

export type CallEnding = NonNullable<CallDetail["ending"]>;

const HOW: Record<string, string> = {
  caller_hung_up: "The caller hung up.",
  agent_finished: "The agent said goodbye and hung up.",
  handed_over: "Put through to a person.",
  silence: "Nobody spoke, so the agent ended it.",
  time_limit: "It reached the longest a call may last.",
  voicemail: "A voicemail or recorded message answered.",
  provider_failed: "It failed.",
  shut_down: "Our call service was stopped during the call.",
  report_lost: "Our call service went away before it could tell us how the call ended.",
  loop_unreachable: "The line connected, but our call service never took the call.",
  loop_down: "Our call service was down.",
  loop_full: "Our call service was full.",
  business_full: "This business was already using all its lines.",
  claim_expired: "It took too long to reach our call service.",
  not_set_up: "A key or voice the agent needs is missing.",
  not_published: "The agent is live but not published to our call service.",
  no_agent: "No live agent answers this number.",
  agent_off: "The agent is switched off.",
  agent_unsafe: "The agent is stopped: it could not be shown to say it is an AI.",
  agent_elsewhere: "The agent runs on the other engine.",
  number_held: "The number is on hold.",
  never_heard_of: "The phone company has no record of it.",
};

const PART: Record<NonNullable<CallEnding["failed_part"]>, string> = {
  hearing: "Hearing the caller",
  thinking: "The answer",
  speaking: "The agent's voice",
};

const WHY: Record<string, string> = {
  authentication: "its key is missing or wrong",
  authorization: "its account may not use that model or voice",
  quota: "its credit is used up",
  rate_limit: "too many requests at once",
  connectivity: "it could not be reached",
  server: "a fault on its side",
  invalid_request: "it refused the request",
  content_filtered: "its content rules refused the words",
  application: "a fault in our code",
  // The stand-in's own words for it (`CallReport.stand_in_why`).
  key: "its key is missing or wrong",
  busy: "no free connection",
  refused: "it refused the request",
  slow: "it took too long to start",
  error: "a fault on its side",
  lost: "its connection dropped",
};

const RECORDING: Record<CallEnding["recording"], string> = {
  kept: "Kept",
  on_its_way: "On its way",
  none: "None",
};

function because(words: string, why: string | null): string {
  return why === null ? words : `${words}: ${lookup(WHY, why) ?? "reason not known"}`;
}

function rowsOf(ending: CallEnding): { label: string; value: string }[] {
  const rows: { label: string; value: string }[] = [];
  if (ending.failed_part) {
    rows.push({
      label: "What failed",
      value: because(PART[ending.failed_part], ending.failure_category ?? ""),
    });
  }
  if (ending.broke) {
    rows.push({
      label: "What failed",
      value:
        ending.broke === "setup_timeout"
          ? "Our call service could not connect everything in time"
          : `Our own call service (${ending.broke})`,
    });
  }
  if (ending.stood_in !== null) {
    rows.push({
      label: "Backup voice",
      value: because("Spoke part of this call. The agent's own voice failed", ending.stood_in),
    });
  }
  if (ending.agent_spoke === false) rows.push({ label: "Agent", value: "Never spoke" });
  if (ending.before_our_loop_s !== null) {
    rows.push({ label: "Wait before our call service", value: `${ending.before_our_loop_s} s` });
  }
  rows.push({ label: "Recording", value: RECORDING[ending.recording] });
  if (ending.not_charged) rows.push({ label: "Charge to the client", value: "None, because it failed" });
  return rows;
}

export function CallEndingCard({ ending }: { ending: CallEnding }) {
  const look = useLook();
  return (
    <Section title={ENDING_TITLE} panel={Boolean(look)}>
      <p className="text-body text-ink [overflow-wrap:anywhere]">
        {lookup(HOW, ending.how) ?? (ending.how ? `Code: ${ending.how}` : "Not known.")}
      </p>
      <dl className="mt-3 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-meta">
        {rowsOf(ending).map((row) => (
          <div key={`${row.label}:${row.value}`} className="contents">
            <dt className="text-ink-muted">{row.label}</dt>
            <dd className="text-ink [overflow-wrap:anywhere]">{row.value}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}
