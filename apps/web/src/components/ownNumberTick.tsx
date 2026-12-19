"use client";

import { useEffect, useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { useGetReadyForTestCall } from "@/lib/api/callService";
import { useClientRealm } from "@/lib/api/session";
import { useOwnNumberCheck } from "@/lib/api/trialCalls";

/**
 * "THIS NUMBER IS MY OWN", REQUIRED WHEREVER A TEST CALL IS PLACED. The dial gate refuses a
 * test call to any other number (`a2p_test_call_own_number_only`, D-855), so the box is shown
 * as what it is: the call button waits for it. A number this account already said was its
 * own starts ticked; the request still sends the tick, so the server's rule is unchanged.
 */
export const OWN_NUMBER_LABEL = "This number is my own";
export const OWN_NUMBER_REASON = "Test calls can only ring a phone that is yours.";
/** The call button's wait while the box is unticked. */
export const OWN_NUMBER_WAIT = "Tick that this number is your own.";

/** The last ten digits, which is how an Indian number is the same however it was typed. */
function digitsOf(number: string): string {
  return number.replace(/\D/g, "").slice(-10);
}

/** How long typing must pause before the number is asked about. */
const ASK_AFTER_MS = 400;

/**
 * The tick for `number`: the person's own choice for this number, else whether the account
 * already attested it. Changing the number drops the choice, since the word was about the
 * old one.
 */
export function useOwnNumberTick(number: string): { mine: boolean; setMine: (on: boolean) => void } {
  const { session } = useClientRealm();
  const check = useOwnNumberCheck(session);
  // A failed check leaves the box unticked for the person to tick, which is the state it had
  // before this check existed; nothing to say about it.
  useActionFeedback(check, { errorDisplay: "inline" });
  const digits = digitsOf(number);
  const [choice, setChoice] = useState<{ digits: string; on: boolean } | null>(null);
  const [known, setKnown] = useState<{ digits: string; attested: boolean } | null>(null);
  const { mutate } = check;
  const getReady = useGetReadyForTestCall(session);
  useActionFeedback(getReady, { errorDisplay: "inline" });
  const { mutate: startTheService } = getReady;
  useEffect(() => {
    if (digits.length < 10 || known?.digits === digits) return undefined;
    const typed = number.trim();
    const timer = window.setTimeout(() => {
      mutate(typed, { onSuccess: (answer) => setKnown({ digits, attested: answer.attested }) });
      // A full number is a call about to be made: the service starts while the box is ticked.
      startTheService();
    }, ASK_AFTER_MS);
    return () => window.clearTimeout(timer);
    // Asked again only when the digits change, not on every keystroke that keeps them.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [digits]);
  const mine =
    choice !== null && choice.digits === digits ? choice.on : known?.digits === digits && known.attested;
  return { mine, setMine: (on) => setChoice({ digits, on }) };
}

/** The box itself, with the reason it is required beside it. */
export function OwnNumberTick({ mine, onChange }: { mine: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex w-fit items-start gap-2 text-sm text-ink touch:min-h-11 touch:py-2.5">
      <input
        type="checkbox"
        name="number-is-mine"
        required
        checked={mine}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-0.5 h-4 w-4 shrink-0 rounded border-line accent-brand-strong touch:h-5 touch:w-5"
      />
      <span>
        <span className="block">{OWN_NUMBER_LABEL}</span>
        <span className="block text-meta text-ink-muted">{OWN_NUMBER_REASON}</span>
      </span>
    </label>
  );
}
