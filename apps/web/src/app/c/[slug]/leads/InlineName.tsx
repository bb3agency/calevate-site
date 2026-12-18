"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { LoaderCircle, Pencil } from "lucide-react";

import type { Lead } from "@/lib/api/leads";
import { calledTimes, leadTitle } from "@/lib/leadLabels";
import { isImeComposing } from "@/lib/imeEnter";
import type { ReadAheadProps } from "@/lib/readAhead";

/**
 * The lead's name: a link to its screen, and — for anyone who may write — an inline edit.
 *
 * SURFACES §2 asks for "inline edit … (exit via Enter/click-out; no modal for
 * single-field edits)". The status and owner selects already satisfied the no-modal half
 * because a `<select>` has no commit step; the TEXT field is where "exit via Enter or
 * click-out" is a real interaction and where it was missing. `LeadUpdateIn.name` has
 * accepted an edit since the route shipped and nothing on the table sent one.
 *
 * ## What the interaction is, precisely
 *
 * - **Enter commits. Blur (click-out) commits.** Both, because they are the two ways
 *   people leave a cell and a field that only honoured one would silently discard work.
 * - **Escape cancels** and restores the stored value. Without it there is no way out of a
 *   half-typed name except saving it.
 * - **A commit with no change sends nothing.** The API would answer 200 either way, but a
 *   PATCH bumps `updated_at`, which is this table's sort key — clicking into a cell and
 *   out of it must not re-order the client's screen.
 *
 * ## Failure is the ROW's, not this cell's
 *
 * A failed inline edit that reverts with no message is a lie the user cannot see. This
 * component does not render that message, though — the row does, once, in its first cell
 * (`page.tsx::rowFailure`), because status, owner and name share one mutation and one
 * error slot, and three cells each rendering it would print the same sentence three
 * times. What this component owns is `saving`, which is genuinely per-control.
 *
 * The link is kept and the edit is a separate control beside it. Making the name itself
 * a button would cost the row its only navigation to the lead's timeline, and a single
 * element cannot be both a link and a text box.
 */
export function InlineName({
  lead,
  href,
  readAhead,
  canEdit,
  editReason,
  saving,
  onCommit,
}: {
  lead: Lead;
  href: string;
  /** Reads the lead's page ahead (`useReadAhead`). */
  readAhead?: ReadAheadProps;
  canEdit: boolean;
  /** Why editing is refused, said on the control rather than a screenful away. */
  editReason: string | null;
  saving: boolean;
  onCommit: (name: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(lead.name ?? "");
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (editing) input.current?.focus();
  }, [editing]);

  // The stored value moving under an open editor means somebody else changed this lead;
  // the draft is left alone (it is the person's unsaved typing) and the closed cell
  // simply shows the new truth.
  useEffect(() => {
    if (!editing) setDraft(lead.name ?? "");
  }, [editing, lead.name]);

  const commit = () => {
    setEditing(false);
    const next = draft.trim();
    if (next === (lead.name ?? "")) return;
    onCommit(next);
  };

  if (editing) {
    return (
      <span className="block">
        <input
          ref={input}
          value={draft}
          // The API caps the column at 120 characters and 422s beyond it.
          maxLength={120}
          aria-label={`Name for the lead on ${lead.phone_e164}`}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (isImeComposing(e)) return;
            if (e.key === "Enter") {
              e.preventDefault();
              commit();
            }
            if (e.key === "Escape") {
              e.preventDefault();
              setDraft(lead.name ?? "");
              setEditing(false);
            }
          }}
          className="w-full rounded-md border border-line bg-surface px-1.5 py-0.5 text-sm text-ink"
        />
        <span className="mt-0.5 block text-meta font-normal text-ink-faint">
          Enter to save, Escape to cancel
        </span>
      </span>
    );
  }

  return (
    // A floor under the name: among ten columns the table squeezed "Anjali Reddy" onto two lines
    // and a long Telugu name onto four.
    <span className="block min-w-40">
      <span className="flex items-center gap-1.5">
        {/* The lead's own screen, where the timeline lives. The href carries the lead ID
            and never the number — a URL reaches browser history, referrers and access
            logs, so hard rule 6 is stricter for a link than for text. */}
        {/* The number stands in for a name nobody has given yet; "No name" told the
            owner nothing they could act on. */}
        <Link href={href} {...readAhead} className={`hover:underline ${lead.name?.trim() ? "" : "whitespace-nowrap tabular-nums"}`}>
          {leadTitle(lead)}
        </Link>
        {canEdit && (
          // An icon button, so not `ActionButton` (its variants are labelled buttons). It
          // keeps the convention by hand: spins while the name it edited saves, and refuses
          // a press through `aria-disabled` so focus stays on it.
          <button
            type="button"
            aria-disabled={saving || undefined}
            aria-busy={saving || undefined}
            onClick={() => {
              if (!saving) setEditing(true);
            }}
            // Names the LEAD, like every other per-row control here: a screen reader
            // meeting a hundred buttons called "Edit" cannot tell which row it is on.
            aria-label={`Edit the name for the lead on ${lead.phone_e164}`}
            title={editReason ?? "Edit this name"}
            className={`rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 text-ink-faint touch:inline-flex touch:min-h-11 touch:min-w-11 touch:items-center touch:justify-center ${
              saving ? "cursor-progress" : "hover:text-ink"
            }`}
          >
            {saving ? (
              <LoaderCircle aria-hidden className="h-3 w-3 motion-safe:animate-spin" />
            ) : (
              <Pencil className="h-3 w-3" />
            )}
          </button>
        )}
      </span>
      {lead.is_repeat_caller && calledTimes(lead.call_count) && (
        <span className="block text-meta font-normal text-ink-faint">{calledTimes(lead.call_count)}</span>
      )}
      {saving && (
        <span className="mt-0.5 block text-meta font-normal text-ink-faint">Saving…</span>
      )}
    </span>
  );
}
