"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { MetricRow, StatusPill } from "@/components/admin/kit";
import { AgentName } from "@/components/console/agentMark";
import { EmptyState } from "@/components/console/emptyState";
import { Metric } from "@/components/console/metric";
import { PageTop } from "@/components/console/pageTop";
import { Panel } from "@/components/console/panel";
import { Section, TEXT_ACTION } from "@/components/console/section";
import {
  PRIMARY_BUTTON,
  ProblemNotice,
  Skeleton,
  StatusBadge,
  formatCount,
  formatDuration,
  formatINRExact,
  formatIST,
} from "@/components/ui";
import { useTenantHealth, viewAsSession, type TenantSummary } from "@/lib/api/admin";
import {
  ON_TRIAL_LABEL,
  causeCta,
  causeHref,
  causeLabel,
  signalCopy,
  signalCount,
  signalStatus,
  type HealthSignal,
  type HealthStatus,
} from "@/lib/api/clientHealth";
import { useLineIncidents } from "@/lib/api/healer";
import { useCalls } from "@/lib/api/hooks";
import { viewAsHref } from "@/lib/api/session";
import { useAdminTenantWallet } from "@/lib/api/adminAccount";

/** How many of the client's calls the summary lists. */
const RECENT_CALLS = 5;

/**
 * THE TOP OF A CLIENT'S PAGE (founder, 10 Oct 2026): is this account working, what is
 * wrong with it now, how long its credit lasts, its last few calls, and the three things an
 * operator most often does next.
 *
 * Every figure is the server's own:
 * - what is wrong is `GET /v1/admin/client-health/{id}` — the board's judgement for this
 *   one account, so the two screens cannot disagree — plus the open line incidents the
 *   auto-healer recorded (`/v1/healer/incidents`) and a low or empty wallet;
 * - credit is minutes first, rupees second, from the directory row and the admin read of
 *   the client's wallet (its runway in days);
 * - the calls are the client's own call list, read through the view-as session like every
 *   other client-scoped read on this page (D-22).
 *
 * The holds and the account state keep their own banners above this block: their wording
 * is the gate's and is not repeated here.
 *
 * The quick actions are LINKS to the screens that act, so each keeps its own confirmation
 * and step-up: pausing goes to Account state, adding credit to Credits, viewing as the
 * client to the logged view-as session.
 */
function useHealthSummary(tenant: TenantSummary) {
  const health = useTenantHealth(tenant.id);
  const session = viewAsSession(tenant.slug);
  // The admin read, not the client's wallet route: that one refuses view-as.
  const wallet = useAdminTenantWallet(tenant.id);
  const incidents = useLineIncidents(session);
  const calls = useCalls(session, { limit: RECENT_CALLS });

  const prepaid = tenant.plan_tier !== "managed";
  const lowCredit = prepaid && wallet.data?.is_low === true;
  const outboundStopped = prepaid && wallet.data?.outbound_stopped === true;
  // Each count only from a read that ARRIVED (§52): an unanswered or failed read is not
  // "no incidents" and not "no failed calls", so it can never produce "nothing is wrong".
  const openIncidents = incidents.data === undefined ? null : incidents.data.open;
  const failedCalls =
    calls.data === undefined ? null : calls.data.filter((call) => call.status === "failed").length;
  const signals = health.data === undefined ? [] : health.data.signals;
  // A prepaid wallet that was not read cannot vouch for "credit is fine".
  const walletKnown = !prepaid || wallet.data !== undefined;
  const walletFailed = prepaid && wallet.isError;
  const nothingWrong =
    health.data !== undefined &&
    signals.length === 0 &&
    walletKnown &&
    !lowCredit &&
    openIncidents === 0 &&
    failedCalls === 0;
  // How many rows the list below has; null until every read has answered or failed, because a
  // count that can still grow is not a count.
  const answered =
    health.data !== undefined &&
    (walletKnown || walletFailed) &&
    (incidents.data !== undefined || incidents.isError) &&
    (calls.data !== undefined || calls.isError);
  const problems = answered
    ? signals.length +
      [lowCredit, walletFailed, incidents.isError, calls.isError, (openIncidents ?? 0) > 0, (failedCalls ?? 0) > 0].filter(Boolean).length
    : null;
  const hasProblemRows =
    signals.length > 0 ||
    lowCredit ||
    walletFailed ||
    incidents.isError ||
    calls.isError ||
    (openIncidents ?? 0) > 0 ||
    (failedCalls ?? 0) > 0;

  return {
    health,
    wallet,
    incidents,
    calls,
    prepaid,
    lowCredit,
    outboundStopped,
    openIncidents,
    failedCalls,
    signals,
    walletFailed,
    nothingWrong,
    problems,
    hasProblemRows,
  };
}

