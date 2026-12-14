"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { ActionRows } from "@/components/console/actionRow";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { SegmentedControl } from "@/components/interior/segmented-control";
import { ProblemNotice, RestrictionNote, SECONDARY_BUTTON, Skeleton, formatCount, formatCountOf } from "@/components/ui";
import { useAttention, type AttentionKind } from "@/lib/api/attention";
import { useStageLabel } from "@/lib/api/leadStages";
import { useMe, useWriteAccess } from "@/lib/api/hooks";
import { BELL_ROWS, unseenAttention, useMarkNotificationsSeen, useNotifications } from "@/lib/api/notifications";
import { useClientRealm } from "@/lib/api/session";
import { lookup } from "@/lib/lookup";

import { useAttentionCopilot } from "./copilot";
import { KIND_COPY, Row, byUrgency, kindLabel } from "./rows";
import { ATTENTION } from "../_ui/copy";

const ALL = "all";

/**
 * The "needs attention" queue (SURFACES §2b): everything the platform stopped on purpose
 * (compliance gate, DNC, review), listed with the reason and the fix, so none of it
 * happens silently.
 *
 * - The empty state requires the server to have SAID zero (`total === 0`). With no data
 *   there is no list, only the refusal: "nothing needs you" and "we could not read your
 *   queue" are opposite facts.
 * - The list is capped (50, newest first) and the counts are not, so the filter counts and
 *   the shortfall line come from `counts`/`total`, never from the rows.
 */
