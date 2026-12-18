"use client";

import { useState } from "react";

import { StatusPill } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  Disclosure,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatINRExact,
  formatIST,
} from "@/components/ui";
import { useAdminAccess } from "@/app/admin/access";
import { adminSession } from "@/lib/api/admin";
import {
  feeMonth,
  feeStatusCopy,
  useAdminPlatformFee,
  useRecordFeePayment,
  useSetFeeWaiver,
  type AdminPlatformFee,
  type PlatformFeeCharge,
} from "@/lib/api/platformFee";

/**
 * The monthly platform fee for ONE client (D-707).
 *
 * The fee itself is a platform-wide switch in the ops console — never per client — so
 * this panel does not set an amount. What an operator does here is the per-client half:
 * waive the fee with a reason (audited), withdraw a waiver, and record a fee the client
 * paid by bank transfer (audited). Every status is the server's word.
 */
export function PlatformFeePanel({ tenantId }: { tenantId: string }) {
  const fee = useAdminPlatformFee(adminSession(), tenantId);
  return (
    <Section
      panel
      headingLevel={3}
      title="Monthly platform fee"
      info="Set for all clients in Billing, Prices. Paid apart from calling credit. Unpaid past its grace period, outgoing calls pause; incoming calls carry on."
    >
      {fee.isLoading ? (
        <Skeleton rows={3} />
      ) : fee.error || !fee.data ? (
        <ProblemNotice error={fee.error ?? new Error("The platform fee did not load.")} onRetry={() => void fee.refetch()} />
      ) : (
        <FeeDetail tenantId={tenantId} fee={fee.data} />
      )}
    </Section>
  );
}

function FeeDetail({ tenantId, fee }: { tenantId: string; fee: AdminPlatformFee }) {
  // In view: this month's charge and every one still owed. A settled older month is looked up.
  const current = fee.charges.filter((charge, index) => index === 0 || isOwed(charge));
  const earlier = fee.charges.filter((charge) => !current.includes(charge));
  return (
    <div className="space-y-5">
      {fee.outbound_paused && (
        <NoticeBox tone="stop" title="Outgoing calls are paused for an unpaid fee">
          Incoming calls are unaffected. Record the payment or waive the fee to lift it.
        </NoticeBox>
      )}
      <p className="text-body text-ink-muted">
        {fee.enabled && fee.amount_inr
          ? `On for the platform: ${formatINRExact(fee.amount_inr)} a month, ${fee.grace_days} days to pay.`
          : fee.enabled
            ? "On, but no amount set, so nobody is charged."
            : "Off for every client."}
        {fee.exemption === "trial" && " Not charged: on a free trial."}
      </p>
      {fee.waiver && <WaiverForm tenantId={tenantId} fee={fee} />}
      {current.length > 0 && (
        <ul className="divide-y divide-line border-t border-line">
          {current.map((charge) => (
            <ChargeRow key={charge.id} tenantId={tenantId} charge={charge} />
          ))}
        </ul>
      )}
      <div className="border-t border-line empty:hidden">
        {earlier.length > 0 && (
          <Disclosure
            variant="inline"
            headingLevel={4}
            title={earlier.length === 1 ? "1 earlier month" : `${earlier.length} earlier months`}
          >
            <ul className="divide-y divide-line">
              {earlier.map((charge) => (
                <ChargeRow key={charge.id} tenantId={tenantId} charge={charge} />
              ))}
            </ul>
          </Disclosure>
        )}
        {!fee.waiver && (
          <Disclosure variant="inline" headingLevel={4} title="Waive the fee">
            <WaiverForm tenantId={tenantId} fee={fee} />
          </Disclosure>
        )}
      </div>
      {/* History, so it stands last: it changes nothing about what is owed today. */}
      {fee.moved_to_credits_at && (
        <NoticeBox tone="neutral" title="Moved from an invoiced retainer to credits">
          On {formatIST(fee.moved_to_credits_at)}. Earlier invoices still stand; no new ones
          are raised.
        </NoticeBox>
      )}
    </div>
  );
}

