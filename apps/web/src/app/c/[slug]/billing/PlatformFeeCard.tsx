"use client";

import { formatPayableINR } from "@/lib/numberDisplay";
import { useState } from "react";

import { Receipt } from "lucide-react";

import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import {
  MonoValue,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatIST,
} from "@/components/ui";
import { useConfirmTopUp } from "@/lib/api/billing";
import { CREDIT_WAIT_MS } from "@/lib/api/wallet";
import { useWriteAccess } from "@/lib/api/hooks";
import {
  feeMonth,
  feeStatusCopy,
  oldestUnpaid,
  platformFeeKey,
  useFeeLanding,
  useFeeOrder,
  usePlatformFee,
  type AwaitedFee,
  type FeeOrder,
  type PlatformFee,
} from "@/lib/api/platformFee";
import { openRazorpayCheckout } from "@/lib/razorpayCheckout";
import { ApiProblem, type Session } from "@/lib/api/client";
import { useQueryClient } from "@tanstack/react-query";

import { Why } from "@/components/why";

/**
 * The monthly platform fee (D-707), on the client's billing screen.
 *
 * Rendered only when the fee is switched on for the platform, or when this account still
 * has a fee on its record. It is a SEPARATE payment: the card says so, and paying it opens
 * its own checkout for exactly the fee's amount — it never draws on calling credit, and
 * buying credit never pays it. While a fee is unpaid past its grace period OUTGOING calls
 * pause; the card says that incoming calls carry on, because that is the first thing an
 * owner worries about.
 */
export function PlatformFeeCard({ session }: { session: Session }) {
  const fee = usePlatformFee(session);
  if (fee.isLoading || fee.error)
    return (
      <Panel>
        {fee.isLoading ? (
          <Skeleton rows={2} label="Loading the platform fee" />
        ) : (
          <ProblemNotice error={fee.error} onRetry={() => void fee.refetch()} />
        )}
      </Panel>
    );
  if (!fee.data) return null;
  if (!fee.data.enabled && fee.data.charges.length === 0) return null;
  return <FeeBody session={session} fee={fee.data} />;
}

type PayStage =
  | { at: "idle" }
  | { at: "opening" }
  | { at: "bank"; order: FeeOrder }
  | { at: "verifying" }
  | { at: "received"; awaited: AwaitedFee }
  /** Paid in the window, refused by our check: money may have moved, so no second try. */
  | { at: "unverified"; chargeId: string; problem: ApiProblem }
  | { at: "failed"; problem: ApiProblem };

