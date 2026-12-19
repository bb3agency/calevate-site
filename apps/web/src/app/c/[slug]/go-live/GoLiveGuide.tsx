"use client";

import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ArrowRight, Check } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { AgentMark } from "@/components/console/agentMark";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { StatusPill } from "@/components/console/statusPill";
import { PRIMARY_BUTTON, ProblemNotice, RestrictionNote, SECONDARY_BUTTON_SM, Skeleton } from "@/components/ui";
import { isDeleted } from "@/lib/agentState";
import { useAgentLifecycle, useAgents, type Agent } from "@/lib/api/agents";
import { LifecycleError } from "../agents/AgentLifecycle";
import {
  useDismissGoLive,
  useFinishGoLive,
  goLiveKey,
  useGoLive,
  type GoLive,
  type GoLiveStep,
} from "@/lib/api/goLive";
import { useWriteAccess } from "@/lib/api/hooks";
import { useInboundLines } from "@/lib/api/inboundLines";
import { useClientRealm } from "@/lib/api/session";

import { StepRail, StepScreen } from "../agents/first/shell";
import { PutLineLive } from "../inbound/PutLineLive";
import { GO_LIVE } from "../_ui/copy";
import { Why } from "@/components/why";

/** The route this screen lives on, for links into it. */
export const GO_LIVE_ROUTE = "/c/{slug}/go-live";

/** The owner's steps. */
export const GO_LIVE_STEPS = [
  { id: "verify", label: "Verify your business" },
  { id: "number", label: "Get your number" },
  { id: "switch_on", label: "Put it live" },
] as const;

type Stage = (typeof GO_LIVE_STEPS)[number]["id"];

/** Where a guide that is not finished picks up: the server's first step not done. */
export function stageOf(current: GoLiveStep): Stage {
  return current === "done" ? "switch_on" : current;
}

/**
 * "GO LIVE" (D-859, founder 23 Oct 2026): the owner's guide after the first payment, on
 * "Meet your agent"'s shell (D-855): its rail, one step at a time, the action pinned in the
 * thumb's reach on a phone.
 *
 * 1. Verify your business: the business check, the agreements and the no-cold-calls pledge,
 *    each with its own button, so the list matches every gate an agent's switch asks.
 * 2. Get your number: the true reason a number cannot be bought yet, one state per gate.
 * 3. Put it live: each line on a number not yet live, then (for an account with no lines) each
 *    agent's own switch, refused in the server's words.
 *
 * Where the owner is comes from the server (`GET /v1/go-live`), so a reload or another device
 * lands on the same step. Nothing names a provider (D-679).
 */
