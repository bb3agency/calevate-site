"use client";

import { useId, useState, type ReactNode } from "react";

import {
  FIELD,
  FIELD_INLINE,
  ProblemNotice,
  formatCount,
  type NoticeTone,
} from "@/components/ui";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { InfoTip } from "@/components/console/infoTip";
import { Panel } from "@/components/console/panel";
import { StatusPill } from "@/components/console/statusPill";

import { WhyTip } from "../agreements/_ui/WhyTip";
import {
  MAX_NUMBERS_PER_ADD,
  useAddDncNumbers,
  useCheckDncNumber,
  type DncSource,
} from "@/lib/api/dnc";
import { type Session } from "@/lib/api/client";

import { SOURCE_OPTIONS } from "./sources";
import { DNC_COPY as COPY, DNC_KEPT as KEPT, addLabel, manyNumbers, tooMany as tooManyLine } from "./copy";

/**
 * Check a number, or add numbers: one field, because both start from "here is a number".
 *
 * One number offers Check first (the question most people arrive with) and Add beside it.
 * Several numbers offer Add, because the check endpoint answers for one number at a time
 * and checking a pasted list one request per row is not a check anyone asked for.
 *
 * Enter checks a single number; Shift+Enter or a paste starts a list.
 *
 * The verdicts and the reason notes are compliance sentences (TCCCPR) and keep their
 * words: "no agent will call it" is what a client repeats to a caller, "other checks still
 * apply" stops a clear check reading as clearance, and each reason note says whether the
 * choice can be taken back.
 */
