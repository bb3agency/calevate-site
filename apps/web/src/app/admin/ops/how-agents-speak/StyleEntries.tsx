"use client";

import { useState } from "react";

import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { SearchField } from "@/components/arc/search-field";
import { Section } from "@/components/console/section";
import { FIELD, FIELD_HINT, FIELD_LABEL } from "@/components/ui";
import { lookup } from "@/lib/lookup";
import {
  ADDABLE_KINDS,
  KIND_LABELS,
  entrySummary,
  useChangeEntry,
  type EntryAction,
  type EntryKind,
  type LanguageStyle,
  type StyleEntry,
  type StyleValue,
} from "@/lib/api/spokenStyle";
import { StatusPill } from "@/components/console/statusPill";
import { SegmentedControl } from "@/components/interior/segmented-control";
import type { NoticeTone } from "@/components/ui";

import { OPENING_LABELS } from "./describe";

const STATUS_LABELS: Record<StyleEntry["status"], string> = {
  approved: "Checked",
  needs_review: "Not checked",
  retired: "Removed",
};

/** A list longer than this gets a box to find a word in it. */
const SEARCH_FROM = 20;

type ChangeAction = EntryAction;

/** The toast after an entry write. */
const CHANGE_DONE: Record<ChangeAction, string> = {
  approve: "Kept",
  edit: "Saved",
  add: "Added",
  retire: "Removed",
};

const STATUS_TONES: Record<StyleEntry["status"], NoticeTone> = {
  approved: "ok",
  needs_review: "warn",
  retired: "neutral",
};

/** "Caller: ..." / "Agent: ..." lines, as an example is edited, to and from turns. */
export function turnsToText(turns: StyleValue["turns"]): string {
  return (turns ?? [])
    .map((turn) => `${turn.speaker === "agent" ? "Agent" : "Caller"}: ${turn.text}`)
    .join("\n");
}

export function textToTurns(text: string): NonNullable<StyleValue["turns"]> {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const match = /^(caller|agent)\s*:\s*(.*)$/i.exec(line);
      if (!match) return { speaker: "caller" as const, text: line };
      const speaker = match[1].toLowerCase() === "agent" ? ("agent" as const) : ("caller" as const);
      return { speaker, text: match[2].trim() };
    });
}

interface Draft {
  key: string;
  text: string;
  use: string;
  formal: string;
  spoken: string;
  inPrompt: boolean;
  inSpeech: boolean;
  thinking: boolean;
}

function draftOf(entry: StyleEntry | null): Draft {
  const value = entry?.value ?? null;
  return {
    key: entry?.key ?? "",
    text: entry?.kind === "example" ? turnsToText(value?.turns) : (value?.text ?? ""),
    use: value?.use ?? "",
    formal: value?.formal ?? "",
    spoken: value?.spoken ?? "",
    inPrompt: Boolean(value?.in_prompt),
    inSpeech: Boolean(value?.in_speech),
    thinking: Boolean(value?.thinking),
  };
}

function valueOf(kind: EntryKind, draft: Draft): StyleValue {
  if (kind === "swap") {
    return { formal: draft.formal.trim(), spoken: draft.spoken.trim(), in_prompt: draft.inPrompt, in_speech: draft.inSpeech };
  }
  if (kind === "example") return { turns: textToTurns(draft.text) };
  if (kind === "filler") return { text: draft.text.trim(), use: draft.use.trim(), thinking: draft.thinking };
  return { text: draft.text.trim() };
}

/** Whether the form holds what the server will need; the server checks it again. */
function complete(kind: EntryKind, adding: boolean, draft: Draft): boolean {
  if (kind === "swap") return Boolean(draft.formal.trim() && draft.spoken.trim());
  if (kind === "example") {
    return textToTurns(draft.text).length > 0 && (!adding || /^[a-z0-9_][a-z0-9_-]*$/.test(draft.key.trim()));
  }
  return Boolean(draft.text.trim());
}

/**
 * The entry form, for an edit (`entry` set) or an addition (`entry` null). The fields are
 * the kind's own; a swap's formal word is its key, so it is fixed once the swap exists.
 */
