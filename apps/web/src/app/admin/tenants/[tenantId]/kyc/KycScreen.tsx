"use client";

import { useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";

import { Disclosure, NoticeBox, ProblemNotice, Skeleton, formatIST } from "@/components/ui";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack } from "@/components/console/panel";
import { useAdminAccess } from "@/app/admin/access";
import { Term } from "@/lib/glossary";
import { useRecordKyc, useTenant, useTenantKyc } from "@/lib/api/admin";
import {
  KYC_STATUS_COPY,
  documentKindLabel,
  entityTypeLabel,
  isKnownKycStatus,
  type KycRecord,
} from "@/lib/api/kyc";
import { useAdminTenantKyc } from "@/lib/api/kycReview";

import { StatusPill } from "@/components/admin/kit";
import { FactList, SubHeading } from "./FactList";
import { KycRecordForm } from "./KycRecordForm";
import { DigiLockerPanel, KycReviewPanel, awaitsDecision } from "./KycReviewPanel";
import { recordStamp } from "./kycDraft";

/**
 * A business's identity verification: the record behind "may this business have a phone
 * connection?".
 *
 * Read through impersonation, written through the admin surface (D-22): there is no
 * admin-realm read of a tenant's KYC, because `org:read` keeps it visible in a read-only
 * session, and the write is `admin:tenants` with the tenant in the PATH.
 *
 * The client's submission and the decision on it are the page; our own record and the DigiLocker
 * switch stand beside it, each behind the fact it holds today.
 */
export function KycScreen({ tenantId }: { tenantId: string }) {
  const tenant = useTenant(tenantId).data;
  const slug = tenant?.slug ?? "";
  // Held here, not in the form: a successful write remounts the form by its key, and a
  // mutation held inside it would take the confirmation of the write down with it.
  const save = useRecordKyc(tenantId);
  const saveFeedback = useActionFeedback(save, { errorDisplay: "inline" });
  const record = useTenantKyc(slug);
  const review = useAdminTenantKyc(tenantId);
  const write = useAdminAccess("admin:tenants", "record an identity verification");

  // The tenant layout resolves this before mounting the page.
  if (!tenant) return null;

  return (
    <PageStack>
      <PageTop
        title="Identity verification"
        // Not a plain title: the term explains itself on hover.
        titleControl={
          <span>
            Identity verification (<Term id="kyc" audience="operator" />)
          </span>
        }
        status={record.data && <OurPill record={record.data} />}
        summary={
          <>
            {review.data && awaitsDecision(review.data) ? <b>Their papers wait for your decision. </b> : null}
            Needed before they get a number.
          </>
        }
      />

      <PageColumns
        side={
          <>
      <Section
        panel
        headingLevel={3}
        title="Our identity check"
        description="Verified unlocks numbers, and outgoing calls on self-serve and trial."
        info={
          <p>
            Saving records or updates the check — re-recording is what happens on every
            re-verification, and moving off verified clears the verification date and the
            verifier with it.
          </p>
        }
      >
        <div className="space-y-4">
          {record.error && <ProblemNotice error={record.error} onRetry={() => record.refetch()} />}

          {record.isLoading ? (
            <Skeleton rows={4} />
          ) : !record.data ? (
            /* Withheld, not merely unpopulated: `status` is assigned outright by the upsert,
               so recording while the state is unreadable is a blind write that could close
               a telecom gate nobody saw open. A retry is the cheaper failure. */
            <NoticeBox
              tone="warn"
              title="Cannot record while the current state is unreadable"
            >
              <p className="mt-1 text-meta opacity-90">
                We could not read what is on file for this client. Recording a verification
                replaces the status outright, so doing it now could close a gate that is
                currently open without anyone seeing it happen. Retry the read above; the
                form comes back with it.
              </p>
            </NoticeBox>
          ) : (
            <>
              <OnFile record={record.data} />
              <Disclosure
                variant="inline"
                headingLevel={4}
                title="Record a verification"
                defaultOpen={!record.data.recorded}
                className="border-t border-line pt-1"
              >
                {/* Remounted only when the STORED record changes, so an identical refetch
                    leaves a half-typed form alone (react.dev, "you might not need an
                    effect"). */}
                <KycRecordForm
                  key={recordStamp(record.data)}
                  save={save}
                  status={saveFeedback.status}
                  tenantName={tenant.name}
                  record={record.data}
                  write={write}
                />
              </Disclosure>
              {save.error != null && <ProblemNotice error={save.error} />}
              {save.data && (
                <NoticeBox tone="ok">
                  <p>
                    Recorded as{" "}
                    <span className="font-semibold">
                      {/* `status` is a plain string on the wire, so an unnameable member
                          prints as sent rather than blanking the confirmation. */}
                      {isKnownKycStatus(save.data.status)
                        ? KYC_STATUS_COPY[save.data.status].label
                        : save.data.status}
                    </span>
                    . The record above has been re-read, and the client&apos;s own screen and
                    their dial gate reflect it from the next request.
                  </p>
                </NoticeBox>
              )}
            </>
          )}
        </div>
      </Section>
            <DigiLockerPanel tenantId={tenantId} access={write} />
          </>
        }
      >
        <KycReviewPanel tenantId={tenantId} access={write} />
      </PageColumns>
    </PageStack>
  );
}

/** Our verdict in a few words. `is_verified` is the server's predicate, never recomputed. */
function OurPill({ record }: { record: KycRecord }) {
  if (!record.recorded) return <StatusPill tone="neutral">Our check: nothing on file</StatusPill>;
  const status = record.status;
  const copy = status !== null && isKnownKycStatus(status) ? KYC_STATUS_COPY[status] : null;
  return (
    <StatusPill tone={record.is_verified ? "ok" : (copy?.tone ?? "warn")}>
      Our check: {copy?.label ?? status ?? "unknown"} ·{" "}
      {record.is_verified ? "gates open" : "gates closed"}
    </StatusPill>
  );
}

/**
 * What is filed right now — read from the server rather than echoed from the last write,
 * because `record_kyc` COALESCEs blank optional fields against the stored row.
 */
function OnFile({ record }: { record: KycRecord }) {
  if (!record.recorded) {
    return (
      <div>
        <SubHeading>Nothing on file</SubHeading>
        <p className="text-body text-ink-muted">
          Normal for a new account. Calls treat it as unverified.
        </p>
      </div>
    );
  }
  return (
    <div>
      <SubHeading>On file</SubHeading>
      <FactList
        rows={[
          { label: "Entity type", value: entityTypeLabel(record.entity_type) },
          { label: "Document", value: documentKindLabel(record.document_kind) },
          { label: "Reference", value: record.document_ref },
          { label: "Signatory", value: record.signatory_name },
          { label: "Evidence filed at", value: record.evidence_ref },
          { label: "Rejection reason", value: record.rejection_reason },
          { label: "Submitted", value: record.submitted_at ? formatIST(record.submitted_at) : null },
          { label: "Verified", value: record.verified_at ? formatIST(record.verified_at) : null },
        ]}
      />
    </div>
  );
}
