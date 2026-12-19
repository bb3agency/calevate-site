"use client";

import { ServiceLogo } from "@/components/console/serviceLogo";
import Link from "next/link";
import { ChevronDown } from "lucide-react";
import { Fragment, useEffect, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { StatusPill, sentenceCase } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack } from "@/components/console/panel";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";
import { Section, TEXT_ACTION, TEXT_DANGER_LOOK } from "@/components/console/section";
import { SettingRow, SettingRows } from "@/components/console/settingRow";
import { FileDrop } from "@/components/fileDrop";
import { lookup } from "@/lib/lookup";
import { CopyButton } from "@/components/interior/copy-button";
import {
  FIELD,
  FIELD_LABEL,
  Fact,
  MonoValue,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatINRExact,
  formatIST,
} from "@/components/ui";
import {
  DISPUTES_LIMIT,
  EVIDENCE_KINDS,
  RECENT_PAYMENTS_LIMIT,
  type Dispute,
  useAcceptDispute,
  useContestDispute,
  useDisputes,
  usePaymentStatus,
  useRecentPayments,
  useRunReconciliation,
} from "@/lib/api/adminPayments";
import { resetIfSettled } from "@/app/admin/resetIfSettled";
import { API_BASE } from "@/lib/api/client";

/**
 * `payment_admin_routes._EVIDENCE_TYPES`, `_EVIDENCE_MAX_BYTES` and `EVIDENCE_MAX_FILES`:
 * what the API accepts, checked here too so a refusal comes before the upload.
 */
const EVIDENCE_ACCEPT = "application/pdf,image/jpeg,image/png";
const EVIDENCE_MAX_BYTES = 5 * 1024 * 1024;
const EVIDENCE_MAX_FILES = 5;
/** `payment_admin_routes.contest`'s own bound on the summary. */
const SUMMARY_MAX = 1000;

/** The API host Razorpay posts to is this deployment's own API (`API_BASE`), never a written-in
 *  production address that would be wrong in every other environment; the path comes from the status read. */
const WEBHOOK_HOST = API_BASE;

/** A URL that may wrap after a slash or a dot, not mid-word: in a narrow column the address
 *  broke inside "whyb". `<wbr>` adds no character, so a copy of the text is the URL. */
function urlWithBreaks(url: string) {
  return url.split(/(?<=[/.])/).map((part, i) => (
    <Fragment key={i}>
      {i > 0 ? <wbr /> : null}
      {part}
    </Fragment>
  ));
}

/**
 * Payments (D-699): is Razorpay set up and in which mode, what to register as the webhook,
 * the payment alarms, the reconciliation, recent payments and every client's disputes.
 * Refunds stay on each client's credits page.
 *
 * Disputes come first after the set-up: an open dispute has a respond-by date and money
 * held against it, while reconciliation runs on its own every day.
 */
