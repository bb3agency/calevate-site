"use client";

import { useId, useState } from "react";
import { ArrowRight, Check, CheckCircle2, Clock, RotateCcw } from "lucide-react";

import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { TypedConfirmation, confirmationMatches } from "@/components/typedConfirmation";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
} from "@/components/ui";
import { ApiProblem } from "@/lib/api/client";
import { cardRefusalSentences } from "@/lib/api/opsRateCard";
import {
  isLostUpdate,
  useRevertConfig,
  useSetConfig,
  type ConfigField,
  type ConfigValue,
  type ConfigWrite,
} from "@/lib/api/opsConfig";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

import { ConfigInput, drawsOwnError } from "./ConfigInput";
import {
  REASON_PRESETS,
  appliesCopy,
  confirmPhrase,
  draftOf,
  firstReason,
  optionFor,
  serverFieldMessage,
  settingState,
  validateDraft,
  valueOf,
} from "./configControl";
import { etagOf } from "./configField";
import { useDisplayValue } from "./useDisplayValue";

/** The server's minimum for a reason (`ConfigSetIn.reason`). */
const REASON_MIN = 3;

/**
 * A one-tap reason as a quiet pill. Not `FilterChip`, whose `capitalize` would turn
 * "Correcting a mistake" into title case; the same shape and tones otherwise.
 */
const REASON_PILL =
  "press inline-flex items-center gap-1 rounded-full border px-3 py-1 text-meta touch:min-h-11 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2";
const REASON_PILL_ON = "border-ink/60 bg-ink/[0.06] font-medium text-ink";
const REASON_PILL_OFF = "border-line text-ink-muted hover:bg-ink/[0.04] hover:text-ink";

/**
 * Changing ONE setting: the new value in the control that fits it, a before → after
 * preview, the reason (it is the audit log), and Save.
 *
 * Confirmation is proportionate. A setting the server marks `high` risk (it can stop
 * calls, move money, lock people out or change what a caller is told) asks for the new
 * value to be typed back; every other setting is confirmed by the preview and one press.
 * Either way the request carries the server's step-up confirmation (`set_config:<key>` /
 * `revert_config:<key>`) and is audited — nothing the console decides weakens that.
 *
 * The write is conditional (`If-Match`) on the token the form opened against; a value that
 * moves underneath the operator stops the write until they choose, with no blind retry.
 */
