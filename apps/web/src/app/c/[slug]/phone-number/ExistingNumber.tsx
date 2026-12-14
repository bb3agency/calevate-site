"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { EmptyState } from "@/components/console/emptyState";
import { Panel, PanelSections } from "@/components/console/panel";
import { Section, TEXT_ACTION, TEXT_ACTION_DANGER } from "@/components/console/section";
import { SettingRow, SettingRows } from "@/components/console/settingRow";
import { StatusPill } from "@/components/console/statusPill";
import {
  CALLER_ID_COPY,
  CARRIER_LABEL,
  CONCURRENCY_COPY,
  LINE_KIND_LABEL,
  STATUS_COPY,
  modeSummary,
} from "@/components/forwarding/copy";
import { ForwardingCodes } from "@/components/forwarding/ForwardingCodes";
import { ModeChoice } from "@/components/forwarding/ModeChoice";
import { TestPanel } from "@/components/forwarding/TestPanel";
import {
  Disclosure,
  Fact,
  NoticeBox,
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  Skeleton,
  ToggleSwitch,
  formatPhone,
} from "@/components/ui";
import type { Session } from "@/lib/api/client";
import {
  DEFAULT_RING_SECONDS,
  useChangeLine,
  useForwarding,
  useRemoveLine,
  useSaveNumberSwitch,
  useSetSaveNumber,
  type ForwardedLine,
  type ForwardingMode,
} from "@/lib/api/forwarding";
import { AskForMoreLines } from "@/components/callLines/AskForMoreLines";
import { AddCallLine } from "./AddCallLine";
import { callsAtOnce, useMyCallLines } from "@/lib/api/callLines";
import { useBusinessCopy } from "@/lib/api/businessCopy";
import { useWriteAccess } from "@/lib/api/hooks";
import { capabilitiesOf, offerNoun } from "@/lib/businessCapabilities";
import { useClientRealm } from "@/lib/api/session";

/**
 * "YOUR EXISTING NUMBER" on Phone numbers (D-746): the number callers already know, how its
 * calls reach the agent, the codes for the client's own phone and the test. Primary job: see
 * that the forward works, and fix it when it does not.
 */
export function ExistingNumberSection({ fromCalevateHref }: { fromCalevateHref: string }) {
  const { session, href } = useClientRealm();
  const slug = session.orgSlug;
  const forwarding = useForwarding(session);
  const write = useWriteAccess(session, "org:manage", "change how your number forwards");
  const guide = href(`/c/${slug}/phone-number/existing-number`);
  const data = forwarding.data;

  return (
    <>
      <Panel className="empty:hidden">
        <RestrictionNote reason={write.reason} />
      </Panel>
      <Section
        panel
        title="Your existing number"
        description="Keep the number callers know. Its calls reach your agent."
        action={
          data && data.lines.length > 0 && data.lines.length < data.max_lines ? (
            <Link href={guide} className={TEXT_ACTION}>
              Add another
            </Link>
          ) : undefined
        }
      >
        {forwarding.isLoading ? (
          <Skeleton rows={4} label="Loading your numbers" />
        ) : forwarding.error || !data ? (
          <ProblemNotice what="Your numbers did not load." error={forwarding.error ?? new Error("Your numbers did not load.")} onRetry={() => void forwarding.refetch()} />
        ) : data.lines.length === 0 ? (
          <EmptyState
            align="start"
            message="No existing number set up."
            hint="Keep your number. Its calls go to your agent."
            action={
              data.calevate_numbers.length > 0 ? (
                <Link href={guide} className={`${PRIMARY_BUTTON} w-full justify-center sm:w-auto`}>
                  Set it up
                </Link>
              ) : (
                <Link href={fromCalevateHref} scroll={false} className={`${PRIMARY_BUTTON} w-full justify-center sm:w-auto`}>
                  Get your Calevate number first
                </Link>
              )
            }
          />
        ) : (
          <PanelSections>
            {data.lines.map((line) => (
              <LineSettings
                key={line.id}
                session={session}
                line={line}
                allowed={write.allowed}
                testingAvailable={data.testing_available}
              />
            ))}
          </PanelSections>
        )}
      </Section>
    </>
  );
}

