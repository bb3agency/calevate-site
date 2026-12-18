"use client";

/**
 * One client agent's call settings (D-751, F3, F9), from the console: read as
 * the client sees it (view-as), changed through the operator's own door. The same rows as
 * the client's Call handling, so an operator on the phone with an owner sees their screen.
 */

import { useActionFeedback } from "@/components/arc/feedback";
import {
  FillerDelayRow,
  HangUpRow,
  OpeningWaitRow,
  OpeningWaitsRow,
  PauseRow,
  ReaskRow,
} from "@/components/callHandlingRows";
import { AgentVoiceRows, type VoiceRow } from "@/components/callHandlingVoiceRows";
import { GiveCallersTimeRow } from "@/components/giveCallersTimeRow";
import { Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { SettingRows } from "@/components/console/settingRow";
import { ProblemNotice, RestrictionNote, Skeleton } from "@/components/ui";
import type { useAdminAccess } from "@/app/admin/access";
import {
  callsFollow,
  inheritLabels,
  openingWaitMs,
  useAdminApplyGiveCallersTime,
  useAdminSetAgentCallHandling,
  useTenantAgentCallHandling,
} from "@/lib/api/callHandling";

import { TurnDetectionRow } from "./turnDetection";

export function CallHandlingPanel({
  tenantId,
  agentId,
  slug,
  write,
}: {
  tenantId: string;
  agentId: string;
  slug: string;
  write: ReturnType<typeof useAdminAccess>;
}) {
  const state = useTenantAgentCallHandling(slug, agentId);
  const save = useAdminSetAgentCallHandling({ tenantId, agentId, slug });
  // The row that saved shows pending and the error face on its save bar, with the refusal
  // beside it; the bar closes on success, so the success is a toast.
  const feedback = useActionFeedback(save, { errorDisplay: "inline", successToast: "Call settings saved" });
  const giveTime = useAdminApplyGiveCallersTime({ tenantId, agentId, slug });
  const giveTimeFeedback = useActionFeedback(giveTime, {
    errorDisplay: "inline",
    successToast: "Callers now get time on this agent",
  });

  if (state.isLoading)
    return (
      <Panel>
        <Skeleton rows={2} />
      </Panel>
    );
  if (state.error || !state.data) {
    return (
      <Panel>
        <ProblemNotice
          error={state.error ?? new Error("This agent's call settings could not be read just now.")}
          onRetry={() => void state.refetch()}
        />
      </Panel>
    );
  }
  const data = state.data;
  const labels = inheritLabels(data);
  const waits = callsFollow(data.bounds, "waits_for_hello");
  // One write serves every row; the others wait while one saves.
  const waiting = (field: keyof NonNullable<typeof save.variables>) =>
    save.isPending && save.variables?.[field] === undefined
      ? "Waiting for the other change to save."
      : null;
  return (
    <Section panel headingLevel={3} title="Call handling">
      <RestrictionNote reason={write.reason} />
      <SettingRows>
        <GiveCallersTimeRow
          preset={data.give_callers_time}
          canChange={write.allowed}
          status={giveTimeFeedback.status}
          error={giveTime.error}
          onApply={() => giveTime.mutate()}
        />
        <PauseRow
          idPrefix={`admin-${agentId}`}
          effective={data.turn_silence_ms_effective}
          source={data.turn_silence_source}
          own={data.turn_silence_ms}
          inheritLabel={labels.pause}
          minMs={data.bounds.turn_silence_min_ms}
          maxMs={data.bounds.turn_silence_max_ms}
          canChange={write.allowed}
          status={save.variables?.turn_silence_ms !== undefined ? feedback.status : "idle"}
          waitingFor={waiting("turn_silence_ms")}
          error={save.variables?.turn_silence_ms !== undefined ? save.error : null}
          onSave={(next, done) => save.mutate({ turn_silence_ms: next }, { onSuccess: done })}
        />
        <HangUpRow
          idPrefix={`admin-${agentId}`}
          effective={data.end_call_on_finish_effective}
          source={data.end_call_on_finish_source}
          own={data.end_call_on_finish}
          inheritLabel={labels.hangUp}
          canChange={write.allowed}
          status={save.variables?.end_call_on_finish !== undefined ? feedback.status : "idle"}
          waitingFor={waiting("end_call_on_finish")}
          error={save.variables?.end_call_on_finish !== undefined ? save.error : null}
          onSave={(next, done) => save.mutate({ end_call_on_finish: next }, { onSuccess: done })}
        />
        <OpeningWaitsRow
          on={waits && data.opening_waits_for_caller}
          canChange={write.allowed && waits}
          status={save.variables?.opening_waits_for_caller !== undefined ? feedback.status : "idle"}
          waitingFor={waiting("opening_waits_for_caller")}
          error={save.variables?.opening_waits_for_caller !== undefined ? save.error : null}
          onSave={(next, done) => save.mutate({ opening_waits_for_caller: next }, { onSuccess: done })}
          waitMs={openingWaitMs(data)}
        />
        {waits && data.opening_waits_for_caller && data.bounds.opening_wait_available && (
          <OpeningWaitRow
            idPrefix={`admin-${agentId}`}
            effective={openingWaitMs(data)}
            source={data.opening_wait_ms_source}
            own={data.opening_wait_ms}
            inheritLabel={labels.openingWait}
            minMs={data.bounds.opening_wait_min_ms}
            maxMs={data.bounds.opening_wait_max_ms}
            stepMs={data.bounds.opening_wait_step_ms}
            canChange={write.allowed}
            status={save.variables?.opening_wait_ms !== undefined ? feedback.status : "idle"}
            waitingFor={waiting("opening_wait_ms")}
            error={save.variables?.opening_wait_ms !== undefined ? save.error : null}
            onSave={(next, done) => save.mutate({ opening_wait_ms: next }, { onSuccess: done })}
          />
        )}
        {callsFollow(data.bounds, "turn_detection") && (
          <TurnDetectionRow tenantId={tenantId} agentId={agentId} write={write} />
        )}
        <AgentVoiceRows
          idPrefix={`admin-${agentId}`}
          data={data}
          canChange={write.allowed}
          onSave={(payload, done) => save.mutate(payload, { onSuccess: done })}
          error={save.error}
          status={feedback.status}
          waitingFor={(row) =>
            save.isPending && voiceRowOf(save.variables) !== row
              ? "Waiting for the other change to save."
              : null
          }
        />
        {callsFollow(data.bounds, "filler_lines") && (
          <FillerDelayRow
            idPrefix={`admin-${agentId}`}
            effective={data.thinking_delay_ms_effective}
            source={data.thinking_delay_ms_source}
            own={data.thinking_delay_ms}
            inheritLabel={labels.fillerDelay}
            minMs={data.bounds.thinking_delay_min_ms}
            maxMs={data.bounds.thinking_delay_max_ms}
            canChange={write.allowed}
            status={save.variables?.thinking_delay_ms !== undefined ? feedback.status : "idle"}
            waitingFor={waiting("thinking_delay_ms")}
            error={save.variables?.thinking_delay_ms !== undefined ? save.error : null}
            onSave={(next, done) => save.mutate({ thinking_delay_ms: next }, { onSuccess: done })}
          />
        )}
        {callsFollow(data.bounds, "reask") && (
          <ReaskRow
            idPrefix={`admin-${agentId}`}
            effective={data.reask_after_ms_effective}
            source={data.reask_after_ms_source}
            own={data.reask_after_ms}
            inheritLabel={labels.reask}
            minMs={data.bounds.reask_after_min_ms}
            maxMs={data.bounds.reask_after_max_ms}
            stepMs={data.bounds.reask_after_step_ms}
            seedMs={data.bounds.platform_reask_after_ms}
            canChange={write.allowed}
            status={save.variables?.reask_after_ms !== undefined ? feedback.status : "idle"}
            waitingFor={waiting("reask_after_ms")}
            error={save.variables?.reask_after_ms !== undefined ? save.error : null}
            onSave={(next, done) => save.mutate({ reask_after_ms: next }, { onSuccess: done })}
          />
        )}
      </SettingRows>
    </Section>
  );
}

/** Which voice row a call-handling write belongs to, or null for any other row's write. */
function voiceRowOf(payload: object | undefined): VoiceRow | null {
  if (!payload) return null;
  if ("filler_lines" in payload) return "filler";
  if ("ambience" in payload || "ambience_volume_pct" in payload) return "sound";
  const silence = ["nudge_after_seconds", "nudge_count", "nudge_phrase", "end_after_silence_seconds"];
  return silence.some((key) => Object.hasOwn(payload, key)) ? "silence" : null;
}
