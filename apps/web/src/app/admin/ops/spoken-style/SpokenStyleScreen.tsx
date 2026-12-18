"use client";

import { useState } from "react";
import { CheckCircle2, CircleAlert } from "lucide-react";

import { useAdminAccess } from "@/app/admin/access";
import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { FoldPanel } from "@/components/console/foldPanel";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
} from "@/components/ui";
import { lookup } from "@/lib/lookup";
import {
  ADDABLE_KINDS,
  KIND_LABELS,
  KIND_ORDER,
  entrySummary,
  reviewStamp,
  useChangeEntry,
  usePublishSpokenStyle,
  useSpokenStyle,
  useSpokenStyles,
  type EntryAction,
  type EntryKind,
  type LanguageStyle,
  type StyleEntry,
  type StyleValue,
} from "@/lib/api/spokenStyle";
import { StatusPill } from "@/components/console/statusPill";
import { SegmentedControl } from "@/components/interior/segmented-control";
import type { NoticeTone } from "@/components/ui";

/** Which call an opening starts (`whyb_shared.spoken_style.OPENING_KEYS`). */
const OPENING_LABELS: Readonly<Record<string, string>> = {
  inbound: "Answering a call",
  outbound: "Calling someone",
  test_call: "A receptionist ringing its owner on a free-trial test call",
  inbound_introduced: "Answering a call, after the agent has introduced itself",
  outbound_introduced: "Calling someone, after the agent has introduced itself",
  test_call_introduced: "The free-trial test call, after the agent has introduced itself",
  outbound_reason: "Why we are calling, said right after the agent introduces itself",
  outbound_name_check: "Checking the name of a lead we know, with {name}",
};

const STATUS_LABELS: Record<StyleEntry["status"], string> = {
  approved: "Approved",
  needs_review: "Needs review",
  retired: "Retired",
};

type ChangeAction = EntryAction;

/** The toast after an entry write. */
const CHANGE_DONE: Record<ChangeAction, string> = {
  approve: "Approved",
  edit: "Saved and approved",
  add: "Added and approved",
  retire: "Retired",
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
    thinking: Boolean(value?.thinking),
  };
}

function valueOf(kind: EntryKind, draft: Draft): StyleValue {
  if (kind === "swap") {
    return { formal: draft.formal.trim(), spoken: draft.spoken.trim(), in_prompt: draft.inPrompt };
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
          {adding ? "Add and approve" : "Save and approve"}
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
  busy,
  statusOf,
  editing,
  onEdit,
  onAction,
  onSave,
  onCancel,
}: {
  entry: StyleEntry;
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
        <p className="min-w-0 flex-1 whitespace-pre-line text-body text-ink">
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
          {entry.kind === "filler" && entry.value?.thinking ? (
            <span className="ml-2 text-meta text-ink-muted">· said while a reply is slow</span>
          ) : null}
        </p>
        <StatusPill tone={lookup(STATUS_TONES, entry.status) ?? "neutral"}>
          {lookup(STATUS_LABELS, entry.status) ?? entry.status}
        </StatusPill>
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
              aria-label={`Approve: ${summary.slice(0, 60)}`}
            >
              Approve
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
              aria-label={`Retire: ${summary.slice(0, 60)}`}
            >
              Retire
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

function PublishForm({ view }: { view: LanguageStyle }) {
  const publish = usePublishSpokenStyle(view.language);
  const publishFeedback = useActionFeedback(publish, { errorDisplay: "inline" });
  const [reviewer, setReviewer] = useState("");
  const [note, setNote] = useState("");
  const nothing = view.unpublished_changes === 0;
  return (
    <form
      className="space-y-3"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        publish.mutate({
          reviewerName: reviewer.trim(),
          note,
          confirmation: view.publish_confirmation,
        });
      }}
    >
      <p className="text-body text-ink-muted">
        {nothing
          ? "Nothing changed since the last publish."
          : `${view.unpublished_changes} change${view.unpublished_changes === 1 ? "" : "s"} not published. Publishing updates every live agent in this language within minutes.`}
      </p>
      <div className="grid grid-cols-1 gap-3">
        <label className="block" htmlFor="style-reviewer">
          <span className={FIELD_LABEL}>Reviewed by</span>
          <input
            id="style-reviewer"
            required
            minLength={2}
            maxLength={80}
            value={reviewer}
            onChange={(e) => setReviewer(e.target.value)}
            className={FIELD}
          />
          <span className={FIELD_HINT}>The native speaker who read it, as the stamp should show.</span>
        </label>
        <label className="block" htmlFor="style-note">
          <span className={FIELD_LABEL}>Note (optional)</span>
          <input
            id="style-note"
            maxLength={500}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className={FIELD}
          />
        </label>
      </div>
      <ActionButton
        type="submit"
        status={publishFeedback.status}
        disabled={nothing || reviewer.trim().length < 2}
        pendingLabel="Publishing…"
        successLabel="Published"
      >
        Publish to live agents
      </ActionButton>
      {publish.error ? <WriteFailure error={publish.error} actionLabel="Publish to live agents" /> : null}
      {publish.isSuccess ? (
        <p className="flex items-start gap-2 text-body text-ink-muted">
          <CheckCircle2 aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
          <span>Published. Live agents are being updated with these words.</span>
        </p>
      ) : null}
    </form>
  );
}