/** How many calls the account can have at once. Only Calevate changes it, so the row
 *  offers a request for more rather than a control. */
export function CallsAtOnce({ session }: { session: Session }) {
  const lines = useMyCallLines(session);
  return (
    <Section panel title="Calls at once">
      {lines.isLoading ? (
        <Skeleton rows={1} label="Loading calls at once" />
      ) : lines.error || !lines.data ? (
        <ProblemNotice
          what="Calls at once did not load."
          error={lines.error ?? new Error("This did not load.")}
          onRetry={() => void lines.refetch()}
        />
      ) : (
        <SettingRows className="-my-3">
          <SettingRow
            label={callsAtOnce(lines.data.call_lines)}
            hint={<AskForMoreLines session={session} />}
            value={
              <StatusPill tone={lines.data.in_progress > 0 ? "ok" : "neutral"}>
                {lines.data.in_progress} on a call now
              </StatusPill>
            }
          />
          <AddCallLine session={session} />
        </SettingRows>
      )}
    </Section>
  );
}

function LineSettings({
  session,
  line,
  allowed,
  testingAvailable,
}: {
  session: Session;
  line: ForwardedLine;
  allowed: boolean;
  testingAvailable: boolean;
}) {
  const change = useChangeLine(session, line.id);
  const changeFeedback = useActionFeedback(change, { errorDisplay: "inline" });
  const remove = useRemoveLine(session);
  // The dialog shows a refusal inside itself; on success the line leaves the page, so the
  // outcome is said in a toast.
  const removeFeedback = useActionFeedback(remove, {
    errorDisplay: "inline",
    successToast: `${formatPhone(line.e164)} removed`,
  });
  const [editing, setEditing] = useState(false);
  const [mode, setMode] = useState<ForwardingMode>(line.mode);
  const [seconds, setSeconds] = useState<number>(line.ring_seconds || DEFAULT_RING_SECONDS);
  const [confirming, setConfirming] = useState(false);
  const status = STATUS_COPY[line.status];
  const target = line.calevate_number_e164;

  return (
    <div className="space-y-4">
      {line.quiet_since && (
        <NoticeBox
          tone="warn"
          title="No calls in three days"
          role="status"
          action={
            <a href={`#test-${line.id}`} className={SECONDARY_BUTTON}>
              Test now
            </a>
          }
        >
          Your phone&apos;s forward may be off.
        </NoticeBox>
      )}
      {/* The four read-only facts sit two across: as stacked setting rows they filled a
          phone screen before the one row that can be changed. */}
      <dl className="grid grid-cols-2 gap-x-4 gap-y-4 sm:grid-cols-4">
        <Fact label="Your number">
          <span className="font-mono tabular-nums">{formatPhone(line.e164)}</span>
        </Fact>
        <Fact label="Forwards to">
          {target ? <span className="font-mono tabular-nums">{formatPhone(target)}</span> : "No Calevate number"}
        </Fact>
        <Fact label="Line">
          {line.line_kind === "mobile"
            ? `${LINE_KIND_LABEL.mobile} · ${CARRIER_LABEL[line.carrier]}`
            : LINE_KIND_LABEL[line.line_kind]}
        </Fact>
        <Fact label="Forwarding">
          <StatusPill tone={status.tone}>{status.text}</StatusPill>
        </Fact>
      </dl>
      <SettingRows>
        <SettingRow
          label="Calls"
          value={modeSummary(line.mode, line.ring_seconds)}
          action={
            editing ? undefined : (
              <button
                type="button"
                className={TEXT_ACTION}
                disabled={!allowed}
                onClick={() => {
                  // Every edit starts from what is saved: an edit abandoned with Cancel, or a
                  // line changed since this row mounted, must not be what Save sends.
                  setMode(line.mode);
                  setSeconds(line.ring_seconds || DEFAULT_RING_SECONDS);
                  // A refusal belongs to the attempt it answered, not to the next edit.
                  change.reset();
                  setEditing(true);
                }}
              >
                Change
              </button>
            )
          }
        />
        {line.caller_id_finding && (
          <SettingRow label="Caller's number" value={CALLER_ID_COPY[line.caller_id_finding]} />
        )}
        {line.concurrency_finding && (
          <SettingRow label="Two calls at once" value={CONCURRENCY_COPY[line.concurrency_finding]} />
        )}
      </SettingRows>

      {editing && (
        <form
          className="space-y-4"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            change.mutate(
              {
                line_kind: line.line_kind,
                carrier: line.carrier,
                mode,
                ring_seconds: mode === "all_calls" ? 0 : seconds,
                calevate_number_id: line.calevate_number_id,
              },
              { onSuccess: () => setEditing(false) },
            );
          }}
        >
          <ModeChoice
            idPrefix={`line-${line.id}`}
            mode={mode}
            seconds={seconds}
            disabled={!allowed || change.isPending}
            onChange={(nextMode, nextSeconds) => {
              setMode(nextMode);
              if (nextSeconds > 0) setSeconds(nextSeconds);
            }}
          />
          <p className="text-meta text-ink-muted">Then dial the new codes and test again.</p>
          {change.error != null && <ProblemNotice error={change.error} />}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <button type="button" className={SECONDARY_BUTTON} onClick={() => setEditing(false)}>
              Cancel
            </button>
            <ActionButton type="submit" status={changeFeedback.status} successLabel="Saved" disabled={!allowed}>
              Save
            </ActionButton>
          </div>
        </form>
      )}

      {target && (
        <Disclosure title="Codes for your phone" subtitle="Switch the forward on or off" variant="inline" headingLevel={3}>
          <ForwardingCodes
            session={session}
            carrier={line.carrier}
            lineKind={line.line_kind}
            mode={line.mode}
            seconds={line.ring_seconds}
            calevateNumber={target}
            headingLevel={3}
          />
        </Disclosure>
      )}

      <div id={`test-${line.id}`} className="scroll-mt-24">
        <TestPanel session={session} line={line} allowed={allowed} available={testingAvailable} />
      </div>

      <button type="button" className={TEXT_ACTION_DANGER} disabled={!allowed}
        onClick={() => {
          remove.reset();
          setConfirming(true);
        }}
      >
        Stop using this number
      </button>
      {confirming && (
        <ConfirmDialog
          title={`Stop using ${formatPhone(line.e164)}`}
          confirmLabel="Stop using it"
          pendingLabel="Removing…"
          status={removeFeedback.status}
          error={remove.error}
          onCancel={() => setConfirming(false)}
          onConfirm={() => remove.mutate(line.id, { onSuccess: () => setConfirming(false) })}
        >
          Also switch the forward off on your phone, or calls keep coming.
        </ConfirmDialog>
      )}
    </div>
  );
}

