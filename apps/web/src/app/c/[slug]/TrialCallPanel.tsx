"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { PhoneOutgoing } from "lucide-react";

import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { UsageMeter } from "@/components/arc/usage-meter";
import {
  FIELD_INLINE,
  FIELD_LABEL,
  NoticeBox,
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  formatCount,
  formatIST,
} from "@/components/ui";
import { OWN_NUMBER_WAIT, OwnNumberTick, useOwnNumberTick } from "@/components/ownNumberTick";
import { usePaperwork } from "@/components/paperwork/context";
import { TestCallsPausedNote, useTestCallsPaused } from "@/components/phoneService";
import { RowLink } from "@/components/console/checklist";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { canTestCall, isDeleted } from "@/lib/agentState";
import { useAgentLifecycle, useAgents } from "@/lib/api/agents";
import { ApiProblem } from "@/lib/api/client";
import { TEST_CALLS_PAUSED } from "@/lib/api/phoneService";
import { useClientRealm } from "@/lib/api/session";
import {
  testCallIsLive,
  testCallPollMs,
  usePlaceTrialCall,
  useRecentTestCalls,
  useTestCall,
  type TrialPanel,
} from "@/lib/api/trialCalls";

import { LifecycleError } from "./agents/AgentLifecycle";
import { EarlierTestCalls, TestCallFollow } from "./TestCallStatus";
import { HOME, TRIAL } from "./_ui/copy";
import { Why } from "@/components/why";
import { windowWords } from "./campaigns/callingWindow";

/**
 * THE FREE TRIAL, on the dashboard (D-697): what is left of it, a test call, and the one
 * step that ends it.
 *
 * A trial account builds agents and places test calls to a number it types, from a shared
 * WHYB Voice number, and nothing else. Everything a business goes live with — verifying the
 * business, its own phone number, answering calls and calling its leads — opens once it
 * adds credit, and the panel says so in that order.
 *
 * The trial comes WITH the dashboard read (`DashboardOut.trial`, D-787) rather than from its
 * own `GET /v1/trial`, so the card renders in the same paint as the rest of the dashboard:
 * a read of its own would be a second round trip, and a card that arrives late pushes the
 * dashboard down. Renders NOTHING for an account that is not on a trial — a placeholder on
 * every other dashboard would be noise — and the dashboard says its own read's failure.
 *
 * A paying account has no card here: its test calls are placed per agent, on the agent's
 * Training tab (`agents/[agentId]/sections/tryIt.tsx`, D-859; founder, 4 Nov 2026).
 */
export function TrialCallPanel({ slug, trial }: { slug: string; trial: TrialPanel | null | undefined }) {
  const { href } = useClientRealm();
  if (!trial?.on_trial) return null;
  return (
    <TrialCallCard
      trial={trial}
      creditsHref={href(`/c/${slug}/billing?tab=credits`)}
      agentsHref={href(`/c/${slug}/agents`)}
      newAgentHref={href(`/c/${slug}/agents/first`)}
    />
  );
}

/**
 * Why "Make a test call" cannot be pressed yet, in one short line, or null. Exported for the
 * test. `canCall` false is said by the trial's own lines above the form, so not again here.
 */
export function callWait({
  onCall,
  agentsLoading,
  number,
  canCall,
  mine,
}: {
  onCall: boolean;
  agentsLoading: boolean;
  number: string;
  canCall: boolean;
  /** "This number is my own" is ticked: a test call rings only the caller's own phone. */
  mine: boolean;
}): string | null {
  if (!canCall) return null;
  if (onCall) return "Wait for this call to end";
  if (agentsLoading) return "Waiting for your agents to load";
  if (number.trim() === "") return "Type a number to call";
  if (!mine) return OWN_NUMBER_WAIT;
  return null;
}

/**
 * Hands its child whether the followed test call is still ringing or talking. It reads the
 * same query the follow card polls, so it adds no request. Only while that card still polls:
 * a call the engine never closed stops holding the button when the follow window ends, so
 * the button cannot stay grey forever.
 */
