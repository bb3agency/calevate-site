"use client";

/**
 * How every agent says the business's names (D-1143): one list for the account, taught once. A
 * name an agent's own script teaches ("Names and how to say them") wins for that agent.
 *
 * The rows are the list itself, so there is no reading view beside them: what is typed is what is
 * said. Save and Cancel are there only while something differs from what is saved.
 */

import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { FoldPanel } from "@/components/console/foldPanel";
import { TEXT_ACTION } from "@/components/console/section";
import { FIELD, FIELD_LABEL, ProblemNotice, QUIET_ICON_BUTTON } from "@/components/ui";
import { useSaveSaidNames, type CompanyTraining, type SaidName } from "@/lib/api/companyTraining";
import { useClientRealm } from "@/lib/api/session";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

export const NAMES_HINT = "Names agents get wrong, and how to say them.";
export const NAMES_HALF = "Fill in both, or remove this name.";
export const NAMES_TWICE = "This name is there twice.";

const filled = (row: SaidName) => row.word.trim() !== "" && row.say_as.trim() !== "";
const empty = (row: SaidName) => row.word.trim() === "" && row.say_as.trim() === "";

/** What is wrong with each row, by its place; nothing for one that can be saved. */
export function nameProblems(rows: readonly SaidName[]): (string | undefined)[] {
  const key = (row: SaidName) => row.word.trim().replace(/\s+/g, " ").toLocaleLowerCase();
  return rows.map((row, at) => {
    if (empty(row)) return undefined;
    if (!filled(row)) return NAMES_HALF;
    return rows.slice(0, at).some((other) => filled(other) && key(other) === key(row)) ? NAMES_TWICE : undefined;
  });
}

export function SaidNames({ data, canWrite, refusal }: { data: CompanyTraining; canWrite: boolean; refusal?: string }) {
  const { session } = useClientRealm();
  const save = useSaveSaidNames(session);
  useActionFeedback(save, { errorDisplay: "inline", successToast: "Saved. Every agent says it this way now." });
  const [draft, setDraft] = useState<SaidName[] | null>(null);
  // A half-filled row is only called wrong once Save is pressed, not while it is being typed.
  const [checked, setChecked] = useState(false);
  const rows = draft ?? data.said_names;
  const kept = rows.filter((row) => !empty(row));
  const dirty = draft !== null && JSON.stringify(kept) !== JSON.stringify(data.said_names);
  useUnsavedGuard(dirty);
  const problems = nameProblems(rows);
  const shown = checked ? problems : problems.map((p) => (p === NAMES_TWICE ? p : undefined));

  const edit = (at: number, change: Partial<SaidName>) =>
    setDraft(rows.map((row, i) => (i === at ? { ...row, ...change } : row)));
  const cancel = () => {
    setDraft(null);
    setChecked(false);
    save.reset();
  };
  const submit = () => {
    setChecked(true);
    if (problems.some(Boolean)) return;
    save.mutate(
      kept.map((row) => ({ word: row.word.trim(), say_as: row.say_as.trim() })),
      { onSuccess: cancel },
    );
  };

  return (
    <FoldPanel
      id="said-names"
      title="How to say names"
      hint={NAMES_HINT}
      info="Write it the way it sounds, in any letters. A name taught in an agent's own script wins for that agent."
      aside={data.said_names.length > 0 ? String(data.said_names.length) : undefined}
    >
      <form
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <ul className="space-y-3">
          {rows.map((row, at) => {
            const problem = shown[at];
            const field = (name: string) => `said-name-${at}-${name}`;
            const control = {
              className: FIELD,
              disabled: !canWrite,
              title: refusal,
              "aria-invalid": problem ? true : undefined,
              "aria-describedby": problem ? field("err") : undefined,
            } as const;
            return (
              <li key={at}>
                <div className="flex items-end gap-2">
                  <div className="grid min-w-0 flex-1 grid-cols-1 gap-2 sm:grid-cols-2">
                    <label className="block" htmlFor={field("word")}>
                      <span className={FIELD_LABEL}>Name</span>
                      <input
                        {...control}
                        id={field("word")}
                        maxLength={60}
                        value={row.word}
                        onChange={(e) => edit(at, { word: e.target.value })}
                      />
                    </label>
                    <label className="block" htmlFor={field("say")}>
                      <span className={FIELD_LABEL}>Say it as</span>
                      <input
                        {...control}
                        id={field("say")}
                        maxLength={80}
                        value={row.say_as}
                        onChange={(e) => edit(at, { say_as: e.target.value })}
                      />
                    </label>
                  </div>
                  <button
                    type="button"
                    className={`${QUIET_ICON_BUTTON} mb-1`}
                    disabled={!canWrite}
                    title={refusal}
                    aria-label={`Remove ${row.word.trim() || `name ${at + 1}`}`}
                    onClick={() => setDraft(rows.filter((_, i) => i !== at))}
                  >
                    <Trash2 aria-hidden className="h-3.5 w-3.5" />
                  </button>
                </div>
                {problem ? (
                  <p id={field("err")} role="alert" className="mt-1 text-meta text-danger">
                    {problem}
                  </p>
                ) : null}
              </li>
            );
          })}
        </ul>
        {rows.length < data.said_names_max ? (
          <button
            type="button"
            className={`${TEXT_ACTION} inline-flex items-center gap-1 ${rows.length > 0 ? "mt-3" : ""}`}
            disabled={!canWrite}
            title={refusal}
            onClick={() => setDraft([...rows, { word: "", say_as: "" }])}
          >
            <Plus aria-hidden className="h-3.5 w-3.5" />
            Add a name
          </button>
        ) : null}
        {save.error != null ? (
          <div className="mt-3">
            <ProblemNotice error={save.error} />
          </div>
        ) : null}
        {draft !== null ? (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <ActionButton
              type="submit"
              variant="primary-sm"
              status={save.isPending ? "pending" : "idle"}
              pendingLabel="Saving…"
              disabled={!canWrite || !dirty}
              title={refusal}
            >
              Save for every agent
            </ActionButton>
            <ActionButton variant="secondary-sm" disabled={save.isPending} onClick={cancel}>
              Cancel
            </ActionButton>
          </div>
        ) : null}
      </form>
    </FoldPanel>
  );
}
