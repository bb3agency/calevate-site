"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useRef } from "react";
import { Menu } from "lucide-react";

import { useActionFeedback } from "@/components/arc/feedback";
import { NotificationCenter, type NotificationItem } from "@/components/arc/notification-center";
import { ClientCopilotDock } from "@/components/copilot/CopilotDock";
import { LIVE_STATUS, LIVE_PAGE, LiveCallsPill } from "@/components/console/liveCalls";
import { ViewSwitch } from "@/components/MobilePreview";
import { BAR_STATUS } from "@/components/console/statusPill";
import {
  NOTICE_DOT,
  PRIMARY_BUTTON_SM,
  SECONDARY_BUTTON_SM,
  SHELL_RAIL_CLASS,
  formatCount,
  formatCountOf,
  formatINR,
} from "@/components/ui";
import { useAttention } from "@/lib/api/attention";
import { useCalls, useWriteAccess } from "@/lib/api/hooks";
import {
  BELL_ROWS,
  useMarkNotificationsSeen,
  useNotifications,
  type Notification,
} from "@/lib/api/notifications";
import { useClientRealm } from "@/lib/api/session";
import { creditLeftPhrase, minutesLeftPhrase, useWallet, walletState, type Wallet } from "@/lib/api/wallet";
import { useLeadNouns } from "@/lib/businessCapabilities";
import { clientPageTitle } from "@/lib/clientPageTitle";
import { usePersonDesktopAlerts } from "@/lib/desktopAlerts";
import { useLook } from "@/lib/look";

import { consoleHref } from "./ClientAnnouncements";
import { ClientFind } from "./ClientFind";
import { HelpMenu } from "./HelpMenu";
import { HOME } from "./_ui/copy";
import { TrialChip, trialView } from "./TrialBanner";

/**
 * Failures read red, things slowing down read amber, good news green and news blue, so a
 * glance down the bell's list sorts "done" from "needs you" before any title is read.
 */
const TONE: Record<Notification["tone"], NotificationItem["tone"]> = {
  info: "info",
  success: "success",
  warning: "warn",
  critical: "danger",
};

export function ClientTopHeader({ slug, onMenuToggle }: { slug: string; onMenuToggle: () => void }) {
  const pathname = usePathname();
  const { session, href } = useClientRealm();
  const attention = useAttention(session);
  const title = clientPageTitle(slug, pathname, useLeadNouns());
  // Under the WHYB look the page says its own name (`ClientPageTop`). Beside the live calls, the
  // trial and the bell the bar had about 90px left for it at 1440px.
  const look = useLook();

  // New attention items also become desktop notifications, once turned on in Alerts, for
  // the rows this person left on (D-1048).
  usePersonDesktopAlerts(session, attention.data, href);

  return (
    // The header spans the window (its border and background are the shell's, not the
    // page's) while its CONTENTS ride the same rail as the content below — see
    // `SHELL_RAIL_CLASS`. Padding is unchanged and was never the defect.
    <header className={`sticky top-0 z-header flex ${look ? "h-14" : "h-[72px]"} shrink-0 items-center border-b border-line bg-surface px-3 sm:px-4 lg:px-8`}>
      <div className={`${SHELL_RAIL_CLASS} flex items-center justify-between gap-2 sm:gap-3`}>
        <div className={`flex items-center gap-1.5 sm:gap-3 ${look ? "min-w-0" : "min-w-0 sm:shrink-0"}`}>
          <button
            type="button"
            onClick={onMenuToggle}
            aria-label="Open navigation"
            className={`press flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-ink-muted hover:bg-ink/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:h-11 touch:w-11 lg:hidden dark:hover:bg-white/5 ${look ? "" : "max-sm:hidden"}`}
          >
            <Menu className="h-5 w-5" />
          </button>
          {/* A step down on a phone, and allowed a second line there. The bar's buttons had left
              the title no width at all, so on a phone the menu button gives way (the bar at the
              bottom has the same menu under "More"). */}
          {look ? (
            <ClientFind slug={slug} compact />
          ) : (
            <h1 className="line-clamp-2 text-heading text-ink [overflow-wrap:anywhere] sm:line-clamp-1 sm:text-title">{title}</h1>
          )}
        </div>

        <div className={`flex items-center gap-0.5 sm:gap-2 ${look ? "shrink-0 lg:gap-3" : "shrink-0 sm:min-w-0 sm:shrink lg:gap-1 xl:gap-3 *:shrink-0"}`}>
          {/* Find a person, call or screen (W7.4): Ctrl/Cmd+K, an icon on a phone. */}
          {look ? null : <ClientFind slug={slug} compact />}
          {/* Calls in progress now, from the existing 20-second call poll. Renders
              nothing unless at least one call is live. */}
          <LiveCallsPill slug={slug} compact />
          {/* While a trial runs (or a test-calls trial has run out unpaid) the trial chip
              stands in for the credit chip: the trial is what the balance means then. */}
          <TrialChip slug={slug} />
          <CreditChip slug={slug} />
          {/* Wide or Mobile, from 1024px up only (global rule 13). */}
          <ViewSwitch compact />
          {/* Help (W12.3): from `sm` up; on a phone the same help is a row in the menu. */}
          <span className="hidden sm:flex">
            <HelpMenu slug={slug} />
          </span>
          <NotificationBell slug={slug} />
          {/* The screen assistant, in the bar rather than floating over the page: a floating
              button sat on top of whatever filled the bottom-right corner. Inside
              \`ClientRealmProvider\` (it reads the realm session, view-as included); its panel opens
              under this bar. */}
          <ClientCopilotDock placement="header" />
        </div>
      </div>
    </header>
  );
}

