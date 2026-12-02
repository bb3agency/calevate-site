"use client";

import { InfoTip } from "@/components/console/infoTip";
import { TEXT_ACTION } from "@/components/console/section";
import { useEffect, useMemo, useState } from "react";

import { CalendarClock, Save, TriangleAlert, Undo2 } from "lucide-react";

import { MonoValue } from "@/app/admin/ops/opsLanguage";
import { lookup } from "@/lib/lookup";
import { VOICE_TIERS, unpricedTier, type VoiceTier } from "@/lib/api/rateCard";
import { WriteFailure } from "@/app/admin/writeFailure";
import { useFormValidation } from "@/components/formValidation";
import { DatePicker } from "@/components/arc/calendar";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  ScrollRegion,
  formatINRExact,
  formatIST,
  formatWholeCount,
  formatRupeeRateExact,
} from "@/components/ui";
import { TypedConfirmation, confirmationMatches } from "@/components/typedConfirmation";
import {
  cardInstant,
  cardRefusal,
  cellVerdict,
  earliestPickableDate,
  noticeDays,
  noticeRecipients,
  pendingCards,
  rateDelta,
  rateOf,
  rowGroups,
  rungs,
  rungLabel,
  useCancelRateCard,
  useOpsRateCard,
  useRecordRateCard,
  type CartesiaVolume,
  type SpeakingRate,
  type CellDraft,
  type PendingCard,
  type RateCard,
  type RateCardCell,
  type RateCardRowGroup,
  type RateDelta,
} from "@/lib/api/opsRateCard";

/**
 * THE RATE CARD — the twelve cells in force, the cards already scheduled, and the form
 * that records the next one (D-547 for the read, D-550 for the write).
 *
 * ## What an operator is actually deciding
 *
 * Recording a rate card does not re-price anything already sold: a lot's rates were frozen
 * when the money arrived, so a new card prices only the purchases that come AFTER it
 * (`billing/list_rates.record_card`). That sentence is on the panel because it is the
 * difference between "I am about to change what everyone pays" and what is really
 * happening, and an operator who believes the first will not press the button at all.
 *
 * ## Two numbers go beside the button, and neither is guessed
 *
 * **How many clients get an email**, because "every affected client is notified" is the
 * founder's own condition on this feature and the size of that is something you learn
 * BEFORE sending it, not from the replies. It is the server's count over the prepaid book
 * (`RateCardOut.notice_recipients`) — an API that does not publish it says so rather than
 * showing a zero. **The earliest date this deployment will accept**, from
 * `earliest_effective_from`, which the server computes with the same function that refuses
 * — so the picker's floor and the write's floor cannot be two answers.
 *
 * ## Thin is shown, and it is shown as a WARNING
 *
 * The whole Clear column is under the 20% target and above cost, by the founder's own
 * decision. So this panel prints the margin of every cell, marks the thin ones amber, and
 * never disables anything because of one — `cellVerdict` has no refusal tone to give. The
 * refusals an operator CAN hit are below-cost, too-soon, already-scheduled and malformed,
 * and each arrives from the server with the server's own sentences (`cardRefusal`).
 *
 * ## A card is written WHOLE
 *
 * There is no per-cell write, here or on the wire: `card_refusals` scores a rate against
 * its voice's cost floor AND against the rung either side of it, so a one-cell PATCH could
 * only be validated against eleven cells read back from somewhere else. The form therefore
 * posts every cell it is showing, pre-filled from the card in force.
 */
export function RateCardPanel({
  access,
}: {
  access: { allowed: boolean; reason: string | null };
}) {
  const query = useOpsRateCard();
  // The generated type IS the validation now (`RateCardOut`, every field required), so the
  // read is used directly and the only remaining question is whether this deployment
  // answered at all — which is a read state, not a shape.
  const card = query.data ?? null;

  return (
    <section className="space-y-4">
      <div>
        <h3 className="text-heading text-ink">Rate card — six packs, two voices</h3>
        <p className="text-meta text-ink-muted">
          What a minute sells for on each voice, per pack.{" "}
          <InfoTip label="rate card changes">
            A new card takes effect on a date you choose at least a month out, every client on
            a wallet is emailed when you record it, and credit already bought keeps the rates
            it was bought at.
          </InfoTip>
        </p>
      </div>

      {/* A LINE, NOT A `Skeleton`. Every skeleton in this app is a `role="status"` live
          region, and this panel sits on a screen whose write receipts are also status
          regions — a second one would announce "reading the rate card" over the answer to
          the save an operator just made, and would make `getByRole("status")` ambiguous for
          anything reading the receipt. The panel is secondary; its loading state does not
          need to interrupt. */}
      {query.isLoading && <p className="text-meta text-ink-muted">Reading the rate card…</p>}

      {/* §52: no table of invented cells. A card that could not be read is said as itself —
          including the case that matters most while this is being built, which is a
          deployment whose API does not publish this read at all. */}
      {/* The server's reason and a way to read again: without them the warning below was a
          dead end that only a reload of the whole screen got past. */}
      {query.error && <ProblemNotice error={query.error} onRetry={() => void query.refetch()} />}

      {!query.isLoading && card === null && (
        <NoticeBox
          tone="warn"
          title="We could not read the rate card"
        >
          <p>
            The card in force is unaffected. No card can be recorded until this reads.{" "}
            <InfoTip label="an unread rate card">
              No rates are shown rather than guessed ones. Either this deployment&apos;s API does
              not publish <MonoValue>/v1/ops/rate-card</MonoValue> yet, or the read failed.
            </InfoTip>
          </p>
        </NoticeBox>
      )}

      {card !== null && (
        <>
          <RateCardTable card={card} />
          <ScheduledCards card={card} access={access} />
          <RecordCardSection card={card} access={access} />
        </>
      )}
    </section>
  );
}

