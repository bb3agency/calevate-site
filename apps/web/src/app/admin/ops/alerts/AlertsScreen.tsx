"use client";

import { useId, useMemo, useState, type ReactNode } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { Drawer } from "@/components/console/drawer";
import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { Metric, MetricRow } from "@/components/console/metric";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { SegmentedControl } from "@/components/interior/segmented-control";
import {
  MonoValue,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatCount,
  formatCountOf,
  formatIST,
} from "@/components/ui";
import {
  DEFAULT_WINDOW_DAYS,
  SEVERITY_MEANINGS,
  SEVERITY_ORDER,
  WINDOW_CHOICES,
  openCounts,
  recopyTargetsOf,
  severityLabel,
  severityTone,
  useAlerts,
  useRecopyRecording,
  type AlertEpisode,
  type AlertReport,
  type RecopyTarget,
} from "@/lib/api/alerts";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";
import { lookup } from "@/lib/lookup";
import { StatusPill } from "@/components/console/statusPill";

/**
 * Everything the platform has raised an alarm about, and whether any of it is still
 * happening — the console half of `GET /v1/ops/alerts` (D-591). The inbox gets only the
 * loudest kind (`apps/api/core/alarm_severity.py`); this board gets all of it.
 *
 * It is a report, with one per-call action:
 *
 * - Nothing is derived. "Open" is the server's `cleared_at === null` and "emailed" is the
 *   transport's own `emailed`. Deriving the second from the severity would paint a `page`
 *   whose SMTP failed — the most important row on the screen — as delivered.
 * - The counts come from `open_by_severity`, computed over the whole table, so "is
 *   anything broken" cannot change with the row limit; a truncated list says so.
 * - There is no acknowledge, snooze or mute. Each would hide a row while its condition
 *   carries on. An episode ends only when the condition stops
 *   (`workers/alerts.sweep_alert_clears`); a code that is too loud is fixed in
 *   `alarm_severity.py`, in a reviewed diff.
 * - A recording alarm names calls, and its drawer can ask for each one's recording to be
 *   copied again (D-808, D-809). That changes no row here: the episode ends when the sweep
 *   stops finding the calls.
 *
 * `ops:manage` (superadmin only) is asked of `GET /v1/admin/me` and gates the READ: the
 * screen is one GET, so a refused session gets the reason instead of a 403 that reads
 * like an outage.
 */
