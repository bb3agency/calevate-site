"use client";

import { usePathname } from "next/navigation";

import { lookIn, lookFor } from "@/lib/look";

/**
 * Puts the route's look in the document, where `look.css` finds it with
 * `:root:has([data-look="whyb"])`. On `:root` the tokens reach what is drawn outside the page
 * (dialogs, menus, toasts and Pip are portals into `document.body`).
 *
 * Rendered, not set by an effect: the server's HTML already carries it, so there is no flash,
 * and it changes in the same commit as the page. Mount once per realm, above the session
 * gates, whose own waiting and refusal screens must match the page they stand in for.
 */
export function LookMarker({
  anywhere = false,
}: {
  /**
   * For a page that can stand at any address (not found, a failed render): the look wherever
   * it stands, except where campaigns are left alone.
   */
  anywhere?: boolean;
}) {
  const pathname = usePathname();
  return (
    <span
      hidden
      data-look={anywhere ? lookIn(EVERY_ROUTE, pathname) : lookFor(pathname)}
    />
  );
}

const EVERY_ROUTE = [{ path: "/" }];