function RateCardTable({ card }: { card: RateCard }) {
  // ONE ROW GROUP PER DISTINCT RESULT. Packs that sell and cost every voice the same are one
  // group, so a flat card reads as one Clear and one Studio row rather than the same two rows
  // once per pack. Counts and lists below are over these labelled cells.
  const groups = rowGroups(card);
  const labelled = groups.flatMap((group) =>
    group.cells.map((cell) => ({ cell, packs: packsLabel(group) })),
  );
  const thin = labelled.filter(({ cell }) => cell.below_target);
  const under = labelled.filter(({ cell }) => cell.below_floor);
  // THE COUNT AT THIS MONTH'S PACE, beside the one on the next minute. On Studio the two
  // differ by Cartesia's monthly plan fee, which only the first counts (founder, 9 Sep 2026).
  const thinAtVolume = labelled.filter(
    ({ cell }) => cell.below_target_at_volume || cell.below_floor_at_volume,
  );
  const underAtVolume = labelled.filter(({ cell }) => cell.below_floor_at_volume);
  // `cartesia_volume` is REQUIRED on the wire, and this arm is not defensive padding: an
  // API older than 9 Sep 2026 sends no such field, and the one thing this panel must never
  // do is print a "costs us" column with no volume beside it — that IS the defect. So a
  // response without it is said as itself and the table is not rendered, exactly as the
  // whole-card failure above is. `?? null` rather than a non-null assertion because the
  // generated type cannot describe an older deployment.
  const volume: CartesiaVolume | null = card.cartesia_volume ?? null;
  // `?? null` for the same reason and with the same narrowing, one block down: the field is
  // REQUIRED on the wire, and an API older than 9 Sep 2026 sends none — which the generated
  // type cannot describe. Unlike the volume it does not suppress the table: a card whose
  // Clear cost was struck at the assumed rate is still a readable card, it just cannot say
  // which rate that was.
  const speakingRate: SpeakingRate | null = card.speaking_rate ?? null;
  if (volume === null) {
    return (
      <NoticeBox
        tone="warn"
        title="This deployment did not send the Studio volume, so no cost is shown"
      >
        <p>
          The rates are unaffected; the API needs deploying.{" "}
          <InfoTip label="the missing Studio volume">
            A Studio minute is billed as a monthly subscription, so its cost depends on how many
            minutes the platform spoke. A cost without that volume would be a guess.
          </InfoTip>
        </p>
      </NoticeBox>
    );
  }
  return (
    <div className="space-y-3">
      <p className="text-meta text-ink-muted">
        {card.effective_from
          ? `The card in force was dated ${formatIST(card.effective_from)}.`
          : "No card has been dated on this deployment yet."}{" "}
        Margins are the server&apos;s own, struck against the cost each minute carries.
      </p>

      <CartesiaVolumeNotice volume={volume} />
      {speakingRate !== null ? (
        <SpeakingRateNotice rate={speakingRate} engine={card.engine} />
      ) : null}
      {card.floor_inputs ? <FloorInputsNotice inputs={card.floor_inputs} /> : null}
      {card.own_model_prompt_basis ? (
        <p className="border-l-2 border-line py-1 pl-3 text-meta text-ink-muted">
          Calls answer on our own model, so every cost floor above adds the model&apos;s cost
          per minute at {card.own_model_prompt_basis}.
        </p>
      ) : null}

      <ScrollRegion label="The rate card, by pack and voice">
        <table className="w-full min-w-[640px] text-body">
          <thead>
            <tr className="border-b border-line text-left text-meta font-medium text-ink-muted">
              <th className="py-2 pr-4 font-semibold">Pack</th>
              <th className="py-2 pr-4 font-semibold">Voice</th>
              <th className="py-2 pr-4 text-right font-semibold">Price / min</th>
              {/* TWO COST COLUMNS, and the only difference between them is Cartesia's
                  monthly plan fee: the first is what one more minute costs, the second
                  shares the fee over a whole month at this month's pace. */}
              <th className="py-2 pr-4 text-right font-semibold">
                Each extra minute
                <span className="block text-meta font-normal normal-case tracking-normal">
                  costs us
                </span>
              </th>
              <th className="py-2 pr-4 text-right font-semibold">
                Average minute
                <span className="block text-meta font-normal normal-case tracking-normal">
                  {volume.projected_call_minutes === null
                    ? "no Studio minutes yet"
                    : `at ~${formatWholeCount(volume.projected_call_minutes)} Studio min/mo`}
                </span>
              </th>
              <th className="py-2 pr-4 text-right font-semibold">Margin</th>
              <th className="py-2 pr-4 text-right font-semibold">
                Break-even
                <span className="block text-meta font-normal normal-case tracking-normal">
                  Studio min/mo
                </span>
              </th>
              <th className="py-2 font-semibold">Verdict</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {groups.map((group) =>
              group.cells.map((cell, index) => (
                <tr key={`${group.packs[0]?.pack_id ?? ""}:${cell.voice_tier}`}>
                  <td className="py-2 pr-4">
                    {index === 0 ? <PacksCell group={group} /> : null}
                  </td>
                  {/* The RUNG, not a vendor: which company speaks a rung is a setting
                      (D-688: the Clear band is chosen in the console), and this card prices
                      the rung. */}
                  <td className="py-2 pr-4 text-ink-muted">{cell.tier_label}</td>
                  <td className="py-2 pr-4 text-right tabular-nums text-ink">
                    {formatRupeeRateExact(cell.inr_per_min)}
                  </td>
                  <td className="py-2 pr-4 text-right tabular-nums text-ink-muted">
                    {formatRupeeRateExact(cell.cost_floor_inr_per_min)}
                  </td>
                  {/* A stated absence when nothing was spoken — never a zero, which would
                      read as "this voice is free". */}
                  <td
                    className={
                      "py-2 pr-4 text-right tabular-nums " +
                      (cell.below_floor_at_volume ? "font-semibold text-danger" : "text-ink-muted")
                    }
                  >
                    {cell.cost_inr_per_min_at_volume === null
                      ? "—"
                      : formatRupeeRateExact(cell.cost_inr_per_min_at_volume)}
                  </td>
                  <td className="py-2 pr-4 text-right tabular-nums text-ink">
                    {/* The SERVER's percentages, printed; never a division done here. */}
                    {cell.gross_margin_pct === null ? "—" : `${cell.gross_margin_pct}%`}
                    {cell.gross_margin_pct_at_volume !== null &&
                      cell.gross_margin_pct_at_volume !== cell.gross_margin_pct && (
                        <span
                          className={
                            "block text-meta " +
                            (cell.below_floor_at_volume
                              ? "font-semibold text-danger"
                              : "text-ink-faint")
                          }
                        >
                          {cell.gross_margin_pct_at_volume}% after the plan fee
                        </span>
                      )}
                  </td>
                  {/* Blank on Clear, which carries no monthly fee; "never" where no volume
                      rescues the rate, which is a different fact from a big number. */}
                  <td className="py-2 pr-4 text-right tabular-nums text-ink-muted">
                    {breakevenText(cell)}
                  </td>
                  <td className="py-2">
                    <CellBadge cell={cell} targetPct={card.target_gross_margin_pct} />
                  </td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </ScrollRegion>
      {groups.length < rungs(card).length ? (
        <p className="text-meta text-ink-muted">
          Packs with the same rates are shown once: every pack sells a minute at the same price,
          and the payment fee is a share of that price, so a bigger pack earns the same margin.
        </p>
      ) : null}

      {/* THE THIN SUMMARY, AS A WARNING. Amber, never red, and it blocks nothing: this is
          the card that is on sale, and a screen that presented it as broken would be
          arguing with the founder's own decision every time it loaded. */}
      {thin.length > 0 && (
        <MarginVerdict
          tone="warn"
          title={
            thinAtVolume.length > thin.length
              ? `${thinAtVolume.length} of ${labelled.length} rungs earn less than ` +
                `${card.target_gross_margin_pct}% at this month's pace ` +
                `(${thin.length} on each extra minute)`
              : `${thin.length} of ${labelled.length} rungs earn less than ${card.target_gross_margin_pct}%`
          }
        >
          <p className="mt-1">
            Every one of them still covers what each extra minute costs, so the card can be
            recorded and is what we sell today. Read the numbers before you commit a new card —
            a thinner rung is a decision, not a fault, and nothing here is blocked by it.
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {thin.map(({ cell, packs }) => (
              <li key={`${packs}:${cell.voice_tier}`}>
                {packs} on {cell.tier_label}:{" "}
                {cell.gross_margin_pct === null ? "no margin struck" : `${cell.gross_margin_pct}%`}{" "}
                at {formatRupeeRateExact(cell.inr_per_min)}/min against{" "}
                {formatRupeeRateExact(cell.cost_floor_inr_per_min)}/min of cost.
              </li>
            ))}
          </ul>
        </MarginVerdict>
      )}

      {/* LOSING MONEY AT THIS MONTH'S PACE. These rungs cover each extra minute (so the
          server will record the card) and still do not cover Cartesia's monthly plan fee at
          the volume this month is running at. Amber and not red: the answer is usually more
          Studio minutes rather than a higher price. */}
      {underAtVolume.length > 0 && (
        <MarginVerdict
          tone="warn"
          title={
            `${underAtVolume.length} ` +
            `${underAtVolume.length === 1 ? "rung loses" : "rungs lose"} money ` +
            `at this month's pace once the plan fee is shared out`
          }
        >
          <p className="mt-1">
            Nothing is blocked: each covers what an extra minute costs, not yet the monthly
            plan fee. The break-even column shows the Studio minutes a month it needs.
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {underAtVolume.map(({ cell, packs }) => (
              <li key={`${packs}:${cell.voice_tier}`}>
                {packs} on {cell.tier_label}:{" "}
                {formatRupeeRateExact(cell.inr_per_min)}/min against{" "}
                {cell.cost_inr_per_min_at_volume === null
                  ? "an unstated cost"
                  : `${formatRupeeRateExact(cell.cost_inr_per_min_at_volume)}/min on average`}
                {cell.breakeven_call_minutes === null
                  ? " — no volume makes this rung profitable"
                  : `, break-even ${formatWholeCount(cell.breakeven_call_minutes)} Studio min/mo`}
                .
              </li>
            ))}
          </ul>
        </MarginVerdict>
      )}

      {/* Below COST is the other thing entirely, and the server refuses the write. Shown
          here because a card already in this state must not first be discovered by a failed
          save three screens later. */}
      {under.length > 0 && (
        <MarginVerdict tone="stop" title="Some rungs sell a minute for less than it costs">
          <p className="mt-1">
            The server refuses to record a card in this state, so the form below will not
            save until these rungs are raised above what their minute costs.
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {under.map(({ cell, packs }) => (
              <li key={`${packs}:${cell.voice_tier}`}>
                {packs} on {rungLabel(cell.voice_tier)}:{" "}
                {formatRupeeRateExact(cell.inr_per_min)}/min against{" "}
                {formatRupeeRateExact(cell.cost_floor_inr_per_min)}/min of cost.
              </li>
            ))}
          </ul>
        </MarginVerdict>
      )}
    </div>
  );
}

/** How a row group names its packs: one pack by amount and id, several by their range. */
function packsLabel(group: RateCardRowGroup): string {
  const first = group.packs[0];
  const last = group.packs[group.packs.length - 1];
  if (first === undefined || last === undefined) return "";
  if (group.packs.length === 1) return `${formatINRExact(first.amount_inr)} ${first.pack_id}`;
  return (
    `${formatINRExact(first.amount_inr)}–${formatINRExact(last.amount_inr)} ` +
    `(${group.packs.length} packs)`
  );
}

function PacksCell({ group }: { group: RateCardRowGroup }) {
  const first = group.packs[0];
  const last = group.packs[group.packs.length - 1];
  if (first === undefined || last === undefined) return null;
  if (group.packs.length === 1) {
    return (
      <>
        <span className="font-medium text-ink">{formatINRExact(first.amount_inr)}</span>{" "}
        <MonoValue className="text-ink-muted">{first.pack_id}</MonoValue>
      </>
    );
  }
  return (
    <>
      <span className="font-medium text-ink">
        {formatINRExact(first.amount_inr)}–{formatINRExact(last.amount_inr)}
      </span>
      <span className="block text-meta text-ink-muted">
        {group.packs.length} packs: {group.packs.map((pack) => pack.pack_id).join(", ")}
      </span>
    </>
  );
}

/**
 * **WHAT THE STUDIO COLUMNS ARE STRUCK AT.**
 *
 * Studio's voice is Cartesia on a monthly plan: a fixed fee for an allotment of characters,
 * then a price per character past it. So a Studio minute has two costs worth showing — one
 * more minute (the per-minute legs plus the overage), and the average minute once the fee is
 * shared out — and the second depends on how many minutes the month runs. This block says
 * what the month has run, how it is projected to a whole month, what the plan bills for it
 * and whether that bill is a recorded invoice or the list price. Every figure is the
 * SERVER's; no rupee is divided in the browser.
 */
function CartesiaVolumeNotice({ volume }: { volume: CartesiaVolume }) {
  const fxIsFallback = volume.fx_as_of === null;
  return (
    <div className="space-y-2 border-l-2 border-line py-1 pl-3 text-meta">
      <p className="text-ink">
        <span className="font-semibold">Studio&apos;s voice (Cartesia) is a monthly plan</span>,
        so its cost per minute depends on how many Studio minutes all clients use. So far this
        month:{" "}
        <span className="font-semibold tabular-nums">
          {formatWholeCount(volume.measured_call_minutes)}
        </span>{" "}
        Studio minutes ({formatWholeCount(volume.measured_characters)} characters) in{" "}
        {volume.month_days_elapsed} of {volume.month_days} days.{" "}
        {volume.projected_call_minutes === null ? (
          <>
            Nothing was spoken, so there is no average minute to state — the plan is still
            owed.
          </>
        ) : (
          <>
            At that pace the month comes to about{" "}
            <span className="font-semibold tabular-nums">
              {formatWholeCount(volume.projected_call_minutes)}
            </span>{" "}
            minutes, and the <MonoValue>{volume.plan_id ?? "—"}</MonoValue> plan bills{" "}
            <span className="font-semibold tabular-nums">
              {volume.plan_bill_inr === null ? "—" : formatINRExact(volume.plan_bill_inr)}
            </span>{" "}
            for it, so an average Studio minute costs{" "}
            <span className="font-semibold tabular-nums">
              {volume.cost_inr_per_min === null
                ? "—"
                : formatRupeeRateExact(volume.cost_inr_per_min)}
            </span>{" "}
            before the payment fee.
          </>
        )}
      </p>
      {volume.plan_bill_attested ? (
        <p className="text-ink-faint">The plan bill is the invoice recorded for this month.</p>
      ) : (
        <p className="font-medium text-warn">
          The plan bill is Cartesia&apos;s list price, not a recorded invoice: any GST or card
          currency charge is not in it. Record this month&apos;s invoice under Voice plan fee.
        </p>
      )}

      {/* THE FX PROVENANCE, ON THE FACE OF THE SCREEN. Cartesia bills in dollars and the
          figures convert at the live published rate (founder, 9 Sep 2026). A figure quietly
          struck at an operator's typed fallback is the same "best case as fact" defect,
          so WHICH rate and how old it is are stated, never implied. */}
      <p className={fxIsFallback ? "font-medium text-warn" : "text-ink-faint"}>
        Converted at <span className="tabular-nums">{formatRupeeRateExact(volume.fx_usd_inr)}</span>{" "}
        to the dollar
        {fxIsFallback ? (
          <>
            {" "}
            — the <MonoValue>{volume.fx_source}</MonoValue> fallback, because no published
            rate is current. These figures are as old as that setting.
          </>
        ) : (
          <>
            {" "}
            (<MonoValue>{volume.fx_source}</MonoValue>, published {volume.fx_as_of}).
          </>
        )}
      </p>

      <p className="text-ink-muted">
        Once the plan&apos;s characters are used up, one more Studio minute costs{" "}
        <span className="tabular-nums">{formatRupeeRateExact(volume.floor_inr_per_min)}</span>,
        falling to{" "}
        <span className="tabular-nums">
          {formatRupeeRateExact(volume.best_marginal_cost_inr_per_min)}
        </span>{" "}
        once volume passes {formatWholeCount(volume.plan_crossover_call_minutes)} min/mo and the{" "}
        {/* THE PLAN NAME IS READ, NOT TYPED: `plans` arrives in fee order, so the last is
            the one that wins at high volume. */}
        <MonoValue>{volume.plans[volume.plans.length - 1]?.plan_id ?? "—"}</MonoValue> plan
        becomes the cheaper one (both before the payment fee). A card is refused below{" "}
        <span className="tabular-nums">{formatRupeeRateExact(volume.refusal_floor_inr_per_min)}</span>
        {volume.refusal_floor_frozen ? (
          <>
            , which is deliberately frozen at {formatRupeeRateExact(volume.refusal_usd_inr)} to
            the dollar so a currency tick can never make the card that is on sale
            un-recordable.
          </>
        ) : (
          <> plus the payment fee: the same live figure.</>
        )}
      </p>

      <ScrollRegion label="What a Studio minute costs at each monthly volume">
        <table className="w-full min-w-[420px] text-meta">
          <thead>
            <tr className="border-b border-line text-left text-meta font-medium text-ink-muted">
              <th className="py-1 pr-4 font-semibold">Studio min/mo</th>
              <th className="py-1 pr-4 font-semibold">Cheapest plan</th>
              <th className="py-1 text-right font-semibold">Average minute costs us</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {volume.ladder.map((point: CartesiaVolume["ladder"][number]) => (
              <tr key={point.call_minutes}>
                <td className="py-1 pr-4 tabular-nums text-ink-muted">
                  {formatWholeCount(point.call_minutes)}
                </td>
                <td className="py-1 pr-4 text-ink-muted">
                  <MonoValue>{point.plan_id}</MonoValue>
                </td>
                <td className="py-1 text-right tabular-nums text-ink">
                  {formatRupeeRateExact(point.cost_inr_per_min)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollRegion>

      <p className="text-ink-muted">
        Each volume is modelled at {volume.modelled_chars_per_call_minute} characters a
        call-minute ({volume.modelled_chars_basis}), before the payment fee. The figures above
        the table use the characters our meter counted this month instead.
      </p>
    </div>
  );
}

/**
 * **WHAT THE SPEAKING RATE PRICES (D-557).**
 *
 * How many characters an agent speaks in a call-minute turns a per-character voice price into
 * a per-minute cost. On ThinnestAI that is Studio's Cartesia characters only — a Clear minute
 * is ThinnestAI's band price per minute, whatever the agent says — so the block says that
 * rather than the base engine's per-character Clear floor. On the engines that run on our own
 * keys it prices both voices, and the floor already moves with it.
 *
 * The rendered arm is `null`-guarded for `CartesiaVolumeNotice`'s reason: an API older than
 * 9 Sep 2026 sends no such field, and the generated type cannot describe an older deployment.
 */
/** The engines whose calls run on our own provider keys (`calevate_shared.config`). */
const OWN_KEY_ENGINES: ReadonlySet<string> = new Set(["bolna", "pipecat"]);

function SpeakingRateNotice({ rate, engine }: { rate: SpeakingRate; engine: string }) {
  const measured = rate.measured ? (
    <>
      Measured across <span className="font-semibold tabular-nums">{rate.calls}</span> calls (
      {rate.window}): <MonoValue>{rate.chars_per_call_minute}</MonoValue> characters a
      call-minute
    </>
  ) : (
    <>
      Nobody has measured it yet — {rate.calls} of {rate.minimum_calls} calls with a
      transcript — so the costs use the blueprint&apos;s assumed{" "}
      <MonoValue>{rate.chars_per_call_minute}</MonoValue> characters a call-minute
    </>
  );
  if (engine === "thinnest") {
    return (
      <div className="space-y-2 border-l-2 border-line py-1 pl-3 text-meta">
        <p className="text-ink">
          <span className="font-semibold">
            How much an agent talks sets what Studio&apos;s voice costs a minute
          </span>
          . {measured}. A Clear minute is ThinnestAI&apos;s price per minute, so it does not
          depend on this.
        </p>
      </div>
    );
  }
  if (OWN_KEY_ENGINES.has(engine)) {
    return (
      <div className="space-y-2 border-l-2 border-line py-1 pl-3 text-meta">
        <p className="text-ink">
          <span className="font-semibold">
            How much an agent talks sets what both voices cost a minute
          </span>
          . {measured}.
        </p>
      </div>
    );
  }
  return (
    <div className="space-y-2 border-l-2 border-line py-1 pl-3 text-meta">
      <p className="text-ink">
        <span className="font-semibold">
          Clear is priced per character, so its cost per minute depends on how much the agent
          talks
        </span>
        . {measured}
        {rate.measured ? (
          <>
            , which puts a Clear minute at{" "}
            <span className="font-semibold tabular-nums">
              {formatRupeeRateExact(rate.cost_floor_inr_per_min)}
            </span>
            .
          </>
        ) : (
          <>.</>
        )}
      </p>
      <p className="text-ink-muted">
        {/* THE FROZEN BOUND, NAMED. It is what a save is refused below, and it does not move
            with the measurement — a veto that did would refuse tomorrow the card it accepted
            today, because twenty more calls were answered. */}
        A card is refused below{" "}
        <span className="tabular-nums">{formatRupeeRateExact(rate.refusal_floor_inr_per_min)}</span> a
        minute, which stays where it is whatever the measurement says.{" "}
        {rate.floor_above_refusal ? (
          <span className="font-semibold text-danger">
            The measured cost is ABOVE that bound: some rungs may be under water and still
            recordable. That is a pricing decision, not a screen problem.
          </span>
        ) : null}
      </p>
    </div>
  );
}

/** The subject words of `billing/cost_attestations`, as an operator reads them. */
const UNATTESTED_LABELS: Record<string, string> = {
  thinnest_topup_fee: "the voice platform's wallet top-up fee",
  razorpay_topup_fee: "the payment gateway's fee on a client's top-up",
};

/**
 * What every cell's cost floor is struck at on an engine priced by attested minute (D-840):
 * the fleet's speaking rate, the dollar, and the two attested fees. A fee nobody recorded is
 * left out of the floor, so the margins above read better than they are by that fee.
 */
function FloorInputsNotice({ inputs }: { inputs: RateCard["floor_inputs"] }) {
  return (
    <div className="space-y-1 border-l-2 border-line py-1 pl-3 text-meta">
      <p className="text-ink">
        Cost floors are struck at <MonoValue>{inputs.chars_per_call_minute}</MonoValue>{" "}
        characters a call-minute ({inputs.speaking_rate_basis}) and ₹
        <MonoValue>{inputs.usd_inr}</MonoValue> to the dollar ({inputs.usd_inr_source}), with
        the wallet top-up fee at{" "}
        {inputs.wallet_fee_percent === null ? "—" : `${inputs.wallet_fee_percent}%`} and the
        payment gateway&apos;s fee at{" "}
        {inputs.gateway_fee_percent === null ? "—" : `${inputs.gateway_fee_percent}%`} of the
        minute&apos;s price.
      </p>
      {inputs.unattested.length > 0 ? (
        <p className="font-semibold text-warn">
          Not recorded, so left out of every floor:{" "}
          {inputs.unattested.map((subject) => lookup(UNATTESTED_LABELS, subject) ?? subject).join(", ")}
          . Record it under Per-minute rates.
        </p>
      ) : null}
    </div>
  );
}

function CellBadge({ cell, targetPct }: { cell: RateCardCell; targetPct: string }) {
  const verdict = cellVerdict(cell, targetPct);
  return (
    <span
      className={
        verdict.tone === "thin"
          ? "inline-flex items-center gap-1 text-meta font-medium text-warn"
          : "inline-flex items-center gap-1 text-meta font-medium text-ink-faint"
      }
      title={verdict.sentence}
    >
      {verdict.tone === "thin" && <TriangleAlert aria-hidden className="h-3.5 w-3.5" />}
      {verdict.label}
    </span>
  );
}

/* -- the cards already scheduled, and the one act that can take one back -------------- */

/**
 * CARDS RECORDED WHOSE DATE HAS NOT ARRIVED.
 *
 * `pending` is the ordinary empty case, and an empty list is stated rather than left blank:
 * "nothing is scheduled" is a fact an operator checks before recording, and a blank space
 * answers it only by implication.
 *
 * WITHDRAWING IS THE COMPENSATING ENTRY, NOT A DELETE. Rate history is append-only, so the
 * API records the withdrawal as its own row and both facts stay readable — which is why
 * the button says Withdraw and the copy says the card stays in the history.
 */
function ScheduledCards({
  card,
  access,
}: {
  card: RateCard;
  access: { allowed: boolean; reason: string | null };
}) {
  const scheduled = pendingCards(card);
  return (
    <section className="space-y-2 border-t border-line pt-3">
      <h4 className="text-body font-semibold text-ink">
        Scheduled changes
      </h4>
      {scheduled.length === 0 ? (
        <p className="text-meta text-ink-muted">
          Nothing is scheduled. The card above is what every new purchase is priced at, and
          will stay so until a card recorded below takes effect.
        </p>
      ) : (
        <ul className="divide-y divide-line border-y border-line">
          {scheduled.map((pending) => (
            <li key={pending.effective_from}>
              <ScheduledCard pending={pending} inForce={card} access={access} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ScheduledCard({
  pending,
  inForce,
  access,
}: {
  pending: PendingCard;
  inForce: RateCard;
  access: { allowed: boolean; reason: string | null };
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="py-3.5 sm:px-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="text-body text-ink">
          <CalendarClock aria-hidden className="mr-1 inline h-3.5 w-3.5" />
          Starts {formatIST(pending.effective_from)}
        </p>
        {access.allowed && !open && (
          <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setOpen(true)}>
            <Undo2 aria-hidden className="h-3.5 w-3.5" />
            Withdraw
          </button>
        )}
      </div>

      <ul className="mt-2 space-y-1 text-meta text-ink-muted">
        {pending.cells.map((cell) => {
          const before = rateOf(inForce, cell.pack_id, cell.voice_tier);
          return (
            <li key={`${cell.pack_id}:${cell.voice_tier}`}>
              {cell.pack_id} on {cell.tier_label}:{" "}
              {formatRupeeRateExact(cell.inr_per_min)}/min{" "}
              {before !== null && <DeltaNote delta={rateDelta(before, cell.inr_per_min)} />}
            </li>
          );
        })}
      </ul>

      {open && <WithdrawForm pending={pending} onDone={() => setOpen(false)} />}
    </div>
  );
}

function WithdrawForm({ pending, onDone }: { pending: PendingCard; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState("");
  const withdraw = useCancelRateCard();
  const withdrawFeedback = useActionFeedback(withdraw, {
    errorDisplay: "inline",
    successToast: "Rate card withdrawn",
  });
  // Closed from the outcome, not a per-call `onSuccess`: only `run` raises the toast from
  // its own promise, which still settles after this form has unmounted.
  useEffect(() => {
    if (withdrawFeedback.status === "success") onDone();
  }, [withdrawFeedback.status, onDone]);
  const valid = useFormValidation();
  const word = "WITHDRAW";
  const ready = confirmationMatches(confirm, word, "exact");
  // The earliest date is not part of a withdrawal's refusals, so nothing is passed for it.
  const refusal = cardRefusal(withdraw.error, null);

  return (
    <form
      className="mt-3 space-y-3 border-t border-line pt-3"
      noValidate
      onSubmit={valid.onSubmit(() => {
        if (!ready || withdraw.isPending) return;
        withdrawFeedback.run(
          // THE SERVER'S OWN INSTANT, ECHOED. Re-deriving it here would be a second
          // spelling of one fact, and the step-up header is built from this string.
          { effectiveFrom: pending.effective_from, reason: reason.trim() },
        );
      })}
    >
      {refusal ? (
        <CardRefusalNotice refusal={refusal} />
      ) : (
        withdraw.error && <WriteFailure error={withdraw.error} actionLabel="Withdraw" />
      )}

      <label className="block">
        <span className={FIELD_LABEL}>Why are you withdrawing it?</span>
        <input
          {...valid.field("withdrawReason", "Say why this card is being withdrawn.")}
          required
          minLength={3}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="e.g. superseded by the October card"
          className={FIELD}
        />
        {valid.error("withdrawReason")}
        <span className={FIELD_HINT}>
          Saved with the withdrawal. The card itself stays in the history (nothing is
          deleted), so both remain readable later.
        </span>
      </label>

      <TypedConfirmation
        match="exact"
        id={`withdraw-card-${pending.effective_from}`}
        phrase={word}
        value={confirm}
        onChange={setConfirm}
        hint="Clients who were told about this change are not told again automatically. If it has already been announced, tell them yourself."
      />

      <div className="flex gap-2">
        <ActionButton
          type="submit"
          variant="primary-sm"
          disabled={!ready}
          status={withdrawFeedback.status}
          pendingLabel="Withdrawing…"
          successLabel="Withdrawn"
        >
          <Undo2 aria-hidden className="h-3.5 w-3.5" />
          Withdraw
        </ActionButton>
        <button type="button" className={SECONDARY_BUTTON_SM} onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/* -- recording the next card ---------------------------------------------------------- */

/** The distinct voices this card carries, in the order the server sent them. */
function voicesOf(card: RateCard): RateCardCell[] {
  const seen: RateCardCell[] = [];
  for (const cell of card.cells) {
    if (!seen.some((held) => held.voice_tier === cell.voice_tier)) seen.push(cell);
  }
  return seen;
}

/**
 * The break-even column for one cell — EXHAUSTIVE over the rungs, never a ternary.
 *
 * NEVER `cell.voice_tier !== "studio" ? "" : …`: `voice_tier` is a plain `string` on the
 * wire (`RateCardCellOut`), so that shape is total over every string there is and a third
 * rung renders BLANK under a column headed "break-even" — which reads as "this rung's cost
 * does not move with volume", a claim about a vendor's pricing model made by a comparison
 * that never looked at the vendor. `unpricedTier` is the `never` arm below, the same fix as
 * the per-rung accessors in `lib/api/rateCard.ts`: a rung this build cannot describe says
 * so rather than resolving to one of the two it knows.
 */
export function breakevenText(cell: RateCardCell): string {
  const tier = cell.voice_tier;
  if (!isVoiceTier(tier)) return "unknown rung";
  switch (tier) {
    // Clear carries no monthly fee, so there is nothing to break even against.
    case "clear":
      return "";
    // Studio is a monthly subscription with an included allotment, so its per-minute cost
    // IS a function of volume. `null` means no volume rescues the rate — a different fact
    // from a big number, and said as itself.
    case "studio":
      return cell.breakeven_call_minutes === null
        ? "never"
        : formatWholeCount(cell.breakeven_call_minutes);
    default:
      return unpricedTier(tier);
  }
}

/**
 * Is this wire string one of the rungs this build prices?
 *
 * The guard is what lets the switch above be exhaustive without THROWING on a value that
 * merely arrived from a newer server: `unpricedTier` raises, which is right for an
 * accessor that would otherwise return a wrong price, and wrong inside a render that would
 * take the whole ops screen down with it. So an unknown rung fails VISIBLE in its own cell
 * and the `never` arm stays as the compile-time half.
 */
function isVoiceTier(value: string): value is VoiceTier {
  return (VOICE_TIERS as readonly string[]).includes(value);
}

/** The draft's key for one cell. One spelling, so the grid and the POST cannot disagree. */
function cellKey(packId: string, voiceTier: string): string {
  return `${packId} ${voiceTier}`;
}

/**
 * One margin verdict about the card in force: its title on one line and the server's
 * figures under it, ruled on the left in its tone. Not a `NoticeBox`: three tinted boxes
 * under a table read as three failures, and only one of these (the refusal) is one.
 */
function MarginVerdict({
  tone,
  title,
  children,
}: {
  tone: "warn" | "stop";
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className={`border-l-2 py-1 pl-3 text-meta text-ink-muted ${tone === "stop" ? "border-danger" : "border-warn"}`}
    >
      <p className={`flex items-start gap-1.5 font-medium ${tone === "stop" ? "text-danger" : "text-ink"}`}>
        <TriangleAlert aria-hidden className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${tone === "stop" ? "text-danger" : "text-warn"}`} />
        <span>{title}</span>
      </p>
      {children}
    </div>
  );
}

function RecordCardSection({
  card,
  access,
}: {
  card: RateCard;
  access: { allowed: boolean; reason: string | null };
}) {
  const [open, setOpen] = useState(false);
  if (!access.allowed) {
    return (
      <p className="border-t border-line pt-3 text-meta text-ink-muted">
        {access.reason ?? "Your admin account cannot change platform configuration."}
      </p>
    );
  }
  return (
    <section className="space-y-2 border-t border-line pt-3">
      {open ? (
        <RecordCardForm card={card} onDone={() => setOpen(false)} />
      ) : (
        <button type="button" className={TEXT_ACTION} aria-expanded={false} onClick={() => setOpen(true)}>
          Record a new card
        </button>
      )}
    </section>
  );
}

/**
 * THE FORM. Twelve boxes, a date, a reason and a typed confirmation.
 *
 * The boxes are `type="text"` with `inputMode="decimal"` and NOT `type="number"`: a number
 * input hands JavaScript a float, and the API refuses a JSON number outright with a
 * sentence saying why ("a JSON number is a binary float and cannot hold a rupee amount").
 * What the operator typed is what is sent, character for character.
 *
 * The date is a DAY, sent as midnight IST with the offset written in — see `cardInstant`,
 * which also explains why the step-up header cannot be built from `toISOString()`.
 */
function RecordCardForm({ card, onDone }: { card: RateCard; onDone: () => void }) {
  const voices = voicesOf(card);
  const [draft, setDraft] = useState<Record<string, string>>(() => {
    const seeded: Record<string, string> = {};
    // PRE-FILLED FROM THE CARD IN FORCE, so the act is "change these two rungs" rather than
    // "retype twelve figures" — the second is where a transcription error enters money.
    for (const cell of card.cells) seeded[cellKey(cell.pack_id, cell.voice_tier)] = cell.inr_per_min;
    return seeded;
  });
  const [day, setDay] = useState("");
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState("");

  const save = useRecordRateCard();
  const saveFeedback = useActionFeedback(save, {
    errorDisplay: "inline",
    successToast: "Rate card recorded",
  });
  // Closed from the outcome, as the withdraw form is.
  useEffect(() => {
    if (saveFeedback.status === "success") onDone();
  }, [saveFeedback.status, onDone]);
  const valid = useFormValidation();
  const word = "RECORD";
  const ready = confirmationMatches(confirm, word, "exact");

  const earliestDay = earliestPickableDate(card.earliest_effective_from);
  const days = noticeDays(card);
  const recipients = noticeRecipients(card);
  const refusal = cardRefusal(save.error, earliestDay);
  const [dayMissing, setDayMissing] = useState(false);

  const cells: CellDraft[] = useMemo(
    () =>
      card.cells.map((cell) => ({
        pack_id: cell.pack_id,
        voice_tier: cell.voice_tier,
        inr_per_min: (draft[cellKey(cell.pack_id, cell.voice_tier)] ?? "").trim(),
      })),
    [card.cells, draft],
  );

  const submit = valid.onSubmit(() => {
    if (!ready || save.isPending) return;
    // Null for a day the parser could not read: nothing is sent for an instant nobody picked.
    const effectiveFrom = cardInstant(day);
    if (effectiveFrom === null) return;
    saveFeedback.run({ effectiveFrom, reason: reason.trim(), cells });
  });

  return (
    <form
      className="space-y-3"
      noValidate
      onSubmit={(event) => {
        // The picker is a button, not a constrained input, so its "required" is said here,
        // beside the other refusals rather than after them.
        if (!day) setDayMissing(true);
        submit(event);
      }}
    >
      {refusal ? (
        <CardRefusalNotice refusal={refusal} />
      ) : (
        save.error && <WriteFailure error={save.error} actionLabel="Record card" />
      )}

      <ScrollRegion label="The new rate card, by pack and voice">
        <table className="w-full min-w-[560px] text-body">
          <caption className="sr-only">
            The rate to sell a minute at, for every pack on every voice. Each box shows how
            it compares with the card in force.
          </caption>
          <thead>
            <tr className="border-b border-line text-left text-meta font-medium text-ink-muted">
              <th scope="col" className="py-2 pr-4 font-semibold">
                Pack
              </th>
              {voices.map((voice) => (
                <th key={voice.voice_tier} scope="col" className="py-2 pr-4 font-semibold">
                  {voice.tier_label} — ₹/min
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rungs(card).map((rung) => (
              <tr key={rung.pack_id}>
                <th scope="row" className="py-2 pr-4 text-left font-normal">
                  <span className="font-medium text-ink">{formatINRExact(rung.amount_inr)}</span>{" "}
                  <MonoValue className="text-ink-muted">{rung.pack_id}</MonoValue>
                </th>
                {voices.map((voice) => {
                  const key = cellKey(rung.pack_id, voice.voice_tier);
                  const before = rateOf(card, rung.pack_id, voice.voice_tier);
                  const typed = draft[key] ?? "";
                  return (
                    <td key={voice.voice_tier} className="py-2 pr-4">
                      <input
                        {...valid.field(
                          key,
                          `Enter the rate for the ${rung.pack_id} pack on the ${voice.tier_label} voice.`,
                        )}
                        // The label is built from the two facts that identify the cell, so
                        // a screen reader hears which pack and which voice it is on — a
                        // grid of twelve identically-named boxes is unusable otherwise.
                        aria-label={`Rupees per minute, ${rung.pack_id} pack on ${voice.tier_label}`}
                        required
                        value={typed}
                        onChange={(e) => setDraft((held) => ({ ...held, [key]: e.target.value }))}
                        // `text`, never `number`: money reaches the server as the exact
                        // string that was typed (hard rule 7).
                        inputMode="decimal"
                        className={`${FIELD} font-mono`}
                      />
                      {valid.error(key)}
                      {before !== null && (
                        <span className="mt-1 block text-meta">
                          <DeltaNote delta={rateDelta(before, typed)} />
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollRegion>

      <DatePicker
        label="The day the new rates start (IST)"
        value={day || null}
        min={earliestDay ?? undefined}
        error={dayMissing ? "Pick the day these rates start." : null}
        onChange={(picked) => {
          setDay(picked ?? "");
          setDayMissing(false);
        }}
        hint={
          earliestDay === null
            ? "Clients are given notice before their rates move, so a card cannot start immediately. The server refuses a date that is too soon."
            : `Clients are given ${
                days === null ? "notice" : `${days} days' notice`
              } before their rates move, so the earliest day this deployment accepts is ${earliestDay}. Rates start at midnight IST on the day you pick.`
        }
      />

      <label className="block">
        <span className={FIELD_LABEL}>Why are these rates changing?</span>
        <input
          {...valid.field("reason", "Say why the rates are changing.")}
          required
          minLength={3}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="e.g. Cartesia raised its per-character price in September"
          className={FIELD}
        />
        {valid.error("reason")}
        <span className={FIELD_HINT}>
          Saved on the card, so whoever reads these rates next year knows what they were
          answering.
        </span>
      </label>

      {/* THE SIZE OF WHAT IS ABOUT TO BE SENT, before it is sent. The founder's condition on
          this whole feature is that every affected client is told; this is where an
          operator learns how many that is, rather than from the replies. */}
      <NoticeBox
        tone="warn"
        title={
          recipients === null
            ? "We do not know how many clients would be emailed"
            : `${recipients} client${
                recipients === 1 ? "" : "s"
              } will be emailed as soon as you record this`
        }
      >
        <p className="mt-1">
          {recipients === null
            ? "This deployment's API did not say how many clients are on a wallet, so no number is shown rather than a guessed one. Every client the new rates would price is still emailed when the card is recorded."
            : "Everyone on a wallet is told the new rates and the day they start, as soon as the card is recorded. Not on the day itself."}
        </p>
        <p>
          Credit already bought is not repriced. This card prices purchases from the day you
          pick.
        </p>
      </NoticeBox>

      <TypedConfirmation
        match="exact"
        id="record-rate-card"
        phrase={word}
        value={confirm}
        onChange={setConfirm}
        hint="Rate history is append-only. A recorded card can be withdrawn before its date, but it cannot be edited, and the email goes out straight away."
      />

      <div className="flex gap-2">
        <ActionButton
          type="submit"
          variant="primary-sm"
          disabled={!ready}
          status={saveFeedback.status}
          pendingLabel="Recording…"
          successLabel="Recorded"
        >
          <Save aria-hidden className="h-3.5 w-3.5" />
          Record card
        </ActionButton>
        <button type="button" className={SECONDARY_BUTTON_SM} onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/**
 * The refusal, in the server's sentences under this console's advice.
 *
 * `role="alert"`, like every other refusal on these screens: it interrupts an operator
 * mid-task and the words after "nothing was saved" are the ones they act on.
 */
function CardRefusalNotice({
  refusal,
}: {
  refusal: { code: string; title: string; advice: string; sentences: string[] };
}) {
  return (
    <div role="alert">
      <NoticeBox
        tone="stop"
        title={refusal.title}
      >
        <p className="mt-1">{refusal.advice}</p>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {refusal.sentences.map((sentence) => (
            <li key={sentence}>{sentence}</li>
          ))}
        </ul>
      </NoticeBox>
    </div>
  );
}

/**
 * How far one rate moved, in rupees and as a percentage — or nothing at all.
 *
 * NOTHING, deliberately, while a box is empty or half-typed: "unchanged" and "we cannot
 * tell yet" are different statements, and the first would be a claim about a value nobody
 * has finished typing. The arrow is decoration beside the words and is hidden from
 * assistive technology, which reads "up 10.00%" rather than a glyph.
 */
function DeltaNote({ delta }: { delta: RateDelta | null }) {
  if (delta === null) return null;
  if (delta.direction === "same") return <span className="text-ink-muted">unchanged</span>;
  const up = delta.direction === "up";
  return (
    <span className={up ? "text-warn" : "text-ink-muted"}>
      <span aria-hidden>{up ? "↑" : "↓"}</span> {up ? "up" : "down"}{" "}
      {formatRupeeRateExact(delta.amount)}
      {delta.percent === null ? "" : ` (${delta.percent}%)`}
    </span>
  );
}
