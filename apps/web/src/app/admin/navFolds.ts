"use client";

import { useCallback, useSyncExternalStore } from "react";

/** Per browser: the sidebar groups the operator opened or closed, by heading. */
const STORAGE_KEY = "whyb:admin-nav-folds";

const listeners = new Set<() => void>();
/** Stands in for storage the browser refuses, so a fold still holds until the page is reloaded. */
let unsaved = "";

function read(): string {
  try {
    return window.localStorage.getItem(STORAGE_KEY) ?? "";
  } catch {
    return unsaved;
  }
}

function parse(raw: string): Record<string, unknown> {
  try {
    const value: unknown = JSON.parse(raw);
    return value !== null && typeof value === "object" ? { ...value } : {};
  } catch {
    return {};
  }
}

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  window.addEventListener("storage", onChange);
  return () => {
    listeners.delete(onChange);
    window.removeEventListener("storage", onChange);
  };
}

/**
 * Which sidebar groups the operator left open or closed. `undefined` for a group they never
 * touched, which then follows its own `startsFolded`.
 *
 * Read during render rather than in an effect after mount: the effect would draw every group
 * folded and then slide the remembered ones open on each full page load.
 */
export function useNavFolds(): {
  chosen: (heading: string) => boolean | undefined;
  set: (heading: string, open: boolean) => void;
} {
  const raw = useSyncExternalStore(subscribe, read, () => "");
  const chosen = useCallback(
    (heading: string) => {
      const value = parse(raw)[heading];
      return typeof value === "boolean" ? value : undefined;
    },
    [raw],
  );
  const set = useCallback((heading: string, open: boolean) => {
    const next = JSON.stringify({ ...parse(read()), [heading]: open });
    unsaved = next;
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Storage refused: `unsaved` carries the choice for this visit.
    }
    listeners.forEach((tell) => tell());
  }, []);
  return { chosen, set };
}
