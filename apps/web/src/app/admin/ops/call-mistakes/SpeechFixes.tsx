"use client";

import { AgentMark } from "@/components/console/agentMark";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, Skeleton, formatISTDate, type NoticeTone } from "@/components/ui";
import {
  FLEET_FIXES_LIMIT,
  speechHealState,
  speechHealStory,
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
 * rule against a habit the agent's own calls show into its call rules, watches the next calls
 * and takes the rule out when it does not hold. Each row says what was tried and what happened.
 * Kinds and counts only; the rule's words are the agent's and stay on its account. Being
 * watched first, then newest.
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
          <span className="min-w-0 break-words sm:min-w-24">
            <span className="font-semibold text-ink">{row.agent_name || "An agent"}</span>
            <span className="block text-meta text-ink-muted">{row.client_slug}</span>
          </span>
        </span>
      ),
    },
    {
      id: "kinds",
      header: "Rule added against",
      card: "block",
      width: "grow",
      cell: (row) => (
        <ul className="space-y-0.5 [overflow-wrap:anywhere]">
          {row.labels.map((label) => (
            <li key={label}>{label}</li>
          ))}
        </ul>
      ),
    },
    {
      id: "state",
      header: "What happened",
      card: "block",
      cell: (row) => (
        <span>
          <StatusPill tone={TONES[row.state]}>{speechHealState(row)}</StatusPill>
          <span className="block text-meta text-ink-muted sm:w-64">{speechHealStory(row)}</span>
        </span>
      ),
    },
    {
      id: "applied",
      header: "Added (IST)",
      width: "fit",
      cell: (row) => formatISTDate(row.applied_at),
      sort: { value: (row) => row.applied_at, kind: "time", first: "desc" },
    },
  ];
  return (
    <FixLogFold
      title="Speech-habit fixes"
      error={heals.error}
      data={heals.data}
      info={
        <p>
          A habit no script line causes, such as the same opening words, gets a rule in the
          agent&apos;s own call rules. A rule that does not help is taken out, and the habit is ours to fix.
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
