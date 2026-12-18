"use client";

import { PageTop } from "@/components/console/pageTop";
import { InOrder, PageColumns, PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, SECONDARY_BUTTON, Skeleton } from "@/components/ui";
import { usePeRegistration } from "@/lib/api/dltRegistration";
import { useCallingNumbers } from "@/lib/api/autodialerNotice";
import { useActAccess, useWriteAccess, type WriteAccess } from "@/lib/api/hooks";
import { useShellWallet } from "@/lib/api/wallet";
import { useKycRecord, type KycRecord } from "@/lib/api/kyc";
import { useClientSession } from "@/lib/api/session";
import { outboundSteps, useOutboundPledge, type OutboundPledge } from "@/lib/api/verifyBusiness";
import { useScrollToHash } from "@/lib/scrollToHash";

import { AboutVerification } from "./About";
import { CallingNumbers } from "./CallingNumbers";
import { UNNAMED_STATUS, describeVerification, verdictCopy } from "./copy";
import { useVerifyBusinessCopilot } from "./copilot";
import { DltDetails } from "./DltRegistration";
import { PhoneNumbersNext } from "./PhoneNumbersNext";
import { DigiLockerReturn, VerificationSteps, stepStatuses, type Access, type StepStatus } from "./Steps";
import { TRIAL_LOCK_COPY, TrialLockNotice } from "../TrialLockNotice";

/**
 * Verify your business (D-692, one screen since D-875) — the page somebody opens because
 * their outgoing calls stopped, and the page that starts them again.
 *
 * `check_dispatch` refuses a self-serve account's outbound with `kyc_missing` /
 * `kyc_not_verified` or a missing pledge, `launch_blockers` previews the same names, and
 * `POST /v1/numbers/purchase` refuses every tier on the same fact; this is where they all
 * send the client. It used to be two screens, one doing and one explaining, and a client
 * whose calls had stopped had to guess which to open (founder, 24 Oct 2026). Now: the
 * verdict and the one next thing at the top, the four steps with their forms, the DLT
 * registration where one is on file, and the explanations folded at the foot.
 *
 * WHY THERE IS NO "BUY A NUMBER" CONTROL ON THIS PAGE: a number is bought on the
 * phone-number screen, in the business's own name once it is verified (D-693), naming no
 * provider (white label, founder 6 Oct 2026), and rented by our own carrier adapter, never from
 * this page: `campaigns.provisioning.PROVISIONING_IMPLEMENTED = True`.
 *
 * That sentence is also load-bearing for a guard. `scripts/check_docs_drift.py` §5
 * compares prose that STATES a capability constant's value against the constant itself,
 * across three prose kinds — markdown, Python docstrings, and the console's JSDoc — and
 * this file is the console's only such claim, so `tests/capability_claim_guard_test.py`
 * uses it to prove the TSX scanner still works, BY THIS EXACT PATH. Moving it to a sibling
 * module fails that test; deleting it leaves that arm of the scanner unproven.
 *
 * What the page has to get right, each a decision the API already made:
 *
 * 1. **Inbound is unaffected, and it is said before anything else.** The gate lives in
 *    `compliance.service.check_dispatch`, which an inbound call never enters. A client
 *    reading "verification required" will otherwise assume their receptionist is down.
 * 2. **The client cannot self-verify.** They supply details, documents and the pledge; our
 *    review or a DigiLocker result decides the status (Telecom Act 2023 s.3(7)).
 * 3. **The green state comes from `is_verified`, never from `status`.** The server computes
 *    the predicate every gate asks, and a screen that re-derived it would disagree with the
 *    gate on the day it matters (`copy.verdictCopy`).
 * 4. **A failed read is a refusal, never a state.** The KYC record, the pledge and the DLT
 *    registration are three reads; each failure is its own notice with a retry and none
 *    blanks the others, and "outgoing calls are open" is said only when every record it
 *    rests on arrived.
 * 5. **Client-facing text names no telecom or voice vendor.** DigiLocker is named because
 *    it is the government service the owner signs in to, not a supplier of ours.
 */
