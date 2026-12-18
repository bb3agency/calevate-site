"use client";

import { formatBillingMonth } from "@/lib/billingMonth";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import Link from "next/link";
import { useState } from "react";

import { MetricRow, StatusPill } from "@/components/admin/kit";
import { configHref } from "@/app/admin/ops/config/configSections";
import { PageStack, Panel, PanelSections } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import {
  FIELD_INLINE,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatINRExact,
} from "@/components/ui";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { Why } from "@/components/why";
import { Metric } from "@/components/console/metric";
import { PageTop } from "@/components/console/pageTop";
import { planLabel } from "@/lib/api/admin";
import { currentISTMonth } from "@/lib/api/invoice";
import {
  isZeroMoney,
  marginPctLabel,
  useFleetSpend,
  type FleetSpend,
  type FleetTenant,
} from "@/lib/api/spend";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { VoiceCostModel } from "./VoiceCostModel";

/**
 * THE MONEY BOARD — every live client's month, worst margin first. It answers one question:
 * **which client is costing us money?** The margin is the margin on PAID calling: a free
 * trial's calls charge nothing by design, so their cost is its own column and total ("Trial
 * cost we cover"), an acquisition cost, and a trial client never reads as losing money.
 *
 * NOTHING TRUNCATES. The server walks every live client one `tenant_session` at a time
 * (`usage_events` is FORCE RLS'd, so a cross-tenant `SUM` is unaskable in app code), so it is
 * the slowest read in this console and is not polled — and it hides nobody. The server's
 * order is kept: re-sorting here would be a second opinion about triage.
 *
 * MONEY: every figure is an exact decimal STRING formatted by `formatINRExact`, and nothing is
 * summed in the browser — the totals are the server's own sums of the rows.
 */
export function FleetSpendScreen() {
  const [month, setMonth] = useState(currentISTMonth);
  const board = useFleetSpend(month);
  const data = board.data;

  /*
   * FLEET TOTALS, NO CLIENT ROWS. Every row below belongs to a DIFFERENT client, so sending
   * the table would drop one client's revenue into a conversation about another — hard
   * rule 1's leak with no query to blame. The sums and counts are WHYB VOICE's own margin, so
   * they go. The month is read-only: changing it re-walks every client.
   */
  useCopilotSurface({
    route: "/admin/spend",
    title: "Spend and margin, every client",
    realm: "admin",
    fields: [
      {
        id: "fleet-spend-month",
        label: "Billing month",
        type: "text",
        value: month,
        writable: false,
        help: "IST billing month as YYYY-MM. Changing it walks every live client again.",
      },
    ],
    facts: data
      ? [
          { key: "month", label: "Month shown", value: data.month },
          { key: "clients", label: "Live clients walked", value: String(data.clients) },
          { key: "revenue_inr", label: "Fleet revenue (₹)", value: data.revenue_inr },
          { key: "cost_inr", label: "What the fleet cost us (₹)", value: data.cost_inr },
          { key: "paid_cost_inr", label: "What the fleet's paid calls cost us (₹)", value: data.paid_cost_inr },
          {
            key: "trial_cost_inr",
            label: "Free trial calls we covered across the fleet (₹), an acquisition cost outside the margin",
            value: data.trial_cost_inr,
          },
          { key: "paid_margin_inr", label: "Fleet margin on paid calls (₹)", value: data.paid_margin_inr },
          {
            key: "paid_margin_pct",
            label: "Fleet margin on paid calls (%)",
            value: data.paid_margin_pct ?? "nothing billed this month",
          },
          { key: "margin_inr", label: "Fleet margin all in, trial cost included (₹)", value: data.margin_inr },
          {
            key: "ai_absorbed_inr",
            label: "Dashboard AI we absorbed across the fleet (₹), outside revenue, cost and margin",
            value: data.ai_absorbed_inr,
          },
          {
            key: "absorbed_other_inr",
            label:
              "Forwarding checks, WhatsApp messages and voice notes we absorbed across the fleet (₹), outside revenue, cost and margin",
            value: data.absorbed_other_inr,
          },
          {
            key: "loss_making",
            label: "Clients whose month is losing money",
            value: String(data.tenants.filter((row) => losing(row.paid_margin_inr)).length),
          },
        ]
      : [
          {
            key: "board",
            label: "The board",
            // Never "₹0": a read that did not arrive is not a month with no revenue (§52).
            value: board.error ? "could not be read" : "still loading",
          },
        ],
    apply: noFill,
  });

  return (
    <PageStack>
      <PageTop
        summaryPending={!data && !board.error}
        summary={
          <>
            {data ? <MarginSentence data={data} /> : null}
            Every live client this month, worst margin first.{" "}
            <InfoTip label="Who is on this board">
              Suspended and closed accounts are not included.
            </InfoTip>
          </>
        }
        actions={
          <input
            type="month"
            value={month}
            // No future months: an empty 2027 board reads like a failure (ux-audit F-9a).
            max={currentISTMonth()}
            onChange={(event) => setMonth(event.target.value)}
            className={FIELD_INLINE}
            aria-label="Billing month"
          />
        }
      />

      {/* §52: a skeleton is not a fleet total and a failed walk is not "we made ₹0". */}
      {board.error ? (
        <Panel>
          <ProblemNotice error={board.error} what="The money board could not be read." onRetry={() => void board.refetch()} />
        </Panel>
      ) : !data ? (
        <Panel>
          <Skeleton rows={6} label="Adding up every client's month" />
        </Panel>
      ) : (
        <>
          <UnpricedNotice count={data.unpriced_rows} />
          <Totals data={data} />
          <ClientTable data={data} />
          {/* A footnote to the totals, never collapsed: these are the clients the figures
              above do NOT include. */}
          <UndecidableCard board={data} />
        </>
      )}

      <VoiceCostModel board={data} />
    </PageStack>
  );
}

