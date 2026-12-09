"use client";

/**
 * THE FEEDBACK STANDARD (founder, 24 Oct 2026): every action a person starts shows
 * pending, then success or failure, ON THE CONTROL THEY PRESSED; a failure also reaches
 * the toast stack with the server's plain sentence and its error code; a reversible success
 * may offer Undo there. `tests/feedbackGuard.test.ts` fails any screen that creates a
 * mutation without passing it through `useActionFeedback`.
 *
 * Two pieces:
 *
 * - `useActionFeedback(mutation, options)` wraps a TanStack mutation. Call `run(vars)`
 *   instead of `mutate(vars)`; read `status` for the button. It raises the toasts.
 * - `ActionButton` renders `status` as idle → pending (spinner) → success (tick + short
 *   past-tense word) → back to idle, or → error (cross + "Try again", or its own label when
 *   `retryable` is false) until the next press.
 *
 * Adapted from the ideas in uiarc's `action-button`, `confirm-morph` and `action-swap`
 * (MIT, see ./LICENSE): one control that morphs through the states of its own action.
 * What is NOT carried over, and why:
 * - the width spring: every face sits in one grid cell, so the button is as wide as its
 *   widest face from the first paint and nothing around it moves;
 * - the label swap for the accessible name: the idle label stays in the DOM (transparent
 *   while another face shows) so the button keeps its name while it works, and a polite
 *   status line inside the button says "Saved" / "Could not save" for a screen reader.
 */

import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type ReactNode,
} from "react";
import type { UseMutationResult } from "@tanstack/react-query";
import { Check, LoaderCircle, RotateCcw } from "lucide-react";
import clsx from "clsx";

import { usePaperwork } from "@/components/paperwork/context";
import { ApiProblem } from "@/lib/api/client";
import { SAVED_GOES_LIVE_LATER_DETAIL, isSavedGoesLiveLater } from "@/lib/api/phoneServiceCodes";
import { PROMPT_TOO_LONG } from "@/lib/api/scriptChecks";
import { lookup } from "@/lib/lookup";
import {
  DANGER_BUTTON,
  PRIMARY_BUTTON,
  PRIMARY_BUTTON_LG,
  PRIMARY_BUTTON_SM,
  SECONDARY_BUTTON,
  REFERENCE_KINDS,
  SECONDARY_BUTTON_SM,
} from "@/components/ui";

import { TEXT_ACTION } from "@/components/console/section";

import { useToast, type ToastApi } from "./toast";

export type FeedbackStatus = "idle" | "pending" | "success" | "error";

const FALLBACK_ERROR_TITLE = "That did not go through";

/** How long the success face stays before the button returns to its label. */
export const SUCCESS_HOLD_MS = 2000;

/**
 * A toast's one line for a refusal whose server detail is written for an operator: the
 * owner reads a toast at a glance, and the measured parts stay on the script screen.
 */
const SHORT_DESCRIPTIONS: Record<string, string> = {
  [PROMPT_TOO_LONG]: "Shorten the longest steps, or ask Pip for a shorter script.",
};

/**
 * The toast fields a failure produces: the server's own words, and the support reference
 * only for a failure only we can look into (`ProblemNotice`'s rule). The machine `code` is
 * for screens to switch on and is never printed: `agent_name_taken` under "That name is
 * taken" is noise to the owner reading it.
 */
export function problemToast(error: unknown, fallbackTitle: string) {
  if (error instanceof ApiProblem) {
    return {
      title: error.title && error.title !== error.message ? error.title : fallbackTitle,
      description:
        lookup(SHORT_DESCRIPTIONS, error.code) ??
        (error.remediation ? `${error.message} ${error.remediation}` : error.message),
      code: REFERENCE_KINDS.has(error.kind) && error.traceId ? error.traceId : undefined,
    };
  }
  return {
    title: fallbackTitle,
    description:
      error instanceof Error && error.message.trim() ? error.message : "Try again in a moment.",
    code: undefined,
  };
}