export function GoLiveGuide({ slug }: { slug: string }) {
  const { session, href } = useClientRealm();
  const router = useRouter();
  const guide = useGoLive(session);
  const write = useWriteAccess(session, "org:manage", "go live");
  const dismiss = useDismissGoLive(session);
  // The skip leaves this page whatever the answer, so a failure is told in the toast stack
  // (it outlives the navigation); an inline notice here would never be seen.
  const dismissFeedback = useActionFeedback(dismiss, { errorTitle: "Could not put the guide away" });
  const [stage, setStage] = useState<Stage | null>(null);
  // The server's step as last read. When the poll moves it (the check passed, the number
  // was approved), an owner still on the step it moved from is taken on, as the waiting
  // steps promise; one who went Back to another step is left where they are.
  const [serverStage, setServerStage] = useState<Stage | null>(null);
  if (guide.data !== undefined) {
    const now = stageOf(guide.data.current);
    if (now !== serverStage) {
      if (stage === null || stage === serverStage) setStage(now);
      setServerStage(now);
    }
  }

  const skip = () => dismiss.mutate(undefined, { onSettled: () => router.push(href(`/c/${slug}`)) });
  const step = stage === null ? 0 : GO_LIVE_STEPS.findIndex((entry) => entry.id === stage);
  const go = (to: Stage) => setStage(to);
  const to = (path: string) => href(`/c/${slug}${path}`);

  let body: React.ReactNode;
  if (guide.isError) body = <Panel><ProblemNotice error={guide.error} onRetry={() => void guide.refetch()} /></Panel>;
  else if (guide.data === undefined || stage === null || write.unknown) body = <Panel><Skeleton rows={5} label="Checking where you are…" /></Panel>;
  else if (!write.allowed) body = <Panel><RestrictionNote reason={write.reason} /></Panel>;
  else {
    const data = guide.data;
    switch (stage) {
      case "verify":
        body = <VerifyStep guide={data} to={to} onNext={() => go("number")} />;
        break;
      case "number":
        body = <NumberStep guide={data} to={to} onBack={() => go("verify")} onNext={() => go("switch_on")} />;
        break;
      default:
        body = (
          <SwitchOnStep
            guide={data}
            agentHref={(id) => to(`/agents/${id}`)}
            lineHref={(id) => (id === null ? to("/inbound") : `${to(`/inbound/${id}`)}#line-numbers`)}
            newAgentHref={to("/agents/new")}
            onBack={() => go("number")}
            onFinished={() => router.push(to(""))}
          />
        );
    }
  }

  return (
    <>
      <PageTop
        summary={
          stage === null ? (
            GO_LIVE.subtitle
          ) : (
            <>
              {GO_LIVE.subtitle}. You are on step <b>{step + 1}</b>.
            </>
          )
        }
        actions={
          <ActionButton
            variant="secondary"
            onClick={skip}
            status={dismissFeedback.status}
            pendingLabel={GO_LIVE.skipping}
          >
            {GO_LIVE.skip}
          </ActionButton>
        }
      />
      <PageStack>
        <PageColumns
          sideFirst
          side={
            <aside className="min-w-0" aria-label="Your progress">
              <Panel>
                <StepRail steps={GO_LIVE_STEPS} current={step} onGo={(at) => at < step && go(GO_LIVE_STEPS[at].id)} />
              </Panel>
            </aside>
          }
        >
          <section className="min-w-0" aria-label="This step">
            {body}
          </section>
        </PageColumns>
      </PageStack>
    </>
  );
}

/**
 * Each step's words: a title, ONE short line (`hint`), and the longer reason behind a "Why?"
 * tap (`why`) for an owner who wants it ("buttons, not paragraphs").
 */
type StepCopy = { title: string; hint: string; why?: string };

/** The step's short line, with its reason behind a tap when it has one. */
function hintOf(copy: StepCopy) {
  return (
    <>
      {copy.hint}
      {copy.why ? <Why>{copy.why}</Why> : null}
    </>
  );
}

export const VERIFY_COPY: Record<GoLive["verify"], StepCopy & { action: string | null }> = {
  todo: {
    title: "Verify your business",
    hint: "A short check of who you are.",
    why: "Your own number is bought in your business's name, so this comes first.",
    action: "Verify my business",
  },
  in_review: {
    title: "We're checking your details",
    hint: "Nothing to do. This page moves on by itself.",
    action: null,
  },
  needs_attention: {
    title: "Your details need another look",
    hint: "Open it to see why, then send again.",
    why: "The check could not be finished with what was sent.",
    action: "Open my business check",
  },
  done: {
    title: "Your business is verified",
    hint: "Next, your own number.",
    action: null,
  },
};

/** The three things the first step holds, as the rows the owner ticks off. */
export const VERIFY_ITEMS = {
  business: { label: "Business check", done: "Verified", review: "Being checked", todo: "To do" },
  agreements: { label: "Agreements", done: "Accepted", todo: "To do", action: "Read and accept" },
  pledge: {
    label: "No-cold-calls pledge",
    done: "Accepted",
    todo: "Needed before your agent calls out",
    action: "Accept the pledge",
  },
} as const;

