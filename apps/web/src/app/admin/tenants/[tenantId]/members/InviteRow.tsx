"use client";

import { useState } from "react";
import { Send } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Drawer } from "@/components/console/drawer";
import { RowMenu } from "@/components/arc/menu";
import { ConfirmDialog } from "@/components/confirmDialog";
import { FIELD, FIELD_HINT, FIELD_LABEL, NoticeBox, ProblemNotice, formatIST } from "@/components/ui";
import type { useAdminAccess } from "@/app/admin/access";
import {
  useResendTenantInvitation,
  useRevokeTenantInvitation,
  type PendingInviteOut,
} from "@/lib/api/admin";
import { ROLE_COPY } from "@/lib/api/members";
import { lookup } from "@/lib/lookup";
import { resetIfSettled } from "@/app/admin/resetIfSettled";

const EMAIL_SHAPE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/**
 * One live key to this account: who holds it, when it was cut, when it dies, and how many
 * times it has gone — the two facts that turn "they have not signed up" into a decision.
 * `invited_at` is the MINT and `last_sent_at` is the SEND; after a resend they differ.
 *
 * Re-sending ROTATES the token: the previous link dies in the statement that cuts the new
 * one, so two live keys for one address cannot exist and the button is safe to press twice.
 *
 * The address CORRECTION is behind the row menu, never the default: it is an operator
 * ATTESTATION about a mailbox nothing verified, recorded in the audit log as such.
 */
