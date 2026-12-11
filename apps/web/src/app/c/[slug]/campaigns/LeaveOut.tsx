"use client";

import { UserMinus } from "lucide-react";
import { useEffect, useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { StatusPill } from "@/components/console/statusPill";
import { FIELD, ProblemNotice, Skeleton, formatCount, formatPhone } from "@/components/ui";
import {
  useLandlines,
  useLeaveOut,
  useLeaveOutLandlines,
  useLeftOut,
  usePutBack,
} from "@/lib/api/campaigns";
import { useClientRealm } from "@/lib/api/session";

import { FoldSection } from "./FoldSection";
import { asciiDigits } from "@/lib/phoneNumber";

/** Digits a number reaches before the next space can start another (an Indian mobile's ten). */
const NUMBER_DIGITS = 10;

/**
 * Numbers in pasted text: anything with enough digits to be a phone number.
 *
 * A run never crosses a line break or a tab, because a column pasted from a spreadsheet is
 * one number per line (or cell); and within a line a space ends a number once it has ten
 * digits, so "9876543210 9123456789" is two while "98765 43210" and "+91 98765 43210" stay
 * one. A run that crossed them reached the server as one unreadable number, and nobody on
 * the pasted list was left out.
 */
export function phonesIn(text: string): string[] {
  const phones: string[] = [];
  for (const run of text.match(/\+?\p{Nd}[\p{Nd} ()-]{7,}\p{Nd}/gu) ?? []) {
    let current = "";
    for (const part of run.split(/ +/)) {
      current = current ? `${current} ${part}` : part;
      if (asciiDigits(current).length >= NUMBER_DIGITS) {
        phones.push(current);
        current = "";
      }
    }
    if (current) phones.push(current);
  }
  return phones;
}

/**
 * "LEAVE THESE PEOPLE OUT" (W6.2): numbers this campaign never calls, such as existing
 * customers, kept out of any later upload too. Only this campaign: the account's
 * Do-not-call list is the rule for every call and is not changed here.
 */
export function LeaveOut({
  campaignId,
  canWrite,
  refusal,
  stopped,
}: {
  campaignId: string;
  canWrite: boolean;
  refusal: string | undefined;
  stopped: boolean;
}) {
  const { session } = useClientRealm();
  const list = useLeftOut(session, campaignId);
  const leave = useLeaveOut(session, campaignId);
  const putBack = usePutBack(session, campaignId);
  const [text, setText] = useState("");
  const leaveFeedback = useActionFeedback(leave, {
    errorDisplay: "inline",
    successToast: (out) => (out.left_out === 1 ? "1 person left out" : `${formatCount(out.left_out)} people left out`),
  });
  const putBackFeedback = useActionFeedback(putBack, { successToast: "Put back on the list" });
  // The box empties once the numbers are left out, so the next paste starts clean.
  useEffect(() => {
    if (leaveFeedback.status === "success") setText("");
  }, [leaveFeedback.status]);
  const phones = phonesIn(text);
  const disabled = !canWrite || stopped;

  return (
    <FoldSection
      title="Leave people out"
      tone="people"
      hint="Only this campaign. Your Do-not-call list still applies to every call."
    >
      <Landlines campaignId={campaignId} disabled={disabled} refusal={refusal} />
      <div className="space-y-3">
        <label className="block text-meta font-medium text-ink">
          Numbers to leave out
          <textarea
            className={`${FIELD} mt-1 block`}
            rows={3}
            value={text}
            disabled={disabled || leave.isPending}
            placeholder="98765 43210, 91234 56789"
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        {leave.error != null && <ProblemNotice error={leave.error} />}
        <ActionButton
          variant="secondary"
          title={refusal}
          disabled={disabled || phones.length === 0}
          status={leaveFeedback.status}
          pendingLabel="Leaving out"
          successLabel="Left out"
          onClick={() => leaveFeedback.run(phones)}
        >
          <UserMinus aria-hidden className="h-4 w-4" />
          {phones.length > 1 ? `Leave ${formatCount(phones.length)} out` : "Leave out"}
        </ActionButton>
        {leave.data && (leave.data.already > 0 || leave.data.malformed > 0) && (
          <ul role="status" className="flex flex-wrap gap-x-4 gap-y-1">
            {leave.data.already > 0 && (
              <li>
                <StatusPill>{`${formatCount(leave.data.already)} already left out`}</StatusPill>
              </li>
            )}
            {leave.data.malformed > 0 && (
              <li>
                <StatusPill tone="warn">{`${formatCount(leave.data.malformed)} unreadable, skipped`}</StatusPill>
              </li>
            )}
          </ul>
        )}
      </div>

      <div className="mt-6 border-t border-line pt-4">
        {list.isPending ? (
          <Skeleton rows={2} />
        ) : list.isError ? (
          <ProblemNotice error={list.error} onRetry={() => list.refetch()} />
        ) : list.data.total === 0 ? (
          <p className="text-meta text-ink-muted">Nobody left out.</p>
        ) : (
          <>
            <p className="text-meta text-ink-muted">
              {list.data.total === 1 ? "1 person left out" : `${formatCount(list.data.total)} people left out`}
            </p>
            <ul className="mt-2 divide-y divide-line">
              {list.data.people.map((person) => (
                <li key={person.id} className="flex items-center justify-between gap-3 py-2">
                  <span className="min-w-0 break-words text-body text-ink">
                    {person.name ? `${person.name} · ` : ""}
                    {formatPhone(person.phone_e164)}
                    {!person.on_list && <span className="text-meta text-ink-muted"> · not on the list</span>}
                  </span>
                  <ActionButton
                    variant="secondary-sm"
                    title={refusal}
                    disabled={disabled}
                    status={putBack.variables?.includes(person.id) ? putBackFeedback.status : "idle"}
                    pendingLabel="Putting back"
                    successLabel="Put back"
                    onClick={() => putBackFeedback.run([person.id])}
                  >
                    Put back
                  </ActionButton>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </FoldSection>
  );
}

/**
 * Landlines on the list, as the phone company said when it was uploaded. Shown only when there
 * are some: a landline is where an office menu or a voicemail usually answers.
 */
function Landlines({
  campaignId,
  disabled,
  refusal,
}: {
  campaignId: string;
  disabled: boolean;
  refusal: string | undefined;
}) {
  const { session } = useClientRealm();
  const count = useLandlines(session, campaignId);
  const leave = useLeaveOutLandlines(session, campaignId);
  const feedback = useActionFeedback(leave, {
    errorDisplay: "inline",
    successToast: (out) => (out.left_out === 1 ? "1 landline left out" : `${formatCount(out.left_out)} landlines left out`),
  });
  // Nothing is drawn while the count is read: the row exists only for a list with landlines,
  // so a placeholder would flash on every campaign that has none.
  if (count.isPending) return null;
  if (count.isError) {
    return (
      <div className="mb-4 border-b border-line pb-4">
        <ProblemNotice error={count.error} onRetry={() => count.refetch()} />
      </div>
    );
  }
  const landlines = count.data.landlines;
  if (landlines === 0) return null;
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-line pb-4">
      <p className="text-body text-ink">
        {landlines === 1 ? "1 landline on this list" : `${formatCount(landlines)} landlines on this list`}
      </p>
      {leave.error != null && <ProblemNotice error={leave.error} />}
      <ActionButton
        variant="secondary-sm"
        title={refusal}
        disabled={disabled}
        status={feedback.status}
        pendingLabel="Leaving out"
        successLabel="Left out"
        onClick={() => feedback.run(undefined)}
      >
        Leave them out
      </ActionButton>
    </div>
  );
}