export function NumberField({
  session,
  value,
  onChange,
  parsed,
  source,
  onSourceChange,
  canAdd,
}: {
  session: Session;
  value: string;
  onChange: (next: string) => void;
  parsed: string[];
  source: DncSource;
  onSourceChange: (next: DncSource) => void;
  canAdd: boolean;
}) {
  const check = useCheckDncNumber(session);
  const add = useAddDncNumbers(session);
  // Both answers are drawn under the field (the verdict, the counts, a failure), so the
  // buttons carry the state and nothing is toasted.
  const checkFeedback = useActionFeedback(check, { errorDisplay: "inline" });
  const addFeedback = useActionFeedback(add, { errorDisplay: "inline" });
  const fieldId = useId();
  const [empty, setEmpty] = useState(false);
  const many = parsed.length > 1;
  const tooMany = parsed.length > MAX_NUMBERS_PER_ADD;

  const runCheck = () => {
    if (parsed.length !== 1) {
      setEmpty(parsed.length === 0);
      return;
    }
    add.reset();
    checkFeedback.run(parsed[0]);
  };
  const runAdd = () => {
    check.reset();
    add.mutate({ numbers: parsed, source }, { onSuccess: () => onChange("") });
  };

  return (
    <section aria-label="Check or add numbers">
      <Panel className="space-y-3">
        <div className="max-w-xl">
          <div className="flex items-center gap-1.5">
            <label htmlFor={fieldId} className="text-heading text-ink">
              {COPY.fieldLabel}
            </label>
            <InfoTip label="About checking a number">{COPY.fieldTip}</InfoTip>
          </div>
          <textarea
            id={fieldId}
            value={value}
            rows={1}
            spellCheck={false}
            autoComplete="off"
            inputMode="tel"
            placeholder="9876543210 or +919876543210"
            aria-describedby={`${fieldId}-hint`}
            onChange={(event) => {
              onChange(event.target.value);
              setEmpty(false);
              check.reset();
              // The last add's counts are about numbers no longer on screen.
              add.reset();
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !value.includes("\n")) {
                event.preventDefault();
                runCheck();
              }
            }}
            className={`${FIELD} mt-2 max-h-60 resize-none font-mono max-sm:placeholder:text-[13px] field-sizing-content touch:min-h-11`}
          />
          <p id={`${fieldId}-hint`} className="mt-1 text-meta text-ink-faint">
            {many ? manyNumbers(formatCount(parsed.length)) : COPY.fieldHint}
          </p>
          {empty && (
            <p role="alert" className="mt-1 text-meta font-medium text-danger">
              {COPY.enterNumber}
            </p>
          )}
        </div>

        {canAdd && parsed.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="dnc-source" className="text-meta text-ink-muted">
              {COPY.reason}
            </label>
            <select
              id="dnc-source"
              value={source}
              onChange={(event) => onSourceChange(event.target.value as DncSource)}
              aria-describedby="dnc-source-note"
              className={FIELD_INLINE}
            >
              {SOURCE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <span id="dnc-source-note" className="text-meta text-ink-faint">
              {SOURCE_OPTIONS.find((option) => option.value === source)?.note}
            </span>
          </div>
        )}

        {tooMany && (
          <p className="text-meta text-warn">
            {tooManyLine(formatCount(parsed.length), formatCount(MAX_NUMBERS_PER_ADD))}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 max-sm:[&>*]:flex-1 max-sm:[&>*]:justify-center">
          {!many && (
            <ActionButton onClick={runCheck} status={checkFeedback.status} successLabel={COPY.checked}>
              {COPY.check}
            </ActionButton>
          )}
          {canAdd && parsed.length > 0 && (
            <ActionButton
              onClick={runAdd}
              status={addFeedback.status}
              disabled={tooMany}
              variant={many ? "primary" : "secondary"}
              successLabel={COPY.added}
            >
              {addLabel(parsed.length, formatCount(parsed.length))}
            </ActionButton>
          )}
        </div>

        {check.error != null && <ProblemNotice error={check.error} />}
        {add.error != null && <ProblemNotice error={add.error} />}
        {/* A failed check renders the notice above and NOTHING else: "not on the do-not-call
            list" is the most dangerous sentence this screen can print about a request that
            never landed. */}
        {check.data && <CheckVerdict result={check.data} />}
        {add.data && <AddResult result={add.data} />}
      </Panel>
    </section>
  );
}

function CheckVerdict({ result }: { result: { valid: boolean; suppressed: boolean; scope?: string | null } }) {
  if (!result.valid) {
    return (
      <Verdict tone="warn" state={COPY.chipInvalid}>
        <span className="block font-medium">{COPY.invalid}</span>
        <span className="block text-ink-muted">{COPY.invalidHint}</span>
      </Verdict>
    );
  }
  if (result.suppressed) {
    return (
      <Verdict tone="stop" state={COPY.chipOn}>
        {KEPT.suppressed}
        {result.scope === "global" ? KEPT.suppressedGlobal : KEPT.suppressedTenant}
      </Verdict>
    );
  }
  return (
    <Verdict tone="ok" state={COPY.chipOff}>
      {KEPT.clear}
    </Verdict>
  );
}

function Verdict({ tone, state, children }: { tone: NoticeTone; state: string; children: ReactNode }) {
  return (
    <p
      aria-live="polite"
      className="settings-enter flex flex-wrap items-start gap-x-3 gap-y-1.5 border-t border-line pt-4 text-body text-ink"
    >
      <StatusPill tone={tone}>{state}</StatusPill>
      <span className="min-w-0 max-w-prose flex-1 basis-60">{children}</span>
    </p>
  );
}

/** Counts only: the API never says which number went where, and this must not imply it could. */
function AddResult({ result }: { result: { added: number; already_suppressed: number; malformed: number } }) {
  const counts = [
    { label: COPY.countAdded, value: result.added, hint: COPY.countAddedHint },
    { label: COPY.countAlready, value: result.already_suppressed, hint: COPY.countAlreadyHint },
    { label: COPY.countMalformed, value: result.malformed, hint: COPY.countMalformedHint },
  ];
  return (
    <div className="settings-enter space-y-3 border-t border-line pt-4">
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-3">
        {counts.map((count) => (
          <div key={count.label}>
            <dt className="text-meta text-ink-muted">{count.label}</dt>
            <dd className="text-heading tabular-nums text-ink">{formatCount(count.value)}</dd>
            <dd className="text-meta text-ink-muted">{count.hint}</dd>
          </div>
        ))}
      </dl>
      <p className="flex flex-wrap items-center gap-x-1 text-meta text-ink-faint">
        {COPY.totalsOnly}
        <WhyTip about="why only totals" label="Why?" className="-my-2.5">
          <p>{COPY.totalsWhy}</p>
        </WhyTip>
      </p>
    </div>
  );
}
