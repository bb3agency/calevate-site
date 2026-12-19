import type { ReactNode } from "react";

import { FoldPanel } from "@/components/console/foldPanel";
import { StatusPill } from "@/components/console/statusPill";
import { formatCount } from "@/components/ui";

/**
 * One of the healer's two fix logs, folded under the mistakes: they record what was done, while
 * the mistakes are what is left to do. What our team has to act on is said on the closed row
 * (`owed`), else how many rows it holds.
 */
export function FixLogFold({
  title,
  info,
  error,
  data,
  owed,
  children,
}: {
  title: string;
  info: ReactNode;
  error: unknown;
  data: { items: readonly unknown[]; more: boolean } | undefined;
  owed?: ReactNode;
  children: ReactNode;
}) {
  return (
    <FoldPanel
      // Keyed on the outcome, so a read that fails opens the fold: an error is never hidden.
      key={error ? "failed" : "log"}
      title={title}
      info={info}
      aside={
        error ? (
          <StatusPill tone="stop">Could not be read</StatusPill>
        ) : (
          owed || (data ? `${formatCount(data.items.length)}${data.more ? "+" : ""}` : undefined)
        )
      }
      defaultOpen={Boolean(error)}
    >
      {children}
    </FoldPanel>
  );
}
