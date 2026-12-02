"use client";

/**
 * Record a number the client's own workspace already holds, by typing it (D-678): the numbers
 * the platform lists are recorded from the panel above, and this is for one it does not list.
 * Recording buys nothing. The server checks it against the platform's own list.
 */

import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { InfoTip } from "@/components/console/infoTip";
import { useFormValidation } from "@/components/formValidation";
import { FIELD, FIELD_HINT, FIELD_LABEL, ProblemNotice, formatPhone } from "@/components/ui";
import { useProvisionNumber, type ProvisionNumberBody } from "@/lib/api/admin";

type Series = ProvisionNumberBody["series"];
type Direction = ProvisionNumberBody["direction"];

export function RecordTypedNumber({
  tenantId,
  platform,
  canWrite,
  onDone,
}: {
  tenantId: string;
  /** The voice platform holding it, as the server names it. */
  platform: string;
  canWrite: boolean;
  onDone: () => void;
}) {
  const record = useProvisionNumber(tenantId);
  // The drawer closes on success, so the outcome is said in a toast; a refusal stays inside.
  const recordFeedback = useActionFeedback(record, {
    errorDisplay: "inline",
    successToast: (data) => `${formatPhone(data.e164)} recorded`,
  });
  const numberValid = useFormValidation();
  const [e164, setE164] = useState("");
  // `standard`, not `160`: the server refuses a series that disagrees with the number, and an
  // ordinary business line is what most clients have.
  const [series, setSeries] = useState<Series>("standard");
  // The leg no regulation restricts. A number an agent should also call OUT from must say so.
  const [direction, setDirection] = useState<Direction>("inbound");
  const [engineRef, setEngineRef] = useState("");

  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={numberValid.onSubmit(() => {
        if (record.isPending) return;
        record.mutate(
          {
            e164,
            series,
            provider: "thinnest",
            direction,
            // A blank field means "not known yet", which the row's own link control
            // fills in later; it is never sent as an empty handle.
            ...(engineRef.trim() ? { engine_number_ref: engineRef.trim() } : {}),
          },
          { onSuccess: onDone },
        );
      })}
    >
      <p className="text-body text-ink-muted">
        Recording a number here is what lets an agent be put on it.
      </p>
      {record.error && <ProblemNotice error={record.error} />}
      <label className="block">
        <span className={FIELD_LABEL}>The number, with its country code</span>
        <input
          {...numberValid.field("e164", "Enter the number to record.")}
          required
          minLength={8}
          value={e164}
          disabled={!canWrite}
          onChange={(ev) => setE164(ev.target.value)}
          placeholder="+918041234567"
          className={`font-mono ${FIELD}`}
        />
      </label>
      {numberValid.error("e164")}
      <div>
        <label className="block">
          <span className={FIELD_LABEL}>Series</span>
          <select
            className={FIELD}
            value={series}
            disabled={!canWrite}
            onChange={(ev) => setSeries(ev.target.value as Series)}
          >
            <option value="standard">standard — an ordinary business line</option>
            <option value="160">160 — service / transactional</option>
            <option value="140">140 — telemarketing / promotional</option>
          </select>
        </label>
        <div className={`${FIELD_HINT} flex items-start gap-1`}>
          <span>It must match the number&apos;s prefix; the server refuses a mismatch.</span>
          <InfoTip label="Series">
            The series is fixed when the operator issues the number, and the campaign
            launch gate matches it against a campaign&apos;s classification — a number
            filed under the wrong one dials the wrong traffic. The server checks it
            against the number&apos;s own prefix and refuses a disagreement rather than
            correcting it.
          </InfoTip>
        </div>
      </div>
      <p className="text-body text-ink-muted">Held on: {platform}</p>
      <div>
        <label className="block">
          <span className={FIELD_LABEL}>Calls on this number</span>
          <select
            className={FIELD}
            value={direction}
            disabled={!canWrite}
            onChange={(ev) => setDirection(ev.target.value as Direction)}
          >
            <option value="inbound">Incoming only</option>
            <option value="outbound">Outgoing only</option>
            <option value="both">Incoming and outgoing</option>
          </select>
        </label>
        <p className={FIELD_HINT}>
          An agent can call out from this number only if it is recorded for outgoing
          calls. This cannot be changed after recording.
        </p>
      </div>
      <div>
        <label className="block">
          <span className={FIELD_LABEL}>The voice platform&apos;s number id (optional)</span>
          <input
            value={engineRef}
            maxLength={200}
            disabled={!canWrite}
            onChange={(ev) => setEngineRef(ev.target.value)}
            className={`font-mono ${FIELD}`}
          />
        </label>
        <p className={FIELD_HINT}>
          The id the voice platform gives this number in its number list. No agent can
          answer the number until it is set; you can also add it later on the
          number&apos;s row.
        </p>
      </div>
      <ActionButton
        type="submit"
        variant="primary-lg"
        status={recordFeedback.status}
        successLabel="Recorded"
        className="max-sm:w-full max-sm:justify-center"
        disabled={!canWrite}
      >
        Record this number
      </ActionButton>
    </form>
  );
}
