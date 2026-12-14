"use client";

import { useState } from "react";

import { Section } from "@/components/console/section";
import { formatCount, formatINRExact, formatIST } from "@/components/ui";
import { AgentName } from "@/components/console/agentMark";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { EmptyState } from "@/components/console/emptyState";
import { SegmentedControl } from "@/components/interior/segmented-control";
import { formatCacheShare } from "@/app/admin/ops/voices/hosted/cacheShare";
import { useCallCacheShares } from "@/lib/api/opsHostedVoices";
import {
  isZeroMoney,
  type AgentSpend,
  type CallSpend,
  type TenantSpend,
  type UnitSpend,
} from "@/lib/api/spend";

type View = "agents" | "calls" | "units";

/** Three peer views of one month's attribution (D-655): who, which calls, which meters. */
export function Breakdown({ data, tenantId }: { data: TenantSpend; tenantId: string }) {
  const [view, setView] = useState<View>("agents");
  return (
    <Section panel headingLevel={3} title="Where it went">
      <div className="pb-3">
        <SegmentedControl
          label="Break down by"
          value={view}
          onValueChange={(value) => setView(value as View)}
          options={[
            // Short enough that all three fit a phone's width: the third was cut to "Our cos".
            { value: "agents", label: "Agents", count: String(data.by_agent.length) },
            { value: "calls", label: "Costliest", count: String(data.top_calls.length) },
            { value: "units", label: "Units", count: String(data.by_unit.length) },
          ]}
        />
      </div>
      <div className="settings-enter" key={view}>
        {view === "agents" && <AgentsTable rows={data.by_agent} />}
        {view === "calls" && (
          <>
            {data.top_calls_truncated && (
              <p className="pb-2 text-meta text-ink-muted">
                The {formatCount(data.top_calls.length)} that cost us most, of{" "}
                {formatCount(data.calls)}.
              </p>
            )}
            <CallsTable rows={data.top_calls} tenantId={tenantId} />
          </>
        )}
        {view === "units" && <UnitsTable rows={data.by_unit} />}
      </div>
    </Section>
  );
}

/** An assumed cost currency, marked on the ROW that carries it (OPERATIONS §2 gate 7). */
function AssumedMark({ assumed }: { assumed: boolean }) {
  if (!assumed) return null;
  return (
    <abbr
      title="At least one cost row here was priced in a currency the vendor's data did not state."
      className="ml-1 cursor-help text-ink-muted no-underline"
    >
      *
    </abbr>
  );
}

function MarginCell({ value }: { value: string }) {
  const negative = value.trim().startsWith("-");
  return (
    <span className={`whitespace-nowrap font-semibold tabular-nums ${negative ? "text-danger" : ""}`}>
      {negative && <span className="sr-only">Losing money: </span>}
      {formatINRExact(value)}
    </span>
  );
}

const num = "whitespace-nowrap tabular-nums";

function AgentsTable({ rows }: { rows: AgentSpend[] }) {
  if (rows.length === 0) return <EmptyState message="No calls to attribute this month" />;
  const columns: DataColumn<AgentSpend>[] = [
    {
      id: "agent",
      header: "Agent",
      width: "grow",
      cell: (agent) =>
        agent.agent_id ? (
          <AgentName id={agent.agent_id} name={agent.agent_name ?? "Unnamed agent"} />
        ) : (
          agent.agent_name ?? "Not attributed to an agent"
        ),
    },
    { id: "calls", header: "Calls", align: "right", hideBelow: "sm", cell: (agent) => <span className={num}>{formatCount(agent.calls)}</span> },
    { id: "minutes", header: "Minutes", align: "right", hideBelow: "md", cell: (agent) => <span className={`${num} text-ink-muted`}>{agent.minutes}</span> },
    { id: "charged", header: "Charged", align: "right", cell: (agent) => <span className={num}>{formatINRExact(agent.charged_inr)}</span> },
    {
      id: "cost",
      header: "Our cost",
      align: "right",
      hideBelow: "sm",
      cell: (agent) => (
        <span className={`${num} text-ink-muted`}>
          {formatINRExact(agent.cost_inr)}
          <AssumedMark assumed={agent.cost_currency_assumed} />
        </span>
      ),
    },
    {
      id: "margin",
      header: "Margin",
      align: "right",
      // On paid calls: what a free trial covered is named under it, never subtracted as a loss.
      cell: (agent) => (
        <>
          <MarginCell value={agent.paid_margin_inr} />
          {!isZeroMoney(agent.trial_cost_inr) && (
            <span className="block whitespace-nowrap text-meta text-ink-muted">
              {" "}
              {formatINRExact(agent.trial_cost_inr)} trial covered
            </span>
          )}
        </>
      ),
    },
  ];
  return (
    <DataTable
      rows={rows}
      columns={columns}
      getRowId={(agent) => agent.agent_id ?? "unattributed"}
      label="Charge, cost and margin by agent"
    />
  );
}

