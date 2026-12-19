"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton } from "@/components/arc/feedback";
import { Panel } from "@/components/console/panel";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "@/components/ui";
import type { Review } from "@/lib/api/speaking";
import type { LanguageStyle } from "@/lib/api/spokenStyle";

import { waitingSummary } from "../describe";
import { PublishForm, PublishedBefore } from "../PublishForm";

/** The one step that reaches callers: what is about to change, who checked it, and Publish. */
export function PublishStep({
  review,
  view,
  onBack,
}: {
  review: Review;
  view: LanguageStyle;
  onBack: () => void;
}) {
  const [published, setPublished] = useState(false);
  const { left } = review.progress;
  const waiting = waitingSummary(review.progress);
  const goOn = left > 0 ? `Carry on, ${left} left` : null;
  return (
    <Panel className="max-w-3xl">
      {published ? (
        <div className="space-y-4" role="status">
          <div className="space-y-1">
            <h2 className="text-title text-ink">{view.name} is published</h2>
            <p className="text-body text-ink-muted">Live agents use the new words within a few minutes.</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {goOn ? <ActionButton onClick={onBack}>{goOn}</ActionButton> : null}
            <Link href="/admin/ops/how-agents-speak" className={goOn ? SECONDARY_BUTTON : PRIMARY_BUTTON}>
              Done
            </Link>
          </div>
        </div>
      ) : (
        <div className="space-y-5">
          <div className="space-y-1">
            <h2 className="text-title text-ink">{waiting || "Nothing new to publish"}</h2>
            <p className="max-w-prose text-body text-ink-muted">
              {!waiting
                ? "Callers already hear everything you decided."
                : left > 0
                  ? `Publishing sends only these to every live ${view.name} agent. The ${left} you have not checked stay as they are.`
                  : `Publishing sends them to every live ${view.name} agent within a few minutes.`}
            </p>
          </div>
          {waiting ? <PublishForm view={view} onPublished={() => setPublished(true)} /> : null}
          <div className="flex flex-wrap items-center gap-2">
            {goOn ? (
              <ActionButton variant="secondary" onClick={onBack}>
                {goOn}
              </ActionButton>
            ) : null}
          </div>
          <PublishedBefore view={view} />
        </div>
      )}
    </Panel>
  );
}
