"use client";

import { useId, useState } from "react";

import { TEXT_ACTION_SM } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { SECONDARY_BUTTON_SM, formatISTDate } from "@/components/ui";
import type { PlatformMistake } from "@/lib/api/callMistakes";
import { viewAsHref } from "@/lib/api/session";

import { REACHING, factLine, workLine } from "./boardWords";

/** Kinds of mistake in one state. A row's `id` is its kind, for a healer item to link to. */
export function MistakeList({
  rows,
  label,
  checkedCalls,
  onNote,
}: {
  rows: readonly PlatformMistake[];
  label: string;
  checkedCalls: number;
  onNote: (row: PlatformMistake) => void;
}) {
  return (
    <ul aria-label={label} className="divide-y divide-line">
      {rows.map((row) => (
        <MistakeRow key={row.kind} row={row} checkedCalls={checkedCalls} onNote={() => onNote(row)} />
      ))}
    </ul>
  );
}

function MistakeRow({
  row,
  checkedCalls,
  onNote,
}: {
  row: PlatformMistake;
  checkedCalls: number;
  onNote: () => void;
}) {
  const [open, setOpen] = useState(false);
  const whyId = useId();
  const example = row.example ?? row.earlier_example;
  const openWords = row.example
    ? `Open the call${row.example.turn_idx === null ? "" : `, line ${row.example.turn_idx + 1}`}`
    : "Open an earlier call";
  return (
    <li
      id={row.kind}
      tabIndex={-1}
      className="scroll-mt-24 rounded-sm py-3 first:pt-0 last:pb-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="min-w-0 grow basis-72">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 className="min-w-0 text-body font-semibold text-ink [overflow-wrap:anywhere]">{row.label}</h3>
            {row.state === "back" ? <StatusPill tone="stop">Came back</StatusPill> : null}
          </div>
          <p className="mt-0.5 text-meta tabular-nums text-ink">{factLine(row, checkedCalls)}</p>
          {REACHING.has(row.state) ? (
            <p className="mt-0.5 max-w-prose text-meta text-ink-muted [text-wrap:pretty]">{workLine(row)}</p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className={`${TEXT_ACTION_SM} max-sm:-ml-2`}
            aria-expanded={open}
            aria-controls={whyId}
            aria-label={`Why? ${row.label}`}
            onClick={() => setOpen((was) => !was)}
          >
            Why?
          </button>
          {example ? (
            <a
              href={viewAsHref(example.client_slug, `/calls/${example.call_id}`)}
              className={SECONDARY_BUTTON_SM}
              aria-label={`${openWords}: ${row.label}`}
            >
              {openWords}
            </a>
          ) : null}
        </div>
      </div>
      <div
        id={whyId}
        hidden={!open}
        className="mt-2 max-w-prose space-y-2 rounded-md bg-ink/[0.03] p-3 text-meta text-ink-muted dark:bg-white/5"
      >
        <p>
          <span className="font-medium text-ink">What it should do.</span> {row.instead}
        </p>
        <p className="[overflow-wrap:anywhere]">
          <span className="font-medium text-ink">Our rule.</span>{" "}
          {row.rule || "No rule of ours is known to decide it yet."}
        </p>
        {row.note ? (
          <p className="[overflow-wrap:anywhere]">
            <span className="font-medium text-ink">Last change.</span> {row.note} ({formatISTDate(row.noted_at)}
            {row.noted_by ? `, ${row.noted_by}` : ""})
          </p>
        ) : null}
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          onClick={onNote}
          aria-label={`Note a change: ${row.label}`}
        >
          Note a change
        </button>
      </div>
    </li>
  );
}
