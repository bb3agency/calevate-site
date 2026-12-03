"use client";

/**
 * ONE PHONE NUMBER, AND THE THREE FACTS THAT DECIDE WHETHER IT RINGS ANYTHING.
 *
 * Primary job: *say who answers this number, and let an operator change it.*
 *
 * The row exists as its own module because it carries the whole of D-576. Until it
 * shipped, `phone_numbers.agent_id` had exactly one writer and it was the INSERT — no
 * screen, no route and no service ever moved it afterwards — so every number on this
 * platform was attached to nobody while every console row looked complete. The publish of
 * the client's receptionist reported success and the phone did not ring.
 *
 * Two states are therefore printed as the loudest thing on the row, in this order:
 *
 * 1. **Nobody answers it.** Foreground, never disclosed (UX §3: high consequence never
 *    discloses), with the picker that fixes it on the same row rather than behind a menu.
 * 2. **The voice platform has no handle for it** (`engine_linked`), which is D-537's half
 *    of the same sentence: an agent attached to such a number still cannot answer it.
 *
 * The agent picker is a native `<select>` inside its own `<label>` — implicit association,
 * because two rows editing two records on one screen collide on any id scheme (UX §8.1).
 */

import { useState } from "react";
import { FileX, PhoneOff } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { GiveUpDialog } from "@/components/admin/giveUpDialog";
import { RowMenu } from "@/components/arc/menu";
import {
  FIELD_INLINE,
  FIELD_LABEL,
  ProblemNotice,
  formatPhone,
} from "@/components/ui";
import type { components } from "@/lib/api/schema";
import {
  useSetNumberAgent,
  useSetNumberEngineRef,
  type TenantNumberCost,
} from "@/lib/api/numbers";
import { useWorkspaceForget } from "@/lib/api/engineWorkspaces";
import { withoutPadding } from "@/lib/numberDisplay";
import { resetIfSettled } from "@/app/admin/resetIfSettled";

import { StatusPill } from "@/components/admin/kit";

type Agent = components["schemas"]["AgentOut"];

/** No agent, spelled as a wire value the `<select>` can hold. Empty string is the one
 *  option value a native select renders without inventing a sentinel id. */
const DETACHED = "";

