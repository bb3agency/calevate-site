import type { ReactNode } from "react";

import { StatusPill, Tag } from "./kit";

/**
 * One small piece of real UI per capability, so each card in "What it does" SHOWS the job
 * rather than decorating it with an icon. Each vignette is drawn from the console screen
 * named in its comment; people and times are illustrative, and the trades are mixed (an
 * appliance shop, a dental clinic, a coaching centre) so the bento reads as any business.
 */

/** A row in a small list: the same rhythm in every vignette. */
function Line({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={`flex items-center gap-3 rounded-lg border border-line bg-surface px-3 py-2 text-[12px] shadow-card ${className}`}
    >
      {children}
    </span>
  );
}

/**
 * Answering — "Call logs": calls across a whole day, the late one included. The times are
 * the point (the agent answers at every hour unless told otherwise,
 * `apps/api/agents/business_hours.py`), so they lead each row.
 */
export function AnsweringVignette() {
  const calls = [
    { time: "7:02 AM", summary: "Is the 1.5-ton AC in stock?" },
    { time: "2:15 PM", summary: "Asked if Saturday is open" },
    { time: "11:47 PM", summary: "Fridge not cooling — repair booked for morning", late: true },
  ] as const;
  return (
    <span className="flex flex-col gap-1.5">
      {calls.map(({ time, summary, ...rest }, i) => (
        <Line key={time} className={`mk-rise mk-s${i + 1} ${"late" in rest ? "ring-1 ring-brand/30" : ""}`}>
          <span className="w-16 shrink-0 font-mono text-[11px] font-semibold text-ink">{time}</span>
          <span className="min-w-0 flex-1 break-words text-ink">{summary}</span>
          <span className="hidden shrink-0 lg:block">
            <Tag tone="emerald">completed</Tag>
          </span>
        </Line>
      ))}
      <span className="mt-1 text-[11px] text-ink-muted">Captured after hours, counted on your dashboard</span>
    </span>
  );
}

/**
 * Follow-up — a campaign contact's attempts: the retry ladder working a no-answer
 * (`apps/workers/campaign_dispatch.py`), contact states as `campaigns` prints them.
 */
export function FollowUpVignette() {
  return (
    <span className="flex flex-col gap-1.5">
      <Line>
        <span className="min-w-0 flex-1 break-words font-semibold text-ink">Sneha Rao</span>
        <span className="text-[11px] text-ink-muted">Website form</span>
      </Line>
      <span className="ml-4 flex flex-col gap-1.5 border-l border-dashed border-ink/20 pl-3">
        <span className="mk-rise mk-s1 flex items-center justify-between gap-2 text-[12px]">
          <span className="text-ink-muted">First call</span>
          <Tag tone="amber">no answer</Tag>
        </span>
        <span className="mk-rise mk-s2 flex items-center justify-between gap-2 text-[12px]">
          <span className="text-ink-muted">Retry</span>
          <Tag tone="emerald">connected</Tag>
        </span>
      </span>
    </span>
  );
}

/**
 * Qualification — two leads, sorted, each with the outcome its call came to, and
 * the console's own history line for the alert (`apps/api/crm/service.py`).
 * A lead is made hot by its call's business outcome, one the business marked as moving a lead
 * to Hot (`apps/workers/pipeline.py::reads_hot`, D-841), which is what the alert names.
 */
export function QualificationVignette() {
  return (
    <span className="flex flex-col gap-1.5">
      <Line className="mk-rise mk-s1">
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="break-words font-semibold text-ink">Ravi Kumar</span>
          <span className="break-words text-[11px] text-ink-muted">Wants to order now</span>
        </span>
        <StatusPill status="hot" />
      </Line>
      <Line className="mk-rise mk-s2">
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="break-words font-semibold text-ink">Sneha Rao</span>
          <span className="break-words text-[11px] text-ink-muted">Comparing prices</span>
        </span>
        <StatusPill status="interested" />
      </Line>
      <span className="mk-rise mk-s3 flex items-center gap-2 px-1 text-[11px] text-ink-muted">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-chart-warn" />
        Hot-lead alert sent by WhatsApp
      </span>
    </span>
  );
}

/** Appointments — a booked slot and a call-back, as the call's outcome records them. */
export function AppointmentsVignette() {
  return (
    <span className="flex flex-col gap-1.5">
      <Line className="mk-rise mk-s1">
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="break-words font-semibold text-ink">Sat, 10:00 AM</span>
          <span className="break-words text-[11px] text-ink-muted">Demo class · Kavya Reddy</span>
        </span>
        <Tag tone="emerald">Booked</Tag>
      </Line>
      <Line className="mk-rise mk-s2">
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="break-words font-semibold text-ink">Tomorrow, 11:00 AM</span>
          <span className="break-words text-[11px] text-ink-muted">Call-back · Manoj Kumar</span>
        </span>
        <Tag tone="amber">Call-back</Tag>
      </Line>
    </span>
  );
}

/**
 * Your own tools — the integrations "Delivery log", with its real states (`delivered`,
 * `failed`, from `integrations/DeliveryLog.tsx`) and a failure that was retried.
 */
export function ToolsVignette() {
  const rows = [
    { to: "Google Sheet", lead: "Kavya Reddy", status: "delivered" },
    { to: "Your CRM", lead: "Ravi Kumar", status: "failed" },
    { to: "Your CRM", lead: "Ravi Kumar · retried", status: "delivered" },
  ] as const;
  return (
    <span className="flex flex-col gap-1.5">
      {rows.map(({ to, lead, status }, i) => (
        <Line key={lead} className={`mk-rise mk-s${i + 1}`}>
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="break-words font-semibold text-ink">{to}</span>
            <span className="break-words text-[11px] text-ink-muted">{lead}</span>
          </span>
          <Tag tone={status === "delivered" ? "emerald" : "amber"}>{status}</Tag>
        </Line>
      ))}
    </span>
  );
}

/**
 * Your answers — facts on the knowledge screen, live on the agent ("Live",
 * `knowledge/WhatItKnows.tsx`). There is no review state to show for what the business
 * adds (D-658).
 */
export function AnswersVignette() {
  return (
    <span className="flex flex-col gap-1.5">
      <Line className="mk-rise mk-s1 items-start">
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="font-semibold text-ink">Are you open on Sundays?</span>
          <span className="text-ink-muted">Sundays 10 AM to 2 PM.</span>
        </span>
        <Tag tone="emerald">Live</Tag>
      </Line>
      <Line className="mk-rise mk-s2 items-start">
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="font-semibold text-ink">Do you fit the AC as well?</span>
          <span className="text-ink-muted">Yes — delivery and fitting within two days.</span>
        </span>
        <Tag tone="emerald">Live</Tag>
      </Line>
    </span>
  );
}
