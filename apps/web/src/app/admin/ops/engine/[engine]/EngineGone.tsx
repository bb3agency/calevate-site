"use client";

import { useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { GiveUpDialog } from "@/components/admin/giveUpDialog";
import { Panel } from "@/components/console/panel";
import { SECONDARY_BUTTON, formatCountOf } from "@/components/ui";
import { useEngineGone, useLeftOnEngine, type EngineLeft } from "@/lib/api/engineSetup";
import type { SwitchEngine } from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

/** `2 agents and 1 number`, leaving out what there is none of. */
function listed(left: EngineLeft): string {
  const parts = [
    left.routes > 0 && formatCountOf(left.routes, "agent"),
    left.numbers > 0 && formatCountOf(left.numbers, "number"),
  ].filter((part): part is string => part !== false);
  const last = parts.pop() ?? "";
  return parts.length > 0 ? `${parts.join(", ")} and ${last}` : last;
}

/**
 * For an engine that will never answer again: what our records still hold there, closed in one
 * press. Shown only while something is held, and shut while any agent's callers depend on it.
 */
export function EngineGone({ engine, moving }: { engine: SwitchEngine; moving: boolean }) {
  const left = useLeftOnEngine(engine.engine);
  const gone = useEngineGone(engine.engine);
  const feedback = useActionFeedback(gone, {
    errorDisplay: "inline",
    successToast: `${engine.label} is closed in our records`,
  });
  const [asking, setAsking] = useState(false);
  const held = left.data;
  if (!held || held.working + held.routes + held.numbers === 0) return null;
  const inUse = held.working > 0;
  return (
    <Panel>
      <section className="space-y-3" aria-labelledby="engine-gone">
        <div>
          <h2 id="engine-gone" className="text-heading text-ink">
            Still recorded here
          </h2>
          <p className="mt-0.5 max-w-prose text-body text-ink-muted">
            {inUse
              ? `Agents still work on ${engineInSentence(engine.label)}. If it has stopped for good, move them first.`
              : `${listed(held)}. If ${engineInSentence(engine.label)} has stopped for good, close them.`}
          </p>
        </div>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={inUse || moving}
          onClick={() => setAsking(true)}
        >
          This engine is gone
        </button>
        {asking && (
          <GiveUpDialog
            title={`Is ${engineInSentence(engine.label)} gone for good?`}
            confirmLabel="Close its records"
            anywayLabel="Close them anyway"
            pendingLabel="Closing…"
            status={feedback.status}
            error={gone.error}
            onCancel={() => setAsking(false)}
            onConfirm={(knowingly) => gone.mutate(knowingly, { onSuccess: () => setAsking(false) })}
          >
            <p className="text-ink">
              We close {listed(held)} in our records. This cannot be undone.
            </p>
            {held.numbers > 0 && <p>Clients stop paying for those numbers today.</p>}
            <p>
              {engine.label} is not told. If it still rents us a number, give that up in its own
              console.
            </p>
            <p>Our checks stop asking it.</p>
          </GiveUpDialog>
        )}
      </section>
    </Panel>
  );
}
