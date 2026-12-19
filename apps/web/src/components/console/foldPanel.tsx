"use client";

/**
 * PANELS THAT FOLD, for a converted page that is many sections long (Knowledge, a line).
 *
 * Not campaigns' `FoldSection`: that one gives every section its own colour and edge, stays as
 * the founder has it, and must not change when this does. The two keep the same memory (the
 * same storage key), so a page that moves from one to the other opens as its reader left it.
 */

import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ChevronDown } from "lucide-react";

import { InfoTip } from "@/components/console/infoTip";
import { Panel } from "@/components/console/panel";
import { SECONDARY_BUTTON_SM } from "@/components/ui";
import { keepInView } from "@/lib/keepInView";

// A counter, not a boolean: the same button pressed twice still reaches panels changed by hand since.
type Command = { open: boolean; seq: number };
const FoldCommand = createContext<Command | null>(null);

const storageKeyOf = (pathname: string | null, name: string) => `whyb:fold:${pathname}:${name}`;

function readFold(key: string): boolean | null {
  try {
    const value = window.localStorage.getItem(key);
    return value === "open" ? true : value === "closed" ? false : null;
  } catch {
    return null;
  }
}

function writeFold(key: string, open: boolean): void {
  try {
    window.localStorage.setItem(key, open ? "open" : "closed");
  } catch {
    // No storage (a private window): the panel still folds, it just is not remembered.
  }
}

/** Collapse all / Expand all over the `FoldPanel`s inside it. */
export function FoldPanels({ header, children }: { header?: ReactNode; children: ReactNode }) {
  const [command, setCommand] = useState<Command | null>(null);
  const press = (button: HTMLElement, open: boolean) => {
    keepInView(button);
    setCommand((was) => ({ open, seq: (was?.seq ?? 0) + 1 }));
  };
  return (
    <FoldCommand.Provider value={command}>
      <div className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">{header}</div>
          <div className="flex items-center gap-2">
            <button type="button" className={SECONDARY_BUTTON_SM} onClick={(e) => press(e.currentTarget, false)}>
              Collapse all
            </button>
            <button type="button" className={SECONDARY_BUTTON_SM} onClick={(e) => press(e.currentTarget, true)}>
              Expand all
            </button>
          </div>
        </div>
        {children}
      </div>
    </FoldCommand.Provider>
  );
}

export function FoldPanel({
  title,
  aside,
  hint,
  info,
  id,
  defaultOpen = true,
  reveal = 0,
  onOpenChange,
  children,
}: {
  title: string;
  /** A short count or state at the row's end: "12 answers", a `StatusPill`. */
  aside?: ReactNode;
  /** One line beside the title. */
  hint?: ReactNode;
  /** More about it, behind an ⓘ. */
  info?: ReactNode;
  /** For a link to land on; a link that names it opens it. */
  id?: string;
  defaultOpen?: boolean;
  /** Each new value opens the panel ("Show me" landing on something inside a folded one). */
  reveal?: number;
  /** Told whether it is open, however that came about, so a costly list is read only once seen. */
  onOpenChange?: (open: boolean) => void;
  children: ReactNode;
}) {
  const [open, setOpenState] = useState(defaultOpen);
  const command = useContext(FoldCommand);
  const bodyId = useId();
  const box = useRef<HTMLDivElement>(null);
  const storageKey = storageKeyOf(usePathname(), id ?? title);
  const setOpen = useCallback(
    (next: boolean) => {
      setOpenState(next);
      writeFold(storageKey, next);
    },
    [storageKey],
  );
  // After mount, not in useState: the server has no storage to read. The panel is drawn only
  // once its data is in, so the browser's own jump to `#id` found nothing; do it here.
  useEffect(() => {
    const landed = () => {
      if (id === undefined || window.location.hash.slice(1) !== id) return false;
      setOpenState(true);
      box.current?.scrollIntoView?.({ block: "start" });
      return true;
    };
    if (!landed()) {
      const saved = readFold(storageKey);
      if (saved !== null) setOpenState(saved);
    }
    // A link on the same page changes the hash without mounting anything.
    window.addEventListener("hashchange", landed);
    return () => window.removeEventListener("hashchange", landed);
  }, [storageKey, id]);
  useEffect(() => {
    if (reveal > 0) setOpen(true);
  }, [reveal, setOpen]);
  const told = useRef(onOpenChange);
  told.current = onOpenChange;
  useEffect(() => told.current?.(open), [open]);
  const lastCommand = useRef(command);
  useEffect(() => {
    if (command && command !== lastCommand.current) setOpen(command.open);
    lastCommand.current = command;
  }, [command, setOpen]);

  return (
    <div ref={box} id={id} className="scroll-mt-6">
      <Panel as="section">
        {/* The button holds only the name; its ::after covers the row, so a press anywhere on it
            folds, while a link in the hint and the ⓘ stay their own controls above it. */}
        <div className="relative flex items-center gap-3">
          <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-0.5">
            <h2 className="min-w-0">
              <button
                type="button"
                aria-expanded={open}
                aria-controls={bodyId}
                onClick={(event) => {
                  keepInView(event.currentTarget);
                  setOpen(!open);
                }}
                className="flex min-w-0 flex-row-reverse items-center justify-end gap-2 text-left text-heading text-ink after:absolute after:-inset-1.5 after:rounded-md after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-brand touch:after:-inset-y-2.5"
              >
                {/* The name comes first and the row is reversed: a flex row takes its baseline from
                    its first item, and from the arrow the hint beside it hung 4px low. */}
                <span className="min-w-0 [overflow-wrap:anywhere]">{title}</span>
                <ChevronDown
                  aria-hidden
                  className={`size-4 shrink-0 text-ink-muted motion-safe:transition-transform ${open ? "" : "-rotate-90"}`}
                />
              </button>
            </h2>
            {hint ? (
              <span className="pointer-events-none text-meta text-ink-muted [&_a]:pointer-events-auto [&_a]:relative">{hint}</span>
            ) : null}
          </div>
          {info ? (
            <span className="relative shrink-0">
              <InfoTip label={title.toLowerCase()} align="end">
                {info}
              </InfoTip>
            </span>
          ) : null}
          {aside ? <span className="shrink-0 text-meta tabular-nums text-ink-muted">{aside}</span> : null}
        </div>
        {/* Hidden, not unmounted, so a half-filled form survives a fold. */}
        <div id={bodyId} hidden={!open} className="mt-3">
          {children}
        </div>
      </Panel>
    </div>
  );
}
