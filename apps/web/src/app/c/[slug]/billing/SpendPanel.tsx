"use client";

import Link from "next/link";

import { AgentMark, AgentName } from "@/components/console/agentMark";
import { CARD } from "@/components/console/dataTable";
import { Metric } from "@/components/console/metric";
import { Section } from "@/components/console/section";
import {
  NOTICE_BAR,
  NOTICE_BASE,
  ProblemNotice,
  ScrollRegion,
  Skeleton,
  formatCount,
  formatDecimal,
  formatINR,
  formatIST,
} from "@/components/ui";
import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { useClientRealm } from "@/lib/api/session";
import {
  CHARGE_BASIS_COPY,
  RESIDUAL_REASON_COPY,
  useSpend,
  type AgentCharge,
  type CallCharge,
  type Spend,
} from "@/lib/api/spend";
import { formatBillingMonth } from "@/lib/billingMonth";
import { lookup } from "@/lib/lookup";
import type { Session } from "@/lib/api/client";

import { Why } from "@/components/why";

/**
 * WHERE THE MONEY WENT — one month's calling charge, per agent and per call.
 *
 * Lifted WHOLE from `/c/[slug]/spend/page.tsx`, which no longer exists as a screen: the
 * four billing screens are one hub with tabs now (D-525), and this is the second half of
 * its Usage tab. Nothing about the argument changed, so nothing about the code did —
 * every claim the old file's header made is still true of this one and is kept below.
 *
 * ## WHAT THIS CANNOT SHOW, AND WHY IT IS NOT A SETTING
 *
 * WHYB Voice's supplier cost and our margin. `GET /v1/billing/spend` declares no cost-shaped
 * field at ALL — `spend_routes.py` makes that a property of the response type
 * (`extra="forbid"`, no shared base with the admin model) rather than of a branch somebody
 * could invert, and a server-side test reads the model's own field list to keep it that
 * way. So there is nothing here to hide and nothing to leak.
 *
 * ## MONEY IS A STRING AND STAYS ONE
 *
 * Hard rule 7's frontend shadow: every rupee and every minute arrives as an exact decimal
 * STRING and reaches the DOM as the same string. `formatINR` formats the DIGITS — it never
 * parses them — because `Number("10159.00")` is how ₹10,159.00 becomes ₹10,158.999999999998
 * on the screen a client checks against their own books.
 *
 * ## WHICH KIND OF NUMBER THE PER-CALL FIGURE IS
 *
 * `charge_basis` decides it, and the screen says which rather than picking one label for
 * both. On a prepaid account each row is the exact amount that call took off the balance;
 * on a managed plan each row is that call's SHARE of a month priced as a whole.
 *
 * ## THE RETAINER IS NOT DIVIDED ACROSS CALLS
 *
 * It buys the account rather than any particular minute, so it is published on its own and
 * is deliberately absent from every row below.
 */
export function SpendPanel({
  session,
  slug,
  month,
}: {
  session: Session;
  slug: string;
  month: string;
}) {
  const spend = useSpend(session, month);

  if (spend.error) {
    return <ProblemNotice error={spend.error} onRetry={() => void spend.refetch()} />;
  }
  /* §52: loading is a skeleton and failure is a refusal, and neither is ₹0.00. "You
     spent nothing this month" is a claim about a month's business, and a 503 is not
     evidence for it. */
  if (!spend.data) return <Skeleton rows={8} label="Loading this month's breakdown" />;
  return <SpendBreakdown data={spend.data} slug={slug} />;
}

/**
 * The breakdown, given a month that ARRIVED.
 *
 * Takes `Spend` rather than the query envelope for `agents/[agentId]/page.tsx`'s reason:
 * every sentence below is a claim about this client's money, and a component that cannot
 * see `undefined` cannot make one out of it.
 */