function CallsTable({ rows, tenantId }: { rows: CallSpend[]; tenantId: string }) {
  // What share of each own-model call's input was cached (D-839); absent for other calls.
  const shares = useCallCacheShares(
    tenantId,
    rows.map((call) => call.call_id),
  ).data;
  const cached = new Map((shares?.calls ?? []).map((share) => [share.call_id, share]));
  if (rows.length === 0) return <EmptyState message="No calls this month" />;
  const columns: DataColumn<CallSpend>[] = [
    { id: "when", header: "When", cell: (call) => <span className="whitespace-nowrap">{formatIST(call.started_at)}</span> },
    { id: "agent", header: "Agent", hideBelow: "md", cell: (call) => (call.agent_name ? <AgentName id={call.agent_id} name={call.agent_name} /> : <span className="text-ink-muted">—</span>) },
    { id: "direction", header: "Direction", hideBelow: "lg", cell: (call) => <span className="text-ink-muted">{call.direction ?? "—"}</span> },
    { id: "minutes", header: "Minutes", align: "right", hideBelow: "sm", cell: (call) => <span className={`${num} text-ink-muted`}>{call.minutes}</span> },
    // OUR COST IS NEVER HIDDEN: it is what this list is ranked by (`_by_cost`). With it
    // dropped on a phone, a trial's calls all read "Charged ₹0.00" in an order that looked
    // random.
    {
      id: "cost",
      header: "Our cost",
      align: "right",
      cell: (call) => (
        <span className={num}>
          {formatINRExact(call.cost_inr)}
          <AssumedMark assumed={call.cost_currency_assumed} />
        </span>
      ),
    },
    { id: "charged", header: "Charged", align: "right", cell: (call) => <span className={`${num} text-ink-muted`}>{formatINRExact(call.charged_inr)}</span> },
    {
      id: "cache",
      header: "Model input",
      align: "right",
      hideBelow: "lg",
      cell: (call) => {
        const share = cached.get(call.call_id);
        return share?.share ? (
          <span
            className={`${num} text-ink-muted`}
            title={`${formatCount(share.cached_input_tokens)} of ${formatCount(share.input_tokens)} input tokens cached`}
          >
            {formatCacheShare(share.share)}
          </span>
        ) : (
          <span className="text-ink-faint">—</span>
        );
      },
    },
    {
      id: "margin",
      header: "Margin",
      align: "right",
      // A free trial call charged nothing by design: its cost is ours to carry, not a loss.
      cell: (call) =>
        call.trial_covered ? (
          <span className="whitespace-nowrap text-ink-muted">Free trial</span>
        ) : (
          <MarginCell value={call.margin_inr} />
        ),
    },
  ];
  return <DataTable rows={rows} columns={columns} getRowId={(call) => call.call_id} label="Costliest calls" />;
}

function UnitsTable({ rows }: { rows: UnitSpend[] }) {
  if (rows.length === 0) return <EmptyState message="No metered units this month" />;
  const columns: DataColumn<UnitSpend>[] = [
    { id: "unit", header: "Unit", cell: (unit) => <span className="font-mono text-meta">{unit.unit_type}</span> },
    // `qty` is not money and is not rounded like it: printed as the ledger holds it.
    { id: "qty", header: "Quantity", align: "right", cell: (unit) => <span className={`${num} text-ink-muted`}>{unit.qty}</span> },
    { id: "cost", header: "Our cost", align: "right", cell: (unit) => <span className={`${num} font-semibold`}>{formatINRExact(unit.cost_inr)}</span> },
  ];
  return <DataTable rows={rows} columns={columns} getRowId={(unit) => unit.unit_type} label="Our cost by metered unit" />;
}