/**
 * The bell: the account's one feed of what needs attention and what we announced, newest
 * first (`/v1/notifications`), with this person's unread count as the badge.
 *
 * Closing it records what was shown as seen. A failed mark costs nothing but the badge staying up, so it is not
 * raised as an error; a failed READ is said on the bell (warn dot, words in its name),
 * never drawn as an all-clear.
 */
function NotificationBell({ slug }: { slug: string }) {
  const { session, href } = useClientRealm();
  const feed = useNotifications(session, BELL_ROWS);
  const markSeen = useMarkNotificationsSeen(session);
  const markFeedback = useActionFeedback(markSeen, { errorDisplay: "inline" });
  // Recording "seen" is a write (`leads:write`); a session without it, such as an operator
  // viewing the account, only reads the bell.
  const mayMark = useWriteAccess(session, "leads:write", "mark notifications read").allowed;
  const data = feed.data;
  const unread = data?.unread;
  const attentionShown = data?.items.filter((item) => item.source === "attention").length ?? 0;
  const newest = data?.items[0]?.occurred_at;
  // Marked on CLOSE, through the newest item that was on screen when it opened: the rows
  // keep their "new" look while they are being read, and anything that arrived meanwhile
  // stays unread.
  const shownThrough = useRef<string | undefined>(undefined);

  return (
    <NotificationCenter
      heading="Notifications"
      label={
        feed.error != null
          ? "Notifications: we couldn't check for new items. Open to try again."
          : unread !== undefined && unread > 0
            ? `Notifications: ${formatCount(unread)} unread`
            : "Notifications"
      }
      title={feed.error != null ? "We couldn't check for new items. Open to try again." : undefined}
      state={feed.error != null && !data ? "error" : data ? "ready" : "loading"}
      partial={feed.error != null && data !== undefined}
      count={unread}
      onRetry={() => void feed.refetch()}
      onOpenChange={(open) => {
        if (open) {
          shownThrough.current = unread !== undefined && unread > 0 ? newest : undefined;
          return;
        }
        if (shownThrough.current && mayMark) markFeedback.run(shownThrough.current);
        shownThrough.current = undefined;
      }}
      emptyText="Nothing new. We will put anything that needs you here."
      items={(data?.items ?? []).map((item) => ({
        id: `${item.source}-${item.id}`,
        title: item.title,
        detail: item.detail ?? undefined,
        at: item.occurred_at,
        href: item.href ? consoleHref(item.href, slug, href) : null,
        tone: TONE[item.tone],
        unread: item.unread,
      }))}
      shortfall={
        data && data.attention_total > attentionShown
          ? `${formatCountOf(data.attention_total, "thing")} need${data.attention_total === 1 ? "s" : ""} attention in all.`
          : undefined
      }
      seeAll={{ href: href(`/c/${slug}/attention`), label: "Open everything that needs you" }}
    />
  );
}

/**
 * The credit chip's phone twin: the bar has no room for the chip under `sm`, so on a phone
 * the same warning is a strip under the bar, one line and one button, on every screen but
 * the dashboard, whose "Next steps" already says it with the same button.
 */
