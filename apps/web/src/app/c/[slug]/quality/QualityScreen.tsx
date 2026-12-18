"use client";

import { useState } from "react";

import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { SegmentedControl } from "@/components/interior/segmented-control";
import { RotateCw } from "lucide-react";

import { NoticeBox, ProblemNotice, SECONDARY_BUTTON, Skeleton } from "@/components/ui";
import { useQualityReports } from "@/lib/api/quality";
import { useClientSession } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";

import { QualityReport, VerdictPill, monthLabel } from "./QualityReport";
import { QUALITY_COPY as COPY } from "./copy";

/**
 * The monthly quality report, in-app (SURFACES §2 trust surfaces, D-15).
 *
 * The document already existed as `make qa-report` — a Markdown file somebody emails.
 * SURFACES §2 asks for it "rendered in-app, not just PDF", and the point of the surface
 * is that a client can check the claim we sell on ("we regression-test your agent before
 * every change") without asking us for a file.
 *
 * Three things this screen refuses to do, in the order the damage runs:
 *
 * 1. **Invent a clean run.** An account the harness has never run against gets the
 *    "not run yet" state, never a report of zero defects across zero scenarios. That
 *    sentence would be the most reassuring lie in the product, so the API sends nothing
 *    and this screen says nothing.
 * 2. **Print a percentage the numbers do not support.** `basis` travels with every
 *    measurement, and `renderMeasurement` prints the count alone below the floor — the
 *    same rule the emailed document follows, spelled once in `lib/api/quality.ts`.
 * 3. **Render a report under a failed read.** Loading is a skeleton and failure is a
 *    refusal (§52). "Nothing to report" and "we could not read your reports" point an
 *    owner in opposite directions and only one of them is true.
 *
 * The headline is the DEFECT count, not the pass rate — the report's own doctrine
 * (`scripts/qa_report.py`): the pass rate measures our offline stand-in extractor, the
 * defect count measures the promise we actually make.
 *
 * The page carries no `<h1>`: the shell prints the title from the nav list it renders
 * the sidebar from, so a heading here would be the same word twice and a second place
 * for it to be renamed.
 */
export function QualityScreen() {
  const session = useClientSession();
  const reports = useQualityReports(session);
  const [month, setMonth] = useState<string | null>(null);

  const all = reports.data ?? [];
  // The newest month unless the reader picked another. Kept as the as_of STRING rather
  // than an index so a refetch that adds this month's report cannot silently move the
  // selection to a different document under the reader.
  const shown = all.find((report) => report.as_of === month) ?? all[0];

  /*
   * THE QUALITY REPORT ON SHOW, DECLARED TO THE ASSISTANT (`lib/copilot/registry.ts`).
   *
   * WHICH MONTH is writable, and the options are the months the SERVER actually returned,
   * so the assistant cannot select a report this account does not have — a value outside
   * the list is dropped rather than written, exactly as `knowledge/page.tsx` drops an
   * agent id nobody has.
   *
   * Nothing on this screen is personal at all: the suite is a fixed set of recorded
   * scenarios and the report "contains nothing from any real call", which is the sentence
   * the screen opens with.
   */
  useCopilotSurface({
    route: "/c/{slug}/quality",
    title: "Quality report",
    realm: "client",
    saves: "view",
    fields: [
      {
        id: "quality-month",
        label: "Which report is on show",
        type: "select",
        value: shown?.as_of ?? "",
        options: all.map((report) => ({ value: report.as_of, label: report.as_of })),
        writable: all.length > 1,
      },
    ],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: shown
          ? "the report below has loaded"
          : reports.error || !reports.data
            ? "the reports failed to load — this is NOT evidence that the agent has never been tested"
            : reports.isLoading
              ? "still loading"
              : "loaded, and this account has no report yet",
      },
      { key: "reports_available", label: "Reports on file", value: String(all.length) },
      ...(shown
        ? [
            { key: "as_of", label: "Report month", value: shown.as_of },
            { key: "vertical", label: "Practice call set (trade)", value: shown.vertical },
            { key: "model", label: "Model tested", value: shown.model },
            { key: "scenarios_total", label: "Practice calls replayed", value: String(shown.scenarios_total) },
            { key: "defects", label: "Defects found", value: String(shown.defects) },
            { key: "red_team", label: "Deliberate attacks in the run", value: String(shown.red_team) },
            {
              key: "everything_captured",
              label: "Practice calls where every required detail was captured",
              value: `${shown.everything_captured.passed} of ${shown.everything_captured.total} (${shown.everything_captured.basis})`,
            },
            {
              key: "field_left_blank",
              label: "Practice calls where a required field was left blank",
              value: `${shown.field_left_blank.passed} of ${shown.field_left_blank.total} (${shown.field_left_blank.basis})`,
            },
            { key: "trend", label: "Is there enough history to state a trend?", value: shown.trend },
            { key: "known_limits", label: "Known limits listed", value: String((shown.known_limits ?? []).length) },
          ]
        : []),
    ],
    apply: (items) => {
      for (const item of items) {
        if (item.field_id !== "quality-month") continue;
        const wanted = asText(item.value);
        if (all.some((report) => report.as_of === wanted)) setMonth(wanted);
      }
    },
  });

  return (
    <>
      <PageTop
        status={shown ? <VerdictPill report={shown} /> : undefined}
        summary={
          <>
            {COPY.description}{" "}
            <InfoTip label="this report" className="-my-1">
              <p>{COPY.descriptionTip}</p>
            </InfoTip>
          </>
        }
        actions={
          shown && all.length > 1 ? (
            /* D-655: each month is a complete report and the reader picks one. */
            <SegmentedControl
              label={COPY.monthPicker}
              value={shown.as_of}
              onValueChange={setMonth}
              options={all.map((report) => ({
                value: report.as_of,
                label: monthLabel(report.as_of),
              }))}
            />
          ) : undefined
        }
      />
      <PageStack>
        {reports.isLoading ? (
          <Panel>
            <Skeleton rows={6} label={COPY.loading} />
          </Panel>
        ) : reports.error ? (
          /* Deliberately NOT the empty state. "No report yet" is a claim about the account,
             and a failed read is not evidence for it. */
          <Panel>
            <ProblemNotice
              what={COPY.failed}
              note={COPY.failedBody}
              error={reports.error}
              onRetry={() => void reports.refetch()}
            />
          </Panel>
        ) : !reports.data ? (
          /* A query TanStack has PAUSED (browser offline) has no error and no data either. */
          <Panel>
            <NoticeBox
              tone="warn"
              title={COPY.failed}
              action={
                <button type="button" onClick={() => void reports.refetch()} className={SECONDARY_BUTTON}>
                  <RotateCw aria-hidden className="h-4 w-4" />
                  {COPY.retry}
                </button>
              }
            >
              {COPY.failedBody}
            </NoticeBox>
          </Panel>
        ) : !shown ? (
          <EmptyState message={COPY.emptyTitle} hint={COPY.emptyBody} />
        ) : (
          /* Keyed by month so a switch replaces the report as a pane (`settings-enter`)
             rather than changing numbers under the reader. */
          <div key={shown.as_of} className="settings-enter flex min-w-0 flex-col gap-(--panel-gap)">
            <QualityReport report={shown} />
          </div>
        )}
      </PageStack>
    </>
  );
}
