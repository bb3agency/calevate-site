"use client";

import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import {
  ArrowRight,
  Bot,
  MessageSquare,
  PencilLine,
  PhoneCall,
  PhoneOff,
  RotateCcw,
  Sprout,
  Target,
} from "lucide-react";

import { useActionFeedback } from "@/components/arc/feedback";
import { useOwnNumberTick } from "@/components/ownNumberTick";
import { useTestCallsPaused } from "@/components/phoneService";
import {
  FIELD_GROUP,
  FIELD_GROUP_AFFIX,
  FIELD_GROUP_INPUT,
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  Skeleton,
} from "@/components/ui";
import { useAcceptAgreement, useAgreementsReadiness, needsAction } from "@/lib/api/agreements";
import type { Agent } from "@/lib/api/agents";
import { useCampaignTestCall } from "@/lib/api/campaignWorkspace";
import { ApiProblem, type CallSummary } from "@/lib/api/client";
import type { FirstRunJob } from "@/lib/api/firstRun";
import { useMe } from "@/lib/api/hooks";
import { useLineTestCall } from "@/lib/api/inboundLines";
import { TEST_CALLS_PAUSED, isPhoneServiceDown } from "@/lib/api/phoneServiceCodes";
import { useClientRealm } from "@/lib/api/session";
import { useTrialPanel } from "@/lib/api/trialCalls";
import { useAcceptPledge, useOutboundPledge } from "@/lib/api/verifyBusiness";
import { callIntroFor, trialMinutesLine, workHref, type FirstWork } from "@/lib/firstAgent";
import { lookup } from "@/lib/lookup";

import { CallStage, limitIcon, type CallPhase } from "./LiveStage";
import { AGREEMENTS_TICK, AgreementsTick } from "./AgreementsTick";
import { FirstWordsPlayer } from "./FirstWordsPlayer";
import { WorkOpening } from "./OpeningLine";
import { StepScreen, TickRow } from "./shell";
import { FIRST } from "../../_ui/copy";

/** The three things a new owner should know before they hear their agent (D-855). */
export const HONEST_WORDS = [
  { icon: Bot, line: "It is an AI, and says so when asked." },
  {
    icon: Target,
    line: "It only knows what you told it.",
  },
  {
    icon: Sprout,
    line: "This is version one. You improve it next.",
  },
] as const;

/** Said while Pip writes a work that already has a script again (after a language change). */
export const WORK_REWRITING = "Pip is writing it again. The new words show here in a moment.";

/** A refusal that is a limit of the trial, not a fault: it gets the limit's own frame. */
export function isLimitRule(rule: string | null | undefined): boolean {
  return Boolean(rule && /daily_cap|minutes_used|trial_ended/.test(rule));
}

/**
 * The test line itself is not set up (`trial_calls.NOT_READY_RULE`). Nothing the owner retries
 * changes that, so its frame offers no "Try again": it offers typing to the agent instead, the
 * one way to try it that needs no line.
 */
export const NO_TEST_LINE_RULE = "trial_calling_not_ready";

function NoTestLine({
  name,
  detail,
  trainingHref,
  changeHref,
}: {
  name: string;
  detail: string | null | undefined;
  trainingHref: string;
  changeHref: string;
}) {
  return (
    <CallStage
      phase="limit"
      name={name}
      title="No test line yet"
      icon={PhoneOff}
      detail={detail ?? "Phone test calls are not switched on yet."}
      actions={
        <>
          <Link href={trainingHref} className={PRIMARY_BUTTON}>
            <MessageSquare aria-hidden className="h-4 w-4" />
            Type to it instead
          </Link>
          <Link href={changeHref} className={SECONDARY_BUTTON}>
            <PencilLine aria-hidden className="h-4 w-4" />
            Change what it says
          </Link>
        </>
      }
    />
  );
}