/** The page's sentence and its one button. The count is the list's own ("What is wrong now"). */
export function OverviewTop({ tenant }: { tenant: TenantSummary }) {
  const { problems, nothingWrong, prepaid } = useHealthSummary(tenant);
  return (
    <PageTop
      summary={
        <>
          {problems ? (
            <>
              <b>{formatCount(problems)}</b> {problems === 1 ? "thing needs" : "things need"} a look.{" "}
            </>
          ) : nothingWrong ? (
            "Nothing is wrong right now. "
          ) : null}
          <b>{formatCount(tenant.calls_7d)}</b> {tenant.calls_7d === 1 ? "call" : "calls"} in the last 7 days,{" "}
          <b>{formatCount(tenant.live_agents)}</b> live {tenant.live_agents === 1 ? "agent" : "agents"}.
        </>
      }
      actions={
        prepaid ? (
          <Link href={`/admin/tenants/${tenant.id}/credits`} className={PRIMARY_BUTTON}>
            Record a payment
          </Link>
        ) : undefined
      }
    />
  );
}

export function WrongNow({ tenant }: { tenant: TenantSummary }) {
  const {
    health,
    calls,
    incidents,
    signals,
    lowCredit,
    outboundStopped,
    walletFailed,
    openIncidents,
    failedCalls,
    nothingWrong,
    hasProblemRows,
  } = useHealthSummary(tenant);
  return (
      <Section
        panel
        headingLevel={3}
        title="What is wrong now"
        info="The same judgement as the Client health board, for this account only, plus line problems the auto-healer recorded and the state of the wallet."
      >
        {/* A state, not a fault: shown beside the answer, never as a problem row. */}
        {health.data?.on_trial && (
          <p className="mb-3 flex flex-wrap items-center gap-2 text-meta text-ink-muted">
            <StatusPill tone="neutral">{ON_TRIAL_LABEL}</StatusPill>
            Campaigns and live calls open once they add credit.
          </p>
        )}
        {health.isLoading ? (
          <Skeleton rows={2} />
        ) : health.error || !health.data ? (
          /* Never "nothing is wrong" from a read that did not arrive. */
          <ProblemNotice
            error={health.error ?? new Error("This account's health could not be read.")}
            onRetry={() => void health.refetch()}
          />
        ) : nothingWrong ? (
          <p className="flex items-center gap-2 text-body text-ink">
            <span aria-hidden className="h-2 w-2 rounded-full bg-brand" />
            Nothing is wrong with this account right now.
          </p>
        ) : !hasProblemRows ? (
          // The board found nothing, and the wallet, line or call reads have not answered yet.
          <Skeleton rows={1} />
        ) : (
          <ul aria-label="What is wrong now" className="divide-y divide-line">
            {signals.map((signal) => (
              <SignalRow key={signal.rule} signal={signal} tenant={tenant} />
            ))}
            {lowCredit && (
              <ProblemRow
                tone={outboundStopped ? "stop" : "warn"}
                label={outboundStopped ? "Credit used up" : "Credit is low"}
                detail={
                  outboundStopped
                    ? "Outgoing calls are refused and incoming calls get an apology until credit is added."
                    : "Below the low-balance line. Calls stop when it reaches zero."
                }
                href={`/admin/tenants/${tenant.id}/credits`}
                cta="Record a payment"
              />
            )}
            {walletFailed && (
              <ProblemRow
                tone="warn"
                label="Credit could not be read"
                detail="So this summary cannot say whether the wallet is low."
                href={`/admin/tenants/${tenant.id}/credits`}
                cta="Open credits"
              />
            )}
            {calls.isError && (
              <ProblemRow
                tone="warn"
                label="Recent calls could not be read"
                detail="So this summary cannot say whether any failed."
                href={viewAsHref(tenant.slug, "/calls")}
                cta="Open calls as the client"
              />
            )}
            {incidents.isError && (
              <ProblemRow
                tone="warn"
                label="Line problems could not be read"
                detail="So this summary cannot say whether the auto-healer has recorded any."
                href="/admin/ops/healer"
                cta="Open the auto-healer"
              />
            )}
            {openIncidents !== null && openIncidents > 0 && (
              <ProblemRow
                tone="warn"
                label={openIncidents === 1 ? "1 line problem open" : `${formatCount(openIncidents)} line problems open`}
                detail="Recorded by the auto-healer in the last 30 days."
                href="/admin/ops/healer"
                cta="Open the auto-healer"
              />
            )}
            {failedCalls !== null && failedCalls > 0 && (
              <ProblemRow
                tone="warn"
                label={`${failedCalls} of the last ${calls.data?.length ?? RECENT_CALLS} calls failed`}
                detail="See the calls below; open one as the client for its detail."
                href={viewAsHref(tenant.slug, "/calls")}
                cta="Open calls as the client"
              />
            )}
          </ul>
        )}
      </Section>
  );
}

