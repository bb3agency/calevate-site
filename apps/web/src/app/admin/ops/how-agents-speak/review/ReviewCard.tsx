"use client";

import { useEffect, useRef, useState, type ReactNode, type Ref } from "react";
import clsx from "clsx";

import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, retryCanCure, useActionFeedback, useAsyncAction } from "@/components/arc/feedback";
import { Panel } from "@/components/console/panel";
import { ProgressBar } from "@/components/interior/progress-bar";
import { FIELD, FIELD_HINT, FIELD_LABEL, NoticeBox } from "@/components/ui";
import { Why } from "@/components/why";
import { itemId, useSaveWords, type Review, type ReviewItem } from "@/lib/api/speaking";
import type { StyleValue } from "@/lib/api/spokenStyle";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

import { describeItem, heardOn, waitingSummary } from "../describe";
import { textToTurns } from "../StyleEntries";
import { Helps } from "./Helps";
import { ItemWords, editText, longestEdit } from "./ItemWords";
import { useReviewQueue, type QuickAction } from "./useReviewQueue";

/** A button's key, drawn on it. Not on a phone, which has no keys. */
function KeyHint({ children }: { children: string }) {
  return (
    <kbd
      aria-hidden
      className="rounded border border-current/25 px-1.5 font-sans text-[0.6875rem] font-medium leading-4 opacity-70 touch:hidden"
    >
      {children}
    </kbd>
  );
}

const typing = (el: Element | null) =>
  el instanceof HTMLElement && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

/**
 * One key per action, while nobody is typing and nothing is open over the review. Only while the
 * focus is in the review or nowhere at all, so a single letter never acts from another part of
 * the page (WCAG 2.1.4).
 */
function useReviewKeys(active: boolean, box: React.RefObject<HTMLElement | null>, keys: Record<string, (() => void) | null>) {
  const held = useRef(keys);
  held.current = keys;
  useEffect(() => {
    if (!active) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
      const at = document.activeElement;
      if (typing(at) || document.querySelector('[role="dialog"]')) return;
      if (at && at !== document.body && !box.current?.contains(at)) return;
      const act = held.current[event.key.toLowerCase()];
      if (!act) return;
      event.preventDefault();
      act();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, box]);
}

/** The words keep their size while they are typed. `!` beats the field's own small text. */
function typedSize(item: ReviewItem, words: string): string {
  if (item.kind === "example") return "text-[1.125rem]! leading-[1.7]!";
  if (words.length <= 22) return "text-[1.75rem]! leading-[1.55]! sm:text-[2.25rem]!";
  return words.length <= 90 ? "text-[1.375rem]! leading-[1.6]! sm:text-[1.625rem]!" : "text-[1.25rem]! leading-[1.65]!";
}

function newValue(item: ReviewItem, words: string): StyleValue {
  if (item.kind === "swap") {
    const before = item.value ?? item.before;
    return { formal: item.key, spoken: words, in_prompt: before?.in_prompt ?? false };
  }
  if (item.kind === "example") return { turns: textToTurns(words) };
  if (item.kind === "filler") return { text: words, use: item.value?.use ?? "" };
  return { text: words };
}

