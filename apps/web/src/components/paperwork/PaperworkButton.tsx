"use client";

import type { ReactNode } from "react";

import { usePaperwork } from "./context";

/**
 * The way on from a paperwork refusal, as a button that opens its acceptance in place: a link
 * to the Agreements or Verify screen would lead a trial account to a screen its sidebar hides.
 * `rule` is the refusal's own rule name; `retry` runs the refused action again once accepted.
 */
export function PaperworkButton({
  rule,
  retry,
  className,
  children,
}: {
  rule: string;
  retry?: () => void;
  className?: string;
  children: ReactNode;
}) {
  const offer = usePaperwork();
  return (
    <button type="button" className={className} onClick={() => offer(rule, retry)}>
      {children}
    </button>
  );
}
