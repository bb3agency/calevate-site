"use client";

import Link from "next/link";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { ActionButton, useActionFeedback, useAsyncAction } from "@/components/arc/feedback";
import { ModalDialog } from "@/components/modalDialog";
import { NoticeBox, ProblemNotice, SECONDARY_BUTTON, Skeleton, formatPhone } from "@/components/ui";
import { AGREEMENTS_TICK, AgreementsTick } from "@/app/c/[slug]/agents/first/AgreementsTick";
import { TickRow } from "@/app/c/[slug]/agents/first/shell";
import { isAcceptanceStale, needsAction, useAcceptAgreement, useAgreementsReadiness } from "@/lib/api/agreements";
import { useCallingNumbers, useDeclareCallingNumbers, type CallingNumberDeclaration } from "@/lib/api/autodialerNotice";
import { queryKeys } from "@/lib/api/hooks";
import { useMembers } from "@/lib/api/members";
import { useClientRealm } from "@/lib/api/session";
import { trialPanelKey } from "@/lib/api/trialCalls";
import { useAcceptPledge, useOutboundPledge } from "@/lib/api/verifyBusiness";

import { PaperworkContext, paperworkKinds, type PaperworkKind, type PaperworkOffer } from "./context";

type Open = { kinds: PaperworkKind[]; retry?: () => void };

/**
 * THE ONE PLACE A PAPERWORK REFUSAL IS RESOLVED (the client realm). A refused action whose
 * reason is an unaccepted agreement, the no-cold-calls pledge or unconfirmed calling numbers
 * opens this dialog where the person is, instead of sending them to a screen the short trial
 * sidebar may hide; accepting runs the refused action again. `useActionFeedback` offers every
 * mutation's refusal here, so a screen wires nothing beyond passing its mutation through it.
 *
 * One refusal is offered once: the same refusal offered again (a screen's own offer, then the
 * feedback hook's for the same failure) keeps the first, whose `retry` is the fuller one.
 */
export function PaperworkProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<Open | null>(null);
  const offered = useRef<unknown>(null);
  const offer = useCallback<PaperworkOffer>((source, retry) => {
    const kinds = paperworkKinds(source);
    if (kinds.length === 0) return false;
    if (source !== null && typeof source === "object" && offered.current === source) return true;
    if (typeof source === "object") offered.current = source;
    setOpen({ kinds, retry });
    return true;
  }, []);
  return (
    <PaperworkContext.Provider value={offer}>
      {children}
      {open ? <PaperworkDialog kinds={open.kinds} retry={open.retry} onClose={() => setOpen(null)} /> : null}
    </PaperworkContext.Provider>
  );
}

const TITLE: Record<PaperworkKind, string> = {
  agreements: "Accept the agreements first",
  pledge: "Take the no-cold-calls pledge first",
  numbers: "Confirm your calling numbers first",
};

/** The numbers a confirmation covers: those already confirmed, then the ones calls need. */
export function numbersToConfirm(data: CallingNumberDeclaration): string[] {
  const all = data.attested && data.state === "notified" ? [...data.declared_clis] : [];
  for (const number of data.undeclared_clis) if (!all.includes(number)) all.push(number);
  return all;
}