export type ActionFeedbackOptions<TData, TVars> = {
  /**
   * Title of the failure toast, naming the action: "Could not save the script". Give it
   * whenever the failure is toasted; the server's own title wins when the problem has one.
   */
  errorTitle?: string;
  /**
   * `toast` (default): the failure also goes to the toast stack. `inline`: the screen shows
   * `ProblemNotice` beside the control itself (a form), so a toast would say it twice.
   * The button shows its error face either way. A function decides per failure: a screen
   * that answers one refusal with its own block (a draft too long to keep) and toasts the rest.
   */
  errorDisplay?: "toast" | "inline" | ((error: unknown) => "toast" | "inline");
  /**
   * A success toast. Leave it out when the button's own tick says enough, which is most of
   * the time; give it when the result lands somewhere the person is not looking (a row
   * moved to another tab, a message sent) or when there is an Undo to offer.
   */
  successToast?: string | ((data: TData, vars: TVars) => string | null);
  successDescription?: string | ((data: TData, vars: TVars) => string | undefined);
  /**
   * Offered in the success toast. Only where reversing is genuinely safe and the server
   * has a way to do it; never for a call placed, a message sent or money moved.
   */
  undo?: (data: TData, vars: TVars) => void;
  undoLabel?: string;
};

export type ActionFeedback<TVars> = {
  status: FeedbackStatus;
  /** Start the action (`mutation.mutate` without per-call options; either announces). */
  run: (vars: TVars) => void;
  /** The last failure, for a screen that renders it inline (`errorDisplay: "inline"`). */
  error: unknown;
  /**
   * Whether pressing again could cure the last failure (`retryCanCure`). Pass it to
   * `ActionButton`, so a refusal the server calls final never wears "Try again".
   */
  retryable: boolean;
  reset: () => void;
};

/**
 * Whether the same action, sent again, could succeed: the server says so on every problem
 * (`retryable`, true only for a dependency or transient failure); a failure that never
 * reached the server (no reply, a dropped connection) may well go through next time.
 */
export function retryCanCure(error: unknown): boolean {
  return !(error instanceof ApiProblem) || error.retryable;
}

function shouldToast(display: ActionFeedbackOptions<unknown, unknown>["errorDisplay"], error: unknown): boolean {
  return (typeof display === "function" ? display(error) : (display ?? "toast")) === "toast";
}

/**
 * A short-lived face: `success` for `SUCCESS_HOLD_MS` after `at` changes, then idle.
 * `at` is a counter or timestamp that changes once per success.
 */
function useHeldSuccess(at: number): boolean {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    if (!at) return undefined;
    setHeld(true);
    const timer = window.setTimeout(() => setHeld(false), SUCCESS_HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [at]);
  return held;
}

function raiseFailure(
  toasts: ToastApi,
  id: string,
  error: unknown,
  title: string,
  retry: () => void,
) {
  if (isSavedGoesLiveLater(error)) {
    // Not a failure: the change is kept and goes live by itself, so nothing to retry.
    toasts.toast({ id, kind: "success", title: "Saved", description: SAVED_GOES_LIVE_LATER_DETAIL });
    return;
  }
  const retryable = retryCanCure(error);
  toasts.toast({
    id,
    kind: "error",
    ...problemToast(error, title),
    action: retryable ? { label: "Try again", onClick: retry } : undefined,
  });
}

function raiseSuccess<TData, TVars>(
  toasts: ToastApi,
  id: string,
  options: ActionFeedbackOptions<TData, TVars>,
  data: TData,
  vars: TVars,
) {
  const title =
    typeof options.successToast === "function" ? options.successToast(data, vars) : options.successToast;
  if (!title) {
    // A failure toast from an earlier try of this same action is now stale.
    toasts.dismiss(id);
    return;
  }
  const description =
    typeof options.successDescription === "function"
      ? options.successDescription(data, vars)
      : options.successDescription;
  toasts.toast({
    id,
    kind: "success",
    title,
    description,
    action: options.undo
      ? { label: options.undoLabel ?? "Undo", onClick: () => options.undo?.(data, vars) }
      : undefined,
  });
}

/**
 * Watches the mutation rather than wrapping `mutate`, so the outcome is announced however
 * the screen starts it (`run`, `mutate` or `mutateAsync`, with or without per-call
 * callbacks). Each settled submission is announced once, keyed on `submittedAt`.
 */
/** One in-flight key per argument set, or null when the arguments cannot be keyed. */
function flightKey(vars: unknown): string | null {
  try {
    return JSON.stringify(vars ?? null);
  } catch {
    return null;
  }
}

/**
 * For a press that makes something and then opens it: the first press holds every later one
 * until `release` is called (on a refusal), so neither a second press in the same tick nor one
 * while the new page is opening makes a second thing. `run` above drops only an identical
 * press still in flight, and the button is pressable again the moment the write succeeds.
 */
export function useOnePress(): (press: (release: () => void) => void) => void {
  const held = useRef(false);
  return useCallback((press) => {
    if (held.current) return;
    held.current = true;
    press(() => {
      held.current = false;
    });
  }, []);
}

