"use client";

import { Check, Circle, SkipForward } from "lucide-react";

import { StatusPill } from "@/components/console/statusPill";

export type StepListItem = {
  id: string;
  label: string;
  /** Absent for a topic that is never counted ("Other facts"). */
  state?: "done" | "skipped" | "todo";
  /** Agents cannot take calls until it is answered. */
  needed?: boolean;
};

/**
 * The profile's topics beside the answers: a jump to each on the full page, a step to open when
 * asked one at a time. One list for both, so a topic's state never looks different in the two.
 */
export function StepList({
  items,
  current,
  onPick,
}: {
  items: StepListItem[];
  current?: string;
  onPick: (id: string) => void;
}) {
  return (
    <ol className="-mx-2 space-y-0.5">
      {items.map((item) => (
        <li key={item.id}>
          <button
            type="button"
            onClick={() => onPick(item.id)}
            aria-current={item.id === current ? "step" : undefined}
            className={`press flex min-h-9 w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-body focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
              item.id === current
                ? "bg-brand-soft font-semibold text-brand-strong"
                : "text-ink hover:bg-ink/[0.04]"
            }`}
          >
            <StepMark state={item.state} />
            <span className="min-w-0 flex-1">{item.label}</span>
            {item.needed ? <StatusPill tone="warn">Needed</StatusPill> : null}
          </button>
        </li>
      ))}
    </ol>
  );
}

function StepMark({ state }: { state: StepListItem["state"] }) {
  if (state === "done")
    return (
      <span aria-label="Done" className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-brand-strong text-white">
        <Check aria-hidden className="h-2.5 w-2.5" strokeWidth={3} />
      </span>
    );
  if (state === "skipped")
    return <SkipForward aria-label="Skipped" className="h-4 w-4 shrink-0 text-ink-faint" />;
  if (state === "todo") return <Circle aria-label="To do" className="h-4 w-4 shrink-0 text-ink/25" />;
  return <span aria-hidden className="h-4 w-4 shrink-0" />;
}
