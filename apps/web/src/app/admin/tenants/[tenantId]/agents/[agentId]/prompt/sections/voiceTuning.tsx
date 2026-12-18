"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { NumberField } from "@/components/arc/number-field";
import { Panel } from "@/components/console/panel";
import { FIELD, FIELD_HINT, FIELD_LABEL, ProblemNotice, Skeleton } from "@/components/ui";
import type { useAdminAccess } from "@/app/admin/access";
import { callsFollow } from "@/lib/api/callHandling";
import {
  tuningNumber,
  useSetVoiceTuning,
  useVoiceTuning,
  useVoiceTuningPreview,
  type VoiceTuning,
  type VoiceTuningIn,
} from "@/lib/api/voiceTuning";

import { FoldedPanel } from "../../../../FoldedPanel";

/** One labelled control with its hint read out with it (`aria-describedby`). */
function Field({
  id,
  label,
  hint,
  wide = false,
  children,
}: {
  id: string;
  label: string;
  hint: string;
  wide?: boolean;
  children: (props: { id: string; "aria-describedby": string }) => ReactNode;
}) {
  return (
    <div className={wide ? "sm:col-span-2" : undefined}>
      <label htmlFor={id} className={FIELD_LABEL}>
        {label}
      </label>
      {children({ id, "aria-describedby": `${id}-hint` })}
      <span id={`${id}-hint`} className={FIELD_HINT}>
        {hint}
      </span>
    </div>
  );
}

function range(low: string, high: string): string {
  return `${String(tuningNumber(low))} to ${String(tuningNumber(high))}`;
}

/** The form's own copy of the settings: what the inputs hold, as typed. */
interface Draft {
  speed: number | null;
  volume: number | null;
  emotion: string;
  model: string;
  dictionaryId: string;
}

function draftOf(held: VoiceTuning): Draft {
  return {
    speed: tuningNumber(held.speed),
    volume: tuningNumber(held.volume),
    emotion: held.emotion ?? "",
    model: held.model ?? "",
    dictionaryId: held.dictionary_id ?? "",
  };
}

/** Every field stated, an empty one as null: a save sets the form exactly as shown. */
function bodyOf(draft: Draft): VoiceTuningIn {
  return {
    speed: draft.speed,
    volume: draft.volume,
    emotion: draft.emotion || null,
    model: draft.model || null,
    dictionary_id: draft.dictionaryId.trim() || null,
  };
}

/**
 * How it sounds: the agent's speed on any voice (D-884), and volume, emotion, the voice model
 * and a pronunciation dictionary for a Studio voice. The client sets speed, loudness and
 * emotion on its own screen too (D-843); the voice model and dictionary are set only here.
 *
 * "Hear it" speaks a short line with the settings as they are in the form, unsaved, on our
 * voice key (charged per character, so only on a press). "Save settings" stores them and the
 * server brings a live agent up to date before its next call.
 */