export function AlertsScreen() {
  const [days, setDays] = useState(DEFAULT_WINDOW_DAYS);
  const access = useAdminAccess("ops:manage", "read the platform's alerts");
  const report = useAlerts(days, !access.refused);
  // Error before data: a failed poll keeps the last answer, and its "nothing is happening"
  // would stand beside the error as if it were current.
  const data = report.error ? undefined : report.data;

  /*
   * `platform_alerts` carries no tenant_id, and `detail`/`ids` are redacted at the write
   * with the alert email's own function (`core/alert_records.py`, hard rule 6), so nothing
   * here is attributable to a client or quotes a caller. The window is the one writable
   * field, refused against the four declared options rather than sent as a value the
   * endpoint would 422.
   */
  useCopilotSurface({
    route: "/admin/ops/alerts",
    title: "Alerts",
    realm: "admin",
    saves: "view",
    fields: [
      {
        id: "alerts-window-days",
        label: "Window (days)",
        type: "select",
        value: String(days),
        options: WINDOW_CHOICES.map((choice) => ({
          value: String(choice),
          label: `Last ${windowLabel(choice)}`,
        })),
      },
    ],
    facts: access.refused
      ? [
          {
            key: "alerts",
            label: "The alert board",
            value: "withheld — this admin account may not read it",
          },
        ]
      : data
        ? [
            {
              key: "open",
              label: "Alarms still happening, by how loud they are",
              value:
                openCounts(data)
                  .map((row) => `${severityLabel(row.severity)}: ${row.total}`)
                  .join(", ") || "none",
            },
            {
              key: "unmailed",
              label: "Emailed-tier alarms still open that never actually emailed",
              value: String(data.open_unmailed_pages),
            },
            {
              key: "codes",
              label: "Alarm codes still happening",
              value:
                data.episodes
                  .filter((episode) => episode.cleared_at === null)
                  .map((episode) => episode.code)
                  .join(", ") || "none",
            },
            {
              key: "complete",
              label: "Did every episode in the window fit on this page",
              value: data.complete ? "yes" : "no, the list is truncated",
            },
          ]
        : [
            {
              key: "alerts",
              label: "The alert board",
              value: report.error ? "could not be read" : "still loading",
            },
          ],
    apply: (items) => {
      const window = items.find((item) => item.field_id === "alerts-window-days");
      if (window === undefined) return;
      const chosen = Number(asText(window.value));
      if (WINDOW_CHOICES.includes(chosen)) setDays(chosen);
    },
  });

  const open = data ? openCounts(data) : [];
  const stillHappening = open.reduce((total, row) => total + row.total, 0);
  const emailedKind = open.find((row) => row.severity === "page")?.total ?? 0;
  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && !data && report.error == null}
        summary={
          <>
            {data ? (
              <>
                <b>
                  {formatCountOf(stillHappening, "alarm")} {stillHappening === 1 ? "is" : "are"} still happening
                </b>
                {stillHappening > 0 ? `, ${formatCount(emailedKind)} of the emailed kind` : ""}.{" "}
              </>
            ) : null}
            Each row is one condition. Only the loudest kind is emailed.{" "}
            <InfoTip label="How alarms are counted">
              <p>
                A row counts every time its condition happened, says when it started and when
                it was last seen, and stays open until it has been quiet for an hour.
              </p>
              <p>Everything that is not emailed is here and nowhere else, which is the point.</p>
            </InfoTip>
          </>
        }
        actions={
          access.refused ? undefined : (
            <SegmentedControl
              label="Window"
              value={String(days)}
              onValueChange={(value) => setDays(Number(value))}
              options={WINDOW_CHOICES.map((choice) => ({
                value: String(choice),
                // The control is labelled "Window"; without "Last" all four fit across a phone.
                label: windowLabel(choice),
              }))}
            />
          )
        }
      />

      {access.refused ? (
        // Instead of the board, never beside it: a window picker over a red box would
        // describe an outage where a permission is working as designed.
        <RestrictionNote reason={access.reason} />
      ) : (
        <>
          {/* The row that must never be quiet: an alarm loud enough to email that did not
              email means the one mechanism that tells the operator failed. */}
          {data !== undefined && data.open_unmailed_pages > 0 && (
            <Panel>
            <NoticeBox
              tone="stop"
              title="Some alarms that should have emailed did not"
            >
              <p>
                {formatCountOf(data.open_unmailed_pages, "alarm")} of the emailed kind{" "}
                {data.open_unmailed_pages === 1 ? "is" : "are"} still
                happening with no email sent. Check the rows marked &ldquo;not sent&rdquo; below
                and the alert mailbox.
              </p>
            </NoticeBox>
            </Panel>
          )}

          {/* §52: in flight gets a skeleton; failed is the refusal and nothing else. */}
          {report.error != null ? (
            <Panel>
              <ProblemNotice error={report.error} what="The platform's alerts could not be read." onRetry={() => void report.refetch()} />
            </Panel>
          ) : !data ? (
            <Panel>
              <Skeleton rows={6} label="Loading the platform's alerts" />
            </Panel>
          ) : (
            <Board report={data} />
          )}
        </>
      )}
    </PageStack>
  );
}

/** "7 days", and "1 day" rather than "1 days". */
function windowLabel(days: number): string {
  return `${formatCount(days)} ${days === 1 ? "day" : "days"}`;
}

const PARTIAL_NOTE =
  "More alarms happened in this window than fit on one page — the list below is the most recent and the loudest.";