/** Not paid yet, so the row carries the form that records it. */
function isOwed(charge: PlatformFeeCharge): boolean {
  return charge.status === "due" || charge.status === "overdue";
}

function WaiverForm({ tenantId, fee }: { tenantId: string; fee: AdminPlatformFee }) {
  const waiver = useSetFeeWaiver(adminSession(), tenantId);
  const waiverFeedback = useActionFeedback(waiver, { errorDisplay: "inline" });
  const write = useAdminAccess("admin:tenants", "waive this client's platform fee");
  const [reason, setReason] = useState("");
  const tooShort = reason.trim().length < 3;

  if (fee.waiver) {
    return (
      <div className="space-y-2">
        <NoticeBox tone="ok" title="Waived for this client">
          {fee.waiver.reason}, since {formatIST(fee.waiver.waived_at)}.
        </NoticeBox>
        <RestrictionNote reason={write.reason} />
        <ActionButton
          type="button"
          variant="secondary"
          status={waiverFeedback.status}
          disabled={!write.allowed}
          onClick={() => waiver.mutate(null)}
        >
          Withdraw the waiver
        </ActionButton>
        {waiver.error != null && <ProblemNotice error={waiver.error} />}
      </div>
    );
  }
  return (
    <form
      className="space-y-3"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        waiver.mutate(reason.trim());
      }}
    >
      <RestrictionNote reason={write.reason} />
      <div>
        <label htmlFor="fee-waiver-reason" className={FIELD_LABEL}>
          Waive the fee for this client — why
        </label>
        <div className="mt-1">
          <textarea
            id="fee-waiver-reason"
            rows={2}
            maxLength={280}
            value={reason}
            disabled={!write.allowed}
            onChange={(event) => setReason(event.target.value)}
            className={FIELD}
          />
        </div>
        <span className={FIELD_HINT}>Required.</span>
      </div>
      <ActionButton type="submit" variant="secondary" status={waiverFeedback.status} disabled={tooShort || !write.allowed}>
        Waive the platform fee
      </ActionButton>
      {waiver.error != null && <ProblemNotice error={waiver.error} />}
    </form>
  );
}

function ChargeRow({ tenantId, charge }: { tenantId: string; charge: PlatformFeeCharge }) {
  const record = useRecordFeePayment(adminSession(), tenantId);
  const recordFeedback = useActionFeedback(record, { errorDisplay: "inline" });
  const write = useAdminAccess("admin:tenants", "record a platform fee payment");
  const [reference, setReference] = useState("");
  const copy = feeStatusCopy(charge.status);
  const open = isOwed(charge);
  const inputId = `fee-ref-${charge.id}`;

  return (
    <li className="space-y-2 py-3 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-ink">
          {feeMonth(charge.period)} · <span className="tabular-nums">{formatINRExact(charge.amount_inr)}</span>
        </span>
        <StatusPill tone={copy.tone}>
          {copy.label}
        </StatusPill>
      </div>
      <p className="text-meta text-ink-muted">
        Raised {formatIST(charge.issued_at)}; grace ends {formatIST(charge.grace_ends_at)}.
        {charge.paid_at &&
          ` Paid ${formatIST(charge.paid_at)}${charge.payment_method === "manual" ? " by bank transfer" : " online"}.`}
      </p>
      {open && (
        <form
          className="flex flex-wrap items-end gap-2"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            record.mutate({ chargeId: charge.id, reference: reference.trim() });
          }}
        >
          <div className="min-w-0 flex-1 basis-40">
            <label htmlFor={inputId} className={FIELD_LABEL}>
              Bank transfer reference
            </label>
            <input
              id={inputId}
              value={reference}
              disabled={!write.allowed}
              maxLength={120}
              onChange={(event) => setReference(event.target.value)}
              className={FIELD}
            />
          </div>
          <ActionButton
            type="submit"
            variant="secondary"
            status={recordFeedback.status}
            disabled={reference.trim().length < 3 || !write.allowed}
          >
            Record bank transfer
          </ActionButton>
          {record.error != null && <ProblemNotice error={record.error} />}
        </form>
      )}
    </li>
  );
}