export function ConfigForm({
  field,
  basis,
  onDone,
  onWritten,
}: {
  field: ConfigField;
  /** The token this form opened against — non-null by construction (see `ConfigRow`). */
  basis: string;
  onDone: () => void;
  onWritten: (write: ConfigWrite) => void;
}) {
  const save = useSetConfig();
  const shown = useDisplayValue(field);
  const revert = useRevertConfig();
  const saveFeedback = useActionFeedback(save, { errorDisplay: "inline" });
  const revertFeedback = useActionFeedback(revert, { errorDisplay: "inline" });
  const ids = useId();
  const inputId = `${ids}-value`;
  const errorId = `${ids}-error`;
  const reasonId = `${ids}-reason`;

  const [mode, setMode] = useState<"set" | "revert">("set");
  const [draft, setDraft] = useState(draftOf(field, field.value));
  const [reason, setReason] = useState(() => firstReason(field));
  const [confirm, setConfirm] = useState("");
  const [triedSave, setTriedSave] = useState(false);
  /** The draft the server last refused, so its words are shown only beside that draft. */
  const [refusedDraft, setRefusedDraft] = useState<string | null>(null);
  /**
   * The ENTITY-TAG this edit was decided against, moved only by an explicit choice in
   * `ValueMoved`. The token and not the value: a peer who sets 88 → 91 → 88 leaves the
   * value identical and the revision two higher, and the server refuses that write (412).
   */
  const [basisTag, setBasisTag] = useState(basis);
  /** The server refused a conditional write; cleared only by an operator's choice. */
  const [refused, setRefused] = useState(false);

  const reverting = mode === "revert";
  const next: ConfigValue = reverting ? field.default : valueOf(field, draft);
  // A revert always has something to do: it removes the stored row, even one equal to the default.
  const changed = reverting || JSON.stringify(next) !== JSON.stringify(field.value);
  useUnsavedGuard((!reverting && changed) || reason.trim() !== firstReason(field) || confirm !== "");

  const conflicted = (etagOf(field) ?? "") !== basisTag || refused;
  const high = field.control.risk === "high";
  const phrase = confirmPhrase(field, next);
  const confirmed = !high || confirmationMatches(confirm, phrase);
  const typedProblem = reverting ? null : validateDraft(field, draft);
  const serverProblem =
    refusedDraft === draft
      ? serverFieldMessage(field, save.error instanceof ApiProblem ? save.error : null)
      : null;
  const valueProblem = typedProblem ?? serverProblem;
  const reasonProblem = reason.trim().length >= REASON_MIN ? null : "Say why, in a few words.";
  const pending = save.isPending || revert.isPending;
  /** Everything the operator owes is in place; `ready` adds that nothing is in flight. */
  const armed =
    !conflicted &&
    changed &&
    confirmed &&
    (reverting || (typedProblem === null && reasonProblem === null));
  const ready = armed && !pending;
  const status = reverting ? revertFeedback.status : saveFeedback.status;
  // `null` for every other failure, which keeps `WriteFailure` the ONE renderer for those.
  const cardRefusals = cardRefusalSentences(save.error);
  const unavailable =
    !reverting && typeof next === "string" ? (optionFor(field, next)?.unavailable_reason ?? null) : null;
  const applies = appliesCopy(field);
  const canRevert = field.source === "db" && field.has_default;

  /** Continue from a stated current value: re-base the precondition, re-arm the confirm. */
  const rebase = (nextDraft: string) => {
    setDraft(nextDraft);
    setBasisTag(etagOf(field) ?? "");
    setRefused(false);
    setConfirm("");
  };
  const onFailure = (error: Error) => {
    if (isLostUpdate(error)) setRefused(true);
    setRefusedDraft(draft);
  };

  const submit = () => {
    setTriedSave(true);
    if (!ready) return;
    if (reverting) {
      revert.mutate(
        { key: field.key, ifMatch: basisTag },
        { onSuccess: (write) => onWritten(write), onError: onFailure },
      );
      return;
    }
    save.mutate(
      { key: field.key, value: next, reason: reason.trim(), ifMatch: basisTag },
      {
        onSuccess: (write) => {
          setReason("");
          setConfirm("");
          onWritten(write);
        },
        onError: onFailure,
      },
    );
  };

  const showValueProblem = valueProblem !== null && (triedSave || draft !== draftOf(field, field.value) || serverProblem !== null);

  return (
    <form
      className="space-y-5"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {/* The conflict comes FIRST: it decides whether anything below may be sent. */}
      {conflicted && (
        <ValueMoved
          field={field}
          refused={refused}
          serverSaid={save.error?.message ?? revert.error?.message ?? null}
          onTakeTheirs={() => rebase(draftOf(field, field.value))}
          onKeepMine={() => rebase(draft)}
          onDiscard={onDone}
        />
      )}

      {/* Nothing was written when this appears: the card check runs before the row lands. */}
      {!refused && cardRefusals !== null && (
        <NoticeBox
          tone="stop"
          title="The rate card was refused. Nothing was saved"
        >
          <p className="mt-1">
            WHYB Voice will not record a card that sells a minute for less than it costs, or one
            whose rates stop falling as the packs get bigger.
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {cardRefusals.map((sentence) => (
              <li key={sentence}>{sentence}</li>
            ))}
          </ul>
        </NoticeBox>
      )}
      {!refused && cardRefusals === null && save.error && serverProblem === null && (
        <WriteFailure error={save.error} actionLabel="Save" />
      )}
      {!refused && revert.error && <WriteFailure error={revert.error} actionLabel="Revert to default" />}

      {/* 1 · the value: what it is, what it becomes. */}
      <div className="space-y-4">
      <p className="text-body text-ink-muted">
        Now: <span className="font-medium text-ink tabular-nums">{shown(field.value)}</span>{" "}
        <span className="text-meta">({settingState(field).label})</span>
      </p>

      {reverting ? (
        <div className="space-y-2 text-body">
          <p className="text-ink">
            Going back to the default:{" "}
            <span className="font-semibold">{shown(field.default)}</span>.
          </p>
          <button type="button" onClick={() => setMode("set")} className={SECONDARY_BUTTON_SM}>
            Choose a value instead
          </button>
        </div>
      ) : (
        <div>
          <ConfigInput
            field={field}
            draft={draft}
            onChange={setDraft}
            inputId={inputId}
            describedBy={showValueProblem ? errorId : undefined}
            invalid={showValueProblem}
            error={showValueProblem ? valueProblem : null}
          />
          {showValueProblem && !drawsOwnError(field) && (
            <p id={errorId} role="alert" className="mt-1.5 text-meta font-medium text-danger">
              {valueProblem}
            </p>
          )}
        </div>
      )}

      {/* Saving is allowed: a tier may be pointed at a model before its key or price lands. */}
      {unavailable && (
        <NoticeBox
          tone="warn"
          title="Clients cannot be given this model yet"
        >
          <p className="mt-1">{unavailable}</p>
        </NoticeBox>
      )}

      {changed && (
        <div aria-live="polite">
          <p className={FIELD_LABEL}>{reverting ? "What reverting does" : "What changes"}</p>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-body tabular-nums">
            <span className="min-w-0 break-words text-ink-muted line-through decoration-ink-faint [overflow-wrap:anywhere]">
              {shown(field.value)}
            </span>
            <ArrowRight aria-label="becomes" className="h-4 w-4 shrink-0 text-ink-muted" />
            <span className="min-w-0 break-words font-medium text-ink [overflow-wrap:anywhere]">
              {shown(next)}
            </span>
          </div>
        </div>
      )}
      </div>

      {/* 2 · WHAT SAVING WILL AND WILL NOT DO, in the same form as the button that does
          it. A sentence, not a box: every restart-bound setting would otherwise carry one. */}
      <div className="space-y-4 border-t border-line pt-5">
        <p className="flex items-start gap-2 text-meta text-ink-muted">
          {applies.applies === "live" && !field.caveat ? (
            <CheckCircle2 aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brand" />
          ) : (
            <Clock
              aria-hidden
              className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${applies.tone === "warn" ? "text-warn" : ""}`}
            />
          )}
          <span className="max-w-prose">
            <span className={`font-medium ${applies.tone === "warn" ? "text-warn" : "text-ink"}`}>
              {applies.label}.
            </span>{" "}
            {applies.sentence}
          </span>
        </p>

        {high && field.control.risk_reason && (
          <NoticeBox
            tone="warn"
            title="This setting needs care"
          >
            <p className="mt-1">{field.control.risk_reason}</p>
          </NoticeBox>
        )}
      </div>

      {/* 3 · the reason, which is the audit log, and the typed confirmation. */}
      <div className="space-y-4 border-t border-line pt-5">
      {reverting ? (
        <p className={FIELD_HINT}>This returns the setting to its default.</p>
      ) : (
        <div>
          <label htmlFor={reasonId} className={FIELD_LABEL}>
            Why are you changing it?
          </label>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {REASON_PRESETS.map((preset) => (
              <button
                key={preset}
                type="button"
                aria-pressed={reason === preset}
                onClick={() => setReason(preset)}
                className={`${REASON_PILL} ${reason === preset ? REASON_PILL_ON : REASON_PILL_OFF}`}
              >
                {reason === preset && <Check aria-hidden className="h-3 w-3" />}
                {preset}
              </button>
            ))}
          </div>
          <input
            id={reasonId}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={500}
            placeholder="Or write your own, e.g. Q3 price change approved by the founder"
            aria-invalid={(triedSave && reasonProblem !== null) || undefined}
            aria-describedby={`${reasonId}-hint`}
            className={`${FIELD} mt-2`}
          />
          <span id={`${reasonId}-hint`} className={FIELD_HINT}>
            {triedSave && reasonProblem ? reasonProblem : "Saved with the change."}
          </span>
        </div>
      )}

      {high && changed && (
        <TypedConfirmation
          id={`confirm-config-${field.key}`}
          phrase={phrase}
          value={confirm}
          onChange={setConfirm}
          hint="A second look at what will apply."
        />
      )}
      </div>

      <div className="sticky -bottom-4 z-sticky -mx-4 -mb-4 flex flex-wrap items-center gap-2 border-t border-line bg-surface px-4 py-3 pb-[calc(0.75rem+env(safe-area-inset-bottom,0px))] sm:-mx-5 sm:px-5 sm:pb-3 lg:-bottom-8">
        <ActionButton
          type="submit"
          disabled={!armed}
          status={status}
          pendingLabel="Saving…"
          successLabel={reverting ? "Reverted" : "Saved"}
        >
          {reverting ? <RotateCcw aria-hidden className="h-4 w-4" /> : <CheckCircle2 aria-hidden className="h-4 w-4" />}
          {reverting ? "Revert to default" : "Save change"}
        </ActionButton>
        {canRevert && !reverting && (
          <button
            type="button"
            onClick={() => {
              setMode("revert");
              setConfirm("");
            }}
            className={SECONDARY_BUTTON}
          >
            Use the default
          </button>
        )}
        <p className="w-full text-meta text-ink-muted sm:ml-auto sm:w-auto">
          {conflicted
            ? "Held until you choose above."
            : !changed
              ? "Nothing to save yet."
              : !reverting && typedProblem !== null
                ? "Fix the value above to save."
                : !reverting && reasonProblem !== null
                  ? "Add a reason to save."
                  : high && !confirmed
                    ? "Type the words above to confirm."
                    : null}
        </p>
      </div>
    </form>
  );
}

/**
 * The value moved underneath this edit — the two-operators case, stated and stopped. Three
 * choices and no "retry": these are scalars with no merge, and a re-send against a changed
 * value is last-write-wins. Either continuing choice re-bases the precondition and clears
 * the confirmation, so the next save is still conditional and still deliberate.
 */
function ValueMoved({
  field,
  refused,
  serverSaid,
  onTakeTheirs,
  onKeepMine,
  onDiscard,
}: {
  field: ConfigField;
  refused: boolean;
  serverSaid: string | null;
  onTakeTheirs: () => void;
  onKeepMine: () => void;
  onDiscard: () => void;
}) {
  const shown = useDisplayValue(field);
  return (
    <NoticeBox
      tone="stop"
      title={
        refused
          ? "Someone changed this setting first. Nothing was saved"
          : "Someone changed this setting while you had it open"
      }
    >
      <p className="mt-1">
        {refused
          ? "Someone else changed this setting between the value you were shown and the moment you pressed Save."
          : "Someone else changed this setting since you opened this form. Nothing you chose has been sent."}
      </p>
      {refused && serverSaid && <p className="mt-1">The server said: {serverSaid}</p>}
      <p className="mt-2">
        It is now <span className="font-semibold">{shown(field.value)}</span> (
        {settingState(field).label}).
        {field.note && <> Their reason: &ldquo;{field.note}&rdquo;</>}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" onClick={onTakeTheirs} className={SECONDARY_BUTTON}>
          Use their value
        </button>
        <button type="button" onClick={onKeepMine} className={SECONDARY_BUTTON}>
          Keep mine and replace theirs
        </button>
        <button type="button" onClick={onDiscard} className={SECONDARY_BUTTON}>
          Discard my change
        </button>
      </div>
    </NoticeBox>
  );
}
