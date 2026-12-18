"use client";

import { CARD } from "@/components/console/dataTable";
import { Section } from "@/components/console/section";
import { NOTICE_BAR, NOTICE_BASE, ScrollRegion, formatINR, formatIST, formatISTDate } from "@/components/ui";

import { Why } from "@/components/why";
import { formatWhole, isVoiceTier, lotRate, type WalletLots } from "./lots";

/**
 * THE LOT QUEUE — what credit is left, at which rates, in the order it will be spent.
 *
 * ## The sentence this panel exists to make readable
 *
 * *"3,200 credits at ₹4.70 / ₹6.50, then 2,000 at ₹5.00 / ₹8.00."* Under D-547 a balance
 * is no longer one number with one price: each purchase freezes the two per-minute rates it
 * was sold at, credit is spent oldest purchase first, and a wallet can therefore hold
 * several rates at once. A screen showing only the rupee total would be arithmetically
 * right and commercially blind — a client who bought a ₹15,000 pack cannot see the cheaper
 * minute they paid for, and one who tops up small cannot see that their good rate is about
 * to run out.
 *
 * ## Oldest first, and the order is the fact
 *
 * The rows are in spend order (the server sends them that way, and `consume` walks the same
 * queue), so the first row is what the NEXT call is charged at. That is why it carries the
 * "spent first" marker rather than the newest purchase carrying a "latest" one: what a
 * client needs to know is which price is live, not which payment was most recent.
 *
 * ## Names, money and the two absences
 *
 * The column headings are the SERVER's names for the two qualities and the panel does not
 * render without them (`lots.ts`) — no client-facing surface names a vendor as a tier.
 *
 * ONE ARRAY DRIVES THE HEADINGS AND THE CELLS, and each cell picks its rate BY THE
 * HEADING'S OWN `provider` through `lotRate`. Iterating `lots.tiers` for the `<th>`s and
 * the browser constant `VOICE_TIERS` for the `<td>`s is two independently declared
 * orderings that agree by coincidence: reorder the server's tiers, or add a third, and a
 * Studio rate lands under a Clear heading with nothing failing anywhere — a wrong
 * per-minute price on the screen a client checks their bill against. A quality the server names but this browser cannot price
 * gets a heading and an EMPTY cell — an absent figure renders as absent (D-458), never as
 * the other voice's rate. `tests/credits.test.tsx` feeds a reversed tier order.
 *
 * Every
 * figure is an exact decimal string formatted from its digits by `formatINR`, credits and
 * rates alike, under the client display rule (`lib/numberDisplay.ts`).
 *
 * Two states are deliberately not rendered as an empty table. A wallet with no open lot and
 * nothing owed renders NOTHING at all — the hero above already says the balance is empty,
 * and a table of headings over no rows says it a second time in a worse register. An
 * OVERDRAWN wallet renders the notice and no table, because there is no credit left to
 * price: what a client needs there is what they owe and what clears it.
 */