/**
 * STEP 4, HEAR IT (D-855, Phase 3b): one screen before the call, then the call itself on the
 * stage.
 *
 * Before the call: three honest lines, what it says first (with a way to hear it in the page,
 * no call needed), then only the ticks still outstanding: the agreements not yet accepted as
 * one tick whose documents open in place (W1.5), the no-cold-calls pledge, and "this number
 * is mine", each of those two its own. Then the number and the button. No code is sent to
 * the phone.
 *
 * The button accepts what was ticked (`POST /v1/legal/acceptances` per document, the pledge),
 * then rings the number through the first work's own engine agent: the draft line's test
 * call (`POST /v1/inbound-lines/{id}/test-call`, which readies the line as a test holder) or
 * the draft campaign's (`POST /v1/campaigns/{id}/test-call`). Every gate a test call keeps
 * (the daily cap, the trial's minutes and Studio minutes; calling hours only without the
 * own-number tick) is the one that answers, in its own words. From the press on, the stage
 * shows the call as the call: getting ready, dialling, ringing, talking with a clock, ended;
 * or why it did not connect, with a way to try again. There is no live transcript, so none
 * is pretended.
 */
export function HearItStep({
  agent,
  work,
  jobs,
  calls,
  readyMade = false,
  onBack,
  onEnded,
}: {
  agent: Agent;
  work: FirstWork;
  jobs: readonly FirstRunJob[];
  calls: readonly CallSummary[] | undefined;
  /** Pip was not available, so the work starts from the ready-made script for its job. */
  readyMade?: boolean;
  onBack: () => void;
  onEnded: (call: CallSummary) => void;
}) {
  const { session } = useClientRealm();
  const panel = useTrialPanel(session);
  const me = useMe(session);
  const business = me.data?.organization?.name ?? "your business";

  if (panel.isPending) return <Skeleton rows={4} label="Checking your test calls" />;
  if (panel.isError) return <ProblemNotice error={panel.error} onRetry={() => void panel.refetch()} />;
  return (
    <CallYou agent={agent} work={work} jobs={jobs} calls={calls} business={business} readyMade={readyMade} onBack={onBack} onEnded={onEnded} />
  );
}

/**
 * The work's test call: the line's or the campaign's, the same answer either way. From the
 * press on, the call stage IS its feedback (preparing, dialling, ringing, or the refusal in its
 * own words with a way to try again), so a failure is shown there, not toasted, and nothing
 * offers Undo: a call placed cannot be.
 */
function useWorkTestCall(work: FirstWork) {
  const { session } = useClientRealm();
  const line = useLineTestCall(session, work.kind === "line" ? work.id : "");
  const campaign = useCampaignTestCall(session, work.kind === "campaign" ? work.id : "");
  useActionFeedback(line, { errorDisplay: "inline" });
  useActionFeedback(campaign, { errorDisplay: "inline" });
  return work.kind === "line" ? line : campaign;
}

