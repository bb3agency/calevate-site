"use client";

import { AgentMark } from "@/components/console/agentMark";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, Skeleton, formatCount, formatIST, type NoticeTone } from "@/components/ui";
import {
  FLEET_FIXES_LIMIT,
  SPEECH_HEAL_ENDED_WORDS,
  SPEECH_HEAL_STATE_WORDS,
  useFleetSpeechHeals,
  type FleetSpeechHeal,
} from "@/lib/api/callMistakes";

import { FixLogFold } from "./FixLogFold";

const TONES: Record<FleetSpeechHeal["state"], NoticeTone> = {
  watching: "neutral",
  fixed: "ok",
  rolled_back: "warn",
};

/**
 * Every agent's speech-habit fixes (D-1089): the healer's `speech_habit_fix` playbook writes a
 * habit the agent's own calls show into its call rules, watches the next calls and takes the
 * block out when it does not hold. Kinds and counts only; the block's words are the agent's
 * and stay on its account. Being watched first, then newest.
 */
export function SpeechFixes() {
  const heals = useFleetSpeechHeals();
  const columns: DataColumn<FleetSpeechHeal>[] = [
    {
      id: "agent",
      header: "Agent",
      card: "block",
      cell: (row) => (
        <span className="flex min-w-0 items-start gap-2">
          <AgentMark id={row.agent_id} name={row.agent_name || "An agent"} className="mt-0.5" />
          <span className="min-w-0 break-words">
            <span className="font-semibold text-ink">{row.agent_name || "An agent"}</span>
            <span className="block text-meta text-ink-muted">{row.client_slug}</span>
          </span>
        </span>
      ),
    },
    {
      id: "kinds",
      header: "Habits",
      card: "block",
      cell: (row) => <span className="[overflow-wrap:anywhere]">{row.labels.join(", ")}</span>,
    },
    {
      id: "state",
      header: "State",
      cell: (row) => (
        <span>
          <StatusPill tone={TONES[row.state]}>{SPEECH_HEAL_STATE_WORDS[row.state]}</StatusPill>
          {row.ended_because ? (
            <span className="block text-meta text-ink-muted">
              {SPEECH_HEAL_ENDED_WORDS[row.ended_because]}
            </span>
          ) : null}
        </span>
      ),
    },
    {
      id: "calls",
      header: "Calls watched",
      align: "right",
      cell: (row) => (row.state === "watching" ? "—" : formatCount(row.calls_watched)),
    },
    {
      id: "chars",
      header: "Characters",
      align: "right",
      cell: (row) => formatCount(row.block_chars),
    },
    {
      id: "applied",
      header: "In since (IST)",
      cell: (row) => formatIST(row.applied_at),
      sort: { value: (row) => row.applied_at, kind: "time", first: "desc" },
    },
  ];
  const takenOut = heals.data?.items.filter((row) => row.state === "rolled_back").length ?? 0;
  return (
    <FixLogFold
      title="Speech-habit fixes"
      error={heals.error}
      data={heals.data}
      owed={takenOut > 0 ? <StatusPill tone="warn">{formatCount(takenOut)} taken out</StatusPill> : null}
      info={
        <p>
          Habits no script line causes, such as the same opening words or a line said twice,
          written into the agent&apos;s own call rules from its calls. A block taken out goes
          to us: change the platform rule and mark the kind fixed above.
        </p>
      }
    >
      {heals.error ? (
        <ProblemNotice error={heals.error} onRetry={() => void heals.refetch()} />
      ) : !heals.data ? (
        <Skeleton rows={3} label="Loading the speech-habit fixes" />
      ) : (
        <>
          <DataTable
            rows={heals.data.items}
            columns={columns}
            getRowId={(row) => row.id}
            label="Speech-habit fixes by agent"
            className={heals.data.more ? "" : "-mb-2"}
            empty="No speech-habit fixes yet."
          />
          {heals.data.more && (
            <p className="mt-2 text-meta text-ink-muted">
              Showing {FLEET_FIXES_LIMIT} of the fixes from the last {heals.data.window_days} days, the
              ones being watched first; there are more.
            </p>
          )}
        </>
      )}
    </FixLogFold>
  );
}