function EntryForm({
  kind,
  entry,
  busy,
  saveStatus,
  onSave,
  onCancel,
}: {
  kind: EntryKind;
  entry: StyleEntry | null;
  busy: boolean;
  /** This form's save, from the screen's one `useActionFeedback` over the entry writes. */
  saveStatus: FeedbackStatus;
  onSave: (key: string | null, value: StyleValue) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => draftOf(entry));
  const set = (patch: Partial<Draft>) => setDraft((current) => ({ ...current, ...patch }));
  const id = `${kind}-${entry?.key ?? "new"}`;
  const adding = entry === null;
  return (
    <form
      className="space-y-3 border-t border-line pt-3"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        onSave(adding && kind === "example" ? draft.key.trim() : (entry?.key ?? null), valueOf(kind, draft));
      }}
    >
      {kind === "swap" ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="block" htmlFor={`${id}-formal`}>
            <span className={FIELD_LABEL}>Formal word</span>
            <input
              id={`${id}-formal`}
              required
              maxLength={120}
              value={draft.formal}
              readOnly={!adding}
              onChange={(e) => set({ formal: e.target.value })}
              className={FIELD}
            />
          </label>
          <label className="block" htmlFor={`${id}-spoken`}>
            <span className={FIELD_LABEL}>What people say</span>
            <input
              id={`${id}-spoken`}
              required
              maxLength={120}
              value={draft.spoken}
              onChange={(e) => set({ spoken: e.target.value })}
              className={FIELD}
            />
            <span className={FIELD_HINT}>An instruction in brackets, like (leave it out), is fine.</span>
          </label>
          <label className="flex items-center gap-2 text-body text-ink sm:col-span-2">
            <input
              type="checkbox"
              checked={draft.inPrompt}
              onChange={(e) => set({ inPrompt: e.target.checked })}
            />
            Put this one in every agent&apos;s instructions
          </label>
          <label className="flex items-start gap-2 text-body text-ink sm:col-span-2">
            <input
              type="checkbox"
              className="mt-1"
              checked={draft.inSpeech}
              onChange={(e) => set({ inSpeech: e.target.checked })}
            />
            <span>
              Swap it as the agent speaks
              <span className={FIELD_HINT}>Only for a word that fits any sentence unchanged.</span>
            </span>
          </label>
        </div>
      ) : (
        <>
          {adding && kind === "example" && (
            <label className="block" htmlFor={`${id}-key`}>
              <span className={FIELD_LABEL}>Business type</span>
              <input
                id={`${id}-key`}
                required
                pattern="[a-z0-9_][a-z0-9_\-]*"
                maxLength={48}
                value={draft.key}
                onChange={(e) => set({ key: e.target.value })}
                className={FIELD}
              />
              <span className={FIELD_HINT}>Lowercase, like retail or local_services.</span>
            </label>
          )}
          <label className="block" htmlFor={`${id}-text`}>
            <span className={FIELD_LABEL}>
              {kind === "example" ? "Lines, one per row: Caller: … or Agent: …" : "Text"}
            </span>
            <textarea
              id={`${id}-text`}
              required
              rows={kind === "example" ? 6 : 2}
              maxLength={kind === "example" ? 3000 : 600}
              value={draft.text}
              onChange={(e) => set({ text: e.target.value })}
              className={FIELD}
            />
          </label>
          {kind === "filler" && (
            <label className="block" htmlFor={`${id}-use`}>
              <span className={FIELD_LABEL}>When it is used (English)</span>
              <input
                id={`${id}-use`}
                maxLength={300}
                value={draft.use}
                onChange={(e) => set({ use: e.target.value })}
                className={FIELD}
              />
            </label>
          )}
          {kind === "filler" && (
            <label className="flex items-center gap-2 text-body text-ink">
              <input
                type="checkbox"
                checked={draft.thinking}
                onChange={(e) => set({ thinking: e.target.checked })}
              />
              Say this while a reply is slow
            </label>
          )}
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <ActionButton
          type="submit"
          status={saveStatus}
          disabled={(busy && saveStatus !== "pending") || !complete(kind, adding, draft)}
          pendingLabel={adding ? "Adding…" : "Saving…"}
        >
          {adding ? "Add" : "Save"}
        </ActionButton>
        <ActionButton variant="secondary" disabled={busy} onClick={onCancel}>
          Cancel
        </ActionButton>
      </div>
    </form>
  );
}