function CallYou({
  agent,
  work,
  jobs,
  calls,
  business,
  readyMade,
  onBack,
  onEnded,
}: {
  agent: Agent;
  work: FirstWork;
  jobs: readonly FirstRunJob[];
  calls: readonly CallSummary[] | undefined;
  business: string;
  readyMade: boolean;
  onBack: () => void;
  onEnded: (call: CallSummary) => void;
}) {
  const { session, href } = useClientRealm();
  const panel = useTrialPanel(session);
  const readiness = useAgreementsReadiness(session);
  const pledge = useOutboundPledge(session);
  const acceptAgreement = useAcceptAgreement(session);
  const acceptPledge = useAcceptPledge(session);
  const place = useWorkTestCall(work);
  // The call stage below is these actions' feedback too (`useWorkTestCall`): each failure is
  // shown there, not toasted.
  useActionFeedback(acceptAgreement, { errorDisplay: "inline" });
  useActionFeedback(acceptPledge, { errorDisplay: "inline" });
  const numberId = useId();
  const [number, setNumber] = useState("");
  const [ticked, setTicked] = useState<Set<string>>(() => new Set());
  // "This number is my own" starts ticked for a number this account already said was its
  // own, as on every other test-call screen; changing the number drops the choice.
  const own = useOwnNumberTick(number);
  // The press of "Call me now": from then on the stage, not the form, is the screen.
  // `dialled`: the ring was asked for (before it, the agreements and the draft are being
  // made ready). `skip`: the call this attempt replaces, so "Call me again" never shows the
  // missed call's row as the new one.
  const [attempt, setAttempt] = useState<{
    at: number;
    refused: string | null;
    /** The rule behind `refused`, so that refusal gets its own way on. */
    refusedRule?: string | null;
    dialled: boolean;
    skip: string | null;
  } | null>(null);
  const trial = panel.data;

  const tick = (key: string, on: boolean) =>
    setTicked((current) => {
      const next = new Set(current);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });

  const viewing = Boolean(session.impersonateOrg);
  const docs = (readiness.data?.documents ?? []).filter(needsAction);
  const pledgeOutstanding = pledge.data !== undefined && !pledge.data.is_current;
  const canAccept = readiness.data?.can_accept === true && !viewing;
  // The agreements are one tick (W1.5); each is still accepted on its own at the press, one
  // ledger row per document and version. The pledge and "this number is mine" stay their own.
  const outstanding = [...(docs.length > 0 ? [AGREEMENTS_TICK] : []), ...(pledgeOutstanding ? ["pledge"] : [])];
  const allTicked = own.mine && outstanding.every((key) => ticked.has(key));
  const busy = acceptAgreement.isPending || acceptPledge.isPending || place.isPending;
  const loading = readiness.isPending || pledge.isPending;
  const { paused } = useTestCallsPaused(place.error);
  const waitingFor = busy
    ? null
    : paused
      ? TEST_CALLS_PAUSED
      : loading
      ? "Checking what is left to agree."
      : docs.length > 0 && !canAccept
        ? viewing
          ? FIRST.viewOnly
          : "Only the account's owner can accept its agreements."
        : number.trim().length < 8
          ? "Enter your mobile number."
          : !allTicked
            ? "Tick each box above."
            : null;
  const failure = acceptAgreement.error ?? acceptPledge.error ?? place.error;

  const dial = (skip: string | null = null) => {
    setAttempt({ at: Date.now(), refused: null, dialled: true, skip });
    place.mutate({
      number: number.trim(),
      numberIsMine: true,
    });
  };

  const ring = async () => {
    setAttempt({ at: Date.now(), refused: null, dialled: false, skip: null });
    const statement = readiness.data?.acceptance_statement_version;
    for (const doc of docs) {
      if (!statement) break;
      await acceptAgreement.mutateAsync({
        slug: doc.slug,
        version: doc.version,
        statementVersion: statement,
      });
    }
    if (pledgeOutstanding && pledge.data) {
      await acceptPledge.mutateAsync({
        version: pledge.data.version,
        text_sha256: pledge.data.text_sha256,
      });
    }
    const fresh = await panel.refetch();
    if (fresh.data?.can_call === false && fresh.data.blocked_reason) {
      setAttempt({
        at: Date.now(),
        refused: fresh.data.blocked_reason,
        refusedRule: fresh.data.blocked_rule ?? null,
        dialled: false,
        skip: null,
      });
      return;
    }
    dial();
  };

  const startOver = () => {
    place.reset();
    acceptAgreement.reset();
    acceptPledge.reset();
    setAttempt(null);
  };

  const intro = callIntroFor(jobs, business);
  const trainingHref = href(`/c/${session.orgSlug}/agents/${agent.id}?section=training`);

  if (attempt !== null) {
    return (
      <StepScreen title={`Hear ${agent.name} on your phone`} hint={intro}>
        <CallInProgress
          agent={agent}
          calls={calls}
          since={attempt.at}
          skip={attempt.skip}
          preparing={!attempt.dialled}
          placing={place.isPending}
          placed={place.data ?? null}
          refused={attempt.refused}
          refusedRule={attempt.refusedRule ?? null}
          failure={failure}
          onRetry={dial}
          onStartOver={startOver}
          // A refused ring is asked again as it was; a failure before it starts the form over,
          // since the agreements or the draft may not have gone through.
          onRetryFailure={
            place.error
              ? () => {
                  place.reset();
                  dial();
                }
              : startOver
          }
          onEnded={onEnded}
          creditHref={href(`/c/${session.orgSlug}/billing?tab=credits`)}
          changeHref={href(workHref(session.orgSlug, work))}
          voiceHref={href(`/c/${session.orgSlug}/agents/${agent.id}?section=voice`)}
          trainingHref={trainingHref}
        />
      </StepScreen>
    );
  }

  // A paying account whose test would ring from the unset shared number is refused at the press
  // too, so the missing line is said up front on either kind of account.
  const noTestLine = trial?.can_call === false && trial.blocked_rule === NO_TEST_LINE_RULE;
  const blocked =
    (trial?.on_trial || noTestLine) && !trial?.can_call && trial?.blocked_reason ? trial.blocked_reason : null;

  return (
    <StepScreen
      title={`Hear ${agent.name} on your phone`}
      hint={intro}
      onBack={onBack}
      primary={
        blocked ? undefined : (
          <>
            <PhoneCall aria-hidden className="h-4 w-4" />
            Call me now
          </>
        )
      }
      pending={busy}
      waitingFor={waitingFor}
      onSubmit={() => void ring().catch(() => undefined)}
    >
      {noTestLine ? (
        <NoTestLine
          name={agent.name}
          detail={blocked}
          trainingHref={trainingHref}
          changeHref={href(workHref(session.orgSlug, work))}
        />
      ) : blocked ? (
        <CallStage
          phase="limit"
          name={agent.name}
          icon={limitIcon(null)}
          detail={blocked}
          actions={
            <Link href={href(workHref(session.orgSlug, work))} className={SECONDARY_BUTTON}>
              <PencilLine aria-hidden className="h-4 w-4" />
              Change what it says
            </Link>
          }
        />
      ) : null}

      <ul className="space-y-2">
        {HONEST_WORDS.map(({ icon: Icon, line }) => (
          <li key={line} className="flex items-start gap-3 text-body text-ink">
            <span
              aria-hidden
              className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-brand-soft text-brand-strong"
            >
              <Icon className="h-4 w-4" />
            </span>
            <span className="pt-0.5">{line}</span>
          </li>
        ))}
      </ul>

      {viewing ? (
        <RestrictionNote reason={FIRST.viewOnly} />
      ) : readiness.data && !readiness.data.can_accept && docs.length > 0 ? (
        <RestrictionNote
          reason={readiness.data.can_accept_reason ?? "Only the account's owner can accept its agreements."}
        />
      ) : null}

      <WorkOpening work={work} lang={agent.language_primary} writeHref={href(workHref(session.orgSlug, work))} />
      {work.ready && work.writing ? (
        <p role="status" className="text-meta text-ink-muted">
          {WORK_REWRITING}
        </p>
      ) : null}
      {readyMade ? <p className="text-meta text-ink-muted">{FIRST.workReadyMade}</p> : null}
      <FirstWordsPlayer
        session={session}
        agentId={agent.id}
        work={work.ready ? work : null}
        lang={agent.language_primary}
        version={work.opening}
      />

      <div>
        <label htmlFor={numberId} className="text-heading text-ink">
          Your mobile number
        </label>
        <div className={`${FIELD_GROUP} mt-2 sm:max-w-xs`}>
          <span aria-hidden className={FIELD_GROUP_AFFIX}>
            +91
          </span>
          <input
            id={numberId}
            type="tel"
            inputMode="tel"
            autoComplete="tel-national"
            enterKeyHint="go"
            maxLength={20}
            value={number}
            placeholder="98765 43210"
            onChange={(event) => setNumber(event.target.value)}
            className={`${FIELD_GROUP_INPUT} pl-16 font-mono text-[16px]`}
          />
        </div>
        {trial?.on_trial ? <p className="mt-2 text-meta text-ink-muted">{trialMinutesLine(trial)}</p> : null}
      </div>

      {loading ? (
        <Skeleton rows={2} label="Checking what is left to agree" />
      ) : (
        <fieldset>
          <legend className="text-heading text-ink">Before it rings</legend>
          {readiness.isError ? (
            <ProblemNotice error={readiness.error} onRetry={() => void readiness.refetch()} />
          ) : null}
          <ul className="mt-2 divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
            {docs.length > 0 ? (
              <AgreementsTick
                docs={docs}
                checked={ticked.has(AGREEMENTS_TICK)}
                onChange={(on) => tick(AGREEMENTS_TICK, on)}
              />
            ) : null}
            {pledgeOutstanding && pledge.data ? (
              <TickRow
                name="pledge"
                checked={ticked.has("pledge")}
                onChange={(on) => tick("pledge", on)}
                label="I take the no-cold-calls pledge"
                hint="It only calls people who asked to hear from you."
              />
            ) : null}
            <TickRow
              name="mine"
              checked={own.mine}
              onChange={own.setMine}
              label="This number is my own"
              hint="Test calls only ring a phone you own."
            />
          </ul>
          {docs.length > 0 && readiness.data?.acceptance_statement ? (
            <p className="mt-2 text-meta text-ink-faint">{readiness.data.acceptance_statement}</p>
          ) : null}
          {pledgeOutstanding && pledge.data ? (
            <details className="mt-1">
              <summary className="inline-flex min-h-8 cursor-pointer touch:min-h-11 items-center rounded-md text-meta font-medium text-brand-strong">
                Read the pledge
              </summary>
              <p className="whitespace-pre-line pb-2 text-meta text-ink-muted">{pledge.data.pledge_text}</p>
            </details>
          ) : null}
        </fieldset>
      )}

      {!agent.engine_voice_id ? (
        <p role="status" className="text-meta text-warn">
          {agent.name} needs a voice before it can ring you.{" "}
          <Link
            href={href(`/c/${session.orgSlug}/agents/${agent.id}?section=voice`)}
            className="font-medium underline underline-offset-2"
          >
            Choose one
          </Link>
        </p>
      ) : null}
    </StepScreen>
  );
}

