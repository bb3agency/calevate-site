"use client";

import { useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import {
  Disclosure,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatCountOf,
  formatINRExact,
  formatIST,
} from "@/components/ui";
import { Drawer } from "@/components/console/drawer";
import { useAdminAccess } from "@/app/admin/access";
import { adminSession } from "@/lib/api/admin";
import {
  trialStatusLabel,
  useEndTrial,
  useStartTrial,
  useTenantTrial,
  type TrialStatus,
} from "@/lib/api/trials";

import { CostBreakdownList } from "../CostBreakdownList";

import { EndTrialForm } from "./EndTrialForm";
import { StartTrialForm } from "./StartTrialForm";
import { TrialTestCall } from "./TrialTestCall";

/**
 * TRIAL PERIODS, on the screen an operator is already on when the question comes up.
 *
 * Since D-551 an empty wallet stops a client's agents ANSWERING as well as dialling, so "this
 * new client has no credit and their phone has gone quiet" is a wallet question whose two
 * answers are "record their payment" and "put them on a trial" (D-577).
 *
 * The state is foreground (on us until when, and what it has cost us — there is no spend
 * ceiling, so that figure is the visibility that makes the choice survivable); the forms open
 * in a drawer, where each keeps its blast radius above its button. A trial is a BILLING state
 * and nothing else: the start form says what it does NOT suspend.
 *
 * Every new account starts with the platform's new-account trial (D-853); starting one
 * here while a trial runs REPLACES it with the terms typed, counted from that moment.
 *
 * Three exclusive branches: loading is a `Skeleton`; a failed read is a `ProblemNotice` and
 * offers no control (a failed read is not "they never had one", and the difference decides
 * whether an operator opens a second trial over a live one); "never given a trial" is stated
 * only because the server answered `null`.
 */
export function TrialPanel({
  tenantId,
  clientName,
}: {
  tenantId: string;
  clientName: string;
}) {
  const trial = useTenantTrial(adminSession(), tenantId);
  const start = useStartTrial(adminSession(), tenantId);
  const end = useEndTrial(adminSession(), tenantId);
  // Each form's `WriteFailure` owns the refusal; the button carries the rest.
  const startFeedback = useActionFeedback(start, { errorDisplay: "inline" });
  const endFeedback = useActionFeedback(end, { errorDisplay: "inline" });
  // `admin:tenants`, with its own sentence: a restriction note names the control it is under.
  const write = useAdminAccess("admin:tenants", "put this client on a trial");
  // Fixed when the drawer opens, so a trial that starts inside it keeps showing its own
  // receipt rather than swapping to the end form the moment the re-read lands.
  const [mode, setMode] = useState<"start" | "end" | null>(null);

  if (trial.isLoading) {
    return (
      <Section panel headingLevel={3} title="Trial period">
        <Skeleton rows={2} />
      </Section>
    );
  }

  // An open form stays, with its receipt, whatever a later read says.
  if (trial.isError && mode === null) {
    return (
      <Section panel headingLevel={3} title="Trial period">
        <ProblemNotice error={trial.error} onRetry={() => trial.refetch()} />
        <NoticeBox
          className="mt-4"
          tone="warn"
          title="We could not read this client's trial, so none can be started here"
        >
          <p>Whether they had one is unknown. Retry the read and the control comes back.</p>
        </NoticeBox>
      </Section>
    );
  }

  const state = trial.data ?? null;
  const active = state?.active === true;

  return (
    <Section
      panel
      headingLevel={3}
      title="Trial period"
      info={
        <p>
          A client that has not paid places test calls from the shared trial number and
          nothing else until its first top-up, which ends the trial. For a client that has
          paid, a trial only means its wallet is not debited.
        </p>
      }
      action={
        <span className="flex flex-wrap gap-2">
          <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setMode("start")}>
            {active ? "Set new terms" : "Start trial"}
          </button>
          {active && (
            <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setMode("end")}>
              End trial
            </button>
          )}
        </span>
      }
    >
      <p className="text-meta text-ink-muted">
        Free days and test-call minutes, paid by us.
      </p>

      {state === null ? (
        <p className="mt-3 text-body text-ink-muted">{clientName} has never been given a trial.</p>
      ) : (
        <TrialFacts state={state} />
      )}

      <Drawer
        open={mode !== null}
        onClose={() => setMode(null)}
        title={mode === "end" ? "End this trial" : active ? "Set new trial terms" : "Start a trial"}
        description={clientName}
        width="lg"
      >
        {mode === "end" ? (
          <EndTrialForm clientName={clientName} end={end} status={endFeedback.status} write={write} />
        ) : (
          <StartTrialForm
            clientName={clientName}
            start={start}
            status={startFeedback.status}
            write={write}
            replacing={active}
          />
        )}
      </Drawer>
    </Section>
  );
}

