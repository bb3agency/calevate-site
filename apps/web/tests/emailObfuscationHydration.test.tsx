import { act } from "@testing-library/react";
import type { ReactElement } from "react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EmailLink, emailLinkHtml, withEmailLinks } from "@/components/emailLink";
import { Closing } from "@/components/marketing/home/closing";
import { LEGAL_DOCUMENTS } from "@/lib/legal";
import { LegalDocumentPage } from "@/lib/legal/document";

import { stubApi } from "./harness";

/**
 * React error #418 on whybvoice.com: Cloudflare's Email Address Obfuscation rewrites every
 * address in the server HTML, and React hydrated the rewritten markup against what it
 * rendered. `cloudflareRewrite` does to a server render what the proxy does, as far as
 * hydration can tell: text addresses become a `__cf_email__` element, `mailto:` hrefs
 * become `/cdn-cgi/l/email-protection#…`, and nothing between `email_off` comments or
 * inside a `<script>` is touched. Hydration then runs before the decode script, which is
 * the order the live site's `async` chunks and Cloudflare's `defer` script allow.
 */

const ADDRESS = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const PROTECTED = /<!--email_off-->[\s\S]*?<!--\/email_off-->|<script[\s\S]*?<\/script>/g;

function rewriteChunk(html: string): string {
  return html
    .replace(/href="mailto:[^"]*"/g, 'href="/cdn-cgi/l/email-protection#00"')
    .replace(/(>[^<]*)/g, (text) =>
      text.replace(
        ADDRESS,
        '<a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="00">[email&#160;protected]</a>',
      ),
    );
}

function cloudflareRewrite(html: string): string {
  let out = "";
  let cursor = 0;
  for (const match of html.matchAll(PROTECTED)) {
    out += rewriteChunk(html.slice(cursor, match.index)) + match[0];
    cursor = match.index + match[0].length;
  }
  return out + rewriteChunk(html.slice(cursor));
}

/** Server-render, rewrite as the proxy would, hydrate; returns what React reported. */
async function hydrateThroughProxy(tree: ReactElement): Promise<{ errors: unknown[]; root: HTMLElement }> {
  const root = document.createElement("div");
  root.innerHTML = cloudflareRewrite(renderToString(tree));
  document.body.append(root);
  const errors: unknown[] = [];
  await act(async () => {
    hydrateRoot(root, tree, {
      onRecoverableError: (error) => errors.push(error),
      onCaughtError: (error) => errors.push(error),
      onUncaughtError: (error) => errors.push(error),
    });
  });
  return { errors, root };
}

afterEach(() => {
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("email addresses survive Cloudflare's obfuscation without a hydration error", () => {
  it.each(LEGAL_DOCUMENTS.map((doc) => [doc.slug, doc] as const))("/legal/%s", async (_slug, doc) => {
    stubApi({});
    const { errors, root } = await hydrateThroughProxy(<LegalDocumentPage doc={doc} />);
    expect(errors).toEqual([]);
    // What the proxy would have hidden is still a working link.
    expect(root.querySelector('main a[href^="mailto:"]')).not.toBeNull();
    expect(root.querySelector(".__cf_email__")).toBeNull();
  });

  it("the home page's closing offer", async () => {
    const { errors, root } = await hydrateThroughProxy(<Closing />);
    expect(errors).toEqual([]);
    expect(root.querySelector(".__cf_email__")).toBeNull();
  });

  it("the rewrite this test simulates does break a plain address (the test can fail)", async () => {
    const { errors } = await hydrateThroughProxy(<p>Write to {"support@whybvoice.com"} today.</p>);
    expect(errors.length).toBeGreaterThan(0);
  });
});

describe("EmailLink", () => {
  it("wraps the whole link in Cloudflare's documented exclusion comments", () => {
    expect(emailLinkHtml("support@whybvoice.com", "x")).toBe(
      '<!--email_off--><a href="mailto:support@whybvoice.com" class="x">support@whybvoice.com</a><!--/email_off-->',
    );
  });

  it("escapes what it puts into raw HTML", () => {
    expect(emailLinkHtml('a"b@c.de', "<x>")).toBe(
      '<!--email_off--><a href="mailto:a&quot;b@c.de" class="&lt;x&gt;">a&quot;b@c.de</a><!--/email_off-->',
    );
  });

  it("leaves the reader's text unchanged and keeps the sentence's full stop outside", () => {
    const html = renderToString(
      <p>{withEmailLinks("Umesh J, support@whybvoice.com. Or legal@whybvoice.com")}</p>,
    );
    const doc = new DOMParser().parseFromString(html, "text/html");
    expect(doc.body.textContent).toBe("Umesh J, support@whybvoice.com. Or legal@whybvoice.com");
    expect([...doc.querySelectorAll("a")].map((a) => a.getAttribute("href"))).toEqual([
      "mailto:support@whybvoice.com",
      "mailto:legal@whybvoice.com",
    ]);
    expect(renderToString(<EmailLink address="a@b.co" />)).toContain("<!--email_off-->");
  });
});
