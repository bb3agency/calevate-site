"use client";

import { useEffect, useState } from "react";

import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
} from "@/components/ui";
import {
  useChangeVoiceLine,
  useVoiceLines,
  type VoiceLine,
  type VoiceLineGroup,
} from "@/lib/api/voiceLines";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

import { useOpenRows } from "../useOpenRows";

import { LINE_NAMES } from "./describe";

const SOURCE_PILLS: Record<VoiceLine["source"], { tone: "ok" | "neutral" | "warn"; label: string }> = {
  written: { tone: "ok", label: "Your words" },
  shipped: { tone: "neutral", label: "As shipped" },
  draft: { tone: "warn", label: "Needs your words" },
  missing: { tone: "warn", label: "Needs your words" },
  platform: { tone: "neutral", label: "As shipped" },
};

/** The two kinds of line, and how a saved one reaches callers. */
const KINDS: readonly { said_by: VoiceLineGroup["said_by"]; title: string; description: string }[] = [
  {
    said_by: "agents",
    title: "What agents say",
    description: "A saved line goes to every live agent over the next few minutes.",
  },
  {
    said_by: "loop",
    title: "When something goes wrong on our own call service",
    description: "A saved line is said on the next call.",
  },
];

/** What is said until the founder writes the line. */
function meanwhile(row: VoiceLine): string | null {
  if (row.source === "draft") return "Until then callers hear this draft, written by a machine.";
  if (row.source === "platform") return "The voice platform asks in its own words, in the caller's language.";
  if (row.source === "missing") return `No ${row.language_name} line yet. Callers hear the English one.`;
  return null;
}

function LineEditor({
  line,
  saidBy,
  row,
  maxChars,
  onClose,
}: {
  line: VoiceLineGroup["line"];
  saidBy: VoiceLineGroup["said_by"];
  row: VoiceLine;
  maxChars: number;
  onClose: () => void;
}) {
  const change = useChangeVoiceLine();
  const feedback = useActionFeedback(change, {
    errorDisplay: "inline",
    successToast: (_data, vars) =>
      vars.text === null
        ? "Shipped line back in use"
        : saidBy === "loop"
          ? "Saved. The next call says it"
          : "Saved. Live agents are getting it",
  });
  // A line nobody wrote starts from a draft when there is one, else empty: the English one is
  // no start for another language.
  const unwritten = row.source === "missing" || row.source === "platform";
  const [from] = useState(unwritten ? (row.draft ?? "") : row.said);
  const [text, setText] = useState(from);
  useUnsavedGuard(text !== from);
  const id = `line-${line}-${row.language}`;
  const pressedReset = change.variables?.text === null;

  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);

  const send = (value: string | null) =>
    feedback.run({ line, language: row.language, text: value, confirmation: row.confirmation });

  return (
    <form
      className="space-y-3 rounded-card bg-surface-muted/60 px-4 py-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (text.trim()) send(text.trim());
      }}
    >
      <label className="block max-w-2xl" htmlFor={id}>
        <span className={FIELD_LABEL}>{row.language_name} line</span>
        <span className={FIELD_HINT}>
          {row.language.startsWith("en-")
            ? "Write it as it should be spoken."
            : `Write it as it should be spoken, every word in ${row.language_name} letters.`}
        </span>
        <textarea
          id={id}
          rows={3}
          lang={row.language}
          value={text}
          maxLength={maxChars}
          onChange={(e) => setText(e.target.value)}
          className={FIELD}
        />
      </label>
      {unwritten && row.draft ? (
        <p className="text-meta text-ink-muted">This starts from a draft written by a machine. No caller has heard it.</p>
      ) : null}
      {change.error ? <WriteFailure error={change.error} actionLabel="Save" /> : null}
      <div className="flex flex-wrap gap-2">
        <ActionButton
          type="submit"
          status={pressedReset ? "idle" : feedback.status}
          disabled={!text.trim() || (change.isPending && pressedReset)}
          pendingLabel="Saving…"
        >
          Save
        </ActionButton>
        {row.source === "written" ? (
          <ActionButton
            variant="secondary"
            status={pressedReset ? feedback.status : "idle"}
            disabled={change.isPending && !pressedReset}
            pendingLabel="Putting back…"
            onClick={() => send(null)}
          >
            Use the shipped line
          </ActionButton>
        ) : null}
        <ActionButton variant="secondary" disabled={change.isPending} onClick={onClose}>
          Cancel
        </ActionButton>
      </div>
    </form>
  );
}