export function ReviewCard({
  review,
  active,
  onPublish,
}: {
  review: Review;
  active: boolean;
  onPublish: () => void;
}) {
  const queue = useReviewQueue(review.language, review);
  const save = useSaveWords(review.language);
  const saved = useActionFeedback(save, { errorDisplay: "inline" });
  const undo = useAsyncAction(queue.undo, { errorTitle: "Could not undo" });
  const retry = useAsyncAction(queue.retry, { errorDisplay: "inline" });
  const [edit, setEdit] = useState<{ id: string; text: string; from: string } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const main = useRef<HTMLButtonElement>(null);

  const item = queue.current;
  const id = item ? itemId(item) : null;
  const editing = edit !== null && edit.id === id ? edit : null;
  const unsaved = queue.unsaved[0];
  useUnsavedGuard(queue.unsaved.length > 0 || queue.saving || (editing !== null && editing.text !== editing.from));

  const openEdit = (text?: string) => {
    if (!item || id === null) return;
    save.reset();
    const from = editText(item);
    setEdit({ id, text: text ?? editing?.text ?? from, from });
  };
  // The caret goes to the words as soon as they can be changed, and back to the first button after.
  const isEditing = editing !== null;
  const wasEditing = useRef(false);
  useEffect(() => {
    if (isEditing) {
      const at = field.current;
      at?.focus();
      at?.setSelectionRange(at.value.length, at.value.length);
    } else if (wasEditing.current) main.current?.focus();
    wasEditing.current = isEditing;
  }, [isEditing]);

  const quick = (action: QuickAction) => {
    setEdit(null);
    queue.quick(action);
  };
  const words = editing?.text.trim() ?? "";
  const send = () => {
    if (!item || !words || save.isPending) return;
    // Nothing was changed, so the words are kept; a line nobody wrote has no words to keep.
    if (words === editing?.from && item.source !== "missing") {
      quick("keep");
      return;
    }
    save.mutate(
      { kind: item.kind, key: item.key, action: "change", value: newValue(item, words), revision: null },
      {
        onSuccess: () => {
          setEdit(null);
          queue.moveOn();
        },
      },
    );
  };
  const goBack = () => {
    setEdit(null);
    undo.run();
  };

  useReviewKeys(active && !isEditing, box, {
    k: () => quick("keep"),
    c: () => openEdit(),
    r: item?.can_remove ? () => quick("remove") : null,
    s: () => queue.skip(),
    u: queue.canUndo && undo.status !== "pending" ? goBack : null,
  });

  const { total } = review.progress;
  const checked = total - queue.left;
  const waiting = waitingSummary(review.progress);
  // Always drawn, so nothing moves when there is first something to undo.
  const undoButton = (className = "") => (
    <ActionButton
      variant="secondary"
      status={undo.status === "pending" ? "pending" : "idle"}
      pendingLabel="Undoing…"
      disabled={!queue.canUndo}
      onClick={goBack}
      aria-keyshortcuts="U"
      className={clsx("touch:min-h-12", className)}
    >
      Undo <KeyHint>U</KeyHint>
    </ActionButton>
  );

  return (
    <div ref={box} className="flex min-w-0 max-w-3xl flex-col gap-4">
      <ProgressBar value={checked} max={total} label={`${checked} of ${total} checked`} completeLabel="All checked" />

      {unsaved ? (
        <NoticeBox tone="warn" title={queue.unsaved.length === 1 ? "One answer is not saved" : `${queue.unsaved.length} answers are not saved`}>
          <div className="space-y-2">
            <p>
              {retryCanCure(unsaved.error)
                ? "Keep going. Send them again when you are back online."
                : unsaved.error instanceof Error
                  ? unsaved.error.message
                  : "The server did not take it."}
            </p>
            {retryCanCure(unsaved.error) ? (
              <ActionButton variant="secondary-sm" status={retry.status} pendingLabel="Saving…" onClick={() => retry.run()}>
                Save now
              </ActionButton>
            ) : (
              <ActionButton variant="secondary-sm" onClick={() => queue.putBack(unsaved.id)}>
                Show it again
              </ActionButton>
            )}
          </div>
        </NoticeBox>
      ) : null}

      <Panel>
        {item === null || id === null ? (
          <div className="space-y-4">
            <div className="space-y-1">
              <h2 className="text-title text-ink">All of {review.name} is checked</h2>
              <p className="text-body text-ink-muted">{waiting ? `${waiting}, not published yet.` : "Everything is published."}</p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              {waiting ? (
                <ActionButton waitingFor={queue.saving ? "Saving your last answer." : null} onClick={onPublish}>
                  Publish
                </ActionButton>
              ) : null}
              {undoButton()}
            </div>
          </div>
        ) : (
          <form
            noValidate
            onSubmit={(event) => {
              event.preventDefault();
              send();
            }}
          >
            {/* A floor under the words, so the buttons stay where the hand left them. */}
            <div className="flex min-h-[19rem] flex-col gap-6 sm:min-h-[21rem]">
              <div className="space-y-0.5">
                <h2 className="text-heading text-ink">{describeItem(item).title}</h2>
                {describeItem(item).when ? (
                  <p className="max-w-prose text-body text-ink-muted">{describeItem(item).when}</p>
                ) : null}
              </div>
              {editing ? (
                <div className="space-y-1">
                  {item.kind === "swap" ? (
                    <p className="text-body text-ink-muted">
                      Instead of <span lang={review.language}>{item.key}</span>, agents say
                    </p>
                  ) : null}
                  <label className="block" htmlFor="review-words">
                    <span className={item.kind === "example" ? FIELD_LABEL : "sr-only"}>
                      {item.kind === "example" ? "One line each, starting Caller: or Agent:" : "The words"}
                    </span>
                    <textarea
                      ref={field}
                      id="review-words"
                      lang={review.language}
                      rows={item.kind === "example" ? 8 : words.length > 90 ? 4 : 2}
                      maxLength={longestEdit(item, review)}
                      enterKeyHint={item.kind === "example" ? "enter" : "done"}
                      value={editing.text}
                      onChange={(event) => setEdit({ ...editing, text: event.target.value })}
                      onKeyDown={(event) => {
                        if (event.key === "Escape") {
                          event.preventDefault();
                          setEdit(null);
                        }
                        // A sample call has lines of its own; every other item is one line.
                        if (event.key === "Enter" && !event.nativeEvent.isComposing && (item.kind !== "example" || event.ctrlKey || event.metaKey)) {
                          event.preventDefault();
                          send();
                        }
                      }}
                      aria-invalid={save.error ? true : undefined}
                      className={clsx(FIELD, "font-medium", typedSize(item, words))}
                    />
                  </label>
                  {item.kind === "line" ? (
                    <span className={FIELD_HINT}>
                      {review.language.startsWith("en-") ? "One plain line." : `Every word in ${review.name} letters, English words too.`}
                    </span>
                  ) : null}
                  {save.error ? <WriteFailure error={save.error} actionLabel="Save" /> : null}
                </div>
              ) : (
                <div aria-live="polite">
                  <ItemWords item={item} language={review.language} name={review.name} />
                </div>
              )}
              <div className="mt-auto space-y-3">
                {heardOn(item, review.calls_days) ? (
                  <p className="text-meta text-ink-muted">{heardOn(item, review.calls_days)}</p>
                ) : null}
                <Helps
                  key={id}
                  review={review}
                  item={item}
                  words={editing ? words : null}
                  onPick={openEdit}
                />
              </div>
            </div>

            <Actions>
              {editing ? (
                <div className={clsx(MAIN_ROW, "max-sm:pr-12")}>
                  <ActionButton
                    type="submit"
                    status={saved.status}
                    retryable={saved.retryable}
                    disabled={!words}
                    pendingLabel="Saving…"
                    successLabel="Saved"
                    className="col-span-2 touch:min-h-12"
                  >
                    Save
                  </ActionButton>
                  <ActionButton variant="secondary" disabled={save.isPending} onClick={() => setEdit(null)} className="touch:min-h-12">
                    Cancel
                  </ActionButton>
                </div>
              ) : (
                <>
                  <div className={MAIN_ROW}>
                    {item.source === "missing" ? (
                      <Key main={main} letter="C" onPress={() => openEdit()}>
                        Write it
                      </Key>
                    ) : (
                      <Key main={main} letter="K" onPress={() => quick("keep")}>
                        Keep
                      </Key>
                    )}
                    {undoButton("max-sm:order-first sm:hidden!")}
                  </div>
                  <div className={SIDE_ROW}>
                    {item.source === "missing" ? (
                      <Key letter="K" onPress={() => quick("keep")}>
                        Keep English
                      </Key>
                    ) : (
                      <Key letter="C" onPress={() => openEdit()}>
                        Change
                      </Key>
                    )}
                    {item.can_remove ? (
                      <Key letter="R" onPress={() => quick("remove")}>
                        Remove
                      </Key>
                    ) : null}
                    <Key letter="S" onPress={queue.skip}>
                      Skip
                    </Key>
                    {undoButton("ml-auto max-sm:hidden!")}
                  </div>
                </>
              )}
            </Actions>
          </form>
        )}
      </Panel>
      {/* Under the words, not over them: it appears after the first answer, and nothing above moves. */}
      {waiting && item ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <ActionButton variant="secondary" onClick={onPublish}>
            Publish what is done
          </ActionButton>
          <p className="text-meta text-ink-muted">{waiting}</p>
        </div>
      ) : null}
      <Why label="How this works">
        <p>
          {review.calls_read === null
            ? "Calls could not be counted just now, so what every caller hears comes first."
            : review.calls_read === 0
              ? "There are no real calls yet, so what every caller hears comes first."
              : `Words agents used on the last ${review.calls_read} real calls come first, then what every caller hears.`}
        </p>
        <p>You can stop at any item and carry on later. A skipped item comes back at the end.</p>
      </Why>
    </div>
  );
}