export function InviteRow({
  tenantId,
  invite,
  write,
}: {
  tenantId: string;
  invite: PendingInviteOut;
  write: ReturnType<typeof useAdminAccess>;
}) {
  const resend = useResendTenantInvitation();
  const resendFeedback = useActionFeedback(resend, { errorDisplay: "inline" });
  const revoke = useRevokeTenantInvitation();
  // The row leaves the list on success, so the outcome is said in a toast rather than on it.
  const revokeFeedback = useActionFeedback(revoke, {
    errorDisplay: "inline",
    successToast: `Invitation for ${invite.email} cancelled`,
  });
  const [correcting, setCorrecting] = useState(false);
  // Cancelling kills the link in their inbox at once, so it is asked for twice.
  const [cancelling, setCancelling] = useState(false);
  const [email, setEmail] = useState("");
  const [attestation, setAttestation] = useState("");

  const busy = resend.isPending || revoke.isPending;
  const correctionMalformed = !EMAIL_SHAPE.test(email.trim());
  const correctionBlocked = correctionMalformed || attestation.trim().length < 3;

  return (
    <li className="space-y-2 py-3.5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-56">
          {/* Two invitations to one domain are told apart by the local part, which is the
              half a truncation eats — so the address wraps, whole, rather than truncating
              behind a title a phone cannot hover. */}
          <p className="text-body font-semibold text-ink [overflow-wrap:anywhere]">
            {invite.email}
          </p>
          <p className="mt-0.5 text-meta text-ink-muted">
            {lookup(ROLE_COPY, invite.role)?.label ?? invite.role} · issued{" "}
            {formatIST(invite.invited_at)} · expires {formatIST(invite.expires_at)}
          </p>
          <p className="mt-0.5 text-meta text-ink-muted">
            Link last sent {formatIST(invite.last_sent_at)} · sent {invite.send_count} time
            {invite.send_count === 1 ? "" : "s"}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2 max-sm:w-full">
          <ActionButton
            type="button"
            variant="secondary-sm"
            status={resendFeedback.status}
            disabled={busy || !write.allowed}
            onClick={() => resend.mutate({ tenantId, invitationId: invite.id })}
          >
            <Send aria-hidden className="h-4 w-4" />
            Send the link again
          </ActionButton>
          <RowMenu
            label={invite.email}
            items={[
              {
                id: "correct",
                label: "Wrong address?",
                disabled: busy || !write.allowed,
                hint: write.allowed ? undefined : (write.reason ?? undefined),
                onSelect: () => {
                  resetIfSettled(resend);
                  setCorrecting(true);
                },
              },
              {
                id: "cancel",
                label: "Cancel it",
                tone: "danger",
                disabled: busy || !write.allowed,
                hint: write.allowed ? undefined : (write.reason ?? undefined),
                onSelect: () => {
                  resetIfSettled(revoke);
                  setCancelling(true);
                },
              },
            ]}
          />
        </div>
      </div>

      {resend.error != null && !correcting && <ProblemNotice error={resend.error} />}
      {revoke.error != null && !cancelling && <ProblemNotice error={revoke.error} />}
      {cancelling && (
        <ConfirmDialog
          title="Cancel this invitation?"
          confirmLabel="Cancel the invitation"
          pendingLabel="Cancelling…"
          cancelLabel="Keep it"
          status={revokeFeedback.status}
          error={revoke.error}
          onCancel={() => {
            resetIfSettled(revoke);
            setCancelling(false);
          }}
          onConfirm={() => revokeFeedback.run({ tenantId, invitationId: invite.id })}
        >
          <p>
            The link sent to {invite.email} stops working now. To let them in later, invite
            them again.
          </p>
        </ConfirmDialog>
      )}
      {resend.data != null && !correcting && <ResentNotice data={resend.data} />}

      <Drawer
        open={correcting}
        onClose={() => setCorrecting(false)}
        title="Send it to a different address"
        description={`The invitation for ${invite.email}.`}
      >
        <div className="space-y-4">
          <p className="text-body text-ink-muted">
            Sends this invitation to a DIFFERENT address, for a mistyped or dead mailbox.
            The new address is your assertion: using the link does not verify it.
          </p>
          <div>
            <label htmlFor={`resend-email-${invite.id}`} className={FIELD_LABEL}>
              Send it to
            </label>
            <input
              id={`resend-email-${invite.id}`}
              type="email"
              value={email}
              maxLength={254}
              onChange={(event) => {
                setEmail(event.target.value);
                resetIfSettled(resend);
              }}
              className={FIELD}
            />
          </div>
          <div>
            <label htmlFor={`resend-attestation-${invite.id}`} className={FIELD_LABEL}>
              How you established it
            </label>
            <textarea
              id={`resend-attestation-${invite.id}`}
              rows={2}
              maxLength={500}
              value={attestation}
              onChange={(event) => {
                setAttestation(event.target.value);
                resetIfSettled(resend);
              }}
              className={FIELD}
            />
            <span className={FIELD_HINT}>
              Required. Say how you know, for example &quot;confirmed on a call with the
              owner&quot; or &quot;from the signed order form&quot;.
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <ActionButton
              type="button"
              status={resendFeedback.status}
              disabled={correctionBlocked || busy || !write.allowed}
              onClick={() =>
                resend.mutate({
                  tenantId,
                  invitationId: invite.id,
                  email: email.trim(),
                  attestation: attestation.trim(),
                })
              }
            >
              Send to the corrected address
            </ActionButton>
            {correctionBlocked && (
              <span className="text-meta text-warn">
                {correctionMalformed
                  ? "That does not look like an email address."
                  : "Say how you established this address."}
              </span>
            )}
          </div>
          {resend.error != null && <ProblemNotice error={resend.error} />}
          {resend.data != null && <ResentNotice data={resend.data} />}
        </div>
      </Drawer>
    </li>
  );
}

function ResentNotice({
  data,
}: {
  data: NonNullable<ReturnType<typeof useResendTenantInvitation>["data"]>;
}) {
  return (
    <NoticeBox tone="ok">
      <p>
        A fresh link is on its way to {data.email}, and the previous one stopped working the
        moment it was cut. It expires {formatIST(data.expires_at)}. This is send {data.send_count} for
        this invitation.
      </p>
    </NoticeBox>
  );
}
