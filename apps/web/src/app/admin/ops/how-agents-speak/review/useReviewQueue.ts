import { useCallback, useEffect, useRef, useState } from "react";

import {
  itemId,
  sendDecision,
  useItemNow,
  useKeepDecided,
  type Review,
} from "@/lib/api/speaking";

/** A press that needs no words: it is saved behind the next item. */
export type QuickAction = "keep" | "remove";

interface Unsaved {
  id: string;
  action: QuickAction;
  error: unknown;
}

const skippedKey = (language: string) => `whyb:review-skipped:${language}`;

function readSkipped(language: string): string[] {
  try {
    const held: unknown = JSON.parse(window.localStorage.getItem(skippedKey(language)) ?? "[]");
    return Array.isArray(held) ? held.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

function writeSkipped(language: string, ids: string[]) {
  try {
    window.localStorage.setItem(skippedKey(language), JSON.stringify(ids));
  } catch {
    // No storage (a private window): a skipped item is asked about again next time.
  }
}

/**
 * Which item is on screen, and what happened to the ones before it.
 *
 * Keep and Remove show the next item at once and save behind it, in order, because a reviewer
 * presses one of them a hundred times and a wait each time is the whole cost. A save that fails
 * never moves the item being read: it is held, named and sent again by `retry`. The item on
 * screen is chosen when a press is made, never by the data, so a refetch cannot swap it.
 */
export function useReviewQueue(language: string, review: Review) {
  const keepDecided = useKeepDecided(language);
  const itemNow = useItemNow(language);
  const [done, setDone] = useState<ReadonlySet<string>>(new Set());
  const [skipped, setSkipped] = useState<string[]>([]);
  const [past, setPast] = useState<{ id: string; skipped: boolean }[]>([]);
  const [unsaved, setUnsaved] = useState<Unsaved[]>([]);
  const [saving, setSaving] = useState(0);
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const failed = useRef<ReadonlyMap<string, Unsaved>>(new Map());

  const waiting = useCallback(
    (without: ReadonlySet<string>, later: readonly string[]) => {
      const left = review.items
        .filter((item) => item.status === "needs_review" && !without.has(itemId(item)))
        .map(itemId);
      return [...left.filter((id) => !later.includes(id)), ...later.filter((id) => left.includes(id))];
    },
    [review.items],
  );
  const [current, setCurrent] = useState<string | null>(() => waiting(new Set(), [])[0] ?? null);

  // After mount: the server has no storage to read.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const held = readSkipped(language);
    setSkipped(held);
    setCurrent(waiting(new Set(), held)[0] ?? null);
  }, [language, waiting]);

  const changeFailed = (change: (held: Map<string, Unsaved>) => void) => {
    const held = new Map(failed.current);
    change(held);
    failed.current = held;
    setUnsaved([...held.values()]);
  };

  const save = (id: string, action: QuickAction) => {
    const item = itemNow(id);
    if (!item) return Promise.resolve();
    setSaving((n) => n + 1);
    const sent = chain.current
      .then(() => sendDecision(language, { kind: item.kind, key: item.key, action }))
      .then(
        (decided) => {
          keepDecided(decided);
          changeFailed((held) => held.delete(id));
        },
        (error: unknown) => changeFailed((held) => held.set(id, { id, action, error })),
      )
      .finally(() => setSaving((n) => n - 1));
    chain.current = sent;
    return sent;
  };

  const passed = (id: string, isSkip: boolean) => {
    const nextDone = isSkip ? done : new Set(done).add(id);
    const others = skipped.filter((one) => one !== id);
    const nextSkipped = isSkip ? [...others, id] : others;
    setDone(nextDone);
    setSkipped(nextSkipped);
    writeSkipped(language, nextSkipped);
    setPast((held) => [...held, { id, skipped: isSkip }]);
    const queue = waiting(nextDone, nextSkipped);
    // The last one left has nothing to go after, so it stays.
    setCurrent(queue.find((one) => one !== id) ?? queue[0] ?? null);
  };

  const quick = (action: QuickAction) => {
    if (current === null) return;
    passed(current, false);
    void save(current, action);
  };

  const undo = async () => {
    const last = past.at(-1);
    if (!last) return;
    if (!last.skipped) {
      // The save it takes back may still be on its way.
      await chain.current;
      if (failed.current.has(last.id)) changeFailed((held) => held.delete(last.id));
      else {
        const item = itemNow(last.id);
        if (item) {
          const { kind, key, revision } = item;
          keepDecided(await sendDecision(language, { kind, key, action: "undo", revision }));
        }
      }
      setDone((held) => new Set([...held].filter((id) => id !== last.id)));
    } else {
      const without = skipped.filter((id) => id !== last.id);
      setSkipped(without);
      writeSkipped(language, without);
    }
    setPast((held) => held.slice(0, -1));
    setCurrent(last.id);
  };

  const retry = async () => {
    for (const one of failed.current.values()) await save(one.id, one.action);
    const still = [...failed.current.values()][0];
    if (still) throw still.error;
  };

  /** Back to an item whose decision the server will not take, however often it is sent. */
  const putBack = (id: string) => {
    changeFailed((held) => held.delete(id));
    setDone((held) => new Set([...held].filter((one) => one !== id)));
    setPast((held) => held.filter((one) => one.id !== id));
    setCurrent(id);
  };

  return {
    current: current === null ? null : (review.items.find((item) => itemId(item) === current) ?? null),
    /** Saves are counted as done the moment they are pressed, so the figure moves with the hand. */
    left: waiting(done, []).length,
    canUndo: past.length > 0,
    saving: saving > 0,
    unsaved: unsaved.map((one) => ({ ...one, item: review.items.find((item) => itemId(item) === one.id) })),
    quick,
    skip: () => {
      if (current !== null) passed(current, true);
    },
    /** For a change, which waits for its answer and is already in the cache. */
    moveOn: () => {
      if (current !== null) passed(current, false);
    },
    undo,
    retry,
    putBack,
  };
}