function EntryRow({
  entry,
  language,
  busy,
  statusOf,
  editing,
  onEdit,
  onAction,
  onSave,
  onCancel,
}: {
  entry: StyleEntry;
  language: string;
  busy: boolean;
  /** The state of one of this row's writes, `idle` unless it is the one in flight. */
  statusOf: (action: "approve" | "edit" | "retire") => FeedbackStatus;
  editing: boolean;
  onEdit: () => void;
  onAction: (action: "approve" | "retire") => void;
  onSave: (key: string | null, value: StyleValue) => void;
  onCancel: () => void;
}) {
  const summary = entrySummary(entry.kind, entry.value ?? entry.published_value);
  return (
    <li className="space-y-2 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start gap-3">
        <p className="min-w-0 basis-full whitespace-pre-line text-transcript text-ink [overflow-wrap:anywhere] sm:flex-1 sm:basis-0" lang={language}>
          {entry.kind === "example" ? (
            <span className="mb-1 block text-meta font-medium text-ink-muted">
              {entry.key === "_default" ? "Any business" : entry.key.replace(/_/g, " ")}
            </span>
          ) : null}
          {entry.kind === "opening" ? (
            <span className="mb-1 block text-meta font-medium text-ink-muted">
              {lookup(OPENING_LABELS, entry.key) ?? entry.key}
            </span>
          ) : null}
          {summary}
          {entry.kind === "swap" && entry.value?.in_prompt ? (
            <span className="ml-2 text-meta text-ink-muted">· in every agent&apos;s instructions</span>
          ) : null}
          {entry.kind === "swap" && entry.value?.in_speech ? (
            <span className="ml-2 text-meta text-ink-muted">· swapped as they speak</span>
          ) : null}
          {entry.kind === "filler" && entry.value?.thinking ? (
            <span className="ml-2 text-meta text-ink-muted">· said while a reply is slow</span>
          ) : null}
        </p>
        {/* An entry still to check carries Keep, which says so; a hundred pills would say it again. */}
        {entry.status !== "needs_review" ? (
          <StatusPill tone={lookup(STATUS_TONES, entry.status) ?? "neutral"}>
            {lookup(STATUS_LABELS, entry.status) ?? entry.status}
          </StatusPill>
        ) : null}
        {entry.unpublished ? <span className="text-meta text-ink-muted">Not published yet</span> : null}
      </div>
      {entry.status !== "retired" && !editing && (
        <div className="flex flex-wrap gap-2">
          {entry.status === "needs_review" && (
            <ActionButton
              variant="secondary-sm"
              status={statusOf("approve")}
              disabled={busy && statusOf("approve") !== "pending"}
              onClick={() => onAction("approve")}
              aria-label={`Keep: ${summary.slice(0, 60)}`}
            >
              Keep
            </ActionButton>
          )}
          <ActionButton
            variant="secondary-sm"
            disabled={busy}
            onClick={onEdit}
            aria-label={`Edit: ${summary.slice(0, 60)}`}
          >
            Edit
          </ActionButton>
          {entry.kind !== "register" && (
            <ActionButton
              variant="secondary-sm"
              status={statusOf("retire")}
              disabled={busy && statusOf("retire") !== "pending"}
              onClick={() => onAction("retire")}
              aria-label={`Remove: ${summary.slice(0, 60)}`}
            >
              Remove
            </ActionButton>
          )}
        </div>
      )}
      {editing && (
        <EntryForm
          kind={entry.kind}
          entry={entry}
          busy={busy}
          saveStatus={statusOf("edit")}
          onSave={onSave}
          onCancel={onCancel}
        />
      )}
    </li>
  );
}

/**
 * One language's entries of the kinds named, for correcting any of them without going through
 * the review: keep, edit, remove or add. A change waits in the working copy, like a decision in
 * the review, until the language is published.
 */
