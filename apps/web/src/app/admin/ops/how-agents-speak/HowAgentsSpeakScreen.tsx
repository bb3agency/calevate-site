"use client";

import { useEffect, useRef, useState } from "react";
import { useIsFetching } from "@tanstack/react-query";
import Link from "next/link";

import { useAdminAccess } from "@/app/admin/access";
import { FoldPanel } from "@/components/console/foldPanel";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { StatusPill } from "@/components/console/statusPill";
import {
  FIELD_INLINE,
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  Skeleton,
} from "@/components/ui";
import { callWordsKeys } from "@/lib/api/callWords";
import {
  reviewStamp,
  useSpokenStyle,
  useSpokenStyles,
  type EntryKind,
  type LanguageSummary,
} from "@/lib/api/spokenStyle";
import { useVoiceLines } from "@/lib/api/voiceLines";

import { LinesSection } from "./LinesSection";
import { ListeningSection } from "./ListeningSection";
import { StyleEntries } from "./StyleEntries";

const SOUND_KINDS: readonly EntryKind[] = [
  "register",
  "opening",
  "filler",
  "number_rule",
  "punctuation",
  "example",
];

export const reviewHref = (language: string, publish = false) =>
  `/admin/ops/how-agents-speak/review/${encodeURIComponent(language)}${publish ? "?publish=1" : ""}`;

const changes = (count: number) => `${count} ${count === 1 ? "change" : "changes"}`;

/**
 * A link to one fold scrolls before the folds are filled, when the page is still too short to
 * move. Each list that lands puts the fold at the top again, until the reader moves the page.
 */
function useLandOnFold(landed: number) {
  const moved = useRef(false);
  useEffect(() => {
    const stop = () => {
      moved.current = true;
    };
    const on = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
    for (const name of on) window.addEventListener(name, stop, { passive: true });
    return () => {
      for (const name of on) window.removeEventListener(name, stop);
    };
  }, []);
  useEffect(() => {
    const fold = window.location.hash.slice(1);
    if (landed > 0 && fold && !moved.current) document.getElementById(fold)?.scrollIntoView?.({ block: "start" });
  }, [landed]);
}

/** One language's standing and its one next step. */
function LanguageRow({ row, first }: { row: LanguageSummary; first: boolean }) {
  const done = row.review_total - row.review_left;
  const stamp = reviewStamp(row);
  return (
    <li className="flex flex-wrap items-center gap-x-6 gap-y-3 py-4 first:pt-0 last:pb-0">
      <div className="min-w-0 flex-1 basis-56">
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-heading text-ink">
          {row.name}
          {row.review_left === 0 ? <StatusPill tone="ok">All checked</StatusPill> : null}
        </p>
        <p className="text-body text-ink-muted">
          {row.review_left > 0 ? `${done} of ${row.review_total} checked. ` : null}
          {row.unpublished_changes > 0 ? (
            <b className="font-semibold text-ink">{changes(row.unpublished_changes)} not published. </b>
          ) : null}
          {stamp}
        </p>
      </div>
      <div className="flex w-full flex-wrap gap-2 sm:w-auto [&>*]:max-sm:flex-auto">
        {row.unpublished_changes > 0 ? (
          <Link
            href={reviewHref(row.language, true)}
            className={row.review_left === 0 && first ? PRIMARY_BUTTON : SECONDARY_BUTTON}
            aria-label={`Publish ${row.name}`}
          >
            Publish
          </Link>
        ) : null}
        {row.review_left > 0 ? (
          <Link
            href={reviewHref(row.language)}
            className={first ? PRIMARY_BUTTON : SECONDARY_BUTTON}
            aria-label={done === 0 ? undefined : `Carry on, ${row.review_left} left in ${row.name}`}
          >
            {done === 0 ? `Review ${row.name}` : `Carry on, ${row.review_left} left`}
          </Link>
        ) : null}
      </div>
    </li>
  );
}

/**
 * Ops > How agents speak (D-1137): the words agents use, the fixed lines callers hear, how each
 * language sounds and what the call checks listen for. The way to go through a language is its
 * review (`review/ReviewScreen`); the folds here are for finding one thing and correcting it.
 */
