"use client";

import { useEffect, useRef } from "react";

/**
 * Bring the section a link named (`/verify-business#calling-numbers`) into view once the page
 * has drawn it. The browser and the router both jump when the address changes, which on a screen
 * that loads first is before the section exists, so the reader is left at the top of the page.
 *
 * `ready` is true once everything above the section has its height. Once per visit: a later
 * refetch must not pull the page back.
 */
export function useScrollToHash(ready: boolean): void {
  const done = useRef(false);
  useEffect(() => {
    if (!ready || done.current) return;
    done.current = true;
    const id = window.location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView?.({ block: "start" });
  }, [ready]);
}