function VerifyStep({ guide, to, onNext }: { guide: GoLive; to: (path: string) => string; onNext: () => void }) {
  const router = useRouter();
  const kycDone = guide.verify === "done";
  const agreementsDone = guide.agreements === "done";
  const done = kycDone && agreementsDone;
  // The business check's own words while it is the open item; once it is through, the
  // step speaks for the agreements that still hold it.
  const copy: StepCopy & { action: string | null } = kycDone
    ? agreementsDone
      ? VERIFY_COPY.done
      : { title: GO_LIVE.agreementsTitle, hint: GO_LIVE.agreementsHint, action: VERIFY_ITEMS.agreements.action }
    : VERIFY_COPY[guide.verify];
  const primaryHref = kycDone ? to("/agreements") : to("/verify-business");
  return (
    <StepScreen
      title={copy.title}
      hint={hintOf(copy)}
      primary={
        done ? (
          <>
            Get your number
            <ArrowRight aria-hidden className="h-4 w-4" />
          </>
        ) : (
          copy.action ?? undefined
        )
      }
      onSubmit={() => (done ? onNext() : router.push(primaryHref))}
    >
      <ul className="divide-y divide-line">
        <ItemRow
          label={VERIFY_ITEMS.business.label}
          done={kycDone}
          state={
            kycDone ? VERIFY_ITEMS.business.done : guide.verify === "in_review" ? VERIFY_ITEMS.business.review : VERIFY_ITEMS.business.todo
          }
          waiting={guide.verify === "in_review"}
          action={guide.verify === "in_review" ? { href: to("/verify-business"), label: GO_LIVE.seeSent } : null}
        />
        <ItemRow
          label={VERIFY_ITEMS.agreements.label}
          done={agreementsDone}
          state={agreementsDone ? VERIFY_ITEMS.agreements.done : VERIFY_ITEMS.agreements.todo}
          action={agreementsDone ? null : { href: to("/agreements"), label: VERIFY_ITEMS.agreements.action }}
        />
        <ItemRow
          label={VERIFY_ITEMS.pledge.label}
          done={guide.pledge === "done"}
          state={guide.pledge === "done" ? VERIFY_ITEMS.pledge.done : VERIFY_ITEMS.pledge.todo}
          action={guide.pledge === "done" ? null : { href: to("/verify-business#step-pledge"), label: VERIFY_ITEMS.pledge.action }}
        />
      </ul>
    </StepScreen>
  );
}

