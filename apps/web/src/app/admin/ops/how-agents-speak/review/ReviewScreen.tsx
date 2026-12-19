"use client";

import { useEffect, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { ProblemNotice, RestrictionNote, Skeleton } from "@/components/ui";
import { useReview, type Review } from "@/lib/api/speaking";
import { useSpokenStyle, type LanguageStyle } from "@/lib/api/spokenStyle";

import { PublishStep } from "./PublishStep";
import { ReviewCard } from "./ReviewCard";

const HOME = { href: "/admin/ops/how-agents-speak", label: "How agents speak" };

/**
 * One language, one item at a time (D-1137). What is decided waits until it is published, so a
 * reviewer can stop at any item, come back to it, and publish whatever is done so far.
 */
export function ReviewScreen({
  language,
  startPublishing = false,
}: {
  language: string;
  startPublishing?: boolean;
}) {
  const access = useAdminAccess("ops:manage", "review how agents speak");
  const review = useReview(language, !access.refused);
  const view = useSpokenStyle(language, !access.refused);
  const error = review.error ?? view.error;
  return (
    <PageStack>
      <PageTop
        title={review.data ? `Review ${review.data.name}` : "Review"}
        back={HOME}
        summary="Nothing changes for callers until you publish."
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : review.data && view.data ? (
        <Steps
          key={language}
          review={review.data}
          view={view.data}
          startPublishing={startPublishing}
          onPublishing={() => void view.refetch()}
        />
      ) : (
        <Panel>
          {error != null ? (
            <ProblemNotice
              error={error}
              onRetry={() => {
                void review.refetch();
                void view.refetch();
              }}
            />
          ) : (
            <Skeleton rows={6} label="Loading the review" />
          )}
        </Panel>
      )}
    </PageStack>
  );
}

function Steps({
  review,
  view,
  startPublishing,
  onPublishing,
}: {
  review: Review;
  view: LanguageStyle;
  startPublishing: boolean;
  onPublishing: () => void;
}) {
  const [publishing, setPublishing] = useState(startPublishing);
  // The publish form counts what the server holds, which the decisions made here have moved.
  useEffect(() => {
    if (publishing) onPublishing();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per opening, not per render
  }, [publishing]);
  return (
    <>
      {/* Hidden, not unmounted, so Undo still knows what was decided before Publish was opened. */}
      <div hidden={publishing}>
        <ReviewCard review={review} active={!publishing} onPublish={() => setPublishing(true)} />
      </div>
      {publishing ? <PublishStep review={review} view={view} onBack={() => setPublishing(false)} /> : null}
    </>
  );
}
