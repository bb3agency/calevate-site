"use client";

import { ChevronDown } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
} from "@/components/ui";
import {
  GROUP_LABELS,
  textToValue,
  useCallWord,
  useCallWords,
  useChangeCallWord,
  valueToText,
  type CallWord,
} from "@/lib/api/callWords";
import { lookup } from "@/lib/lookup";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

import { useOpenRows } from "../useOpenRows";

type Show = "asked" | "edited" | "all";

const SHAPE_HINTS: Record<CallWord["shape"], string> = {
  pattern: "One pattern. Separate alternatives with |.",
  list: "One word or phrase per line.",
  table: "A table by language, written as JSON. Keep the shape of the shipped one.",
};

/** The name of a list without its group: "detection.topic.pricing" → "topic pricing". */
export function entryName(key: string): string {
  const rest = key.includes(".") ? key.slice(key.indexOf(".") + 1) : key;
  return rest.replace(/^_+/, "").replace(/[._]+/g, " ").trim().toLowerCase();
}

/**
 * Whether a list still waits for the founder's words. `asked_for` is the shipped file's
 * request and a save never changes the file, so a list he has already written is not
 * waiting any more; its request stays on the row, muted, as what was asked.
 */
export function needsWords(entry: Pick<CallWord, "asked_for" | "edited">): boolean {
  return Boolean(entry.asked_for) && !entry.edited;
}

function groupLabel(group: string): string {
  return lookup(GROUP_LABELS, group) ?? group.replace(/_/g, " ");
}

/** The first line or so of what is in force, for the list. */
function preview(entry: CallWord): string {
  const text = valueToText(entry.shape, entry.value).replace(/\s+/g, " ").trim();
  if (!text || text === "[]" || text === "{}") return "(empty: this check is off)";
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
}

