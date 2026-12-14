import Link from "next/link";
import type { ReactNode } from "react";

import { SECONDARY_BUTTON_SM } from "@/components/ui";

/** The list `ActionRow`s sit in. Hairlines between rows only: the panel around them is the frame. */
export function ActionRows({ label, children, className = "" }: { label?: string; children: ReactNode; className?: string }) {
  return (
    <ul aria-label={label} className={`@container divide-y divide-line ${className}`}>
      {children}
    </ul>
  );
}

const NARROW = {
  row: "flex flex-wrap items-center gap-x-3 gap-y-2",
  lead: "shrink-0",
  words: "flex-1 basis-24",
  when: "shrink-0",
  action: "shrink-0",
};
const WIDE = {
  row: "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 @3xl:gap-x-5 @3xl:grid-cols-[12rem_minmax(0,1fr)_auto_11rem]",
  lead: "@3xl:row-start-1",
  words: "row-start-2 @max-md:col-span-2 @3xl:col-start-2 @3xl:row-start-1",
  when: "col-start-2 row-start-1 justify-self-end @3xl:col-start-3",
  action: "row-start-3 @md:col-start-2 @md:row-start-2 @md:justify-self-end @3xl:col-start-4 @3xl:row-start-1",
};

/**
 * ONE THING AND WHAT TO DO ABOUT IT: a chip or an agent's mark, the name, a line under it, and
 * one button. The rows of "Needs you", "Agents now" and every list of that shape.
 *
 * Text wraps and is never cut. On a narrow row the button moves under the text, so a Telugu name
 * and its button both stay whole at 320px. Columns of figures belong in a `DataTable`.
 *
 * `to` makes the WHOLE row the one link, named by its title; `action` is then a `RowActionFace`
 * or a state, never a second control.
 *
 * `wide` is for a list as broad as the page: chip, words, time and button each stand in a column
 * of their own. It measures the list, not the window: with less room the chip and the time share the
 * first line and the button sits beside the words, then under them.
 */
export function ActionRow({
  lead,
  title,
  status,
  detail,
  when,
  action,
  to,
  wide = false,
  className = "",
  "data-step": step,
}: {
  /** A `ResultChip`, `StatusPill` or `AgentMark`. */
  lead?: ReactNode;
  title: ReactNode;
  /** A state on the title's line, at its end: for a narrow list whose states are long words. */
  status?: ReactNode;
  detail?: ReactNode;
  /** When it happened, at the row's end. */
  when?: ReactNode;
  /** One button or link, or a state that stands where the button would. */
  action?: ReactNode;
  to?: string;
  wide?: boolean;
  className?: string;
  "data-step"?: string;
}) {
  // The hover ground reaches past the words as a table row's does, and sits behind them.
  const pressable = to
    ? "group/row relative isolate before:pointer-events-none before:absolute before:-inset-x-3 before:inset-y-0 before:z-below before:rounded-md before:transition-colors before:duration-(--duration-fast) has-[a:hover]:before:bg-ink/[0.03] has-[a:active]:before:bg-ink/[0.05]"
    : "";
  const place = wide ? WIDE : NARROW;
  return (
    <li data-step={step} className={`py-3 first:pt-0 last:pb-0 ${place.row} ${pressable} ${className}`}>
      {lead ? <span className={`flex items-center ${place.lead}`}>{lead}</span> : null}
      <div className={`min-w-0 ${place.words}`}>
        <div className={`text-body font-semibold text-ink [overflow-wrap:anywhere] ${status ? "flex flex-wrap items-center justify-between gap-x-3 gap-y-1" : ""}`}>
          {to ? (
            <Link
              href={to}
              className="rounded-sm after:absolute after:inset-0 after:rounded-md after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-brand"
            >
              {title}
            </Link>
          ) : (
            title
          )}
          {status}
        </div>
        {/* Under a state's chip the line needs room, or the chip's ground sits on its words. */}
        {detail ? <div className={`text-meta text-ink-muted [overflow-wrap:anywhere] ${status ? "mt-1.5" : ""}`}>{detail}</div> : null}
      </div>
      {when ? (
        <div className={`whitespace-nowrap text-meta tabular-nums text-ink-muted ${place.when}`}>{when}</div>
      ) : null}
      {action ? (
        <div className={`flex items-center gap-2 ${place.action}`}>{action}</div>
      ) : null}
    </li>
  );
}

/**
 * What pressing a linked row does, drawn as the button it looks like. The row's own link covers
 * it, so it is not a second control for a keyboard or a screen reader to stop at.
 */
export function RowActionFace({ children }: { children: ReactNode }) {
  return <span className={`${SECONDARY_BUTTON_SM} pointer-events-none`}>{children}</span>;
}