export default function AttentionPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = use(params);
  // `href` keeps the D-22 operator session across in-realm links (session.tsx).
  const { session, href } = useClientRealm();
  const queue = useAttention(session);
  const stageLabel = useStageLabel();
  const me = useMe(session);
  const [chosen, setFilter] = useState<string>(ALL);

  /**
   * `GET /v1/attention` requires `leads:read` — staff work this queue, so it is
   * deliberately NOT gated on an owner permission (crm/routes.py says so at the
   * decorator). Read off `/v1/me` all the same: a session that lacks it should be told,
   * once and quietly, rather than shown a red alert that reads like an outage.
   *
   * Nothing is refused while `/v1/me` is in flight, and nothing is refused if it failed —
   * we do not know, so the request goes out and the API's own answer renders.
   */
  const data = queue.data;
  const counts: Record<string, number> = data?.counts ?? {};
  const countOf = (kind: AttentionKind): number => lookup(counts, kind) ?? 0;
  const kinds = (Object.keys(KIND_COPY) as AttentionKind[]).filter((kind) => countOf(kind) > 0);
  // A kind whose last item was handled while it was chosen drops out of `kinds`, and with
  // it the control's option: back to everything, rather than an empty list nobody can leave.
  const filter = chosen === ALL || kinds.some((kind) => kind === chosen) ? chosen : ALL;
  useAttentionCopilot(queue, me, { value: filter, all: ALL, kinds, set: setFilter });

  // Opening the queue counts as seeing it, as closing the bell does: the sidebar badge
  // counts unseen problems, so it drops here. Marked through the newest problem on the
  // feed, so an announcement newer than it stays unread.
  const feed = useNotifications(session, BELL_ROWS);
  const markSeen = useMarkNotificationsSeen(session);
  const mayMark = useWriteAccess(session, "leads:write", "mark notifications read").allowed;
  // Nothing is marked until the feed has arrived: a failed read leaves the badge as it was.
  const unseen = feed.data ? unseenAttention(feed.data) : undefined;
  const newestUnseen = feed.data && unseen
    ? feed.data.items.find((item) => item.source === "attention")?.occurred_at
    : undefined;
  // A failed mark is not worth a toast on a page the owner opened to read: the badge simply
  // stays, as it does when the bell's own mark fails.
  const { run: mark } = useActionFeedback(markSeen, { errorDisplay: "inline" });
  useEffect(() => {
    if (newestUnseen && mayMark) mark(newestUnseen);
  }, [newestUnseen, mayMark, mark]);

  const refused = me.data !== undefined && !me.data.permissions.includes("leads:read");
  if (refused) {
    return (
      <Panel>
        <RestrictionNote reason={ATTENTION.refused} />
      </Panel>
    );
  }

  // Most urgent first (calls going unanswered before a number we safely did not ring);
  // the server sends newest first, and newest-first is kept within one kind.
  const shown = data ? byUrgency(filter === ALL ? data.items : data.items.filter((item) => item.kind === filter)) : [];

  const unanswered = countOf("inbound_stopped");

  return (
    <>
      <PageTop
        summaryPending={queue.isLoading}
        summary={
          data && data.total > 0 ? (
            <>
              <b>{formatCountOf(data.total, "thing")}</b> {ATTENTION.waiting(data.total)}
              {unanswered > 0 ? (
                <>
                  , {unanswered < data.total ? <b>{formatCount(unanswered)} </b> : null}
                  {ATTENTION.unanswered}
                </>
              ) : null}
              . {ATTENTION.description}
            </>
          ) : undefined
        }
      />
      <PageStack>
        {queue.error && (
          <Panel>
            <ProblemNotice error={queue.error} onRetry={() => void queue.refetch()} />
          </Panel>
        )}

        {/* No data means no list: an empty panel under an error reads as "nothing needs you",
            the one sentence this screen must never say by accident. */}
        {!data ? (
          queue.isLoading ? (
            <Panel>
              <Skeleton rows={5} />
            </Panel>
          ) : null
        ) : data.total === 0 ? (
          <EmptyState
            illustration={<EmptySketch kind="attention" />}
            message={ATTENTION.empty}
            hint={ATTENTION.emptyHint}
            action={
              <Link href={href(`/c/${slug}`)} className={SECONDARY_BUTTON}>
                {ATTENTION.nextSteps}
              </Link>
            }
          />
        ) : (
          <Panel>
            {/* Counts come from the server's own tally (`counts`), never from the rows on screen:
                the list is capped, so counting rows would under-report exactly when it is busiest.
                A filter only when there is more than one kind to choose between (D-655). */}
            {kinds.length > 1 && (
              <div role="group" aria-label="Queue summary" className="mb-4">
                {/* SegmentedControl is its own scroll region; the edge shadow is the phone's cue
                    that more kinds sit past the edge, since its scrollbar is hidden. */}
                <SegmentedControl
                  label="Show"
                  value={filter}
                  onValueChange={setFilter}
                  className="scroll-shadow-x"
                  options={[
                    { value: ALL, label: "All", count: formatCount(data.total) },
                    ...kinds.map((kind) => ({ value: kind, label: kindLabel(kind, stageLabel), count: formatCount(countOf(kind)) })),
                  ]}
                />
              </div>
            )}
            {kinds.length === 1 && (
              <p role="group" aria-label="Queue summary" className="mb-4 text-meta text-ink-muted">
                {kindLabel(kinds[0], stageLabel)} <span className="font-semibold tabular-nums text-ink">{formatCount(countOf(kinds[0]))}</span>
              </p>
            )}
            <ActionRows>
              {shown.map((item) => (
                <Row key={`${item.kind}-${item.id}-${item.occurred_at}`} item={item} to={item.href ? href(`/c/${slug}${item.href}`) : null} />
              ))}
            </ActionRows>
            {/* The API sorts newest first before it slices, so the rows that fall off are the
                OLDEST; `total` is the server's count of the whole set, never `items.length`. */}
            {data.total > data.items.length && (
              <p className="mt-3 border-t border-line pt-3 text-meta text-ink-faint">
                {ATTENTION.more(formatCount(data.items.length), formatCount(data.total))}
              </p>
            )}
          </Panel>
        )}
      </PageStack>
    </>
  );
}