const WATCH_MS = 3000;
/** How long "Call ended" holds before the next step, so the end is seen, not skipped. */
const ENDED_HOLD_MS = 1600;

/** A call that ended without a conversation, in the owner's words. */
const NOT_CONNECTED: Record<string, string> = {
  no_answer: "You didn't pick up, so it couldn't talk to you.",
  busy: "Your line was busy.",
  failed: "The call didn't connect. Check your phone has signal.",
  voicemail: "It reached your voicemail.",
};

/** The phase the stage shows, from what has happened since the press. */
export function callPhaseOf({
  preparing,
  placing,
  placedStatus,
  callStatus,
  refused,
  failed,
  limit,
}: {
  preparing: boolean;
  placing: boolean;
  placedStatus: "queued" | "blocked" | null;
  callStatus: string | null;
  refused: boolean;
  failed: boolean;
  limit: boolean;
}): CallPhase {
  if (failed) return "error";
  if (refused || placedStatus === "blocked") return limit ? "limit" : "missed";
  if (preparing) return "preparing";
  if (placing || placedStatus === null) return "dialling";
  switch (callStatus) {
    case null:
    case "queued":
      return "dialling";
    case "ringing":
      return "ringing";
    case "in_progress":
      return "talking";
    case "completed":
      return "ended";
    default:
      return "missed";
  }
}