/** The page's sentence: the margin first, then whether any client is losing money. */
function MarginSentence({ data }: { data: FleetSpend }) {
  const losers = data.tenants.filter((tenant) => losing(tenant.paid_margin_inr)).length;
  return (
    <>
      <b>{formatINRExact(data.paid_margin_inr)} margin</b> on {formatINRExact(data.revenue_inr)} revenue in{" "}
      {formatBillingMonth(data.month)}.{" "}
      {losers > 0 ? (
        <>
          <b>
            {formatCount(losers)} {losers === 1 ? "client is" : "clients are"}
          </b>{" "}
          losing money.{" "}
        </>
      ) : null}
    </>
  );
}

function losing(margin: string): boolean {
  return margin.trim().startsWith("-");
}

function Totals({ data }: { data: FleetSpend }) {
  const negative = losing(data.paid_margin_inr);
  const trialCost = !isZeroMoney(data.trial_cost_inr);
  return (
    <Panel>
    <PanelSections>
    <div>
    <MetricRow>
      {/* Margin first: it is what the board is for. */}
      <Metric
        label="Margin"
        tone={negative ? "danger" : "default"}
        value={
          <>
            {/* Colour is never the only signal that a month is losing money (F-18). */}
            {negative && <span className="sr-only">Losing money: </span>}
            {formatINRExact(data.paid_margin_inr)}
          </>
        }
      />
      {/* null, not 0%: "nothing billed across the fleet" and "we made nothing" differ. */}
      <Metric
        label="Margin %"
        value={data.paid_margin_pct === null ? "not billed yet" : `${data.paid_margin_pct}%`}
        hint={`${formatCount(data.clients)} live ${data.clients === 1 ? "client" : "clients"} walked.`}
      />
      <Metric label={`Revenue · ${formatBillingMonth(data.month)}`} value={formatINRExact(data.revenue_inr)} />
      <Metric
        label={trialCost ? "Our cost of paid calls" : "Our cost"}
        value={formatINRExact(data.paid_cost_inr)}
      />
    </MetricRow>
    </div>
    {/* What we pay beside the margin, under its own name: seven equal figures gave the margin no
        weight, and these must not be added to it. */}
    <div className="space-y-3">
    <h2 className="text-body font-semibold text-ink">Outside the margin</h2>
    <MetricRow>
      {trialCost && (
        <Metric
          label="Trial cost we cover"
          value={formatINRExact(data.trial_cost_inr)}
          hint="Free trial calls: an acquisition cost, not in the margin."
        />
      )}
      {/* Outside the margin: the assistant has no matching revenue (AbsorbedAiSpendOut). */}
      <Metric
        label="AI we absorb"
        value={formatINRExact(data.ai_absorbed_inr)}
        hint={`${ASSISTANT_NAME}, AI tools, the standby model and post-call extraction. Not billed, not in the margin.`}
      />
      {/* The same absorbed line each client's Spend screen shows ("all in"); hidden at zero. */}
      {!isZeroMoney(data.absorbed_other_inr) && (
        <Metric
          label="Other costs we absorb"
          value={formatINRExact(data.absorbed_other_inr)}
          hint="Forwarding checks, WhatsApp messages and voice notes. Not billed, not in the margin."
        />
      )}
    </MetricRow>
    </div>
    </PanelSections>
    </Panel>
  );
}

