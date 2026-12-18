"use client";

import { formatPayableINR } from "@/lib/numberDisplay";
import { useState, type ReactNode } from "react";
import { Receipt } from "lucide-react";

import { CARD } from "@/components/console/dataTable";
import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { Section } from "@/components/console/section";
import {
  FilterChip,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  ScrollRegion,
  Skeleton,
  formatCountOf,
  formatDecimal,
  formatINR,
  formatIST,
} from "@/components/ui";
import {
  WALLET_LEDGER_LIMIT,
  useWalletLedger,
  walletEntryLabel,
  type WalletEntry,
} from "@/lib/api/wallet";
import { takesCreditAway } from "@/lib/api/credits";
import type { Session } from "@/lib/api/client";

import { ReceiptSheet } from "./ReceiptSheet";
import { readLotSplits, type LotSplit, type TierLabels } from "./lots";

type LedgerKind = "all" | "topups" | "calls" | "corrections";

/** The chips above the ledger, each the server reasons it shows. */
const LEDGER_KINDS: Record<LedgerKind, { label: string; reasons: readonly string[] }> = {
  all: { label: "All", reasons: [] },
  topups: { label: "Top-ups", reasons: ["topup"] },
  calls: { label: "Calls and rentals", reasons: ["usage"] },
  corrections: { label: "Corrections and refunds", reasons: ["adjustment", "refund"] },
};

/**
 * Every movement on the wallet, newest first, with a receipt beside each payment.
 *
 * **THE DIRECTION TEST COMES FROM `lib/api/credits.ts`, NOT FROM A COPY; THE WORDS DO
 * NOT.** `takesCreditAway` is the admin console's and is realm-neutral — it decides which
 * way an entry moved the balance from the DIGITS rather than through `Number()`, and two
 * copies of it is where the two screens start pointing one entry in opposite directions.
 * The LABELS are `walletReasonLabel`, this realm's own: the admin map reads "Payment
 * recorded" and "Compensating adjustment", which is the right register for an operator
 * reconciling a bank statement and the wrong one for the person whose money it is. Both
 * maps fail VISIBLE — a reason this build has no word for prints as the server sent it,
 * because an unrecognised row on a money ledger is exactly the row worth reading.
 *
 * **DIRECTION IS NEVER ONLY A COLOUR.** Every debit carries a literal minus in its
 * formatted amount (`formatINR` keeps the leading sign) and the row's label says what the
 * entry IS. The tint is the third channel (WCAG 1.4.1), which matters most on the one
 * table in the product where a misread sign is money.
 *
 * **A DEBIT EXPANDS TO THE CREDIT IT CAME OUT OF (D-547).** Since a wallet holds several
 * purchases at several frozen rates, one `usage` row can be two or three draws at two or
 * three different per-minute prices — and the row's own rupee figure cannot show that. The
 * splits are the ledger's own (`meta.lots`, plan §2.3 invariant 5), so this expands rather
 * than derives: nothing here divides a charge by a rate or guesses which lot paid for what.
 * A row whose splits the API does not publish simply does not expand, and the quality is
 * named by the SERVER's word for it — a split whose name we do not have prints its rate and
 * its minutes without one, never the vendor's.
 *
 * **THE RECEIPT IS A PRINT VIEW, not a download.** It is the pattern
 * `c/[slug]/invoice/page.tsx` already uses — the document is real HTML with `print:` rules,
 * and the browser's own "Save as PDF" is the file. A blob download would be a second way to
 * produce a document this console already knows how to produce.
 */
