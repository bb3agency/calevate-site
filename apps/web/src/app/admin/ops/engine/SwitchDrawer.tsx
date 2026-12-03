"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { configHref } from "@/app/admin/ops/config/configSections";
import { HAIRLINE_LIST } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Drawer } from "@/components/console/drawer";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON,
  Skeleton,
  formatCountOf,
  formatPhone,
} from "@/components/ui";
import {
  useStartSwitch,
  useSwitchPreview,
  type SwitchEngine,
  type SwitchPreview,
} from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

/** "Kavitha", or "Kavitha, a Telugu voice speaking Hindi" when it is not the agent's own. */
export function newVoice(
  agent: Pick<SwitchPreview["agents"][number], "new_voice" | "new_voice_language" | "language">,
): string {
  if (agent.new_voice_language === null || agent.language === null) return agent.new_voice ?? "";
  return `${agent.new_voice}, whose own language is ${agent.new_voice_language}, not ${agent.language}`;
}

/** "Hindi", "Hindi or Tamil". */
function listed(names: readonly string[]): string {
  return new Intl.ListFormat("en-IN", { type: "disjunction" }).format(names);
}

/**
 * What switching to one engine would do, then the switch itself. The preview is read when the
 * drawer opens and the button stays shut until it has answered, so nobody switches unseen.
 */
export function SwitchDrawer({ engine, onClose }: { engine: SwitchEngine; onClose: () => void }) {
  const preview = useSwitchPreview(engine.engine);
  const start = useStartSwitch();
  const feedback = useActionFeedback(start, {
    errorDisplay: "inline",
    successToast: `Switched to ${engineInSentence(engine.label)}`,
    successDescription: "Agents are moving one at a time.",
  });
  const [reason, setReason] = useState("");
  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);
  const said = reason.trim();
  const name = engineInSentence(engine.label);
  return (
    <Drawer
      open
      width="lg"
      onClose={onClose}
      dirty={said.length > 0 && feedback.status === "idle"}
      title={`Switch to ${name}`}
      description="New calls go there as each agent is moved. Nothing is hung up."
      footer={
        <>
          <ActionButton variant="secondary" onClick={onClose} disabled={start.isPending}>
            Cancel
          </ActionButton>
          <ActionButton
            status={feedback.status}
            pendingLabel="Switching…"
            disabled={preview.data === undefined || said.length < 3}
            onClick={() => feedback.run({ to: engine.engine, reason: said })}
          >
            Switch to {name}
          </ActionButton>
        </>
      }
    >
      <div className="space-y-6">
        {preview.error !== null && (
          <ProblemNotice error={preview.error} onRetry={() => void preview.refetch()} />
        )}
        {preview.isLoading && <Skeleton rows={4} label="Checking what would move" />}
        {preview.data && <Preview preview={preview.data} onLeave={onClose} />}
        <label className="block">
          <span className={FIELD_LABEL}>Why</span>
          <input
            type="text"
            value={reason}
            maxLength={300}
            onChange={(event) => setReason(event.target.value)}
            className={FIELD}
          />
          <span className={FIELD_HINT}>Kept in the audit log.</span>
        </label>
        {start.error !== null && <ProblemNotice error={start.error} />}
      </div>
    </Drawer>
  );
}