/** The board, given a report that arrived — it cannot see `undefined`, so cannot claim from it. */
function Board({ report }: { report: AlertReport }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const counts = openCounts(report);
  const openTotal = counts.reduce((total, row) => total + row.total, 0);
  const opened = report.episodes.find((episode) => episode.id === openId);
  const columns = useMemo(() => COLUMNS(setOpenId), []);

  return (
    <>
      <Section
        panel
        title={
          <span className="inline-flex items-center gap-1">
            Still happening
            <InfoTip label="What each kind means">
              {SEVERITY_ORDER.map((severity) => (
                <p key={severity}>
                  <span className="font-semibold text-ink">{severityLabel(severity)}:</span>{" "}
                  {lookup(SEVERITY_MEANINGS, severity)}
                </p>
              ))}
            </InfoTip>
          </span>
        }
      >
        <MetricRow>
          {counts.map((row) => (
            <Metric
              key={row.severity}
              label={severityLabel(row.severity)}
              value={formatCount(row.total)}
              tone={
                row.total === 0
                  ? "default"
                  : row.severity === "page"
                    ? "danger"
                    : row.severity === "attention"
                      ? "warn"
                      : "default"
              }
            />
          ))}
        </MetricRow>
      </Section>

      {openTotal === 0 && report.episodes.length > 0 && (
        <Panel>
        <NoticeBox tone="ok" title="Nothing is happening right now">
          <p>Every alarm below has stopped. They are kept so you can see how often.</p>
        </NoticeBox>
        </Panel>
      )}

      {/* The window the SERVER answered for, not the one the control asked for. */}
      <Section panel title={`Alarms in the last ${windowLabel(report.window_days)}`}>
      {report.episodes.length === 0 ? (
        <div>
          <EmptyState
            message={
              <>
                No alarms in this window{" "}
                <InfoTip label="An empty board">
                  This is the platform&apos;s own record, so an empty board means the alarms did
                  not fire — not that nobody read them.
                </InfoTip>
              </>
            }
          />
        </div>
      ) : (
        <div>
          {!report.complete && (
            <p className="mb-3 text-meta text-warn">{PARTIAL_NOTE}</p>
          )}
          <DataTable
            rows={report.episodes}
            columns={columns}
            getRowId={episodeId}
            label={`Every alarm still happening, then every other alarm in the last ${windowLabel(report.window_days)}, loudest first`}
            partialNote={report.complete ? undefined : "Sorted within the alarms on this page only."}
          />
        </div>
      )}
      </Section>

      <Drawer
        open={opened !== undefined}
        onClose={() => setOpenId(null)}
        title={opened?.code ?? ""}
        description={opened ? `${severityLabel(opened.severity)} · ${openLine(opened)}` : undefined}
        initialFocus="container"
      >
        {opened && <EpisodeDetail episode={opened} />}
      </Drawer>
    </>
  );
}

function episodeId(episode: AlertEpisode): string {
  return episode.id;
}

function openLine(episode: AlertEpisode): string {
  return episode.cleared_at === null ? "still happening" : `stopped ${formatIST(episode.cleared_at)}`;
}

function SeverityPill({ severity }: { severity: string }) {
  return <StatusPill tone={severityTone(severity)}>{severityLabel(severity)}</StatusPill>;
}

/**
 * Three states, not two: "sent", "not sent" for an alarm that should have been, and "not
 * emailed" for a kind that was never going to be. Collapsing the last two would make every
 * ordinary `attention` row look like a delivery failure.
 */
function EmailState({ episode }: { episode: AlertEpisode }) {
  if (episode.emailed) return <span className="text-ink-muted">sent {formatIST(episode.emailed_at)}</span>;
  if (episode.severity === "page") return <span className="font-semibold text-danger">not sent</span>;
  return <span className="text-ink-muted">not emailed</span>;
}

/*
 * One target per row (UX-DOCTRINE §4): the alarm code is a button stretched over the row,
 * and it opens the detail. "Still happening" is a word beside the code rather than a row
 * colour, because colour alone is not a status a screen reader can hear. Below `sm` the
 * dropped columns' facts stack under the code.
 */
const COLUMNS = (open: (id: string) => void): DataColumn<AlertEpisode>[] => [
  {
    id: "alarm",
    header: "Alarm",
    cell: (episode) => (
      <div className="min-w-0">
        <button
          type="button"
          onClick={() => open(episode.id)}
          className="rounded-sm text-left after:absolute after:inset-0 after:content-[''] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
        >
          <MonoValue className="break-all text-ink">{episode.code}</MonoValue>
        </button>
        {/* Open episodes carry their severity's tone so the live ones stand out from the
            stopped history below them; a stopped one is plain muted text. */}
        {episode.cleared_at === null ? (
          <p className="mt-0.5">
            <StatusPill tone={severityTone(episode.severity)}>Still happening</StatusPill>
          </p>
        ) : (
          <p className="mt-0.5 text-meta text-ink-muted">{openLine(episode)}</p>
        )}
        <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta sm:hidden">
          <SeverityPill severity={episode.severity} />
          <span className="text-ink-muted">{formatCount(episode.occurrences)}×</span>
          <EmailState episode={episode} />
        </p>
      </div>
    ),
  },
  {
    id: "kind",
    header: "Kind",
    hideBelow: "sm",
    cell: (episode) => <SeverityPill severity={episode.severity} />,
  },
  {
    id: "times",
    header: "Times",
    align: "right",
    hideBelow: "sm",
    sort: { value: (episode) => episode.occurrences, kind: "number", first: "desc" },
    cell: (episode) => <span className="tabular-nums">{formatCount(episode.occurrences)}</span>,
  },
  {
    id: "last",
    header: "Last seen",
    hideBelow: "md",
    sort: { value: (episode) => episode.last_seen_at, kind: "time", first: "desc" },
    cell: (episode) => <span className="text-meta text-ink-muted">{formatIST(episode.last_seen_at)}</span>,
  },
  {
    id: "email",
    header: "Email",
    hideBelow: "sm",
    cell: (episode) => (
      <span className="text-meta">
        <EmailState episode={episode} />
      </span>
    ),
  },
];

