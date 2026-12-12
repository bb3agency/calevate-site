/**
 * The chrome and the rhythm every public marketing page shares.
 *
 * ## Why a component and not a route-group layout
 *
 * A Next layout would be the obvious answer and is the wrong one here for one measurable
 * reason: `tests/a11y.test.tsx` renders each `page.tsx` WITHOUT its layout (that is how
 * the App Router composes them, and how the rest of the suite renders screens). A layout
 * would therefore sweep eight marketing pages with no header, no navigation and no
 * footer — the exact parts where the keyboard and screen-reader barriers live. As a
 * component the chrome is part of the page under test.
 *
 * The second reason is smaller and still real: `/` would have to move into a route group
 * to share a layout with the rest, which renames the key every guard in this suite uses
 * for the homepage.
 *
 * ## What lives here
 *
 * The shell, the four spacing tokens and the call-to-action classes — ONE definition each.
 * They were local constants in `app/page.tsx` when there was one marketing page; eight
 * copies of `py-16 sm:py-20 lg:py-24` is precisely the drift CLAUDE.md's "one way per
 * problem" rule is about, and the one that falls behind is never the one you are editing.
 */

import type { ReactNode } from "react";
import Link from "next/link";

import { ArrowRight } from "lucide-react";

import { BrandLockup } from "@/components/brand";
import { SkipLink } from "@/components/ui";
import { MAIN_CONTENT_ID } from "@/lib/mainContent";
import { LEGAL_DOCUMENTS } from "@/lib/legal";
import { PUBLIC_ROUTES } from "@/lib/site";

import { SmoothScroll } from "./motion";
import { NAV_ROUTES, SiteHeader } from "./siteHeader";

/**
 * The content column. The steps are deliberately small (1152 → 1280 → 1440): past roughly
 * 75 characters a line gets hard to track back from, which is why the paragraphs inside
 * keep their own `max-w-2xl` regardless of what this does.
 */
export const SHELL =
  "mx-auto w-full max-w-6xl px-5 sm:px-6 xl:max-w-7xl 2xl:max-w-[90rem]";

/**
 * A band's vertical rhythm. It still steps DOWN on a phone for the reason it always did —
 * vertical air is the one thing a 360px reader has least of, and a dozen bands at desktop
 * spacing spend a thousand pixels of their scroll on nothing.
 *
 * RAISED 64/80/96 -> 80/96/128 (9 Sep 2026) BECAUSE THE PAGES GOT SHORTER, not despite it.
 * The content cut removed ~1,700 words of prose across the eight public pages, and the
 * measurement afterwards was the argument: `/pricing` lost 29% of its WORDS and only 11%
 * of its HEIGHT, because once the prose is gone a section is mostly padding. The "dozen
 * bands" the old value was defending against is also no longer the shape — the cut left
 * fewer, denser bands, so each one can afford more air than when they were many and long.
 *
 * DELIBERATELY NOT the homepage's `HOME.chapter` (96/128/160). That scale is for a page
 * somebody is SCANNING while deciding; these are pages somebody OPENED, having already
 * decided to read. One step below the landing page, one step above where they were.
 */
export const SECTION = "py-20 sm:py-24 lg:py-32";

/**
 * A card. 20px of padding on a phone rather than 24px, for `tests/responsive.test.ts`'s
 * reason: inside a `px-5` shell, a flat `p-6` spends 88px of a 360px viewport on gutter
 * before any words.
 */
export const CARD = "rounded-2xl border border-line bg-surface p-5 shadow-card sm:p-6";

/** The grid under a band's heading block. One gap, one top margin, everywhere. */
export const GRID = "mt-10 grid gap-4 sm:mt-12";

/**
 * ONE DOOR, ONE NAME FOR IT.
 *
 * `/signup` used to be reached under four different labels, which is CLAUDE.md's "two ways
 * of doing one thing" defect on a surface where it also costs conversion: a reader cannot
 * tell whether four buttons are four things or one. The label is the founder's decision of
 * 5 Sep 2026 (it displaced the same morning's "See how it works", which survives as the
 * hero's secondary). "Create a workspace" is banned outright — it names a noun a
 * first-time visitor does not have and would not want. Sentence case follows GOV.UK's
 * button guidance, "write button text in sentence case, describing the action it performs"
 * (alphagov/govuk-design-system `main`, `src/components/button/index.md`, read 1 Sep 2026).
 */
export const CTA_LABEL = "Get started";

/*
 * 16px, not 14px, since the 9 Sep 2026 density pass. The button was set at the console's
 * control size on a page whose body copy is now 18–20px, which made the one thing the page
 * is asking for the smallest type in the block it sits in. The padding grew with it so the
 * shape is unchanged; every marketing page shares this constant, and that is the point.
 */

export const CTA_PRIMARY =
  "group press inline-flex items-center gap-2 rounded-full bg-action px-7 py-3.5 text-base font-semibold text-on-action shadow-card hover:bg-action-hover hover:shadow-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong focus-visible:ring-offset-2 focus-visible:ring-offset-app";

