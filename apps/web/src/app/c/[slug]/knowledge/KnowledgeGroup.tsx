"use client";

import type { ReactNode } from "react";

import { EmptyState } from "@/components/console/emptyState";
import { Section } from "@/components/console/section";
import { formatCount } from "@/components/ui";

/** A list's first and last row bring room of their own; the heading and the panel already have it. */
export const ROWS_IN_PANEL = "[&>:is(ul,dl)]:-mt-2 [&>:is(ul,dl)]:-mb-2.5";

/** One kind of thing the agents were given: a heading with its count, then its rows. */
export function Group({
  title,
  count,
  hidden,
  info,
  status,
  children,
}: {
  title: string;
  count: number;
  /** A search left nothing in this group; the page says so once, not per group. */
  hidden: boolean;
  info?: ReactNode;
  status?: ReactNode;
  children: ReactNode;
}) {
  if (hidden) return null;
  return (
    <Section
      panel
      title={
        <>
          {title}
          {count > 0 ? (
            <span className="ml-2 text-meta font-normal tabular-nums text-ink-muted">
              {formatCount(count)}
            </span>
          ) : null}
        </>
      }
      headingLevel={3}
      info={info}
      action={status}
    >
      <div className={ROWS_IN_PANEL}>{children}</div>
    </Section>
  );
}

/** A list the search emptied: says so, and offers the way back. */
export function NoMatch({ message, onClear }: { message: string; onClear: () => void }) {
  return (
    <EmptyState
      variant="filtered"
      align="start"
      className="py-4"
      message={message}
      onClear={onClear}
      clearLabel="Clear the search"
    />
  );
}
