"use client";

import { useId } from "react";

import { FIELD, PRIMARY_BUTTON_SM, SECONDARY_BUTTON_SM, formatCount } from "@/components/ui";

import { columnsProblem, type ColumnRole } from "./contactList";

/** What each role reads as on the picker. */
export const ROLE_WORDS: Readonly<Record<ColumnRole, string>> = {
  phone: "Phone",
  name: "Name",
  detail: "Tell the agent",
  skip: "Leave out",
};
const ROLES: readonly ColumnRole[] = ["phone", "name", "detail", "skip"];

/**
 * WHICH COLUMN IS WHICH, chosen by the owner before a file with a header row becomes rows.
 *
 * Every business keeps its own sheet ("Mobile No", "Farmer name", "Village"; "Customer",
 * "Contact", "Model"), so the guess (`guessColumns`) is only the starting choice: the owner
 * picks the phone, the name, the details the agent may use and the columns to leave out, and
 * the choice is saved for the next file from the same sheet. One sample value under each
 * header so the choice is made on what the column holds, not on what it is called.
 */
export function ColumnPicker({
  table,
  roles,
  source,
  onRoles,
  onConfirm,
  onCancel,
}: {
  table: string[][];
  roles: ColumnRole[];
  source: string;
  onRoles: (next: ColumnRole[]) => void;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const header = table[0] ?? [];
  const rows = table.length - 1;
  const sample = (index: number) => table.slice(1).find((cells) => (cells[index] ?? "").trim() !== "")?.[index] ?? "";
  const problem = columnsProblem(header, roles);
  return (
    <div className="settings-enter max-w-2xl space-y-3 border-l-2 border-line pl-4">
      <p className="text-body font-medium text-ink">Which column is which?</p>
      <p className="text-meta text-ink-muted">
        {formatCount(rows)} {rows === 1 ? "row" : "rows"} in {source}. We remember your choice for next time.
      </p>
      <ul className="space-y-2">
        {header.map((cell, index) => {
          if (cell.trim() === "") return null;
          const value = sample(index);
          return (
            <li key={`${index}-${cell}`} className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <label htmlFor={`${id}-${index}`} className="min-w-0 flex-1 basis-48">
                <span className="block text-body text-ink [overflow-wrap:anywhere]">{cell}</span>
                {value && <span className="block text-meta text-ink-muted [overflow-wrap:anywhere]">{value}</span>}
              </label>
              <select
                id={`${id}-${index}`}
                value={roles[index] ?? "skip"}
                onChange={(event) => {
                  const next = [...roles];
                  next[index] = event.target.value as ColumnRole;
                  onRoles(next);
                }}
                className={`${FIELD} mt-0 w-auto min-w-40`}
              >
                {ROLES.map((role) => (
                  <option key={role} value={role}>
                    {ROLE_WORDS[role]}
                  </option>
                ))}
              </select>
            </li>
          );
        })}
      </ul>
      {problem && (
        <p role="alert" className="text-meta text-danger">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={problem !== null} onClick={onConfirm} className={PRIMARY_BUTTON_SM}>
          Add {formatCount(rows)} {rows === 1 ? "row" : "rows"}
        </button>
        <button type="button" onClick={onCancel} className={SECONDARY_BUTTON_SM}>
          Cancel
        </button>
      </div>
    </div>
  );
}