export function CreditAndActivity({ tenant }: { tenant: TenantSummary }) {
  const { wallet, prepaid } = useHealthSummary(tenant);
  return (
      <Panel>
        <h3 className="sr-only">Credit and activity</h3>
        <MetricRow>
          {/* Minutes first, as a figure; the other quality, the rupees and the runway under
              it. The full pair at figure size wrapped into three lines. */}
          <Metric
            label="Credit left"
            value={creditFigure(tenant)}
            hint={creditHint(tenant, prepaid && wallet.data?.runway.days != null ? wallet.data.runway.days : null)}
          />
          <Metric label="Calls (7d)" value={formatCount(tenant.calls_7d)} />
          <Metric
            label="Live agents"
            value={formatCount(tenant.live_agents)}
            hint={
              <Link href={`/admin/tenants/${tenant.id}/agents`} className={TEXT_ACTION}>
                Open agents
              </Link>
            }
          />
          {/* A date at figure size broke over two lines; the sentence under the others is longer. */}
          <Metric
            label="Last call"
            value={<span className="whitespace-nowrap text-heading leading-[inherit]">{formatIST(tenant.last_call_at)}</span>}
            flashValue={tenant.last_call_at}
          />
        </MetricRow>
      </Panel>
  );
}

export function LastCalls({ tenant }: { tenant: TenantSummary }) {
  const { calls } = useHealthSummary(tenant);
  return (
      <Section
        panel
        headingLevel={3}
        title="Last calls"
        action={
          <a href={viewAsHref(tenant.slug, "/calls")} className={TEXT_ACTION}>
            All calls
          </a>
        }
      >
        {calls.isLoading ? (
          <Skeleton rows={3} />
        ) : calls.error || !calls.data ? (
          <ProblemNotice
            error={calls.error ?? new Error("This client's calls could not be read.")}
            onRetry={() => void calls.refetch()}
          />
        ) : calls.data.length === 0 ? (
          <EmptyState message="No calls yet." />
        ) : (
          <ul aria-label="Last calls" className="@container divide-y divide-line">
            {calls.data.slice(0, RECENT_CALLS).map((call) => (
              // Hard rule 6 in spirit: the caller's number is not needed to judge whether
              // the account works, so it is not on this summary.
              <li
                key={call.id}
                className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 py-2.5 first:pt-0 last:pb-0 @lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_7.5rem_8rem]"
              >
                <AgentName id={call.agent_id} name={call.agent_name ?? "Agent"} className="text-body font-semibold text-ink" />
                <span className="row-start-2 text-meta tabular-nums text-ink-muted @lg:row-start-auto">
                  {call.direction === "inbound" ? "incoming" : "outgoing"} · {formatDuration(call.duration_s)}
                </span>
                <span className="justify-self-end @lg:justify-self-start">
                  <StatusBadge value={call.status} kind="call" />
                </span>
                <span className="justify-self-end whitespace-nowrap text-meta tabular-nums text-ink-muted">
                  {formatIST(call.started_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>
  );
}

export function QuickActions({ tenant }: { tenant: TenantSummary }) {
  const prepaid = tenant.plan_tier !== "managed";
  return (
      <Section
        panel
        headingLevel={3}
        title="Quick actions"
        description="Each opens the screen that does it, with its own confirmation."
      >
        <div className="flex flex-wrap gap-x-6 gap-y-1">
          <a href={viewAsHref(tenant.slug)} className={TEXT_ACTION}>
            View as client
            <ArrowRight aria-hidden className="h-3.5 w-3.5" />
          </a>
          {prepaid && (
            <Link href={`/admin/tenants/${tenant.id}/credits`} className={TEXT_ACTION}>
              Record a payment
              <ArrowRight aria-hidden className="h-3.5 w-3.5" />
            </Link>
          )}
          <Link href={`/admin/tenants/${tenant.id}/lifecycle`} className={TEXT_ACTION}>
            {tenant.status === "suspended" ? "Reactivate the account" : "Pause the account"}
            <ArrowRight aria-hidden className="h-3.5 w-3.5" />
          </Link>
        </div>
      </Section>
  );
}

/** The figure: the first voice quality's whole minutes, or the word for why there are none. */
function creditFigure(tenant: TenantSummary): string {
  if (tenant.plan_tier === "managed") return "Invoiced";
  const first = tenant.minutes_left?.[0];
  if (first) return `${formatCount(first.minutes)} min`;
  return tenant.credit_inr == null ? "—" : "On trial";
}

/** Under the figure: which quality it was, the other one, the balance and the runway. */
function creditHint(tenant: TenantSummary, runwayDays: number | null): string | undefined {
  if (tenant.plan_tier === "managed") return undefined;
  const [first, ...rest] = tenant.minutes_left ?? [];
  const parts = [
    first ? `${first.label}${rest.map((tier) => ` · ${tier.label} ${formatCount(tier.minutes)} min`).join("")}` : null,
    tenant.credit_inr == null ? null : formatINRExact(tenant.credit_inr),
    runwayDays == null ? null : `about ${formatCount(runwayDays)} days at the recent rate`,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : undefined;
}

/**
 * The health board links a signal or a cause to "the account" when it has no narrower screen.
 * This panel IS that account's overview, so such a link would reload the page the operator
 * is reading; it is left out and the line stays.
 */
function elsewhere(href: string, tenant: TenantSummary): string | null {
  return href.replace(/\/$/, "") ===`/admin/tenants/${tenant.id}` ? null : href;
}

function SignalRow({ signal, tenant }: { signal: HealthSignal; tenant: TenantSummary }) {
  const copy = signalCopy(signal.rule);
  const count = signalCount(signal);
  const detail = [count, copy?.meaning].filter(Boolean).join(". ");
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <ProblemLine
        status={signalStatus(signal)}
        // A signal this build cannot name still shows, as itself.
        label={copy?.label ?? signal.rule}
        detail={detail || "This console does not know this signal. The account is flagged by it all the same."}
        href={copy ? elsewhere(copy.screen(tenant.id, tenant.slug), tenant) : null}
        cta={copy?.cta ?? "Open the account"}
      />
      {signal.causes.length > 0 && (
        <ul className="mt-1.5 space-y-1">
          {signal.causes.map((cause) => {
            const href = elsewhere(causeHref(cause, tenant.id), tenant);
            return (
              <li key={cause} className="flex flex-wrap items-baseline gap-x-3 text-meta text-ink-muted">
                <span>{causeLabel(cause)}</span>
                {href && (
                  <Link href={href} className={TEXT_ACTION}>
                    {causeCta(cause)}
                  </Link>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}

function ProblemRow(props: Parameters<typeof ProblemLine>[0]) {
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <ProblemLine {...props} />
    </li>
  );
}

function ProblemLine({
  tone,
  status,
  label,
  detail,
  href,
  cta,
}: {
  /** For a row that is not a health signal: `stop` is broken now, `warn` needs attention. */
  tone?: "stop" | "warn";
  /** For a health signal, whose status (including "Waiting on client") is `signalStatus`. */
  status?: HealthStatus;
  label: string;
  detail: string;
  /** Null when the only place to send the operator is the page they are on. */
  href: string | null;
  cta: string;
}) {
  const external = href?.startsWith("http") ?? false;
  const pill = status ?? (tone === "stop" ? { label: "Broken now", tone: "stop" as const } : { label: "Needs attention", tone: "warn" as const });
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-1.5">
      <div className="min-w-0 flex-1 basis-72">
        <p className="flex flex-wrap items-center gap-2 text-body font-semibold text-ink">
          <StatusPill tone={pill.tone}>{pill.label}</StatusPill>
          {label}
        </p>
        <p className="mt-1 text-meta text-ink-muted">{detail}</p>
      </div>
      {href === null ? null : external ? (
        <a href={href} className={TEXT_ACTION}>
          {cta}
          <ArrowRight aria-hidden className="h-3.5 w-3.5" />
        </a>
      ) : (
        <Link href={href} className={TEXT_ACTION}>
          {cta}
          <ArrowRight aria-hidden className="h-3.5 w-3.5" />
        </Link>
      )}
    </div>
  );
}
