"use client";

/**
 * HOW A CALL CAN END FOR THIS BUSINESS — each agent's own call outcomes (D-836).
 *
 * Beside the outcomes every business shares (Missed, Hung up early, Call-back booked,
 * Transferred, Needs you), which the platform decides from what happened, each agent has up
 * to eight of its own: a short name, what it means, and how far a call like that moves the
 * lead. The AI drafts them once from the business details and the agent's job; the owner
 * edits them here. A call keeps the name it was given, so an edit never rewrites a past call.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, PenLine, Plus, Trash2 } from "lucide-react";
import type { UseMutationResult } from "@tanstack/react-query";

import { ActionButton } from "@/components/arc/feedback";
import { AgentMark } from "@/components/console/agentMark";
import { Section } from "@/components/console/section";
import { SavedTick } from "@/components/console/savedTick";
import { useFormValidation } from "@/components/formValidation";
import { useStageLabel } from "@/lib/api/leadStages";
import { stageLabel as platformStageLabel } from "@/lib/goalStage";
import {
  FIELD,
  FIELD_LABEL,
  FilterChip,
  ProblemNotice,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
} from "@/components/ui";
import {
  CALL_OUTCOMES_CHANGED,
  type CallOutcomeIn,
  type CallOutcomes,
  type CallOutcomesAgent,
  type LeadMove,
  type SaveCallOutcomes,
} from "@/lib/api/callOutcomes";
import { ApiProblem } from "@/lib/api/client";
import { OutcomeDot } from "@/app/c/[slug]/calls/callColumns";
import { businessOutcomeKind } from "@/lib/callReview";
import { AUTOSAVE_DELAY_MS } from "@/lib/autosave";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";
import { examplesFor, type VerticalExamples } from "@/lib/verticalExamples";

type OutcomeExamples = Pick<VerticalExamples, "outcomeLabel" | "outcomeMeaning">;

/** How far a call can move the lead. Never Won or Lost: those are a person's. */
export const LEAD_MOVES: readonly LeadMove[] = ["contacted", "interested", "hot"];

/** Each move by the stage it reaches, in the business's own names when given. */
export function leadMoveWords(stageLabel: (stage: string) => string = platformStageLabel): Record<LeadMove, string> {
  return { contacted: stageLabel("contacted"), interested: stageLabel("interested"), hot: stageLabel("hot") };
}

/** One row being edited. `key` is the stored key, or null for a new outcome. */
export interface OutcomeRow {
  uid: string;
  key: string | null;
  label: string;
  meaning: string;
  counts_when: string;
  not_when: string;
  lead_status: LeadMove;
}

/** The longest "Counts when" / "Not when" line (`business_outcomes.CONDITION_MAX`). */
const CONDITION_MAX = 120;

let nextUid = 0;
const uid = () => `outcome-${(nextUid += 1)}`;

export function toRows(agent: Pick<CallOutcomesAgent, "outcomes">): OutcomeRow[] {
  return agent.outcomes.map((o) => ({
    uid: uid(),
    key: o.key,
    label: o.label,
    meaning: o.meaning,
    counts_when: o.counts_when,
    not_when: o.not_when,
    lead_status: o.lead_status,
  }));
}

export function toWire(rows: readonly OutcomeRow[]): CallOutcomeIn[] {
  return rows.map((row) => ({
    key: row.key,
    label: row.label.trim(),
    meaning: row.meaning.trim(),
    counts_when: row.counts_when.trim(),
    not_when: row.not_when.trim(),
    lead_status: row.lead_status,
  }));
}

/**
 * The rows once the server's list changed under them. Untouched since the last copy, or
 * exactly what the last save sent, they follow the server (each row keeps its identity, so
 * the field being typed in keeps its focus). Typed on while the save was out, the typing is
 * kept and only learns the keys that save gave its new rows, so the next save updates
 * those outcomes instead of adding them twice.
 */
