"use client";

import { useEffect, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { SegmentedControl } from "@/components/interior/segmented-control";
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
  useChangeVoiceLine,
  useVoiceLines,
  type VoiceLine,
  type VoiceLineGroup,
  type VoiceLines,
} from "@/lib/api/voiceLines";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

import { useOpenRows } from "../useOpenRows";

const LINE_NAMES: Record<VoiceLineGroup["line"], string> = {
  handover: "Putting the caller through",
  on_the_line: "Are you still on the line?",
  still_there: "Can you see it?",
  still_on_call: "Are you still there?",
  say_again: "The answer did not come",
  trouble: "The call cannot go on",
  time_up: "The call ran out of time",
  cannot_share: "Asked for its instructions",
};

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

type Show = "asked" | "all";

/** What is said until the founder writes the line. */
function meanwhile(row: VoiceLine): string | null {
  if (row.source === "draft") return "Until then callers hear this draft, written by a machine.";
  if (row.source === "platform") return "The voice platform asks in its own words, in the caller's language.";
  if (row.source === "missing") return `No ${row.language_name} line yet. Callers hear the English one.`;
  return null;
}

/** "Telugu 4, Hindi 4": how many lines wait in each language. */
export function waitingByLanguage(lines: VoiceLines): string {
  const counts = new Map<string, number>();
  for (const group of lines.lines) {
    for (const row of group.languages) {
      // Counted at 0 too, so the languages keep the screen's order.
      counts.set(row.language_name, (counts.get(row.language_name) ?? 0) + (row.waiting ? 1 : 0));
    }
  }
  return [...counts]
    .filter(([, count]) => count > 0)
    .map(([name, count]) => `${name} ${count}`)
    .join(", ");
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
          <p className="text-body font-semibold text-ink">{row.language_name}</p>
          {row.said ? (
            <p
              className="break-words text-body text-ink-muted"
              lang={row.source === "missing" ? "en-IN" : row.language}
            >
              {row.said}
            </p>
          ) : null}
          {note && row.offered ? <p className="text-meta text-ink-muted">{note}</p> : null}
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
 * Ops > Call lines (D-1119): the fixed sentences agents say, and what our own call service says
 * when something behind a call fails. The founder writes each in each language. The AI and
 * recording notices are not here.
 */
export function CallLinesScreen() {
  const access = useAdminAccess("ops:manage", "change the fixed lines callers hear");
  const list = useVoiceLines(!access.refused);
  const editing = useOpenRows();
  // Opens on the lines waiting for words, as Call words does, and on every line once none waits.
  const [picked, setPicked] = useState<Show | null>(null);
  const show: Show = picked ?? (list.data && list.data.waiting > 0 ? "asked" : "all");

  const shown = (group: VoiceLineGroup) =>
    group.languages.filter(
      // A line being written stays, whatever is shown next.
      (row) => show === "all" || row.waiting || editing.has(`${group.line}.${row.language}`),
    );
  const rows = (group: VoiceLineGroup, offered: boolean, maxChars: number) =>
    shown(group)
      .filter((row) => row.offered === offered)
      .map((row) => {
        const key = `${group.line}.${row.language}`;
        return (
          <LineRow
            key={key}
            group={group}
            row={row}
            maxChars={maxChars}
            editing={editing.has(key)}
            onEdit={() => editing.open(key)}
            onClose={() => editing.close(key)}
          />
        );
      });

  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && !list.data && list.error == null}
        summary={
          <>
            {list.data && list.data.waiting > 0 ? (
              <>
                <b>{`${list.data.waiting} line${list.data.waiting === 1 ? " needs" : "s need"} your words`}</b>:{" "}
                <span>{`${waitingByLanguage(list.data)}.`}</span>{" "}
              </>
            ) : null}
            Fixed sentences callers hear, per language. Rewrite any of them.
          </>
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : list.error != null && !list.data ? (
        <Panel>
          <ProblemNotice error={list.error} what="The lines could not be read." onRetry={() => void list.refetch()} />
        </Panel>
      ) : !list.data ? (
        <Panel>
          <Skeleton rows={6} label="Loading the lines" />
        </Panel>
      ) : (
        <>
          <SegmentedControl
            label="Show"
            value={show}
            onValueChange={(value) => setPicked(value === "all" ? "all" : "asked")}
            options={[
              { value: "asked", label: `Needs your words (${list.data.waiting})` },
              { value: "all", label: `All lines (${list.data.lines.reduce((total, group) => total + group.languages.length, 0)})` },
            ]}
          />
          {list.data.lines.every((group) => shown(group).length === 0) ? (
            <Panel>
              <p className="text-body text-ink-muted">No line is waiting for your words.</p>
            </Panel>
          ) : null}
          {KINDS.filter((kind) =>
            list.data.lines.some((group) => group.said_by === kind.said_by && shown(group).length > 0),
          ).map((kind) => (
            <Section key={kind.said_by} title={kind.title} description={kind.description}>
              <div className="flex flex-col gap-(--panel-gap,1.25rem)">
                {list.data.lines
                  .filter((group) => group.said_by === kind.said_by && shown(group).length > 0)
                  .map((group) => {
                    const later = rows(group, false, list.data.max_chars);
                    return (
                      <Section
                        key={group.line}
                        panel
                        headingLevel={3}
                        title={LINE_NAMES[group.line]}
                        description={group.use}
                      >
                        <ul className="divide-y divide-line">
                          {rows(group, true, list.data.max_chars)}
                        </ul>
                        {later.length > 0 ? (
                          <details className="mt-3 text-body text-ink-muted">
                            <summary className="cursor-pointer font-semibold text-ink">
                              Languages clients cannot choose yet ({later.length})
                            </summary>
                            <ul className="mt-3 divide-y divide-line">{later}</ul>
                          </details>
                        ) : null}
                      </Section>
                    );
                  })}
              </div>
            </Section>
          ))}
        </>
      )}
    </PageStack>
  );
}