const num = "whitespace-nowrap tabular-nums";

/** The columns that answer "which client is costing us money"; the rest wait behind a button. */
const FIRST_COLUMNS: ReadonlySet<string> = new Set(["client", "revenue", "cost", "margin", "pct"]);

/**
 * One row per client, linking to the screen that says WHERE that margin came from. The
 * whole row is the link (one target, UX-DOCTRINE §4). Columns drop away by width rather than
 * forcing a min-width, so the board never scrolls the page sideways on a phone: the client,
 * the revenue and the margin always stay.
 */
function ClientTable({ data }: { data: FleetSpend }) {
  const [every, setEvery] = useState(false);
  if (data.tenants.length === 0) {
    return (
      <Panel>
        <EmptyState message="No live clients this month" />
      </Panel>
    );
  }
  const columns: DataColumn<FleetTenant>[] = [
    {
      id: "client",
      header: "Client",
      cell: (tenant) => (
        <>
          <Link
            href={`/admin/tenants/${tenant.tenant_id}/spend`}
            className="rounded-sm font-semibold text-ink underline-offset-2 after:absolute after:inset-0 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2"
          >
            {tenant.name}
          </Link>
          <span className="block text-meta text-ink-muted">/c/{tenant.slug}</span>
        </>
      ),
    },
    { id: "plan", header: "Plan", hideBelow: "lg", cell: (tenant) => <span className="text-ink-muted">{planLabel(tenant.plan_tier)}</span> },
    { id: "calls", header: "Calls", align: "right", hideBelow: "md", cell: (tenant) => <span className={num}>{formatCount(tenant.calls)}</span> },
    { id: "minutes", header: "Minutes", align: "right", hideBelow: "lg", cell: (tenant) => <span className={`${num} text-ink-muted`}>{tenant.minutes_used}</span> },
    { id: "revenue", header: "Revenue", align: "right", cell: (tenant) => <span className={num}>{formatINRExact(tenant.revenue_inr)}</span> },
    { id: "cost", header: "Our cost", align: "right", hideBelow: "sm", cell: (tenant) => <span className={`${num} text-ink-muted`}>{formatINRExact(tenant.paid_cost_inr)}</span> },
    {
      id: "trial",
      header: "Trial cost we cover",
      align: "right",
      hideBelow: "md",
      cell: (tenant) => (
        <span className={`${num} text-ink-muted`}>
          {isZeroMoney(tenant.trial_cost_inr) && !tenant.trial_in_month ? "—" : formatINRExact(tenant.trial_cost_inr)}
        </span>
      ),
    },
    {
      id: "margin",
      header: "Margin",
      align: "right",
      cell: (tenant) => (
        // A losing row keeps its other cells in ink: the margin alone turns red, with a chip.
        <span className={`${num} inline-flex flex-wrap items-center justify-end gap-x-2 gap-y-1 font-semibold ${losing(tenant.paid_margin_inr) ? "text-danger" : ""}`}>
          {losing(tenant.paid_margin_inr) && (
            <>
              <span aria-hidden>
                <StatusPill tone="stop">Losing money</StatusPill>
              </span>
              <span className="sr-only">Losing money: </span>
            </>
          )}
          <span>{formatINRExact(tenant.paid_margin_inr)}</span>
        </span>
      ),
    },
    {
      id: "ai",
      header: "AI we absorb",
      align: "right",
      hideBelow: "md",
      cell: (tenant) => (
        <span className={`${num} text-ink-muted`}>
          {formatINRExact(tenant.ai_absorbed_inr)}
          {/* The space keeps the count a separate word for screen readers and copy-paste. */}
          {tenant.ai_requests > 0 && " "}
          {tenant.ai_requests > 0 && (
            <span className="block text-meta">
              {formatCount(tenant.ai_requests)} {tenant.ai_requests === 1 ? "action" : "actions"}
            </span>
          )}
        </span>
      ),
    },
    {
      id: "absorbed-other",
      header: "Other we absorb",
      align: "right",
      hideBelow: "lg",
      cell: (tenant) => (
        <span className={`${num} text-ink-muted`}>
          {isZeroMoney(tenant.absorbed_other_inr) ? "—" : formatINRExact(tenant.absorbed_other_inr)}
        </span>
      ),
    },
    {
      id: "pct",
      header: "Margin %",
      align: "right",
      hideBelow: "sm",
      cell: (tenant) => (
        <span className={`${num} text-ink-muted`}>
          {marginPctLabel(tenant.paid_margin_pct, tenant.trial_in_month)}
        </span>
      ),
    },
    {
      // D-840: usage rows with no cost, shown rather than silently counted as free.
      id: "unpriced",
      header: "Not priced",
      align: "right",
      hideBelow: "lg",
      cell: (tenant) => (
        <span className={`${num} text-ink-muted`}>
          {tenant.unpriced_rows > 0 ? (
            <span className="font-semibold text-warn">
              {formatCount(tenant.unpriced_rows)} not priced
            </span>
          ) : (
            "—"
          )}
        </span>
      ),
    },
  ];
  // Asked for, a column shows at every width: the phone's cards have room for all of them, and
  // where the table scrolls sideways the client stays in view.
  const shown = every
    ? columns.map((column) => ({
        ...column,
        hideBelow: undefined,
        pin: column.id === "client" ? ("left-0" as const) : undefined,
      }))
    : columns.filter(
        (column) => FIRST_COLUMNS.has(column.id) || (column.id === "unpriced" && data.unpriced_rows > 0),
      );
  return (
    <Section
      panel
      title="Each client's month"
      action={
        <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setEvery((was) => !was)}>
          {every ? "Show fewer columns" : "Show every column"}
        </button>
      }
    >
      <DataTable
        rows={data.tenants}
        columns={shown}
        getRowId={(tenant) => tenant.tenant_id}
        label="Every live client's month"
      />
    </Section>
  );
}

