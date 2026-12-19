"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Check, CheckCircle2, TriangleAlert } from "lucide-react";

import { useAdminAccess } from "@/app/admin/access";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { StatusPill } from "@/components/console/statusPill";
import {
  Disclosure,
  PRIMARY_BUTTON,
  ProblemNotice,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCountOf,
} from "@/components/ui";
import { useCheckSetup } from "@/lib/api/engineSetup";
import { useEngineSwitch, type EngineSwitch, type SwitchEngine } from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

import { SwitchDrawer } from "../SwitchDrawer";
import { EngineGone } from "./EngineGone";
import { SetupStep } from "./SetupStep";
import { TryOneAgent } from "./TryOneAgent";

const BACK = { href: "/admin/ops/engine", label: "All engines" };

/**
 * Getting one engine ready: a numbered list, each step holding the very controls that finish
 * it. Beside it, asking whether it answers and trying it with one agent; then the switch.
 *
 * The steps, what each is made of and whether it is done are the server's
 * (`ops/engine_switch.readiness`), so nothing here knows one engine from another.
 */
export function EngineSetupScreen({ name }: { name: string }) {
  const query = useEngineSwitch();
  // A read that fails keeps the page: a key half typed into a step would go with it.
  const state = query.data;
  const current = query.error === null;
  const engine = state?.engines.find((found) => found.engine === name);
  return (
    <PageStack>
      {engine && state ? (
        <>
          {!current && (
            <Panel>
              <ProblemNotice error={query.error} onRetry={() => void query.refetch()} />
            </Panel>
          )}
          <Setup engine={engine} state={state} current={current} />
        </>
      ) : (
        <>
          <PageTop back={BACK} />
          <Panel>
          {query.error !== null ? (
            <ProblemNotice error={query.error} onRetry={() => void query.refetch()} />
          ) : query.isLoading ? (
            <Skeleton rows={5} label="Loading the set-up steps" />
          ) : (
            <p className="text-body text-ink">There is no engine by this name.</p>
          )}
          </Panel>
        </>
      )}
    </PageStack>
  );
}

function Setup({
  engine,
  state,
  current,
}: {
  engine: SwitchEngine;
  state: EngineSwitch;
  /** The last read worked. "Ready" from an older one is not what anybody should switch on. */
  current: boolean;
}) {
  const settings = useAdminAccess("platform:config", "change platform configuration");
  const secrets = useAdminAccess("platform:secrets", "install or rotate credentials");
  const [switching, setSwitching] = useState(false);
  const done = engine.checks.filter((check) => check.ok).length;
  // Decided once: finishing a step must not fold it away under the hand that finished it.
  const asked = useSearchParams().get("step");
  const [firstOpen] = useState(() => asked ?? engine.checks.find((check) => !check.ok && !check.optional)?.code);
  useEffect(() => {
    if (asked !== null) goTo(asked);
  }, [asked]);
  const next = engine.checks.find((check) => !check.ok && !check.optional);
  const moving = state.run?.status === "running" || state.run?.status === "paused";
  const inUse = state.engines.find((other) => other.selected);
  return (
    <>
      <PageTop
        back={BACK}
        title={engine.label}
        status={
          <>
            {engine.selected && <StatusPill tone="ok">In use</StatusPill>}
            {engine.ready && !engine.selected ? (
              <StatusPill tone="ok">Ready</StatusPill>
            ) : (
              next && (
                <StatusPill tone={engine.selected ? "warn" : "neutral"}>
                  {`${done} of ${engine.checks.length} done`}
                </StatusPill>
              )
            )}
          </>
        }
        summary={
          <>
            {next && (
              <>
                Next: <b>{next.label}</b>.{" "}
              </>
            )}
            {engine.selected
              ? "What this engine runs on. A change here reaches the next call."
              : engine.agents > 0
                ? `${formatCountOf(engine.agents, "agent")} on it. A change here reaches their next call.`
                : "Nothing here changes a call until you switch to it."}
          </>
        }
        actions={
          !engine.selected && current && engine.ready ? (
            <button type="button" className={PRIMARY_BUTTON} onClick={() => setSwitching(true)}>
              Switch to {engineInSentence(engine.label)}
            </button>
          ) : (
            next && (
              <button type="button" className={PRIMARY_BUTTON} onClick={() => goTo(next.code)}>
                Go to the next step
              </button>
            )
          )
        }
      />

      <PageColumns
        side={
          <>
            <Panel>
              <CheckNow engine={engine} />
            </Panel>
            {!engine.selected && inUse && (
              <Panel>
                <TryOneAgent engine={engine} inUse={inUse} moving={moving} />
              </Panel>
            )}
            {!engine.selected && <EngineGone engine={engine} moving={moving} />}
          </>
        }
      >
        <Panel>
          <ol aria-label="Set-up steps" className="divide-y divide-line">
            {engine.checks.map((check, index) => (
              <li
                key={check.code}
                id={stepId(check.code)}
                className="relative scroll-mt-4 first:-mt-3.5 last:-mb-3.5"
              >
                <StepMark number={index + 1} done={check.ok} />
                {/* The number stands where the chevron would; the button at the end says what a press does. */}
                <Disclosure
                  variant="row"
                  title={check.label}
                  subtitle={check.ok ? undefined : check.missing}
                  status={
                    <span className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1.5">
                      <StatusPill tone={check.ok ? "ok" : check.optional ? "neutral" : "warn"}>
                        {check.ok ? "Done" : check.optional ? "Optional" : "To do"}
                      </StatusPill>
                      <span aria-hidden className={`${SECONDARY_BUTTON_SM} pointer-events-none max-sm:hidden`}>
                        <span className="group-open:hidden">{check.ok ? "Open" : "Set up"}</span>
                        <span className="hidden group-open:inline">Close</span>
                      </span>
                    </span>
                  }
                  className="[&>div]:px-0! [&>summary]:-mx-2 [&>summary]:pr-2! [&>summary]:pl-11! [&>summary>svg]:hidden sm:[&>div]:pl-9!"
                  defaultOpen={check.code === firstOpen}
                >
                  <div className="space-y-5">
                    <SetupStep engine={engine.engine} check={check} settings={settings} secrets={secrets} />
                    {check.ok && next && (
                      <button type="button" className={SECONDARY_BUTTON} onClick={() => goTo(next.code)}>
                        Next: {next.label}
                      </button>
                    )}
                  </div>
                </Disclosure>
              </li>
            ))}
          </ol>
        </Panel>
      </PageColumns>

      {switching && <SwitchDrawer engine={engine} onClose={() => setSwitching(false)} />}
    </>
  );
}

