"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { LIST_HEAD, StatusPill } from "@/components/admin/kit";
import { NoticeBox, ProblemNotice, SECONDARY_BUTTON_SM, Skeleton, formatIST } from "@/components/ui";
import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { planLabel, useHeldTenants } from "@/lib/api/admin";
import {
  WAIT_BREACH_HOURS,
  holdRule,
  hoursWaiting,
  waitBand,
  waitedFor,
  type HeldTenant,
} from "@/lib/api/holds";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

/**
 * THE OPS WORK QUEUE: accounts that cannot dial until someone here acts, oldest first.
 *
 * Subscriber KYC holds tenants, and without this queue an operator found a held account
 * when the client emailed to ask why nothing
 * worked, which is worst for the accounts that never complain and simply churn.
 *
 * - **The wait is the headline**, as a banded DURATION, never a date to subtract.
 * - **Every row ends in a control**: each rule names the screen that clears it, deduped by
 *   destination, and a rule this build does not know still sends the operator somewhere real.
 * - **Empty is the GOOD state**, and is said only when the server answered. A failed or
 *   PAUSED read (TanStack parks a query while the browser is offline: `isLoading` false,
 *   `error` null) gets its own branch: "nobody is waiting" is a claim about the world.
 *
 * The server's order is kept (oldest signup first is triage). Hard rule 6 is a property of
 * the payload: no phone, no document reference, no reviewer prose — and nothing here
 * fetches any of it back.
 */
export function HoldsScreen() {
  const queue = useHeldTenants();
  const rows = queue.data ?? [];
  // One clock for the whole render, so rows cannot land in different bands.
  const now = Date.now();
  const breaching = rows.filter((row) => hoursWaiting(row.signed_up_at, now) >= WAIT_BREACH_HOURS);

  /*
   * DEPTH AND AGE, NOT THE ROSTER: every row names a business that cannot dial, so counts go
   * and names do not. The longest wait is a DURATION from the same `now` as the rows.
   */
  useCopilotSurface({
    route: "/admin/holds",
    title: "Waiting on us",
    realm: "admin",
    fields: [],
    facts: queue.data
      ? [
          { key: "waiting", label: "Accounts waiting on a human", value: String(rows.length) },
          {
            key: "breaching",
            label: `Waiting longer than ${WAIT_BREACH_HOURS / 24} days`,
            value: String(breaching.length),
          },
          {
            key: "longest_wait",
            label: "Longest anyone has waited",
            value: rows.length === 0 ? "nobody is waiting" : waitedFor(longestWait(rows), now),
          },
          {
            key: "rules",
            label: "Which gates are holding accounts",
            value:
              [...new Set(rows.flatMap((row) => row.holds))]
                .map((rule) => holdRule(rule)?.label ?? rule)
                .sort()
                .join(", ") || "none",
          },
        ]
      : [
          {
            key: "queue",
            label: "The hold queue",
            value: queue.error ? "could not be read" : "still loading",
          },
        ],
    apply: noFill,
  });

  const answered = !queue.isLoading && !queue.error && queue.data !== undefined;

  return (
    <PageStack>
      {/* The count an operator carries away, "how many, and is anything rotting", derived from
          the rows rather than read off the first one, so it holds if the order ever changes. */}
      <PageTop
        summaryPending={queue.isLoading}
        status={
          answered && breaching.length > 0 ? (
            <StatusPill tone="stop">{breaching.length} waiting over a week</StatusPill>
          ) : undefined
        }
        summary={
          queue.isLoading ? undefined : (
          <>
            {answered && rows.length > 0 ? (
              <>
                <b>
                  {rows.length} {rows.length === 1 ? "account" : "accounts"} waiting
                </b>
                . Longest wait: <b>{waitedFor(longestWait(rows), now)}</b>.{" "}
              </>
            ) : null}
            Accounts that cannot dial until we act. Oldest first.{" "}
            <InfoTip label="About this queue">
              Read-only: every decision is made on the account&apos;s own screen. A row leaves this list when the gate that held it is cleared — the
              list is built from the same predicates that refuse the client&apos;s dial and
              launch, so it cannot say an account is clear while the client is staring at a
              refusal.
            </InfoTip>
          </>
          )
        }
      />

      <Panel>
        {queue.isLoading ? (
          <Skeleton rows={4} />
        ) : queue.error ? (
          <ProblemNotice
            error={queue.error}
            what="The queue could not be read, so we cannot say whether anyone is waiting."
            note="This is not an empty queue."
            onRetry={() => void queue.refetch()}
          />
        ) : !answered ? (
          <NoticeBox tone="warn" title="The queue could not be read">
            <p>So we cannot say whether anyone is waiting. This is not an empty queue.</p>
          </NoticeBox>
        ) : rows.length === 0 ? (
          <EmptyState message="Nobody is waiting on us" />
        ) : (
          <HoldList rows={rows} now={now} />
        )}
      </Panel>
    </PageStack>
  );
}