export function LotsPanel({ lots }: { lots: WalletLots }) {
  const owed = /[1-9]/.test(lots.overdraft_inr);
  if (lots.lots.length === 0 && !owed) return null;

  return (
    <Section
      panel
      title="Your credit, by purchase"
      description="Each keeps its own rates. Oldest is used first."
    >
      {owed && (
        <div role="status" className={`mb-4 ${NOTICE_BASE} ${NOTICE_BAR.warn}`}>
          <p>{formatINR(lots.overdraft_inr)} owed. Your next top-up clears it first.</p>
          <Why>
            <p>
              Your calls have run {formatINR(lots.overdraft_inr)} past the credit on the
              account. Whatever is left of your next top-up opens as new credit at that
              purchase&rsquo;s rates.
            </p>
          </Why>
        </div>
      )}

      {lots.lots.length > 0 && (
        <>
          <ScrollRegion label="Your credit, purchase by purchase" className="scroll-shadow-x">
          <table className={`w-full border-collapse text-body ${CARD.table}`}>
            <caption className="sr-only">
              Your credit, in the order it will be spent — {lots.lots.length}{" "}
              {lots.lots.length === 1 ? "purchase" : "purchases"}
            </caption>
            <thead className={CARD.head}>
              <tr className="border-b border-line text-left text-meta text-ink-muted">
                <th scope="col" className="py-2 pr-3 font-medium">
                  Credit left
                </th>
                {lots.tiers.map((tier) => (
                  <th key={tier.voice_tier} scope="col" className="py-2 pr-3 text-right font-medium">
                    {tier.label}
                  </th>
                ))}
                <th scope="col" className="py-2 text-right font-medium">
                  Bought
                </th>
              </tr>
            </thead>
            <tbody className={CARD.body}>
              {lots.lots.map((lot, index) => (
                <tr key={lot.lot_id} className={`border-b border-line last:border-b-0 ${CARD.row} max-sm:px-0!`}>
                  <th scope="row" className={`py-3.5 pr-3 text-left font-medium tabular-nums text-ink ${CARD.title}`}>
                    {formatINR(lot.credits_remaining)}
                    {index === 0 && (
                      <span className="ml-2 text-meta font-normal text-ink-muted">
                        Spent first
                      </span>
                    )}
                  </th>
                  {lots.tiers.map((tier) => (
                    <td
                      key={tier.voice_tier}
                      data-label={tier.label}
                      className={`py-3.5 pr-3 text-right tabular-nums text-ink-muted ${CARD.field}`}
                    >
                      {isVoiceTier(tier.voice_tier)
                        ? `${formatINR(lotRate(lot, tier.voice_tier))}/min`
                        : null}
                    </td>
                  ))}
                  <td data-label="Bought" className={`py-3.5 text-right text-ink-muted ${CARD.field}`}>
                    <span>
                    {formatIST(lot.opened_at)}
{/* Each purchase keeps the term it was bought on (Terms 6.1): one bought
                        before expiry was switched on has none, and says so beside one that does. */}
                    <span className="block text-meta">
                      {lot.expires_at ? `Expires ${formatISTDate(lot.expires_at) ?? "—"}` : "No expiry"}
                    </span>
                    </span>
</td>
                </tr>
              ))}
            </tbody>
          </table>
          </ScrollRegion>
        </>
      )}
    </Section>
  );
}

/**
 * The runway, as a figure per voice quality (plan §0 Q7) — for a wallet that HAS credit.
 *
 * **NO OPEN LOTS, NO RUNWAY LINES.** This component answers "how long does what you have
 * last", and a wallet with nothing in it has no answer to give — "about 0 minutes on Clear"
 * beside a banner that already said the account has no credit is one fact reported twice,
 * the second time in the unit a client plans in. The hero above says it once, in the
 * register that belongs to it (day one is not an outage). The same applies to a spent-out
 * or overdrawn wallet, where every lot is closed and there is no rate left to run down.
 *
 * The condition is the LOTS, not the minutes being zero: a wallet with credit whose runway
 * the server declines to price sends `null`, which is filtered below and is a different
 * fact — "we cannot say" is not "you have none".
 *
 * One balance can no longer buy one number of minutes: the wallet holds several lots at
 * several rates and the answer depends on which voice the agent that takes the call speaks
 * with. The server sums it lot by lot at each lot's own rate — the same walk the debit
 * makes — so nothing here divides anything, which is exactly what the old
 * `minutes_left` (one balance ÷ one list rate) did and why it is not rendered any more.
 *
 * A quality the server declines to answer for prints nothing rather than a zero.
 */
export function TierRunwayLines({ lots }: { lots: WalletLots }) {
  if (lots.lots.length === 0) return null;
  const priced = lots.tiers.filter((tier) => tier.minutes_left !== null);
  if (priced.length === 0) return null;
  return (
    <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-ink-muted">
      {priced.map((tier) => (
        <span key={tier.voice_tier}>
          about{" "}
          <strong className="font-semibold tabular-nums text-ink">
            {formatWhole(tier.minutes_left ?? "")} minutes
          </strong>{" "}
          on {tier.label}
        </span>
      ))}
    </p>
  );
}
