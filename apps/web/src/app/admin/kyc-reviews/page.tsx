"use client";

import Link from "next/link";

import { StatusPill } from "@/components/admin/kit";
import { RowActionFace } from "@/components/console/actionRow";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { ProblemNotice, Skeleton, formatIST } from "@/components/ui";
import { lookup } from "@/lib/lookup";
import { KYC_QUEUE_PAGE, useKycReviewQueue, type KycReviewItem } from "@/lib/api/kycReview";

const ID_TYPE_LABEL: Record<string, string> = { aadhaar: "Aadhaar", pan: "PAN" };

const COLUMNS: DataColumn<KycReviewItem>[] = [
  {
    id: "business",
    header: "Business",
    width: "grow",
    cell: (item) => (
      <Link
        href={`/admin/tenants/${item.tenant_id}/kyc`}
        className="rounded-sm font-semibold text-ink after:absolute after:inset-0 after:rounded-md after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-brand"
      >
        {item.name}
      </Link>
    ),
  },
  {
    id: "check",
    header: "Check",
    cell: (item) => (
      <span className="inline-flex flex-wrap items-center gap-2 max-sm:justify-end">
        {item.kyc_path === "digilocker" ? "DigiLocker" : "Document review"}
        {item.digilocker_required ? <StatusPill tone="warn">DigiLocker required</StatusPill> : null}
      </span>
    ),
  },
  {
    id: "id",
    header: "ID",
    width: "fit",
    cell: (item) =>
      item.owner_id_type ? (lookup(ID_TYPE_LABEL, item.owner_id_type) ?? item.owner_id_type) : null,
  },
  {
    id: "sent",
    header: "Sent",
    width: "fit",
    cell: (item) => (item.submitted_at ? formatIST(item.submitted_at) : null),
  },
  { id: "open", header: "Review", renderHeader: () => null, width: "fit", align: "right", card: "block", cell: () => <RowActionFace>Review</RowActionFace> },
];

/**
 * Clients whose identity verification waits for a reviewer (D-692), oldest submission
 * first. Each row opens the client's KYC page, where the files are reviewed and the
 * decision recorded. No `<h1>`: the shell takes the title from the nav list.
 */
export default function KycReviewsPage() {
  const queue = useKycReviewQueue();
  const items = queue.data;
  const full = (items?.length ?? 0) >= KYC_QUEUE_PAGE;
  return (
    <PageStack>
      <PageTop
        summaryPending={queue.isLoading}
        summary={
          queue.isLoading ? undefined : (
            <>
              {items && items.length > 0 ? (
                <>
                  <b>
                    {items.length}
                    {full ? " or more" : ""} to review.
                  </b>{" "}
                </>
              ) : null}
              Identity checks waiting for a reviewer, oldest first. Open one to see the files and decide.
            </>
          )
        }
      />
      <Panel className="space-y-3">
        {queue.isLoading ? (
          <Skeleton rows={6} />
        ) : !items ? (
          <ProblemNotice
            error={queue.error ?? new Error("The review queue did not load.")}
            what="The review queue did not load."
            note="This does not mean nobody is waiting."
            onRetry={() => void queue.refetch()}
          />
        ) : (
          <>
            {full ? (
              <p role="status" className="text-meta text-ink-muted">
                {`Showing the oldest ${KYC_QUEUE_PAGE}. More are waiting; decide these to see the rest.`}
              </p>
            ) : null}
            {items.length === 0 ? (
              <EmptyState message="Nothing is waiting for review." />
            ) : (
              <DataTable
                label="Waiting for review"
                columns={COLUMNS}
                rows={items}
                getRowId={(item) => item.tenant_id}
                rowClassName={() => "relative"}
              />
            )}
          </>
        )}
      </Panel>
    </PageStack>
  );
}
