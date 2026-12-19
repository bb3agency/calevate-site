"use client";

import type { UseQueryResult } from "@tanstack/react-query";
import { useState } from "react";

import { EmptyState } from "@/components/console/emptyState";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, Skeleton, formatCount, formatIST, type NoticeTone } from "@/components/ui";
import { Why } from "@/components/why";
import { HEALER_LIST_LIMIT, type HealerCheck, type HealerResult, type HealerResults } from "@/lib/api/opsHealer";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";

import { ActionLink } from "./actionLink";

const RESULT_PILL: Record<HealerResult["kind"], { text: string; tone: NoticeTone }> = {
  repaired: { text: "Repaired", tone: "ok" },
  undone: { text: "Undone", tone: "warn" },
  came_back: { text: "Came back", tone: "warn" },
  closed: { text: "Closed", tone: "neutral" },
};

/** How many results show before "Show all". */
const SHOWN_FIRST = 6;

type Query = UseQueryResult<HealerResults>;

/** What came of the healer's work, newest first: what changed, and for whom. */
export function Results({ query }: { query: Query }) {
  const [all, setAll] = useState(false);
  const { data } = query;
  const items = data?.items ?? [];
  return (
    <Section panel title={`What ${ASSISTANT_NAME} changed`} description={data && <Counts data={data} />}>
      {query.error != null && <ProblemNotice error={query.error} onRetry={() => query.refetch()} />}
      {query.isLoading ? (
        <Skeleton rows={3} label="Loading the results" />
      ) : !data ? null : items.length === 0 ? (
        <EmptyState align="start" message={`No repair was needed in the last ${data.days} days.`} />
      ) : (
        <>
          <ul className="divide-y divide-line">
            {(all ? items : items.slice(0, SHOWN_FIRST)).map((r) => (
              <ResultRow key={`${r.kind}:${r.id}`} result={r} />
            ))}
          </ul>
          {!all && items.length > SHOWN_FIRST && (
            <button type="button" className={`${TEXT_ACTION} mt-2`} onClick={() => setAll(true)}>
              Show all {formatCount(items.length)}
            </button>
          )}
          {all && items.length >= HEALER_LIST_LIMIT && (
            <p className="mt-2 text-meta text-ink-muted">Only the {HEALER_LIST_LIMIT} most recent are listed.</p>
          )}
        </>
      )}
    </Section>
  );
}

function Counts({ data }: { data: HealerResults }) {
  const { repaired, undone, came_back, closed } = data.counts;
  return (
    <>
      Last {data.days} days: {formatCount(repaired)} repaired, {formatCount(undone)} undone,{" "}
      {formatCount(came_back)} came back, {formatCount(closed)} closed without a repair.
    </>
  );
}

function ResultRow({ result }: { result: HealerResult }) {
  const pill = RESULT_PILL[result.kind];
  const who = [
    result.client?.name,
    result.agent_name,
    result.place && `${result.place.kind === "campaign" ? "campaign" : "line"} “${result.place.name}”`,
  ].filter(Boolean);
  return (
    <li className="space-y-0.5 py-3 first:pt-0 last:pb-0 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
        <p className="min-w-0 flex-1 basis-56 text-body font-semibold text-ink">{result.problem}</p>
        <StatusPill tone={pill.tone}>{pill.text}</StatusPill>
      </div>
      <p className="text-body text-ink">{result.outcome}</p>
      <p className="text-meta text-ink-muted">
        {who.length > 0 && `${who.join(", ")}. `}
        {formatIST(result.at)}
      </p>
      {result.postmortem && (
        <Why label="What happened">
          <p className="whitespace-pre-line">{result.postmortem}</p>
        </Why>
      )}
    </li>
  );
}

/** The scheduled checks, each as one line however often it ran, failing ones first. */
export function Checks({ query }: { query: Query }) {
  const { data } = query;
  // A failed read is already said beside the results, which come from the same one.
  if (!data && !query.isLoading) return null;
  return (
    <Section panel title="Scheduled checks">
      {!data ? (
        <Skeleton rows={3} label="Loading the scheduled checks" />
      ) : data.checks.length === 0 ? (
        <EmptyState align="start" message={`No check ran in the last ${data.days} days.`} />
      ) : (
        <ul className="divide-y divide-line">
          {data.checks.map((check) => (
            <CheckRow key={check.playbook} check={check} />
          ))}
        </ul>
      )}
    </Section>
  );
}

function CheckRow({ check }: { check: HealerCheck }) {
  return (
    <li className="space-y-1 py-3 first:pt-0 last:pb-0 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
        <p className="min-w-0 flex-1 basis-40 text-body font-semibold text-ink">{check.title}</p>
        {check.state === "failed" && <StatusPill tone="stop">Last run failed</StatusPill>}
        {check.state === "off" && <StatusPill tone="warn">Switched off</StatusPill>}
      </div>
      <p className="text-meta text-ink-muted">
        {check.line}. Last {formatIST(check.last_at)}
      </p>
      {check.reason && <p className="text-body text-ink">{check.reason}</p>}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {check.action && <ActionLink action={check.action} about={{}} />}
        <Why label="What it checks">
          <p>{check.what}</p>
        </Why>
      </div>
    </li>
  );
}