export function WalletLedgerPanel({
  session,
  labels,
  action,
}: {
  session: Session;
  /** What a client calls each voice quality, from the pack card the hub already read. */
  labels: TierLabels | undefined;
  /** A quiet control for the panel's header — the CSV download. */
  action?: ReactNode;
}) {
  const ledger = useWalletLedger(session);
  // Which payment's receipt is open, by its reference. `null` is closed — never a
  // boolean beside a value, which is the pair that eventually disagrees.
  const [openReceipt, setOpenReceipt] = useState<string | null>(null);
  // A TYPE FILTER (founder, REDESIGN-2) over the reason the server records. A rental is a
  // `usage` row with its own label, so it sits under "Calls and rentals".
  const [kind, setKind] = useState<LedgerKind>("all");
  const shown = ledger.data ? ledger.data.entries.filter((entry) => LEDGER_KINDS[kind].reasons.includes(entry.reason) || kind === "all") : [];

  return (
    <Section panel title="Credit history" action={action}>
      {ledger.isLoading && <Skeleton rows={5} label="Loading your credit history" />}
      {ledger.error && (
        <ProblemNotice error={ledger.error} onRetry={() => void ledger.refetch()} />
      )}
      {ledger.data &&
        (ledger.data.entries.length === 0 ? (
          /* DAY ONE. The first thing a brand-new client sees on this screen, and it is
             designed rather than defaulted: it says what will appear here and why the
             table is empty, instead of showing headers over nothing. */
          <EmptyState illustration={<EmptySketch kind="deliveries" />}
            message={
              <>
                <span className="block font-medium text-ink">
                  Nothing has moved on your credit yet
                </span>
                <span className="mt-1 block">Payments and calls will show here.</span>
              </>
            }
          />
        ) : (
          <>
            <div role="group" aria-label="Show entries of one kind" className="mb-3 flex flex-wrap gap-2">
              {(Object.keys(LEDGER_KINDS) as LedgerKind[]).map((key) => (
                <FilterChip key={key} label={LEDGER_KINDS[key].label} active={kind === key} onClick={() => setKind(key)} />
              ))}
            </div>
            {shown.length === 0 ? (
              <p className="py-6 text-body text-ink-muted">
                None in your latest {formatCountOf(ledger.data.entries.length, "entry", "entries")}.
              </p>
            ) : (
            <ScrollRegion label="Credit history">
              <table className={`relative w-full border-collapse text-body sm:min-w-[32rem] ${CARD.table}`}>
                <caption className="sr-only">
                  Your credit history, newest first — {formatCountOf(ledger.data.entries.length, "entry", "entries")}
                </caption>
                <thead className={CARD.head}>
                  <tr className="border-b border-line text-left text-meta text-ink-muted">
                    <th scope="col" className="py-2 pr-3 font-semibold">
                      When
                    </th>
                    <th scope="col" className="py-2 pr-3 font-semibold">
                      What
                    </th>
                    <th scope="col" className="py-2 pr-3 text-right font-semibold">
                      Amount
                    </th>
                    <th scope="col" className="py-2 pr-3 text-right font-semibold">
                      Balance after
                    </th>
                    <th scope="col" className="py-2 font-semibold">
                      <span className="sr-only">Receipt</span>
                    </th>
                  </tr>
                </thead>
                <tbody className={CARD.body}>
                  {shown.map((entry) => (
                    <LedgerRow
                      key={entry.id}
                      entry={entry}
                      labels={labels}
                      onReceipt={() => setOpenReceipt(entry.payment_ref)}
                    />
                  ))}
                </tbody>
              </table>
            </ScrollRegion>
            )}
            {ledger.data.entries.length >= WALLET_LEDGER_LIMIT && (
              /* HONEST ABOUT THE PAGE. The list is bounded, so a client looking for an
                 entry from six months ago has to be told it is not missing — it is off
                 the end. Saying nothing is how a support ticket starts. */
              <p className="mt-3 text-meta text-ink-muted">
                Your latest {WALLET_LEDGER_LIMIT} entries. Ask us for older ones.
              </p>
            )}
          </>
        ))}

      <ReceiptSheet
        session={session}
        paymentRef={openReceipt}
        onClose={() => setOpenReceipt(null)}
      />
    </Section>
  );
}