function EpisodeDetail({ episode }: { episode: AlertEpisode }) {
  // `ids` is optional on the generated type (omitted when a call site passed none).
  const ids = Object.entries(episode.ids ?? {});
  const recopy = recopyTargetsOf(episode);
  return (
    <div className="space-y-4">
      <dl className="divide-y divide-line text-body">
        <DetailRow label="Kind" value={<SeverityPill severity={episode.severity} />} />
        <DetailRow
          label="Where"
          value={
            <>
              <MonoValue>{episode.stage}</MonoValue>
              <span className="ml-2 text-ink-muted">{episode.service}</span>
            </>
          }
        />
        <DetailRow label="Times" value={formatCount(episode.occurrences)} />
        <DetailRow label="Started" value={formatIST(episode.first_seen_at)} />
        <DetailRow label="Last seen" value={formatIST(episode.last_seen_at)} />
        <DetailRow label="Email" value={<EmailState episode={episode} />} />
        <DetailRow
          label="What happened"
          value={
            <>
              <span className="break-words">{episode.detail ?? "—"}</span>
              {ids.length > 0 && (
                <span className="mt-1 block break-words text-meta text-ink-muted">
                  {ids.map(([key, value]) => `${key}=${String(value)}`).join(" · ")}
                </span>
              )}
            </>
          }
        />
      </dl>
      {recopy.length > 0 && <RecopyActions targets={recopy} />}
    </div>
  );
}

/**
 * The one action on this board (D-808): a recording alarm names calls, and each call's copy
 * can be asked for again, one button per call because the calls can belong to different
 * clients and each answer is about one call (D-809). The hourly sweep already re-copies every
 * missing call on its own; this is for an operator who has fixed the cause and will not wait
 * for the next hour.
 */
function RecopyActions({ targets }: { targets: RecopyTarget[] }) {
  const headingId = useId();
  const one = targets.length === 1;
  return (
    <section aria-labelledby={headingId} className="space-y-2 border-t border-line pt-4">
      <h3 id={headingId} className="text-body font-semibold text-ink">
        {one ? "Recording of this call" : `Recordings of ${formatCount(targets.length)} calls`}
      </h3>
      <p className="text-meta text-ink-muted">
        {one
          ? "Every hourly check asks for this call's recording again by itself. Copy it now if you have fixed what stopped it."
          : "Every hourly check asks for these recordings again by itself, the soonest to be deleted first. Copy one now if you have fixed what stopped it."}
      </p>
      <ul className="divide-y divide-line">
        {targets.map((target) => (
          <RecopyRow key={`${target.tenantId}/${target.callId}`} target={target} />
        ))}
      </ul>
    </section>
  );
}

/**
 * One call's re-copy. The answer is the server's sentence, printed under the button, because
 * a refusal (already held, erased, deleted on the platform) is information, not a failure.
 */
function RecopyRow({ target }: { target: RecopyTarget }) {
  const recopy = useRecopyRecording();
  const recopyFeedback = useActionFeedback(recopy, { errorDisplay: "inline" });
  const callLabelId = useId();
  const answer = recopy.data;
  return (
    <li className="space-y-2 py-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span id={callLabelId} className="min-w-0 break-all text-meta">
          <span className="text-ink-muted">Call </span>
          <MonoValue className="[overflow-wrap:anywhere]">{target.callId}</MonoValue>
        </span>
        <ActionButton
          variant="secondary-sm"
          status={recopyFeedback.status}
          aria-describedby={callLabelId}
          pendingLabel="Asking…"
          successLabel="Asked"
          onClick={() => recopyFeedback.run(target)}
        >
          Copy recording again
        </ActionButton>
      </div>
      {answer && (
        <div role="status">
          <NoticeBox tone={answer.queued ? "ok" : "neutral"}>{answer.note}</NoticeBox>
        </div>
      )}
      {recopy.error && (
        <WriteFailure
          error={recopy.error}
          onRetry={() => recopyFeedback.run(target)}
          actionLabel="Copy recording again"
        />
      )}
    </li>
  );
}

function DetailRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-1 py-2.5 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-3">
      <dt className="text-meta text-ink-muted">{label}</dt>
      <dd className="min-w-0 text-ink">{value}</dd>
    </div>
  );
}