/** "Asha" / "Asha or Ravi": the account's named owners, or null when none has a name. */
export function ownerNames(members: readonly { role: string; name?: string | null }[] | undefined): string | null {
  const names = (members ?? []).flatMap((m) => (m.role === "owner" && m.name?.trim() ? [m.name.trim()] : []));
  if (names.length === 0) return null;
  return names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} or ${names.at(-1)}`;
}

export function PaperworkDialog({
  kinds,
  retry,
  onClose,
}: {
  kinds: readonly PaperworkKind[];
  retry?: () => void;
  onClose: () => void;
}) {
  const { session, href } = useClientRealm();
  const client = useQueryClient();
  const wants = new Set(kinds);
  const readiness = useAgreementsReadiness(session);
  // Each read only when this refusal asks for it.
  const pledge = useOutboundPledge(session, wants.has("pledge"));
  const numbers = useCallingNumbers(session, wants.has("numbers"));
  const acceptAgreement = useAcceptAgreement(session);
  const acceptPledge = useAcceptPledge(session);
  const declare = useDeclareCallingNumbers(session);
  // The dialog says each failure itself, beside the button.
  useActionFeedback(acceptAgreement, { errorDisplay: "inline" });
  useActionFeedback(acceptPledge, { errorDisplay: "inline" });
  useActionFeedback(declare, { errorDisplay: "inline" });
  const [ticked, setTicked] = useState<Set<string>>(() => new Set());
  const tick = (key: string, on: boolean) =>
    setTicked((current) => {
      const next = new Set(current);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });

  const viewing = Boolean(session.impersonateOrg);
  const canAccept = readiness.data?.can_accept === true && !viewing;
  // Read only to name whom to ask; a person who can accept never needs it.
  const members = useMembers(session, { enabled: readiness.data !== undefined && !canAccept });
  const docs = wants.has("agreements") ? (readiness.data?.documents ?? []).filter(needsAction) : [];
  const pledgeDue = wants.has("pledge") && pledge.data !== undefined && !pledge.data.is_current;
  const toConfirm = wants.has("numbers") && numbers.data ? numbersToConfirm(numbers.data) : [];
  const numbersDue = wants.has("numbers") && numbers.data !== undefined && (!numbers.data.effective || numbers.data.undeclared_clis.length > 0);
  const due = [
    ...(docs.length > 0 ? [AGREEMENTS_TICK] : []),
    ...(pledgeDue ? ["pledge"] : []),
    ...(numbersDue && toConfirm.length > 0 ? ["numbers"] : []),
  ];
  const loading =
    readiness.isPending || (wants.has("pledge") && pledge.isPending) || (wants.has("numbers") && numbers.isPending);
  const loadError = readiness.error ?? (wants.has("pledge") ? pledge.error : null) ?? (wants.has("numbers") ? numbers.error : null);

  // Each read that failed, not only the first: the others' refusals are what "Try again" is for.
  const retryLoad = () => {
    if (readiness.error) void readiness.refetch();
    if (wants.has("pledge") && pledge.error) void pledge.refetch();
    if (wants.has("numbers") && numbers.error) void numbers.refetch();
  };

  const accept = useAsyncAction(
    async () => {
      try {
        await acceptDue();
      } catch (refused) {
        // What was ticked was replaced while the dialog was open: read it again and ask for
        // every tick again, as signup does, so nothing is accepted unseen.
        if (isAcceptanceStale(refused)) {
          setTicked(new Set());
          await Promise.all([
            readiness.refetch(),
            ...(wants.has("pledge") ? [pledge.refetch()] : []),
            ...(wants.has("numbers") ? [numbers.refetch()] : []),
          ]);
        }
        throw refused;
      }
      // The panels that said "not yet" read these.
      void client.invalidateQueries({ queryKey: trialPanelKey(session.orgSlug) });
      void client.invalidateQueries({ queryKey: queryKeys.dashboard(session.orgSlug) });
      onClose();
      retry?.();
    },
    { errorDisplay: "inline" },
  );

  async function acceptDue(): Promise<void> {
    const statement = readiness.data?.acceptance_statement_version;
    if (docs.length > 0 && statement) {
      for (const doc of docs) {
        await acceptAgreement.mutateAsync({ slug: doc.slug, version: doc.version, statementVersion: statement });
      }
    }
    if (pledgeDue && pledge.data) {
      await acceptPledge.mutateAsync({ version: pledge.data.version, text_sha256: pledge.data.text_sha256 });
    }
    if (numbersDue && numbers.data && toConfirm.length > 0) {
      await declare.mutateAsync({
        numbers: toConfirm,
        attestationVersion: numbers.data.attestation_version,
        attestationSha256: numbers.data.attestation_sha256,
      });
    }
  }

  const title = kinds.length === 1 ? TITLE[kinds[0]] : "A few things to accept first";
  const owner = ownerNames(members.data);
  const blockedNumbers = wants.has("numbers") && numbers.data !== undefined && numbersDue && toConfirm.length === 0;
  const waitingFor = due.every((key) => ticked.has(key)) ? null : "Tick each box first.";

  let body: ReactNode;
  if (loading) body = <Skeleton rows={2} label="Checking what is left to accept" />;
  else if (loadError) body = <ProblemNotice error={loadError} onRetry={retryLoad} />;
  else if (!canAccept)
    body = (
      <p role="status" className="text-body text-ink">
        {owner ? `Only the account owner can accept this. Ask ${owner}.` : "Only the account owner can accept this."}
      </p>
    );
  else
    body = (
      <>
        {due.length > 0 ? (
          <ul className="divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
            {docs.length > 0 ? (
              <AgreementsTick docs={docs} checked={ticked.has(AGREEMENTS_TICK)} onChange={(on) => tick(AGREEMENTS_TICK, on)} />
            ) : null}
            {pledgeDue && pledge.data ? (
              <TickRow
                name="pledge"
                checked={ticked.has("pledge")}
                onChange={(on) => tick("pledge", on)}
                label="I take the no-cold-calls pledge"
                hint="It only calls people who asked to hear from you."
              />
            ) : null}
            {due.includes("numbers") && numbers.data ? (
              <TickRow
                name="numbers"
                checked={ticked.has("numbers")}
                onChange={(on) => tick("numbers", on)}
                label={numbers.data.attestation_text}
                hint={toConfirm.map((n) => formatPhone(n)).join(", ")}
              />
            ) : null}
          </ul>
        ) : blockedNumbers ? null : (
          <p className="text-body text-ink">This is already accepted.</p>
        )}
        {blockedNumbers ? (
          <div className="space-y-2">
            <p className="text-body text-ink">Get a phone number first. Then confirm it.</p>
            <Link href={href(`/c/${session.orgSlug}/phone-number`)} className={SECONDARY_BUTTON} onClick={onClose}>
              Get a number
            </Link>
          </div>
        ) : null}
        {docs.length > 0 && readiness.data?.acceptance_statement ? (
          <p className="text-meta text-ink-faint">{readiness.data.acceptance_statement}</p>
        ) : null}
        {pledgeDue && pledge.data ? (
          <details>
            <summary className="inline-flex min-h-8 cursor-pointer items-center rounded-md text-meta font-medium text-brand-strong touch:min-h-11">
              Read the pledge
            </summary>
            <p className="whitespace-pre-line pb-2 text-meta text-ink-muted">{pledge.data.pledge_text}</p>
          </details>
        ) : null}
        {isAcceptanceStale(accept.error) ? (
          <NoticeBox tone="stop" title="This has just changed">
            <p role="alert" className="mt-1">
              Read it again above and tick each box.
            </p>
          </NoticeBox>
        ) : (
          <ProblemNotice error={accept.error} />
        )}
      </>
    );

  return (
    <ModalDialog
      title={title}
      description={retry ? "Accept below and we try it again." : "Accept below to carry on."}
      onClose={onClose}
      actions={
        <>
          <button type="button" className={SECONDARY_BUTTON} onClick={onClose}>
            Not now
          </button>
          {canAccept && !loading && !loadError && (due.length > 0 || (retry && !blockedNumbers)) ? (
            <ActionButton
              status={accept.status}
              retryable={accept.retryable}
              pendingLabel="Accepting"
              waitingFor={waitingFor}
              onClick={() => accept.run(undefined)}
            >
              {due.length === 0 ? "Try again" : retry ? "Accept and try again" : "Accept"}
            </ActionButton>
          ) : null}
        </>
      }
    >
      <div className="mt-4 space-y-3">{body}</div>
    </ModalDialog>
  );
}
