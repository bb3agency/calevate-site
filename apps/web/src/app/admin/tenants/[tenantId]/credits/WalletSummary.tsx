"use client";

import { minutesLine } from "@/components/admin/credit";
import { NoticeBox, formatCount, formatINRExact, formatIST } from "@/components/ui";
import { InfoTip } from "@/components/console/infoTip";
import { Metric, MetricRow } from "@/components/console/metric";
import { Panel } from "@/components/console/panel";
import { Why } from "@/components/why";
import type { TenantSummary } from "@/lib/api/admin";
import type { Credits } from "@/lib/api/credits";
import { isZeroMoney } from "@/lib/api/spend";

import { FoldedPanel } from "../FoldedPanel";

/**
 * THE WALLET AT A GLANCE: the balance as the SERVER computed it (never re-derived from the
 * deltas), and beside it the two lifetime figures the founder's guardrail keeps apart —
 * what this wallet has been PAID for and what it has been GIVEN.
 */
export function WalletSummary({
  wallet,
  tenant,
}: {
  wallet: Credits;
  /** The directory row, for the minutes left: credit is stated minutes first (founder,
   * 10 Oct 2026), and the row carries the wallet's own per-quality runway. */
  tenant: TenantSummary;
}) {
  const newest = wallet.entries.length > 0 ? wallet.entries[0] : null;
  const minutes = minutesLine(tenant);
  const balance = wallet.balance_inr.trim();
  const spent = balance.startsWith("-") || isZeroMoney(balance);
  return (
    <Panel>
    <section aria-label="Wallet" className="space-y-4">
      {/* A column wide enough for each figure to stay on one line; the columns wrap whole. Squeezed,
          a balance broke mid-number ("₹1,00 / 0.00", founder, 3 Nov 2026). */}
      <MetricRow className="sm:[--figure-min:14rem]">
          <Metric
            label="Minutes left"
            value={
              minutes ? (
                // One voice to a line: the pair at figure size ran over four.
                tenant.minutes_left?.map((tier) => (
                  <span key={tier.voice_tier} className="block whitespace-nowrap text-heading">
                    {tier.label} {formatCount(tier.minutes)} min
                  </span>
                ))
              ) : tenant.plan_tier === "managed" ? (
                "Moving to credits"
              ) : (
                "—"
              )
            }
            flashValue={minutes}
            hint={
              tenant.minutes_left === null && tenant.credit_inr !== null
                ? "Not quoted during a trial: the calling is on us."
                : undefined
            }
          />
          <Metric
            label="On the wallet now"
            value={formatINRExact(wallet.balance_inr)}
            tone={spent ? "danger" : wallet.is_low ? "warn" : "default"}
            hint={
              newest
                ? `Newest entry ${formatIST(newest.occurred_at)}`
                : "No entries yet."
            }
          />
          <Metric label="Paid for, lifetime" value={formatINRExact(wallet.paid_inr)} />
          <Metric label="Given, lifetime" value={formatINRExact(wallet.granted_inr)} />
      </MetricRow>

      {/* `is_low` is the SERVER's verdict (`billing.service.LOW_BALANCE_INR`), displayed and
          never computed here: a console that decided what counts as low would eventually
          disagree with the gate that actually stops the dialling. EVERY client,
          and BOTH directions (D-551, D-577) — guarded by `tests/credit_stop_copy_test.py`. */}
      {wallet.is_low && (
        <NoticeBox
          tone="warn"
          title={`Below the low-balance line of ${formatINRExact(wallet.low_balance_threshold_inr)}`}
          info="Callers hear a short apology with no reason. A client on a trial is not stopped."
          infoLabel="the low-balance line"
        >
          At zero or below, outgoing calls are refused and the agents stop answering incoming
          ones. Record the payment and both start again.
        </NoticeBox>
      )}
    </section>
    </Panel>
  );
}

/**
 * THE LEDGER WE COULD NOT READ, said as itself — and every write withheld with it.
 *
 * Not "no entries", not "₹0", and not a form beside an empty table: crediting against a
 * ledger nobody can see removes the one check that catches a payment a colleague recorded
 * ten minutes ago, on a write that cannot be taken back.
 */
export function LedgerUnreadable() {
  return (
    <Panel>
    <NoticeBox
      tone="warn"
      title="We could not read this wallet, so nothing can be credited to it here"
    >
      <p>
        The balance is unknown, not zero. Retry above.{" "}
        <InfoTip label="Why the forms are withheld">
          The form is withheld rather than merely blank on purpose. A top-up recorded
          against a ledger nobody can see is a top-up recorded without the one check that
          catches a payment already credited, and no entry on this ledger can be taken
          back.
        </InfoTip>
      </p>
      <p className="mt-2 text-meta">
        Client blocked and this will not load? Use the top-up payments runbook.
      </p>
    </NoticeBox>
    </Panel>
  );
}

/**
 * WHICH remedy, for which mistake — named where an operator looks for it, which is after
 * the mistake. On every branch (it depends on no read), word for word, with the rule itself on the
 * closed panel and the three cases behind it: the
 * instinct on finding a wrong credit is to look for an edit or a delete, there is none
 * (`scripts/check_ledger_immutability.py`), and it carries the guarded credit-stop
 * sentence. The duplicate case belongs to the reconciliation script, because a duplicate is
 * DETECTED rather than reported — its key is a fingerprint no operator can type.
 */
export function CorrectionCard() {
  return (
    <FoldedPanel title="If a credit was wrong" subtitle="Never edit or delete. Add one opposite entry.">
      <p className="text-body text-ink-muted">
        The wrong one stays as the record.{" "}
        <InfoTip label="If a credit was wrong">
          <p>
            Entries cannot be edited or deleted. The wrong one stays as the record.
          </p>
        </InfoTip>
      </p>
      <ul className="mt-3 max-w-[80ch] space-y-3 text-body text-ink-muted">
        <li>
          <span className="font-semibold text-ink">TOO MUCH was credited.</span> Use{" "}
          <span className="font-semibold">Correct a wrong entry</span> above. The balance may go below
          zero: outgoing calls stop and their agents stop answering incoming ones until you add credit
          back.{" "}
          <Why inline>
            It cancels at most what that entry put in, sets the direction itself, and clicking twice
            corrects once.
          </Why>
        </li>
        <li>
          <span className="font-semibold text-ink">TOO LITTLE was credited.</span> Use{" "}
          <span className="font-semibold">A payment was for more than we recorded</span> above and type
          the total the bank moved. Never add the difference under a made-up reference like{" "}
          <span className="font-mono">UTR-123-part2</span>: the wallet would show two payments where the
          bank shows one.
        </li>
        <li>
          <span className="font-semibold text-ink">The same payment credited twice.</span> Ask
          engineering to run the reconciliation tool for this client.{" "}
          <Why inline>
            It finds the duplicate by the exact rows involved, checks before it changes anything, and
            deletes nothing.
          </Why>
        </li>
      </ul>
      <p className="mt-3 text-meta text-ink-muted">
        Full list: the top-up payments runbook, &ldquo;What NOT to do&rdquo;.
      </p>
    </FoldedPanel>
  );
}
