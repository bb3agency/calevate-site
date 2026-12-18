"use client";

import Link from "next/link";
import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { ArrowLeft } from "lucide-react";

/** The places in the shell's page top that a screen fills. */
type Slots = { back: HTMLElement | null; name: HTMLElement | null; mark: HTMLElement | null; status: HTMLElement | null; summary: HTMLElement | null; actions: HTMLElement | null };
type Frame = { on: boolean; slots: Slots; setTitle: (title: string | null, control?: boolean) => void };

const FrameContext = createContext<Frame | null>(null);

// `useLayoutEffect` warns while the server renders; nothing has to run there.
const useBrowserLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

const GRID = "mb-5 flex flex-wrap items-start justify-between gap-x-6 gap-y-3";
/** A long name wraps beside its mark, never under it. */
const NAMED = "flex min-w-0 items-center gap-3";
const TITLE = "min-w-0 text-title text-ink [overflow-wrap:anywhere] sm:text-page";
const SUMMARY = "mt-1 max-w-[80ch] text-body text-ink-muted [text-wrap:pretty] [&_b]:font-semibold [&_b]:text-ink [&_strong]:font-semibold [&_strong]:text-ink";
// On a phone the actions go under the sentence at full width, where the thumb is. `flex-auto`, so a
// button that does not fit beside its neighbour takes the next line rather than breaking its words.
const ACTIONS = "flex w-full flex-wrap items-center gap-2 sm:w-auto sm:pt-0.5 [&>*]:max-sm:flex-auto";
const BACK =
  "press mb-1.5 inline-flex max-w-full items-center gap-1.5 rounded-sm text-left text-meta text-ink-muted hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:-mt-3 touch:mb-0 touch:min-h-11";

/**
 * THE TOP OF A CONVERTED PAGE, drawn by the shell: the one `h1`, with empty places for the
 * screen's sentence and its main action.
 *
 * The shell owns it rather than the screen because a screen has many ways to end early (still
 * loading, refused, not found) and each would otherwise lose the page's name.
 *
 * Always mounted, with `on` false on a route that keeps the old look: then it draws nothing and
 * `PageTop` inside it draws nothing, so a piece a campaign shares with a converted screen never
 * puts a title on the campaign. Keeping one tree also means crossing into Campaigns does not
 * remount the page.
 */
export function PageTopFrame({
  title,
  on,
  level = 1,
  children,
}: {
  title: string;
  on: boolean;
  /** 2 under a record whose own name is the document's `h1` (one client in the admin console). */
  level?: 1 | 2;
  children: ReactNode;
}) {
  const Heading = level === 2 ? "h2" : "h1";
  const [own, setOwn] = useState<{ title: string | null; control: boolean }>({ title: null, control: false });
  const [name, setName] = useState<HTMLElement | null>(null);
  const [back, setBack] = useState<HTMLElement | null>(null);
  const [mark, setMark] = useState<HTMLElement | null>(null);
  const [status, setStatus] = useState<HTMLElement | null>(null);
  const [summary, setSummary] = useState<HTMLElement | null>(null);
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const frame = useMemo<Frame>(
    () => ({
      on,
      slots: { back, name, mark, status, summary, actions },
      setTitle: (next, control = false) => setOwn({ title: next, control }),
    }),
    [on, back, name, mark, status, summary, actions],
  );
  return (
    <FrameContext.Provider value={frame}>
      {on ? (
        <header data-slot="page-top" className={GRID}>
          <div className="min-w-0 flex-1 basis-72">
            <div ref={setBack} className="empty:hidden" />
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <div className={NAMED}>
                <div ref={setMark} className="flex empty:hidden" />
                <Heading className={TITLE}>
                  <span ref={setName} className="contents" />
                  {own.control ? null : (own.title ?? title)}
                </Heading>
              </div>
              <div ref={setStatus} className="flex flex-wrap items-center gap-2 empty:hidden" />
            </div>
            <div ref={setSummary} className="empty:hidden" />
          </div>
          <div ref={setActions} className={`${ACTIONS} empty:hidden`} />
        </header>
      ) : null}
      {/* In a fragment of its own: beside the header the page arrives as a lazy server chunk in a
          list, and React checked the keys of what it resolved to ("Each child in a list"). */}
      <>{children}</>
    </FrameContext.Provider>
  );
}