export function followServer(
  current: readonly OutcomeRow[],
  server: readonly OutcomeRow[],
  before: string,
  sent: string | null,
): OutcomeRow[] {
  const typed = JSON.stringify(toWire(current));
  if (typed === before || typed === sent) {
    return server.map((row, index) => ({ ...row, uid: current[index]?.uid ?? row.uid }));
  }
  if (sent === null) return [...current];
  const sentRows: CallOutcomeIn[] = JSON.parse(sent);
  const taken = new Set(current.map((row) => row.key).filter((key) => key !== null));
  return current.map((row, index) => {
    const given = server[index]?.key ?? null;
    if (row.key !== null || sentRows[index]?.key !== null || given === null || taken.has(given)) return row;
    taken.add(given);
    return { ...row, key: given };
  });
}

const ROW_FIELDS = ["label", "meaning", "counts_when", "not_when", "lead_status"] as const;

function changed(row: OutcomeRow, from: OutcomeRow): boolean {
  return ROW_FIELDS.some((field) => row[field] !== from[field]);
}

/**
 * The latest list with what was typed here put onto it, once somebody else changed the list
 * this editor was opened on (`base`). Each field changed here wins, an outcome added here is
 * added and one deleted here goes; everything else is the latest list's. An outcome the other
 * person deleted comes back only if it was being changed here.
 */
export function ontoLatest(
  base: readonly OutcomeRow[],
  mine: readonly OutcomeRow[],
  latest: readonly OutcomeRow[],
): OutcomeRow[] {
  const find = (rows: readonly OutcomeRow[], key: string | null) =>
    key === null ? undefined : rows.find((row) => row.key === key);
  const out: OutcomeRow[] = [];
  for (const row of latest) {
    const was = find(base, row.key);
    const typed = find(mine, row.key);
    if (was && typed) {
      const fields = ROW_FIELDS.filter((field) => typed[field] !== was[field]);
      out.push({ ...row, uid: typed.uid, ...Object.fromEntries(fields.map((field) => [field, typed[field]])) });
    } else if (!was || changed(row, was)) {
      out.push(row);
    }
  }
  const order = (rows: readonly OutcomeRow[]) => JSON.stringify(rows.map((row) => row.key));
  if (order(base) === order(latest)) {
    const place = (row: OutcomeRow) => mine.findIndex((each) => each.key === row.key);
    out.sort((a, b) => place(a) - place(b));
  }
  for (const row of mine) {
    if (find(latest, row.key)) continue;
    const was = find(base, row.key);
    if (!was || changed(row, was)) out.push({ ...row, key: null });
  }
  return out;
}

/** Why the list cannot be saved yet, said about the list; null when it can. */
export function outcomesProblem(rows: readonly OutcomeRow[], max: number): string | null {
  if (rows.length > max) return `An agent can have at most ${max} outcomes.`;
  const names = rows.map((row) => row.label.trim().toLowerCase());
  if (names.some((name) => name === "")) return "Give every outcome a name.";
  if (new Set(names).size !== names.length) return "Two outcomes have the same name.";
  return null;
}

/** Where the agent's list came from, in one sentence. */
export function originLine(agent: Pick<CallOutcomesAgent, "starting" | "draft">): string {
  if (agent.draft === "queued" || agent.draft === "running") {
    return "Writing yours now. Until then, the general ones apply.";
  }
  if (agent.starting && agent.draft === "skipped") {
    return "General outcomes. AI help was paused or used up.";
  }
  if (agent.starting && agent.draft === "failed") {
    return "General outcomes. Yours couldn't be written.";
  }
  if (agent.starting) {
    return "General outcomes for now. Yours come when it goes live.";
  }
  return "Written for your business. Changes apply next call.";
}

/** The mutation behind "Write them for me". */
export type DraftOutcomes = UseMutationResult<CallOutcomesAgent, Error, { agentId: string }>;

/**
 * "Write them for me" is offered while the agent still reads the general outcomes and its own
 * were never written: the draft never ran, could not be written, or was skipped. The server
 * refuses it otherwise, so the screen does not offer what would be refused.
 */
export function canAskForDraft(agent: Pick<CallOutcomesAgent, "starting" | "draft">): boolean {
  return agent.starting && (agent.draft === null || agent.draft === "failed" || agent.draft === "skipped");
}

