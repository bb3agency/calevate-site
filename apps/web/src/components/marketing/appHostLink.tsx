import type { AnchorHTMLAttributes } from "react";

/**
 * A link from the public site to a page that lives on `app.` only (signup, invitations, the
 * OAuth callbacks: `infra/nginx/whyb.conf.template`, D-732). It is a plain `<a>`, not
 * `next/link`: the apex answers these paths with a 301 to `app.`, so `next/link`'s prefetch
 * and client navigation fetch the page's RSC payload across origins, the CSP's
 * `connect-src` refuses it, and the console shows "Failed to fetch RSC payload" before Next
 * falls back to a full load. A full navigation follows the 301 as a browser should.
 */
export function AppHostLink({ children, ...props }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
  return <a {...props}>{children}</a>;
}
