import type { ReactNode } from "react";

import { StatusPill } from "@/components/console/statusPill";

/** One device and its alerts: its name and state on one line, what it means, then its buttons. */
export function DeviceRow({
  label,
  hint,
  state,
  children,
}: {
  label: string;
  hint: string;
  state: "On" | "Off" | "Paused" | "Not available";
  children?: ReactNode;
}) {
  return (
    <div className="space-y-3 py-3 first:pt-0 last:pb-0">
      <div>
        <div className="flex items-start justify-between gap-3">
          <p className="min-w-0 text-body font-semibold text-ink [overflow-wrap:anywhere]">{label}</p>
          <StatusPill tone={state === "On" ? "ok" : state === "Paused" ? "warn" : "neutral"}>{state}</StatusPill>
        </div>
        <p className="text-meta text-ink-muted">{hint}</p>
      </div>
      {children ? <div className="flex flex-wrap items-center gap-2">{children}</div> : null}
    </div>
  );
}