function Preview({ preview, onLeave }: { preview: SwitchPreview; onLeave: () => void }) {
  const to = engineInSentence(preview.to_label);
  const blocked = preview.agents.filter((agent) => agent.blocked !== null);
  const voices = preview.agents.filter((agent) => agent.new_voice !== null);
  const accents = [
    ...new Set(voices.flatMap((agent) => (agent.new_voice_language ? [agent.language ?? ""] : []))),
  ];
  return (
    <div className="space-y-6">
      <p className="text-body text-ink">
        {formatCountOf(preview.agents_total, "agent")} to move.
        {preview.calls_running > 0 &&
          ` ${formatCountOf(preview.calls_running, "call")} running now will finish where they are.`}
      </p>

      {preview.numbers_total > 0 && (
        <section aria-labelledby="switch-numbers" className="space-y-3">
          <h3 id="switch-numbers" className="text-body font-semibold text-ink">
            {formatCountOf(preview.numbers_total, "number")} {to} cannot use
          </h3>
          <NoticeBox tone="warn">
            <p>
              They keep ringing on the engine that holds them, for as long as it answers. A
              campaign uses another of the client&apos;s numbers on {to}, or stops if there is
              none. Give each client a number there, then put their line on it.
            </p>
          </NoticeBox>
          <ul className={HAIRLINE_LIST}>
            {preview.numbers.map((number) => (
              <li
                key={number.number_id}
                className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3"
              >
                <div className="min-w-0">
                  <p className="text-body tabular-nums text-ink">{formatPhone(number.e164)}</p>
                  <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">
                    {number.client}
                    {number.answered_by ? `, answered by ${number.answered_by}` : ""}
                    {number.calls_for ? `, calls for ${number.calls_for}` : ""}. Held by{" "}
                    {number.held_by}.
                  </p>
                </div>
                <Link
                  href={`/admin/tenants/${number.tenant_id}/numbers?add=${preview.to}`}
                  className="text-body font-medium text-ink underline underline-offset-4"
                  aria-label={`Open ${number.client} to add a number`}
                >
                  Add a number
                </Link>
              </li>
            ))}
          </ul>
          {preview.numbers.length < preview.numbers_total && (
            <p className="text-meta text-ink-muted">
              The first {preview.numbers.length} are listed.
            </p>
          )}
        </section>
      )}

      {preview.trial_number_left !== null && (
        <NoticeBox tone="warn" title="Free-trial test calls will stop">
          <p className="mt-1">
            They ring from {formatPhone(preview.trial_number_left)}, which {to} does not hold. After switching,{" "}
            <Link
              href={configHref("calling-limits", { setting: "trial_caller_number" })}
              className="font-medium text-ink underline underline-offset-4"
            >
              choose a trial number
            </Link>{" "}
            held there.
          </p>
        </NoticeBox>
      )}

      {blocked.length > 0 && (
        <section aria-labelledby="switch-blocked" className="space-y-2">
          <h3 id="switch-blocked" className="text-body font-semibold text-ink">
            {formatCountOf(blocked.length, "agent")} cannot move yet
          </h3>
          <ul className={HAIRLINE_LIST}>
            {blocked.map((agent) => (
              <li key={agent.agent_id} className="space-y-1 py-3">
                <p className="text-body text-ink [overflow-wrap:anywhere]">
                  {agent.agent}, {agent.client}
                </p>
                <p className="text-meta text-ink-muted">{agent.blocked}</p>
              </li>
            ))}
          </ul>
          <p className="text-meta text-ink-muted">They stay on their engine until you fix this.</p>
        </section>
      )}

      {voices.length > 0 && (
        <section aria-labelledby="switch-voices" className="space-y-2">
          <h3 id="switch-voices" className="text-body font-semibold text-ink">
            {formatCountOf(voices.length, "agent")} will sound different
          </h3>
          <ul className={HAIRLINE_LIST}>
            {voices.map((agent) => (
              <li
                key={agent.agent_id}
                className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-3"
              >
                <span className="min-w-0 text-body text-ink [overflow-wrap:anywhere]">
                  {agent.agent}, {agent.client}
                </span>
                <span className="text-meta text-ink-muted">
                  {agent.voice ?? "Its voice"} becomes {newVoice(agent)}
                </span>
              </li>
            ))}
          </ul>
          <p className="text-meta text-ink-muted">Going back gives each its own voice again.</p>
          {accents.length > 0 && (
            <NoticeBox
              tone="warn"
              title={`No ${listed(accents)} voice is switched on for ${to}`}
              action={
                <Link
                  href={`/admin/ops/engine/${preview.to}?step=voices`}
                  className={SECONDARY_BUTTON}
                  onClick={onLeave}
                >
                  Choose voices
                </Link>
              }
            >
              <p className="mt-1">Those agents will speak with another language&apos;s accent.</p>
            </NoticeBox>
          )}
        </section>
      )}
    </div>
  );
}
