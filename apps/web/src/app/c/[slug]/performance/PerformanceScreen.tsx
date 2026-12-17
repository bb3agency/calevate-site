"use client";

import { useState } from "react";

import { ActivityHeatmap } from "@/components/arc/activity-heatmap";
import { BrushChart } from "@/components/arc/brush-chart";
import { DateRangePicker, type DateRange } from "@/components/arc/calendar";
import {
  addDays,
  compareDates,
  daysBetween,
  formatDateShort,
  formatDateRange,
  isISODate,
  todayIST,
} from "@/components/arc/ist-dates";
import { Ridgeline } from "@/components/arc/ridgeline";
import { StatsBand } from "@/components/arc/stats-band";
import { useAgentColour } from "@/components/console/agentMark";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { SegmentedControl } from "@/components/interior/segmented-control";
import {
  FIELD_LABEL,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  ToggleSwitch,
  formatCount,
} from "@/components/ui";
import {
  useActivityHeatmap,
  useActivityTimeline,
  useAnalyticsStats,
  useCallDurations,
  type AnalyticsRange,
} from "@/lib/api/analytics";
import { useMe } from "@/lib/api/hooks";
import { usePerformance } from "@/lib/api/performance";
import { useClientSession } from "@/lib/api/session";
import { callersWord, useAccountCapabilities } from "@/lib/businessCapabilities";
import { endingLabel } from "@/lib/callReview";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";

import { istDayLabel, metricLabel, statItems } from "../analyticsFigures";
import { chartError } from "../ChartRetry";
import { CallGroupsTable, PeriodTable } from "./Breakdowns";
import { PerformanceFilters, isNarrowed, type Narrowing } from "./Filters";
import { LastHour } from "./LastHour";
import { QualityWeeks } from "./QualityWeeks";
import { ReplySpeed } from "./ReplySpeed";
import {
  DURATIONS_NOTE,
  MOST_CALLS_UNDER,
  TYPICAL_LENGTH,
  FUNNEL_NOTE,
  Funnel,
  HEATMAP_NOTE,
  OUTCOMES_NOTE,
  Outcomes,
  Updating,
  durationAxisEnd,
  durationRows,
} from "./PerformanceCharts";
import { PERFORMANCE_COPY as COPY, funnelTitle, periodHeadline } from "./copy";

/**
 * How the agents are doing over a range of IST days the owner picks (SURFACES §2).
 *
 * Every figure is the server's. The range drives the analytics reads (`days` ending on
 * `to`, D-869), and so do the funnel and the outcome list from `/v1/performance`, which
 * takes the same `days`, `to` and test-call switch.
 *
 * The activity timeline reads a longer stretch than the range (at least 90 days) so the
 * brush has context, and opens on the chosen range.
 */

const MAX_DAYS = 366;
const TIMELINE_MIN_DAYS = 90;

/** Two panels side by side once each has about 500px; the shorter one fills its row. */
const PAIR = "grid grid-cols-1 gap-(--panel-gap) @5xl:grid-cols-2";
/** A `Section panel` whose body runs to the panel's foot, so a shorter one beside a taller one can
 *  stand its last line on the shared foot (`mt-auto`) instead of leaving the foot empty. */
const FILL = "flex flex-col [&>section]:flex [&>section]:flex-1 [&>section]:flex-col [&>section>div:last-child]:flex-1";

function defaultRange(): DateRange {
  const today = todayIST();
  return { start: addDays(today, -29), end: today };
}

/** A picked range, cut to the last `MAX_DAYS` days of it: the reads cover at most that
 *  many, and the page must not name dates its figures do not include. */
export function clampRange(next: DateRange): DateRange {
  if (daysBetween(next.start, next.end) <= MAX_DAYS) return next;
  return { start: addDays(next.end, -(MAX_DAYS - 1)), end: next.end };
}