/** True where a shell already prints the page's `h1`, so a screen drawn in the page's place says its own as an `h2`. */
export function useUnderPageTop(): boolean {
  return useContext(FrameContext)?.on === true;
}

export type PageTopProps = {
  /** A record's own name ("Asha", "+91 98765 43210"). Omit it and the menu's word for the screen stands. */
  title?: string;
  /** The record's name where it can be edited in place (`InlineEdit`), drawn instead of `title`. */
  titleControl?: ReactNode;
  /** An agent's own mark before its name (`AgentMark size="lg"`). Nothing else. */
  mark?: ReactNode;
  /** ONE sentence saying what matters now, with the figures in `<b>`. Only what the screen has read. */
  summary?: ReactNode;
  /** The sentence is on its way: hold its line, so the page does not jump when it lands. */
  summaryPending?: boolean;
  /** A state or two beside the title: `StatusPill`. */
  status?: ReactNode;
  /** The screen's one main action, and at most a quiet second. */
  actions?: ReactNode;
  back?: { href: string; label: string } | { onClick: () => void; label: string };
};

/**
 * What a screen says in its page top. Render it once, anywhere in the screen (first is best).
 *
 * Inside a shell it fills the shell's places and draws nothing where it stands. Outside one (an
 * account page, a public page) it draws the whole top itself, and then `title` is required.
 */
export function PageTop(props: PageTopProps) {
  const frame = useContext(FrameContext);
  const setTitle = frame?.setTitle;
  const title = props.title ?? null;
  const control = props.titleControl != null;
  useBrowserLayoutEffect(() => {
    if (!setTitle) return;
    setTitle(title, control);
    return () => setTitle(null);
  }, [setTitle, title, control]);

  const back = props.back ? <Back {...props.back} /> : null;
  const summary = props.summary ? (
    <p className={SUMMARY}>{props.summary}</p>
  ) : props.summaryPending ? (
    <p className={SUMMARY}>
      <span className="sr-only">Loading</span>
      <span
        aria-hidden
        className="inline-block h-3.5 w-72 max-w-full animate-pulse rounded bg-ink/[0.06] align-middle motion-reduce:animate-none"
      />
    </p>
  ) : null;

  if (frame) {
    if (!frame.on) return null;
    const { slots } = frame;
    return (
      <>
        {back && slots.back ? createPortal(back, slots.back) : null}
        {props.titleControl && slots.name ? createPortal(props.titleControl, slots.name) : null}
        {props.mark && slots.mark ? createPortal(props.mark, slots.mark) : null}
        {props.status && slots.status ? createPortal(props.status, slots.status) : null}
        {summary && slots.summary ? createPortal(summary, slots.summary) : null}
        {props.actions && slots.actions ? createPortal(props.actions, slots.actions) : null}
      </>
    );
  }
  // A div, not a header: outside a shell nothing says it is inside `main`, and a second banner is
  // a landmark error.
  return (
    <div data-slot="page-top" className={GRID}>
      <div className="min-w-0 flex-1 basis-72">
        {back ? <div>{back}</div> : null}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          {props.title ? (
            <div className={NAMED}>
              {props.mark}
              <h1 className={TITLE}>{props.titleControl ?? props.title}</h1>
            </div>
          ) : null}
          {props.status ? <div className="flex flex-wrap items-center gap-2">{props.status}</div> : null}
        </div>
        {summary}
      </div>
      {props.actions ? <div className={ACTIONS}>{props.actions}</div> : null}
    </div>
  );
}

function Back(back: NonNullable<PageTopProps["back"]>) {
  const inside = (
    <>
      <ArrowLeft aria-hidden className="size-3.5 shrink-0" />
      <span className="min-w-0 [overflow-wrap:anywhere]">{back.label}</span>
    </>
  );
  return "href" in back ? (
    <Link href={back.href} className={BACK}>
      {inside}
    </Link>
  ) : (
    <button type="button" onClick={back.onClick} className={BACK}>
      {inside}
    </button>
  );
}
