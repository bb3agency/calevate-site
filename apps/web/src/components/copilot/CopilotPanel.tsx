"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ChevronDown, Info, Undo2, X } from "lucide-react";
import { motion, useReducedMotion } from "motion/react";

import { AcceptChargeDialog, extraUnavailableSentence } from "@/components/aiExtraDialog";
import { useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { PipMark } from "@/components/illustration/pip";
import { NewItemsPill } from "@/components/interior/new-items-pill";
import { selectionSummary } from "@/lib/copilot/selection";
import { isImeComposing } from "@/lib/imeEnter";
import { PRIMARY_BUTTON, ProblemNotice, SECONDARY_BUTTON, ScrollRegion, Skeleton, formatCount } from "@/components/ui";
import { useAiQuota, useBuyAiExtra } from "@/lib/api/aiQuota";
import type { Session } from "@/lib/api/client";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { filledNotice, filledReply } from "@/lib/copilot/keeping";
import type { SurfaceHolder } from "@/lib/copilot/registry";
import { unsavedWork } from "@/lib/copilot/unsaved";
import { EMPTY_PANEL_QUESTION, suggestedQuestions } from "@/lib/copilot/suggestions";
import { useBusinessCopy } from "@/lib/api/businessCopy";
import { capabilitiesOf } from "@/lib/businessCapabilities";
import { pipLocked } from "@/lib/copilot/conversation";
import {
  MAX_QUESTION_CHARS,
  QUESTION_COUNT_FROM,
  questionLength,
  questionOverBy,
  tooLongLine,
} from "@/lib/copilot/questionLimit";
import { pressedInAnotherLayer, tabbablesWithin } from "@/lib/focusTrap";
import { useCopilotConversation, type CopilotTurn } from "@/lib/copilot/useCopilotConversation";

import { AnswerText } from "./answerText";
import { ActionReceipt } from "./ActionReceipt";
import { AnswerRating } from "./AnswerRating";
import { ChartCard } from "./ChartCard";
import { JobCard } from "./JobCard";
import { NavigationReceipt } from "./NavigationReceipt";
import { PipConsentGate } from "./PipConsent";
import { ProposalCard } from "./ProposalCard";
import { DiagnosisCard } from "./DiagnosisCard";
import { StepList } from "./StepList";
import { ResultSlug } from "./StepRow";
import { PanelDrafts } from "./PanelDrafts";
import { RunHeader } from "./RunHeader";
import { RunTimeline } from "./RunTimeline";
import { useLiveRunView } from "./useLiveRunView";
import { panelFrame, type PanelPlacement } from "./panelFrame";
import { useKeyboardFit } from "./useKeyboardFit";
import {
  AttachButton,
  AttachmentNotice,
  AttachmentTray,
  TurnAttachments,
  splitMarker,
  useAttachmentTray,
} from "./Attachments";

/**
 * The assistant's panel: the transcript, the ask box, what it filled in, and the one Undo.
 *
 * ## Why this is NOT a focus trap, and why that is the whole design
 *
 * `components/confirmDialog.tsx` and `AcceptChargeDialog` trap focus, because each of
 * them is a decision that must be answered before the page continues. This is the
 * opposite: the entire point is that it sits open BESIDE the form a person is filling in,
 * so they can read an answer, Tab back into the form, change a value and ask again.
 * `useFocusTrap` would make that impossible — the first Tab out of the panel would be
 * pulled back in — so it is deliberately not used here, and this paragraph is why the
 * next reader should not "fix" the omission. The one exception is a phone, where the side
 * panel covers the whole page and there is nothing beside it to Tab back into.
 *
 * What is kept from the modal contract is the part that costs nothing: Escape closes, and
 * closing returns focus to the launcher that opened it. What is given up is Tab
 * containment, knowingly, and `aria-modal` is therefore ABSENT rather than `false` — a
 * dialog that claims modality while the page behind it is live is a lie told to a screen
 * reader, and `aria-modal="false"` is the spelling that says the same thing twice.
 *
 * ## The ceiling
 *
 * The AI allowance ceiling is answered through `AcceptChargeDialog` — the ONE wallet
 * dialog, whose own header explains why a second would be wrong. This is its third
 * caller, and it follows the second (`calls/[callId]/AssistCard.tsx`) exactly: recognise
 * `ai_quota_exceeded` on the refusal, re-read `GET /v1/billing/ai-quota` only THEN, and
 * render the amount from that read rather than from anything carried in the refusal.
 *
 * That branch is client-realm only, because the allowance is a tenant's. An operator
 * console has no wallet to debit, so the query stays disabled there and the refusal — if
 * the server ever sent one — renders as an ordinary `ProblemNotice`.
 */
export function CopilotPanel({
  session,
  holder,
  realm,
  onClose,
  onNavigate,
  labelledBy,
  placement = "floating",
  request = null,
  onRequestTaken,
  quickReplies = NO_REPLIES,
  intro,
  hidden = false,
  onAskingChange,
}: {
  /**
   * CLOSED BUT STILL ANSWERING: the dock keeps the panel mounted and out of sight when it is
   * closed with an answer on the way, because unmounting it aborts the request and the
   * server stops the run. Hidden, it neither takes keys nor moves the page; it waits.
   */
  hidden?: boolean;
  /** Told whenever a question starts or stops being answered, so the dock knows to keep it. */
  onAskingChange?: (asking: boolean) => void;
  /** The empty panel's first line, when the screen knows better than its route where the
   *  person is (D-854: a first agent half built says what is next, not where to start). */
  intro?: string;
  /**
   * Answers the screen offers as one-tap chips above the ask box, for a screen that leads a
   * conversation (D-854, the first-agent chat). Each sends its own words; none is sent by
   * itself. They replace the empty panel's suggested questions.
   */
  quickReplies?: readonly string[];
  /**
   * WHERE THE PANEL SITS. `side` is the panel on every screen since D-694: a full-height
   * sheet on the right that leaves the page usable beside it. `page` is the same panel laid
   * into the assistant's own page, with no close button. `floating` and `header` are the
   * older popover placements, kept for the view-as notice that shares this frame.
   */
  placement?: PanelPlacement;
  session: Session;
  holder: SurfaceHolder;
  realm: "client" | "admin";
  onClose?: () => void;
  /**
   * A request a button on the screen asked to prefill (`lib/copilot/launcher.ts`). It is
   * put in the ask box and never sent: the person reads it and presses Ask. `nonce`
   * changes per request, so the same words asked twice still land.
   */
  request?: { prompt: string; nonce: number } | null;
  /** Called once the request is in the box, so the dock forgets it: a request it still held
   *  was put back into the box each time the panel opened again, after it had been sent. */
  onRequestTaken?: () => void;
  /**
   * OPEN THIS SCREEN (D-524). Passed up to the dock rather than done here, and the split is
   * the same one the server made: this component decides WHETHER — it is the half that can
   * see the surface and the unsaved fill — and the dock, which outlives the route change,
   * performs the move and announces it. A `router.push` from here would unmount this
   * component mid-call, taking the live region that has to say where the person went.
   *
   * `undefined` on the admin realm, which has no screen inventory to navigate.
   */
  onNavigate?: (destination: { route: string; screen: string; where: string }) => void;
  labelledBy: string;
}) {
  const [question, setQuestion] = useState("");
  // Whether the wallet dialog is on screen. Separate from `atCeiling`: meeting the
  // ceiling is a fact about the month, opening the dialog is a decision to spend.
  const [buying, setBuying] = useState(false);
  // A Confirm refused at the ceiling (an action that spends the allowance, D-821) opens the
  // same wallet notice as an ask refused there.
  const [confirmAtCeiling, setConfirmAtCeiling] = useState(false);
  const conversation = useCopilotConversation(session, holder);
  // The business's own profile, so the empty panel's questions fit it: a client's only.
  const businessCopy = useBusinessCopy(session, { enabled: realm === "client" });
  const business = realm === "client" ? capabilitiesOf(businessCopy.data) : undefined;
  // FILES FOR THE NEXT QUESTION (D-781): chosen, converted on this device, and streamed to
  // the API before Ask; Ask waits while any is still on its way.
  const tray = useAttachmentTray(session, realm, conversation.uploadsAvailable);
  const [dropping, setDropping] = useState(false);
  // A message past the server's limit is never sent and never cut: Send waits, and the line
  // under the box says by how much (`questionLimit.ts`).
  const questionChars = questionLength(question);
  const overBy = questionOverBy(question);
  const canAsk = (question.trim() !== "" || tray.ready > 0) && !tray.busy && overBy === 0;
  // Every way of sending goes through here, so a tapped chip carries the files in the tray
  // and clears a ceiling notice exactly as typing and pressing Ask does.
  const askWith = (words: string) => {
    setConfirmAtCeiling(false);
    conversation.ask(words, tray.take());
  };
  const send = () => {
    if (!canAsk || conversation.asking) return;
    askWith(question);
    setQuestion("");
  };
  const panel = useRef<HTMLDivElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  /**
   * IS THE PERSON STILL AT THE BOTTOM? A ref rather than state: it is read by an effect
   * and written by a scroll handler, and re-rendering the whole transcript on every wheel
   * tick to store a boolean nothing draws would be the expensive way to answer it.
   *
   * Starts true — a panel that has just opened is at the bottom by definition.
   */
  const stick = useRef(true);
  const inputId = useId();
  const lengthId = useId();
  const keysId = useId();

  const wantsQuota = realm === "client" && (conversation.atCeiling || confirmAtCeiling);
  const quota = useAiQuota(session, { enabled: wantsQuota });
  const buy = useBuyAiExtra(session);
  // The charge dialog shows a refusal inside itself and closes on success, so the purchase
  // is confirmed in a toast.
  useActionFeedback(buy, {
    errorDisplay: "inline",
    successToast: "More AI help added for this month",
  });

  // Escape, on `document` rather than on this subtree: a person reaching for Escape has
  // very often just been typing in the FORM, not in the panel, and a React `onKeyDown`
  // only fires for keys pressed inside its own tree. Same reason `useFocusTrap` puts its
  // listener there; this file cannot borrow the hook itself (see the header).
  const asking = conversation.asking;
  useEffect(() => onAskingChange?.(asking), [asking, onAskingChange]);

  useEffect(() => {
    if (onClose === undefined || hidden) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      // A confirmation opened from the panel ("Open this screen?", the charge dialog) takes
      // its own Escape; "Stay here" must not also close the panel it means to stay in.
      if (event.key === "Escape" && !pressedInAnotherLayer(event, panel.current)) onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose, hidden]);

  // ON A PHONE THERE IS NO PAGE BESIDE IT. Below `sm` the side panel is full width (see
  // `panelFrame`), so a Tab out of it lands on a header button hidden under it and focus
  // vanishes. Tab cycles inside only while the panel covers the viewport's width — read at
  // the key press, so a wide screen keeps the "Tab back into the form" design above. A
  // dialog opened from the panel handles its own Tab.
  useEffect(() => {
    if (placement !== "side" || hidden) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      const own = panel.current;
      if (event.key !== "Tab" || !own || pressedInAnotherLayer(event, own)) return;
      const box = own.getBoundingClientRect();
      if (box.width === 0 || box.left > 0 || box.right < window.innerWidth) return;
      const items = tabbablesWithin(own);
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      const at = document.activeElement;
      const inside = own.contains(at);
      if (event.shiftKey && (at === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (at === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [placement, hidden]);

  // Focus the ask box when the panel opens — it is the only thing anybody opens this for.
  // Not on the assistant's own page, where the panel is one region among several and
  // stealing the caret on arrival would skip the page's heading for a screen reader.
  useEffect(() => {
    if (placement === "page" || hidden) return;
    panel.current?.querySelector("textarea")?.focus();
  }, [placement, hidden]);

  // A prefilled request: into the box, caret at the end, ready to edit or send. A screen's
  // button and a note's `ask` button (D-936) both arrive here.
  const prefill = useCallback((prompt: string) => {
    setQuestion(prompt);
    const box = panel.current?.querySelector("textarea");
    if (box) {
      box.focus();
      requestAnimationFrame(() => box.setSelectionRange(box.value.length, box.value.length));
    }
  }, []);
  const requestNonce = request?.nonce;
  const requestPrompt = request?.prompt;
  useEffect(() => {
    if (requestNonce === undefined || requestPrompt === undefined) return;
    prefill(requestPrompt);
    onRequestTaken?.();
  }, [requestNonce, requestPrompt, prefill, onRequestTaken]);
  const reduced = useReducedMotion();
  const keyboardFit = useKeyboardFit(placement === "side");
  const liveView = useLiveRunView(conversation, panel);
  // Result links are client screens; the operator console has no account to fill in.
  const resultSlug = realm === "client" ? session.orgSlug : null;
  // Stable: the card runs it from an effect that also moves focus, once per decision.
  const { settleProposal, proposal: offer } = conversation;
  const { decide } = liveView;
  const offerDecided = useCallback(() => {
    settleProposal();
    if (offer !== null) decide(offer.token);
  }, [settleProposal, offer, decide]);

  /*
   * FOLLOW THE ANSWER, BUT ONLY WHILE THE PERSON IS STILL FOLLOWING IT.
   *
   * This used to call `scrollIntoView` on a sentinel at the end of the transcript, on
   * every token, unconditionally. Two defects, and the second is the worse one:
   *
   *   1. It never stopped. Scrolling UP to re-read what the assistant said three answers
   *      ago was undone by the next delta, several times a second — the transcript
   *      snatched itself back to the bottom and there was no way to read the middle of a
   *      long answer while it was still arriving.
   *   2. `scrollIntoView` scrolls EVERY scrollable ancestor, not just the transcript. On
   *      a phone, where this panel floats over the form it is about, that means the page
   *      behind it jumped too — the form the answer is about scrolled away while the
   *      answer was being read. `overscroll-contain` on the scroller (below) exists to
   *      stop exactly that chaining; calling `scrollIntoView` from here defeated it from
   *      the inside.
   *
   * So: scroll THIS container, by assignment, and only when the person was already at the
   * bottom. Scrolling back down re-arms it (`onScroll` below), which is the behaviour
   * every chat surface has and the one people expect without being told.
   *
   * `scrollHeight`/`clientHeight` are 0 in jsdom, so an untouched test element reads as
   * "at the bottom" and follows — which is what a test that is not about scrolling wants.
   */
  const [unseen, setUnseen] = useState(0);
  const fromElsewhere = conversation.turns.filter((turn) => turn.fresh === "elsewhere").length;
  const counted = useRef(fromElsewhere);
  useEffect(() => {
    const grew = fromElsewhere - counted.current;
    counted.current = fromElsewhere;
    const el = transcript.current;
    if (el === null) return;
    if (stick.current) {
      el.scrollTop = el.scrollHeight;
      return;
    }
    // Scrolled up: count what arrived below instead of moving the reader (D-782).
    if (grew > 0) setUnseen((count) => count + grew);
  }, [conversation.turns, conversation.streaming, conversation.answeringElsewhere, fromElsewhere]);

  const surface = holder.read();
  const batch = conversation.batch;
  // The fill belongs to the latest answer; an earlier empty one is not told about it.
  const lastAnswer = conversation.turns.findLastIndex((turn) => turn.role === "assistant");
  const latestAnswer =
    conversation.streaming ?? (lastAnswer >= 0 ? conversation.turns[lastAnswer].content : "");
  // THE CHANGED FIELDS ARE LISTED ONCE. An answer that already names every one (the
  // server's own "I changed …", or `filledReply` for an empty bubble) is not followed by the
  // same list again in the fill card (founder, F-1: one rewrite listed them three times).
  const answerNamesFill =
    batch !== null &&
    (latestAnswer.trim() === "" ||
      batch.labels.every((label) => latestAnswer.toLowerCase().includes(label.toLowerCase())));
  const { navigation, clearNavigation } = conversation;

  // THE ASK, when leaving this screen might throw work away. `null` while there is nothing
  // to ask about; `unsaved.ts` decides which it is and writes the sentence.
  const [leaving, setLeaving] = useState<{ reason: string } | null>(null);
  // WHICH DESTINATION HAS ALREADY BEEN DECIDED ABOUT. A ref rather than state because it
  // must not cause a render: the effect below runs on every render while a destination is
  // held (the receipt stays on screen until the move happens), and without this it would
  // navigate again on each one.
  const decided = useRef<unknown>(null);

  /*
   * OPEN THE SCREEN THE ANSWER ASKED FOR — after the answer has finished arriving.
   *
   * WAITING FOR `asking` TO FALL IS NOT A POLISH DETAIL. The dock closes this panel when
   * the surface under it changes, which unmounts this component and aborts the in-flight
   * request; moving the instant the frame arrived would therefore cut off the sentence
   * that tells the person where they are being taken, and charge them for it. The frame
   * arrives before the model's closing line, so the wait is one turn and no more.
   *
   * THE SURFACE IS READ AGAIN HERE rather than trusted from render: "is this form dirty"
   * is a question about the moment of the move, and the answer may have changed while the
   * answer was streaming — a person can keep typing beside this panel, which is exactly
   * what it is designed for (see the header on why it does not trap focus).
   */
  useEffect(() => {
    if (navigation === null || asking || hidden || onNavigate === undefined) return;
    if (decided.current === navigation) return;
    decided.current = navigation;
    const verdict = unsavedWork(holder.read(), batch?.ids.length ?? 0);
    if (verdict.ask) {
      setLeaving({ reason: verdict.reason });
      return;
    }
    onNavigate(navigation);
  }, [navigation, asking, hidden, onNavigate, holder, batch]);
  // BOTH REALMS CAN CONFIRM (D-694). The admin realm has its own confirm door,
  // `POST /v1/admin/copilot/confirm`, for its own platform actions, with the same step-up the
  // console button asks for; `ProposalCard` picks the door from `realm`.
  const confirmable = true;
  const selected = selectionSummary(surface);
  const consent = conversation.consent;
  const lockedConsent = realm === "client" && consent != null && pipLocked(consent) ? consent : null;

  return (
    <motion.div
      ref={panel}
      hidden={hidden}
      // A region on the assistant's own page, a non-modal dialog everywhere else: it sits
      // beside the page and never traps focus (see the header).
      role={placement === "page" ? "region" : "dialog"}
      aria-labelledby={labelledBy}
      // Enters along the path it leaves by, from the edge it lives on (`enterFrom`), in
      // transform and opacity only. Under reduced motion, opacity alone.
      initial={placement === "page" ? false : enterFrom(placement, reduced === true)}
      animate={{ opacity: 1, transform: "translateX(0px) translateY(0px)" }}
      exit={enterFrom(placement, reduced === true)}
      transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
      data-copilot-side={placement === "side" || undefined}
      data-pip="panel"
      className={panelFrame(placement)}
      style={keyboardFit}
    >
      {/* ONE HEADER FOR BOTH REALMS: ink title, muted subtitle, no tinted band. The admin
          header used to wear the admin shell's identity class with white text on top; when
          that class became a pale brand tint the white title fell to near-invisible
          contrast. The title is Pip in both realms (D-772); the admin realm adds the WORDS
          "admin console" to it, which a screen reader also gets, rather than a colour this
          panel would have to keep in step with another component. */}
      <div className="flex items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 id={labelledBy} className="flex items-center gap-1.5 text-body font-semibold text-ink">
            <PipMark size={20} className="shrink-0" />
            {ASSISTANT_NAME}
            {realm === "admin" && (
              <>
                {" "}
                <span className="font-normal text-ink-muted">· admin console</span>
              </>
            )}
          </h2>
          {/* No screen name under the title: the screen's `title` is written for the model
              ("Agent: script") and reads as a route to an owner, who can see which screen
              Pip is beside. */}
          {/* WHAT IT WILL ACT ON. Shown only when the screen has rows ticked, so "summarise
              these" has a visible "these". */}
          {selected !== null && (
            <p className="mt-1 truncate text-meta text-ink-muted" title={`Using: ${selected}`}>
              Using: {selected}
            </p>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {/* START AGAIN (D-540), and it exists BECAUSE the conversation is now durable.
              While the chat was React state, closing the panel was already a clear and a
              button for it would have been a second way to do the same thing. Now the
              thread follows a person across devices and outlives every refresh, so
              "forget this" is the only way to end one — and it is the thing somebody
              reaches for the moment they are about to hand their laptop to a colleague.

              Shown only when there is something to forget: a control that says it will
              do something and does nothing teaches people to distrust the ones beside
              it. */}
          {conversation.turns.length > 0 && (
            <button
              type="button"
              onClick={conversation.reset}
              disabled={conversation.asking}
              aria-label="Forget this conversation and start again"
              title="Start again"
              className="rounded-md px-2 py-1 text-meta font-medium text-ink-muted hover:bg-ink/[0.05] hover:text-ink disabled:opacity-40 touch:min-h-11"
            >
              Start again
            </button>
          )}
          {onClose !== undefined && (
            <button
              type="button"
              onClick={onClose}
              aria-label={`Close ${ASSISTANT_NAME}`}
              className="-mr-1 inline-flex items-center justify-center rounded-md p-1 text-ink-muted hover:bg-ink/[0.05] hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:h-11 touch:w-11"
            >
              <X aria-hidden className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {/* `overscroll-contain` — SCROLL CHAINING IS THE DEFECT, and this panel is the worst
          place in the console for it. The transcript is a short scroller floating over a
          long form; without it, a wheel or a touch drag that reaches the end of the
          transcript keeps going into the PAGE BEHIND, so reading to the bottom of an answer
          silently scrolls the form the answer is about out of view. Same spelling as the
          three other scrollers in this tree (`interior/wizard-steps.tsx`,
          `show-more.tsx`, `skeleton-swap.tsx`) rather than a `useEffect` on
          `wheel`: one class, no listener, and it covers touch and trackpad alike. */}
      {/* PIP IS OFF FOR THIS ACCOUNT until the owner turns it on (D-788): the owner sees
          the disclosure and the tick, everyone else who can turn it on. Nothing below is
          offered, because the server would refuse it. */}
      {lockedConsent !== null ? (
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
          <PipConsentGate session={session} consent={lockedConsent} />
        </div>
      ) : (
      <>
      <div className="relative flex min-h-0 flex-1 flex-col">
      <div
        ref={transcript}
        data-testid="copilot-transcript"
        // WITHIN THIS MANY PIXELS OF THE BOTTOM COUNTS AS "AT THE BOTTOM". Not a strict
        // equality: sub-pixel layout, a fractional device pixel ratio and the browser's
        // own rounding all leave a scroller one or two pixels short of its own
        // `scrollHeight`, and an exact test would decide a person had scrolled away when
        // they had not touched anything.
        onScroll={(event) => {
          const el = event.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
          if (stick.current) setUnseen(0);
        }}
        className="flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-3 text-sm"
      >
        {/* THE EMPTY PANEL (founder, 9 Nov 2026: "just see how chatgpt homepage looks like,
            simple"): one question, the same on every screen, up to three questions worth
            asking here, and the ask box. How changes are kept and what waits for the person
            is said where it applies, on the fill card, the suggestion card and the receipt,
            not before anything has happened. Pip's notes live on the dashboard (D-936).
            Not while the stored conversation is still arriving: an invitation above a
            loading skeleton tells somebody with a conversation that they have none. */}
        {conversation.turns.length === 0 && conversation.streaming === null && !conversation.loading && (
          <div className="space-y-4 pt-2">
            <p className="text-heading text-ink">{intro ?? EMPTY_PANEL_QUESTION}</p>
            {realm === "client" && quickReplies.length === 0 && (
              // One row that scrolls sideways on a phone, rather than three tall pills; a
              // ScrollRegion so the row can be scrolled from a keyboard too.
              <ScrollRegion
                label="Questions you could ask"
                className="max-sm:-mx-4 max-sm:px-4 max-sm:pb-1 max-sm:[scrollbar-width:none] sm:overflow-visible"
              >
              <ul className="flex gap-2 max-sm:w-max sm:flex-wrap">
                {suggestedQuestions(surface.route, business).map((question) => (
                  <li key={question}>
                    <button
                      type="button"
                      disabled={conversation.asking || tray.busy}
                      onClick={() => askWith(question)}
                      className="press whitespace-nowrap rounded-full border border-line px-3 py-1.5 text-left text-meta text-ink hover:bg-ink/[0.04] disabled:cursor-not-allowed disabled:text-ink-faint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:min-h-11 sm:whitespace-normal"
                    >
                      {question}
                    </button>
                  </li>
                ))}
              </ul>
              </ScrollRegion>
            )}
          </div>
        )}

        {/* NOT A LIVE REGION, AND THAT IS THE FIX.
            This whole container used to carry `aria-live="polite"`, so everything inside
            it was announced when it changed — including the SETTLED transcript. Two
            consequences, both bad and both invisible on a sighted screen: the stored
            conversation (D-540) arriving on mount announced every earlier turn as if it
            had just been said, and every finished answer was announced a SECOND time as
            it moved out of the stream and into the list. The live region is now the
            streaming answer only, below. */}
        <div className="space-y-3">
          {/* THE STORED CONVERSATION ARRIVING (D-540). `aria-hidden` on it: this is not
              an answer and announcing "loading" into the same live region the answers
              come through would put a status message in the middle of a transcript a
              screen reader is reading back. */}
          {conversation.loading && conversation.turns.length === 0 && (
            <div aria-hidden>
              <Skeleton rows={2} label="Loading your conversation…" />
            </div>
          )}
          {/* THE HISTORY DID NOT LOAD, said plainly. An empty panel shown to somebody who
              has a conversation reads as "it forgot", and that impression is exactly what
              a durable transcript exists to remove — so silence here is the one answer
              that must not be given. `aria-hidden` for the skeleton's reason: it is a
              status about the panel, not an answer, and the live region is for answers. */}
          {conversation.historyUnavailable && !conversation.loading && (
            <p className="flex flex-wrap items-center gap-x-2 text-meta text-ink-muted">
              Your earlier messages could not be loaded. They are not lost.
              <button
                type="button"
                onClick={conversation.reloadHistory}
                className="rounded-sm font-medium text-brand-strong hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:min-h-11"
              >
                Retry
              </button>
            </p>
          )}
          {/* KEYED BY IDENTITY, NOT BY POSITION.
              The transcript is the server's page plus what this device has said since, and
              the page loses turns from the FRONT when a long conversation is trimmed. Under
              `key={index}` that shift re-labels every bubble below it, so React tears each
              one down and builds it again: a person copying a phone number out of an answer
              loses the selection mid-drag, and the scroll position lands somewhere else
              because the nodes it was measured against are gone. A turn this device said
              carries the id it minted and the server stores it under (D-782), so its stored
              copy keeps the same key. The index is the last resort for a turn with none. */}
          {conversation.turns.map((turn, index) =>
            // The PERSON'S turn stays literal `pre-wrap`: they typed what they typed, and
            // rendering their asterisks as emphasis would edit their own words back at
            // them. Only the model's answer is formatted (`answerText.tsx`).
            turn.role === "user" ? (
              <UserTurn key={turn.id ?? `at-${index}`} turn={turn} />
            ) : (
              <PipTurn key={turn.id ?? `at-${index}`}>
                {turn.content.trim() ? (
                  <AnswerText
                    text={turn.content}
                    // Arrived while the panel was open — streamed here, or finished on
                    // another device: fade each block in once. A stored turn the panel
                    // loaded with is simply there.
                    reveal={turn.fresh !== undefined}
                  />
                ) : (
                  // A turn that only called a tool still says something rather than leaving
                  // Pip's face beside an empty bubble: for the latest fill, what it changed.
                  <p className="text-body text-ink">
                    {batch !== null && index === lastAnswer
                      ? filledReply(surface, batch.labels)
                      : "Done."}
                  </p>
                )}
                {turn.id !== undefined && (
                  <AnswerRating
                    turnId={turn.id}
                    session={session}
                    realm={realm}
                    vote={turn.vote ?? null}
                    reason={turn.voteReason ?? null}
                  />
                )}
              </PipTurn>
            ),
          )}
          {/* PIP AT WORK, LIVE: the header (time and Stop, or the wait on a decision) and,
              while the run goes, its thinking and lookups in order, ahead of the answer they
              lead to. An older server sends no `run` frame and keeps the line below. */}
          {liveView.running && liveView.state !== null && (
            <RunHeader
              state={liveView.state}
              since={liveView.since}
              now={liveView.now}
              reduced={reduced === true}
              onStop={conversation.stop}
            />
          )}
          {liveView.running && (
            <ResultSlug.Provider value={resultSlug}>
              <RunTimeline
                entries={conversation.live.entries}
                steps={conversation.steps}
                now={liveView.now}
                live
                reduced={reduced === true}
                realm={realm}
              />
            </ResultSlug.Provider>
          )}
          {/* THE ANSWER ARRIVING — the one thing in this panel that is announced.
              `aria-atomic="false"` is stated rather than left to the default because the
              default is what the previous shape depended on and got wrong: it means "read
              what changed", not "re-read the whole region", and on a region that now holds
              exactly one answer that is the difference between hearing the next sentence
              and hearing the answer from its first word again.

              `aria-busy` IS DELIBERATELY NOT SET HERE, and the reason is worth recording
              because it looks like an omission. On a live region `aria-busy="true"` means
              "hold announcements until I settle" — and this region does not settle, it
              EMPTIES: when the last delta arrives the hook moves the answer out of
              `streaming` and into `turns`, so `busy` would clear at the exact moment there
              is nothing left in the region to announce, and a screen-reader user would
              hear the whole answer as silence. */}
          <div aria-live="polite" aria-atomic="false">
            {conversation.streaming !== null &&
            (conversation.streaming === "" && conversation.steps.length === 0 && conversation.live.runId === null ? (
              // THE SKELETON IS NOW THE FALLBACK RATHER THAN THE DEFAULT. Once a tool call
              // has started there is something real to show — which tool, with what, and how
              // long it has been going — and a spinner beside a live step list is two
              // answers to "is it still working".
              <p className="flex items-center gap-2 text-xs text-ink-muted">
                <PipMark size={20} thinking className="shrink-0" />
                <span className="text-shimmer">{ASSISTANT_NAME} is thinking…</span>
              </p>
            ) : (
              conversation.streaming !== "" && (
                // Through the SAME renderer as a finished answer, so a list does not
                // arrive as asterisks and then reflow into bullets when the stream ends.
                <PipTurn>
                  <AnswerText text={conversation.streaming} reveal />
                </PipTurn>
              )
            ))}
            {/* ANSWERING A QUESTION ASKED ON ANOTHER DEVICE (D-782). The same line, mark
                and shimmer this device shows for its own question, so Pip at work looks
                the same wherever the question came from; the answer replaces it with the
                reveal above when it lands. */}
            {conversation.streaming === null && conversation.answeringElsewhere && (
              <p className="live-enter flex items-center gap-2 text-xs text-ink-muted">
                <PipMark size={20} thinking className="shrink-0" />
                <span className="text-shimmer">{ASSISTANT_NAME} is thinking…</span>
              </p>
            )}
          </div>
        </div>

        {/* WHAT IT IS DOING, WHILE IT DOES IT. Outside the `aria-live` region above on
            purpose: these frames change several times per second, and announcing each one
            would talk over the answer — which is the thing a screen-reader user is waiting
            for and which IS announced. Kept after the answer has arrived too, so a person
            can still see which of their data was read and what each lookup returned. */}
        {!liveView.running && (
          <ResultSlug.Provider value={resultSlug}>
            <RunTimeline
              entries={conversation.live.entries}
              steps={conversation.steps}
              now={liveView.now}
              live={false}
              reduced={reduced === true}
              realm={realm}
            />
            <StepList
              steps={conversation.steps}
              answer={latestAnswer}
              realm={realm}
              working={conversation.streaming !== null}
            />
          </ResultSlug.Provider>
        )}

        {/* WAITING FOR YOU: the answer is in and a suggestion or a written script waits on
            the person; the header names the wait and how long it has been. */}
        {liveView.state === "waiting" && (
          <RunHeader
            ref={liveView.header}
            state="waiting"
            since={liveView.since}
            now={liveView.now}
            reduced={reduced === true}
          />
        )}

        {/* WHY SOMETHING DID NOT WORK (D-935): a troubleshoot read's checklist, the cause
            open with its one button. The admin realm gets no button that would ask its Pip
            for a client change it cannot make; the card says the next step in words. */}
        {conversation.steps.map((step) =>
          step.status === "done" && step.diagnosis ? (
            <DiagnosisCard
              key={step.id}
              diagnosis={step.diagnosis}
              asking={conversation.asking || tray.busy}
              onAsk={realm === "client" ? askWith : undefined}
              onNavigate={onNavigate}
            />
          ) : null,
        )}

        {/* A CHANGE THE ASSISTANT IS OFFERING TO MAKE — not one it has made.
            `aria-live="polite"` on the wrapper rather than focus management on the card:
            the card must announce itself when it arrives, and it must NOT pull the
            keyboard out of the ask box to do it. This panel is deliberately not a focus
            trap (see the header) precisely so a person can keep working beside it, and a
            suggestion that stole the caret would undo that. The card moves focus exactly
            once, after a confirm resolves, because the control the person was standing on
            is gone by then. */}
        <div aria-live="polite">
          {conversation.proposal !== null && (
            <ProposalCard
              // Keyed by the token so a SECOND proposal in the same conversation gets a
              // fresh card: the confirm mutation's own state lives inside, and a reused
              // component would show the previous change's outcome under the new offer.
              key={conversation.proposal.token}
              session={session}
              proposal={conversation.proposal}
              confirmable={confirmable}
              realm={realm}
              onDismiss={conversation.dismissProposal}
              onDecided={offerDecided}
              onDraft={conversation.openDraft}
              onCeiling={() => setConfirmAtCeiling(true)}
              // A plan's "Change" (D-893): the card goes, and the ask box takes the words
              // to say what should be different; the unapproved plan simply expires.
              onChange={() => {
                conversation.dismissProposal();
                setQuestion("Change the plan: ");
                panel.current?.querySelector("textarea")?.focus();
              }}
            />
          )}
        </div>

        {/* THE SCRIPT DRAFTS THIS CONVERSATION STARTED, written live, then the changes and
            Keep or Discard: the same view the campaign and line pages show. Right under the
            suggestion card, because a confirmed `script_draft` is where most of them start
            (the confirm's answer names the draft); a run's `event: draft` lands here too. */}
        <PanelDrafts
          session={session}
          drafts={conversation.live.drafts}
          realm={realm}
          onPhase={conversation.settleDraft}
        />

        {/* WHAT IT HAS ALREADY DONE. Announced, because a change to the person's account
            that happened without a click is exactly the thing they must not have to
            discover. Rendered ABOVE the fill batch and BELOW the proposal: a receipt is
            settled, an offer is not, and the unsettled thing belongs nearest the input. */}
        <div aria-live="polite" className="space-y-2">
          {/* WHERE IT IS TAKING THEM (D-524). In the same announced region as the receipts
              and for the same reason: a screen change the person did not read about is one
              they cannot connect to what they asked. It stays on screen until the move
              happens — or disappears if they answer "stay", because then it is no longer
              true. */}
          {navigation !== null && <NavigationReceipt navigation={navigation} />}
          {conversation.actions.map((performed, index) => (
            // Keyed by position because an action list only ever grows within an exchange
            // and is emptied by the next question — there is no reorder for a key to
            // survive, and `object_id` is empty on an action whose object did not exist
            // when it was described.
            <ActionReceipt key={index} action={performed} session={session} realm={realm} />
          ))}
          {/* BACKGROUND JOBS this panel started (D-694). They outlive the answer, so each
              card follows its own job; anything irreversible waits for the person. */}
          {conversation.jobs.map((job) => (
            <JobCard key={job.job_id} session={session} job={job} />
          ))}
        </div>

        {/* CHARTS AND TABLES this answer drew (D-934): data drawn with the console's own
            components, each with Pin, Open and Copy. Not in the announced region: the answer
            says the figures in words, and a whole chart read aloud is noise. */}
        {conversation.charts.length > 0 && (
          <div className="space-y-3">
            {conversation.charts.map((spec, index) => (
              <ChartCard key={`${spec.chart}-${index}`} spec={spec} session={session} realm={realm} />
            ))}
          </div>
        )}

        {batch !== null && (
          <div className="border-l-2 border-brand pl-3">
            {answerNamesFill ? (
              <p className="text-xs text-ink-faint">{filledNotice(surface)}</p>
            ) : (
              // Folded: the list is a tap away for an answer that did not name the fields.
              <details className="group">
                <summary className="flex cursor-pointer list-none items-center gap-1 text-xs font-medium text-ink touch:min-h-11 [&::-webkit-details-marker]:hidden">
                  Filled {batch.labels.length} {batch.labels.length === 1 ? "field" : "fields"}
                  <ChevronDown aria-hidden className="h-3.5 w-3.5 transition-transform group-open:rotate-180" />
                </summary>
                <p className="mt-0.5 text-xs text-ink-muted">{batch.labels.join(", ")}</p>
                <p className="mt-1 text-xs text-ink-faint">{filledNotice(surface)}</p>
              </details>
            )}
            <button
              type="button"
              onClick={conversation.undo}
              className={`${SECONDARY_BUTTON} mt-2`}
            >
              <Undo2 aria-hidden className="h-4 w-4" />
              Undo
            </button>
          </div>
        )}

        {/* VERBATIM, and never summarised or truncated: this is the server's own
            disclosure sentence (D-127 G-6), and a console that paraphrases it is a
            console making its own claim about what happened to the data. */}
        {conversation.disclosure !== null && (
          <p className="flex items-start gap-1.5 text-meta text-ink-muted">
            <Info aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-faint" />
            <span>{conversation.disclosure}</span>
          </p>
        )}

        {/* WITH SOMETHING TO DO ABOUT IT. A stream that died mid-answer is
            `StreamDroppedProblem`, which is `retryable: true`, and this used to render as
            a red box with no control — leaving a person to retype the question they had
            just typed, beside an answer that had visibly been arriving a second earlier.
            `ProblemNotice` decides whether the button appears (a retryable problem, or
            anything that never reached the API at all), so passing the handler is the
            whole of it and no second rule about retryability is written here. */}
        {conversation.error != null && !wantsQuota && (
          <ProblemNotice error={conversation.error} onRetry={conversation.retry} />
        )}

        {wantsQuota && (
          <div className="space-y-2">
            {quota.error != null && (
              <ProblemNotice error={quota.error} onRetry={() => void quota.refetch()} />
            )}
            {quota.error == null && quota.data === undefined && <Skeleton rows={2} />}
            {quota.data !== undefined && (
              <div className="border-l-2 border-line pl-3">
                <p className="text-xs font-medium text-ink">
                  You have used this month&apos;s included AI help.
                </p>
                {quota.data.extra_available ? (
                  <button
                    type="button"
                    onClick={() => setBuying(true)}
                    className={`${SECONDARY_BUTTON} mt-2`}
                  >
                    Add more AI help
                  </button>
                ) : (
                  <p className="mt-1 text-xs text-ink-muted">
                    {extraUnavailableSentence(quota.data)}
                  </p>
                )}
              </div>
            )}
          </div>
        )}

      </div>
      {/* TURNS THAT ARRIVED BELOW A READER WHO SCROLLED UP — usually from another device
          (D-782). The console's one "new items" control, offered instead of moving them. */}
      <NewItemsPill
        count={unseen}
        anchor="bottom"
        label={(n, over) => `${n}${over ? "+" : ""} new ${n === 1 && !over ? "message" : "messages"}`}
        onJump={() => {
          const el = transcript.current;
          if (el !== null) el.scrollTo({ top: el.scrollHeight, behavior: reduced === true ? "auto" : "smooth" });
          stick.current = true;
          setUnseen(0);
        }}
      />
      </div>

      <form
        className="border-t border-line p-3"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
        // DROP FILES ANYWHERE ON THE ASK BOX (D-781). Only a drag that carries files is
        // taken; dragged text still lands in the textarea as it always did.
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          setDropping(true);
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDropping(false);
        }}
        onDrop={(event) => {
          if (event.dataTransfer.files.length === 0) return;
          event.preventDefault();
          setDropping(false);
          tray.add(Array.from(event.dataTransfer.files));
        }}
      >
        {/* ONE-TAP ANSWERS the screen offers for the step it is on (D-854): each sends its
            words as the person's own message, exactly as typing them would. */}
        {quickReplies.length > 0 && (
          <ul aria-label="Quick answers" className="mb-2 flex flex-wrap gap-2">
            {quickReplies.map((reply) => (
              <li key={reply}>
                <button
                  type="button"
                  disabled={conversation.asking || tray.busy}
                  onClick={() => askWith(reply)}
                  className="press rounded-full border border-line px-3 py-1.5 text-left text-meta text-ink hover:bg-ink/[0.04] disabled:cursor-not-allowed disabled:text-ink-faint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:min-h-11"
                >
                  {reply}
                </button>
              </li>
            ))}
          </ul>
        )}
        <label htmlFor={inputId} className="sr-only">
          Your question about this screen
        </label>
        <p id={keysId} className="sr-only">
          Enter sends. Shift and Enter start a new line.
        </p>
        {tray.notice && <AttachmentNotice onDismiss={tray.dismissNotice} />}
        <AttachmentTray
          items={tray.items}
          problem={tray.problem}
          onRemove={tray.remove}
          onRetry={tray.retry}
        />
        <div
          className={`rounded-card border bg-surface p-2 transition-[border-color] duration-(--duration-fast) focus-within:border-brand ${
            dropping ? "border-brand" : "border-line"
          }`}
        >
        <textarea
          id={inputId}
          rows={2}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            // Enter sends, Shift+Enter is a newline — the convention every chat surface
            // uses, and the reason the control is a textarea rather than an input.
            if (event.key === "Enter" && !event.shiftKey && !isImeComposing(event)) {
              event.preventDefault();
              // NOT WHILE AN ANSWER IS ARRIVING. The button below was already guarded on
              // `asking`; this handler was not, so a person drafting their next question
              // beside a streaming answer sent it on Enter — and `ask`'s abort path
              // DISCARDS the half answer, so the reply they were mid-way through reading
              // vanished with nothing to say it had. Returning here loses nothing: what
              // they typed stays in the box, and interrupting is now an explicit control
              // (the button below reads Stop while an answer is in flight) whose whole
              // point is that it KEEPS what arrived.
              if (conversation.asking) return;
              send();
            }
          }}
          // A PASTED PICTURE OR FILE is attached; pasted text is left to the textarea.
          onPaste={(event) => {
            const files = Array.from(event.clipboardData.files);
            if (files.length === 0) return;
            event.preventDefault();
            tray.add(files);
          }}
          enterKeyHint="send"
          placeholder={surface.fields.length > 0 ? "Ask a question, or say what to fill in" : "Ask a question"}
          // The keys are told to a screen reader only: every chat box works this way, and a
          // visible hint under it was one more line for an owner to read.
          aria-describedby={questionChars >= QUESTION_COUNT_FROM ? `${keysId} ${lengthId}` : keysId}
          aria-invalid={overBy > 0 || undefined}
          className="block w-full resize-none bg-transparent px-1 py-1 text-body text-ink placeholder:text-ink-faint focus:outline-none"
        />
        {questionChars >= QUESTION_COUNT_FROM && (
          <p
            id={lengthId}
            aria-live="polite"
            className={`px-1 pt-1 text-meta ${overBy > 0 ? "text-danger" : "text-ink-faint"}`}
          >
            {overBy > 0
              ? tooLongLine(overBy)
              : `${formatCount(questionChars)} of ${formatCount(MAX_QUESTION_CHARS)} characters`}
          </p>
        )}
        <div className="flex items-center justify-between gap-3 pt-1">
          <div className="flex min-w-0 items-center gap-1">
            <AttachButton onFiles={tray.add} disabled={conversation.asking} available={tray.available} />
            {/* The sentence beside the paperclip takes this place while files can't be attached. */}
            {tray.available !== false && tray.busy ? (
              <p className="hidden px-1 text-meta text-ink-faint sm:block">Waiting for files to finish…</p>
            ) : null}
          </div>
          {/* ONE CONTROL, TWO JOBS, and it is never disabled while an answer is arriving.
              It used to read "Asking…" and be dead, which left a person watching a long
              answer with nothing to press — so the only way out was to type over it and
              lose the reply. Stop is the honest affordance, and `stop` keeps what has
              already streamed rather than discarding it.

              `type="button"` on the Stop face, because it must not submit the form it sits
              in; the two faces are one element so the keyboard focus a person is holding
              survives the answer starting and finishing. */}
          {/* A run that said its id is stopped from its own header, above, which waits
              for the server; one Stop on screen at a time. */}
          {conversation.asking && !liveView.running ? (
            <button type="button" onClick={conversation.stop} className={SECONDARY_BUTTON}>
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!canAsk || conversation.asking}
              className={PRIMARY_BUTTON}
            >
              Ask
            </button>
          )}
        </div>
        </div>
      </form>
      </>
      )}
      {/* "YOU WILL LOSE WHAT YOU TYPED" — the one question the server could not answer.
          THROUGH `ConfirmDialog` AND NOT `window.confirm`: one way per problem, and this is
          the console's dialog for a consequence with two answers. It is not `beforeunload`
          either, which does not fire for a client-side route change and so cannot see this
          move at all.

          CANCEL IS THE SAFE ANSWER AND COMES FIRST in that component's DOM order, which is
          the property that matters here: staying loses nothing, leaving loses the work. */}
      {leaving !== null && navigation !== null && (
        <ConfirmDialog
          title={`Open ${navigation.screen}?`}
          confirmLabel={`Open ${navigation.screen}`}
          pendingLabel={`Opening ${navigation.screen}…`}
          cancelLabel="Stay here"
          pending={false}
          error={null}
          onCancel={() => {
            setLeaving(null);
            // The receipt goes with it: "Opening Credits & billing" stops being true the
            // moment they say no, and a card left standing would be the assistant claiming
            // something it did not do.
            clearNavigation();
          }}
          onConfirm={() => {
            setLeaving(null);
            onNavigate?.(navigation);
          }}
        >
          {leaving.reason}
        </ConfirmDialog>
      )}
      {buying && quota.data !== undefined && (
        <AcceptChargeDialog
          quota={quota.data}
          pending={buy.isPending}
          error={buy.error}
          onCancel={() => setBuying(false)}
          onAccept={() =>
            buy.mutate(quota.data.extra_block_inr, {
              onSuccess: () => {
                setBuying(false);
                setConfirmAtCeiling(false);
                // The question refused for want of it is what the help was bought for, and
                // the notice stands on that refusal: asking again answers one and clears the other.
                if (conversation.atCeiling) conversation.retry();
              },
            })
          }
        />
      )}
    </motion.div>
  );
}

const NO_REPLIES: readonly string[] = [];

/** Where the panel comes from: its own edge for the sheet, a short rise for the popovers. */
function enterFrom(placement: PanelPlacement, reduced: boolean) {
  if (reduced) return { opacity: 0 };
  return placement === "side"
    ? { opacity: 0, transform: "translateX(24px) translateY(0px)" }
    : { opacity: 0, transform: "translateX(0px) translateY(8px)" };
}

/** One of Pip's answers, with Pip's face beside it. The face is decorative: the panel is
 *  titled Pip, and a screen reader hears the answer without a name read before every turn. */
function PipTurn({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-start gap-2">
      <PipMark size={20} className="mt-px shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

/** One of the person's questions: their words as typed (`pre-wrap`, never formatted), and
 *  the files it carried (D-781). A stored turn keeps only the server's "[N files attached]"
 *  marker, which is shown as a count rather than as words they did not type. */
function UserTurn({ turn }: { turn: CopilotTurn }) {
  const { count, text } = splitMarker(turn.content);
  return (
    <div className="ml-auto w-fit max-w-[85%]">
      <TurnAttachments attachments={turn.attachments} count={count} />
      {text !== "" && (
        <p
          // ASKED ON ANOTHER DEVICE while this panel was open: the console's live entrance
          // (`live-enter`, 220 ms fade and 4 px drop, off under reduced motion).
          data-pip="you"
          className={`ml-auto w-fit whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink/[0.05] px-3 py-2 text-ink ${
            turn.fresh === "elsewhere" ? "live-enter" : ""
          }`}
        >
          {text}
        </p>
      )}
    </div>
  );
}
