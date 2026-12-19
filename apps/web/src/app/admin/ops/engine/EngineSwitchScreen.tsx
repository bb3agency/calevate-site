"use client";

import Link from "next/link";
import { useState } from "react";

import { Checklist } from "@/components/console/checklist";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import {
  NoticeBox,
  PRIMARY_BUTTON,
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCountOf,
  formatIST,
} from "@/components/ui";
import {
  useEngineSwitch,
  useClientsToMove,
  type EngineSwitch,
  type SwitchEngine,
} from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

import { SwitchDrawer } from "./SwitchDrawer";
import { SwitchProgress } from "./SwitchProgress";

/**
 * Which voice engine runs, and changing it.
 *
 * One question leads: what is running now, is it answering, and what is left of its set-up.
 * Then the switch under way, if there is one. The other engines stand beside it.
 */
export function EngineSwitchScreen() {
  const query = useEngineSwitch();
  // A read that fails keeps the last answer; it is withheld, because "ready" from a minute ago
  // is exactly what nobody should switch on.
  const state = query.error === null ? query.data : undefined;
  return (
    <PageStack>
      <PageTop summary="One engine places and answers every call. Calls in progress finish where they are." />
      {query.error !== null && (
        <Panel>
          <ProblemNotice error={query.error} onRetry={() => void query.refetch()} />
        </Panel>
      )}
      {query.isLoading ? (
        <Panel>
          <Skeleton rows={5} label="Loading the engines" />
        </Panel>
      ) : (
        state !== undefined && <Board state={state} />
      )}
    </PageStack>
  );
}

function Board({ state }: { state: EngineSwitch }) {
  const [choosing, setChoosing] = useState<SwitchEngine | null>(null);
  const inUse = state.engines.find((engine) => engine.selected);
  const others = state.engines.filter((engine) => !engine.selected);
  const open = state.run?.status === "running" || state.run?.status === "paused";
  const ready = others.find((engine) => engine.ready && !engine.held);
  return (
    <>
      <PageColumns
        side={
          <Panel>
            <section aria-labelledby="engine-others" className="space-y-3">
              <h2 id="engine-others" className="text-heading text-ink">
                Other engines
              </h2>
              <ul className="divide-y divide-line">
                {others.map((engine) => (
                  <EngineRow key={engine.engine} engine={engine} onChoose={() => setChoosing(engine)} />
                ))}
              </ul>
            </section>
          </Panel>
        }
      >
        {inUse && (
          <InUse engine={inUse} ready={ready} moving={open} onSwitch={setChoosing} />
        )}

        {state.run && (
          <Panel>
            <SwitchProgress
              run={state.run}
              goBack={others.find((engine) => engine.engine === state.run?.from_engine) ?? null}
              onGoBack={setChoosing}
            />
          </Panel>
        )}

        {inUse && <NumbersToReplace inUse={inUse} />}
      </PageColumns>

      {choosing && <SwitchDrawer engine={choosing} onClose={() => setChoosing(null)} />}
    </>
  );
}

