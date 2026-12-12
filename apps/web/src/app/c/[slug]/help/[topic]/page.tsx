"use client";

import Link from "next/link";
import { use } from "react";

import { PageHeader } from "@/components/console/pageHeader";
import { NoticeBox, SECONDARY_BUTTON } from "@/components/ui";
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
      <div className="max-w-2xl space-y-6 pb-12">
        <PageHeader back={back} />
        <NoticeBox tone="neutral" title="That page is not here">
          Pick one from the list.
        </NoticeBox>
      </div>
    );
  }
  return (
    <article className="max-w-2xl space-y-6 pb-12">
      <PageHeader back={back} title={page.title} description={page.line} meta={`Updated ${page.updated}`} />
      <ol className="list-decimal space-y-2 pl-5 text-body text-ink marker:text-ink-faint">
        {page.points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ol>
      <Link href={href(`/c/${slug}${page.next.path}`)} className={SECONDARY_BUTTON}>
        {page.next.label}
      </Link>
    </article>
  );
}