export function SaveNumber({ session }: { session: Session }) {
  const state = useSaveNumberSwitch(session);
  const set = useSetSaveNumber(session);
  // The switch itself shows the new state; a refusal is drawn under it.
  useActionFeedback(set, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "org:manage", "change the save-our-number message");
  // Named for what this business is judged to take; a call back until then (G1-1).
  const offer = offerNoun(capabilitiesOf(useBusinessCopy(session).data));
  return (
    <Section
      panel
      title="Ask callers to save your number"
      info="Sent once to each caller on WhatsApp, only to callers who agreed to messages and are not on your do-not-call list, in their language. It names your business and the number your agent calls from. We pay for it."
    >
      {state.isLoading ? (
        <Skeleton rows={1} label="Loading the setting" />
      ) : state.error || !state.data ? (
        <ProblemNotice what="This setting did not load." error={state.error ?? new Error("This setting did not load.")} onRetry={() => void state.refetch()} />
      ) : (
        <div className="space-y-2">
          <ToggleSwitch
            label={offer ? `Send one message after ${offer}` : "Send one message after a call back"}
            hint={offer ? `After ${offer} or a call back, on WhatsApp.` : "After a call back or what your agent arranges, on WhatsApp."}
            checked={state.data.enabled}
            disabled={!write.allowed || set.isPending}
            onChange={(next) => set.mutate(next)}
          />
          {set.error != null && <ProblemNotice error={set.error} />}
        </div>
      )}
    </Section>
  );
}
