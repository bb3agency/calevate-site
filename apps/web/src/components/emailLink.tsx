/**
 * A `mailto:` link whose markup React never hydrates.
 *
 * whybvoice.com is served through Cloudflare with Email Address Obfuscation on. It
 * rewrites every address in the server HTML — the text into a `__cf_email__` element
 * reading "[email protected]", the `href` into `/cdn-cgi/l/email-protection#…` — and
 * puts it back with a `defer` script
 * (developers.cloudflare.com/waf/tools/scrape-shield/email-address-obfuscation/, page
 * dated 3 Aug 2026). Our chunks are `async`, so React can hydrate before that script runs
 * and find an element where it rendered text: React error #418, and the whole root is
 * re-rendered on the client. A plain-text address fails even after decoding, because the
 * decoder leaves it as a separate text node beside the prose React rendered as one.
 *
 * Two layers, so the page is right whichever way the proxy behaves:
 *
 * - The link is `dangerouslySetInnerHTML`, which React adopts as it finds it and does not
 *   compare while hydrating. Whatever Cloudflare does inside it cannot raise #418.
 * - It sits between `<!--email_off-->` and `<!--/email_off-->`, the comment pair the same
 *   Cloudflare page documents for leaving an address alone, so a visitor sees the address
 *   and a working `mailto:` without waiting for the decode script.
 *
 * Rendering the address only after mount was the other standard answer; it was not taken
 * because a reader without script, and every crawler, would get no address at all on the
 * legal pages, which are required to publish one. Switching the feature off for the zone
 * in the Cloudflare dashboard (Security settings, or a configuration rule) also ends the
 * rewrite; this keeps the pages right whichever way that setting is left.
 */

import type { ReactNode } from "react";

import { lookup } from "@/lib/lookup";

const HTML_ESCAPES: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => lookup(HTML_ESCAPES, char) ?? char);
}

/** The markup inside the island. Exported for the tests, which read it as the proxy would. */
export function emailLinkHtml(address: string, className?: string): string {
  const href = escapeHtml(`mailto:${address}`);
  const classAttr = className ? ` class="${escapeHtml(className)}"` : "";
  return `<!--email_off--><a href="${href}"${classAttr}>${escapeHtml(address)}</a><!--/email_off-->`;
}

export function EmailLink({ address, className }: { address: string; className?: string }) {
  return <span dangerouslySetInnerHTML={{ __html: emailLinkHtml(address, className) }} />;
}

/**
 * An address as it appears in running prose. Deliberately loose — it only has to find the
 * addresses our own copy contains, and a miss renders as plain text, as before.
 */
const ADDRESS = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;

/**
 * Splits prose into its text and its addresses, each address becoming an `EmailLink`.
 * The characters a reader sees are unchanged, in order.
 */
export function withEmailLinks(
  text: string,
  { className, keyPrefix = "" }: { className?: string; keyPrefix?: string } = {},
): ReactNode[] {
  const out: ReactNode[] = [];
  let cursor = 0;
  for (const match of text.matchAll(ADDRESS)) {
    const at = match.index;
    // A trailing full stop belongs to the sentence, not the address.
    const address = match[0].replace(/\.+$/, "");
    if (at > cursor) out.push(text.slice(cursor, at));
    out.push(<EmailLink key={`${keyPrefix}${at}-${address}`} address={address} className={className} />);
    cursor = at + address.length;
  }
  if (cursor < text.length) out.push(text.slice(cursor));
  return out;
}