export function PaymentsScreen() {
  const access = useAdminAccess("org:read", "see payments");
  const operator = useAdminAccess("admin:tenants", "act on payments");
  const status = usePaymentStatus(!access.refused);
  const [showRecent, setShowRecent] = useState(false);
  const recent = useRecentPayments(showRecent && !access.refused);
  const [showClosed, setShowClosed] = useState(false);
  const disputes = useDisputes(showClosed, !access.refused);
  const reconcile = useRunReconciliation();
  // The refusal and the counts are both printed under the section.
  const reconcileFeedback = useActionFeedback(reconcile, { errorDisplay: "inline" });

  if (access.refused) return <RestrictionNote reason={access.reason} />;

  const setUpDone =
    status.data !== undefined &&
    status.data.online_payments_available &&
    status.data.key_id_set &&
    status.data.key_secret_set &&
    status.data.webhook_secret_set &&
    status.data.provider_orders_available &&
    (!status.data.mode || !status.data.key_id_mode || status.data.mode === status.data.key_id_mode);
  const owed = (disputes.data ?? []).filter(
    (d) => d.status === "open" || (d.status === "under_review" && d.action_required),
  );
  const firstDue = owed.reduce<string | null>(
    (soonest, d) => (d.respond_by && (soonest === null || Date.parse(d.respond_by) < Date.parse(soonest)) ? d.respond_by : soonest),
    null,
  );

  return (
    <PageStack>
      <PageTop
        summaryPending={status.isLoading}
        summary={
          <>
            {status.data ? (
              status.data.online_payments_available ? (
                <>
                  Razorpay is taking payments in <b>{status.data.mode ?? "unset"}</b> mode.{" "}
                </>
              ) : (
                <>
                  <b>Payments are not available.</b>{" "}
                </>
              )
            ) : null}
            {owed.length > 0 ? (
              <>
                <b>
                  {owed.length} {owed.length === 1 ? "dispute needs" : "disputes need"} an answer
                </b>
                {firstDue ? <> by {formatIST(firstDue)}</> : null}.{" "}
              </>
            ) : null}
            Refunds are on each client&apos;s Credits page.
          </>
        }
      />

      {/* The disputes carry a bank's deadline, so they lead; the set-up and the nightly check
          stand beside them. */}
      <PageColumns
        side={
          <>
      <Section
        panel
      title={
        <span className="inline-flex items-center gap-2">
          <ServiceLogo service="razorpay" className="h-5 w-5" />
          Razorpay set-up
        </span>
      }
    >
        {status.isLoading ? (
          <Skeleton rows={3} label="Reading the payment set-up" />
        ) : status.data ? (
          <div className="space-y-4">
            <NoticeBox
              tone={status.data.online_payments_available ? "ok" : "warn"}
              title={
                status.data.online_payments_available
                  ? `Taking payments in ${status.data.mode ?? "unset"} mode`
                  : "Payments are not available"
              }
            >
              {status.data.unavailable_reason && <p>Reason: {status.data.unavailable_reason}</p>}
              {status.data.mode && status.data.key_id_mode && status.data.mode !== status.data.key_id_mode && (
                <p>The key id belongs to {status.data.key_id_mode} mode, not {status.data.mode}.</p>
              )}
            </NoticeBox>
            {/* Read once, while setting Razorpay up. It opens by itself while a piece is missing. */}
            <details className="group/setup" open={!setUpDone}>
              <summary
                className={`${TEXT_ACTION} cursor-pointer list-none [&::-webkit-details-marker]:hidden`}
              >
                Keys and webhook
                <ChevronDown
                  aria-hidden
                  className="h-4 w-4 group-open/setup:rotate-180 motion-safe:transition-transform"
                />
              </summary>
              <div className="mt-3 space-y-4">
            <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
              <Fact label="Key id">
                {status.data.key_id_set ? `Set (${status.data.key_id_mode ?? "unknown mode"})` : "Not set"}
              </Fact>
              <Fact label="Key secret">{status.data.key_secret_set ? "Set" : "Not set"}</Fact>
              <Fact label="Webhook secret">{status.data.webhook_secret_set ? "Set" : "Not set"}</Fact>
              <Fact label="Orders">
                {status.data.provider_orders_available ? "Can be created" : "Cannot be created"}
              </Fact>
            </dl>
            <SettingRows>
              <SettingRow
                label="Webhook URL"
                info="Register this address in the Razorpay dashboard, with the events below ticked."
                value={<MonoValue>{urlWithBreaks(`${WEBHOOK_HOST}${status.data.webhook_path}`)}</MonoValue>}
                action={<CopyButton value={`${WEBHOOK_HOST}${status.data.webhook_path}`} label="Copy webhook URL" />}
              />
            </SettingRows>
            <details className="group">
              <summary className={`${TEXT_ACTION} cursor-pointer list-none`}>
                Events to tick in the Razorpay dashboard
              </summary>
              <p className="mt-2 font-mono text-meta text-ink-muted">{status.data.subscribed_events.join(", ")}</p>
            </details>
              </div>
            </details>
          </div>
        ) : (
          <ProblemNotice error={status.error} onRetry={() => void status.refetch()} />
        )}
      </Section>

      <Section
        panel
        title="Reconciliation"
        info="Runs daily. Compares Razorpay's payments and refunds with the ledger, credits a payment whose webhook was lost, and raises an alarm for anything it cannot explain."
        description="Checks Razorpay against our records daily."
        action={
          <ActionButton
            variant="secondary-sm"
            status={reconcileFeedback.status}
            disabled={!operator.allowed}
            title={operator.reason ?? undefined}
            pendingLabel="Running…"
            successLabel="Done"
            onClick={() => reconcileFeedback.run()}
          >
            Run reconciliation now
          </ActionButton>
        }
      >
        {/* Nothing under the heading until there is something to show: an empty block would
            leave a gap at the panel's foot. */}
        {reconcile.error || reconcile.data || (status.data && status.data.alarms.length > 0) ? (
        <div className="space-y-4">
          <ProblemNotice error={reconcile.error} />
          {reconcile.data && (
            <SettingRows>
              <SettingRow
                label="Checked"
                value={`${reconcile.data.payments_seen} payments and ${reconcile.data.refunds_seen} refunds over ${reconcile.data.window_days} days.`}
              />
              <SettingRow label="Credited late" value={reconcile.data.credited_late.join(", ") || "None"} />
              <SettingRow
                label="Refunds recorded late"
                value={reconcile.data.refunds_recorded_late.join(", ") || "None"}
              />
              <SettingRow
                label="Disputes recorded late"
                value={(reconcile.data.disputes_recorded_late ?? []).join(", ") || "None"}
              />
              <SettingRow label="Unexplained" value={reconcile.data.unexplained.join(", ") || "None"} />
              <SettingRow
                label="Settlements"
                value={`${reconcile.data.settlements}, ${formatINRExact(reconcile.data.settled_inr)}`}
              />
            </SettingRows>
          )}
          {status.data && status.data.alarms.length > 0 && (
            <div>
              <h3 className="text-body font-semibold text-ink">Payment alarms, last 7 days</h3>
              <ul className="mt-2 divide-y divide-line">
                {status.data.alarms.map((alarm) => (
                  <li
                    key={`${alarm.code}-${alarm.last_seen_at}`}
                    className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2.5 text-meta last:pb-0"
                  >
                    <span className="font-mono text-ink">{alarm.code}</span>
                    <span className="text-ink-muted">
                      {alarm.severity} · {alarm.occurrences}× · last {formatIST(alarm.last_seen_at)}
                      {alarm.open ? " · open" : ""}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
        ) : undefined}
      </Section>

          </>
        }
      >
      <Section
        panel
        title="Disputes"
        description="Chargebacks. Answer by the due date, or the bank decides alone."
        action={
          <label className="flex items-center gap-2 text-meta text-ink-muted touch:min-h-11">
            <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
            Show resolved disputes
          </label>
        }
      >
        {disputes.isLoading ? (
          <Skeleton rows={2} label="Loading disputes" />
        ) : disputes.data && disputes.data.length > 0 ? (
          <>
            <ul aria-label="Disputes" className="divide-y divide-line">
              {disputes.data.map((d) => (
                <DisputeRow key={d.dispute_id} dispute={d} canAct={operator.allowed} />
              ))}
            </ul>
            {disputes.data.length >= DISPUTES_LIMIT && (
              <p className="mt-2 text-meta text-ink-muted">
                The newest {DISPUTES_LIMIT} are shown. Older ones are in the Razorpay dashboard.
              </p>
            )}
          </>
        ) : disputes.data ? (
          <EmptyState message={showClosed ? "No disputes." : "No open disputes."} />
        ) : (
          <ProblemNotice error={disputes.error} onRetry={() => void disputes.refetch()} />
        )}
      </Section>

      <Section
        panel
      title={
        <span className="inline-flex items-center gap-2">
          <ServiceLogo service="razorpay" className="h-5 w-5" />
          Recent payments at Razorpay
        </span>
      }
      description="Read live from Razorpay when you ask for it."
    >
        {showRecent ? (
          recent.data ? (
            recent.data.length === 0 ? (
              <EmptyState message="No payments in the last three days." />
            ) : (
              <>
                <ul aria-label="Recent payments" className="divide-y divide-line">
                  {recent.data.map((p) => (
                    <li
                      key={p.payment_id}
                      className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2.5 text-meta"
                    >
                      <span className="font-mono text-ink">{p.payment_id}</span>
                      <span className="text-ink-muted">
                        {sentenceCase(p.status)} · {formatINRExact(p.amount_inr)} · {p.method ?? "method not given"}
                        {p.international ? " · international" : ""} ·{" "}
                        {/* Razorpay's row carries our order's client id and no name; the id was
                            printed raw, so it links to the client instead. */}
                        {p.tenant_id ? (
                          <Link
                            href={`/admin/tenants/${encodeURIComponent(p.tenant_id)}`}
                            className="rounded-sm text-brand-strong underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand dark:text-brand-bright"
                          >
                            Open client
                          </Link>
                        ) : (
                          "no order record"
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
                {recent.data.length >= RECENT_PAYMENTS_LIMIT && (
                  <p className="mt-2 text-meta text-ink-muted">
                    The newest {RECENT_PAYMENTS_LIMIT} are shown. Older ones are in the Razorpay
                    dashboard.
                  </p>
                )}
              </>
            )
          ) : recent.isLoading ? (
            <Skeleton rows={3} label="Reading Razorpay" />
          ) : (
            <ProblemNotice error={recent.error} onRetry={() => void recent.refetch()} />
          )
        ) : (
          <button type="button" className={SECONDARY_BUTTON} onClick={() => setShowRecent(true)}>
            Load the last three days
          </button>
        )}
      </Section>
      </PageColumns>
    </PageStack>
  );
}

const DISPUTE_TONE: Record<string, "warn" | "stop" | "neutral" | "ok"> = {
  open: "stop",
  under_review: "warn",
  won: "ok",
  lost: "neutral",
  closed: "neutral",
};

function DisputeRow({ dispute, canAct }: { dispute: Dispute; canAct: boolean }) {
  const accept = useAcceptDispute();
  const contest = useContestDispute();
  // Both refusals are printed where the decision is made (the dialog, the form); both
  // successes close what they were made in, so the toast says what happened.
  const acceptFeedback = useActionFeedback(accept, {
    errorDisplay: "inline",
    successToast: "Dispute accepted",
    successDescription: "The customer is refunded through their bank.",
  });
  const contestFeedback = useActionFeedback(contest, {
    errorDisplay: "inline",
    successToast: "Contest sent to the bank",
  });
  const [responding, setResponding] = useState(false);
  const [accepting, setAccepting] = useState(false);
  const [summary, setSummary] = useState("");
  const [kind, setKind] = useState(EVIDENCE_KINDS[0]?.value ?? "billing_proof");
  const [files, setFiles] = useState<File[]>([]);
  const [tooMany, setTooMany] = useState<string | null>(null);
  // The bank is deciding while a dispute is under review; it takes no answer then unless it asks
  // for more evidence.
  const open =
    dispute.status === "open" || (dispute.status === "under_review" && dispute.action_required);
  const formId = `dispute-${dispute.dispute_id}`;
  const full = files.length >= EVIDENCE_MAX_FILES;
  // A half-written contest is the operator's work: leaving the page asks first.
  useUnsavedGuard(responding && (summary.trim() !== "" || files.length > 0));

  useEffect(() => {
    if (acceptFeedback.status === "success") setAccepting(false);
  }, [acceptFeedback.status]);
  useEffect(() => {
    if (contestFeedback.status !== "success") return;
    setResponding(false);
    setSummary("");
    setFiles([]);
    setTooMany(null);
  }, [contestFeedback.status]);

  /** Holds at most `EVIDENCE_MAX_FILES`; the rest are refused here, before any upload. */
  const addFiles = (picked: File[]) => {
    const room = Math.max(0, EVIDENCE_MAX_FILES - files.length);
    const kept = picked.slice(0, room);
    const left = picked.length - kept.length;
    setFiles((held) => [...held, ...kept]);
    setTooMany(
      left > 0
        ? `A contest takes at most ${EVIDENCE_MAX_FILES} files, so ${left === 1 ? "1 file was" : `${left} files were`} not added. Remove one to add another.`
        : null,
    );
  };

  return (
    <li className="py-3.5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 text-body font-semibold text-ink">
            <span>
              {dispute.tenant_name ?? dispute.tenant_id} · {formatINRExact(dispute.amount_inr)}
            </span>
            <StatusPill tone={lookup(DISPUTE_TONE, dispute.status) ?? "neutral"}>{sentenceCase(dispute.status)}</StatusPill>
            {dispute.action_required && <StatusPill tone="warn">More evidence asked for</StatusPill>}
          </p>
          <p className="mt-0.5 text-meta text-ink-muted">
            Payment <span className="font-mono">{dispute.payment_id}</span> · held {formatINRExact(dispute.hold_inr)} ·
            reason {dispute.reason_code?.replace(/_/g, " ") ?? "not given"}
            {dispute.respond_by ? ` · respond by ${formatIST(dispute.respond_by)}` : ""}
          </p>
        </div>
        {open && canAct && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <ActionButton
              variant="text"
              // The button's faces keep to one line by default; on a phone this one wraps, or it runs past the panel.
              className={`${TEXT_DANGER_LOOK} max-sm:mx-0! max-sm:h-auto max-sm:max-w-full max-sm:whitespace-normal max-sm:py-1.5 max-sm:text-left max-sm:[&_span]:justify-start max-sm:[&_span]:whitespace-normal`}
              disabled={acceptFeedback.status === "pending"}
              onClick={() => setAccepting(true)}
            >
              Accept (refunds the customer; cannot be undone)
            </ActionButton>
            {!responding && (
              <button
                type="button"
                className={SECONDARY_BUTTON_SM}
                aria-expanded={false}
                aria-controls={formId}
                onClick={() => setResponding(true)}
              >
                Contest
              </button>
            )}
          </div>
        )}
      </div>
      {open && canAct && responding && (
        <div id={formId} className="mt-4 space-y-4 rounded-card bg-surface-muted/60 px-4 py-4">
          <label className="block">
            <span className={FIELD_LABEL}>Summary for the bank</span>
            <textarea
              className={FIELD}
              value={summary}
              maxLength={SUMMARY_MAX}
              onChange={(e) => setSummary(e.target.value)}
            />
          </label>
          <label className="block">
            <span className={FIELD_LABEL}>Evidence type</span>
            <select className={FIELD} value={kind} onChange={(e) => setKind(e.target.value)}>
              {EVIDENCE_KINDS.map((k) => (
                <option key={k.value} value={k.value}>
                  {k.label}
                </option>
              ))}
            </select>
          </label>
          <FileDrop
            label="Evidence documents"
            hint={
              full
                ? `${EVIDENCE_MAX_FILES} of ${EVIDENCE_MAX_FILES} files chosen. Remove one to add another.`
                : `Up to ${EVIDENCE_MAX_FILES} files, PDF, JPEG or PNG, 5 MB each.`
            }
            accept={EVIDENCE_ACCEPT}
            maxBytes={EVIDENCE_MAX_BYTES}
            multiple
            disabled={contestFeedback.status === "pending" || full}
            onFiles={addFiles}
            files={files}
            onRemove={(index) => {
              setFiles((held) => held.filter((_, i) => i !== index));
              setTooMany(null);
            }}
          />
          {tooMany && (
            <p role="alert" className="text-meta text-warn">
              {tooMany}
            </p>
          )}
          {contest.error ? <ProblemNotice error={contest.error} /> : null}
          <div className="flex flex-wrap items-center justify-end gap-3">
            {summary.trim().length < 10 || files.length === 0 ? (
              <p className="mr-auto text-meta text-ink-muted">
                {summary.trim().length < 10
                  ? "Write at least 10 characters for the bank."
                  : "Add at least one evidence file."}
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <ActionButton
                variant="secondary"
                disabled={contestFeedback.status === "pending"}
                onClick={() => setResponding(false)}
              >
                Cancel
              </ActionButton>
              <ActionButton
                status={contestFeedback.status}
                disabled={summary.trim().length < 10 || files.length === 0}
                pendingLabel="Sending…"
                onClick={() =>
                  contestFeedback.run({
                    disputeId: dispute.dispute_id,
                    summary,
                    evidenceKind: kind,
                    files,
                    amountInr: "",
                  })
                }
              >
                Contest with evidence
              </ActionButton>
            </div>
          </div>
        </div>
      )}
      {/* The refund leaves the platform's account the moment the bank is told, so the
          operator sees the amount and the client once more before it goes. */}
      {accepting && (
        <ConfirmDialog
          title="Accept this dispute?"
          confirmLabel="Accept and refund"
          pendingLabel="Accepting…"
          cancelLabel="Keep the dispute open"
          status={acceptFeedback.status}
          error={accept.error}
          onCancel={() => {
            resetIfSettled(accept);
            setAccepting(false);
          }}
          onConfirm={() => acceptFeedback.run(dispute.dispute_id)}
        >
          <p>
            {formatINRExact(dispute.amount_inr)} goes back to {dispute.tenant_name ?? dispute.tenant_id}&apos;s
            customer. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
    </li>
  );
}
