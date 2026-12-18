"use client";

/**
 * One configured action as one row: what it is in words, one switch, and "Manage".
 *
 * Split out of `Actions.tsx` (UX-DOCTRINE §6). Everything rare sits behind Manage — the
 * instructions the agent reads, a real test run, recent runs, changing it, removing it —
 * so a list of actions scans as a list rather than a toolbar per row (REDESIGN-2). The test
 * panel keeps its warning above the button, because a WhatsApp test really sends.
 */

import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { JsonViewer } from "@/components/arc/json-viewer";
import { ConfirmDialog } from "@/components/confirmDialog";
import { TEXT_ACTION, TEXT_ACTION_DANGER } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { Why } from "@/components/why";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  formatDecimal,
  formatIST,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  ToggleSwitch,
} from "@/components/ui";
import {
  ACTION_KIND_LABELS,
  PROVIDER_LABELS,
  RUN_SOURCE_LABELS,
  RUN_STATUS_LABELS,
  RUN_STATUS_NEXT,
  useActionLog,
  useDeleteAction,
  useSetActionEnabled,
  useTestAction,
  type ActionTool,
} from "@/lib/api/actions";
import type { Session } from "@/lib/api/client";
import { lookup } from "@/lib/lookup";
import { plainWords, wordsFor } from "@/lib/plainWords";

import { ActionForm } from "./ActionForm";
import { jobFor } from "./jobs";
import { KINDS, LEAD_FIELD_PREFIX } from "./params";
import { useSwitchOnWithheld, useWithheldFromViewAs } from "./viewAsWithheld";

// The kinds whose test needs a number to stand in for the caller's: one of the business's
// own (the server refuses any other for a WhatsApp or payment-link test).
const NEEDS_TEST_PHONE: readonly string[] = ["whatsapp", "payment_link", "crm", "caller_lookup"];

type Panel = "test" | "runs" | "edit" | null;

/** Actions that act in a connected account, and so stop when it is disconnected (the server
 * clears `credential_id` then, and refuses the action as `no_credential`). */
function needsAccount(tool: ActionTool): boolean {
  if (tool.kind === "caller_lookup") return tool.provider !== "api";
  return ["calendar", "sheets", "payment_link", "crm"].includes(tool.kind);
}