function LiveCallGate({ callId, children }: { callId: string | null; children: (onCall: boolean) => ReactNode }) {
  if (callId === null) return <>{children(false)}</>;
  return <FollowedCallGate callId={callId}>{children}</FollowedCallGate>;
}

function FollowedCallGate({ callId, children }: { callId: string; children: (onCall: boolean) => ReactNode }) {
  const { session } = useClientRealm();
  const call = useTestCall(session, callId).data;
  const live = call !== undefined && testCallIsLive(call);
  // Re-read the clock while live: the follow window can end between two polls.
  const [, tick] = useState(0);
  useEffect(() => {
    if (!live) return undefined;
    const timer = window.setInterval(() => tick((n) => n + 1), 5_000);
    return () => window.clearInterval(timer);
  }, [live]);
  return <>{children(live && call !== undefined && testCallPollMs(call) !== false)}</>;
}

/** A status chip: a fact at a glance, never a sentence (the card's days and calls today). */
function Chip({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <li title={title} className="tabular-nums">
      <StatusPill>{children}</StatusPill>
    </li>
  );
}

/** The free minutes as a meter; a trial with no minute limit draws no bar. */
function TrialMinutes({ trial }: { trial: TrialPanel }) {
  const free = trial.free_minutes ?? 0;
  const left = Math.max(0, Math.min(free, trial.minutes_left ?? free));
  return (
    <UsageMeter
      label="Free minutes"
      used={free - left}
      limit={free}
      usedText={formatCount(free - left)}
      limitText={formatCount(free)}
      caption={TRIAL.minutesLeft(formatCount(left), formatCount(free))}
      noLimitText="No minute limit"
      hint={free > 0 && left === 0 ? TRIAL.minutesUsedUp : undefined}
    />
  );
}

function minutesText(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
}

/**
 * The refusal of a Studio test call once the trial's Studio minutes are used
 * (`compliance/trial_access.TRIAL_STUDIO_MINUTES_USED_RULE`). Its remediation names two ways
 * on: the card already offers Add credit, so this adds the other, the agent's voice.
 */
export const STUDIO_MINUTES_USED = "trial_studio_minutes_used";