function LanguageReview({ view }: { view: LanguageStyle }) {
  const change = useChangeEntry(view.language);
  // A toast for every outcome: an approved or retired entry loses the button that was
  // pressed, and a saved form closes, so the button cannot carry the result.
  const changeFeedback = useActionFeedback(change, {
    errorDisplay: "inline",
    successToast: (_data, vars) => CHANGE_DONE[vars.action],
  });
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState<EntryKind | null>(null);
  // Opens on what is left to review, and on every entry once nothing is.
  const waiting = view.entries.filter((entry) => entry.status === "needs_review").length;
  const [picked, setPicked] = useState<"review" | "all" | null>(null);
  const show = picked ?? (waiting > 0 ? "review" : "all");
  const busy = change.isPending;
  const stamp = reviewStamp(view);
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

  return (
    // Publishing reaches every live agent in the language, so it stands beside the entries,
    // where it is seen whatever kind is being read; on a phone it follows them, as it is done after.
    <PageColumns
      side={
        <>
      <NoticeBox
        tone={view.review === "native_reviewed" ? "ok" : "warn"}
        icon={<CircleAlert aria-hidden className="h-5 w-5" />}
        title={
          view.review === "native_reviewed"
            ? `${view.name}: reviewed by a native speaker`
            : `${view.name}: awaiting native review`
        }
      >
        <p>
          {stamp ?? "Not reviewed yet."} {view.approved} of {view.total} entries approved.
        </p>
      </NoticeBox>

      <Section panel title="Publish">
        <PublishForm view={view} />
      </Section>
        </>
      }
    >

      {change.error ? (
        <Panel>
          <WriteFailure error={change.error} actionLabel="Save" />
        </Panel>
      ) : null}

      <SegmentedControl
        label="Show"
        value={show}
        onValueChange={(value) => setPicked(value === "all" ? "all" : "review")}
        options={[
          { value: "review", label: `Needs review (${waiting})` },
          // No figure: a retired entry is listed here and is not in the "of N" the page counts.
          { value: "all", label: "All entries" },
        ]}
      />
      {show === "review" && waiting === 0 ? (
        <Panel>
          <p className="text-body text-ink-muted">Nothing needs review.</p>
        </Panel>
      ) : null}

      {KIND_ORDER.map((kind) => {
        const entries = view.entries.filter(
          (entry) =>
            entry.kind === kind &&
            // An entry being written stays, whatever is shown next.
            (show === "all" || entry.status === "needs_review" || editing === `${entry.kind}:${entry.key}`),
        );
        if (entries.length === 0 && (show === "review" ? adding !== kind : !ADDABLE_KINDS.has(kind))) return null;
        const label = lookup(KIND_LABELS, kind);
        return (
          <Section
            key={kind}
            panel
            title={label?.title ?? kind}
            description={label?.hint}
            action={
              ADDABLE_KINDS.has(kind) ? (
                <ActionButton
                  variant="secondary-sm"
                  disabled={busy}
                  onClick={() => {
                    setAdding(kind);
                    setEditing(null);
                  }}
                >
                  Add
                </ActionButton>
              ) : undefined
            }
          >
            {adding === kind && (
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
            )}
            {entries.length > 0 ? (
            <ul className="divide-y divide-line">
              {entries.map((entry) => {
                const id = `${entry.kind}:${entry.key}`;
                return (
                  <EntryRow
                    key={id}
                    entry={entry}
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
          </Section>
        );
      })}

      {view.history.length > 0 && (
        <FoldPanel title="Published before" aside={view.history.length} defaultOpen={false}>
          <ul className="space-y-1 text-body text-ink-muted">
            {view.history.map((item) => (
              <li key={item.published_at}>
                {reviewStamp({ reviewed_by: item.reviewer_name, reviewed_on: item.reviewed_on })}
                {item.note ? ` · ${item.note}` : ""}
              </li>
            ))}
          </ul>
        </FoldPanel>
      )}
    </PageColumns>
  );
}

/**
 * Ops > Spoken style (D-744): how agents speak each language, for the founder to review.
 * Every entry starts as AI-drafted and unreviewed; approving, editing, adding or retiring
 * changes the working copy, and publishing puts the reviewed words in every live agent.
 */
export function SpokenStyleScreen() {
  const access = useAdminAccess("ops:manage", "review how agents speak");
  const list = useSpokenStyles(!access.refused);
  // Opens on the server's first language (the one a new agent starts in) until one is picked.
  const [picked, setLanguage] = useState<string | null>(null);
  const language = picked ?? list.data?.languages[0]?.language ?? null;
  const view = useSpokenStyle(language, !access.refused);

  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && !view.data && view.error == null && list.error == null}
        summary={
          <>
            {view.data ? (
              <>
                {view.data.name}: <b>{view.data.approved} of {view.data.total}</b> entries approved
                {view.data.unpublished_changes > 0 ? (
                  <>
                    , <b>{view.data.unpublished_changes} {view.data.unpublished_changes === 1 ? "change" : "changes"}</b>{" "}
                    not published
                  </>
                ) : null}
                .{" "}
              </>
            ) : null}
            Words, numbers and sample calls agents use, per language. Review, then publish.
          </>
        }
        actions={
          !access.refused && list.data ? (
            <label className="block w-full sm:w-72" htmlFor="style-language">
              <span className={FIELD_LABEL}>Language</span>
              <select
                id="style-language"
                value={language ?? ""}
                onChange={(e) => setLanguage(e.target.value)}
                className={FIELD}
              >
                {list.data.languages.map((row) => (
                  <option key={row.language} value={row.language}>
                    {row.name} · {row.review === "native_reviewed" ? "reviewed" : `${row.approved} of ${row.total} approved`}
                  </option>
                ))}
              </select>
            </label>
          ) : undefined
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : (
        <>
          {list.error != null && (
            <Panel>
              <ProblemNotice error={list.error} onRetry={() => void list.refetch()} />
            </Panel>
          )}
          {!list.data && !list.error ? (
            <Panel>
              <Skeleton rows={1} label="Loading the languages" />
            </Panel>
          ) : null}
          {view.error != null && (
            <Panel>
              <ProblemNotice error={view.error} onRetry={() => void view.refetch()} />
            </Panel>
          )}
          {view.data ? (
            <LanguageReview key={view.data.language} view={view.data} />
          ) : view.error ? null : (
            <Panel>
              <Skeleton rows={6} label="Loading the spoken style" />
            </Panel>
          )}
        </>
      )}
    </PageStack>
  );
}