function SpendBreakdown({ data, slug }: { data: Spend; slug: string }) {
  /* The costliest agent's charge, which sizes every row's bar. `Number()` here draws a bar
     and is never printed: each figure a person reads is the server's string. */
  const topCharge = Math.max(0, ...data.by_agent.map((agent) => Number(agent.charged_inr) || 0));
  const basis = lookup(CHARGE_BASIS_COPY, data.charge_basis) ?? {
    label: "What each call added to this month",
    hint: "",
  };

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] gap-x-6 gap-y-5 border-b border-line pb-5">
        {/* The month's CALLING charge, which is what the rows below itemise. The retainer
            is published separately and on purpose — see the file header. */}
        <Metric
          label={`Calling charge · ${formatBillingMonth(data.month)}`}
          value={formatINR(data.period_charge_inr)}
          hint="Before the monthly fee"
        />
        <Metric
          label="Monthly fee"
          value={data.retainer_inr === null ? "None" : formatINR(data.retainer_inr)}
          hint={data.retainer_inr === null ? "You pay for what you use" : "Not split across calls"}
        />
        {/* THE MONTH IS IN THE LABEL, and that is not decoration. This panel sits under
            the month's own totals on the Usage tab (D-525), which report the OPEN month
            and cannot look back; this one has a picker. Two tiles both reading "Minutes
            used" with two different figures is the kind of screen a client screenshots
            and asks us to explain, so each says which month it means. */}
        <Metric
          label={`Minutes used · ${formatBillingMonth(data.month)}`}
          value={formatDecimal(data.minutes_used)}
          hint="Exact figure on your statement"
        />
        <Metric
          label={`Calls · ${formatBillingMonth(data.month)}`}
          value={formatCount(data.calls)}
        />
      </div>

      {/* WHICH KIND OF NUMBER every figure below is — said once, above the tables, rather
          than repeated as a column header nobody reads. */}
      <div className="text-body text-ink-muted">
        <p className="font-semibold text-ink">{basis.label}</p>
        <Why label="How this works">
          <p>{basis.hint || "Ask us how this month is priced."}</p>
        </Why>
      </div>

      <Residual data={data} />

      <Section headingLevel={3} title="By agent">
        {data.by_agent.length === 0 ? (
          <div>
            <EmptyState illustration={<EmptySketch kind="deliveries" />}
              message="No calls this month"
              hint="Each agent's share will show here."
            />
          </div>
        ) : (
          <ScrollRegion label="Charge by agent">
            <table className={`w-full text-body sm:min-w-[560px] ${CARD.table}`}>
              <thead className={CARD.head}>
                <tr className="border-b border-line text-left text-meta text-ink-muted">
                  <th className="px-3 py-2 font-semibold first:pl-0 last:pr-0">Agent</th>
                  <th className="px-3 py-2 text-right font-semibold first:pl-0 last:pr-0">Calls</th>
                  <th className="px-3 py-2 text-right font-semibold first:pl-0 last:pr-0">Minutes</th>
                  <th className="px-3 py-2 text-right font-semibold first:pl-0 last:pr-0">Charge</th>
                </tr>
              </thead>
              <tbody className={`divide-y divide-line ${CARD.body}`}>
                {data.by_agent.map((agent) => (
                  <AgentRow
                    key={agent.agent_id ?? "unattributed"}
                    agent={agent}
                    slug={slug}
                    top={topCharge}
                  />
                ))}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </Section>

      <Section
        headingLevel={3}
        title="Your costliest calls"
        action={
          data.top_calls_truncated ? (
            <span className="text-meta text-ink-muted">
              The {formatCount(data.top_calls.length)} most expensive, of{" "}
              {formatCount(data.calls)} this month.
            </span>
          ) : undefined
        }
      >
        {data.top_calls.length === 0 ? (
          <div>
            <EmptyState illustration={<EmptySketch kind="deliveries" />}
              message="No calls this month"
              hint="Costliest calls will show here first."
            />
          </div>
        ) : (
          <ScrollRegion label="Your costliest calls">
            <table className={`w-full text-body sm:min-w-[640px] ${CARD.table}`}>
              <thead className={CARD.head}>
                <tr className="border-b border-line text-left text-meta text-ink-muted">
                  <th className="px-3 py-2 font-semibold first:pl-0 last:pr-0">When</th>
                  <th className="px-3 py-2 font-semibold first:pl-0 last:pr-0">Agent</th>
                  <th className="px-3 py-2 font-semibold first:pl-0 last:pr-0">Direction</th>
                  <th className="px-3 py-2 text-right font-semibold first:pl-0 last:pr-0">Minutes</th>
                  <th className="px-3 py-2 text-right font-semibold first:pl-0 last:pr-0">Charge</th>
                </tr>
              </thead>
              <tbody className={`divide-y divide-line ${CARD.body}`}>
                {data.top_calls.map((call) => (
                  <CallRow key={call.call_id} call={call} slug={slug} />
                ))}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </Section>
    </div>
  );
}

/**
 * Why the rows do not add up to the charge at the top.
 *
 * Rendered ONLY when the server says there is something to explain: `residual_reason` is
 * `null` whenever the residual is ₹0.00, so this panel cannot appear over a month whose
 * parts already sum. An unrecognised reason prints its own code rather than vanishing —
 * a client can quote it to their account manager, which is worth more than a blank.
 */
function Residual({ data }: { data: Spend }) {
  if (data.residual_reason === null) return null;
  const sentence =
    lookup(RESIDUAL_REASON_COPY, data.residual_reason) ??
    `We can explain this month's breakdown (${data.residual_reason}).`;
  return (
    <div className={`${NOTICE_BASE} ${NOTICE_BAR.neutral}`}>
      <p className="font-semibold">
        The calls below add up to {formatINR(data.itemised_charge_inr)} of{" "}
        {formatINR(data.period_charge_inr)}
      </p>
      <p className="mt-1 text-ink-muted">
        Difference: {formatINR(data.itemisation_residual_inr)}
      </p>
      <Why>
        <p>{sentence}</p>
      </Why>
    </div>
  );
}

/**
 * One agent's share. Links to the agent when there is one to link to.
 *
 * `agent_id` is null for a call whose agent row is unreadable — a LEFT JOIN gap the
 * response types honestly rather than papering over — and that row is named as what it is
 * rather than dropped, because dropping it would make the column stop adding up with
 * nothing on screen to say why.
 */
/** One target per row (the DataTable rule): the row's link is stretched over the whole row. */
const ROW_LINK =
  "font-medium text-ink underline underline-offset-2 hover:text-brand-strong after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:rounded-md focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-brand";

function AgentRow({ agent, slug, top }: { agent: AgentCharge; slug: string; top: number }) {
  const { href } = useClientRealm();
  return (
    <tr className={`relative ${CARD.row} max-sm:px-0!`}>
      <td className={`px-3 py-3 first:pl-0 last:pr-0 ${CARD.title}`}>
        {agent.agent_id ? (
          <span className="inline-flex min-w-0 items-center gap-2">
            <AgentMark id={agent.agent_id} name={agent.agent_name} />
            <Link href={href(`/c/${slug}/agents/${agent.agent_id}`)} className={ROW_LINK}>
              {agent.agent_name ?? "Unnamed agent"}
            </Link>
          </span>
        ) : (
          <span className="text-ink-muted">Not attributed to an agent</span>
        )}
      </td>
      <td data-label="Calls" className={`px-3 py-3 first:pl-0 last:pr-0 text-right tabular-nums ${CARD.field}`}>{formatCount(agent.calls)}</td>
      <td data-label="Minutes" className={`px-3 py-3 first:pl-0 last:pr-0 text-right tabular-nums text-ink-muted ${CARD.field}`}>
        {formatDecimal(agent.minutes)}
      </td>
      <td data-label="Charge" className={`px-3 py-3 first:pl-0 last:pr-0 text-right font-semibold tabular-nums ${CARD.field}`}>
        {formatINR(agent.charged_inr)}
        <ShareBar value={Number(agent.charged_inr) || 0} top={top} />
      </td>
    </tr>
  );
}

/**
 * Each agent's charge as a bar against the costliest one, so the agent that spent the month is
 * found by eye before the figures are read. Decorative: the figure beside it is the fact, so
 * the bar is hidden from assistive tech rather than announced as a second number.
 */
function ShareBar({ value, top }: { value: number; top: number }) {
  if (!(top > 0) || !(value > 0)) return null;
  return (
    <span aria-hidden className="mt-1.5 ml-auto block h-1 w-full max-w-24 overflow-hidden rounded-full bg-ink/[0.08]">
      <span className="block h-full rounded-full bg-brand" style={{ width: `${Math.min(1, value / top) * 100}%` }} />
    </span>
  );
}

/** One call, and what it added to this month's bill. */
function CallRow({ call, slug }: { call: CallCharge; slug: string }) {
  const { href } = useClientRealm();
  return (
    <tr className={`relative ${CARD.row} max-sm:px-0!`}>
      <td className={`px-3 py-3 first:pl-0 last:pr-0 ${CARD.title}`}>
        <Link
          href={href(`/c/${slug}/calls/${call.call_id}`)}
          className={ROW_LINK}
        >
          {/* `formatIST` prints "—" for a call that never started, which is the honest
              rendering of a nullable timestamp and keeps the link usable either way. */}
          {formatIST(call.started_at)}
        </Link>
      </td>
      <td data-label="Agent" className={`px-3 py-3 first:pl-0 last:pr-0 text-ink-muted ${CARD.field}`}>
        {call.agent_name ? <AgentName id={call.agent_id} name={call.agent_name} /> : "—"}
      </td>
      <td data-label="Direction" className={`px-3 py-3 first:pl-0 last:pr-0 text-ink-muted ${CARD.field}`}>{call.direction ?? "—"}</td>
      <td data-label="Minutes" className={`px-3 py-3 first:pl-0 last:pr-0 text-right tabular-nums text-ink-muted ${CARD.field}`}>{formatDecimal(call.minutes)}</td>
      <td data-label="Charge" className={`px-3 py-3 first:pl-0 last:pr-0 text-right font-semibold tabular-nums ${CARD.field}`}>
        {formatINR(call.charged_inr)}
      </td>
    </tr>
  );
}