/** The card itself, separate from the read so it can be tested with a fixed answer. */
export function TrialCallCard({
  trial,
  creditsHref,
  agentsHref,
  newAgentHref,
}: {
  trial: TrialPanel;
  creditsHref: string;
  agentsHref: string;
  newAgentHref: string;
}) {
  const { session, href } = useClientRealm();
  const agents = useAgents(session);
  const place = usePlaceTrialCall(session);
  const [agentId, setAgentId] = useState("");
  const [number, setNumber] = useState("");
  const { mine: numberIsMine, setMine: setNumberIsMine } = useOwnNumberTick(number);
  const offerPaperwork = usePaperwork();

  // Every agent can be test-called, including a draft and one that only answers calls: a
  // draft is got ready first (the same `/prepare` the first run uses), and the server says in
  // its own words what stops that.
  const dialers = agents.data?.filter((agent) => !isDeleted(agent));
  const chosen = agentId || (dialers !== undefined && dialers.length > 0 ? dialers[0].id : "");
  const chosenAgent = dialers?.find((agent) => agent.id === chosen);
  const prepare = useAgentLifecycle(session, chosen);
  // Both failures are said beside the form (ProblemNotice below), so neither is toasted.
  const prepareFeedback = useActionFeedback(prepare, { errorDisplay: "inline" });
  const placeFeedback = useActionFeedback(place, { errorDisplay: "inline" });
  const { paused, errorIsPause } = useTestCallsPaused(place.error);
  const ready = trial.can_call && chosen !== "" && number.trim() !== "" && numberIsMine;
  /* One button runs both steps, so it shows the step in flight. A refusal (`blocked`) is an
     answer the status line gives, not a success to tick. */
  const callStatus: FeedbackStatus =
    prepareFeedback.status === "pending" || prepareFeedback.status === "error"
      ? prepareFeedback.status
      : placeFeedback.status === "success" && place.data?.status !== "queued"
        ? "idle"
        : placeFeedback.status;

  const call = async (): Promise<void> => {
    if (chosenAgent && !canTestCall(chosenAgent)) {
      try {
        await prepare.mutateAsync("prepare");
      } catch (refused) {
        // Getting the agent ready can be refused for paperwork; once it is accepted, the
        // whole press runs again, the ready step and the call.
        offerPaperwork(refused, () => void call().catch(() => undefined));
        throw refused;
      }
    }
    placeFeedback.run({ agentId: chosen, number: number.trim(), numberIsMine });
  };

  // The call just placed is followed by its id; with none placed in this visit, the day's
  // newest test call is, so a reload or a trip to another page loses nothing (D-885).
  const recent = useRecentTestCalls(session);
  const placedId = place.data?.status === "queued" ? (place.data.call_id ?? null) : null;
  const newest = recent.data !== undefined && recent.data.length > 0 ? recent.data[0] : null;
  const followedId = placedId ?? newest?.id ?? null;
  const earlier = recent.data?.filter((row) => row.id !== followedId).slice(0, 2);

  return (
    <Section
      panel
      title={TRIAL.title}
      action={
        <ul className="flex flex-wrap gap-2" aria-label="Your trial at a glance">
          <Chip title={trial.ends_at ? `Ends ${formatIST(trial.ends_at)} IST` : undefined}>
            {TRIAL.daysLeft(trial.days_remaining)}
          </Chip>
          <Chip>{TRIAL.callsToday(trial.calls_today, trial.daily_cap)}</Chip>
        </ul>
      }
    >
      <div className="@container">
        {/* The call on the left; what is left of the trial, and the way out of it, beside it. */}
        <div className="grid grid-cols-1 gap-x-8 gap-y-6 @4xl:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="min-w-0 space-y-4">
            {!trial.pledge_accepted && (
              <NoticeBox
                tone="warn"
                title={TRIAL.pledgeTitle}
                action={
                  <button
                    type="button"
                    className={PRIMARY_BUTTON_SM}
                    onClick={() => offerPaperwork("outbound_pledge_missing")}
                  >
                    {TRIAL.pledgeAction}
                  </button>
                }
              />
            )}

            {trial.blocked_reason && trial.pledge_accepted && (
              <p role="status" className="text-sm text-warn">
                {trial.blocked_reason}
              </p>
            )}

            <form
              className="flex flex-wrap items-start gap-3"
              noValidate
              onSubmit={(event) => {
                event.preventDefault();
                if (ready && callStatus !== "pending") call().catch(() => undefined);
              }}
            >
              <label className="block w-full min-w-0 sm:w-auto">
                <span className={FIELD_LABEL}>{TRIAL.agent}</span>
                {agents.error ? (
                  <span className="mt-1 flex items-center gap-3 text-sm text-ink-muted">
                    {TRIAL.agentsFailed}
                    <button type="button" onClick={() => void agents.refetch()} className={SECONDARY_BUTTON_SM}>
                      {HOME.tryAgain}
                    </button>
                  </span>
                ) : agents.data !== undefined && agents.data.length === 0 ? (
                  <span className="mt-1 flex flex-wrap items-center gap-3 text-sm text-ink-muted">
                    {TRIAL.noAgents}
                    <Link href={newAgentHref} className={SECONDARY_BUTTON_SM}>
                      {TRIAL.buildFirst}
                    </Link>
                  </span>
                ) : (
                  <select
                    value={chosen}
                    onChange={(event) => {
                      setAgentId(event.target.value);
                      place.reset();
                      prepare.reset();
                    }}
                    className={`${FIELD_INLINE} mt-1 h-9 w-full sm:w-auto sm:min-w-48`}
                  >
                    {dialers?.map((agent) => (
                      <option key={agent.id} value={agent.id}>
                        {canTestCall(agent) ? agent.name : `${agent.name} (gets ready when you call)`}
                      </option>
                    ))}
                  </select>
                )}
              </label>
              <label className="block w-full min-w-0 sm:w-auto">
                <span className={FIELD_LABEL}>{TRIAL.number}</span>
                <input
                  value={number}
                  onChange={(event) => {
                    setNumber(event.target.value);
                    place.reset();
                  }}
                  minLength={8}
                  maxLength={20}
                  inputMode="tel"
                  autoComplete="off"
                  placeholder="9876543210 or +919876543210"
                  className={`${FIELD_INLINE} mt-1 h-9 w-full font-mono max-sm:placeholder:text-[13px] sm:w-72`}
                />
              </label>
              <LiveCallGate callId={followedId}>
                {(onCall) => {
                  const wait = paused
                    ? TEST_CALLS_PAUSED
                    : callWait({
                        onCall,
                        agentsLoading: agents.isPending,
                        number,
                        canCall: trial.can_call,
                        mine: numberIsMine,
                      });
                  return (
                    // Level with the two boxes, under a label's height.
                    <div className="flex flex-col gap-1 sm:pt-5">
                      <ActionButton
                        type="submit"
                        // What `callWait` does not name is said by the lines above the form.
                        disabled={wait === null && !ready}
                        waitingFor={wait}
                        status={callStatus}
                        pendingLabel={prepare.isPending ? "Getting it ready" : "Calling"}
                        successLabel="Calling"
                      >
                        <PhoneOutgoing aria-hidden className="h-4 w-4" />
                        Make a test call
                      </ActionButton>
                    </div>
                  );
                }}
              </LiveCallGate>
              <div className="basis-full">
                <OwnNumberTick
                  mine={numberIsMine}
                  onChange={(on) => {
                    setNumberIsMine(on);
                    place.reset();
                  }}
                />
              </div>
            </form>

            {place.data?.status === "blocked" && (
              <p role="status" className="text-sm text-warn">
                {place.data.blocked_reason ?? TRIAL.blocked}
              </p>
            )}
            <LifecycleError error={prepare.error} />
            {place.error && errorIsPause && !paused && <TestCallsPausedNote className="" />}
            {place.error && !errorIsPause && <ProblemNotice error={place.error} />}
            {place.error instanceof ApiProblem && place.error.code === STUDIO_MINUTES_USED && (
              <Link href={href(`/c/${session.orgSlug}/agents/${chosen}?section=voice`)} className={PRIMARY_BUTTON_SM}>
                Choose a Clear voice
              </Link>
            )}

            {followedId !== null ? (
              <TestCallFollow
                key={followedId}
                callId={followedId}
                callerNumber={followedId === placedId ? place.data?.caller_number : null}
                paid={false}
                heading={followedId === placedId ? "This test call" : "Your last test call"}
              />
            ) : null}
            {recent.isError ? (
              <ProblemNotice error={recent.error} onRetry={() => void recent.refetch()} />
            ) : earlier !== undefined ? (
              <EarlierTestCalls calls={earlier} />
            ) : null}
          </div>
          <div className="min-w-0 space-y-4 @max-4xl:border-t @max-4xl:border-line @max-4xl:pt-4 @4xl:border-l @4xl:border-line @4xl:pl-8">
            <TrialMinutes trial={trial} />
            {/* The rules a test call keeps, one line; the whole of them behind a tap. */}
            <div>
              <p className="text-meta text-ink-muted">
                {TRIAL.rules(minutesText(trial.max_call_seconds))}
              </p>
              <Why label={TRIAL.howItWorks}>
                <p>
                  Pick an agent, type an Indian number. It rings from a shared number.
                </p>
                {trial.ends_at ? <p>Your trial ends {formatIST(trial.ends_at)} IST.</p> : null}
                <p>
                  The do-not-call list still applies. Calls go out {windowWords()} unless the number is your own. The
                  agent always says it is an AI when asked.
                </p>
              </Why>
            </div>
            {dialers !== undefined && dialers.length > 0 ? (
              <Link href={agentsHref} className={SECONDARY_BUTTON_SM}>
                {TRIAL.editAgents}
              </Link>
            ) : null}
            <NoticeBox
              tone="neutral"
              title={TRIAL.goLive}
              action={<RowLink href={creditsHref}>{TRIAL.goLiveAction}</RowLink>}
              info="Ends the trial. Opens verification, your number, incoming calls and campaigns."
            />
          </div>
        </div>
      </div>
    </Section>
  );
}
