import Link from "next/link";
import type { ReactNode } from "react";

import { ArrowRight } from "lucide-react";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import { CARD_LINK, INLINE_LINK, NUDGE_ARROW } from "@/components/marketing/pageShell";
import { tierLabel, headlineVoice, type PublicRateCard } from "@/lib/api/rateCard";
import { lookup } from "@/lib/lookup";
import { COMPLIANCE_INVARIANTS } from "@/lib/marketing/compliance";
import { WORKED_MONTH_CAVEAT, workedMonthRows } from "@/lib/workedMonth";

/**
 * The blocks the content pages, the compare pages and the sales sheet share (W11.2, W11.3,
 * W11.7). Each one restates nothing: the worked month is the server's (`worked_month` on the
 * public rate card), the four dial rules are `lib/marketing/compliance` verbatim, and every
 * legal sentence is a link to the document that says it.
 */

/** A month priced from the live card, or a pointer to `/pricing` when the card is unavailable. */
export function WorkedMonthBand({ card, id = "worked-month" }: { card: PublicRateCard | null; id?: string }) {
  const month = card?.worked_month ?? null;
  return (
    <Chapter tone="raised">
      <Band id={id} eyebrow="What a month costs" title="One month, everything in it">
        {card !== null && month ? (
          <>
            <dl className={`${HOME.contentGap} grid max-w-5xl grid-cols-1 ${HOME.itemGap} lg:grid-cols-2`}>
              {workedMonthRows(month, headlineVoice(card), {
                clear: tierLabel(card, "clear"),
                studio: tierLabel(card, "studio"),
              }).map((row) => (
                <div key={row.voice} className={HOME.panel}>
                  <dt className={`${HOME.itemTitle} font-semibold text-pretty text-ink tabular-nums`}>
                    {row.headline}
                  </dt>
                  <dd className={`mt-2 text-pretty text-ink-muted tabular-nums ${HOME.bodySm}`}>
                    {row.breakdown}
                  </dd>
                </div>
              ))}
            </dl>
            <p className={`mt-6 max-w-3xl text-pretty text-ink-muted ${HOME.bodySm}`}>
              {WORKED_MONTH_CAVEAT} There is no GST on top.{" "}
              <Link href="/pricing" className={INLINE_LINK}>
                The whole rate card
              </Link>
              .
            </p>
          </>
        ) : (
          <p className={`${HOME.ledeGap} max-w-3xl text-pretty text-ink-muted ${HOME.body}`}>
            The rate card could not be loaded just now, so this page shows no price rather than
            an old one.{" "}
            <Link href="/pricing" className={INLINE_LINK}>
              See the pricing page
            </Link>
            .
          </p>
        )}
      </Band>
    </Chapter>
  );
}

/** Where each rule is written down: a section of a published legal document. */
const RULE_SOURCES: Record<string, { href: string; label: string }> = {
  "9am to 9pm, always": { href: "/legal/acceptable-use#hours", label: "Calling hours" },
  "Do-not-call is checked first": { href: "/legal/acceptable-use#dnd", label: "Do-not-call" },
  "It never denies being an AI": { href: "/legal/acceptable-use#disclosure", label: "Disclosure" },
  "Recordings are kept for at least 90 days": { href: "/legal/privacy#retention", label: "Retention" },
};

/** The four rules every call keeps, each linked to the document that states it. */
export function DialRulesBand({ id = "rules", tone = "app" }: { id?: string; tone?: "app" | "raised" }) {
  return (
    <Chapter tone={tone}>
      <Band
        id={id}
        eyebrow="The rules"
        title="What every call keeps to"
        lede="These hold whatever you set up, and the legal documents say them in full."
      >
        <dl className={`${HOME.contentGap} grid ${HOME.itemGap} md:grid-cols-2`}>
          {COMPLIANCE_INVARIANTS.map(({ title, body }) => {
            const source = lookup(RULE_SOURCES, title);
            return (
              <div key={title} className={HOME.panel}>
                <dt className={`${HOME.itemTitle} font-semibold text-balance text-ink`}>{title}</dt>
                <dd className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>
                  {body}
                  {source ? (
                    <>
                      {" "}
                      <Link href={source.href} className={INLINE_LINK}>
                        {source.label}, in full
                      </Link>
                    </>
                  ) : null}
                </dd>
              </div>
            );
          })}
        </dl>
      </Band>
    </Chapter>
  );
}

/**
 * A section in Telugu, written by the founder (no machine translation). A page carries one
 * only once its text exists; until then nothing is rendered, not a placeholder.
 */
export interface TeluguCopy {
  readonly heading: string;
  readonly paragraphs: readonly string[];
}

export function TeluguBand({ id, copy }: { id: string; copy: TeluguCopy | null }) {
  if (copy === null) return null;
  return (
    <Chapter tone="brand">
      <section id={id} lang="te" className="scroll-mt-20">
        <h2 className="max-w-4xl text-[1.875rem] leading-[1.25] font-semibold text-balance text-ink sm:text-[2.5rem]">
          {copy.heading}
        </h2>
        <div className={`${HOME.ledeGap} max-w-3xl space-y-4 text-pretty text-ink ${HOME.body}`}>
          {copy.paragraphs.map((paragraph) => (
            <p key={paragraph}>{paragraph}</p>
          ))}
        </div>
      </section>
    </Chapter>
  );
}

/** A row of onward links, for the bottom of a content page. */
export function NextReads({
  id = "read-next",
  links,
}: {
  id?: string;
  links: readonly { href: string; title: string; body: string }[];
}) {
  return (
    <Chapter tone="app">
      <Band id={id} eyebrow="Read next" title="Where to go from here">
        <ul className={`${HOME.contentGap} grid gap-3 sm:grid-cols-2`}>
          {links.map((link) => (
            <li key={link.href}>
              <Link href={link.href} className={CARD_LINK}>
                <span className="flex items-start justify-between gap-2 text-lg font-semibold text-ink">
                  {link.title}
                  <ArrowRight aria-hidden className={`${NUDGE_ARROW} mt-1.5 text-ink-faint`} />
                </span>
                <span className="mt-1.5 text-base text-pretty text-ink-muted">{link.body}</span>
              </Link>
            </li>
          ))}
        </ul>
      </Band>
    </Chapter>
  );
}

/** A claim beside how it is kept and where it is written down: the trust and sales pages. */
export interface Kept {
  readonly claim: string;
  readonly how: ReactNode;
  readonly source?: { readonly href: string; readonly label: string };
}

export function KeptList({ items }: { items: readonly Kept[] }) {
  return (
    <dl className={`${HOME.contentGap} divide-y divide-line overflow-hidden rounded-2xl border border-line bg-surface shadow-card`}>
      {items.map((item) => (
        <div key={item.claim} className="grid gap-2 p-5 sm:p-7 lg:grid-cols-[1fr_1.4fr] lg:gap-10">
          <dt className={`${HOME.itemTitle} font-semibold text-balance text-ink`}>{item.claim}</dt>
          <dd className={`text-pretty text-ink-muted ${HOME.bodySm}`}>
            {item.how}
            {item.source ? (
              <>
                {" "}
                <Link href={item.source.href} className={INLINE_LINK}>
                  {item.source.label}
                </Link>
              </>
            ) : null}
          </dd>
        </div>
      ))}
    </dl>
  );
}