export function useActionFeedback<TData, TError, TVars, TContext>(
  mutation: UseMutationResult<TData, TError, TVars, TContext>,
  options: ActionFeedbackOptions<TData, TVars>,
): ActionFeedback<TVars> {
  const toasts = useToast();
  const toastId = useId();
  const optionsRef = useRef(options);
  optionsRef.current = options;
  // A refusal for paperwork (agreements, the pledge, calling numbers) opens the dialog that
  // accepts it in place and runs the action again, rather than a toast naming a screen.
  // Asked of a failure and of a `blocked` answer alike: the dial gate answers a call with one.
  const offerPaperwork = usePaperwork();
  const { mutate, mutateAsync, reset, status, submittedAt, data, error, variables } = mutation;
  const held = useHeldSuccess(status === "success" ? submittedAt : 0);

  // A submission started by `run` is announced from its own promise, which settles whether
  // or not this component is still mounted: a form or drawer that closes itself on success
  // (or is closed while it saves) unmounts before an effect could see the outcome, and its
  // toast was lost. The effect below announces only submissions `run` never started, so a
  // screen that starts one action both ways (Start through `run`, Stop through `mutate`)
  // still hears about each. A run's promise settles before the mutation's next render (the
  // query cache notifies on a zero timeout), so its entry is here before the effect looks;
  // an entry older than the submission being announced belongs to one superseded unseen.
  const settledByRun = useRef<{ vars: unknown; at: number }[]>([]);
  // The same action with the same arguments, started again before the first settles, is
  // dropped: the button disables itself only once React re-renders into pending, so two
  // presses in one tick sent a signed confirm twice and the second's "already confirmed"
  // refusal replaced the first's success. Different arguments (another row) still run.
  const inFlight = useRef(new Set<string>());
  const run = useCallback(
    (vars: TVars) => {
      const key = flightKey(vars);
      if (key !== null && inFlight.current.has(key)) return;
      if (key !== null) inFlight.current.add(key);
      mutateAsync(vars)
        .finally(() => {
          if (key !== null) inFlight.current.delete(key);
          settledByRun.current.push({ vars, at: Date.now() });
        })
        .then(
        (result) => {
          offerPaperwork(result, () => run(vars));
          raiseSuccess(toasts, toastId, optionsRef.current, result, vars);
        },
        (failure: unknown) => {
          if (offerPaperwork(failure, () => run(vars))) return;
          const current = optionsRef.current;
          if (!shouldToast(current.errorDisplay, failure)) return;
          raiseFailure(toasts, toastId, failure, current.errorTitle ?? FALLBACK_ERROR_TITLE, () => run(vars));
        },
      );
    },
    [mutateAsync, toasts, toastId, offerPaperwork],
  );

  const announced = useRef("");
  useEffect(() => {
    if (status !== "success" && status !== "error") return;
    const key = `${submittedAt}:${status}`;
    if (announced.current === key) return;
    announced.current = key;
    const byRun = settledByRun.current;
    const own = byRun.findIndex((entry) => Object.is(entry.vars, variables) && entry.at >= submittedAt);
    settledByRun.current = byRun.filter((entry, at) => at !== own && entry.at >= submittedAt);
    if (own >= 0) return;
    const current = optionsRef.current;
    const again = () => mutate(variables as TVars);
    if (status === "success") {
      offerPaperwork(data, again);
      raiseSuccess(toasts, toastId, current, data as TData, variables as TVars);
    } else if (offerPaperwork(error, again)) {
      return;
    } else if (shouldToast(current.errorDisplay, error)) {
      raiseFailure(toasts, toastId, error, current.errorTitle ?? FALLBACK_ERROR_TITLE, () => mutate(variables as TVars));
    }
  }, [status, submittedAt, data, error, variables, mutate, toasts, toastId, offerPaperwork]);

  const shown: FeedbackStatus =
    status === "pending" ? "pending" : status === "error" ? "error" : held ? "success" : "idle";
  return { status: shown, run, error, retryable: shown !== "error" || retryCanCure(error), reset };
}

/**
 * The same contract for an action that is not a TanStack mutation (copying, a download, a
 * browser permission). `action` may throw or reject; that is the failure.
 */