/** The engine that carries every call: whether it answers, and what is left of its set-up. */
function InUse({
  engine,
  ready,
  moving,
  onSwitch,
}: {
  engine: SwitchEngine;
  /** Another engine that could take the calls instead. */
  ready: SwitchEngine | undefined;
  /** A switch is under way, so another one is not offered here. */
  moving: boolean;
  onSwitch: (engine: SwitchEngine) => void;
}) {
  const next = engine.checks.find((check) => !check.ok && !check.optional);
  const step = (code: string) => `/admin/ops/engine/${engine.engine}?step=${code}`;
  return (
    <Panel>
      <section aria-labelledby="engine-in-use" className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 id="engine-in-use" className="text-heading text-ink">
                {engine.label}
              </h2>
              <StatusPill tone={engine.held ? "stop" : "ok"}>
                {engine.held ? "Not answering" : "In use"}
              </StatusPill>
            </div>
            <p className="text-body text-ink-muted">{agentsLine(engine)}</p>
          </div>
          <Link href={`/admin/ops/engine/${engine.engine}`} className={SECONDARY_BUTTON}>
            Open its settings
          </Link>
        </div>
        {engine.held && (
          <NoticeBox
            tone="stop"
            title={`${engine.label} is not answering${
              engine.held_since ? ` since ${formatIST(engine.held_since)}` : ""
            }`}
            action={
              ready &&
              !moving && (
                <button type="button" className={PRIMARY_BUTTON} onClick={() => onSwitch(ready)}>
                  Switch to {engineInSentence(ready.label)}
                </button>
              )
            }
          >
            <p className="mt-1">
              Outgoing calls wait and start again by themselves.
              {ready ? ` ${ready.label} is ready if you would rather not wait.` : ""}
            </p>
          </NoticeBox>
        )}
        {engine.checks.length > 0 && (
          <Checklist
            label={`Set up ${engineInSentence(engine.label)}`}
            emphasizeNext
            foldDone
            items={engine.checks.map((check) => ({
              id: check.code,
              label: check.label,
              state: check.ok ? "done" : "todo",
              detail: check.ok ? undefined : check.missing,
              action: (
                <Link
                  href={step(check.code)}
                  // One filled button a page: while it is down, that is the switch above.
                  className={check === next && !engine.held ? PRIMARY_BUTTON_SM : SECONDARY_BUTTON_SM}
                  aria-label={`${check.ok ? "Open" : "Set up"}: ${check.label}`}
                >
                  {check.ok ? "Open" : "Set up"}
                </Link>
              ),
            }))}
          />
        )}
      </section>
    </Panel>
  );
}

/** What a switch leaves to a person: a number cannot move. Who, and what next, is New numbers'. */
function NumbersToReplace({ inUse }: { inUse: SwitchEngine }) {
  const left = useClientsToMove(inUse.engine);
  if (left.error !== null) {
    return (
      <Panel>
        <ProblemNotice error={left.error} onRetry={() => void left.refetch()} />
      </Panel>
    );
  }
  if (!left.data || left.data.clients === 0) return null;
  return (
    <Panel>
      <section aria-labelledby="engine-numbers" className="space-y-3">
        <h2 id="engine-numbers" className="text-heading text-ink">
          {formatCountOf(left.data.clients, "client")} not on a new number
        </h2>
        <p className="max-w-prose text-body text-ink-muted">
          {inUse.label} cannot use their old numbers
          {left.data.without === 0
            ? ""
            : left.data.without === left.data.clients
              ? ", and nobody has another yet"
              : `, and ${left.data.without} of them have no other yet`}
          .
        </p>
        <Link href="/admin/new-numbers" className={SECONDARY_BUTTON}>
          Open New numbers
        </Link>
      </section>
    </Panel>
  );
}

function agentsLine(engine: SwitchEngine): string {
  const here = `${formatCountOf(engine.agents, "agent")} on it.`;
  if (engine.left_behind === 0) return here;
  return `${here} ${engine.left_behind} moved away, still finishing a call or holding a number.`;
}

function EngineRow({
  engine,
  onChoose,
}: {
  engine: SwitchEngine;
  onChoose: () => void;
}) {
  const missing = engine.checks.filter((check) => !check.ok);
  const next = missing.find((check) => !check.optional);
  return (
    <li className="space-y-3 py-4 first:pt-0 last:pb-0">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-body font-semibold text-ink">{engine.label}</h3>
          <StatusPill tone={engine.ready ? "ok" : "neutral"}>
            {engine.ready
              ? "Ready"
              : `${engine.checks.length - missing.length} of ${engine.checks.length} done`}
          </StatusPill>
        </div>
        {next && (
          <p className="text-meta text-ink-muted">
            Next: {next.label}. {next.missing}
          </p>
        )}
        {(engine.agents > 0 || engine.left_behind > 0) && (
          <p className="text-meta text-ink-muted">{agentsLine(engine)}</p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-4">
        {engine.ready && (
          <button
            type="button"
            className={SECONDARY_BUTTON}
            onClick={onChoose}
            aria-label={`Switch to this: ${engine.label}`}
          >
            Switch to this
          </button>
        )}
        <Link
          href={`/admin/ops/engine/${engine.engine}`}
          className={engine.ready ? TEXT_ACTION : SECONDARY_BUTTON}
          aria-label={`${engine.ready ? "Open" : "Set up"} ${engine.label}`}
        >
          {engine.ready ? "Open" : "Set up"}
        </Link>
      </div>
    </li>
  );
}