export function VoiceTuningPanel({
  tenantId,
  agentId,
  voiceId,
  write,
}: {
  tenantId: string;
  agentId: string;
  /** The agent's configured voice: a new one reads the settings afresh. */
  voiceId: string | null;
  write: ReturnType<typeof useAdminAccess>;
}) {
  const held = useVoiceTuning(tenantId, agentId, voiceId);
  const save = useSetVoiceTuning(tenantId, agentId, voiceId);
  const preview = useVoiceTuningPreview(tenantId, agentId);
  const saveFeedback = useActionFeedback(save, { errorDisplay: "inline" });
  const previewFeedback = useActionFeedback(preview, { errorDisplay: "inline" });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saved, setSaved] = useState(false);
  const [src, setSrc] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const id = useId();

  useEffect(() => {
    if (held.data) setDraft(draftOf(held.data));
  }, [held.data]);

  useEffect(() => {
    if (!preview.data) return;
    const url = URL.createObjectURL(preview.data);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [preview.data]);

  useEffect(() => {
    if (!src) return;
    // A browser that refuses autoplay leaves the controls for a press.
    const started = audio.current?.play();
    if (started) void started.catch(() => undefined);
  }, [src]);

  if (held.isLoading)
    return (
      <Panel>
        <Skeleton rows={2} />
      </Panel>
    );
  if (held.error || !held.data) {
    return (
      <Panel>
        <ProblemNotice
          error={held.error ?? new Error("This agent's voice settings could not be read just now.")}
          onRetry={() => void held.refetch()}
        />
      </Panel>
    );
  }
  const data = held.data;
  const options = data.options;
  const studio = data.studio;
  const form = draft ?? draftOf(data);
  // A Clear voice takes the speed alone (D-884); Studio settings it still holds stay unsent.
  // A field calls ignore is neither drawn nor sent, so what is held stays held.
  const loudness = callsFollow(options, "loudness");
  const emotion = callsFollow(options, "emotion");
  const body = (): VoiceTuningIn => {
    if (!studio) return { speed: form.speed };
    const { volume, emotion: feeling, ...rest } = bodyOf(form);
    return { ...rest, ...(loudness ? { volume } : {}), ...(emotion ? { emotion: feeling } : {}) };
  };
  const oldModel = form.model === options.old_model;
  const set = (patch: Partial<Draft>) => {
    setSaved(false);
    setDraft({ ...form, ...patch });
  };
  const disabled = !write.allowed;

  return (
    <FoldedPanel
      title="How it sounds"
      subtitle={Object.values(bodyOf(draftOf(data))).some((value) => value !== null) ? "Set for this agent" : "The voice as it comes"}
    >
      <div className="space-y-3">
      <p className="max-w-prose text-body text-ink-muted">
        {studio
          ? "For this agent only. Empty keeps the voice as it is. Listen before relying on a value."
          : "For this agent only. Clear voices use speed only. The next call uses it."}
      </p>
      <form
        className="grid grid-cols-1 max-w-xl gap-3 sm:grid-cols-2"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(body(), { onSuccess: () => setSaved(true) });
        }}
      >
        <NumberField
          label="Speed"
          hint={
            studio
              ? `${range(options.speed_min, options.speed_max)}; 1 is normal. A voice cloned from a long recording keeps its own.`
              : `${range(options.speed_min, options.speed_max)} in steps of ${String(tuningNumber(options.speed_step))}; 1 is normal.`
          }
          value={form.speed}
          onChange={(speed) => set({ speed })}
          optional
          step={0.05}
          largeStep={0.25}
          min={tuningNumber(options.speed_min) ?? undefined}
          max={tuningNumber(options.speed_max) ?? undefined}
          disabled={disabled}
        />
        {studio && (
          <>
            {loudness && (
              <NumberField
                label="Volume"
                hint={`${range(options.volume_min, options.volume_max)}; raise it if calls sound quiet.`}
                value={form.volume}
                onChange={(volume) => set({ volume })}
                optional
                step={0.05}
                largeStep={0.25}
                min={tuningNumber(options.volume_min) ?? undefined}
                max={tuningNumber(options.volume_max) ?? undefined}
                disabled={disabled}
              />
            )}
            {emotion && (
              <Field id={`${id}-emotion`} label="Emotion" hint="Empty lets the words decide.">
                {(props) => (
                  <select
                    {...props}
                    className={FIELD}
                    value={form.emotion}
                    disabled={disabled}
                    onChange={(event) => set({ emotion: event.target.value })}
                  >
                    <option value="">Let the words decide</option>
                    {options.emotions.map((emotion) => (
                      <option key={emotion} value={emotion}>
                        {emotion}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
            )}
            <Field
              id={`${id}-model`}
              label="Voice model"
              hint={
                oldModel
                  ? `${options.old_model} takes no speed, volume or emotion: clear them to save.`
                  : "For this agent only."
              }
            >
              {(props) => (
                <select
                  {...props}
                  className={FIELD}
                  value={form.model}
                  disabled={disabled}
                  onChange={(event) => set({ model: event.target.value })}
                >
                  <option value="">The voice key&apos;s own model</option>
                  {options.models.map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field
              id={`${id}-dictionary`}
              label="Pronunciation dictionary id"
              hint="As our voice account shows it; empty for none."
              wide
            >
              {(props) => (
                <input
                  {...props}
                  className={FIELD}
                  type="text"
                  spellCheck={false}
                  autoComplete="off"
                  maxLength={80}
                  value={form.dictionaryId}
                  disabled={disabled}
                  onChange={(event) => set({ dictionaryId: event.target.value })}
                />
              )}
            </Field>
          </>
        )}
        <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
          {studio && (
            <ActionButton
              variant="secondary-sm"
              status={previewFeedback.status}
              pendingLabel="Speaking…"
              successLabel="Playing"
              disabled={disabled}
              onClick={() => previewFeedback.run(body())}
            >
              Hear it
            </ActionButton>
          )}
          <ActionButton
            type="submit"
            variant="primary-sm"
            status={saveFeedback.status}
            pendingLabel="Saving…"
            successLabel="Saved"
            disabled={disabled}
          >
            Save settings
          </ActionButton>
          {saved && (
            <span role="status" className="text-meta text-ink-muted">
              Saved. A live agent uses them from its next call.
            </span>
          )}
        </div>
      </form>
      {src && (
        <audio ref={audio} src={src} controls className="w-full max-w-xl">
          <track kind="captions" />
        </audio>
      )}
      {preview.error && <ProblemNotice error={preview.error} />}
      {save.error && <ProblemNotice error={save.error} />}
      </div>
    </FoldedPanel>
  );
}
