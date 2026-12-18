"use client";

// Adapted from interior.dev (github.com/ddoemonn/interior @3148000), MIT License,
// Copyright (c) 2026 ozzy. Full notice: ./LICENSE.
//
// Changes from upstream: the visible label is the button's own text (upstream drew it in
// an aria-hidden layer and gave the button sr-only text, so find-in-page and translation
// hit the wrong layer); a light thumb on a muted track replaces the dark masked thumb, so
// no second label layer is needed; an optional `count` per option; a value that matches no
// option checks nothing instead of option 0; disabled options say so to a pointer too;
// arrow-key changes jump the thumb instead of sliding it (keyboard actions do not
// animate); many options scroll inside a `ScrollRegion` at phone width rather than
// overflowing; repo tokens and touch sizing; a long row under the WHYB look is `LongRow`.

import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { animate, motion, useMotionValue, useReducedMotion, useTransform } from "motion/react";

import { useInPanel } from "@/components/console/panel";
import { ScrollRegion } from "@/components/ui";
import { useLook } from "@/lib/look";

const CELL = { type: "spring", stiffness: 520, damping: 40, mass: 0.45 } as const;

export type SegmentedOption = {
  value: string;
  label: string;
  /** A figure shown after the label, e.g. how many rows this option holds. */
  count?: string;
  /** A colour class for a 6px dot before the label, when each option is a coloured state. */
  dot?: string;
  disabled?: boolean;
};

export type SegmentedControlProps = {
  options: SegmentedOption[];
  /** The radiogroup's accessible name. */
  label: string;
  value: string;
  onValueChange: (value: string) => void;
  className?: string;
  /** Spans the content width on a phone (a page-level view switch), its own width from `sm`. */
  fill?: boolean;
  /** Draw a short row as separate labels too, where one track would be cut at a phone's edge. */
  labels?: boolean;
};

/** More options, or more words, than one track holds at 1024px. */
const LONG_OPTIONS = 4;
const LONG_WORDS = 40;

/**
 * One choice of a few. Under the WHYB look a long row (filters with counts) is drawn as separate
 * labels that wrap, because one track of eight equal cells was cut at its panel's edge even at 1440px.
 */
export function SegmentedControl(props: SegmentedControlProps) {
  const look = useLook();
  const { options, fill, labels = false } = props;
  const words = options.reduce((sum, option) => sum + option.label.length + (option.count?.length ?? 0), 0);
  const long = labels || options.length > LONG_OPTIONS || (words > LONG_WORDS && !(fill && options.length <= 2));
  return look && long ? <LongRow {...props} /> : <Track {...props} />;
}

/** The keyboard's way through the options: arrows, Home and End, skipping the disabled. */
function useRoving({ options, value, onValueChange }: Pick<SegmentedControlProps, "options" | "value" | "onValueChange">) {
  const count = Math.max(1, options.length);
  const index = options.findIndex((o) => o.value === value);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const fromKeyboard = useRef(false);

  const seek = (from: number, dir: number) => {
    let i = from;
    for (let k = 0; k < count; k++) {
      i = (i + dir + count) % count;
      if (!options[i]?.disabled) return i;
    }
    return from;
  };

  const go = (i: number) => {
    const option = options[i];
    if (!option || option.disabled) return;
    fromKeyboard.current = true;
    buttons.current[i]?.focus();
    if (option.value !== value) onValueChange(option.value);
  };

  const onKeyDown = (e: KeyboardEvent, i: number) => {
    const to =
      e.key === "ArrowRight" || e.key === "ArrowDown"
        ? seek(i, 1)
        : e.key === "ArrowLeft" || e.key === "ArrowUp"
          ? seek(i, -1)
          : e.key === "Home"
            ? seek(count - 1, 1)
            : e.key === "End"
              ? seek(0, -1)
              : null;
    if (to === null) return;
    e.preventDefault();
    go(to);
  };

  // The roving stop: the checked option, or the first enabled one when nothing matches.
  const tabStop = index >= 0 ? index : Math.max(0, options.findIndex((o) => !o.disabled));
  return { count, index, buttons, fromKeyboard, onKeyDown, tabStop };
}

const LABEL_FACE = {
  chosen: "border-transparent bg-brand-soft font-semibold text-brand-strong",
  other: "border-line bg-surface text-ink-muted hover:bg-ink/[0.04] hover:text-ink",
  disabled: "cursor-not-allowed border-line text-ink-faint/60",
} as const;

/**
 * Every option visible from 640px up, on as many lines as they need. On a phone they are one strip
 * that runs to the panel's edge and fades there for as long as more of it is out of sight.
 */