export function ToolRow({
  tool,
  agentId,
  session,
}: {
  tool: ActionTool;
  agentId: string;
  session: Session;
}) {
  const setEnabled = useSetActionEnabled(session, agentId);
  const onWithheld = useSwitchOnWithheld(session);
  const remove = useDeleteAction(session, agentId);
  useActionFeedback(setEnabled, { errorDisplay: "inline" });
  const removeFeedback = useActionFeedback(remove, { errorDisplay: "inline" });
  const [managing, setManaging] = useState(false);
  const [panel, setPanel] = useState<Panel>(null);
  // A kind this build has no form for is listed and removable, never offered for editing.
  const editableKind = KINDS.find((k) => k === tool.kind);
  const [confirmingRemoval, setConfirmingRemoval] = useState(false);
  const title = plainWords(tool.name);
  const job = jobFor(tool.kind)?.title ?? wordsFor(ACTION_KIND_LABELS, tool.kind);
  const provider =
    tool.provider && tool.kind !== "calendar"
      ? wordsFor(PROVIDER_LABELS, tool.provider)
      : null;
  const meta = [job, provider, tool.trigger === "after_call" ? "after the call" : null]
    .filter(Boolean)
    .join(" · ");
  const toggle = (next: Panel) => setPanel((p) => (p === next ? null : next));
  const accountless = needsAccount(tool) && tool.credential_id === null;

  return (
    <li className="py-3.5">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-body font-medium text-ink [overflow-wrap:anywhere]">
            {title}
            {accountless ? <StatusPill tone="warn">No account</StatusPill> : null}
          </p>
          <p className="text-meta text-ink-muted">{meta}</p>
          {accountless ? (
            <p className="text-meta text-ink-muted">
              <button
                type="button"
                className={TEXT_ACTION}
                disabled={!editableKind}
                onClick={() => {
                  setManaging(true);
                  setPanel("edit");
                }}
              >
                Choose an account
              </button>{" "}
              <Why inline>Its account was disconnected, so it does nothing on calls.</Why>
            </p>
          ) : null}
        </div>
        <div className="flex items-center gap-5">
          <ToggleSwitch
            label={<span className="sr-only">{title}</span>}
            checked={tool.enabled}
            disabled={setEnabled.isPending || (!tool.enabled && onWithheld !== null)}
            onChange={(next) => setEnabled.mutate({ toolId: tool.id, enabled: next })}
          />
          <button
            type="button"
            className={TEXT_ACTION}
            aria-expanded={managing}
            aria-label={`Manage ${tool.name}`}
            onClick={() => {
              setManaging((v) => !v);
              setPanel(null);
            }}
          >
            {managing ? "Done" : "Manage"}
          </button>
        </div>
      </div>
      {!tool.enabled && <RestrictionNote reason={onWithheld} />}
      {setEnabled.error ? <ProblemNotice error={setEnabled.error} /> : null}
      {/* While the dialog is open the refusal renders inside it, so it is not printed twice. */}
      {remove.error && !confirmingRemoval ? <ProblemNotice error={remove.error} /> : null}

      {managing ? (
        <div className="mt-3 space-y-3 border-l-2 border-line pl-4">
          <div>
            <p className="text-meta font-medium text-ink-muted">What your agent is told</p>
            <p className="text-body text-ink">{tool.description}</p>
          </div>
          <div className="flex flex-wrap gap-x-5">
            {editableKind ? (
              <button
                type="button"
                className={TEXT_ACTION}
                onClick={() => toggle("edit")}
                aria-expanded={panel === "edit"}
                aria-label={`Change ${tool.name}`}
              >
                Change
              </button>
            ) : null}
            <button
              type="button"
              className={TEXT_ACTION}
              onClick={() => toggle("test")}
              aria-expanded={panel === "test"}
            >
              Test it
            </button>
            <button
              type="button"
              className={TEXT_ACTION}
              onClick={() => toggle("runs")}
              aria-expanded={panel === "runs"}
              aria-label={`Recent runs of ${tool.name}`}
            >
              Recent runs
            </button>
            <button
              type="button"
              className={TEXT_ACTION_DANGER}
              onClick={() => setConfirmingRemoval(true)}
              aria-label={`Remove ${tool.name}`}
            >
              Remove
            </button>
          </div>
          {panel === "edit" && editableKind ? (
            <ActionForm
              kind={editableKind}
              agentId={agentId}
              session={session}
              existing={tool}
              onDone={() => setPanel(null)}
            />
          ) : null}
          {panel === "test" ? <TestPanel tool={tool} agentId={agentId} session={session} /> : null}
          {panel === "runs" ? <RunsPanel tool={tool} agentId={agentId} session={session} /> : null}
        </div>
      ) : null}

      {confirmingRemoval && (
        <ConfirmDialog
          title={`Remove the action “${tool.name}”?`}
          confirmLabel="Remove it"
          pendingLabel="Removing…"
          successLabel="Removed"
          status={removeFeedback.status}
          error={remove.error}
          onCancel={() => setConfirmingRemoval(false)}
          onConfirm={() =>
            remove.mutate(tool.id, { onSuccess: () => setConfirmingRemoval(false) })
          }
        >
          <p>
            It stops doing this at once. Anything sent stays sent.
          </p>
          <p>You can set it up again later, with the same credential.</p>
        </ConfirmDialog>
      )}
    </li>
  );
}