export const CTA_SECONDARY =
  "press inline-flex items-center gap-2 rounded-full border border-line bg-surface px-7 py-3.5 text-base font-semibold text-ink hover:border-brand/50 hover:bg-brand-soft/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong focus-visible:ring-offset-2 focus-visible:ring-offset-app";

/**
 * The arrow inside a call to action or a card link, which nudges toward where the link
 * goes when its `group` is hovered. `transition-transform` alone, so the nudge never
 * inherits the colour timing of the control around it.
 */
export const NUDGE_ARROW =
  "h-4 w-4 shrink-0 transition-transform duration-(--duration-fast) ease-out group-hover:translate-x-0.5";

/**
 * A pill link in an "On this page" row or a list of documents. Its own tap-target floor,
 * because at `text-sm` with `py-2` the pill is 36px — short of the 44px a thumb needs.
 */
export const PILL_LINK =
  "press inline-flex items-center gap-2 rounded-full border border-line bg-surface px-3.5 py-2 text-sm font-medium text-ink-muted hover:border-brand/50 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong focus-visible:ring-offset-2 focus-visible:ring-offset-app touch:min-h-11";

/**
 * A whole card that is one link. No `press` scale: a card-sized surface shrinking reads as
 * the grid wobbling, so the press is a tint and the hover is a lift in shadow.
 */
export const CARD_LINK =
  "group flex h-full flex-col rounded-2xl border border-line bg-surface p-5 shadow-card transition-[border-color,box-shadow,background-color] duration-(--duration-base) ease-out hover:border-brand/50 hover:shadow-raised active:bg-brand-soft/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong focus-visible:ring-offset-2 focus-visible:ring-offset-app";

/** An inline link in body copy, in one place so eight pages cannot spell it eight ways. */
export const INLINE_LINK =
  "rounded-sm font-semibold text-brand-strong underline underline-offset-2 transition-colors duration-(--duration-fast) ease-out hover:text-brand-deep focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong dark:text-brand-bright dark:hover:text-brand-bright";

/**
 * The small label above a band, in sentence case and the brand ink, with no rule, number or
 * letter-spacing. We do not number sections because a running "01 / 02" turns a page that
 * is scanned into one that pretends to be read in order (D-771), and the tracked capitals
 * and hairline were a second and third way of saying "label" that the size already said.
 */
export function Eyebrow({
  tone = "default",
  children,
}: {
  /**
   * `inverse` is for the one band that sits on a dark ground (`brand-deep`). The default
   * `text-brand-strong` is 1.24:1 there, so the inverted treatment is part of the primitive.
   * `text-white/80` on `--brand-deep` is 6.03:1.
   */
  tone?: "default" | "inverse";
  children: ReactNode;
}) {
  const label = tone === "inverse" ? "text-white/80" : "text-brand-strong dark:text-brand-bright";
  return <p className={`text-sm font-semibold ${label}`}>{children}</p>;
}

/**
 * The opening block of an interior page: what this page is, and one sentence on why the
 * reader should care. Deliberately not the homepage hero — an interior page's job is depth,
 * so it states its subject and gets on with it rather than making the pitch again.
 */
export function PageIntro({
  eyebrow,
  title,
  lede,
  children,
}: {
  eyebrow: string;
  title: string;
  lede: string;
  children?: ReactNode;
}) {
  return (
    <section className="relative isolate overflow-hidden border-b border-line">
      <div aria-hidden className="pointer-events-none absolute inset-0 z-below">
        <div className="mk-grid-lines absolute inset-0" />
      </div>
      <div className={`${SHELL} pt-10 pb-12 sm:pt-16 sm:pb-20 lg:pt-20 lg:pb-24`}>
        <Eyebrow>{eyebrow}</Eyebrow>
        <h1 className="mt-4 max-w-4xl text-[2.25rem] leading-[1.08] font-semibold tracking-tight text-balance text-ink sm:text-5xl sm:leading-[1.05] lg:text-[3.5rem] lg:leading-[1.03]">
          {title}
        </h1>
        <p className="mt-5 max-w-2xl text-lg text-pretty text-ink-muted sm:mt-6 sm:text-xl">
          {lede}
        </p>
        {children}
      </div>
    </section>
  );
}

/**
 * The closing offer, repeated at the foot of every interior page.
 *
 * Same door, same label, same two reassurances as the homepage — both of which are shipped
 * facts rather than commercial promises: a person approves what the agent may say
 * (`apps/api/kb/service.py:437::approve_source`, `apps/api/agents/service.py:1193`), and a
 * campaign is a draft until somebody launches it (`apps/api/campaigns/service.py:1199`).
 */
