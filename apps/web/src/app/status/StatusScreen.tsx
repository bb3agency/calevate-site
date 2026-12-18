"use client";

import { CircleCheck, CircleAlert, CircleX } from "lucide-react";

import { ActionButton } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { formatIST, type NoticeTone } from "@/components/ui";
import {
  COMPONENT_STATE_WORDS,
  usePublicStatus,
  type StatusComponent,
  type StatusIncident,
} from "@/lib/api/statusPage";

const STATE_ICON = {
  operational: CircleCheck,
  degraded: CircleAlert,
  outage: CircleX,
} as const;

const STATE_TONE: Record<StatusComponent["state"], NoticeTone> = {
  operational: "ok",
  degraded: "warn",
  outage: "stop",
};

/** The square before the summary: the answer in one colour, beside the words that say it. */
const SUMMARY_MARK = {
  checking: "bg-chart-neutral",
  ok: "bg-brand",
  warn: "bg-chart-warn",
  stop: "bg-chart-danger",
} as const;

/**
 * Each part of the service with its state in words (colour is the second channel, never
 * the only one), then what has been posted. A read that fails says so rather than
 * painting everything green.
 */
export function StatusScreen() {
  const status = usePublicStatus();
  const data = status.data;
  // A failed background re-read keeps the last answer in `data`. On a status page that
  // answer must not go on reading as "right now": the read most likely failed because
  // something is down.
  const stale = data !== undefined && status.isError;
  const allWell = data?.components.every((c) => c.state === "operational") ?? false;
  const mark: keyof typeof SUMMARY_MARK = status.isLoading
    ? "checking"
    : !data
      ? "stop"
      : stale || !allWell
        ? "warn"
        : "ok";
  return (
    <div className="mx-auto w-full max-w-3xl px-5 py-10 sm:px-6 sm:py-16">
      <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
        <div className="min-w-0 space-y-4">
          <h1 className="text-[2.25rem] leading-[1.08] font-semibold tracking-tight text-balance text-ink sm:text-5xl sm:leading-[1.05]">
            Service status
          </h1>
          <p className="flex max-w-prose items-baseline gap-3 text-lg text-pretty text-ink-muted">
            <span aria-hidden className={`size-3 shrink-0 translate-y-px rounded-[3px] ${SUMMARY_MARK[mark]}`} />
            <span aria-live="polite">
              {status.isLoading
                ? "Checking…"
                : !data
                  ? "We could not load the current status."
                  : stale
                    ? `We could not check again just now. Last answer, from ${formatIST(data.updated_at)}:`
                    : allWell
                    ? "Everything is working normally."
                    : "Some parts of the service have problems. Details below."}
            </span>
          </p>
        </div>

        {/* Always offered, whatever the server says about `retryable`: this is a public
            read with nothing to repeat by accident, and the page also re-reads every minute. */}
        {status.isError && (
          <ActionButton
            variant="secondary"
            status={status.isFetching ? "pending" : "idle"}
            pendingLabel="Checking…"
            onClick={() => void status.refetch()}
          >
            Try again
          </ActionButton>
        )}
      </header>

      {data && (
        <div className="mt-8 flex flex-col gap-(--panel-gap,2rem)">
          <Section panel title={stale ? "At the last check" : "Right now"}>
            <ul className="divide-y divide-line">
              {data.components.map((component) => {
                const Icon = STATE_ICON[component.state];
                return (
                  <li
                    key={component.key}
                    className="flex flex-wrap items-center justify-between gap-2 py-3 first:pt-0"
                  >
                    <span className="text-body font-semibold text-ink">{component.name}</span>
                    <StatusPill tone={STATE_TONE[component.state]}>
                      <Icon aria-hidden className="h-3.5 w-3.5" />
                      {COMPONENT_STATE_WORDS[component.state]}
                    </StatusPill>
                  </li>
                );
              })}
            </ul>
            <p className="mt-1 text-meta text-ink-faint">Updated {formatIST(data.updated_at)}</p>
          </Section>

          <Section panel title="Recent problems">
            {data.incidents.length === 0 ? (
              <p className="text-body text-ink-muted">Nothing in the last 90 days.</p>
            ) : (
              <ul className="divide-y divide-line">
                {data.incidents.map((incident) => (
                  <IncidentRow key={incident.id} incident={incident} />
                ))}
              </ul>
            )}
          </Section>
        </div>
      )}
    </div>
  );
}

function IncidentRow({ incident }: { incident: StatusIncident }) {
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-body font-semibold text-ink">{incident.title}</p>
        <StatusPill tone={incident.state === "ongoing" ? "warn" : "neutral"}>
          {incident.state === "ongoing" ? "Ongoing" : "Resolved"}
        </StatusPill>
      </div>
      <p className="mt-1 text-meta text-ink-faint">
        Started {formatIST(incident.started_at)}
        {incident.resolved_at && <> · resolved {formatIST(incident.resolved_at)}</>}
      </p>
    </li>
  );
}
