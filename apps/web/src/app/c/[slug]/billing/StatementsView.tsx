"use client";

import { useRef, useState } from "react";
import { Printer } from "lucide-react";

import { ActionButton } from "@/components/arc/feedback";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { Drawer } from "@/components/console/drawer";
import { Panel } from "@/components/console/panel";
import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { InvoiceDocument } from "@/components/invoiceDocument";
import {
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatINRExact,
} from "@/components/ui";
import { useStatements, type StatementSummary } from "@/lib/api/billingHistory";
import type { Session } from "@/lib/api/client";
import { useClientInvoice } from "@/lib/api/invoice";
import { formatBillingMonth } from "@/lib/billingMonth";
import { PRINT_FAILED, usePrintDocument } from "@/lib/printDocument";

/**
 * One row per IST month since the account opened, newest first, each opening that
 * month's statement. The list is the server's (`useStatements`); a row's document is the
 * existing statement fetch for that month, so the sheet a client prints is the same one
 * an operator sees — this screen never assembles a statement of its own. Its figures are
 * paisa-exact (`formatINRExact`), the tax-document exception to the one-decimal display
 * rule, so a row matches the statement it opens.
 */
export function StatementsView({ session, allowed }: { session: Session; allowed: boolean | null }) {
  const statements = useStatements(session, { enabled: allowed === true });
  const [open, setOpen] = useState<string | null>(null);

  if (allowed === false) {
    return (
      <Panel>
        <RestrictionNote reason="Only the account owner can see statements." />
      </Panel>
    );
  }

  const rows = statements.data?.pages.flatMap((page) => page.statements) ?? [];
  const columns: DataColumn<StatementSummary>[] = [
    {
      id: "month",
      header: "Month",
      cell: (row) => (
        <span className="block">
          <span className="font-medium text-ink">{formatBillingMonth(row.month)}</span>
          {!row.closed && <span className="ml-1.5 text-meta text-ink-muted">so far</span>}
          <span className="block font-mono text-meta text-ink-muted">
            {row.invoice_number ?? "Not issued yet"}
          </span>
        </span>
      ),
    },
    {
      id: "total",
      header: "Statement total",
      align: "right",
      cell: (row) => <span className="font-semibold tabular-nums">{formatINRExact(row.total_inr)}</span>,
    },
    {
      id: "added",
      header: "Credit added",
      align: "right",
      hideBelow: "md",
      cell: (row) => <span className="tabular-nums text-ink-muted">{formatINRExact(row.credit_added_inr)}</span>,
    },
    {
      id: "spent",
      header: "Spent",
      align: "right",
      hideBelow: "sm",
      cell: (row) => (
        <span className="tabular-nums text-ink-muted">
          {formatINRExact(row.wallet_spent_inr)}
          <span className="hidden text-meta md:block 2xl:hidden">{formatINRExact(row.credit_expired_inr)} expired</span>
        </span>
      ),
    },
    {
      // Lapsed credit left the balance but was not spent, so it is its own column. Beside the
      // calling-credit card that column pushed each row's Open button out of the panel, so
      // until there is room for it the figure stands under "Spent".
      id: "expired",
      header: "Credit expired",
      align: "right",
      hideBelow: "2xl",
      cell: (row) => <span className="tabular-nums text-ink-muted">{formatINRExact(row.credit_expired_inr)}</span>,
    },
    {
      id: "calls",
      header: "Calls",
      align: "right",
      hideBelow: "md",
      cell: (row) => <span className="tabular-nums text-ink-muted">{formatCount(row.calls)}</span>,
    },
    {
      id: "open",
      header: "Statement",
      align: "right",
      cell: (row) => (
        <button
          type="button"
          onClick={() => setOpen(row.month)}
          aria-label={`Open the statement for ${formatBillingMonth(row.month)}`}
          className={SECONDARY_BUTTON_SM}
        >
          Open
        </button>
      ),
    },
  ];

  return (
    <Panel as="section" className="space-y-3">
      {statements.error ? (
        <ProblemNotice error={statements.error} onRetry={() => void statements.refetch()} />
      ) : !statements.data ? (
        <Skeleton rows={4} label="Loading your statements" />
      ) : rows.length === 0 ? (
        <EmptyState
          illustration={<EmptySketch kind="deliveries" />}
          message="No statements yet"
          hint="Your first one comes after your first month."
        />
      ) : (
        <>
          <DataTable
            label="Your monthly statements, newest first"
            columns={columns}
            rows={rows}
            getRowId={(row) => row.month}
          />
          {statements.hasNextPage && (
            <ActionButton
              variant="secondary"
              status={statements.isFetchingNextPage ? "pending" : statements.isFetchNextPageError ? "error" : "idle"}
              onClick={() => void statements.fetchNextPage()}
            >
              Show earlier months
            </ActionButton>
          )}
        </>
      )}
      {open !== null && (
        <StatementDrawer session={session} month={open} onClose={() => setOpen(null)} />
      )}
    </Panel>
  );
}

/**
 * One month's statement, read from the existing statement fetch and printed through
 * `printDocument`, which copies only the document into a hidden frame — `window.print()`
 * printed the console's fixed-height shell and cut the statement off after one screen.
 * The document itself is the shared `InvoiceDocument`, unchanged: its tax wording is the
 * server's (`tax_note`, `document_type`).
 */
function StatementDrawer({
  session,
  month,
  onClose,
}: {
  session: Session;
  month: string;
  onClose: () => void;
}) {
  const invoice = useClientInvoice(session, month);
  const sheet = useRef<HTMLDivElement>(null);
  const printing = usePrintDocument();
  const label = formatBillingMonth(month);
  return (
    <Drawer
      open
      onClose={onClose}
      title={`Statement for ${label}`}
      description="Print it, or save it as a PDF."
      width="lg"
      initialFocus="container"
      footer={
        <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={!invoice.data}
          onClick={() => {
            if (sheet.current) printing.print(sheet.current, { title: `Statement ${month}` });
          }}
          className={PRIMARY_BUTTON}
        >
          <Printer className="h-4 w-4" aria-hidden />
          Print or save as PDF
        </button>
        {printing.failed && <p role="alert" className="text-meta text-danger">{PRINT_FAILED}</p>}
        </div>
      }
    >
      {/* §52: loading is a skeleton and failure is a refusal; neither is a ₹0.00 sheet. */}
      {invoice.error ? (
        <ProblemNotice error={invoice.error} onRetry={() => void invoice.refetch()} />
      ) : !invoice.data ? (
        <Skeleton rows={8} label="Loading your statement" />
      ) : (
        <div ref={sheet}>
          <InvoiceDocument data={invoice.data} />
        </div>
      )}
    </Drawer>
  );
}