export function StyleEntries({ view, kinds }: { view: LanguageStyle; kinds: readonly EntryKind[] }) {
  const change = useChangeEntry(view.language);
  // A toast for every outcome: a kept or removed entry loses the button that was pressed, and a
  // saved form closes, so the button cannot carry the result.
  const changeFeedback = useActionFeedback(change, {
    errorDisplay: "inline",
    successToast: (_data, vars) => CHANGE_DONE[vars.action],
  });
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState<EntryKind | null>(null);
  const [search, setSearch] = useState("");
  const [show, setShow] = useState<"review" | "all">("all");
  const mine = view.entries.filter((entry) => kinds.includes(entry.kind));
  const waiting = mine.filter((entry) => entry.status === "needs_review").length;
  const needle = search.trim().toLowerCase();
  const busy = change.isPending;
  const alone = kinds.length === 1;
  const statusOf = (kind: EntryKind, action: ChangeAction, key: string | null): FeedbackStatus => {
    const pressed = change.variables;
    return pressed && pressed.kind === kind && pressed.action === action && pressed.key === key
      ? changeFeedback.status
      : "idle";
  };
  const send = (kind: EntryKind, action: ChangeAction, key: string | null, value?: StyleValue) =>
    change.mutate(
      { kind, action, key, value: value ?? null },
      {
        onSuccess: () => {
          setEditing(null);
          setAdding(null);
        },
      },
    );
  const shown = (entry: StyleEntry) =>
    // An entry being written stays, whatever is looked for next.
    editing === `${entry.kind}:${entry.key}` ||
    ((show === "all" || entry.status === "needs_review") &&
      (!needle ||
        entrySummary(entry.kind, entry.value ?? entry.published_value).toLowerCase().includes(needle)));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <SegmentedControl
          label="Show"
          value={show}
          onValueChange={(value) => setShow(value === "review" ? "review" : "all")}
          options={[
            { value: "all", label: "All" },
            { value: "review", label: `Not checked (${waiting})` },
          ]}
        />
        {mine.length > SEARCH_FROM ? (
          <SearchField
            label="Find a word"
            hideLabel
            placeholder="Find a word"
            value={search}
            onValueChange={setSearch}
            className="w-full sm:w-64"
          />
        ) : null}
      </div>
      {change.error ? <WriteFailure error={change.error} actionLabel="Save" /> : null}
      {mine.length > 0 && adding === null && !mine.some(shown) ? (
        <p className="text-body text-ink-muted">{needle ? "Nothing matches." : "Everything here is checked."}</p>
      ) : null}
      {kinds.map((kind) => {
        const entries = mine.filter((entry) => entry.kind === kind && shown(entry));
        const addable = ADDABLE_KINDS.has(kind);
        if (entries.length === 0 && adding !== kind && !(addable && show === "all" && !needle)) return null;
        const label = lookup(KIND_LABELS, kind);
        const add = addable ? (
          <ActionButton
            variant="secondary-sm"
            disabled={busy}
            onClick={() => {
              setAdding(kind);
              setEditing(null);
            }}
            aria-label={`Add: ${label?.title ?? kind}`}
          >
            Add
          </ActionButton>
        ) : undefined;
        const body = (
          <>
            {adding === kind ? (
              <EntryForm
                kind={kind}
                entry={null}
                busy={busy}
                // An addition's key is what was typed, so it is matched on kind and action.
                saveStatus={
                  change.variables?.kind === kind && change.variables.action === "add"
                    ? changeFeedback.status
                    : "idle"
                }
                onSave={(key, value) => send(kind, "add", key, value)}
                onCancel={() => setAdding(null)}
              />
            ) : null}
            {entries.length > 0 ? (
              <ul className="divide-y divide-line">
                {entries.map((entry) => {
                  const id = `${entry.kind}:${entry.key}`;
                  return (
                    <EntryRow
                      key={id}
                      entry={entry}
                      language={view.language}
                      busy={busy}
                      statusOf={(action) => statusOf(entry.kind, action, entry.key)}
                      editing={editing === id}
                      onEdit={() => {
                        setEditing(id);
                        setAdding(null);
                      }}
                      onAction={(action) => send(entry.kind, action, entry.key)}
                      onSave={(key, value) => send(entry.kind, "edit", key, value)}
                      onCancel={() => setEditing(null)}
                    />
                  );
                })}
              </ul>
            ) : null}
          </>
        );
        // The fold's own title already names a kind shown alone.
        return alone ? (
          <div key={kind} className="space-y-3">
            {add ? <div className="flex justify-end">{add}</div> : null}
            {body}
          </div>
        ) : (
          <Section key={kind} headingLevel={3} title={label?.title ?? kind} description={label?.hint} action={add}>
            {body}
          </Section>
        );
      })}
    </div>
  );
}