export function TestPanel({
  tool,
  agentId,
  session,
}: {
  tool: ActionTool;
  agentId: string;
  session: Session;
}) {
  const test = useTestAction(session, agentId);
  const testFeedback = useActionFeedback(test, { errorDisplay: "inline" });
  // A test sends the stored key to the address the action names; under view-as that waits
  // until the owner has switched the action on (`actions.test_unapproved`).
  const testWithheld = useWithheldFromViewAs(session, "actions.test_unapproved", "test an action the owner has not switched on");
  const testBlocked = tool.credential_id !== null && !tool.enabled ? testWithheld : null;
  // `tool.params` is a list of open dicts on the wire; read fields defensively (String())
  // rather than asserting onto a generated type (the wire-fixture guard bans that).
  // Values the agent collects, plus captured details: a test caller usually has no lead, so
  // a sample stands in for the detail (the server prefers a value it actually captured).
  const aiParams = tool.params.filter(
    (p) =>
      p.source === "ai" ||
      (p.source === "lead_var" && String(p.lead_var).startsWith(LEAD_FIELD_PREFIX)),
  );
  const [values, setValues] = useState<Record<string, string>>({});
  const [testPhone, setTestPhone] = useState("");
  const needsPhone = NEEDS_TEST_PHONE.includes(tool.kind);
  // A calendar action's times are read as YYYY-MM-DDTHH:MM (India time), which is exactly
  // what a datetime-local input produces; a free-text box let "tomorrow 5pm" through.
  const timeParams =
    tool.kind === "calendar"
      ? [tool.config.start_param, tool.config.end_param].filter((v) => typeof v === "string")
      : [];

  return (
    <div className="border-t border-line pt-3">
      <p className="text-xs font-medium text-ink">Test with sample values</p>
      <p className={FIELD_HINT}>
        Runs for real: messages send, bookings book.
      </p>
      <div className="mt-2 space-y-2">
        {needsPhone ? (
          <div>
            <label className="block">
              <span className={FIELD_LABEL}>Your number (stands in for the caller)</span>
              <input
                className={FIELD}
                type="tel"
                inputMode="tel"
                autoComplete="tel"
                value={testPhone}
                onChange={(e) => setTestPhone(e.target.value)}
                placeholder="+91 98765 43210"
              />
            </label>
            <span className={FIELD_HINT}>
              Tests go only to your own business numbers.
            </span>
          </div>
        ) : null}
        {aiParams.map((p) => {
          const nm = String(p.name);
          const isTime = timeParams.includes(nm);
          return (
            <div key={nm}>
              <label className="block">
                <span className={FIELD_LABEL}>{isTime ? `${nm} (India time)` : nm}</span>
                <input
                  className={FIELD}
                  type={isTime ? "datetime-local" : "text"}
                  value={values[nm] ?? ""}
                  onChange={(e) => setValues((v) => ({ ...v, [nm]: e.target.value }))}
                />
              </label>
            </div>
          );
        })}
      </div>
      <ActionButton
        variant="primary-sm"
        className="mt-2"
        status={testFeedback.status}
        pendingLabel="Running…"
        successLabel="Ran"
        disabled={testBlocked !== null}
        onClick={() => testFeedback.run({ toolId: tool.id, values, testPhone: testPhone.trim() || null })}
      >
        Run test
      </ActionButton>
      <RestrictionNote reason={testBlocked} />
      {test.isError ? <ProblemNotice error={test.error} /> : null}
      {test.data ? (
        <NoticeBox
          tone={test.data.ok ? "ok" : "warn"}
          title={lookup(RUN_STATUS_LABELS, test.data.status) ?? `Result: ${test.data.status}`}
        >
          {test.data.ok ? null : lookup(RUN_STATUS_NEXT, test.data.status) ? (
            <p>{lookup(RUN_STATUS_NEXT, test.data.status)}</p>
          ) : null}
          <Why label="Details">
            <JsonViewer value={test.data.payload} label="Test result" className="max-h-64 overflow-y-auto" />
          </Why>
        </NoticeBox>
      ) : null}
    </div>
  );
}

/** The action's recent runs — on calls, in the background and from tests — newest first. */
export function RunsPanel({
  tool,
  agentId,
  session,
}: {
  tool: ActionTool;
  agentId: string;
  session: Session;
}) {
  const runs = useActionLog(session, agentId, tool.id, true);
  return (
    <div className="border-t border-line pt-3">
      <p className="text-xs font-medium text-ink">Recent runs</p>
      {runs.isPending ? (
        <Skeleton rows={2} label="Loading recent runs…" />
      ) : runs.isError ? (
        <ProblemNotice error={runs.error} onRetry={() => void runs.refetch()} />
      ) : runs.data.length === 0 ? (
        <p className={FIELD_HINT}>It has not run yet.</p>
      ) : (
        <ul className="mt-1 divide-y divide-line text-xs">
          {runs.data.map((run) => (
            <li key={`${run.at}-${run.status}`} className="flex flex-wrap justify-between gap-2 py-1.5">
              <span className="text-ink">
                {wordsFor(RUN_STATUS_LABELS, run.status)}
              </span>
              <span className="text-ink-muted">
                {wordsFor(RUN_SOURCE_LABELS, run.source)} · {formatIST(run.at)}
                {run.duration_ms !== null ? ` · ${formatDecimal(run.duration_ms / 1000)} s` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
