"use client";

/**
 * A line's room as it is typed, and the way back when the AI notice switch was refused
 * because the opening line already says who is calling (D-865).
 *
 * Characters are counted as code points, which is how the server counts them: a Telugu
 * letter is one either way, an emoji is one here and two in a JavaScript `length`.
 */

import { useState } from "react";

import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { AskAssistant } from "@/components/copilot/AskAssistant";
import { FIELD, FIELD_LABEL, ProblemNotice } from "@/components/ui";
import type { Agent } from "@/lib/api/agents";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { useReplaceOpeningLine } from "@/lib/api/script";
import { useClientSession } from "@/lib/api/session";

/** The problem code for the AI notice refused because the opening line already says who is
 *  calling, which the notice now says (D-865). */
export const OPENING_INTRODUCES = "opening_introduces_agent";

export function problemCode(error: unknown): string | null {
  if (!error || typeof error !== "object") return null;
  const code = (error as { code?: unknown }).code;
  return typeof code === "string" ? code : null;
}

/** Characters as the server counts them, after the trim it applies. */
export function spokenLength(text: string): number {
  return [...text.trim()].length;
}

/** "N characters left", or how far over, for a line against its room. */
export function roomLabel(text: string, room: number): { label: string; over: boolean } {
  const left = room - spokenLength(text);
  if (left >= 0) {
    return { label: `${left} ${left === 1 ? "character" : "characters"} left`, over: false };
  }
  const over = -left;
  return { label: `${over} ${over === 1 ? "character" : "characters"} too long`, over: true };
}

/** The live counter under an opening-line box. Polite, so it is read when typing pauses. */
export function RoomCounter({ id, text, room }: { id: string; text: string; room: number }) {
  const { label, over } = roomLabel(text, room);
  return (
    <p
      id={id}
      aria-live="polite"
      className={`mt-1 text-xs tabular-nums ${over ? "font-medium text-warn" : "text-ink-muted"}`}
    >
      {label}
    </p>
  );
}

/**
 * Shown in place of the AI notice refused because the opening line already says who is
 * calling (`OPENING_INTRODUCES`): the refusal, the opening line in a box, Pip as the way to
 * rewrite it without the names (prefilled, never sent), and a Save that puts the line live
 * and switches the notice on again.
 */
export function IntroducedOpeningFix({
  agent,
  error,
  retry,
  retrying,
}: {
  agent: Agent;
  error: unknown;
  /** Switch the AI notice on again, once the new line is live. */
  retry: () => void;
  retrying: boolean;
}) {
  const session = useClientSession();
  const replace = useReplaceOpeningLine(session, agent.id);
  const replaceFeedback = useActionFeedback(replace, { errorDisplay: "inline" });
  const [line, setLine] = useState(agent.script_opening_line);
  const busy = replace.isPending || retrying;
  const status: FeedbackStatus = busy ? "pending" : replaceFeedback.status === "error" ? "error" : "idle";
  const save = () => replace.mutate(line, { onSuccess: () => retry() });

  return (
    <div className="mt-4 space-y-3">
      <ProblemNotice error={replace.error ?? error} />
      <div>
        <label className={FIELD_LABEL} htmlFor={`opening-intro-${agent.id}`}>
          Opening line
        </label>
        <textarea
          id={`opening-intro-${agent.id}`}
          className={FIELD}
          rows={3}
          value={line}
          onChange={(event) => setLine(event.target.value)}
        />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <AskAssistant
          prompt={`Rewrite the opening line of ${agent.name} without a greeting or any name, in the same language, keeping what it says.`}
          label={`Ask ${ASSISTANT_NAME} to rewrite it`}
        />
        <ActionButton
          variant="primary-sm"
          status={status}
          pendingLabel="Saving…"
          disabled={spokenLength(line) === 0}
          onClick={save}
        >
          Save and switch on
        </ActionButton>
      </div>
      <p className="text-xs text-ink-muted">
        Goes live at once. The rest of the script stays.
      </p>
    </div>
  );
}