/**
 * The call from the press on. Its row is read every few seconds while it is live, because the
 * change stream slows to a safety poll when healthy and the owner is watching this one call.
 */
function CallInProgress({
  agent,
  calls,
  since,
  skip,
  preparing,
  placing,
  placed,
  refused,
  refusedRule,
  failure,
  onRetry,
  onRetryFailure,
  onStartOver,
  onEnded,
  creditHref,
  changeHref,
  voiceHref,
  trainingHref,
}: {
  agent: Agent;
  calls: readonly CallSummary[] | undefined;
  since: number;
  skip: string | null;
  preparing: boolean;
  placing: boolean;
  placed: {
    status: "queued" | "blocked";
    call_id?: string | null;
    blocked_reason?: string | null;
    blocked_rule?: string | null;
  } | null;
  refused: string | null;
  refusedRule: string | null;
  failure: Error | null;
  onRetry: (skip: string | null) => void;
  onRetryFailure: () => void;
  onStartOver: () => void;
  onEnded: (call: CallSummary) => void;
  creditHref: string;
  /** The work's own page, where what it says is changed. */
  changeHref: string;
  voiceHref: string;
  /** The agent's Training tab, where it can be typed to when there is no test line. */
  trainingHref: string;
}) {
  const { session } = useClientRealm();
  const queries = useQueryClient();
  // By the id the server gave the call it placed. `started_at` stays null until a call
  // connects, so matching on it alone left a ringing or unanswered call on "dialling".
  const call =
    placed?.status === "queued"
      ? calls?.find((row) =>
          placed.call_id
            ? row.id === placed.call_id
            : row.id !== skip && Date.parse(row.created_at ?? row.started_at ?? "") >= since - 60_000,
        )
      : undefined;
  // Some trial limits are checked only as the call is placed (the trial's Studio minutes, the
  // day's cap under the shared line's lock), so they arrive as a refusal rather than a
  // `blocked` answer. They are still limits: shown with the limit's own way forward, never as
  // an error whose "Try again" asks the same refusal again.
  const failedProblem = failure instanceof ApiProblem ? failure : null;
  const limitFailure = failedProblem !== null && isLimitRule(failedProblem.code);
  const rule = placed?.blocked_rule ?? refusedRule ?? (limitFailure ? failedProblem.code : null);
  const noTestLine = rule === NO_TEST_LINE_RULE;
  const limit = refused !== null || noTestLine || isLimitRule(rule);
  const phase = callPhaseOf({
    preparing,
    placing,
    placedStatus: placed?.status ?? null,
    callStatus: call?.status ?? null,
    refused: refused !== null || limitFailure,
    failed: failure !== null && !limitFailure,
    limit,
  });
  const failedWords = isPhoneServiceDown(failedProblem)
    ? TEST_CALLS_PAUSED
    : failedProblem
      ? [failedProblem.message, failedProblem.remediation].filter(Boolean).join(" ")
      : null;
  const live = phase === "dialling" || phase === "ringing" || phase === "talking";
  const [answeredAt, setAnsweredAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const handedOn = useRef(false);

  useEffect(() => {
    if (!live || placed?.status !== "queued") return undefined;
    const timer = window.setInterval(
      () =>
        void queries.invalidateQueries({
          queryKey: ["calls", session.orgSlug],
        }),
      WATCH_MS,
    );
    return () => window.clearInterval(timer);
  }, [live, placed?.status, queries, session.orgSlug]);

  useEffect(() => {
    if (phase !== "talking") return undefined;
    if (answeredAt === null) setAnsweredAt(Date.now());
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, [phase, answeredAt]);

  const ended = phase === "ended" && call ? call : null;
  useEffect(() => {
    if (!ended || handedOn.current) return undefined;
    const timer = window.setTimeout(() => {
      handedOn.current = true;
      onEnded(ended);
    }, ENDED_HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [ended, onEnded]);

  const talked =
    phase === "ended"
      ? (call?.duration_s ?? 0)
      : answeredAt === null
        ? 0
        : Math.max(0, Math.floor((now - answeredAt) / 1000));

  switch (phase) {
    case "preparing":
      return (
        <CallStage
          phase={phase}
          name={agent.name}
          title={`Getting ${agent.name} ready`}
          detail="A few seconds, then it dials."
        />
      );
    case "dialling":
      return <CallStage phase={phase} name={agent.name} detail="Keep your phone close. It rings in a moment." />;
    case "ringing":
      return (
        <CallStage
          phase={phase}
          name={agent.name}
          title="Your phone is ringing"
          detail="Pick up and talk to it like a caller would."
        />
      );
    case "talking":
      return <CallStage phase={phase} name={agent.name} title={`You're talking to ${agent.name}`} seconds={talked} />;
    case "ended":
      return (
        <CallStage
          phase={phase}
          name={agent.name}
          seconds={talked}
          detail="Reading the call now."
          actions={
            ended ? (
              <button
                type="button"
                className={PRIMARY_BUTTON}
                onClick={() => {
                  handedOn.current = true;
                  onEnded(ended);
                }}
              >
                See what it caught
                <ArrowRight aria-hidden className="h-4 w-4" />
              </button>
            ) : null
          }
        />
      );
    case "limit": {
      if (noTestLine) {
        return (
          <NoTestLine
            name={agent.name}
            detail={refused ?? placed?.blocked_reason}
            trainingHref={trainingHref}
            changeHref={changeHref}
          />
        );
      }
      const minutes = /minutes_used|trial_ended/.test(rule ?? "");
      const studio = rule === "trial_studio_minutes_used";
      return (
        <CallStage
          phase={phase}
          name={agent.name}
          icon={limitIcon(rule)}
          detail={
            refused ??
            placed?.blocked_reason ??
            (limitFailure ? failedWords : null) ??
            "Your trial's test calls are used up for now."
          }
          actions={
            <>
              {studio ? (
                <Link href={voiceHref} className={PRIMARY_BUTTON}>
                  Choose a Clear voice
                </Link>
              ) : null}
              {minutes ? (
                <Link href={creditHref} className={studio ? SECONDARY_BUTTON : PRIMARY_BUTTON}>
                  Add credit
                </Link>
              ) : null}
              <Link href={changeHref} className={SECONDARY_BUTTON}>
                <PencilLine aria-hidden className="h-4 w-4" />
                Change what it says
              </Link>
            </>
          }
        />
      );
    }
    case "error":
      return (
        <CallStage
          phase={phase}
          name={agent.name}
          detail={failedWords ?? "Check your connection, then try again."}
          actions={
            <>
              <button type="button" className={PRIMARY_BUTTON} onClick={onRetryFailure}>
                <RotateCcw aria-hidden className="h-4 w-4" />
                Try again
              </button>
            </>
          }
        />
      );
    default:
      return (
        <CallStage
          phase="missed"
          name={agent.name}
          detail={
            placed?.status === "blocked"
              ? (placed.blocked_reason ?? "This test call was not allowed.")
              : (lookup(NOT_CONNECTED, call?.status ?? "") ?? "The call didn't connect.")
          }
          actions={
            <>
              {placed?.status === "queued" ? (
                <button type="button" className={PRIMARY_BUTTON} onClick={() => onRetry(call?.id ?? null)}>
                  <PhoneCall aria-hidden className="h-4 w-4" />
                  Call me again
                </button>
              ) : null}
              <button type="button" className={SECONDARY_BUTTON} onClick={onStartOver}>
                Use another number
              </button>
            </>
          }
        />
      );
  }
}