function LongRow({ options, label, value, onValueChange, className = "" }: SegmentedControlProps) {
  const { index, buttons, onKeyDown, tabStop } = useRoving({ options, value, onValueChange });
  const inPanel = useInPanel();
  const strip = useRef<HTMLDivElement>(null);
  const [hidden, setHidden] = useState({ before: false, after: false });

  useEffect(() => {
    const el = strip.current;
    if (!el) return;
    const measure = () => {
      const before = el.scrollLeft > 4;
      const after = el.scrollWidth - el.clientWidth - el.scrollLeft > 4;
      setHidden((was) => (was.before === before && was.after === after ? was : { before, after }));
    };
    measure();
    el.addEventListener("scroll", measure, { passive: true });
    const watch = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    watch?.observe(el);
    return () => {
      el.removeEventListener("scroll", measure);
      watch?.disconnect();
    };
  }, [options.length]);

  // A choice made elsewhere (a link, Pip) must not sit out of sight.
  useEffect(() => {
    const el = strip.current;
    const chosen = buttons.current[index];
    if (!el || !chosen || el.scrollWidth <= el.clientWidth) return;
    const start = chosen.offsetLeft - el.offsetLeft;
    if (start < el.scrollLeft || start + chosen.offsetWidth > el.scrollLeft + el.clientWidth) el.scrollLeft = start - 48;
  }, [index, buttons]);

  const fade = `linear-gradient(to right, ${hidden.before ? "transparent, #000 2.5rem" : "#000, #000"}, ${hidden.after ? "#000 calc(100% - 3.5rem), transparent" : "#000"})`;
  return (
    <div
      ref={strip}
      role="radiogroup"
      aria-label={label}
      data-slot="long-row"
      className={`flex gap-2 max-sm:overflow-x-auto max-sm:[scrollbar-width:none] max-sm:[&::-webkit-scrollbar]:hidden sm:flex-wrap ${inPanel ? "max-sm:-mx-(--panel-x) max-sm:px-(--panel-x)" : ""} ${className}`}
      style={hidden.before || hidden.after ? { maskImage: fade, WebkitMaskImage: fade } : undefined}
    >
      {options.map((option, i) => {
        const checked = i === index;
        return (
          <button
            key={option.value}
            ref={(node) => {
              buttons.current[i] = node;
            }}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-disabled={option.disabled || undefined}
            tabIndex={i === tabStop ? 0 : -1}
            onClick={() => {
              if (option.disabled || checked) return;
              onValueChange(option.value);
            }}
            onKeyDown={(e) => onKeyDown(e, i)}
            className={`press inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border px-3 py-1.5 text-[13px] leading-[18px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand touch:min-h-11 ${
              option.disabled ? LABEL_FACE.disabled : checked ? LABEL_FACE.chosen : LABEL_FACE.other
            }`}
          >
            {option.dot ? <span aria-hidden className={`size-1.5 shrink-0 rounded-full ${option.dot}`} /> : null}
            {option.label}
            {option.count !== undefined && (
              <span className={`tabular-nums text-[12px] ${checked ? "text-brand-strong" : "text-ink-faint"}`}>{option.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

function Track({
  options,
  label,
  value,
  onValueChange,
  className = "",
  fill = false,
}: SegmentedControlProps) {
  const { count, index, buttons, fromKeyboard, onKeyDown, tabStop } = useRoving({ options, value, onValueChange });
  // Two options sharing a phone's width wrap their labels inside equal halves. Scrolling
  // them left the second label cut mid-word at 320px ("Your existing numbe") behind an edge
  // cue the track's own fill paints over; more options keep scrolling, since splitting
  // three words three ways leaves cells too narrow for one word each.
  const wrap = fill && count <= 2;
  const reduced = useReducedMotion();
  const pos = useMotionValue(Math.max(0, index));
  const thumbX = useTransform(pos, (v) => `${v * 100}%`);

  useEffect(() => {
    if (index < 0) return;
    if (reduced || fromKeyboard.current) {
      fromKeyboard.current = false;
      pos.jump(index);
      return;
    }
    const controls = animate(pos, index, CELL);
    return () => controls.stop();
  }, [index, reduced, pos, fromKeyboard]);

  return (
    <ScrollRegion label={label} className={`max-w-full [scrollbar-width:none] [&::-webkit-scrollbar]:hidden ${className}`}>
      <div
        role="radiogroup"
        aria-label={label}
        className={`relative inline-grid ${wrap ? "w-full sm:w-max" : fill ? "w-full min-w-max sm:w-max" : "w-max"} select-none rounded-[10px] bg-ink/[0.05] p-[3px] shadow-[inset_0_0_0_1px_var(--line)]`}
        style={{ gridTemplateColumns: `repeat(${count}, ${wrap ? "minmax(0, 1fr)" : "1fr"})`, touchAction: "manipulation" }}
      >
        <motion.div
          aria-hidden
          className="pointer-events-none absolute bottom-[3px] left-[3px] top-[3px] rounded-[7px] bg-surface shadow-card ring-1 ring-ink/[0.06]"
          style={{
            width: `calc((100% - 6px) / ${count})`,
            x: thumbX,
            opacity: index < 0 ? 0 : 1,
          }}
        />
        {options.map((option, i) => {
          const checked = i === index;
          return (
            <button
              key={option.value}
              ref={(node) => {
                buttons.current[i] = node;
              }}
              type="button"
              role="radio"
              aria-checked={checked}
              aria-disabled={option.disabled || undefined}
              tabIndex={i === tabStop ? 0 : -1}
              onClick={() => {
                if (option.disabled || option.value === value) return;
                onValueChange(option.value);
              }}
              onKeyDown={(e) => onKeyDown(e, i)}
              className={`relative z-raised flex items-center justify-center gap-1.5 ${wrap ? "text-center max-sm:whitespace-normal sm:whitespace-nowrap" : "whitespace-nowrap"} rounded-[7px] px-3 py-1.5 text-[13px] leading-[18px] transition-colors duration-(--duration-fast) ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand touch:min-h-11 ${
                option.disabled
                  ? "cursor-not-allowed text-ink-faint/60"
                  : checked
                    ? "font-medium text-ink"
                    : "font-medium text-ink-muted hover:text-ink"
              }`}
            >
              {option.dot ? <span aria-hidden className={`size-1.5 shrink-0 rounded-full ${option.dot}`} /> : null}
              {option.label}
              {option.count !== undefined && (
                <span
                  className={`tabular-nums text-[12px] ${checked ? "text-ink-muted" : "text-ink-faint"}`}
                >
                  {option.count}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </ScrollRegion>
  );
}
