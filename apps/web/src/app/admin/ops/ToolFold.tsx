"use client";

import { createContext, useContext, type ReactNode } from "react";

import { FoldPanel } from "@/components/console/foldPanel";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";

/** How often each panel was jumped to from the status strip, by the panel's id. */
export const OpsJumps = createContext<Readonly<Record<string, number>>>({});

/**
 * A recovery tool or a record under the two switches. It opens by itself when its first read
 * says there is something to do, and otherwise stands as one line whose end states how it is.
 *
 * Only the FIRST answer decides: closing it again once the queue empties would hide the result
 * of the resend somebody just pressed. A change after that shows in `state`, which is on the
 * closed row too.
 */
export function ToolFold({
  id,
  title,
  description,
  info,
  read = "read",
  owed = false,
  state,
  headingLevel = 2,
  children,
}: {
  id: string;
  title: string;
  description?: ReactNode;
  info?: ReactNode;
  /** `failed` opens the fold: an error is never hidden. */
  read?: "reading" | "read" | "failed";
  /** There is something here for an operator to do. */
  owed?: boolean;
  /** A `StatusPill` or a short fact, shown open and closed. */
  state?: ReactNode;
  /** 3 where a set-up step holds the panel: it is that step's work, so it stands open there. */
  headingLevel?: 2 | 3;
  children: ReactNode;
}) {
  const jumps = useContext(OpsJumps);
  if (headingLevel === 3) {
    return (
      <Section title={title} headingLevel={3} description={description} info={info}>
        {children}
      </Section>
    );
  }
  return (
    <FoldPanel
      key={read}
      id={id}
      title={title}
      hint={description}
      info={info}
      aside={read === "failed" ? <StatusPill tone="stop">Could not be read</StatusPill> : state}
      defaultOpen={owed || read === "failed"}
      reveal={jumps[id]}
    >
      {children}
    </FoldPanel>
  );
}