/** On a phone Keep takes two thirds, so the thumb finds it without looking. */
const MAIN_ROW = "grid grid-cols-3 gap-2 sm:flex";
const SIDE_ROW = "flex gap-2 pr-12 sm:flex-1 sm:pr-0";

function Key({
  letter,
  main,
  onPress,
  children,
}: {
  letter: string;
  /** Set on the first button only: it takes the focus back when an edit closes. */
  main?: Ref<HTMLButtonElement>;
  onPress: () => void;
  children: ReactNode;
}) {
  return (
    <ActionButton
      ref={main}
      variant={main ? "primary" : "secondary"}
      onClick={onPress}
      aria-keyshortcuts={letter}
      className={clsx("touch:min-h-12", main ? "col-span-2" : "px-2! max-sm:flex-1 sm:px-3!")}
    >
      {children} <KeyHint>{letter}</KeyHint>
    </ActionButton>
  );
}

/**
 * Where the thumb is: under the words on a desk, held at the bottom of the screen on a phone. On
 * a phone the second row stops short of the corner Pip's button floats in, and the bar hangs into
 * the page's own bottom padding so it sits on the edge of the glass.
 */
function Actions({ children }: { children: ReactNode }) {
  return (
    <div className="sticky -bottom-4 z-sticky -mx-4 -mb-4 mt-6 flex flex-col gap-2 rounded-b-card border-t border-line bg-surface px-4 pb-[calc(1rem+env(safe-area-inset-bottom,0px))] pt-3 sm:static sm:mx-0 sm:mb-0 sm:flex-row sm:items-center sm:px-0 sm:pb-0">
      {children}
    </div>
  );
}
