"use client";

import Link from "next/link";
import { useState } from "react";

import { ADMIN_PAGE, HAIRLINE_LIST, StatusPill } from "@/components/admin/kit";
import { PageHeader } from "@/components/console/pageHeader";
import { TEXT_ACTION } from "@/components/console/section";
import {
  NoticeBox,
  PRIMARY_BUTTON,
  ProblemNotice,
  SECONDARY_BUTTON,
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
 * One question leads: what is running now, and is it answering. Then the switch under way, if
 * there is one, and then each other engine with what it still needs.
 */
export function EngineSwitchScreen() {
  const query = useEngineSwitch();
  // A read that fails keeps the last answer; it is withheld, because "ready" from a minute ago
  // is exactly what nobody should switch on.
  const state = query.error === null ? query.data : undefined;
  return (
    <div className={ADMIN_PAGE}>
      <PageHeader description="One engine places and answers every call. Calls in progress finish where they are." />
      {query.error !== null && (
        <ProblemNotice error={query.error} onRetry={() => void query.refetch()} />
      )}
      {query.isLoading ? (
        <Skeleton rows={5} label="Loading the engines" />
      ) : (
        state !== undefined && <Board state={state} />
      )}
    </div>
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
      {state.locked_by_environment && (
        <NoticeBox tone="warn" title="The server's own settings name the engine">
          <p className="mt-1">Remove ENGINE from the server&apos;s .env file, then switch here.</p>
        </NoticeBox>
      )}

      {inUse && (
        <section aria-labelledby="engine-in-use" className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="engine-in-use" className="text-heading text-ink">
              {inUse.label}
            </h2>
            <StatusPill tone={inUse.held ? "stop" : "ok"}>
              {inUse.held ? "Not answering" : "In use"}
            </StatusPill>
          </div>
          <p className="text-body text-ink-muted">{agentsLine(inUse)}</p>
          <Link href={`/admin/ops/engine/${inUse.engine}`} className={TEXT_ACTION}>
            Open its settings
          </Link>
          {inUse.held && (
            <NoticeBox
              tone="stop"
              title={`${inUse.label} is not answering${
                inUse.held_since ? ` since ${formatIST(inUse.held_since)}` : ""
              }`}
              action={
                ready &&
                !open &&
                !state.locked_by_environment && (
                  <button
                    type="button"
                    className={PRIMARY_BUTTON}
                    onClick={() => setChoosing(ready)}
                  >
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
        </section>
      )}

      {state.run && (
        <SwitchProgress
          run={state.run}
          goBack={others.find((engine) => engine.engine === state.run?.from_engine) ?? null}
          onGoBack={setChoosing}
        />
      )}

      {inUse && <NumbersToReplace inUse={inUse} />}

      <section aria-labelledby="engine-others" className="space-y-3">
        <h2 id="engine-others" className="text-heading text-ink">
          Other engines
        </h2>
        <ul className={HAIRLINE_LIST}>
          {others.map((engine) => (
            <EngineRow
              key={engine.engine}
              engine={engine}
              locked={state.locked_by_environment}
              onChoose={() => setChoosing(engine)}
            />
          ))}
        </ul>
      </section>

      {choosing && <SwitchDrawer engine={choosing} onClose={() => setChoosing(null)} />}
    </>
  );
}

/** What a switch leaves to a person: a number cannot move. Who, and what next, is New numbers'. */
function NumbersToReplace({ inUse }: { inUse: SwitchEngine }) {
  const left = useClientsToMove(inUse.engine);
  if (left.error !== null) {
    return <ProblemNotice error={left.error} onRetry={() => void left.refetch()} />;
  }
  if (!left.data || left.data.clients === 0) return null;
  return (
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
  );
}

function agentsLine(engine: SwitchEngine): string {
  const here = `${formatCountOf(engine.agents, "agent")} on it.`;
  if (engine.left_behind === 0) return here;
  return `${here} ${engine.left_behind} moved away, still finishing a call or answering a number it holds.`;
}

function EngineRow({
  engine,
  locked,
  onChoose,
}: {
  engine: SwitchEngine;
  locked: boolean;
  onChoose: () => void;
}) {
  const missing = engine.checks.filter((check) => !check.ok);
  const next = missing[0];
  return (
    <li className="py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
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
          <Link
            href={`/admin/ops/engine/${engine.engine}`}
            className={engine.ready ? TEXT_ACTION : SECONDARY_BUTTON}
            aria-label={`${engine.ready ? "Open" : "Set up"} ${engine.label}`}
          >
            {engine.ready ? "Open" : "Set up"}
          </Link>
          {engine.ready && (
            <button
              type="button"
              className={SECONDARY_BUTTON}
              onClick={onChoose}
              disabled={locked}
              aria-label={`Switch to this: ${engine.label}`}
            >
              Switch to this
            </button>
          )}
        </div>
      </div>
    </li>
  );
}