export function useAsyncAction<TVars = void>(
  action: (vars: TVars) => Promise<unknown> | unknown,
  options: { errorTitle?: string; errorDisplay?: "toast" | "inline"; successToast?: string },
): ActionFeedback<TVars> {
  const toasts = useToast();
  const toastId = useId();
  const [status, setStatus] = useState<FeedbackStatus>("idle");
  const [error, setError] = useState<unknown>(null);
  const [succeededAt, setSucceededAt] = useState(0);
  const held = useHeldSuccess(succeededAt);
  const actionRef = useRef(action);
  actionRef.current = action;
  const optionsRef = useRef(options);
  optionsRef.current = options;

  const run = useCallback(
    (vars: TVars) => {
      setStatus("pending");
      setError(null);
      Promise.resolve()
        .then(() => actionRef.current(vars))
        .then(
          () => {
            setStatus("success");
            setSucceededAt(Date.now());
            const title = optionsRef.current.successToast;
            if (title) toasts.toast({ id: toastId, kind: "success", title });
            else toasts.dismiss(toastId);
          },
          (failure: unknown) => {
            setStatus("error");
            setError(failure);
            if (shouldToast(optionsRef.current.errorDisplay, failure)) {
              raiseFailure(toasts, toastId, failure, optionsRef.current.errorTitle ?? FALLBACK_ERROR_TITLE, () => run(vars));
            }
          },
        );
    },
    [toasts, toastId],
  );

  const reset = useCallback(() => {
    setStatus("idle");
    setError(null);
  }, []);
  const shown: FeedbackStatus = status === "success" && !held ? "idle" : status;
  return { status: shown, run, error, retryable: shown !== "error" || retryCanCure(error), reset };
}

const VARIANT = {
  primary: PRIMARY_BUTTON,
  "primary-lg": PRIMARY_BUTTON_LG,
  "primary-sm": PRIMARY_BUTTON_SM,
  secondary: SECONDARY_BUTTON,
  "secondary-sm": SECONDARY_BUTTON_SM,
  danger: DANGER_BUTTON,
  /** A link-weight action beside a primary one ("Skip the questions and build"). */
  text: TEXT_ACTION,
} as const;

export type ActionButtonVariant = keyof typeof VARIANT;

export type ActionButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> & {
  /** The idle label: the action, as a verb ("Save changes"). Also the accessible name. */
  children: ReactNode;
  /** From `useActionFeedback(...).status` or `useAsyncAction(...).status`. */
  status?: FeedbackStatus;
  /** What the face says while it works. Default: the idle label beside a spinner. */
  pendingLabel?: ReactNode;
  /** One past-tense word or two: "Saved", "Sent", "Copied". */
  successLabel?: ReactNode;
  /** Default "Try again": the failure's words are in the toast or the inline notice. */
  errorLabel?: ReactNode;
  /**
   * From `useActionFeedback(...).retryable`. False for a refusal another press cannot cure
   * (a script too long, a rule broken): the error face then keeps the button's own label and
   * drops the retry arrow, since "Try again" on it reads as an instruction to press again.
   */
  retryable?: boolean;
  variant?: ActionButtonVariant;
  /** Why it cannot be pressed yet, in one short line; null or omitted when it can. */
  waitingFor?: ReactNode;
};

/** Only the idle face is ever in the accessibility tree; the others are pictures of state. */
function Face({ shown, children, keepName = false }: { shown: boolean; children: ReactNode; keepName?: boolean }) {
  return (
    <span
      aria-hidden={keepName ? undefined : true}
      className={clsx(
        "inline-flex min-w-0 items-center justify-center gap-2 whitespace-nowrap [grid-area:1/1] motion-safe:transition-opacity motion-safe:duration-(--duration-fast)",
        shown ? "opacity-100" : "opacity-0",
      )}
    >
      {children}
    </span>
  );
}

/** The greyed look of a button that is waiting (`waitingFor`), per variant. The button classes
 *  grey only `:disabled`, and a waiting button is not `disabled`, so it is drawn here; `!`
 *  beats their `[&:not(:disabled)]:hover` fill. */
const WAITING_LOOK: Record<ActionButtonVariant, string> = {
  primary: "cursor-not-allowed bg-ink/[0.08]! text-ink-faint!",
  "primary-lg": "cursor-not-allowed bg-ink/[0.08]! text-ink-faint!",
  "primary-sm": "cursor-not-allowed bg-ink/[0.08]! text-ink-faint!",
  secondary: "cursor-not-allowed bg-ink/[0.04]! text-ink-faint!",
  "secondary-sm": "cursor-not-allowed bg-ink/[0.04]! text-ink-faint!",
  danger: "cursor-not-allowed bg-ink/[0.08]! text-ink-faint!",
  text: "cursor-not-allowed bg-transparent! text-ink-faint!",
};

