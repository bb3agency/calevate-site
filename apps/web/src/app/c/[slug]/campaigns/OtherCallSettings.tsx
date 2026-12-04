"use client";

/**
 * OTHER CALL SETTINGS (founder, 15 Nov 2026: "the only important information is the timings
 * for calls, failed calls - repeat at the same time next day till successfully called"):
 *
 * - When to call: the hours of the day and the days of the week it may call (inside the
 *   platform's 09:00-21:00 IST). Until the owner changes them they are the business's own from
 *   Leads & hours, and saving them unchanged keeps following those (null on the wire); and
 *   optionally a day and time to start (the existing Start later).
 * - If nobody answers: the retries as they are until one is picked; a try a day, on up to
 *   as many days as the console's most tries (`GET /v1/campaigns/limits`), while a day's gap is
 *   one of the gaps it allows, so this is the existing policy
 *   `max_attempts = days, gaps = [1440] * (days - 1)`. Unending retries are not offered: calling
 *   someone who never answers every day forever is the repeated-call pattern TRAI's rules exist for.
 * - Calls at once, held to the account's call lines; the number it calls from (a draft's
 *   choice, since the compliance gate passed on it at launch); and the kind of call the
 *   campaign's own choices make it (D-943), said rather than chosen.
 */

import Link from "next/link";
import { useEffect, useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { CHOICE_CARD, CHOICE_OFF, CHOICE_ON } from "@/components/console/choiceCard";
import { TEXT_ACTION } from "@/components/console/section";
import { FIELD, ProblemNotice, formatPhone } from "@/components/ui";
import { Why } from "@/components/why";
import { useMyCallLines } from "@/lib/api/callLines";
import {
  useCampaignLimits,
  useCampaignNumbers,
  useUpdateCampaign,
  type CampaignProgress,
} from "@/lib/api/campaigns";
import { useCampaignPurpose } from "@/lib/api/compliancePack";
import { useClientRealm } from "@/lib/api/session";

import { AtOnceHint } from "./CampaignSettings";
import { campaignNumbers, describeRetry } from "./NewCampaignSteps";
import { clampConcurrency, concurrencyCap } from "./campaignForm";

import { FoldSection } from "./FoldSection";
import { CALL_SETTINGS_SECTION } from "./campaignSections";
import { holidaysWords } from "./campaignSummary";

import {
  CALLING_DAYS,
  PLATFORM_WINDOW,
  inWeekOrder,
  resolvedWindow,
  sameDays,
  windowRefusal,
  windowWords,
  type Weekday,
} from "./callingWindow";

const DAY_MINUTES = 1440;
/** The retries the campaign has now, when they are not one try a day. */
const AS_SET = 0;

/** The days a one-try-a-day policy keeps trying, or `AS_SET` for any other policy. */
function retryDays(policy: { max_attempts: number; gaps_minutes?: number[] }): number {
  const daily = (policy.gaps_minutes ?? []).every((g) => g === DAY_MINUTES);
  return daily ? policy.max_attempts : AS_SET;
}

export function OtherCallSettings({
  campaignId,
  editable,
  callingHours,
  retryPolicy,
  canWrite,
  refusal,
  startLater,
  progress,
  numberEditable,
}: {
  campaignId: string;
  /** Calls at once and the calling number as they stand. */
  progress: CampaignProgress;
  /** The number changes only on a draft. */
  numberEditable: boolean;
  /** Hours and retries change until the campaign stops. */
  editable: boolean;
  callingHours: { start: string; end: string } | null | undefined;
  retryPolicy: { max_attempts: number; gaps_minutes?: number[] };
  canWrite: boolean;
  refusal?: string;
  /** The existing Start later card, passed in by the page. */
  startLater?: React.ReactNode;
}) {
  const { session } = useClientRealm();
  const update = useUpdateCampaign(session, campaignId);
  const feedback = useActionFeedback(update, { errorDisplay: "inline" });
  // The business's hours and days, which a campaign without its own follows.
  const business = resolvedWindow({ business_hours: progress.business_hours });
  const own = resolvedWindow({
    calling_hours: callingHours,
    calling_days: progress.calling_days,
    business_hours: progress.business_hours,
  });
  const [start, setStart] = useState(own.start);
  const [end, setEnd] = useState(own.end);
  const [callDays, setCallDays] = useState<Weekday[]>(own.days);
  const limits = useCampaignLimits(session);
  // A try a day needs a day's gap on the menu; without one only a single try is offered.
  const maxDays = limits.retry_gap_choices.includes(DAY_MINUTES) ? limits.max_retry_attempts : 1;
  // Unchosen, the retries stay as they are: a save of the hours or the calls at once must not
  // turn "3 tries, 30 min then 2 hours apart" into a call a day.
  const [pickedDays, setPickedDays] = useState<number | null>(null);
  const retriesNow = describeRetry(retryPolicy);
  useEffect(() => setPickedDays(null), [retriesNow]);
  const storedDays = retryDays(retryPolicy);
  const asSet = storedDays === AS_SET || storedDays > maxDays;
  const callLines = useMyCallLines(session);
  const cap = concurrencyCap(callLines.data?.call_lines, limits.max_concurrency);
  const numbers = useCampaignNumbers(session);
  const purpose = useCampaignPurpose(session, campaignId).data?.purpose;
  const [atOnce, setAtOnce] = useState(progress.concurrency);
  const [numberId, setNumberId] = useState(progress.number_id ?? "");
  useEffect(() => setAtOnce(progress.concurrency), [progress.concurrency]);
  useEffect(() => setNumberId(progress.number_id ?? ""), [progress.number_id]);
  const callingNumbers = campaignNumbers(numbers.data);

  useEffect(() => {
    setStart(own.start);
    setEnd(own.end);
    setCallDays(own.days);
    // `own` is rebuilt every render; these are the values it is built from.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [own.start, own.end, own.days.join()]);

  // Said before the save rather than learned from the server's refusal.
  const hoursProblem = windowRefusal(start, end);
  const followsHours = start === business.start && end === business.end;
  const followsDays = sameDays(callDays, business.days);
  const useBusiness = () => {
    setStart(business.start);
    setEnd(business.end);
    setCallDays(business.days);
  };
  const save = () => {
    if (hoursProblem) return;
    feedback.run({
      // The business's own hours and days are sent as null, so the campaign keeps
      // following them when the business changes them.
      calling_hours: followsHours ? null : { start, end },
      calling_days: followsDays ? null : inWeekOrder(callDays),
      ...(pickedDays
        ? { retry_policy: { max_attempts: pickedDays, gaps_minutes: Array(pickedDays - 1).fill(DAY_MINUTES) } }
        : {}),
      concurrency: clampConcurrency(atOnce, cap, limits.max_concurrency),
      ...(numberEditable ? { number_id: numberId || null } : {}),
    });
  };

  const disabled = !canWrite || !editable;
  return (
    <FoldSection title="Other call settings" tone="settings" id={CALL_SETTINGS_SECTION}>
      {!editable && (
        <p className="mb-3 text-meta text-ink-muted">It is archived. Restore it to change these.</p>
      )}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <div>
          <h3 className="text-body font-semibold text-ink">When to call</h3>
          <p className="mt-0.5 text-meta text-ink-muted">Each day, in IST, from {windowWords()} at most.</p>
          <HolidaysLine holidays={progress.holidays_ahead ?? []} />
          <div className="mt-2 flex items-end gap-2">
            <label className="text-meta font-medium text-ink">
              From
              <input
                type="time"
                min={PLATFORM_WINDOW.start}
                max={PLATFORM_WINDOW.end}
                className={`${FIELD} mt-1 block`}
                value={start}
                disabled={disabled}
                onChange={(e) => setStart(e.target.value)}
              />
            </label>
            <label className="text-meta font-medium text-ink">
              To
              <input
                type="time"
                min={PLATFORM_WINDOW.start}
                max={PLATFORM_WINDOW.end}
                className={`${FIELD} mt-1 block`}
                value={end}
                disabled={disabled}
                onChange={(e) => setEnd(e.target.value)}
              />
            </label>
          </div>
          {hoursProblem && (
            <p role="alert" className="mt-2 text-meta text-danger">
              {hoursProblem}
            </p>
          )}
          <fieldset className="mt-3">
            <legend className="text-meta font-medium text-ink">Days</legend>
            <div className="mt-1 flex flex-wrap gap-2">
              {CALLING_DAYS.map((day) => {
                const on = callDays.includes(day.key);
                return (
                  <label
                    key={day.key}
                    className={`${CHOICE_CARD} px-3 py-1.5 touch:min-h-11 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-brand has-[:disabled]:cursor-not-allowed ${on ? CHOICE_ON : CHOICE_OFF}`}
                  >
                    <input
                      type="checkbox"
                      className="sr-only"
                      checked={on}
                      disabled={disabled || (on && callDays.length === 1)}
                      onChange={() =>
                        setCallDays(on ? callDays.filter((d) => d !== day.key) : inWeekOrder([...callDays, day.key]))
                      }
                    />
                    {/* The short name on screen, the full one spoken, as the repeat's days. */}
                    <span aria-hidden className="text-body text-ink">
                      {day.short}
                    </span>
                    <span className="sr-only">{day.long}</span>
                  </label>
                );
              })}
            </div>
          </fieldset>
          <BusinessHoursLine
            follows={followsHours && followsDays}
            disabled={disabled}
            onUseBusiness={useBusiness}
          />
        </div>

        <div>
          <h3 className="text-body font-semibold text-ink">If nobody answers</h3>
          <p className="mt-0.5 text-meta text-ink-muted">Try again on another day.</p>
          <label className="mt-2 block text-meta font-medium text-ink">
            Keep trying
            <select
              className={`${FIELD} mt-1 block`}
              value={pickedDays ?? (asSet ? AS_SET : storedDays)}
              disabled={disabled}
              onChange={(e) => setPickedDays(Number(e.target.value) || null)}
            >
              {asSet && <option value={AS_SET}>As now</option>}
              {Array.from({ length: maxDays }, (_, i) => i + 1).map((n) => (
                <option key={n} value={n}>
                  {n === 1 ? "1 day (no retry)" : `${n} days`}
                </option>
              ))}
            </select>
          </label>
          {asSet && pickedDays === null && <p className="mt-1 text-meta text-ink-muted">{retriesNow}.</p>}
          <p className="mt-1 text-meta text-ink-faint">At most {maxDays} days, so no one is called every day.</p>
        </div>
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 border-t border-line pt-5 md:grid-cols-2">
        <div>
          <h3 className="text-body font-semibold text-ink">Calls at once</h3>
          <p className="mt-0.5 text-meta text-ink-muted">How many people it calls at the same time.</p>
          <label className="mt-2 block text-meta font-medium text-ink">
            Up to
            <select
              className={`${FIELD} mt-1 block`}
              value={clampConcurrency(atOnce, cap, limits.max_concurrency)}
              disabled={disabled}
              onChange={(e) => setAtOnce(Number(e.target.value))}
            >
              {Array.from({ length: cap ?? progress.concurrency }, (_, i) => i + 1).map((n) => (
                <option key={n} value={n}>
                  {n === 1 ? "1 call" : `${n} calls`}
                </option>
              ))}
            </select>
          </label>
          <AtOnceHint progress={progress} className="mt-1 block text-meta text-ink-muted" />
        </div>

        <div>
          <h3 className="text-body font-semibold text-ink">Calling from</h3>
          <p className="mt-0.5 text-meta text-ink-muted">The number people see when it rings.</p>
          <label className="mt-2 block text-meta font-medium text-ink">
            Number
            <select
              className={`${FIELD} mt-1 block`}
              value={numberId}
              disabled={disabled || !numberEditable}
              onChange={(e) => setNumberId(e.target.value)}
            >
              <option value="">Your agent&rsquo;s number</option>
              {callingNumbers.map((n) => (
                <option key={n.id} value={n.id}>
                  {formatPhone(n.e164)}
                </option>
              ))}
            </select>
          </label>
          {!numberEditable && (
            <p className="mt-1 text-meta text-ink-faint">Set before it started; the checks passed on this number.</p>
          )}
        </div>

        {purpose && purpose.purpose !== "unclear" && (
          <div className="md:col-span-2">
            <h3 className="text-body font-semibold text-ink">Kind of call</h3>
            <p className="mt-0.5 text-body text-ink">{purpose.label}</p>
            {/* The window is the regulation's, stated rather than enforced: a list carries one
                declared date, so the gate cannot check each person's (D-943). */}
            {purpose.window ? (
              <p className="text-meta text-ink-muted">Permission lasts {purpose.window}.</p>
            ) : null}
            <p className="text-meta text-ink-muted">
              <Why inline>
                {purpose.explanation}
                {purpose.window ? " We don't check each person's date for you." : ""}
              </Why>
            </p>
          </div>
        )}
      </div>

      {update.error != null && (
        <div className="mt-3">
          <ProblemNotice error={update.error} />
        </div>
      )}
      <div className="mt-4 flex items-center gap-3">
        <ActionButton
          type="button"
          variant="primary-sm"
          status={feedback.status}
          successLabel="Saved"
          disabled={disabled || hoursProblem !== null}
          title={refusal}
          onClick={save}
        >
          Save
        </ActionButton>
      </div>

      {startLater && <div className="mt-6 border-t border-line pt-5">{startLater}</div>}
    </FoldSection>
  );
}

/**
 * Whether these are the business's own hours and days (Leads & hours) and, when they are
 * not, one button back to them.
 */
function BusinessHoursLine({
  follows,
  disabled,
  onUseBusiness,
}: {
  follows: boolean;
  disabled: boolean;
  onUseBusiness: () => void;
}) {
  const { session, href } = useClientRealm();
  if (follows) {
    return (
      <p className="mt-2 text-meta text-ink-muted">
        Your business hours.{" "}
        <Link href={href(`/c/${session.orgSlug}/lead-sources`)} className={TEXT_ACTION}>
          Change them
        </Link>
      </p>
    );
  }
  return (
    <p className="mt-2 text-meta text-ink-muted">
      Only for this campaign.{" "}
      <button type="button" className={TEXT_ACTION} disabled={disabled} onClick={onUseBusiness}>
        Use business hours
      </button>
    </p>
  );
}

/**
 * The business's holidays, the one list Leads & hours keeps (W6.3): the campaign calls nobody
 * on them, and Change goes to where the list is edited.
 */
function HolidaysLine({ holidays }: { holidays: readonly string[] }) {
  const { session, href } = useClientRealm();
  const words = holidaysWords(holidays);
  return (
    <p className="mt-1 text-meta text-ink-muted">
      {words ?? "No holidays set."}{" "}
      <Link href={href(`/c/${session.orgSlug}/lead-sources`)} className={TEXT_ACTION}>
        {words ? "Change" : "Add holidays"}
      </Link>
    </p>
  );
}
