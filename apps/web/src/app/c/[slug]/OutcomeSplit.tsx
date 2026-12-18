"use client";

import { BarChart } from "@/components/arc/bar-chart";
import { Panel } from "@/components/console/panel";
import { formatCount } from "@/components/ui";
import { OUTCOME_ORDER, endingLabel } from "@/lib/callReview";
import { callResult, type ResultFamily } from "@/lib/resultTone";

/** Full class names, so the build keeps them. */
const FILL: Record<ResultFamily, string> = {
  won: "bg-(--result-won)",
  interested: "bg-(--result-interested)",
  callback: "bg-(--result-callback)",
  lost: "bg-(--result-lost)",
  other: "bg-(--result-other)",
};

/**
 * The result colour of a call that ended with this key (`lib/resultTone`), as its chip has in
 * "Latest calls". A key that is not an outcome tag is a call status (`COALESCE(outcome_tag, status)`).
 */
export function outcomeFill(key: string): string {
  const tag = OUTCOME_ORDER.find((known) => known === key);
  const call: Parameters<typeof callResult>[0] = tag
    ? { status: "completed", outcome_tag: tag, summary_state: "ready" }
    : { status: key, outcome_tag: null, summary_state: "ready" };
  return FILL[callResult(call).family];
}

/**
 * HOW CALLS ENDED, last 7 days — the dashboard's split (founder, REDESIGN-2: one
 * calls-per-day chart and one outcome split). A ranked horizontal bar list, longest first,
 * each bar with its count at the tip, so it reads without a legend. The keys are the
 * server's tags (`call_back_booked`, `missed` …), named as the call log names them.
 */
export function OutcomeSplit({ split }: { split: Record<string, number> }) {
  const rows = Object.entries(split)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);
  return (
    <Panel>
      <BarChart
        title="How calls ended"
        heading={2}
        description="Last 7 days"
        orientation="horizontal"
        showValues
        labelColumn="Outcome"
        categories={rows.map(([outcome]) => endingLabel(outcome))}
        categoryFills={rows.map(([outcome]) => outcomeFill(outcome))}
        series={[
          { label: "Calls", values: rows.map(([, count]) => count), display: rows.map(([, count]) => formatCount(count)) },
        ]}
        empty="No outcomes recorded in the last 7 days yet."
      />
    </Panel>
  );
}