/** The step's number, or a tick once it is done. The word beside it says the same. */
function StepMark({ number, done }: { number: number; done: boolean }) {
  return (
    <span
      aria-hidden
      className={`pointer-events-none absolute left-0 top-3.5 grid size-6 place-items-center rounded-full text-meta font-semibold tabular-nums ${
        done ? "bg-brand-strong text-white" : "border-[1.5px] border-ink/25 text-ink"
      }`}
    >
      {done ? <Check className="size-3.5" strokeWidth={3} /> : number}
    </span>
  );
}

/** Opens a step, even one the reader has folded away, and puts them on it. */
function goTo(code: string): void {
  const details = document.getElementById(stepId(code))?.querySelector("details");
  if (!details) return;
  details.open = true;
  details.scrollIntoView?.({ block: "start" });
  details.querySelector("summary")?.focus({ preventScroll: true });
}

function stepId(code: string): string {
  return `step-${code}`;
}

/** Saved is not the same as working: this asks each account, now. */
function CheckNow({ engine }: { engine: SwitchEngine }) {
  const check = useCheckSetup(engine.engine);
  const feedback = useActionFeedback(check, { errorDisplay: "inline" });
  return (
    <section className="space-y-3" aria-labelledby="engine-check">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="engine-check" className="text-heading text-ink">
            Does it answer?
          </h2>
          <p className="mt-0.5 text-body text-ink-muted">
            Asks each account now. No call is placed.
          </p>
        </div>
        <ActionButton
          variant="secondary"
          status={feedback.status}
          pendingLabel="Asking…"
          successLabel="Asked"
          onClick={() => feedback.run()}
        >
          Check now
        </ActionButton>
      </div>
      {check.error !== null && <ProblemNotice error={check.error} />}
      {check.data && (
        <div role="status">
          <ul className="divide-y divide-line">
            {check.data.results.map((result) => (
              <li key={result.label} className="flex items-start gap-2.5 py-3 text-body last:pb-0">
                {result.ok ? (
                  <CheckCircle2 aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand-strong" />
                ) : (
                  <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
                )}
                <span className="min-w-0 text-ink-muted [overflow-wrap:anywhere]">
                  <span className="font-semibold text-ink">{result.label}.</span> {result.said}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