export default function VerifyBusinessPage() {
  const session = useClientSession();
  const kyc = useKycRecord(session);
  const pledge = useOutboundPledge(session);
  const dlt = usePeRegistration(session);
  // A free trial may accept the pledge; verification opens on a trial only once
  // self-serve verification is live (W1.6, `trial_access.kyc_open_on_trial`, read here
  // through the same selector as `self_verification_available`). Otherwise every write is
  // refused (`trial_kyc_unavailable`), so the forms are shut rather than offered and then
  // refused. A number still waits for the first payment either way.
  const onTrial = useShellWallet(session)?.trial?.test_calls_only === true;
  const trialLocked = onTrial && kyc.data?.self_verification_available !== true;
  const write = useWriteAccess(session, "org:manage", "verify the business");
  const upload = useActAccess(session, "org:manage", "compliance.kyc_documents", "upload verification documents");
  const access: Access = {
    write: trialLocked ? TRIAL_SHUT : write,
    upload: trialLocked ? TRIAL_SHUT : upload,
    pledge: useActAccess(session, "org:manage", "compliance.outbound_pledge", "accept the pledge"),
  };
  const record = kyc.data;
  const outgoingOpen = record ? outgoingState(record, pledge.data) : null;

  const declaration = useCallingNumbers(session);
  const pageFacts = useVerifyBusinessCopilot(kyc, pledge, dlt, outgoingOpen, declaration);

  // "Confirm it" and "Accept the pledge" elsewhere name a section further down this page.
  useScrollToHash(!kyc.isLoading && !pledge.isLoading && !declaration.isLoading);

  if (kyc.isLoading || pledge.isLoading)
    return (
      <Panel>
        <Skeleton rows={8} />
      </Panel>
    );

  const statuses = record ? stepStatuses(record, pledge.data) : [];
  const next = statuses.find((step) => step.state === "todo");
  // Calls are stopped until the numbers are confirmed: that is the first thing to do, so it
  // leads the main column instead of standing beside it.
  const numbersStopCalls =
    declaration.data?.enforced === true &&
    declaration.data.blocker != null &&
    declaration.data.blocker.rule !== "a2p_declaration_not_yet_effective";
  const callingNumbers = <CallingNumbers pageFacts={pageFacts} />;

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            Finish these steps to make outgoing calls.
            {record ? (
              <>
                {" "}
                <b>
                  {statuses.filter((step) => step.state === "done").length} of {statuses.length} steps done.
                </b>
              </>
            ) : null}
          </>
        }
        // A jump on this page stays quiet: the filled button is the step's own.
        actions={
          next ? (
            <a href={`#step-${next.id}`} className={SECONDARY_BUTTON}>
              Go to step {next.number}
            </a>
          ) : undefined
        }
      />
      <Panel className="space-y-3 empty:hidden">
        <DigiLockerReturn session={session} />
        {kyc.error || !record ? (
          <ProblemNotice
            error={kyc.error ?? new Error("The verification record did not load.")}
            onRetry={() => void kyc.refetch()}
          />
        ) : null}
        {trialLocked ? (
          <TrialLockNotice
            lock="kyc"
            body={pledge.data?.is_current === false ? TRIAL_LOCK_COPY.kyc.pledgeDueBody : undefined}
          />
        ) : null}
      </Panel>
      <PageColumns
        mixed
        // "Incoming calls still work" is read before the steps, by a screen reader too.
        sideFirst
        side={
          <>
            {record ? (
              <InOrder place={1}>
                <OutgoingSummary record={record} pledge={pledge.data} open={outgoingOpen} />
              </InOrder>
            ) : null}
            {numbersStopCalls ? null : <InOrder place={4}>{callingNumbers}</InOrder>}
            <InOrder place={5}>
              <PhoneNumbersNext />
            </InOrder>
            <InOrder place={6}>
              {dlt.error ? (
                <Panel>
                  <ProblemNotice error={dlt.error} onRetry={() => void dlt.refetch()} />
                </Panel>
              ) : (
                // Only a registration somebody filed: since D-692 none is needed to call.
                dlt.data?.recorded && <DltDetails registration={dlt.data} />
              )}
            </InOrder>
          </>
        }
      >
        {numbersStopCalls ? <InOrder place={2}>{callingNumbers}</InOrder> : null}
        {record && (
          <InOrder place={3}>
            <VerificationSteps
              session={session}
              record={record}
              pledge={pledge.data}
              pledgeError={pledge.error}
              onPledgeRetry={() => void pledge.refetch()}
              access={access}
            />
          </InOrder>
        )}
      </PageColumns>
      <AboutVerification record={record} outgoingOpen={outgoingOpen === true} />
    </PageStack>
  );
}

