import { STATE_DOT, StatusPill } from "@/components/console/statusPill";
import { formatCount, type NoticeTone } from "@/components/ui";
import type { PauseReason } from "@/lib/api/campaigns";
import { lookup } from "@/lib/lookup";
import { wordsFor } from "@/lib/plainWords";

import { OUTAGE_WAIT, PAUSE_COPY } from "./blockerCopy";

/**
 * A campaign's status as a pill, and the slim progress bar its row carries.
 *
 * The status words are the server's own (`campaigns.status`), only capitalised. An unknown
 * value prints as it came rather than vanishing (`lookup`), because a status this build has
 * not heard of is still a fact about the campaign.
 */
const TONE: Record<string, NoticeTone> = {
  draft: "neutral",
  scheduled: "neutral",
  running: "ok",
  paused: "warn",
  completed: "neutral",
  cancelled: "neutral",
};

/** A draft still needs you and a scheduled campaign will start by itself: two dots, not one grey. */
const DOT: Record<string, string> = { draft: STATE_DOT.draft, scheduled: STATE_DOT.waiting };

/** The words a status is shown in. `cancelled` is what Stop does, so it reads Stopped. */
const WORDS: Record<string, string> = { cancelled: "Stopped" };

/**
 * The state of a campaign in one mark. A paused campaign names why when an automatic
 * safety paused it (`PAUSE_COPY`), and a running campaign that will ring nobody says
 * "Not calling" in the stop tone rather than "Running" (`notCalling`, from
 * `ProgressOut.not_calling`).
 */
export function CampaignStatusPill({
  status,
  pauseReason,
  notCalling = false,
  phoneServiceDown = false,
}: {
  status: string;
  pauseReason?: PauseReason | null;
  notCalling?: boolean;
  /** The phone service is not answering (`usePhoneServiceDown`): a running campaign waits,
   *  which is not the owner's pause and needs nothing from them. */
  phoneServiceDown?: boolean;
}) {
  if (status === "running" && phoneServiceDown) {
    return <StatusPill tone="warn">{OUTAGE_WAIT.title}</StatusPill>;
  }
  if (status === "running" && notCalling) return <StatusPill tone="stop">Not calling</StatusPill>;
  if (status === "paused" && pauseReason && pauseReason !== "person") {
    return <StatusPill tone="warn">{lookup(PAUSE_COPY, pauseReason)?.title ?? "Paused"}</StatusPill>;
  }
  return (
    <StatusPill tone={lookup(TONE, status) ?? "neutral"} dot={lookup(DOT, status)}>
      {campaignStatusWord(status)}
    </StatusPill>
  );
}

/** The kind of call a campaign or message template is filed under, in an owner's words. */
const CALL_KIND_WORDS: Record<string, string> = {
  promotional: "Promotional calls",
  service: "Service calls",
  transactional: "Transactional calls",
};

export function callKindWord(classification: string): string {
  return wordsFor(CALL_KIND_WORDS, classification);
}

/** A registered message template's review state. */
export const TEMPLATE_STATUS_WORDS: Record<string, string> = {
  draft: "Not sent yet",
  submitted: "Being checked",
  approved: "Approved",
  rejected: "Turned down",
};

/** A status in the words the pill shows, for a place that has room for the word alone. */
export function campaignStatusWord(status: string): string {
  const label = wordsFor(WORDS, status);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

/**
 * "12 of 120 reached" with a hairline bar. `scaleX` rather than `width`, so a poll that
 * moves it repaints without layout. A campaign with no contacts shows the words only.
 */
export function ReachBar({ reached, total }: { reached: number; total: number }) {
  const fraction = total > 0 ? Math.min(1, reached / total) : 0;
  return (
    <div className="space-y-1 sm:min-w-[8.5rem]">
      <p className="whitespace-nowrap text-xs tabular-nums text-ink-muted">
        {formatCount(reached)} of {formatCount(total)} reached
      </p>
      {total > 0 && (
        <div aria-hidden className="h-1 overflow-hidden rounded-full bg-ink/[0.07]">
          <div
            className="h-full origin-left rounded-full bg-brand transition-transform duration-(--duration-slow) ease-(--ease-out-strong) motion-reduce:transition-none"
            style={{ transform: `scaleX(${fraction})` }}
          />
        </div>
      )}
    </div>
  );
}
