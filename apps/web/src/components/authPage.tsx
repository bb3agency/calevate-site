"use client";

/**
 * The frame every authentication screen sits in. Presentation only — no session, no realm.
 *
 * One calm surface: the wordmark, the form in a card, and — on the client realm's screens
 * at desktop width — a panel showing the product the person is signing in to. The panel
 * is real console UI with illustrative data (`authShowcase.tsx`), never a stock picture,
 * and it is hidden below `lg`. Behind everything on the public doors runs the voice field
 * (`illustration/voiceWave.tsx`), on a phone and a desktop alike: lanes of ASCII speech
 * waveforms, dimmed behind the form column and the header and footer, under an opaque card.
 *
 * `/auth/**`, `/signup` and the admin door are outside both app shells: `/c` and `/admin`
 * each own a `fixed inset-0` layout and an auth page has neither. `globals.css` sets
 * `html, body { overflow: hidden }` for those shells, so a page that simply grows is
 * silently clipped at the fold — and on a sign-in page the clipped part is the password
 * field. Hence `flex-1 min-h-0 overflow-y-auto` on the outermost box.
 */

import type { ReactNode } from "react";

import Link from "next/link";

import { BrandWordmark } from "@/components/brand";
import { LookMarker } from "@/components/lookMarker";
import { VoiceWave } from "@/components/illustration/voiceWave";
import { OfflineBanner } from "@/components/offline";

export function AuthPageFrame({
  /** Names the realm under the wordmark, so an operator can see which door they are at. */
  realmLabel,
  /** Shown beside the form from `lg` up; omitted, the form is centred on its own. */
  aside,
  /** `wide` for a form with more than a couple of fields (the workspace setup). */
  width = "narrow",
  ground = "app",
  children,
}: {
  realmLabel: string;
  aside?: ReactNode;
  width?: "narrow" | "wide";
  /**
   * `surface` for a signed-in settings page, which reads as part of the console: it stands
   * on the console's own `--page` ground (white in the khata look, the canvas under its white
   * panels in the WHYB look). `app` for the public doors, where the form is a bounded card
   * that needs the ground to stand on.
   */
  ground?: "app" | "surface";
  children: ReactNode;
}) {
  return (
    <div
      className={`isolate flex min-h-0 flex-1 flex-col overflow-y-auto ${ground === "surface" ? "bg-(--page)" : "bg-app"}`}
    >
      {/* The public doors only: on `surface` the frame is a signed-in settings page that
          reads as part of the console, where a moving field is noise. `isolate` makes this
          box the stacking context, so the field's `z-below` paints above its background and
          below everything else in it. */}
      {ground === "app" ? <VoiceWave className={aside ? "voice-field--split" : ""} /> : null}
      {/* Offline matters MORE here than inside the consoles: a sign-in that cannot reach
          the API fails with a message about the request, and a person who cannot see that
          their connection is gone reads it as "my password is wrong". */}
      <LookMarker />
      <OfflineBanner />
      <div
        className={`flex flex-1 flex-col ${
          aside ? "lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]" : ""
        }`}
      >
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center justify-between gap-4 px-5 pt-5 sm:px-8 sm:pt-7">
            {/* The wordmark is the link's whole content, so its `alt` is the link's
                accessible name — "WHYB Voice". */}
            <Link
              href="/"
              className={`flex items-center rounded-md touch:min-h-11 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 ${ground === "surface" ? "focus-visible:ring-offset-(--page)" : "focus-visible:ring-offset-app"}`}
            >
              <BrandWordmark height={36} />
            </Link>
            <span className="text-meta font-medium text-ink-muted">{realmLabel}</span>
          </header>
          <main
            className={`mx-auto flex w-full flex-1 flex-col justify-start px-5 py-8 sm:justify-center sm:py-10 sm:px-8 ${
              width === "wide" ? "max-w-xl" : "max-w-[25rem]"
            }`}
          >
            {children}
          </main>
          <footer className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1 px-5 pb-6 text-meta text-ink-muted">
            <Link href="/legal/privacy" className="inline-flex items-center py-1 underline-offset-2 hover:underline touch:min-h-11">
              Privacy
            </Link>
            <Link href="/legal/terms" className="inline-flex items-center py-1 underline-offset-2 hover:underline touch:min-h-11">
              Terms
            </Link>
          </footer>
        </div>
        {aside ? (
          <aside className="relative hidden min-w-0 overflow-hidden border-l border-line bg-brand-soft lg:flex lg:flex-col lg:justify-center">
            {aside}
          </aside>
        ) : null}
      </div>
    </div>
  );
}

/** The card a form sits in: one hairline, generous padding, no shadow (a resting panel has none). */
export function AuthCard({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-xl border border-line bg-surface p-5 sm:p-7">
      {children}
    </div>
  );
}

/** The screen's one heading and the sentence under it. */
export function AuthHeading({ title, lead }: { title: string; lead?: ReactNode }) {
  return (
    <div className="mb-6 space-y-1.5">
      <h1 className="text-balance text-2xl font-semibold tracking-tight text-ink">{keepHyphenatedWhole(title)}</h1>
      {lead ? <p className="text-body text-ink-muted">{lead}</p> : null}
    </div>
  );
}

/**
 * A balanced heading breaks at a hyphen when that evens the lines, which on a narrow card
 * leaves "sign-" on one line and "in" on the next. Each hyphenated word is kept on one
 * line instead; the heading's text is unchanged.
 */
function keepHyphenatedWhole(title: string): ReactNode {
  return title.split(/(\S+-\S+)/).map((part, i) =>
    i % 2 === 1 ? (
      <span key={i} className="whitespace-nowrap">
        {part}
      </span>
    ) : (
      part
    ),
  );
}
