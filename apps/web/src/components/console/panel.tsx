"use client";

import { createContext, useContext, type ReactNode } from "react";

import { useLook } from "@/lib/look";

/** True inside a panel, so a section written as a panel inside one draws no second box. */
const InPanel = createContext(false);

/** True where a nested piece should drop its own frame. Always false outside the WHYB look. */
export function useInPanel(): boolean {
  return useContext(InPanel);
}

/**
 * The white sheet a converted screen's blocks sit on: hairline, 12px corners, no shadow. Used
 * through `Section panel`; on its own only for a block that has no heading.
 *
 * NESTING: one level. Inside another panel it draws nothing but its children's spacing, because a
 * box in a box separates things the reader is meant to see as one. Outside the WHYB look it is
 * inert as well, so a piece shared with campaigns may say `panel` safely.
 */
export function Panel({
  children,
  as: Tag = "div",
  className = "",
}: {
  children: ReactNode;
  as?: "div" | "section";
  className?: string;
}) {
  const look = useLook();
  const nested = useContext(InPanel);
  if (!look || nested) return <Tag className={className || undefined}>{children}</Tag>;
  return (
    <InPanel.Provider value={true}>
      <Tag
        data-slot="panel"
        className={`rounded-card border border-line bg-surface px-(--panel-x) py-(--panel-y) ${className}`}
      >
        {children}
      </Tag>
    </InPanel.Provider>
  );
}

/**
 * The blocks of a page, one under another, `--panel-gap` apart. A page is `PageTop`, then one of
 * these; it also leaves the room at the foot of the page. A filter row belongs in one child with the
 * list it filters (`space-y-3`), or the gap reads as two subjects.
 */
export function PageStack({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`flex min-w-0 flex-col gap-(--panel-gap,1.25rem) pb-12 ${className}`}>{children}</div>;
}

/**
 * Several headed blocks in ONE panel: a hairline between them with the same room above and below.
 * This is the answer to a section inside a section; a second box is not.
 */
export function PanelSections({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div className={`divide-y divide-line *:py-(--panel-y,1.125rem) *:first:pt-0 *:last:pb-0 ${className}`}>{children}</div>
  );
}

/**
 * A page's two columns: the work on the left, what stands beside it (what needs you, facts, the
 * live agents) in 372px on the right. Measured against its own width rather than the window, so
 * it folds to one column when the menu leaves too little room (a 1024px window) and when it
 * sits in something narrow.
 *
 * In one column the side comes after the main part. `sideFirst` puts it before, for a side that
 * holds what must be done; the order is the document's, so keyboard and screen reader follow it.
 */
export function PageColumns({
  side,
  children,
  sideFirst = false,
  className = "",
}: {
  side: ReactNode;
  children: ReactNode;
  sideFirst?: boolean;
  className?: string;
}) {
  const main = (
    <div key="main" className={`flex min-w-0 flex-col gap-(--panel-gap,1.25rem) ${sideFirst ? "@4xl:col-start-1 @4xl:row-start-1" : ""}`}>
      {children}
    </div>
  );
  const aside = (
    <div key="side" className={`flex min-w-0 flex-col gap-(--panel-gap,1.25rem) ${sideFirst ? "@4xl:col-start-2 @4xl:row-start-1" : ""}`}>
      {side}
    </div>
  );
  return (
    <div className={`@container ${className}`}>
      <div className="grid grid-cols-1 items-start gap-(--panel-gap,1.25rem) @4xl:grid-cols-[minmax(0,1fr)_23.25rem]">
        {sideFirst ? [aside, main] : [main, aside]}
      </div>
    </div>
  );
}