export function HowAgentsSpeakScreen() {
  const access = useAdminAccess("ops:manage", "change how agents speak");
  const list = useSpokenStyles(!access.refused);
  // Opens on the server's first language (the one a new agent starts in) until one is picked.
  const [picked, setPicked] = useState<string | null>(null);
  const language = picked ?? list.data?.languages[0]?.language ?? null;
  const view = useSpokenStyle(language, !access.refused);
  const lines = useVoiceLines(!access.refused);
  const unwritten = lines.isSuccess
    ? lines.data.lines.flatMap((group) => group.languages).filter((row) => row.language === language && row.waiting).length
    : null;
  // The word lists are half a megabyte nobody needs until this is opened.
  const [listening, setListening] = useState(false);
  const readingWords = useIsFetching({ queryKey: callWordsKeys.all }) > 0;
  useLandOnFold([view.data, lines.data, listening && !readingWords].filter(Boolean).length);
  const inUse = list.data?.languages.filter((row) => row.in_use) ?? [];
  const next = inUse.find((row) => row.review_left > 0 || row.unpublished_changes > 0);

  const entries = (kinds: readonly EntryKind[]) =>
    view.data ? (
      <StyleEntries key={view.data.language} view={view.data} kinds={kinds} />
    ) : view.error != null ? (
      <ProblemNotice error={view.error} onRetry={() => void view.refetch()} />
    ) : (
      <Skeleton rows={4} label="Loading the words" />
    );
  const unchecked = (kinds: readonly EntryKind[]) => {
    const left = view.data?.entries.filter((e) => kinds.includes(e.kind) && e.status === "needs_review").length ?? 0;
    return left > 0 ? `${left} not checked` : null;
  };

  return (
    <PageStack>
      <PageTop summary="The words and lines agents say, in each language. Check them once, then publish." />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : list.error != null && !list.data ? (
        <Panel>
          <ProblemNotice error={list.error} onRetry={() => void list.refetch()} />
        </Panel>
      ) : !list.data ? (
        <Panel>
          <Skeleton rows={3} label="Loading the languages" />
        </Panel>
      ) : (
        <>
          <Panel>
            <ul className="divide-y divide-line">
              {inUse.map((row) => (
                <LanguageRow key={row.language} row={row} first={row.language === next?.language} />
              ))}
            </ul>
          </Panel>

          <div className="flex min-w-0 flex-col gap-3">
            <label className="flex flex-wrap items-center gap-x-3 gap-y-1 text-body text-ink-muted" htmlFor="speak-language">
              Show the words in
              <select
                id="speak-language"
                value={language ?? ""}
                onChange={(e) => setPicked(e.target.value)}
                className={FIELD_INLINE}
              >
                {list.data.languages.map((row) => (
                  <option key={row.language} value={row.language}>
                    {row.in_use ? row.name : `${row.name} (clients cannot choose it yet)`}
                  </option>
                ))}
              </select>
              {view.data && !view.data.in_use && view.data.review_left > 0 ? (
                <Link
                  href={reviewHref(view.data.language)}
                  className="font-medium text-brand-strong underline-offset-2 hover:underline dark:text-brand-bright"
                >
                  Review {view.data.name}
                </Link>
              ) : null}
            </label>
            <FoldPanel
              id="words"
              title="Words agents use"
              hint="The everyday word for a formal one."
              aside={unchecked(["swap"])}
              defaultOpen={false}
            >
              {entries(["swap"])}
            </FoldPanel>
            <FoldPanel
              id="lines"
              title="Lines callers hear"
              hint="The same sentence on every call."
              aside={unwritten ? `${unwritten} ${unwritten === 1 ? "needs" : "need"} your words` : null}
              defaultOpen={false}
            >
              {language ? <LinesSection key={language} language={language} enabled /> : null}
            </FoldPanel>
            <FoldPanel
              id="sound"
              title="How it sounds"
              hint="Openings, short words, numbers and sample calls."
              aside={unchecked(SOUND_KINDS)}
              defaultOpen={false}
            >
              {entries(SOUND_KINDS)}
            </FoldPanel>
            <FoldPanel
              id="listening"
              title="Advanced: what the system listens for"
              hint="Word lists behind the call checks, in every language."
              defaultOpen={false}
              onOpenChange={(open) => {
                if (open) setListening(true);
              }}
            >
              {listening ? <ListeningSection enabled /> : null}
            </FoldPanel>
          </div>
        </>
      )}
    </PageStack>
  );
}