function LedgerRow({
  entry,
  labels,
  onReceipt,
}: {
  entry: WalletEntry;
  labels: TierLabels | undefined;
  onReceipt: () => void;
}) {
  // Read off the DIGITS, never `Number()` — `formatINR` keeps a leading minus and so does
  // this, which is the same rule the admin ledger row follows (hard rule 7).
  // Reversing an entry takes credit away exactly when the entry added it.
  const isCredit = takesCreditAway(entry);
  const splits = readLotSplits(entry);
  const [open, setOpen] = useState(false);
  const detailId = `${entry.id}-splits`;
  return (
    <>
      <tr className={`border-b border-line/60 last:border-b-0 ${CARD.row} max-sm:px-0!`}>
        <td className={`py-3 pr-3 whitespace-nowrap text-ink-muted ${CARD.block} max-sm:pt-0 max-sm:text-meta`}>
          {formatIST(entry.occurred_at)}
        </td>
        <td className={`py-3 pr-3 text-ink ${CARD.title} max-sm:font-normal`}>
          {splits === undefined ? (
            walletEntryLabel(entry)
          ) : (
            /* A DISCLOSURE, not a link and not a second row always open: the splits are
               the answer to "why is this figure what it is", which most readers never ask
               of most rows. `aria-expanded` + `aria-controls` are what make it one control
               and one region to a screen reader; the accessible name carries the AMOUNT
               because a column of buttons all reading "Calls" is a column of identical
               names. */
            <button
              type="button"
              onClick={() => setOpen((was) => !was)}
              aria-expanded={open}
              aria-controls={detailId}
              className="rounded-sm text-left underline decoration-dotted underline-offset-4 outline-none hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              {walletEntryLabel(entry)}{" "}
              <span className="text-ink-muted">
                ({drawnFrom(splits)})
              </span>
            </button>
          )}
        </td>
        <td
          data-label="Amount"
          className={`py-3 pr-3 text-right font-medium tabular-nums ${CARD.field} ${
            isCredit ? "text-brand-strong" : "text-ink"
          }`}
        >
          {formatINR(entry.delta_inr)}
        </td>
        <td data-label="Balance after" className={`py-3 pr-3 text-right tabular-nums text-ink-muted ${CARD.field}`}>
          {formatINR(entry.balance_after_inr)}
        </td>
        <td className={`py-3 text-right ${CARD.block} max-sm:empty:hidden`}>
          {entry.payment_ref !== null && (
            <button
              type="button"
              onClick={onReceipt}
              className={SECONDARY_BUTTON_SM}
              /* The accessible name carries the AMOUNT: a column of buttons all reading
                 "Receipt" is a column of identically-named controls in a screen reader's
                 list, and the one thing that tells them apart is the row's figure. */
              aria-label={`Receipt for the payment of ${formatPayableINR(entry.delta_inr)}`}
            >
              <Receipt className="mr-1 inline h-3.5 w-3.5" aria-hidden />
              Receipt
            </button>
          )}
        </td>
      </tr>
      {splits !== undefined && (
        /* The region EXISTS whether or not it is open, and is hidden with `hidden` rather
           than by not rendering it: `aria-controls` has to point at an element that is in
           the document, or a screen reader announces a control that governs nothing. */
        <tr id={detailId} hidden={!open} className={`border-b border-line/60 bg-surface-muted ${CARD.row}`}>
          <td colSpan={5} className="px-3 py-3 max-sm:block max-sm:p-0">
            <ul className="space-y-1 text-meta text-ink-muted">
              {splits.map((split, index) => (
                <li key={`${split.lot_id ?? "owed"}-${index}`} className="tabular-nums">
                  {splitSentence(split, labels, entry.label !== null)}
                </li>
              ))}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
}

/** How many purchases paid for a row, and whether part of it was owed. */
function drawnFrom(splits: readonly LotSplit[]): string {
  const paid = splits.filter((split) => split.lot_id !== undefined).length;
  const purchases = paid === 1 ? "1 purchase" : `${paid} purchases`;
  if (paid === splits.length) return purchases;
  return paid === 0 ? "no credit left" : `${purchases}, then no credit left`;
}

/**
 * One split, in words: what came out of which purchase, and at what price.
 *
 * The two kinds are different sentences because they are different things (plan ADDENDUM 2
 * §2.1). A `call` split bought MINUTES at the rate frozen on that purchase; an `ai_assist`
 * split bought rupees of help from the dashboard assistant, and carries no rate, no minutes
 * and no voice at all — so nothing here invents a "—" for a field that is absent by design.
 *
 * The quality is named only when the server told us its name: an unnamed rate is still a
 * true and useful sentence, and the vendor's word is never a fallback.
 */
function splitSentence(
  split: LotSplit,
  labels: TierLabels | undefined,
  labelled: boolean,
): string {
  // A phone number rental draws rupees the way an AI block does, so its splits are
  // `ai_assist` on the wire; the entry's own label is what tells the two apart (D-665).
  if (split.kind === "ai_assist" && split.lot_id === undefined) {
    return `${formatINR(split.credits)} with no credit left, owed until the next top-up`;
  }
  if (split.kind === "ai_assist" && labelled) {
    return `${formatINR(split.credits)} from credit bought earlier`;
  }
  if (split.kind === "ai_assist") {
    return `${formatINR(split.credits)} of extra AI help, from credit bought earlier`;
  }
  const quality = labels ? ` on ${labels[split.voice_tier]}` : "";
  return `${formatINR(split.credits)} · ${formatDecimal(split.minutes)} min at ${formatINR(
    split.inr_per_min,
  )}/min${quality}${split.lot_id === undefined ? ", with no credit left, owed until the next top-up" : ""}`;
}