export function PerformanceScreen() {
  const session = useClientSession();
  const me = useMe(session);
  const caps = useAccountCapabilities();
  const callers = callersWord(caps, "customers");
  const [range, setRange] = useState<DateRange>(defaultRange);
  const [testCalls, setTestCalls] = useState(false);
  const [heatmapMetric, setHeatmapMetric] = useState<"calls" | "leads">("calls");
  const [groupBy, setGroupBy] = useState<"agent" | "outcome">("agent");
  const [narrow, setNarrow] = useState<Narrowing>({});
  const narrowed = isNarrowed(narrow);
  const agentColour = useAgentColour();

  const today = todayIST();
  const days = Math.min(MAX_DAYS, daysBetween(range.start, range.end));
  const window: AnalyticsRange = { days, to: range.end, testCalls, ...narrow };

  const stats = useAnalyticsStats(session, window);
  const heatmap = useActivityHeatmap(session, { ...window, metric: heatmapMetric });
  const durations = useCallDurations(session, { ...window, groupBy, binSeconds: 30 });
  const timelineDays = Math.min(MAX_DAYS, Math.max(days, TIMELINE_MIN_DAYS));
  const timeline = useActivityTimeline(session, { ...window, days: timelineDays });
  const perf = usePerformance(session, days, { to: range.end, testCalls });
  // A stretch with no calls at all is the chart's empty state, not a flat line to drag along.
  const drawnDays = timeline.data && timeline.data.calls > 0 ? timeline.data.days : [];

  const refused = me.data !== undefined && !me.data.permissions.includes("calls:read");
  const rangeWords = formatDateRange(range.start, range.end);

  useCopilotSurface({
    route: "/c/{slug}/performance",
    title: "How your agent is doing",
    realm: "client",
    saves: "view",
    fields: [
      { id: "performance-from", label: "First day of the period (IST)", type: "date", value: range.start },
      { id: "performance-to", label: "Last day of the period (IST)", type: "date", value: range.end },
      { id: "performance-test-calls", label: "Include your own test calls", type: "bool", value: testCalls ? "true" : "false" },
    ],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: refused
          ? "a refusal — this session may not read call records, so no figure is shown"
          : stats.data
            ? "the figures below have loaded"
            : stats.error
              ? "the figures failed to load"
              : "still loading",
      },
      { key: "period", label: "Period the figures cover (IST)", value: rangeWords },
      {
        key: "narrowed",
        label: "Narrowed by agent, campaign or line, or direction",
        value: narrowed
          ? "yes; the funnel and how calls ended still count every call"
          : "no, every call",
      },
      ...(stats.data
        ? stats.data.metrics.map((metric) => ({
            key: `stat_${metric.key}`,
            label: `${metricLabel(metric.key, caps)} (this period, then the period before)`,
            value: `${metric.value ?? "nothing to measure"}; before: ${metric.previous ?? "nothing to measure"}`,
          }))
        : []),
      ...(perf.data
        ? [
            { key: "calls", label: "Calls in the period", value: String(perf.data.funnel.calls) },
            { key: "connected", label: "Of those, answered", value: String(perf.data.funnel.connected) },
            { key: "qualified", label: "Leads interested (lead-level, not call-level)", value: String(perf.data.funnel.qualified) },
            {
              key: "outcomes",
              label: "How calls ended",
              value:
                Object.entries(perf.data.outcomes)
                  .map(([outcome, count]) => `${endingLabel(outcome)}: ${count}`)
                  .join(", ") || "nothing recorded",
            },
          ]
        : []),
    ],
    apply: (items) => {
      let start = range.start;
      let end = range.end;
      for (const item of items) {
        const wanted = asText(item.value);
        if (item.field_id === "performance-from" && isISODate(wanted)) start = wanted;
        if (item.field_id === "performance-to" && isISODate(wanted)) end = wanted;
        if (item.field_id === "performance-test-calls") setTestCalls(wanted === "true");
      }
      if (compareDates(end, today) > 0) end = today;
      if (compareDates(start, end) <= 0 && daysBetween(start, end) <= MAX_DAYS) setRange({ start, end });
    },
  });

  if (refused) {
    return (
      <Panel>
        <RestrictionNote reason={COPY.refused} />
      </Panel>
    );
  }

  const busy = [stats, perf, timeline, heatmap, durations].some((read) => read.isFetching && read.data !== undefined);
  const glance = stats.data
    ? statItems(
        stats.data,
        ["calls", "answer_rate_pct", "leads", "interested_rate_pct", "avg_duration_s", "spent_inr"],
        { context: `vs the previous ${formatCount(stats.data.window.days)} days`, caps },
      )
    : [];
  const [calls, answered, leads] = stats.data
    ? statItems(stats.data, ["calls", "answer_rate_pct", "leads"], { context: "", caps })
    : [];

  return (
    <>
      <PageTop
        status={<Updating busy={busy} />}
        summary={
          <>
            {periodHeadline(rangeWords)}
            {calls && calls.value !== "—" ? (
              <>
                {" "}
                <b>
                  {calls.value} {calls.value === "1" ? "call" : "calls"}
                </b>
                {answered && answered.value !== "—" ? (
                  <>
                    , <b>{answered.value}</b> answered
                  </>
                ) : null}
                {leads && leads.value !== "—" ? (
                  <>
                    , <b>{leads.value}</b> {leads.label.toLowerCase()}
                  </>
                ) : null}
                .
              </>
            ) : null}
          </>
        }
      />
      <PageStack>
        <Panel>
          {/* The switch shares the label's line, opposite it: at the end of the filter row it was
              left alone on a line of its own wherever the row wrapped. The picker keeps "Dates" as
              its accessible name; the words on screen are this line's. */}
          <div className="flex items-center justify-between gap-3">
            <span aria-hidden className={FIELD_LABEL}>
              {COPY.dates}
            </span>
            <ToggleSwitch label={COPY.testCalls} checked={testCalls} onChange={setTestCalls} />
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <DateRangePicker
              label={COPY.dates}
              hideLabel
              value={range}
              onChange={(next) => setRange(next ? clampRange(next) : defaultRange())}
              max={today}
              min={addDays(today, -(MAX_DAYS * 2))}
              className="w-full sm:w-72"
            />
            <PerformanceFilters session={session} value={narrow} onChange={setNarrow} />
          </div>
        </Panel>

        <LastHour session={session} range={window} />

        <Panel className="space-y-4">
          {/* A failed refresh keeps the figures it had, under the notice. */}
          {stats.error ? <ProblemNotice error={stats.error} onRetry={() => void stats.refetch()} /> : null}
          {!stats.data ? (
            stats.error ? null :
            <Skeleton rows={2} label={COPY.loadingFigures} />
          ) : glance.length === 0 ? (
            // No figure to show is said, not left as an empty white box.
            <section aria-label={COPY.glance}>
              <p className="text-body text-ink-muted">{COPY.activityEmpty}</p>
            </section>
          ) : (
            <StatsBand label={COPY.glance} items={glance} />
          )}
          {stats.data?.spend_withheld === "narrowed" || stats.data?.spend_withheld === "one_agent" ? (
            <p className="text-meta text-ink-muted">{COPY.spendNarrowed}</p>
          ) : null}
        </Panel>

        <Section panel title={COPY.activityTitle} info={COPY.activityTip}>
          <BrushChart
            // A new range, or the data arriving, opens a new window on the chosen days; the
            // brush keeps its selection in state from its first render.
            key={`${range.end}:${timelineDays}:${days}:${drawnDays.length}`}
            title="Calls each day"
            description="India time"
            seriesLabel="Calls"
            // The year only when the stretch crosses one, where "24 Oct" would name two days.
            labels={drawnDays.map((day) =>
              drawnDays[0]?.ist_date.slice(0, 4) === drawnDays[drawnDays.length - 1]?.ist_date.slice(0, 4)
                ? istDayLabel(day.ist_date)
                : formatDateShort(day.ist_date),
            )}
            values={drawnDays.map((day) => day.calls)}
            defaultRange={
              drawnDays.length > 1
                ? [Math.max(0, drawnDays.length - days), drawnDays.length - 1]
                : undefined
            }
            // Not arrived and not failed is still waiting (a paused query offline included), never "no calls".
            loading={!timeline.data && !timeline.error}
            error={chartError(timeline.error, COPY.activityError, () => void timeline.refetch())}
            empty={COPY.activityEmpty}
          />
        </Section>

        <div className="@container flex flex-col gap-3">
          {narrowed ? <p className="text-body text-ink-muted">{COPY.everyCallBelow}</p> : null}
          <div className={PAIR}>
            <Section panel title={funnelTitle(callers)} info={FUNNEL_NOTE} className={FILL}>
              <PerformancePanel perf={perf} kind="funnel" period={rangeWords} />
            </Section>
            <Section panel title={COPY.outcomesTitle} info={OUTCOMES_NOTE}>
              <PerformancePanel perf={perf} kind="outcomes" period={rangeWords} />
            </Section>
          </div>
        </div>

        <div className="@container">
          <div className={PAIR}>
            <PeriodTable range={window} />

            {/* Together as tall as the table beside them. */}
            <div className="flex min-w-0 flex-col gap-(--panel-gap)">
              <Section
                panel
                title={COPY.busyTitle}
                info={HEATMAP_NOTE}
                action={
                  <SegmentedControl
                    label={COPY.busyShow}
                    value={heatmapMetric}
                    onValueChange={(next) => setHeatmapMetric(next === "leads" ? "leads" : "calls")}
                    options={[
                      { value: "calls", label: COPY.busyCalls },
                      { value: "leads", label: COPY.busyLeads },
                    ]}
                  />
                }
              >
                <ActivityHeatmap
                  title={heatmapMetric === "calls" ? "Calls by day and hour" : "New leads by day and hour"}
                  hideTitle
                  description={`${rangeWords}, India time`}
                  unit={heatmapMetric === "calls" ? "calls" : "leads"}
                  // The server numbers weekdays 1 (Monday) to 7; the chart counts from 0.
                  cells={heatmap.data ? heatmap.data.cells.map((cell) => ({ weekday: cell.weekday - 1, hour: cell.hour, count: cell.count })) : []}
                  loading={!heatmap.data && !heatmap.error}
                  error={chartError(heatmap.error, COPY.busyError, () => void heatmap.refetch())}
                  empty={heatmapMetric === "calls" ? "No calls in this period." : "No new leads in this period."}
                />
              </Section>

              <Section
                panel
                title={COPY.lengthTitle}
                info={DURATIONS_NOTE}
                action={
                  <SegmentedControl
                    label={COPY.lengthCompare}
                    value={groupBy}
                    onValueChange={(next) => setGroupBy(next === "outcome" ? "outcome" : "agent")}
                    options={[
                      { value: "agent", label: "Agent" },
                      { value: "outcome", label: "Outcome" },
                    ]}
                  />
                }
              >
                <Ridgeline
                  title={groupBy === "agent" ? "Call length by agent" : "Call length by outcome"}
                  hideTitle
                  description={
                    durations.data && durations.data.other_calls > 0
                      ? `${rangeWords}. ${formatCountOfCalls(durations.data.other_calls)} from other ${groupBy === "agent" ? "agents" : "outcomes"} are not shown.`
                      : rangeWords
                  }
                  series={durations.data ? durationRows(durations.data, agentColour) : []}
                  maxValue={durations.data ? durationAxisEnd(durations.data) : undefined}
                  labelColumn={groupBy === "agent" ? "Agent" : "Outcome"}
                  medianColumn={TYPICAL_LENGTH}
                  p90Column={MOST_CALLS_UNDER}
                  loading={!durations.data && !durations.error}
                  error={chartError(durations.error, COPY.lengthError, () => void durations.refetch())}
                  empty={COPY.lengthEmpty}
                />
              </Section>
            </div>
          </div>
        </div>

        <CallGroupsTable range={window} />

        {/* These two keep to their own weeks, whatever the dates above, so they stand last: the platform
            times calls per week (D-944). */}
        <ReplySpeed session={session} />
        <QualityWeeks />
      </PageStack>
    </>
  );
}

function formatCountOfCalls(n: number): string {
  return `${formatCount(n)} ${n === 1 ? "call" : "calls"}`;
}

/** The two `/v1/performance` panels, with its own loading and failure arms. */
function PerformancePanel({
  perf,
  kind,
  period,
}: {
  perf: ReturnType<typeof usePerformance>;
  kind: "funnel" | "outcomes";
  /** The chosen dates in words: the range can end before today, so "Last 30 days" would be wrong. */
  period: string;
}) {
  if (perf.error && !perf.data) {
    return <ProblemNotice error={perf.error} onRetry={() => void perf.refetch()} />;
  }
  if (!perf.data) return <Skeleton rows={3} />;
  return kind === "funnel" ? (
    <div className="flex h-full flex-col gap-3">
      <Funnel funnel={perf.data.funnel} period={period} />
      {perf.data.funnel.calls > 0 ? (
        <p className="mt-auto border-t border-line pt-3 text-meta text-ink-muted">
          {formatCount(perf.data.inbound)} incoming, {formatCount(perf.data.outbound)} outgoing
        </p>
      ) : null}
    </div>
  ) : (
    <div className="space-y-3">
      <Outcomes outcomes={perf.data.outcomes} period={period} />
    </div>
  );
}
