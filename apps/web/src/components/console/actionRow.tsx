import type { ReactNode } from "react";

/** The list `ActionRow`s sit in. Hairlines between rows only: the panel around them is the frame. */
export function ActionRows({ label, children, className = "" }: { label?: string; children: ReactNode; className?: string }) {
  return (
    <ul aria-label={label} className={`divide-y divide-line ${className}`}>
      {children}
    </ul>
  );
}

/**
 * ONE THING AND WHAT TO DO ABOUT IT: a chip or an agent's mark, the name, a line under it, and
 * one button. The rows of "Needs you", "Agents now" and every list of that shape.
 *
 * Text wraps and is never cut. On a narrow row the button moves under the text, so a Telugu name
 * and its button both stay whole at 320px. Columns of figures belong in a `DataTable`.
 */
export function ActionRow({
  lead,
  title,
  detail,
  action,
  className = "",
}: {
  /** A `ResultChip`, `StatusPill` or `AgentMark`. */
  lead?: ReactNode;
  title: ReactNode;
  detail?: ReactNode;
  /** One button or link, or a state that stands where the button would. */
  action?: ReactNode;
  className?: string;
}) {
  return (
    <li className={`flex flex-wrap items-center gap-x-3 gap-y-2 py-3 first:pt-1 last:pb-1 ${className}`}>
      {lead ? <span className="flex shrink-0 items-center">{lead}</span> : null}
      <div className="min-w-0 flex-1 basis-36">
        <div className="text-body font-semibold text-ink [overflow-wrap:anywhere]">{title}</div>
        {detail ? <div className="text-meta text-ink-muted [overflow-wrap:anywhere]">{detail}</div> : null}
      </div>
      {action ? <div className="flex shrink-0 items-center gap-2">{action}</div> : null}
    </li>
  );
}