function FeeBody({ session, fee }: { session: Session; fee: PlatformFee }) {
  const write = useWriteAccess(session, "org:manage", "pay the platform fee");
  const order = useFeeOrder(session);
  const confirm = useConfirmTopUp(session);
  // The card says each outcome itself (the stage notices below), so nothing is toasted.
  const orderFeedback = useActionFeedback(order, { errorDisplay: "inline" });
  const confirmFeedback = useActionFeedback(confirm, { errorDisplay: "inline" });
  const queries = useQueryClient();
  const [stage, setStage] = useState<PayStage>({ at: "idle" });
  const landed = useFeeLanding(session, stage.at === "received" ? stage.awaited : null);
  const owed = oldestUnpaid(fee);
  /* The month just paid keeps no live Pay button: until the record says paid it is a
     second payment for one fee, and after an unverified confirmation it may be one. */
  const justPaid =
    owed !== null &&
    ((stage.at === "received" && stage.awaited.chargeId === owed.id) ||
      (stage.at === "unverified" && stage.chargeId === owed.id));
  const amount = fee.amount_inr;

  /* One button covers the order, the checkout window and the confirmation; it is busy
     while we wait on our server, not while the person is in the checkout window. */
  const payStatus: FeedbackStatus =
    stage.at === "opening" || stage.at === "verifying" || orderFeedback.status === "pending"
      ? "pending"
      : stage.at === "failed"
        ? "error"
        : stage.at !== "unverified" && confirmFeedback.status === "success"
          ? "success"
          : "idle";

  const refresh = () => void queries.invalidateQueries({ queryKey: platformFeeKey(session.orgSlug) });

  const pay = (chargeId: string) => {
    setStage({ at: "opening" });
    order.mutate(chargeId, {
      onError: (error) => setStage({ at: "failed", problem: error as ApiProblem }),
      onSuccess: (data) => {
        if (data.provider_order_id === null) {
          setStage({ at: "bank", order: data });
          return;
        }
        void openRazorpayCheckout({
          keyId: data.key_id,
          orderId: data.provider_order_id,
          amountPaise: data.amount_paise,
          currency: data.currency,
          receipt: data.receipt,
          notes: data.notes,
          purpose: "Monthly platform fee",
          onSuccess: (response) => {
            setStage({ at: "verifying" });
            confirm.mutate(response, {
              onSuccess: () => {
                setStage({ at: "received", awaited: { chargeId, until: Date.now() + CREDIT_WAIT_MS } });
                refresh();
              },
              onError: (error) =>
                setStage({ at: "unverified", chargeId, problem: error as ApiProblem }),
            });
          },
          onDismissed: () => setStage((now) => (now.at === "opening" ? { at: "idle" } : now)),
          onFailed: () => setStage({ at: "failed", problem: feePaymentFailed() }),
        })
          .then(() => setStage((now) => (now.at === "opening" ? { at: "idle" } : now)))
          .catch((error: unknown) => setStage({ at: "failed", problem: error as ApiProblem }));
      },
    });
  };

  return (
    <Section panel title="Monthly platform fee">
      <div className="space-y-4">
        {amount ? (
          <div>
            <p className="text-body text-ink-muted">
              {formatPayableINR(amount)} a month · separate from credit
            </p>
            <Why>
              <p>
                It is paid separately from your calling credit. It never comes out of your
                balance, and buying credit never pays it.
              </p>
            </Why>
          </div>
        ) : (
          <p className="text-body text-ink-muted">Switched off. Nothing to pay.</p>
        )}

        {fee.exemption === "trial" && (
          <NoticeBox tone="ok" title="Free during your trial" />
        )}
        {fee.exemption === "waiver" && (
          <NoticeBox tone="ok" title="We've waived this fee for you" />
        )}

        {fee.outbound_paused && (
          <NoticeBox tone="stop" title="Outgoing calls are paused">
            <p>Fee unpaid. Incoming calls still answered.</p>
            <Why>
              <p>
                This month&apos;s platform fee is unpaid, so your agents are not placing
                outgoing calls. Pay the fee and calling resumes at once.
              </p>
            </Why>
          </NoticeBox>
        )}

        {owed && (
          <div className="flex flex-wrap items-end justify-between gap-4 border-t border-line pt-4">
            <div className="space-y-1">
              <p className="text-meta text-ink-muted">{feeMonth(owed.period)}</p>
              <p className="text-title font-semibold">{formatPayableINR(owed.amount_inr)}</p>
              <p className="text-meta text-ink-muted">
                {owed.status === "overdue"
                  ? `Unpaid since ${formatIST(owed.grace_ends_at)}`
                  : `Pay by ${formatIST(owed.grace_ends_at)}`}
              </p>
              {owed.status !== "overdue" && (
                <Why>
                  <p>
                    Pay by then to keep outgoing calls running ({fee.grace_days}-day grace
                    period).
                  </p>
                </Why>
              )}
            </div>
            <div className="w-full space-y-2 sm:w-auto [&>button]:w-full [&>button]:justify-center sm:[&>button]:w-auto">
              <ActionButton
                // The page's filled button is Add credit, except while this is what stops calls.
                variant={fee.outbound_paused ? "primary" : "secondary"}
                status={payStatus}
                successLabel="Paid"
                pendingLabel={stage.at === "verifying" ? "Checking the payment" : undefined}
                disabled={!write.allowed || justPaid}
                onClick={() => pay(owed.id)}
              >
                <Receipt aria-hidden className="h-4 w-4" />
                Pay {formatPayableINR(owed.amount_inr)}
              </ActionButton>
              <RestrictionNote reason={write.reason} />
            </div>
          </div>
        )}

        {stage.at === "bank" && (
          <NoticeBox tone="neutral" title="Pay by bank transfer">
            <p>
              Transfer {formatPayableINR(stage.order.amount_inr)}. Quote ref{" "}
              <MonoValue>{stage.order.receipt}</MonoValue>.
            </p>
            <Why label="How it works">
              <p>Online payment is not available yet. We record it as soon as it arrives.</p>
            </Why>
          </NoticeBox>
        )}
        {stage.at === "received" && (
          <NoticeBox tone="ok" title="Payment received">
            {landed ? <p role="status">Fee paid.</p> : <p>Shows as paid within about a minute.</p>}
          </NoticeBox>
        )}
        {stage.at === "unverified" && (
          <div className="space-y-2">
            <ProblemNotice error={stage.problem} />
            <NoticeBox tone="warn" title="Do not pay again">
              <p>We couldn&rsquo;t confirm this payment here.</p>
              <Why>
                <p>
                  If the money has left your account, the fee is marked paid when the payment
                  is confirmed. Tell us if it still shows unpaid.
                </p>
              </Why>
            </NoticeBox>
          </div>
        )}
        {stage.at === "failed" && <ProblemNotice error={stage.problem} />}
        {order.error != null && stage.at !== "failed" && <ProblemNotice error={order.error} />}
        {confirm.error != null && stage.at !== "failed" && stage.at !== "unverified" && (
          <ProblemNotice error={confirm.error} />
        )}

        {fee.charges.length > 0 && (
          <table className="w-full text-left text-body">
            <caption className="sr-only">Platform fees by month</caption>
            <thead>
              <tr className="text-meta text-ink-muted">
                <th scope="col" className="py-1 font-medium">Month</th>
                <th scope="col" className="py-1 pr-3 text-right font-medium">Amount</th>
                <th scope="col" className="py-1 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {fee.charges.map((charge) => (
                <tr key={charge.id} className="border-t border-line">
                  <td className="py-2">{feeMonth(charge.period)}</td>
                  <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums">
                    {formatPayableINR(charge.amount_inr)}
                  </td>
                  <td className="py-2">
                    <StatusPill wrap tone={feeStatusCopy(charge.status).tone}>
                      {feeStatusCopy(charge.status).label}
                    </StatusPill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </Section>
  );
}

function feePaymentFailed(): ApiProblem {
  return new ApiProblem(0, {
    kind: "transient",
    type: "urn:calevate:browser/platform_fee_payment_failed",
    title: "The payment did not go through",
    detail: "The platform fee was not paid.",
    remediation:
      "Try again with the same or a different payment method. If your bank shows the amount " +
      "debited, tell us and we will trace it.",
  });
}
