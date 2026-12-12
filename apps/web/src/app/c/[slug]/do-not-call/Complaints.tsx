"use client";

import { StatusPill } from "@/components/console/statusPill";
import { type NoticeTone, ProblemNotice, SECONDARY_BUTTON_SM, formatISTDate } from "@/components/ui";
import { AWAITING_PROOF, useOwnComplaints } from "@/lib/api/callComplaints";
import { type Session } from "@/lib/api/client";
import { useSupportContact, whatsAppHref } from "@/lib/api/helpContact";
import { resolvePlaceholders } from "@/lib/legal/placeholders";
import { lookup } from "@/lib/lookup";

import { WhyTip } from "../agreements/_ui/WhyTip";

const STATUS: Record<string, { label: string; tone: NoticeTone }> = {
  open: { label: "Proof needed", tone: "warn" },
  rejected: { label: "Proof not accepted", tone: "stop" },
  proof_submitted: { label: "Proof sent", tone: "info" },
  accepted: { label: "Closed", tone: "ok" },
};

/**
 * Where the proof goes: our WhatsApp line when one is set up, otherwise our support inbox. Proof
 * is owed by a deadline, so a complaint never shows without a way to send it, even when the
 * WhatsApp line is off or its read failed.
 */
function proofHref(phone: string | null, complaintId: string): string {
  if (phone) return whatsAppHref(phone);
  // The complaint's id, not the person's number: a mail subject is not where a number belongs.
  const subject = encodeURIComponent(`Proof of consent, complaint ${complaintId}`);
  return `mailto:${resolvePlaceholders("{{SUPPORT_EMAIL}}")}?subject=${subject}`;
}

/**
 * Complaints the phone company forwarded about this business's calls. Shown only when there
 * is one: each row is the person, a chip, the date proof is due and one button to send our team
 * the record that they agreed. The number is already on the list below, so nothing here asks the
 * owner to suppress it.
 */
export function Complaints({ session }: { session: Session }) {
  const complaints = useOwnComplaints(session);
  const owed = (complaints.data ?? []).some((c) => AWAITING_PROOF.has(c.status));
  const support = useSupportContact(session, owed);
  if (complaints.error != null) {
    return <ProblemNotice error={complaints.error} onRetry={() => void complaints.refetch()} />;
  }
  if (!complaints.data || complaints.data.length === 0) return null;
  const phone = support.data?.available ? support.data.phone : null;

  return (
    <section aria-label="Complaints about your calls" className="border-t border-line pt-4">
      <h2 className="flex flex-wrap items-center gap-x-1 text-body font-medium text-ink">
        Complaints about your calls
        <WhyTip about="call complaints" label="Why?">
          <p>
            Someone told their phone company they did not agree to your call. We stopped calling
            them. Send proof they agreed by the date shown, or your calls can be stopped.
          </p>
        </WhyTip>
      </h2>
      <ul aria-label="Complaints" className="mt-2 divide-y divide-line">
        {complaints.data.map((c) => {
          const status = lookup(STATUS, c.status) ?? { label: c.status, tone: "neutral" as const };
          const due = formatISTDate(c.proof_due_at);
          return (
            <li key={c.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="font-mono text-body text-ink">{c.to_number}</span>
                <StatusPill tone={status.tone}>{status.label}</StatusPill>
                {AWAITING_PROOF.has(c.status) && due && (
                  <span className="text-meta text-ink-muted">{`By ${due}`}</span>
                )}
              </div>
              {AWAITING_PROOF.has(c.status) && !support.isLoading && (
                <a
                  href={proofHref(phone, c.id)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={SECONDARY_BUTTON_SM}
                >
                  Send proof
                </a>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