function LineRow({
  group,
  row,
  maxChars,
  editing,
  onEdit,
  onClose,
}: {
  group: VoiceLineGroup;
  row: VoiceLine;
  maxChars: number;
  editing: boolean;
  onEdit: () => void;
  onClose: () => void;
}) {
  const pill = SOURCE_PILLS[row.source];
  const note = meanwhile(row);
  return (
    <li className="space-y-2 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start gap-3 sm:grid sm:grid-cols-[minmax(0,1fr)_10rem_auto]">
        {/* Full width on a phone, so the pill wraps under the words instead of squeezing them. */}
        <div className="min-w-0 basis-full space-y-1 sm:basis-0 sm:flex-1">
          <p className="text-body font-semibold text-ink">{LINE_NAMES[group.line]}</p>
          <p className="text-meta text-ink-muted">{group.use}</p>
          {row.said ? (
            <p
              className="text-transcript text-ink [overflow-wrap:anywhere]"
              lang={row.source === "missing" ? "en-IN" : row.language}
            >
              {row.said}
            </p>
          ) : null}
          {note && row.offered ? <p className="text-meta text-ink-muted">{note}</p> : null}
          {row.decided ? (
            <p className="text-meta text-ink-muted">
              Waiting for Publish: <span lang={row.language}>{row.decided}</span>
            </p>
          ) : null}
        </div>
        <div className="flex sm:justify-end">
        {!row.offered && row.source === "missing" ? (
          <StatusPill tone="neutral">English is said</StatusPill>
        ) : !row.offered && row.source === "draft" ? (
          <StatusPill tone="neutral">Draft</StatusPill>
        ) : (
          <StatusPill tone={pill.tone}>{pill.label}</StatusPill>
        )}
        </div>
        {!editing ? (
          <button
            type="button"
            className={SECONDARY_BUTTON_SM}
            onClick={onEdit}
            aria-label={`${row.waiting ? "Write" : "Edit"}: ${LINE_NAMES[group.line]}, ${row.language_name}`}
          >
            {row.waiting ? "Write it" : "Edit"}
          </button>
        ) : null}
      </div>
      {editing ? (
        <LineEditor
          line={group.line}
          saidBy={group.said_by}
          row={row}
          maxChars={maxChars}
          onClose={onClose}
        />
      ) : null}
    </li>
  );
}

/**
 * The fixed sentences callers hear in one language (D-1119): what agents say, and what our own
 * call service says when something behind a call fails. A line saved here reaches callers at
 * once; one decided in the review waits for Publish. The AI and recording notices are not here.
 */
export function LinesSection({ language, enabled }: { language: string; enabled: boolean }) {
  const list = useVoiceLines(enabled);
  const editing = useOpenRows();
  if (!list.data) {
    return list.error != null ? (
      <ProblemNotice error={list.error} what="The lines could not be read." onRetry={() => void list.refetch()} />
    ) : (
      <Skeleton rows={4} label="Loading the lines" />
    );
  }
  const { lines, max_chars } = list.data;
  return (
    <div className="space-y-6">
      {KINDS.map((kind) => {
        const rows = lines
          .filter((group) => group.said_by === kind.said_by)
          .flatMap((group) =>
            group.languages.filter((row) => row.language === language).map((row) => ({ group, row })),
          );
        return rows.length > 0 ? (
          <Section key={kind.said_by} headingLevel={3} title={kind.title} description={kind.description}>
            <ul className="divide-y divide-line">
              {rows.map(({ group, row }) => {
                const key = `${group.line}.${row.language}`;
                return (
                  <LineRow
                    key={key}
                    group={group}
                    row={row}
                    maxChars={max_chars}
                    editing={editing.has(key)}
                    onEdit={() => editing.open(key)}
                    onClose={() => editing.close(key)}
                  />
                );
              })}
            </ul>
          </Section>
        ) : null;
      })}
    </div>
  );
}