/**
 * THE CLIENTS THE TOTALS LEAVE OUT, named with the server's own reason. A board that silently
 * walked 59 of 60 clients under-reports revenue and says nothing. Renders NOTHING when the
 * list is empty, which is normal: an always-present "0 problems" card trains an operator to
 * stop reading this spot.
 */
/**
 * USAGE THE COSTS ABOVE LEAVE OUT (D-840): rows the meter wrote with no cost because a rate
 * or a fee was not recorded. Counted, never priced at ₹0. Renders nothing when there are none.
 */
export function UnpricedNotice({ count }: { count: number }) {
  if (count === 0) return null;
  return (
    <NoticeBox tone="warn" title={`${formatCount(count)} usage ${count === 1 ? "row has" : "rows have"} no cost this month`}>
      <p>
        Costs shown are too low until fixed.{" "}
        <Link
          href={configHref("voice-engine", { panel: "engine_minute_price" })}
          className="font-semibold text-ink underline underline-offset-2"
        >
          Add the missing rate
        </Link>
      </p>
      <Why className="mt-1">
        <p>
          A rate or fee was not recorded, so the costs above are floors and the margins are
          ceilings. The rate goes under Per-minute rates in Platform configuration.
        </p>
      </Why>
    </NoticeBox>
  );
}

function UndecidableCard({ board }: { board: FleetSpend }) {
  const rows = board.undecidable ?? [];
  if (rows.length === 0) return null;
  return (
    <Section
      panel
      title={`${formatCount(rows.length)} ${rows.length === 1 ? "client is" : "clients are"} not in the totals above`}
      description="Their month could not be priced. All other figures are complete."
    >
      <ul className="divide-y divide-line">
        {rows.map((row) => (
          <li key={row.tenant_id} className="py-3 first:pt-0 last:pb-0">
            <Link
              href={`/admin/tenants/${row.tenant_id}/spend`}
              className="inline-flex max-w-full items-center rounded-sm text-body font-semibold text-ink underline-offset-2 [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:min-h-11"
            >
              {row.name}
            </Link>
            <p className="text-meta text-ink-muted">
              /c/{row.slug} · {planLabel(row.plan_tier)}
            </p>
            <p className="mt-1 text-meta text-ink-muted">{row.reason}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}