export function CallOutcomesView({
  data,
  canWrite,
  save,
  reload,
  draft,
  examples = examplesFor(null),
}: {
  data: CallOutcomes;
  canWrite: boolean;
  save: SaveCallOutcomes;
  /** Read the lists again now: what "Load the latest" puts the typing onto. Rejects when it cannot. */
  reload: () => Promise<CallOutcomes>;
  draft: DraftOutcomes;
  /** The account's own examples (`useVerticalExamples`, D-827); trade-neutral without them. */
  examples?: OutcomeExamples;
}) {
  const [selected, setSelected] = useState<string>(data.agents[0]?.id ?? "");
  const agent = data.agents.find((each) => each.id === selected) ?? data.agents[0];
  return (
    <Section
      panel
      title="How calls end"
      description="How each agent sorts your calls."
      info="Missed, Hung up early, Call-back booked, Transferred and Needs you come from what happened on the call. Your own outcomes move the lead to the stage you pick, never to won or lost."
    >
      {!agent ? (
        <p className="text-sm text-ink-muted">No agents yet. Outcomes appear here once you create one.</p>
      ) : (
        <div className="space-y-4">
          {data.agents.length > 1 && (
            <div role="group" aria-label="Agent" className="flex flex-wrap gap-2">
              {data.agents.map((each) => (
                <FilterChip
                  key={each.id}
                  label={each.name}
                  mark={<AgentMark id={each.id} name={each.name} />}
                  active={each.id === agent.id}
                  onClick={() => setSelected(each.id)}
                />
              ))}
            </div>
          )}
          <OutcomesEditor
            key={agent.id}
            agent={agent}
            max={data.max_outcomes}
            canWrite={canWrite}
            save={save}
            reload={reload}
            draft={draft}
            examples={examples}
          />
        </div>
      )}
    </Section>
  );
}

