"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type ReactNode, type RefObject } from "react";

import { ButtonGroup } from "@/components/arc/button-group";
import { useActionFeedback } from "@/components/arc/feedback";
import { CallbackControls } from "@/components/calls/callbackDialogs";
import { useFollowUpActions } from "@/components/calls/followUpActions";
import { NoticeBox, ProblemNotice, SECONDARY_BUTTON_SM } from "@/components/ui";
import { LiveCallPanel } from "@/components/console/liveCallPanel";
import { PageHeader } from "@/components/console/pageHeader";
import { PageTop } from "@/components/console/pageTop";
import { Panel } from "@/components/console/panel";
import type { CallAudioPlayerHandle } from "@/components/callAudioPlayer";
import { canDialOut } from "@/lib/agentState";
import { useAgents } from "@/lib/api/agents";
import { makeCallHref } from "@/lib/api/oneCall";
import { useClientRealm } from "@/lib/api/session";
import {
  useCall,
  useCallbackEligibility,
  useWriteAccess,
} from "@/lib/api/hooks";
import { MakeCallTest } from "@/components/improvement/MakeCallTest";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";
import { MomentTag } from "@/components/calls/MomentTag";
import { momentsByTurn, shownMoments } from "@/lib/callMoments";
import { callTitle, verdictSaysNothingToDo } from "@/lib/callReview";
import { useBusinessCapabilities } from "@/lib/businessCapabilities";
import { useLook } from "@/lib/look";

import { fixDestination } from "../../campaigns/blockerCopy";
import { isLive } from "../callColumns";

import { AssistCard } from "./AssistCard";
import { initialView, useRetryEnglish, type CallView } from "./callEnglish";
import { CallDetailSkeleton } from "./CallDetailSkeleton";
import { sourcePath } from "../callSource";
import { CallHeader, CallTop } from "./CallHeader";
import { CallMistakesCard } from "./CallMistakesCard";
import { CallStepsCard, STEPS_TITLE } from "./CallStepsCard";
import { CallTalkShare, TALK_TITLE } from "./CallTalkShare";
import { CallEndingCard, ENDING_TITLE } from "./CallEndingCard";
import { CallQualityCard, QUALITY_TITLE } from "./CallQualityCard";
import { CallVerdict } from "./CallVerdict";
import { CapturedDetails } from "./CapturedDetails";
import { DisclosureNotice } from "./DisclosureNotice";
import { CallBackAction, CallBackButton } from "./CallBackAction";
import { CallNotesCard } from "./CallNotesCard";
import { CardBoundary } from "./CardBoundary";
import { INSIGHTS_TITLE, InsightsCard } from "./InsightsCard";
import { KeyMomentsCard } from "./KeyMomentsCard";
import { RecordingCard } from "./RecordingCard";
import { TranscriptCard } from "./TranscriptCard";
import { SO_FAR_TITLE, WordsSoFarCard } from "./WordsSoFarCard";
import {
  DownloadRecordingButton,
  useRawTranscript,
  useRawTranscriptAccess,
  useRecordingLink,
} from "./transcriptAccess";

/**
 * One call, end to end — and the single most sensitive screen in the product, because
 * it is the only one that renders a TRANSCRIPT.
 *
 * PRIMARY JOB: know how the call ended and act on it. So the verdict (outcome, reason,
 * summary, next step, the booked call back and the one action) is first; the recording
 * sits directly above the transcript it plays; captured details, key moments and the
 * assistant's second reading sit beside them on a wide screen and after them on a phone.
 *
 * What this screen must never do, in the order the damage runs:
 *
 * 1. Put a caller's number in a URL. The number itself is rendered IN FULL (D-436) —
 *    it is the client's own contact data and this screen exists to act on it — but an
 *    `href` is a different thing from text: URLs reach browser history, referrers and
 *    access logs, which is hard rule 6's territory and is unchanged. Numbers go in
 *    the DOM and in request BODIES, never in a path or a query string.
 * 2. Show raw transcript text to a session that has not earned it. `text_redacted` is
 *    the default view (hard rule 5); the unredacted one is a SEPARATE endpoint behind
 *    `calls:read_raw` that writes an `audit_log` row in the same transaction as the
 *    read (crm/routes.py). So the control here is gated on that permission, disabled
 *    WITH the reason rather than clicking into a 403, and says out loud that using it
 *    is recorded — a person deciding whether to look should know before they look, not
 *    find out from a compliance review afterwards.
 * 3. Render an empty transcript over a failed read. "This call had no conversation" and
 *    "we could not read this call" send an owner in opposite directions, and only one
 *    of them is true. Loading is a `Skeleton`, failure is a `ProblemNotice`, and the
 *    raw view failing falls BACK to the redacted turns rather than blanking them.
 *
 * Two seams the API had built and this screen ignored are wired here rather than left
 * dangling: `has_recording` (a presigned, short-lived link to OUR copy of the audio —
 * never the engine's URL) and `disclosure_played`, which is the on-screen evidence that
 * the call carried the disclosure line every agent is required to have.
 */