/**
 * A button that carries its own action's state.
 *
 * THE ONE CONVENTION FOR A BUTTON THAT CANNOT BE PRESSED YET (founder, 1 Nov 2026: "buttons
 * should stay greyed out and only come back to clickable once that process is done"):
 *
 * - Its own action is in flight: `status="pending"`. It shows it is working and ignores presses.
 * - Something it needs is still happening (a file being read, words being heard, a job
 *   running): `waitingFor="Waiting for your file to be read."`. It is greyed, ignores
 *   presses (a form's Enter too, since implicit submission is this button's click), and the
 *   reason is drawn as one visible line after it and tied to it by `aria-describedby`. Pass
 *   null when ready and it comes back by itself; the screen's own refresh drives that.
 * - A link styled as a button that is not open yet is this same button with `waitingFor` and
 *   no `onClick`, rendered in the link's place: an `<a>` cannot be disabled.
 *
 * Both use `aria-disabled`, never `disabled`: the control stays in the tab order, so a
 * keyboard or screen-reader user finds it and hears why it is unavailable, and focus is not
 * lost from a button the person just pressed. A natively `disabled` button is skipped by Tab
 * and its reason goes unheard (WAI-ARIA APG, "Focusability of disabled controls",
 * https://www.w3.org/WAI/ARIA/apg/practices/keyboard-interface/#focusabilityofdisabledcontrols;
 * MDN aria-disabled, which notes the press must then be blocked in script,
 * https://developer.mozilla.org/en-US/docs/Web/Accessibility/ARIA/Reference/Attributes/aria-disabled).
 * Native `disabled` is left for three narrower cases: a choice that cannot apply here (a
 * built agent's locked language), a save whose reason is already printed at the field being
 * edited ("1 character too long"), and a secondary control held for the moment the screen's
 * pressed button is working (that button carries the explanation). Never lock forever: a
 * failed dependency sets `waitingFor` back to null and shows its own way out (Remove, Try
 * again).
 */
export const ActionButton = forwardRef<HTMLButtonElement, ActionButtonProps>(function ActionButton(
  {
    children,
    status = "idle",
    pendingLabel,
    successLabel = "Done",
    errorLabel,
    retryable = true,
    variant = "primary",
    className,
    type = "button",
    disabled,
    onClick,
    waitingFor = null,
    "aria-describedby": describedBy,
    ...props
  },
  ref,
) {
  const reasonId = useId();
  const busy = status === "pending";
  const waiting = waitingFor !== null && waitingFor !== false && !busy;
  const spoken =
    status === "success"
      ? typeof successLabel === "string"
        ? successLabel
        : "Done"
      : status === "error"
        ? "Did not work"
        : "";
  return (
    <>
    <button
      ref={ref}
      type={type}
      disabled={disabled}
      aria-disabled={busy || waiting || undefined}
      aria-busy={busy || undefined}
      aria-describedby={clsx(describedBy, waiting && reasonId) || undefined}
      data-status={status}
      data-waiting={waiting || undefined}
      onClick={(event) => {
        if (busy || waiting) {
          event.preventDefault();
          return;
        }
        onClick?.(event);
      }}
      className={clsx(
        VARIANT[variant],
        "relative max-w-full justify-center",
        busy && "cursor-progress",
        waiting && WAITING_LOOK[variant],
        status === "error" && variant !== "danger" && "ring-1 ring-danger/50",
        className,
      )}
      {...props}
    >
      {/* `minmax(0, 1fr)` lets a label carrying a name (an agent's, up to 120 characters)
          truncate inside a narrow column instead of pushing the button past it. */}
      <span className="grid min-w-0 grid-cols-[minmax(0,1fr)]">
        <Face shown={status === "idle"} keepName>
          {children}
        </Face>
        <Face shown={status === "pending"}>
          <LoaderCircle aria-hidden className="h-4 w-4 motion-safe:animate-spin" />
          {pendingLabel ?? children}
        </Face>
        <Face shown={status === "success"}>
          <Check aria-hidden className="h-4 w-4" />
          {successLabel}
        </Face>
        <Face shown={status === "error"}>
          {retryable && <RotateCcw aria-hidden className="h-4 w-4" />}
          {errorLabel ?? (retryable ? "Try again" : children)}
        </Face>
      </span>
    </button>
    {waiting ? (
      <p id={reasonId} className="text-meta text-ink-muted">
        {waitingFor}
      </p>
    ) : null}
    {/* Outside the button, so the status words never join its accessible name. */}
    <span role="status" className="sr-only">
      {spoken}
    </span>
    </>
  );
});
