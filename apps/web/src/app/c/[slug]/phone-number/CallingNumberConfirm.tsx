"use client";

/**
 * CONFIRMING A CALLING NUMBER WHERE IT IS GOT (D-1116). The calling-numbers statement
 * (D-941) is the business's own authorisation, so it is asked where the number appears:
 * as a tick on the purchase, and beside a number our team recorded for the account, which
 * only the business may confirm. Both say the exact statement of the calling-numbers card
 * and list what it covers: the numbers confirmed so far plus this one, because a
 * confirmation is the whole list, never an addition to it.
 *
 * Which numbers are confirmed and which are not is the server's read (`confirmed_clis`,
 * `unconfirmed_rented`); this screen never works it out.
 */

import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { FIELD_HINT, NoticeBox, ProblemNotice, formatPhone } from "@/components/ui";
import {
  useCallingNumbers,
  useDeclareCallingNumbers,
  type CallingNumberDeclaration,
} from "@/lib/api/autodialerNotice";
import type { CallingNumbersAtPurchase } from "@/lib/api/ownNumbers";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";

/** The numbers a confirmation adding `number` lists: those confirmed, then it. */
export function confirmationList(data: CallingNumberDeclaration, number: string): string[] {
  return data.confirmed_clis.includes(number) ? data.confirmed_clis : [...data.confirmed_clis, number];
}

/** The statement and the numbers it covers, ticked in one box. */
function Statement({
  data,
  numbers,
  checked,
  disabled,
  onChange,
}: {
  data: CallingNumberDeclaration;
  numbers: string[];
  checked: boolean;
  disabled: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="space-y-2">
      <label className="flex items-start gap-3 text-body text-ink touch:min-h-11">
        <input
          type="checkbox"
          className="mt-0.5 h-4 w-4 shrink-0 accent-brand-strong touch:h-5 touch:w-5"
          checked={checked}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span className="max-w-prose">{data.attestation_text}</span>
      </label>
      <p className={`${FIELD_HINT} tabular-nums`}>
        Numbers listed: {numbers.map((number) => formatPhone(number)).join(", ")}
      </p>
    </div>
  );
}

/**
 * The purchase's tick. Unticked by default: the authorisation is pressed, never assumed.
 * `onChange` hands the purchase the confirmation to send, or null for none.
 */
export function PurchaseCallingNumberTick({
  e164,
  value,
  onChange,
}: {
  e164: string;
  value: CallingNumbersAtPurchase | null;
  onChange: (next: CallingNumbersAtPurchase | null) => void;
}) {
  const { session } = useClientRealm();
  const declaration = useCallingNumbers(session);
  // Without the statement on screen there is nothing to accept; the number is still bought.
  if (!declaration.data) return null;
  const data = declaration.data;
  const numbers = confirmationList(data, e164);
  return (
    <fieldset className="space-y-2 border-t border-line pt-3">
      <legend className="text-body font-medium text-ink">Will your agents call out from it?</legend>
      <Statement
        data={data}
        numbers={numbers}
        checked={value !== null}
        disabled={false}
        onChange={(on) =>
          onChange(
            on
              ? {
                  declared_clis: numbers,
                  attestation_version: data.attestation_version,
                  attestation_sha256: data.attestation_sha256,
                }
              : null,
          )
        }
      />
      <p className={FIELD_HINT}>Leave it unticked if it only takes calls.</p>
    </fieldset>
  );
}

/**
 * Beside a number no confirmation covers, on an account whose agents place calls: one tick
 * and one button, on the calling-numbers card's own route.
 */
export function ConfirmCallingNumber({ e164 }: { e164: string }) {
  const { session } = useClientRealm();
  const declaration = useCallingNumbers(session);
  const declare = useDeclareCallingNumbers(session);
  const feedback = useActionFeedback(declare, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "org:manage", "confirm calling numbers");
  const [ticked, setTicked] = useState(false);

  const data = declaration.data;
  if (!data || !data.applies || !data.unconfirmed_rented.includes(e164)) return null;
  // The authorisation is the business's own act; the server refuses it from a view-as session.
  const allowed = write.allowed && !session.impersonateOrg;
  const numbers = confirmationList(data, e164);
  return (
    <NoticeBox tone="warn" title="Not confirmed as a calling number">
      <div className="mt-2 space-y-3">
        <Statement data={data} numbers={numbers} checked={ticked} disabled={!allowed} onChange={setTicked} />
        <ActionButton
          variant="secondary-sm"
          status={feedback.status}
          disabled={!allowed}
          waitingFor={allowed && !ticked ? "Tick the statement above first." : null}
          pendingLabel="Confirming…"
          successLabel="Confirmed"
          onClick={() =>
            declare.mutate({
              numbers,
              attestationVersion: data.attestation_version,
              attestationSha256: data.attestation_sha256,
            })
          }
        >
          Confirm this number
        </ActionButton>
        {!allowed && <p className={FIELD_HINT}>Only your business can confirm its calling numbers.</p>}
        <ProblemNotice error={declare.error} />
      </div>
    </NoticeBox>
  );
}