/**
 * The conversation's own panel from `page-lg`: held in view under `<main>`'s top padding
 * (`top-0` sits on the padding edge), and exactly as tall as the room left below it in
 * `<main>` below it (`--conversation-h`, `useConversationHeight`), so its last line is on
 * screen without moving the page; the call header above it keeps its place.
 * Measured rather than `100dvh`-based because banners above the shell header (trial,
 * announcements) and a wrapping header change that room. `overscroll-contain` stops a
 * scroll that reaches the panel's end from moving the facts beside it.
 */
const CONVERSATION_PANEL_CLASS =
  "min-w-0 rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand " +
  "page-lg:col-start-1 page-lg:row-span-2 page-lg:row-start-1 page-lg:sticky page-lg:top-0 " +
  "page-lg:max-h-[var(--conversation-h,calc(100dvh_-_16rem))] page-lg:overflow-y-auto page-lg:overscroll-contain page-lg:pr-3";

/** The conversation as a sheet of its own. No padding above: the player sticks to the sheet's top. */
const CONVERSATION_SHEET_CLASS = "rounded-card! border border-line bg-surface px-(--panel-x) pb-(--panel-y) page-lg:pr-(--panel-x)!";

/** Embedded under a list row there is no page to measure against: a fixed share of the
 *  window, scrolling inside, beside the facts. */
const EMBEDDED_CONVERSATION_CLASS =
  "min-w-0 rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand " +
  "page-lg:col-start-1 page-lg:row-span-2 page-lg:row-start-1 page-lg:max-h-[70dvh] page-lg:overflow-y-auto page-lg:overscroll-contain page-lg:pr-3";

/** The panel never shrinks below this, however tall the header above it wraps. */
const MIN_CONVERSATION_PX = 360;
/** The space kept under the panel: `<main>`'s bottom padding from `lg` (`lg:py-8`). */
const BELOW_CONVERSATION_PX = 32;

/**
 * Sets `--conversation-h` on the panel: `<main>`'s visible height less where the panel's top
 * sits in it right now, less the bottom padding. Measured on scroll as well as on resize:
 * measured once at the top of the page, the panel kept that short height after it stuck
 * under the header, ending mid-screen with its last lines cut off and empty space below.
 */