const TRIAL_SHUT: WriteAccess = {
  allowed: false,
  reason: "Verification opens once you add credit.",
  unknown: false,
};

/**
 * `true` when outgoing calls are open, `false` when something is left, `null` when the
 * answer rests on a record that did not load (the pledge): never "open" on a failed read.
 */
function outgoingState(record: KycRecord, pledge: OutboundPledge | undefined): boolean | null {
  if (outboundSteps(record, pledge).length > 0) return false;
  return pledge === undefined ? null : true;
}

/** The sentence for the one next thing, in the owner's words. */
function nextSentence(step: StepStatus, record: KycRecord, pledge: OutboundPledge | undefined): string {
  switch (step.id) {
    case "details":
      return "Next: add your business details.";
    case "certificate":
      return "Next: upload the business certificate.";
    case "owner":
      if (record.digilocker_outstanding) return "Next: finish the DigiLocker check.";
      return record.status === "rejected" ? "Next: correct it and send the owner's ID again." : "Next: verify the owner's identity.";
    case "pledge":
      return pledge?.accepted_version != null
        ? "Next: accept the updated no-cold-calls pledge."
        : "Next: accept the no-cold-calls pledge.";
  }
}

/**
 * Whether outgoing calls were open before: a check that was passed (and has since lapsed or
 * been withdrawn), or a pledge accepted in an older version. Only then is "paused" true; a
 * business that never cleared the steps is told they open after them (e2e audit OB-12).
 */
function wasOpen(record: KycRecord, pledge: OutboundPledge | undefined): boolean {
  const checkLapsed = record.status === "verified" || record.status === "expired";
  const pledgeOutdated = pledge !== undefined && pledge.accepted_version !== null && !pledge.is_current;
  return checkLapsed || pledgeOutdated;
}

/**
 * Where outgoing calls stand: open, or paused with the one next thing (the page's top carries
 * the jump to it). Inbound is said before the verdict, because "paused" read alone sounds like
 * the phone line is down.
 */
function OutgoingSummary({
  record,
  pledge,
  open,
}: {
  record: KycRecord;
  pledge: OutboundPledge | undefined;
  open: boolean | null;
}) {
  if (open === null) return null;
  if (open) {
    const checked = describeVerification(record);
    return (
      <Section panel title="Outgoing calls are open" action={<StatusPill tone="ok">Open</StatusPill>}>
        <p className="text-body text-ink-muted">
          Verified, and the pledge is accepted.{checked ? ` ${checked}` : ""}
        </p>
      </Section>
    );
  }
  const next = stepStatuses(record, pledge).find((step) => step.state === "todo");
  const verdict = record.is_verified ? null : verdictCopy(record);
  const paused = wasOpen(record, pledge);
  const refused = record.status === "rejected" && !record.is_verified;
  return (
    <Section
      panel
      title={paused ? "Outgoing calls are paused" : "Outgoing calls open after these steps"}
      action={
        <StatusPill tone={paused || refused ? "stop" : "warn"}>
          {refused ? "Not accepted" : paused ? "Paused" : "Not open yet"}
        </StatusPill>
      }
    >
      <div className="space-y-1.5 text-body text-ink">
        <p>Incoming calls still work.</p>
        {verdict && (
          <p>
            <span>{verdict.headline}</span>
            {verdict === UNNAMED_STATUS && <span> {verdict.next}</span>}
          </p>
        )}
        {verdict && record.rejection_reason && (
          <p>
            <span className="font-semibold">What we said:</span> {record.rejection_reason}
          </p>
        )}
        <p className="text-ink-muted">
          {next
            ? nextSentence(next, record, pledge)
            : "Nothing to do. We will tell you when it is reviewed."}
        </p>
      </div>
    </Section>
  );
}
