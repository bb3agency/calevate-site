"use client";

/**
 * THE LAST BOUNDARY: a throw in the ROOT LAYOUT, where nothing of the app is left standing.
 *
 * `app/error.tsx` is a boundary around the root layout's CHILDREN, so it cannot catch the
 * root layout itself failing — the boundary would have to render inside the thing that
 * threw. `global-error.tsx` is Next's answer: it REPLACES the root layout, which is why it
 * must render its own `<html>` and `<body>`. Verified against the framework we ship rather
 * than from memory: `next@15.5.21`, `dist/client/components/builtin/global-error.js`, whose
 * own default does exactly that (`'use client'`, then `<html id="__next_error__">` with a
 * `<head>` and a `<body>`), and which is the screen this file exists to replace.
 *
 * Two consequences that shape everything below, and both are easy to get wrong:
 *
 * 1. **The root layout's `<html>` className is gone**, and with it the font variables. So
 *    the page names an explicit fallback font stack, because `--font-nilo` is no longer
 *    defined. (There is no theme class to restore: the product is light-only, D-471.)
 * 2. **The stylesheet may or may not have loaded.** On a client-side throw it is already in
 *    the document; on a root-layout failure during SSR it may not be. So the essential
 *    colours are ALSO written as inline styles off the same custom properties, with literal
 *    fallbacks — `var(--app, #fafafa)`. A last-resort screen that renders black text on a
 *    black background because a stylesheet 404'd is not a last resort.
 *
 * In development Next's error overlay takes over and this is not what you see; it is a
 * production surface, which is the other reason it carries its own belt and braces.
 */

import { useEffect } from "react";

import { FailureScreen } from "@/components/failureScreen";
import { LookMarker } from "@/components/lookMarker";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("[whyb] uncaught error in the root layout", {
      digest: error.digest,
      name: error.name,
      message: error.message,
    });
  }, [error]);

  return (
    <html lang="en">
      <body
        className="min-h-full antialiased"
        style={{
          background: "var(--app, #f3f7f4)",
          color: "var(--text, #10201a)",
          fontFamily:
            "var(--font-nilo), ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif",
        }}
      >
        {/* This document replaces the root layout and with it the layout's `metadata`, and
            an error boundary cannot export its own; React hoists this `<title>` instead
            (nextjs.org/docs/app/api-reference/file-conventions/error, "Global Error"). */}
        <title>Something went wrong — WHYB Voice</title>
        <LookMarker anywhere />
        <div className="flex min-h-dvh flex-col justify-center">
          <FailureScreen
            heading="WHYB Voice could not finish loading."
            error={error}
            reset={reset}
            exits={[{ href: "/", label: "Go to the homepage" }]}
          />
        </div>
      </body>
    </html>
  );
}