/** One thing the step needs: its name, where it stands, and the button that does it. */
function ItemRow({
  label,
  done,
  state,
  waiting = false,
  action,
}: {
  label: string;
  done: boolean;
  state: string;
  /** Somebody else's turn: we are checking it. */
  waiting?: boolean;
  action: { href: string; label: string } | null;
}) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 py-3.5 first:pt-0 last:pb-0">
      <div className="flex min-w-0 items-start gap-2.5">
        <span
          aria-hidden
          className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border ${done ? "border-brand-strong bg-brand-strong text-white" : "border-line"}`}
        >
          {done ? <Check className="h-3 w-3" strokeWidth={3} /> : null}
        </span>
        <div className="min-w-0">
          <p className="text-body font-semibold text-ink">{label}</p>
          <StatusPill tone={done ? "ok" : waiting ? "warn" : "neutral"} className="mt-1">
            {state}
          </StatusPill>
        </div>
      </div>
      {action ? (
        <Link href={action.href} className={SECONDARY_BUTTON_SM}>
          {action.label}
        </Link>
      ) : null}
    </li>
  );
}

type NumberCopy = StepCopy & {
  action: string | null;
  /** Where the action goes, as a path inside the account; null with no action. */
  path: string | null;
};

export const NUMBER_COPY: Record<GoLive["number"], NumberCopy> = {
  locked: {
    title: "Get your number",
    hint: "Opens once your business is verified.",
    action: null,
    path: null,
  },
  add_credit: {
    title: "Get your number",
    hint: "Opens once you add credit.",
    why: "Numbers are for paying accounts. Your free trial uses our shared test line.",
    action: "Add credit",
    path: "/billing?tab=credits",
  },
  ask: {
    title: "Get your number",
    hint: "Ask for one. We get it in your business's name.",
    action: "Ask for a number",
    path: "/phone-number",
  },
  send_certificate: {
    title: "We need one more certificate",
    hint: "Send it, and we go on getting your number.",
    action: "Send the certificate",
    path: "/phone-number",
  },
  being_got: {
    title: "We're getting your number",
    hint: "Nothing to do. This page moves on by itself.",
    action: null,
    path: null,
  },
  choose: {
    title: "Choose your number",
    hint: "Your business is approved. Pick the one you want.",
    action: "Choose a number",
    path: "/phone-number",
  },
  done: {
    title: "You have your number",
    hint: "Last step: put it live.",
    action: null,
    path: null,
  },
};

function NumberStep({
  guide,
  to,
  onBack,
  onNext,
}: {
  guide: GoLive;
  to: (path: string) => string;
  onBack: () => void;
  onNext: () => void;
}) {
  const router = useRouter();
  const copy = NUMBER_COPY[guide.number];
  const done = guide.number === "done";
  return (
    <StepScreen
      title={copy.title}
      hint={hintOf(copy)}
      onBack={onBack}
      primary={
        done ? (
          <>
            Put it live
            <ArrowRight aria-hidden className="h-4 w-4" />
          </>
        ) : (
          copy.action ?? undefined
        )
      }
      onSubmit={() => (done ? onNext() : copy.path !== null ? router.push(to(copy.path)) : undefined)}
    >
      {guide.number === "locked" ? (
        <button type="button" className={PRIMARY_BUTTON} onClick={onBack}>
          {GO_LIVE.backToVerify}
        </button>
      ) : null}
    </StepScreen>
  );
}

function SwitchOnStep({
  guide,
  agentHref,
  lineHref,
  newAgentHref,
  onBack,
  onFinished,
}: {
  guide: GoLive;
  agentHref: (id: string) => string;
  /** One line's numbers, or every line (`null`) when there is a choice to make. */
  lineHref: (id: string | null) => string;
  /** Where an account with no agent makes one. */
  newAgentHref: string;
  onBack: () => void;
  onFinished: () => void;
}) {
  const { session } = useClientRealm();
  const agents = useAgents(session);
  const finish = useFinishGoLive(session);
  const finishFeedback = useActionFeedback(finish, { errorDisplay: "inline" });
  // The server's word decides "you're live"; the roster read below refreshes it after a switch.
  const live = guide.switch_on === "done";
  const listed = agents.isSuccess ? agents.data.filter((agent) => !isDeleted(agent)) : [];
  const lines = useInboundLines(session);
  // Once the account has lines a number answers with its line, and only while the line's
  // agent is switched on too, so the switches offered are those of the agents behind the
  // lines on a number. An account with no lines answers by agent, so every agent's switch.
  const onNumbers = new Set(
    lines.isSuccess ? lines.data.filter((line) => line.numbers.length > 0).map((line) => line.agent_id) : [],
  );
  // An account with lines is answered only through them, so a number on none of them (bought to
  // call out from, or taken off its line) leaves nothing to switch on until it joins one.
  const numberOffLine = !live && lines.isSuccess && lines.data.length > 0 && onNumbers.size === 0;
  const switches = !lines.isSuccess
    ? []
    : lines.data.length === 0
      ? listed
      : listed.filter((agent) => onNumbers.has(agent.id));
  return (
    <StepScreen
      title={live ? GO_LIVE.liveTitle : GO_LIVE.switchTitle}
      hint={live ? GO_LIVE.liveHint : GO_LIVE.switchHint}
      onBack={onBack}
      primary={live ? GO_LIVE.dashboard : undefined}
      status={finishFeedback.status}
      successLabel="Done"
      onSubmit={() => finish.mutate(undefined, { onSuccess: onFinished })}
    >
      <WaitingLines lines={lines} />
      {numberOffLine ? (
        <EmptyState
          message={GO_LIVE.numberOffLine}
          action={
            <Link href={lineHref(lines.data.length === 1 ? lines.data[0].id : null)} className={PRIMARY_BUTTON}>
              {GO_LIVE.putNumberOnLine}
            </Link>
          }
        />
      ) : null}
      {agents.isError ? <ProblemNotice error={agents.error} onRetry={() => void agents.refetch()} /> : null}
      {agents.isPending ? <Skeleton rows={2} label="Getting your agents…" /> : null}
      {switches.length > 0 ? (
        <ul className="divide-y divide-line">
          {switches.map((agent) => (
            <SwitchRow key={agent.id} agent={agent} agentHref={agentHref(agent.id)} />
          ))}
        </ul>
      ) : agents.isSuccess && listed.length === 0 ? (
        // Every agent deleted, or none made yet: the step has nothing to switch on, so it
        // says so and points at the one thing that gives it something.
        <EmptyState
          message={GO_LIVE.noAgent}
          action={
            <Link href={newAgentHref} className={PRIMARY_BUTTON}>
              {GO_LIVE.makeAgent}
            </Link>
          }
        />
      ) : null}
      {finish.error ? <ProblemNotice error={finish.error} /> : null}
    </StepScreen>
  );
}

/**
 * Since Inbound lines (D-997) a number answers with its line: a draft line on a number (the
 * first run's, or the first line a bought number went to) takes no calls until it is put
 * live, so it comes first and says so. A read that failed or has not arrived says that
 * rather than reading as "no line is waiting".
 */
function WaitingLines({ lines }: { lines: ReturnType<typeof useInboundLines> }) {
  if (lines.error) return <ProblemNotice error={lines.error} onRetry={() => void lines.refetch()} />;
  if (!lines.data) return <Skeleton rows={1} label="Getting your lines…" />;
  const waiting = lines.data.filter((line) => !line.live && line.numbers.length > 0);
  if (waiting.length === 0) return null;
  return (
    <section aria-labelledby="go-live-lines" className="space-y-2">
      <h3 id="go-live-lines" className="text-heading text-ink">
        {GO_LIVE.linesTitle}
      </h3>
      <ul className="divide-y divide-line">
        {waiting.map((line) => (
          <li key={line.id} className="py-3.5 first:pt-0 last:pb-0">
            <PutLineLive line={line} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** One agent and its own switch: the server's refusal is shown as it is worded. */
function SwitchRow({ agent, agentHref }: { agent: Agent; agentHref: string }) {
  const { session } = useClientRealm();
  const lifecycle = useAgentLifecycle(session, agent.id);
  const lifecycleFeedback = useActionFeedback(lifecycle, { errorDisplay: "inline" });
  const client = useQueryClient();
  const isLive = agent.status === "live";
  return (
    <li className="space-y-2 py-3.5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <AgentMark id={agent.id} name={agent.name} size="lg" />
          <div className="min-w-0">
            <Link href={agentHref} className="block break-words text-body font-semibold text-ink hover:underline">
              {agent.name}
            </Link>
            {isLive ? (
              <StatusPill tone="ok" className="mt-0.5">
                {GO_LIVE.taking}
              </StatusPill>
            ) : (
              <p className="text-meta text-ink-muted">{GO_LIVE.off}</p>
            )}
          </div>
        </div>
        {isLive ? null : (
          <ActionButton
            variant="primary"
            status={lifecycleFeedback.status}
            pendingLabel="Switching on…"
            successLabel="Switched on"
            onClick={() =>
              lifecycle.mutate("activate", {
                onSuccess: () => void client.invalidateQueries({ queryKey: goLiveKey(session.orgSlug) }),
              })
            }
          >
            Switch on
          </ActionButton>
        )}
      </div>
      <LifecycleError error={lifecycle.error} />
    </li>
  );
}