/** The earliest signup on the list — only called with a non-empty list. */
function longestWait(rows: HeldTenant[]): string {
  return rows.reduce((oldest, row) =>
    new Date(row.signed_up_at) < new Date(oldest.signed_up_at) ? row : oldest,
  ).signed_up_at;
}

/** The heads and each row are separate grids, so no track may be `auto`: it would be sized from
 *  each row's own button and the heads would stand beside their columns. */
const GRID = "md:grid md:grid-cols-[minmax(0,1.1fr)_12rem_minmax(0,1.6fr)_11rem] md:items-start md:gap-5";

/**
 * A list rather than a table: each row is a short work item (who, how long, why, the next
 * step) that has to read on a phone without a sideways scroll. The column header is for the
 * wide layout only; on a phone each row stacks.
 */
function HoldList({ rows, now }: { rows: HeldTenant[]; now: number }) {
  return (
    <div>
      <div
        aria-hidden
        className={`hidden border-b border-line pb-2 ${LIST_HEAD} ${GRID}`}
      >
        <span>Client</span>
        <span>Waiting</span>
        <span>Held on</span>
        <span>Next step</span>
      </div>
      <ul aria-label="Accounts held on us" className="divide-y divide-line">
        {rows.map((row) => (
          <HoldRow key={row.tenant_id} row={row} now={now} />
        ))}
      </ul>
    </div>
  );
}

function HoldRow({ row, now }: { row: HeldTenant; now: number }) {
  const band = waitBand(row.signed_up_at, now);
  // Two rules can share a remedy (`kyc_missing` and `kyc_not_verified`), so destinations
  // are deduped by href rather than offering the same page twice.
  const remedies = new Map<string, string>();
  for (const rule of row.holds) {
    const copy = holdRule(rule);
    if (copy) remedies.set(copy.screen(row.tenant_id), copy.cta);
  }
  const unknown = row.holds.filter((rule) => holdRule(rule) === null);

  return (
    <li className={`space-y-2.5 py-4 last:pb-0 max-md:first:pt-0 md:space-y-0 ${GRID}`}>
      <div className="min-w-0">
        <Link
          href={`/admin/tenants/${row.tenant_id}`}
          className="inline-flex max-w-full items-center rounded-sm text-body font-semibold text-ink [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:-my-2.5 touch:min-h-11"
        >
          {row.name}
        </Link>
        <div className="text-meta text-ink-muted [overflow-wrap:anywhere]">
          /c/{row.slug} · {planLabel(row.plan_tier)}
        </div>
      </div>
      <div>
        <WaitPill row={row} band={band} now={now} />
      </div>
      <ul className="space-y-2">
        {row.holds.map((rule) => {
          const copy = holdRule(rule);
          return (
            <li key={rule} className="text-meta">
              <span className="text-body text-ink">{copy?.label ?? rule}</span>
              <div className="text-ink-muted">
                {copy?.blocks ??
                  "This console does not know this rule. The account is held by it all the same — open the account."}
              </div>
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap gap-2 md:flex-col md:items-start">
        {[...remedies].map(([href, cta]) => (
          <Link key={href} href={href} className={`${SECONDARY_BUTTON_SM} max-w-full`}>
            {cta}
            <ArrowRight aria-hidden className="h-3.5 w-3.5" />
          </Link>
        ))}
        {/* A rule this build cannot name still has an account behind it: send the operator
            somewhere real rather than inventing a remedy. */}
        {unknown.length > 0 && (
          <Link
            href={`/admin/tenants/${row.tenant_id}`}
            className={`${SECONDARY_BUTTON_SM} max-w-full`}
          >
            Open the account
            <ArrowRight aria-hidden className="h-3.5 w-3.5" />
          </Link>
        )}
      </div>
    </li>
  );
}

function WaitPill({
  row,
  band,
  now,
}: {
  row: HeldTenant;
  band: ReturnType<typeof waitBand>;
  now: number;
}) {
  // The duration is the fact; the signup instant under it is its evidence.
  return (
    <div title={`Signed up ${formatIST(row.signed_up_at)} IST`}>
      <StatusPill tone={band}>{waitedFor(row.signed_up_at, now)}</StatusPill>
      <div className="mt-1 text-meta text-ink-muted">Signed up {formatIST(row.signed_up_at)}</div>
    </div>
  );
}