function useConversationHeight(ref: RefObject<HTMLElement | null>, ready: boolean) {
  useEffect(() => {
    if (!ready) return;
    const panel = ref.current;
    const main = panel?.closest("main");
    if (!panel || !main) return;
    let frame = 0;
    const publish = () => {
      frame = 0;
      const fromTop = panel.getBoundingClientRect().top - main.getBoundingClientRect().top;
      const room = Math.max(MIN_CONVERSATION_PX, main.clientHeight - fromTop - BELOW_CONVERSATION_PX);
      panel.style.setProperty("--conversation-h", `${Math.round(room)}px`);
    };
    const schedule = () => {
      if (frame === 0) frame = requestAnimationFrame(publish);
    };
    publish();
    main.addEventListener("scroll", schedule, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(schedule);
    observer?.observe(main);
    return () => {
      main.removeEventListener("scroll", schedule);
      observer?.disconnect();
      if (frame !== 0) cancelAnimationFrame(frame);
    };
  }, [ref, ready]);
}

/** A block without a heading of its own, on a sheet under the look and bare without it. */
function Sheet({ on, children }: { on: boolean; children: ReactNode }) {
  // A form that rules itself off from what stood above it has nothing above it here.
  return on ? <Panel className="empty:hidden [&>section]:border-t-0 [&>section]:pt-0">{children}</Panel> : <>{children}</>;
}

export function CallDetailScreen({
  slug,
  callId,
  startAt = null,
  embedded = false,
}: {
  slug: string;
  callId: string;
  /** Seconds from a `?t=` link: where the recording starts once it is opened. */
  startAt?: number | null;
  /** Opened under its row in another list (a campaign's Calls): no back link, no Pip
   *  declaration of its own (the host page keeps its), and a conversation panel of fixed
   *  height rather than one measured against the page. */
  embedded?: boolean;
}) {
  // `href` keeps the D-22 operator session across in-realm links (session.tsx).
  const { session, href, viewAsRequested } = useClientRealm();
  const call = useCall(session, callId);
  const eligibility = useCallbackEligibility(session, callId);
  /**
   * The eligibility QUERY is `leads:read` on purpose — the server made it a read so this
   * button could render disabled with a reason — while the POST behind the button is
   * `leads:dispatch`, which `staff` does not hold. ⚠ IT ALSO SAID the POST is "refused
   * while impersonating" (D-22): D-587 made `leads:dispatch` writable in a view-as
   * session, so an operator now gets a working button and an audit row naming them.
   */
  const write = useWriteAccess(session, "leads:dispatch", "place a call-back");
  // The save's own permission (`POST /v1/calls/{call_id}/test-case`), which Pip's
  // `call_test_prepare` also holds (D-822).
  const testWrite = useWriteAccess(session, "agents:write", "save a call as a test");
  const englishWrite = useWriteAccess(session, "org:manage", "prepare the English of a call");
  const retryEnglish = useRetryEnglish(session, callId);
  // Its failure is drawn in the transcript card, beside the control that asked.
  useActionFeedback(retryEnglish, { errorDisplay: "inline" });
  // The Conversation's language. It opens as spoken and is then left to the reader: English
  // arriving later does not switch it. The summary is English either way (CallVerdict).
  const [view, setView] = useState<CallView>(initialView);

  const rawAccess = useRawTranscriptAccess(session);
  const [showRaw, setShowRaw] = useState(false);
  const raw = useRawTranscript(session, callId);
  // Both answer in place: the raw turns replace the redacted ones, the player opens. Their
  // failures are drawn in the cards that asked.
  useActionFeedback(raw, { errorDisplay: "inline" });
  const recording = useRecordingLink(session, callId);
  const listening = useActionFeedback(recording, { errorDisplay: "inline" });
  /* The header's follow-up actions. "Call back now" is not among them: the verdict below
     already offers it through the call's own call-back (eligibility-checked, picks up the
     conversation), and a second button for the same act would be a second way. */
  const agents = useAgents(session);
  const dialer = agents.data?.find((agent) => agent.id === call.data?.agent_id && canDialOut(agent)) ?? agents.data?.find(canDialOut);
  const followUp = useFollowUpActions(session, {
    dialerFor: () => (dialer ? { id: dialer.id, name: dialer.name } : null),
    noDialerReason:
      agents.error != null
        ? "Couldn't load your agents. Reload to call."
        : !agents.data
          ? "Checking your agents…"
          : undefined,
  });
  /**
   * One press, one request, one audit row — in BOTH directions.
   *
   * Opening always mints a request even if the same transcript was open a moment ago;
   * closing throws the answer away rather than parking it. The access check is repeated
   * here and not only on the disabled button: fail closed, and a control that is disabled
   * for a reason should also be inert for that reason.
   */
  const toggleRaw = () => {
    if (showRaw) {
      setShowRaw(false);
      raw.reset();
      return;
    }
    if (!rawAccess.allowed) return;
    setShowRaw(true);
    raw.mutate();
  };
  const back = { href: href(`/c/${slug}/calls`), label: "All calls" };
  // Shared between the two panels: the player publishes where it is, the transcript
  // reads it to highlight the turn being spoken and writes back when a turn is clicked.
  const playerRef = useRef<CallAudioPlayerHandle>(null);
  const caps = useBusinessCapabilities();
  const conversationRef = useRef<HTMLDivElement>(null);
  useConversationHeight(conversationRef, !embedded && call.data != null);
  const [playhead, setPlayhead] = useState<number | null>(null);
  const seekToMs = useCallback((ms: number) => playerRef.current?.seekTo(ms / 1000), []);
  const audioLoaded = recording.data != null;
  // A key moment pressed before the recording is open: open it (one audited request) and
  // start there. Once it is open, seek directly.
  const [startAtS, setStartAtS] = useState<number | null>(startAt);
  const playMomentFrom = useCallback(
    (ms: number) => {
      if (audioLoaded) {
        seekToMs(ms);
        return;
      }
      setStartAtS(ms / 1000);
      if (!recording.isPending) recording.mutate();
    },
    [audioLoaded, seekToMs, recording],
  );

  /*
   * THIS CALL, DECLARED TO THE ASSISTANT (`lib/copilot/registry.ts`).
   *
   * ABOVE THE §52 BRANCHES because a hook cannot be called conditionally, which is also
   * why every fact below is guarded on `call.data` and the `state` fact says which of the
   * three screens the reader is actually looking at.
   *
   * WHAT IS DELIBERATELY NOT HERE IS MOST OF THIS SCREEN. `caller_e164` is rendered in
   * full at the top (D-436) and does not leave the browser; neither does a single
   * transcript turn, redacted or raw, nor the summary, nor any extracted field value —
   * those are a caller's own words and details, and hard rule 6 plus D-127 G-2 put them
   * out of reach of a US provider whatever the redaction pass would have made of them.
   * What is left is the SHAPE of the call: how long, which way, how it ended, how much
   * transcript there is, and whether the raw view is open. That is enough for "why does
   * this call have no recording" and nowhere near enough to identify anybody.
   */
  useCopilotSurface(embedded ? null : {
    route: "/c/{slug}/calls/{callId}",
    title: "Call detail",
    realm: "client",
    fields: [],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: call.data
          ? "the call below has loaded"
          : call.error
            ? "the call failed to load"
            : "still loading",
      },
      { key: "call_id", label: "Call id", value: callId },
      ...(call.data
        ? [
          { key: "agent_id", label: "Agent id that handled it", value: call.data.agent_id },
          { key: "direction", label: "Direction", value: call.data.direction },
          { key: "status", label: "Status", value: call.data.status },
          {
            key: "duration_s",
            label: "Length in seconds",
            value: call.data.duration_s == null ? "not recorded" : String(call.data.duration_s),
          },
          { key: "outcome_tag", label: "Outcome tag", value: call.data.outcome_tag ?? "none" },
          { key: "sentiment", label: "Sentiment", value: call.data.sentiment ?? "not scored" },
          {
            key: "disclosure_played",
            label: "Was the AI disclosure played at the start?",
            value:
              call.data.disclosure_played == null
                ? "not known for this call"
                : call.data.disclosure_played
                  ? "yes"
                  : "no",
          },
          { key: "has_recording", label: "Is there a recording?", value: call.data.has_recording ? "yes" : "no" },
          { key: "lead_id", label: "Lead id this call belongs to", value: call.data.lead_id ?? "none" },
          {
            key: "extraction_valid",
            label: "Did the captured details pass validation?",
            value: call.data.extraction_valid ? "yes" : "no",
          },
          {
            key: "extraction_needs_review",
            label: "Captured fields flagged for review",
            value: String(Object.keys(call.data.extraction_needs_review ?? {}).length),
          },
          { key: "moments", label: "Marked moments on the timeline", value: String((call.data.moments ?? []).length) },
          {
            key: "mistakes",
            label: "Mistakes the agent made on this call (we fix these)",
            value: (call.data.mistakes ?? []).map((m) => m.label).join("; ") || "none",
          },
        ]
        : []),
      {
        key: "transcript_turns",
        label: "Transcript turns on screen",
        // The same expression the render below narrows to `turns`, not a second one: the
        // raw view replaces the redacted turns only once the raw read has answered.
        value: String(((showRaw ? raw.data?.transcript : undefined) ?? call.data?.transcript ?? []).length),
      },
      {
        key: "transcript_view",
        label: "Which transcript is showing",
        value:
          showRaw && raw.data?.transcript !== undefined
            ? "the raw one, opened deliberately"
            : "the redacted one",
      },
      { key: "recording_loaded", label: "Is the player loaded?", value: audioLoaded ? "yes" : "no" },
    ],
    apply: noFill,
  });
  // Under the look each block is a sheet and the shell draws the top. Without it this is also the
  // call inside a campaign's list, which stays as it was.
  const look = Boolean(useLook()) && !embedded;
  const header = embedded ? null : look ? <PageTop back={back} /> : <PageHeader back={back} />;

  if (call.isLoading)
    return look ? (
      <>
        <PageTop back={back} summaryPending />
        <CallDetailSkeleton panels />
      </>
    ) : (
      <CallDetailSkeleton />
    );
  // Only with nothing to show: the page polls while a call is live or its summary is on
  // the way, and a poll that fails after an answer must not take the call (and a playing
  // recording) off the screen. That case is a notice above the call instead.
  if (call.error && !call.data) {
    return (
      <div className="space-y-8 pb-12">
        {header}
        <Panel>
          <ProblemNotice
            what={look ? "This call did not load." : undefined}
            error={call.error}
            onRetry={() => void call.refetch()}
          />
        </Panel>
      </div>
    );
  }
  if (!call.data) {
    // Not an empty state dressed as data: react-query only lands here when the query
    // resolved with nothing, which is a broken premise rather than a call with no
    // content. Say we have nothing rather than describing the call as having none.
    const missing = (
      <NoticeBox
        tone="neutral"
        title="Couldn't load this call"
        action={
          <span className="flex flex-wrap gap-2">
            <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => void call.refetch()}>
              Try again
            </button>
            <Link href={href(`/c/${slug}/calls`)} className={SECONDARY_BUTTON_SM}>
              Back to calls
            </Link>
          </span>
        }
      />
    );
    return look ? (
      <>
        {header}
        <Panel>{missing}</Panel>
      </>
    ) : (
      missing
    );
  }

  const detail = call.data;
  // Read defensively: during a deploy the web can be newer than the API, and a list the
  // server did not send yet must not take the screen down (L3-06).
  const moments = shownMoments(detail.moments);
  const mistakes = detail.mistakes ?? [];
  const momentsOnTurn = momentsByTurn(moments);
  // The raw view REPLACES the redacted turns only once the raw request has actually
  // answered. While it is in flight, or if it was refused, the redacted turns stay on
  // screen — a transcript that empties itself while someone waits for a permission
  // check reads as data loss.
  const rawTurns = showRaw ? raw.data?.transcript : undefined;
  const turns = rawTurns ?? detail.transcript ?? [];
  const showingRaw = rawTurns !== undefined;

  const leadHref = detail.lead_id ? href(`/c/${slug}/leads/${detail.lead_id}`) : null;
  const leadName = detail.lead_name?.trim();

  const column = look ? "flex flex-col gap-(--panel-gap)" : "space-y-8";
  const actions = (
    <ButtonGroup
      label={`Actions for the call with ${callTitle(detail)}`}
      moreLabel={`More actions for the call with ${callTitle(detail)}`}
      actions={[
        ...followUp
          .groupActions({
            key: detail.id,
            name: callTitle(detail),
            phone: detail.caller_e164,
            leadId: detail.lead_id ?? null,
            callId: detail.id,
            followUpState: (detail.follow_up_state ?? null) as "resolved" | "needs_you" | null,
            agentId: detail.agent_id,
          })
          .filter((action) => action.id !== "call"),
      ]}
      phoneVisible={1}
      primaryFirst={false}
      desktopVisible={3}
    />
  );
  const callHref = href(makeCallHref(session.orgSlug, { call: callId }));
  // The page's one filled button, at the top under the look; why a call cannot be called back stays
  // with the verdict.
  const buttonAbove = look && eligibility.data?.eligible === true;

  return (
    <div className={embedded ? "space-y-6" : look ? "flex flex-col gap-(--panel-gap) pb-12" : "space-y-8 pb-12"}>
      {/* No <h1>: the app shell renders the page title from the nav list. */}
      {look ? null : header}
      {call.error ? (
        look ? (
          <Panel>
            <ProblemNotice error={call.error} onRetry={() => void call.refetch()} />
          </Panel>
        ) : (
          <ProblemNotice error={call.error} onRetry={() => void call.refetch()} />
        )
      ) : null}

      {look ? (
        <CallTop
          detail={detail}
          back={back}
          sourceHref={(source) => href(sourcePath(slug, source))}
          actions={
            <>
              {buttonAbove ? <CallBackButton callHref={callHref} write={write} /> : null}
              {actions}
            </>
          }
        />
      ) : (
        <CallHeader detail={detail} sourceHref={(source) => href(sourcePath(slug, source))} actions={actions} />
      )}
      {followUp.dialogs}

      {isLive(detail) && (
        <LiveCallPanel
          startedAt={detail.started_at}
          agentName={detail.agent_name ?? null}
        />
      )}

      {isLive(detail) && viewAsRequested && (
        <CardBoundary name={SO_FAR_TITLE}>
          <WordsSoFarCard session={session} callId={callId} />
        </CardBoundary>
      )}

      {/* F-3 (founder, 5 Nov 2026): the facts stay still while only the conversation
          moves. From `page-lg` the conversation is its own scrolling panel, held in view
          (sticky) at the height of `<main>`, and the facts sit beside it in the page's
          flow; scrolling the conversation moves nothing else. The facts column is not the
          sticky one because that would need every fact in one element ahead of the
          transcript, changing the reading order a phone and a screen reader get. Below
          `page-lg` it is one page in the same order, with no scroll inside a scroll. */}
      <div
        className={`grid grid-cols-1 items-start page-lg:grid-cols-[minmax(0,1fr)_340px] page-xl:grid-cols-[minmax(0,1fr)_380px] ${look ? "gap-(--panel-gap)" : "gap-10 page-lg:gap-12"}`}
      >
        <div className={`min-w-0 page-lg:col-start-2 page-lg:row-start-1 ${column}`}>
          <CallVerdict
            detail={detail}
            callbackControls={
              detail.callback && write.allowed ? (
                <CallbackControls
                  session={session}
                  callback={detail.callback}
                  onGone={() => document.getElementById("call-verdict")?.focus({ preventScroll: true })}
                />
              ) : null
            }
            action={
              <CallBackAction
                fix={fixDestination(eligibility.data?.rule ?? "", (path) => href(`/c/${slug}${path}`), detail.agent_id)}
                eligibility={eligibility}
                callHref={callHref}
                buttonAbove={buttonAbove}
                write={write}
                leadHref={leadHref}
                leadLabel={leadName ? `Open ${leadName}'s lead` : "Open the lead"}
                bookedShown={detail.callback != null}
                verdictSaysDone={verdictSaysNothingToDo(detail)}
              />
            }
          />
          {viewAsRequested && detail.ending && (
            <CardBoundary name={ENDING_TITLE}>
              <CallEndingCard ending={detail.ending} />
            </CardBoundary>
          )}
          <Sheet on={look}>
            <DisclosureNotice played={detail.disclosure_played} callId={detail.id} />
          </Sheet>
          <CardBoundary name="What they told you">
            <CapturedDetails detail={detail} />
          </CardBoundary>
          <CardBoundary name="Team notes">
            <CallNotesCard session={session} callId={callId} leadId={detail.lead_id} />
          </CardBoundary>
          <CardBoundary name={TALK_TITLE}>
            <CallTalkShare
              turns={detail.transcript ?? []}
              agentName={detail.agent_name ?? null}
              callPath={`/c/${slug}/calls/${callId}`}
              viewing={Boolean(session.impersonateOrg)}
            />
          </CardBoundary>
        </div>

        <div
          ref={conversationRef}
          data-conversation-scroll
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a region that scrolls must take focus, or no key can scroll it (WCAG 2.1.1)
          tabIndex={0}
          role="region"
          aria-label="Conversation"
          data-slot={look ? "panel" : undefined}
          className={embedded ? EMBEDDED_CONVERSATION_CLASS : `${CONVERSATION_PANEL_CLASS} ${look ? CONVERSATION_SHEET_CLASS : ""}`}
        >
          <CardBoundary name="The conversation">
            <TranscriptCard
              contained
              className={look ? "pt-(--panel-y)" : undefined}
              detail={detail}
              turns={turns}
              view={view}
              onViewChange={setView}
              english={{
                access: englishWrite,
                onRetry: () => retryEnglish.mutate(),
                pending: retryEnglish.isPending,
                error: retryEnglish.error,
              }}
              showingRaw={showingRaw}
              showRaw={showRaw}
              rawError={raw.error}
              rawPending={raw.isPending}
              onRetryRaw={() => raw.mutate()}
              rawAccess={rawAccess}
              onToggleRaw={toggleRaw}
              marker={(turn) => <MomentTag moments={momentsOnTurn.get(turn.idx) ?? []} className="mt-1" />}
              player={
                detail.has_recording ? (
                  <RecordingCard
                    recording={recording}
                    status={listening.status}
                    playerRef={playerRef}
                    onTimeUpdate={setPlayhead}
                    durationS={detail.duration_s ?? null}
                    moments={moments}
                    startAtS={startAtS}
                    download={rawAccess.allowed ? <DownloadRecordingButton session={session} callId={callId} /> : undefined}
                  />
                ) : null
              }
              noRecording={!detail.has_recording && detail.status === "completed"}
              audioLoaded={audioLoaded}
              playhead={playhead}
              onSeek={seekToMs}
            />
          </CardBoundary>
        </div>

        <aside aria-label="More about this call" className={`min-w-0 page-lg:col-start-2 page-lg:row-start-2 ${column}`}>
          {/* How it went, from the voice platform's own figures: all of it, turn by turn, for
              an operator viewing as the client; the wait for an answer for the client. */}
          {detail.insights && (
            <CardBoundary name={INSIGHTS_TITLE}>
              <InsightsCard insights={detail.insights} caps={caps} />
            </CardBoundary>
          )}
          <CardBoundary name={QUALITY_TITLE}>
            <CallQualityCard detail={detail} operator={viewAsRequested} />
          </CardBoundary>
          {detail.steps.length > 0 && (
            <CardBoundary name={STEPS_TITLE}>
              <CallStepsCard steps={detail.steps} turnsOnScreen={new Set(turns.map((turn) => turn.idx))} />
            </CardBoundary>
          )}
          {mistakes.length > 0 && (
            <CardBoundary name="Mistakes on this call">
              <CallMistakesCard
                mistakes={mistakes}
                shown={detail.mistakes_shown}
                script={detail.mistakes_script}
                turnsOnScreen={new Set(turns.map((turn) => turn.idx))}
              />
            </CardBoundary>
          )}
          {moments.length > 0 && (
            <CardBoundary name="Key moments">
              <KeyMomentsCard
                moments={moments}
                playhead={playhead}
                onPlay={playMomentFrom}
                canPlay={detail.has_recording}
              />
            </CardBoundary>
          )}
          {detail.status === "completed" && turns.length > 0 && (
            <Sheet on={look}>
              <MakeCallTest callId={callId} canWrite={testWrite.allowed} />
            </Sheet>
          )}
          {/* D-127: always offered, whatever the stored summary looks like; it carries
              its own refusals and changes nothing already saved. */}
          <Sheet on={look}>
            <AssistCard session={session} />
          </Sheet>
        </aside>
      </div>
    </div>
  );
}