function EntryEditor({ entry, onClose }: { entry: CallWord; onClose: () => void }) {
  const detail = useCallWord(entry.key);
  const change = useChangeCallWord();
  const feedback = useActionFeedback(change, {
    errorDisplay: "inline",
    successToast: (_data, vars) => (vars.value === null ? "Shipped words back in use" : "Saved"),
  });
  const [from] = useState(() => valueToText(entry.shape, entry.value));
  const [text, setText] = useState(from);
  const [note, setNote] = useState("");
  useUnsavedGuard(text !== from || note.trim() !== "");
  const parsed = textToValue(entry.shape, text);
  const id = `words-${entry.key.replace(/[^A-Za-z0-9]/g, "-")}`;
  const pressedReset = change.variables?.value === null;

  // Closed from the outcome, not a per-call `onSuccess`: only `run` raises the toast from
  // its own promise, which still settles after this editor has unmounted.
  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);

  const send = (value: CallWord["value"] | null) =>
    feedback.run({ key: entry.key, value, note, confirmation: entry.confirmation });

  return (
    <form
      className="space-y-3 rounded-card bg-surface-muted/60 px-4 py-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (parsed.ok) send(parsed.value);
      }}
    >
      <label className="block" htmlFor={`${id}-value`}>
        <span className={FIELD_LABEL}>Words</span>
        <span className={FIELD_HINT}>{SHAPE_HINTS[entry.shape]}</span>
        <textarea
          id={`${id}-value`}
          rows={entry.shape === "pattern" ? 4 : 10}
          value={text}
          spellCheck={false}
          onChange={(e) => setText(e.target.value)}
          aria-invalid={!parsed.ok}
          aria-describedby={parsed.ok ? undefined : `${id}-parse`}
          className={`${FIELD} font-mono text-meta`}
        />
      </label>
      {!parsed.ok ? (
        <p id={`${id}-parse`} className="text-body text-danger">
          {parsed.reason}
        </p>
      ) : null}
      <label className="block max-w-xl" htmlFor={`${id}-note`}>
        <span className={FIELD_LABEL}>Why (optional)</span>
        <input
          id={`${id}-note`}
          maxLength={300}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          className={FIELD}
        />
      </label>
      {change.error ? <WriteFailure error={change.error} actionLabel="Save" /> : null}
      <div className="flex flex-wrap gap-2">
        <ActionButton
          type="submit"
          status={pressedReset ? "idle" : feedback.status}
          disabled={!parsed.ok || (change.isPending && pressedReset)}
          pendingLabel="Saving…"
        >
          Save
        </ActionButton>
        {entry.edited ? (
          <ActionButton
            variant="secondary"
            status={pressedReset ? feedback.status : "idle"}
            disabled={change.isPending && !pressedReset}
            pendingLabel="Putting back…"
            onClick={() => send(null)}
          >
            Use the shipped words
          </ActionButton>
        ) : null}
        <ActionButton variant="secondary" disabled={change.isPending} onClick={onClose}>
          Cancel
        </ActionButton>
      </div>
      {detail.data && detail.data.history.length > 0 ? (
        <div className="space-y-1">
          <p className={FIELD_LABEL}>Changed before</p>
          <ul className="space-y-1 text-meta text-ink-muted">
            {detail.data.history.map((item) => (
              <li key={item.changed_at}>
                {new Date(item.changed_at).toLocaleString("en-IN", {
                  day: "numeric",
                  month: "short",
                  hour: "numeric",
                  minute: "2-digit",
                  timeZone: "Asia/Kolkata",
                })}
                {" · "}
                {item.value === null ? "shipped words put back" : "saved"}
                {item.note ? ` · ${item.note}` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </form>
  );
}

function EntryRow({
  entry,
  editing,
  onEdit,
  onClose,
}: {
  entry: CallWord;
  editing: boolean;
  onEdit: () => void;
  onClose: () => void;
}) {
  const name = entryName(entry.key);
  return (
    <li className="space-y-2 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start gap-3">
        {/* Full width on a phone, so the pills wrap under the words instead of squeezing them. */}
        <div className="min-w-0 basis-full space-y-1 sm:basis-0 sm:flex-1">
          <p className="text-body font-semibold text-ink">{name}</p>
          {entry.note ? <p className="max-w-2xl text-body text-ink-muted">{entry.note}</p> : null}
          <p className="break-words font-mono text-meta text-ink-muted">{preview(entry)}</p>
        </div>
        {needsWords(entry) ? <StatusPill tone="warn">Needs your words</StatusPill> : null}
        <StatusPill tone={entry.edited ? "ok" : "neutral"}>{entry.edited ? "Edited" : "As shipped"}</StatusPill>
        {!editing ? (
          <button
            type="button"
            className={SECONDARY_BUTTON_SM}
            onClick={onEdit}
            aria-label={`Edit: ${name}`}
          >
            Edit
          </button>
        ) : null}
      </div>
      {entry.asked_for ? (
        <p className={`text-body ${needsWords(entry) ? "text-ink" : "text-ink-muted"}`}>{entry.asked_for}</p>
      ) : null}
      {editing ? <EntryEditor entry={entry} onClose={onClose} /> : null}
    </li>
  );
}

/**
 * Ops > Call words (G-C2): the words the call checks listen for, in every language, which
 * the founder writes and corrects. The shipped file is the default; a save is used by every
 * check within a minute, without a release.
 */
export function CallWordsScreen() {
  const access = useAdminAccess("ops:manage", "change the words the call checks listen for");
  const list = useCallWords(!access.refused);
  const [show, setShow] = useState<Show>("asked");
  const [search, setSearch] = useState("");
  const editing = useOpenRows();

  const isOpen = editing.has;
  const entries = useMemo(() => list.data?.entries ?? [], [list.data]);
  const asked = entries.filter(needsWords).length;
  const groups = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const shown = entries.filter(
      (entry) =>
        // A list being written stays, whatever is looked for next.
        isOpen(entry.key) ||
        ((show === "all" || (show === "asked" ? needsWords(entry) : entry.edited)) &&
          (!needle ||
            entry.key.toLowerCase().includes(needle) ||
            entryName(entry.key).includes(needle) ||
            (entry.note ?? "").toLowerCase().includes(needle))),
    );
    const byGroup = new Map<string, CallWord[]>();
    for (const entry of shown) byGroup.set(entry.group, [...(byGroup.get(entry.group) ?? []), entry]);
    return [...byGroup.entries()];
  }, [entries, show, search, isOpen]);

  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && !list.data && list.error == null}
        summary={
          <>
            {list.data && asked > 0 ? (
              <>
                <b>{`${asked} list${asked === 1 ? "" : "s"} need${asked === 1 ? "s" : ""} your words`}</b>. Each says
                what to add. Until then those checks miss what is not listed.{" "}
              </>
            ) : null}
            The words each call check listens for, in every language. A save is used on calls within a minute.
          </>
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : list.error != null && !list.data ? (
        <Panel>
          <ProblemNotice error={list.error} what="The word lists could not be read." onRetry={() => void list.refetch()} />
        </Panel>
      ) : !list.data ? (
        <Panel>
          <Skeleton rows={6} label="Loading the word lists" />
        </Panel>
      ) : (
        <>
          <div className="flex flex-wrap items-start gap-3">
            <label className="block w-full sm:w-56" htmlFor="words-show">
              <span className={FIELD_LABEL}>Show</span>
              <select
                id="words-show"
                value={show}
                onChange={(e) => setShow(e.target.value as Show)}
                className={FIELD}
              >
                <option value="asked">Needs your words ({asked})</option>
                <option value="edited">Edited</option>
                <option value="all">All lists ({entries.length})</option>
              </select>
            </label>
            <label className="block w-full sm:w-72" htmlFor="words-search">
              <span className={FIELD_LABEL}>Find a list</span>
              <input
                id="words-search"
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className={FIELD}
              />
            </label>
          </div>
          {groups.length === 0 ? (
            <Panel>
            <p className="text-body text-ink-muted">
              {search.trim()
                ? "No list matches."
                : show === "edited"
                  ? "Nothing edited yet: every list is as shipped."
                  : show === "asked"
                    ? "No list is waiting for your words."
                    : "No word lists yet."}
            </p>
            </Panel>
          ) : (
            groups.map(([group, rows]) => (
              <Section key={group} panel title={groupLabel(group)}>
                <ul className="divide-y divide-line">
                  {rows.map((entry) => (
                    <EntryRow
                      key={entry.key}
                      entry={entry}
                      editing={editing.has(entry.key)}
                      onEdit={() => editing.open(entry.key)}
                      onClose={() => editing.close(entry.key)}
                    />
                  ))}
                </ul>
              </Section>
            ))
          )}
          <Panel>
            <details className="text-body text-ink-muted">
              {/* The chevron after the words, so they begin on the panel's edge line like every other title. */}
              <summary className="flex cursor-pointer list-none items-center gap-1.5 font-semibold text-ink touch:min-h-11 [&::-webkit-details-marker]:hidden">
                About these lists
                <ChevronDown aria-hidden className="h-4 w-4 shrink-0 text-ink-faint transition-transform [details[open]>summary>&]:rotate-180" />
              </summary>
              <p className="mt-2 max-w-prose whitespace-pre-line">{list.data.about}</p>
            </details>
          </Panel>
        </>
      )}
    </PageStack>
  );
}
