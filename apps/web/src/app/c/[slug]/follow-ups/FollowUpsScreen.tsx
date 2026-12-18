"use client";

import Link from "next/link";

import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { STATE_DOT, StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, RestrictionNote, Skeleton, formatCount } from "@/components/ui";
import { useFollowUps, type FollowUpSummaryOut } from "@/lib/api/followUps";
import { useMe, useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { lookup } from "@/lib/lookup";

import { STATUS_TONES, STATUS_WORDS } from "./followUpCopy";
import { NewFollowUpButton, Starters } from "./Starters";
import { wordsFor } from "@/lib/plainWords";

/**
 * FOLLOW-UPS (D-940).
 *
 * PRIMARY JOB: see which Follow-ups are on and how many leads each is taking through, and
 * start a new one.
 *
 * - "New Follow-up" opens Pip with the request written; Pip builds it from a sentence.
 *   There is no builder here (founder decision 3).
 * - The ready-made ones sit under the list as buttons; choosing one makes a draft and
 *   opens it, so nothing calls anybody until the owner publishes.
 * - Loading, failure and empty are three states; "No Follow-ups yet" is said only from a
 *   list the server sent.
 */
export function FollowUpsScreen() {
  const { session, href } = useClientRealm();
  const slug = session.orgSlug;
  const me = useMe(session);
  const list = useFollowUps(session);
  const write = useWriteAccess(session, "leads:dispatch", "change Follow-ups");
  const rows = list.data?.items;

  useCopilotSurface({
    route: "/c/{slug}/follow-ups",
    title: "Follow-ups",
    realm: "client",
    fields: [],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: rows ? "the Follow-ups below have loaded" : list.error ? "the list failed to load" : "still loading",
      },
      ...(rows
        ? [
            {
              key: "follow_ups",
              label: "Follow-ups",
              value:
                rows.map((row) => `${row.name} (${lookup(STATUS_WORDS, row.status) ?? row.status})`).join("; ") ||
                "none",
            },
          ]
        : []),
      { key: "can_change", label: "Can this person change them?", value: write.allowed ? "yes" : "no" },
    ],
    // Nothing to fill: Pip changes a Follow-up through its own tools, not this screen.
    apply: () => {},
  });

  const refused = me.data !== undefined && !me.data.permissions.includes("leads:read");
  if (refused) {
    return (
      <Panel>
        <RestrictionNote reason="Only people who can see leads can see Follow-ups." />
      </Panel>
    );
  }

  const columns: DataColumn<FollowUpSummaryOut>[] = [
    {
      id: "name",
      header: "Follow-up",
      sort: { value: (row) => row.name },
      cell: (row) => (
        <div className="min-w-0">
          <Link
            href={href(`/c/${slug}/follow-ups/${row.id}`)}
            className="font-semibold text-ink underline-offset-2 after:absolute after:inset-0 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          >
            {row.name}
          </Link>
          <p className="text-meta text-ink-muted sm:hidden">{row.starts_when}</p>
        </div>
      ),
    },
    {
      id: "trigger",
      header: "Starts when",
      hideBelow: "sm",
      cell: (row) => <span className="text-ink-muted">{row.starts_when}</span>,
    },
    {
      id: "status",
      header: "Status",
      flash: (row) => row.status,
      cell: (row) => (
        <span className="inline-flex flex-col items-end gap-0.5 sm:items-start">
          <StatusPill tone={lookup(STATUS_TONES, row.status) ?? "neutral"} dot={row.status === "draft" ? STATE_DOT.draft : undefined}>
            {wordsFor(STATUS_WORDS, row.status)}
          </StatusPill>
          {row.has_unpublished_changes && row.status !== "draft" && (
            <span className="text-meta text-warn">Changes not published</span>
          )}
        </span>
      ),
    },
    {
      id: "running",
      header: "Running now",
      align: "right",
      sort: { value: (row) => row.counts.running + row.counts.waiting, kind: "number" },
      cell: (row) => (
        <span className="tabular-nums text-ink">{formatCount(row.counts.running + row.counts.waiting)}</span>
      ),
    },
    {
      id: "goal",
      header: "Reached goal, 30 days",
      align: "right",
      sort: { value: (row) => row.counts.goal_30d, kind: "number" },
      cell: (row) => <span className="tabular-nums text-ink">{formatCount(row.counts.goal_30d)}</span>,
    },
  ];

  const on = (rows ?? []).filter((row) => row.status === "live").length;
  const running = (rows ?? []).reduce((sum, row) => sum + row.counts.running + row.counts.waiting, 0);
  const reached = (rows ?? []).reduce((sum, row) => sum + row.counts.goal_30d, 0);

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            Steps each lead goes through on its own: calls, waits, messages.
            {rows?.length ? (
              <>
                {" "}
                <b>{formatCount(on)} on</b>, {formatCount(running)} running now, {formatCount(reached)} reached the goal in 30 days.
              </>
            ) : null}
          </>
        }
        actions={write.allowed ? <NewFollowUpButton /> : undefined}
      />

      <Panel className="empty:hidden">
        <RestrictionNote reason={write.reason} />
      </Panel>

      {list.error && (
        <Panel>
          <ProblemNotice what="Your Follow-ups did not load." error={list.error} onRetry={() => void list.refetch()} />
        </Panel>
      )}
      {list.isLoading ? (
        <Panel>
          <Skeleton rows={4} label="Loading your Follow-ups" />
        </Panel>
      ) : !rows ? null : rows.length ? (
        <Section panel title="Your Follow-ups">
          <DataTable label="Your Follow-ups" rows={rows} columns={columns} getRowId={(row) => row.id} />
        </Section>
      ) : (
        <EmptyState
          message="No Follow-ups yet."
          hint={write.allowed ? "Pick a ready-made one below, or describe your own to Pip." : undefined}
        />
      )}

      {write.allowed && rows && (
        <Starters session={session} href={href} taken={new Set(rows.flatMap((row) => (row.starter ? [row.starter] : [])))} />
      )}
    </PageStack>
  );
}
