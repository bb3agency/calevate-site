"use client";

import { Section } from "@/components/console/section";
import type { CallDetail } from "@/lib/api/client";
import { useLook } from "@/lib/look";
import {
  CATEGORY_DOT,
  CATEGORY_LABEL,
  momentClock,
  momentSeekMs,
  spokenClock,
} from "@/lib/callMoments";

/**
 * "Key moments": the places in the call worth hearing, so nobody has to play it all. The
 * same moments are markers on the recording's track and on their transcript lines; this
 * list is their readable, clickable form. Hidden when empty (the screen decides).
 *
 * Each row: the time, the moment in the server's owner sentence, and underneath its group.
 * Whether the model or a code match placed it is not shown: "Suggested" was our word, not
 * the owner's (2 Dec 2026), and a model moment shows its kind's sentence, never the model's
 * own phrasing (`crm/service._owner_moment_label`).
 *
 * A time with "~" is the voice platform's rough position for that line, not a point in the
 * audio. Pressing a row plays from a couple of seconds earlier so the moment is not missed,
 * and opens the recording first when it is not open yet (opening it is audited, so it only
 * happens on a press).
 *
 * The rows stay selectable: with `select-none` a copied list pasted as "1. 2. 3." with
 * nothing after the numbers, which read as empty moments (6 Nov 2026 call review).
 */
export function KeyMomentsCard({
  moments,
  playhead,
  onPlay,
  canPlay,
}: {
  moments: CallDetail["moments"];
  playhead: number | null;
  /** Play from this many milliseconds, opening the recording if needed. */
  onPlay: (ms: number) => void;
  /** False when the call has no recording: the rows are then a plain list. */
  canPlay: boolean;
}) {
  const look = useLook();
  if (moments.length === 0) return null;
  const approximate = moments.some((moment) => moment.precision === "approximate");
  return (
    <Section title="Key moments" panel={Boolean(look)}>
      <ol className={`-mx-2 space-y-0.5 ${look ? "-my-1" : "mt-1"}`}>
        {moments.map((moment, i) => {
          const start = momentSeekMs(moment);
          const next = moments[i + 1];
          const nextStart = next === undefined ? null : momentSeekMs(next);
          const active =
            playhead !== null &&
            start !== null &&
            playhead * 1000 >= start &&
            (nextStart === null || playhead * 1000 < nextStart);
          const clock = momentClock(moment);
          const body = (
            <>
              {clock && (
                <span className="w-12 shrink-0 pt-px text-meta tabular-nums text-ink-muted">
                  {clock}
                </span>
              )}
              <span className="min-w-0 flex-1">
                <span className="block text-body text-ink">{moment.label}</span>
                <span className="mt-0.5 flex items-center gap-1.5 text-meta text-ink-faint">
                  <span
                    aria-hidden="true"
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${CATEGORY_DOT[moment.category]}`}
                  />
                  {CATEGORY_LABEL[moment.category]}
                </span>
              </span>
            </>
          );
          const row = `flex w-full items-start gap-3 rounded-md px-2 py-2 text-left ${
            active ? "bg-brand-soft/60" : ""
          }`;
          return (
            <li key={`${moment.turn_idx}-${moment.kind}-${i}`}>
              {canPlay && start !== null && moment.at_ms !== null ? (
                <button
                  type="button"
                  onClick={() => onPlay(start)}
                  aria-label={`Play from ${spokenClock(moment.at_ms, moment.precision === "approximate")}: ${moment.label}`}
                  aria-current={active ? "true" : undefined}
                  className={`${row} touch-manipulation transition-colors duration-(--duration-fast) ease-out hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand active:bg-ink/[0.05] motion-reduce:transition-none`}
                >
                  {body}
                </button>
              ) : (
                <div className={row}>{body}</div>
              )}
            </li>
          );
        })}
      </ol>
      {approximate && (
        <p className={`${look ? "mt-3" : "mt-2"} text-meta text-ink-faint`}>
          ~ means about. Playback starts a little early.
        </p>
      )}
    </Section>
  );
}