/**
 * A test call on the trial's free minutes. `admin:tenants`, the route's own permission: hidden, not
 * disabled, from anyone else, and only while the trial runs.
 */
export function TrialCallPanel({ tenantId, clientName }: { tenantId: string; clientName: string }) {
  const trial = useTenantTrial(adminSession(), tenantId);
  const write = useAdminAccess("admin:tenants", "put this client on a trial");
  if (trial.data?.active !== true || !write.allowed) return null;
  return (
    <Section panel headingLevel={3} title="Make a test call">
      <p className="-mt-2 mb-3 text-meta text-ink-muted">
        Ring your own phone from one of {clientName}&apos;s agents, the way the client&apos;s own test call
        does.
      </p>
      <TrialTestCall tenantId={tenantId} clientName={clientName} />
    </Section>
  );
}

/** The trial as the SERVER reports it — `active` is its verdict, never `status ===
 * "active"`: the sweep that expires a row runs daily, so a row can read `active` for up
 * to a day past its end date and `TrialState.is_active` reads the clock as well. */
function TrialFacts({ state }: { state: TrialStatus }) {
  return (
    <NoticeBox
      className="mt-3"
      tone={state.active ? "ok" : "neutral"}
      title={
        state.active
          ? `On us for ${formatCountOf(state.days_remaining ?? 0, "more day", "more days")}, until ${formatIST(state.ends_at)}`
          : `Their trial ended ${state.ended_at ? formatIST(state.ended_at) : ""} (${trialStatusLabel(state.status)})`
      }
    >
      <p className="mt-1">
        {formatCountOf(state.days, "day")} from {formatIST(state.started_at)}.
        {state.ended_reason ? ` “${state.ended_reason}”` : ""}
      </p>
      <p className="mt-1">
        {state.free_minutes === null
          ? `${formatCountOf(state.minutes_used, "test-call minute")} used; this trial has no minute limit.`
          : `${formatCount(state.minutes_used)} of ${formatCountOf(state.free_minutes, "free test-call minute")} used.`}
      </p>
      {/* OUR SUPPLIER COST: there is no spend ceiling on a trial by explicit choice, so this
          figure is the visibility that makes that choice survivable. Operator-only — no
          client surface has ever shown `unit_cost_paid`. */}
      <p className="mt-2 text-meta">
        Cost to WHYB Voice so far:{" "}
        <span className="font-semibold tabular-nums">{formatINRExact(state.cost_to_us_inr)}</span>{" "}
        at our supplier rates. This figure is never shown to the client.
      </p>
      {state.cost_breakdown && (
        <Disclosure variant="inline" headingLevel={4} title="What it was spent on" className="-mb-2 mt-1">
          <CostBreakdownList breakdown={state.cost_breakdown} />
        </Disclosure>
      )}
      {state.erase_after && !state.active && (
        <p className="mt-2 text-meta">
          They did not convert, so their leads, calls and transcripts become erasable on{" "}
          {formatIST(state.erase_after)}.
        </p>
      )}
    </NoticeBox>
  );
}
