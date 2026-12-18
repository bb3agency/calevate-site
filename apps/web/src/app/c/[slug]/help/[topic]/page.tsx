"use client";

import Link from "next/link";
import { use } from "react";

import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { NoticeBox, PRIMARY_BUTTON } from "@/components/ui";
import { useClientRealm } from "@/lib/api/session";
import { helpPage } from "@/lib/helpPages";

/** `/c/{slug}/help/{topic}`: one "How WHYB Voice works" page, with the date it was checked. */
export default function HelpTopicPage({ params }: { params: Promise<{ slug: string; topic: string }> }) {
  const { slug, topic } = use(params);
  const { href } = useClientRealm();
  const page = helpPage(topic);
  const back = { href: href(`/c/${slug}/help`), label: "How WHYB Voice works" };
  if (!page) {
    return (
      <>
        <PageTop back={back} />
        <Panel>
          <NoticeBox tone="neutral" title="That page is not here">
            Pick one from the list.
          </NoticeBox>
        </Panel>
      </>
    );
  }
  return (
    <>
      <PageTop back={back} title={page.title} summary={page.line} />
      <PageStack>
        <Panel as="section">
          {/* The points are in the order an owner does them: side by side where there is room. */}
          <ol className="grid grid-cols-1 gap-x-8 gap-y-4 lg:auto-cols-fr lg:grid-flow-col">
            {page.points.map((point, index) => (
              <li key={point} className="flex gap-3 text-body text-ink lg:flex-col lg:gap-2">
                <span
                  aria-hidden
                  className="flex size-6 shrink-0 items-center justify-center rounded-md bg-brand-soft text-meta font-semibold tabular-nums text-brand-strong"
                >
                  {index + 1}
                </span>
                <span className="min-w-0 pt-px [text-wrap:pretty] lg:pt-0">{point}</span>
              </li>
            ))}
          </ol>
          <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-3 border-t border-line pt-4">
            <Link href={href(`/c/${slug}${page.next.path}`)} className={PRIMARY_BUTTON}>
              {page.next.label}
            </Link>
            <p className="text-meta text-ink-muted">Updated {page.updated}</p>
          </div>
        </Panel>
      </PageStack>
    </>
  );
}