export function NumberRow({
  number,
  tenantId,
  agents,
  agentsFailed,
  canWrite,
  onRelease,
}: {
  number: TenantNumberCost;
  tenantId: string;
  /** The tenant's agents, or undefined while we have no answer — never an empty array
   *  standing in for one (`tests/surfaceStatesGuard.test.ts`). */
  agents: Agent[] | undefined;
  agentsFailed: boolean;
  canWrite: boolean;
  /** Take it off this client: kept in our account, or given up for good. */
  onRelease: (keep: boolean) => void;
}) {
  const attach = useSetNumberAgent(tenantId);
  const link = useSetNumberEngineRef(tenantId);
  const forget = useWorkspaceForget(tenantId);
  // Inline throughout: each write's refusal and the server's outcome sentence sit on the
  // row, beside the control that sent it. The select has no face of its own, so its
  // pending state is the "Saving…" beside it.
  useActionFeedback(attach, { errorDisplay: "inline" });
  const linkFeedback = useActionFeedback(link, { errorDisplay: "inline" });
  const forgetFeedback = useActionFeedback(forget, { errorDisplay: "inline" });
  const [ref, setRef] = useState("");
  const [forgetting, setForgetting] = useState(false);

  // Any agent can hold a number; it does what the agent does (an agent that only makes
  // calls calls out from it). Deleted agents are excluded: archiving RELEASES an agent's
  // numbers on purpose.
  const answering = agents?.filter((agent) => agent.status !== "archived");

  return (
    <li className="space-y-3 py-3.5 text-body sm:px-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-mono text-body font-medium text-ink">{formatPhone(number.e164)}</span>
        <StatusPill>{number.series}</StatusPill>
        <span className="text-meta text-ink-muted">
          {number.engine_owned ? "we bought it" : "the client's own connection"}
          {number.engine_owned && number.monthly_rental_usd
            ? ` · $${withoutPadding(number.monthly_rental_usd)} / month`
            : ""}
          {number.released ? " · released — no longer charged" : ""}
        </span>
        {!number.released && number.held_by && !number.usable_now && (
          <StatusPill tone="warn">Held by {number.held_by}</StatusPill>
        )}
        {number.platform_held && (
          <StatusPill tone="warn">Calevate&apos;s number, not moved yet</StatusPill>
        )}
        {/* A number the voice platform holds is released from its workspace panel
            (`EngineNumberActions`), the one path that also checks which workspace holds it.
            That panel lists only numbers the platform still holds, so a number it has lost
            can only have our record released here. */}
        {!number.released && number.on_engine && canWrite && (
          <span className="ml-auto">
            <RowMenu
              label={formatPhone(number.e164)}
              items={[
                {
                  id: "forget",
                  label: "Take it back",
                  tone: "danger",
                  icon: <FileX aria-hidden className="h-4 w-4" />,
                  onSelect: () => {
                    resetIfSettled(forget);
                    setForgetting(true);
                  },
                },
              ]}
            />
          </span>
        )}
        {number.engine_owned && !number.released && !number.on_engine && canWrite && (
          <span className="ml-auto">
            <RowMenu
              label={formatPhone(number.e164)}
              items={[
                {
                  id: "take-back",
                  label: "Take it back",
                  icon: <FileX aria-hidden className="h-4 w-4" />,
                  onSelect: () => onRelease(true),
                },
                {
                  id: "release",
                  label: "Give it up for good",
                  tone: "danger",
                  icon: <PhoneOff aria-hidden className="h-4 w-4" />,
                  onSelect: () => onRelease(false),
                },
              ]}
            />
          </span>
        )}
      </div>

      {forgetting && (
        <GiveUpDialog
          title={`Take ${formatPhone(number.e164)} back`}
          confirmLabel="Take it back"
          pendingLabel="Taking it back…"
          status={forgetFeedback.status}
          error={forget.error}
          onCancel={() => setForgetting(false)}
          onConfirm={(knowingly) =>
            forget.mutate({ numberId: number.id, knowingly }, { onSuccess: () => setForgetting(false) })
          }
        >
          <p>
            This client stops using and paying for it. If the number is still held, it comes back
            to Calevate&apos;s account with the same digits, free to give again.
          </p>
        </GiveUpDialog>
      )}

      {!number.released && (
        <div className="space-y-2">
          {/* THE SENTENCE THAT WAS MISSING FROM EVERY SCREEN. It is a fact, not a
              warning tone, and it is stated before the control that changes it. */}
          {/* `answers` is the server's verdict through the rule the platform attachment
              follows: since D-1019 a number set to an agent rings only through a live line,
              so the agent's name alone is not "answered by". */}
          <p className={number.answers ? "text-meta text-ink-muted" : "text-meta font-medium text-warn"}>
            {number.answers && number.agent_name
              ? `Answered by ${number.agent_name}${number.line_name ? ` on the line ${number.line_name}` : ""}.`
              : number.agent_name
                ? (number.silent_reason ?? `Set to ${number.agent_name}, but nothing answers it.`)
                : "No agent answers this number. A call to it reaches nobody — publishing an agent will report success and this phone will not ring."}
          </p>
          {number.held_by && !number.usable_now && (
            <p className="text-meta text-ink-muted">
              Calls run elsewhere now, so nobody can call out from it. It rings only while{" "}
              {number.held_by} answers it.
            </p>
          )}
          {attach.error && <ProblemNotice error={attach.error} />}
          {agentsFailed ? (
            <p className="text-meta text-ink-muted">
              We could not read this client&apos;s agents, so the choice cannot be offered
              right now. Reload the page to try again.
            </p>
          ) : answering === undefined ? (
            <p className="text-meta text-ink-muted">Reading this client&apos;s agents…</p>
          ) : (
            <label className="flex flex-wrap items-end gap-2">
              <span className="flex min-w-0 max-w-full flex-col gap-1">
                <span className={FIELD_LABEL}>Answered by</span>
                <select
                  className={FIELD_INLINE}
                  value={number.agent_id ?? DETACHED}
                  disabled={!canWrite || attach.isPending}
                  onChange={(ev) =>
                    attach.mutate({
                      numberId: number.id,
                      agentId: ev.target.value === DETACHED ? null : ev.target.value,
                    })
                  }
                >
                  <option value={DETACHED}>Nobody — this number does not ring</option>
                  {answering.map((agent) => (
                    <option key={agent.id} value={agent.id}>
                      {agent.name}
                      {agent.status === "live" ? "" : ` (${agent.status})`}
                    </option>
                  ))}
                </select>
              </span>
              {attach.isPending && <span className="text-meta text-ink-muted">Saving…</span>}
            </label>
          )}
          {/* The server's own counts, never a cheerier sentence composed here: "we told
              the platform and it refused" and "the platform now answers" are different
              outcomes and an operator has to be able to tell them apart. */}
          {attach.data && (
            <p className="text-meta text-ink-muted">{attachedSentence(attach.data)}</p>
          )}
        </div>
      )}

      {!number.engine_linked && !number.released && (
        <div className="max-w-xl space-y-2 border-l-2 border-warn pl-3">
          <p className="text-meta text-ink-muted">
            The voice platform has no handle for this number, so no agent can answer it —
            publishing one will report success and the phone will not ring. Paste the
            identifier from the voice platform&apos;s own number list.
          </p>
          {link.error && <ProblemNotice error={link.error} />}
          <div className="flex flex-wrap gap-2">
            <input
              aria-label={`Voice platform identifier for ${formatPhone(number.e164)}`}
              className={`flex-1 basis-80 font-mono ${FIELD_INLINE}`}
              value={ref}
              disabled={!canWrite}
              onChange={(ev) => setRef(ev.target.value.trim())}
              placeholder="3c90c3cc0d444b5088888dd25736052a"
            />
            <ActionButton
              variant="secondary"
              status={linkFeedback.status}
              pendingLabel="Linking…"
              successLabel="Linked"
              disabled={!canWrite || !ref}
              onClick={() => link.mutate({ numberId: number.id, ref })}
            >
              Link and route
            </ActionButton>
          </div>
          {link.data && (
            <p className="text-meta text-ink-muted">
              {link.data.failed > 0
                ? "Recorded, but the voice platform refused the routing — the number is not answering yet."
                : link.data.bound > 0
                  ? "Recorded, and the agent is now set to answer it."
                  : "Recorded. It will start answering when the agent is published."}
            </p>
          )}
        </div>
      )}
    </li>
  );
}

type Attached = components["schemas"]["NumberAgentOut"];

/** What the platform was told, in the server's own outcome words (D-576, D-691). A
 *  platform that attaches numbers through its own API reports `platform_attachment`; the
 *  others report the binding counts. */
function attachedSentence(data: Attached): string {
  switch (data.platform_attachment) {
    case "partial":
    case "refused":
      return "Saved, but the voice platform did not take it — this number may be answered by another agent or none. The daily number check tries again.";
    case "applied":
    case "unchanged":
      return "Saved, and the voice platform now agrees which agent answers this number.";
    default:
      break;
  }
  if (data.failed > 0) {
    return "Saved, but the voice platform refused the routing — this number is not answering yet.";
  }
  if (data.bound > 0) return "Saved, and the voice platform now answers this number with that agent.";
  if (data.released > 0) return "Saved, and the voice platform no longer answers this number.";
  return "Saved. It will start answering when that agent is published.";
}