export function ClosingCta({ line }: { line: string }) {
  return (
    <section className="border-t border-line bg-surface/40">
      <div className={`${SHELL} ${SECTION}`}>
        <div className="rounded-2xl border border-line bg-surface p-6 shadow-card sm:p-10">
          <h2 className="max-w-3xl text-2xl font-semibold tracking-tight text-balance text-ink sm:text-3xl lg:text-4xl">
            {line}
          </h2>
          <p className="mt-4 max-w-2xl text-base text-pretty text-ink-muted">
            Tell us what your callers ring about and what you need written down
            about each one. You approve the agent before it goes live, and
            nothing calls a customer until you launch it.
          </p>
          <div className="mt-7 flex flex-wrap items-center gap-3">
            <Link href="/signup" className={CTA_PRIMARY}>
              {CTA_LABEL}
              <ArrowRight aria-hidden className={NUDGE_ARROW} />
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}

/** The pages the footer offers beyond the header's, derived from `lib/site.footerLabel`. */
export const FOOTER_ROUTES: readonly { href: string; label: string }[] = PUBLIC_ROUTES.flatMap(
  (route) => (route.footerLabel ? [{ href: route.path, label: route.footerLabel }] : []),
);

/**
 * The footer.
 *
 * Two navigation landmarks, both DERIVED rather than typed out. The legal list comes from
 * `LEGAL_DOCUMENTS` because a hand-written copy is a second enumeration of the eight
 * documents and the one that falls behind is the footer — precisely the surface a payment
 * aggregator's reviewer checks before approving a merchant account. The site list comes
 * from `NAV_ROUTES` for the same reason, one tier up: a page added to the header and
 * forgotten here is a page with one way in.
 */
export function MarketingFooter() {
  return (
    <footer className="border-t border-line">
      <div className={`${SHELL} flex flex-col gap-6 py-10`}>
        <div className="flex items-center">
          <BrandLockup height={52} />
        </div>
        {/* "Site", not "Pages": the header's own nav is already named "Pages", and axe's
            `landmark-unique` rule is about a screen-reader user being able to tell two
            landmarks of the same role apart by name. */}
        <nav aria-label="Site">
          <ul className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
            <li>
              <Link
                href="/"
                className="inline-block rounded-sm py-1 text-ink-muted underline-offset-4 transition-colors duration-(--duration-fast) ease-out hover:text-ink hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong touch:py-3.5"
              >
                Home
              </Link>
            </li>
            {NAV_ROUTES.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className="inline-block rounded-sm py-1 text-ink-muted underline-offset-4 transition-colors duration-(--duration-fast) ease-out hover:text-ink hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong touch:py-3.5"
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <nav aria-label="More">
          <ul className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
            {FOOTER_ROUTES.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className="inline-block rounded-sm py-1 text-ink-muted underline-offset-4 transition-colors duration-(--duration-fast) ease-out hover:text-ink hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong touch:py-3.5"
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <nav aria-label="Legal">
          {/*
           * `inline-block py-1` plus `touch:py-3.5`: see `tests/responsive.test.ts`'s "a
           * navigation link's tap target", which pins this exact shape. `py-1` puts a 16px
           * line box in a 24px target, which clears WCAG 2.2 SC 2.5.8's AA minimum and is
           * still a poor box for a thumb; 14px either side makes it 44px, the SC 2.5.5
           * (Enhanced) size the Understanding document recommends for important links.
           * `touch:` is the `pointer: coarse` variant declared in globals.css, so desktop
           * density is untouched.
           */}
          <ul className="flex flex-wrap gap-x-5 gap-y-2 text-xs">
            {LEGAL_DOCUMENTS.map((doc) => (
              <li key={doc.slug}>
                <Link
                  href={`/legal/${doc.slug}`}
                  className="inline-block rounded-sm py-1 text-ink-faint underline-offset-4 transition-colors duration-(--duration-fast) ease-out hover:text-ink hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-strong touch:py-3.5"
                >
                  {doc.title}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <p className="text-xs text-ink-faint">
          WHYB Voice — AI phone agents for Indian businesses.
        </p>
      </div>
    </footer>
  );
}

/**
 * A whole marketing page: smooth scroll, the marketing visual layer, the header, a `<main>`
 * and the footer.
 *
 * `data-marketing-root` is what lets `globals.css` hand the document its scrollbar back and
 * paint the marketing-only tokens without either rule reaching the fixed app shells under
 * /c and /admin, and it must be the OUTERMOST element for the `:has()` selector to fire.
 */
export function MarketingPage({ children }: { children: ReactNode }) {
  return (
    // `SmoothScroll` renders a context provider and no element of its own, so the marketing
    // root below is still the outermost ELEMENT — which is what the `:has()` rule and
    // `publicLanding.test.tsx` both require.
    <SmoothScroll>
      <div data-marketing-root className="bg-app text-ink">
        {/* At `xl` the header puts ten links ahead of the content on every page. */}
        <SkipLink />
        <SiteHeader />
        <main id={MAIN_CONTENT_ID} tabIndex={-1} className="focus:outline-none">
          {children}
        </main>
        <MarketingFooter />
      </div>
    </SmoothScroll>
  );
}