function OutcomesEditor({
  agent,
  max,
  canWrite,
  save,
  reload,
  draft,
  examples,
}: {
  agent: CallOutcomesAgent;
  max: number;
  canWrite: boolean;
  save: SaveCallOutcomes;
  /** Read the lists again now: what "Load the latest" puts the typing onto. Rejects when it cannot. */
  reload: () => Promise<CallOutcomes>;
  draft: DraftOutcomes;
  examples: OutcomeExamples;
}) {
  const moveWords = leadMoveWords(useStageLabel());
  const [rows, setRows] = useState<OutcomeRow[]>(() => toRows(agent));
  const validation = useFormValidation();
  // The stored list these rows were opened on. A save names its digest, so it moves only when
  // the rows take in a newer list: never under typing, or the next save would write over
  // somebody else's change as if it had been seen.
  const [base, setBase] = useState(agent);
  const saved = useMemo(() => JSON.stringify(toWire(toRows(base))), [base]);
  const dirty = JSON.stringify(toWire(rows)) !== saved;
  useUnsavedGuard(dirty);
  const problem = outcomesProblem(rows, max);
  // The fields stay open while a save is on its way: the list saves itself as it is edited,
  // so locking it during each save would swallow what the owner types next.
  const disabled = !canWrite;
  const wire = JSON.stringify(toWire(rows));
  // The list a save was refused for: not sent again until the owner changes it, so a
  // refusal is read rather than retried every pause.
  const [refused, setRefused] = useState<string | null>(null);
  const { mutate, isPending, reset } = save;
  // Somebody else changed the list first. Nothing is sent until the latest is loaded: every
  // save would be refused the same way.
  const [conflict, setConflict] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<unknown>(null);
  // A newer stored list replaces rows nobody has changed here, each row keeping its identity so
  // a focused field keeps its focus. The list is compared with the last one seen, not with
  // `base`: after a save `base` is ahead of a list that could not be read again.
  const seen = useRef(agent.digest);
  useEffect(() => {
    if (isPending || dirty || agent.digest === seen.current) return;
    seen.current = agent.digest;
    if (agent.digest === base.digest) return;
    setBase(agent);
    setRows((current) => followServer(current, toRows(agent), saved, null));
    // The typing a refusal held was taken back, so nothing is waiting on the latest any more.
    if (conflict) {
      setConflict(false);
      reset();
    }
  }, [agent, base, conflict, dirty, isPending, reset, saved]);
  const parseOutcomes = (body: string): CallOutcomeIn[] => JSON.parse(body);
  const send = (body: string) => {
    mutate(
      { agentId: agent.id, outcomes: parseOutcomes(body), expectedDigest: base.digest },
      {
        onSuccess: (stored) => {
          setBase(stored);
          setRows((current) => followServer(current, toRows(stored), saved, body));
        },
        onError: (error) => {
          if (error instanceof ApiProblem && error.code === CALL_OUTCOMES_CHANGED) setConflict(true);
          else setRefused(body);
        },
      },
    );
  };
  const loadLatest = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const latest = (await reload()).agents.find((each) => each.id === agent.id);
      if (latest) {
        seen.current = latest.digest;
        setRows((current) => ontoLatest(toRows(base), current, toRows(latest)));
        setBase(latest);
      }
      reset();
      setConflict(false);
    } catch (error) {
      setLoadError(error);
    } finally {
      setLoading(false);
    }
  };

  // Saves on its own once typing pauses and the list is whole (founder, 23 Nov 2026), the
  // script editor's delay. One save at a time: an edit made during a save is sent after it.
  useEffect(() => {
    if (!canWrite || !dirty || problem || isPending || conflict || wire === refused) return;
    const timer = window.setTimeout(() => send(wire), AUTOSAVE_DELAY_MS);
    return () => window.clearTimeout(timer);
    // `send` is rebuilt each render and reads only what these dependencies cover.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agent.id, base.digest, canWrite, conflict, dirty, isPending, problem, refused, wire]);

  function patch(id: string, change: Partial<OutcomeRow>) {
    setRows((current) => current.map((row) => (row.uid === id ? { ...row, ...change } : row)));
  }
  function move(index: number, delta: number) {
    setRows((current) => {
      const next = [...current];
      const target = index + delta;
      if (target < 0 || target >= next.length) return current;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  }

  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={validation.onSubmit(() => {
        if (disabled || !dirty || problem || isPending || conflict) return;
        send(wire);
      })}
    >
      <p className="max-w-prose text-meta text-ink-muted [text-wrap:pretty]">{originLine(agent)}</p>
      {canWrite && canAskForDraft(agent) && (
        <div className="space-y-2">
          <ActionButton
            variant="secondary"
            status={draft.isPending ? "pending" : "idle"}
            pendingLabel="Asking…"
            waitingFor={dirty ? "Your changes are saving; ask once they are saved." : null}
            onClick={() => draft.mutate({ agentId: agent.id })}
          >
            <PenLine aria-hidden className="h-4 w-4" />
            Write them for me
          </ActionButton>
          {draft.error && <ProblemNotice error={draft.error} />}
        </div>
      )}
      {rows.length === 0 ? (
        <p className="text-sm text-ink-muted">No outcomes of your own. Calls still get sorted.</p>
      ) : (
        <ul className="divide-y divide-line border-y border-line">
          {rows.map((row, index) => {
            const named = row.label.trim() || "this outcome";
            return (
              <li key={row.uid} className="py-3">
                <div className="flex items-center justify-between gap-2">
                  {/* The dot the call log draws for calls filed here, so the colour is learnt
                      where it is chosen; the lead stage below says it in words. */}
                  <span className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted">
                    <OutcomeDot kind={businessOutcomeKind(row.key, row.lead_status)} />
                    Outcome {index + 1}
                  </span>
                  <div className="flex shrink-0 items-center gap-1">
                    <button type="button" onClick={() => move(index, -1)} disabled={disabled || index === 0} aria-label={`Move ${named} up`} className={SECONDARY_BUTTON_SM}>
                      <ChevronUp aria-hidden className="h-4 w-4" />
                    </button>
                    <button type="button" onClick={() => move(index, 1)} disabled={disabled || index === rows.length - 1} aria-label={`Move ${named} down`} className={SECONDARY_BUTTON_SM}>
                      <ChevronDown aria-hidden className="h-4 w-4" />
                    </button>
                    <button type="button" onClick={() => setRows((current) => current.filter((r) => r.uid !== row.uid))} disabled={disabled} aria-label={`Delete ${named}`} className={SECONDARY_BUTTON_SM}>
                      <Trash2 aria-hidden className="h-4 w-4" />
                    </button>
                  </div>
                </div>
                <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_11rem]">
                  <div>
                    <label className="block">
                      <span className={FIELD_LABEL}>Outcome name</span>
                      <input
                        {...validation.field(`label-${row.uid}`, "Give this outcome a name.")}
                        required
                        maxLength={40}
                        value={row.label}
                        disabled={disabled}
                        onChange={(event) => patch(row.uid, { label: event.target.value })}
                        placeholder={`e.g. ${examples.outcomeLabel}`}
                        className={FIELD}
                      />
                    </label>
                    {validation.error(`label-${row.uid}`)}
                  </div>
                  <label className="block">
                    <span className={FIELD_LABEL}>Moves the lead to</span>
                    <select
                      value={row.lead_status}
                      disabled={disabled}
                      onChange={(event) => patch(row.uid, { lead_status: event.target.value as LeadMove })}
                      className={FIELD}
                    >
                      {LEAD_MOVES.map((value) => (
                        <option key={value} value={value}>
                          {moveWords[value]}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="mt-3 block">
                  <span className={FIELD_LABEL}>What it means</span>
                  {/* A box that grows with its text (two lines where the browser cannot), not a
                      one-line input: the meaning is a sentence of up to 200 letters, and a
                      one-line box showed a phone only its first thirty. It stays one line of
                      text: a typed or pasted line break becomes a space. */}
                  <textarea
                    rows={2}
                    maxLength={200}
                    value={row.meaning}
                    disabled={disabled}
                    onChange={(event) =>
                      patch(row.uid, { meaning: event.target.value.replace(/\s*\r?\n\s*/g, " ") })
                    }
                    placeholder={`e.g. ${examples.outcomeMeaning}`}
                    className={`${FIELD} field-sizing-content min-h-16 resize-none`}
                  />
                </label>
                {/* Two short lines that tell close outcomes apart: what makes a call this
                    one, and the nearest call that is not. Read by the call notes as written. */}
                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <label className="block">
                    <span className={FIELD_LABEL}>Counts when</span>
                    <input
                      maxLength={CONDITION_MAX}
                      value={row.counts_when}
                      disabled={disabled}
                      onChange={(event) => patch(row.uid, { counts_when: event.target.value })}
                      placeholder="e.g. They say yes to it"
                      className={FIELD}
                    />
                  </label>
                  <label className="block">
                    <span className={FIELD_LABEL}>Not when</span>
                    <input
                      maxLength={CONDITION_MAX}
                      value={row.not_when}
                      disabled={disabled}
                      onChange={(event) => patch(row.uid, { not_when: event.target.value })}
                      placeholder="e.g. They only want time to think"
                      className={FIELD}
                    />
                  </label>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <button
        type="button"
        className={SECONDARY_BUTTON}
        disabled={disabled || rows.length >= max}
        onClick={() =>
          setRows((current) => [...current, { uid: uid(), key: null, label: "", meaning: "", counts_when: "", not_when: "", lead_status: "contacted" }])
        }
      >
        <Plus aria-hidden className="h-4 w-4" />
        {rows.length >= max ? `At most ${max} outcomes` : "Add an outcome"}
      </button>

      {save.error && <ProblemNotice error={save.error} />}
      {conflict && (
        <div className="flex flex-wrap items-center gap-3">
          <ActionButton
            variant="secondary"
            status={loading ? "pending" : "idle"}
            pendingLabel="Loading…"
            onClick={() => void loadLatest()}
          >
            Load the latest
          </ActionButton>
          <span className="text-meta text-ink-muted">What you typed is kept.</span>
        </div>
      )}
      {loadError != null && <ProblemNotice error={loadError} />}

      <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4" role="status" aria-live="polite">
        <SavedTick at={save.isSuccess && !dirty ? save.submittedAt : 0} />
        <span className="text-meta text-ink-muted">
          {conflict
            ? "Not saved yet. Load the latest first."
            : problem
            ? `Not saved yet: ${problem}`
            : isPending || (dirty && wire !== refused)
              ? "Saving…"
              : dirty
                ? "Not saved. Change it to try again."
                : "Changes save on their own. Sorted calls keep their outcome."}
        </span>
      </div>
    </form>
  );
}