export function CreditStrip({ slug }: { slug: string }) {
  const pathname = usePathname();
  const { session, href } = useClientRealm();
  const wallet = useWallet(session);
  if (pathname === `/c/${slug}`) return null;
  if (!wallet.data) return null;
  if (trialView(wallet.data) !== null) return null;
  const state = walletState(wallet.data);
  if (state !== "low" && state !== "stopped") return null;
  const stopped = state === "stopped";
  return (
    <div
      role="status"
      className="flex items-center justify-between gap-3 border-b border-line bg-surface px-4 py-2 text-body text-ink sm:hidden"
    >
      <span className="flex min-w-0 items-center gap-2">
        <span aria-hidden className={`h-2 w-2 shrink-0 rounded-full ${NOTICE_DOT[stopped ? "stop" : "warn"]}`} />
        <span className="min-w-0">{stopped ? HOME.creditStopped : HOME.creditLow}</span>
      </span>
      <Link
        href={href(`/c/${slug}/billing?tab=credits`)}
        className={`${stopped ? PRIMARY_BUTTON_SM : SECONDARY_BUTTON_SM} shrink-0`}
      >
        {HOME.creditAction}
      </Link>
    </div>
  );
}

/**
 * Credit in the bar, ONLY when it is about to stop calls or already has. A healthy balance
 * is on the dashboard and the billing screen; showing it on every screen would be one more
 * thing in the bar that is usually not news (feedback-patterns: signal when it is
 * actionable). Words carry the state, the warn colour only repeats them.
 */
function CreditChip({ slug }: { slug: string }) {
  const { session, href } = useClientRealm();
  const wallet = useWallet(session);
  // While calls run, a reader with billing access sees the minutes left too (W9.3): the
  // moment credit is being spent is when it is news. Same query as the live pill.
  const live = useCalls(session, { status: LIVE_STATUS, limit: LIVE_PAGE });
  const billing = useWriteAccess(session, "billing:read", "see what calls cost").allowed;
  // On a phone the whole phrase stood on top of Find, so a converted screen has the figure there and
  // the words in the menu (`BalanceRow`). The campaigns bar holds the page's title instead.
  const look = useLook() !== undefined;
  const width = look ? "max-sm:gap-1 max-sm:px-1.5" : "max-sm:hidden";
  if (!wallet.data) return null;
  if (trialView(wallet.data) !== null) return null;
  const state = walletState(wallet.data);
  if (state !== "low" && state !== "stopped") {
    // A failed live read is said by the live pill beside this ("couldn't check").
    if (live.isPending || live.isError) return null;
    const minutes = minutesLeftPhrase(wallet.data);
    if (!billing || !minutes || live.data.length === 0) return null;
    return (
      <Link
        href={href(`/c/${slug}/billing?tab=credits`)}
        aria-label={minutes}
        className={`${BAR_STATUS} ${width} text-ink`}
      >
        <ShortWhenTight titled={!look} words={minutes} short={shortBalance(wallet.data)} />
      </Link>
    );
  }
  const text = state === "stopped" ? "Calls stopped" : creditLeftPhrase(wallet.data);
  const short = state === "stopped" ? "Stopped" : shortBalance(wallet.data);
  return (
    <Link
      href={href(`/c/${slug}/billing?tab=credits`)}
      aria-label={`${text}. Add credit`}
      className={`${BAR_STATUS} ${width} text-ink`}
    >
      <span aria-hidden className={`h-2 w-2 shrink-0 rounded-full ${NOTICE_DOT[state === "stopped" ? "stop" : "warn"]}`} />
      <ShortWhenTight titled={!look} words={text} short={short} />
      <span className={`text-brand-strong ${look ? "max-sm:hidden" : ""}`}>Add credit</span>
    </Link>
  );
}

/** "171+ min": the least that is left, because the voice chosen decides the rest. Rupees when no minutes may be quoted. */
function shortBalance(wallet: Wallet): string {
  const counts = wallet.minutes_left?.map((tier) => tier.minutes) ?? [];
  if (counts.length === 0) return formatINR(wallet.balance_inr);
  const least = Math.min(...counts);
  return `${formatCount(least)}${Math.max(...counts) > least ? "+" : ""} min`;
}

/**
 * The figure alone where the whole phrase has no room: on a phone, and up to 1536px in a bar
 * that also holds the page's title (`titled`), where the phrase pushed the bell and Pip off
 * the screen's edge.
 */
function ShortWhenTight({ words, short, titled }: { words: string; short: string; titled: boolean }) {
  return (
    <>
      <span className={titled ? "max-2xl:hidden" : "max-sm:hidden"}>{words}</span>
      <span className={titled ? "2xl:hidden" : "sm:hidden"}>{short}</span>
    </>
  );
}
