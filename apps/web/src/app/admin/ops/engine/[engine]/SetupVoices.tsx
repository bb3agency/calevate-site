"use client";

import { useState } from "react";

import { HAIRLINE_LIST } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import {
  FIELD,
  FIELD_LABEL,
  ProblemNotice,
  Skeleton,
  ToggleSwitch,
  formatCount,
  formatCountOf,
} from "@/components/ui";
import { VoicePreviewButton } from "@/components/voicePreviewButton";
import { adminSession } from "@/lib/api/admin";
import {
  setupPath,
  useOfferSetupVoice,
  useRefreshSetupVoices,
  useSetupVoices,
  type SetupVoice,
  type SetupVoices as Voices,
} from "@/lib/api/engineSetup";
import type { EngineName } from "@/lib/api/engineSwitch";

/**
 * The Clear voices clients may choose on this engine, one language at a time: the whole list
 * is hundreds of voices, and the job is "a good voice for each language our agents speak".
 */
export function SetupVoices({ engine }: { engine: EngineName }) {
  const query = useSetupVoices(engine);
  const refresh = useRefreshSetupVoices(engine);
  const feedback = useActionFeedback(refresh, { errorDisplay: "inline" });
  if (query.error !== null) {
    return <ProblemNotice error={query.error} onRetry={() => void query.refetch()} />;
  }
  if (!query.data) return <Skeleton rows={4} label="Reading the voices" />;
  const empty = query.data.voices.length === 0;
  return (
    <div className="space-y-4">
      {empty ? (
        <p className="text-body text-ink-muted">Its voices have not been read yet.</p>
      ) : (
        <VoicesByLanguage engine={engine} voices={query.data} />
      )}
      <ActionButton
        variant={empty ? "primary-sm" : "secondary-sm"}
        status={feedback.status}
        pendingLabel="Reading…"
        successLabel="Up to date"
        onClick={() => feedback.run()}
      >
        {empty ? "Get its voices" : "Read the list again"}
      </ActionButton>
      {refresh.error !== null && <ProblemNotice error={refresh.error} />}
    </div>
  );
}

function speaks(voice: SetupVoice, language: string): boolean {
  return voice.language === null || voice.language === language;
}

function VoicesByLanguage({ engine, voices }: { engine: EngineName; voices: Voices }) {
  const onOffer = (tag: string) =>
    voices.voices.filter((voice) => voice.offered && speaks(voice, tag)).length;
  // The first language nobody can be answered in yet, else the first of ours.
  const [language, setLanguage] = useState(
    () =>
      (voices.languages.find(({ tag }) => onOffer(tag) === 0) ?? voices.languages[0])?.tag ?? "",
  );
  const offer = useOfferSetupVoice(engine);
  useActionFeedback(offer, { errorTitle: "The voice was not changed" });
  // One that speaks every language comes after the ones recorded for this language.
  const shown = voices.voices
    .filter((voice) => speaks(voice, language))
    .sort((a, b) => Number(a.language === null) - Number(b.language === null));
  const name = voices.languages.find(({ tag }) => tag === language)?.name ?? language;
  return (
    <div className="space-y-3">
      <label className="block max-w-xs">
        <span className={FIELD_LABEL}>Language</span>
        <select
          className={FIELD}
          value={language}
          onChange={(event) => setLanguage(event.target.value)}
        >
          {voices.languages.map(({ tag, name: label }) => {
            const on = onOffer(tag);
            return (
              <option key={tag} value={tag}>
                {label} ({on === 0 ? "none on offer" : `${formatCount(on)} on offer`})
              </option>
            );
          })}
        </select>
      </label>
      {shown.length === 0 ? (
        <p className="text-body text-ink-muted">It has no {name} voice.</p>
      ) : (
        <>
          <p className="text-meta text-ink-muted">
            {formatCountOf(shown.length, "voice")}. Clients choose from the ones switched on.
          </p>
          <ul
            aria-label={`${name} voices`}
            className={`${HAIRLINE_LIST} max-h-96 overflow-x-hidden overflow-y-auto overscroll-contain`}
          >
            {shown.map((voice) => {
              const saving = offer.isPending && offer.variables.voiceId === voice.voice_id;
              const about = [voice.gender, voice.language === null ? "speaks every language" : null]
                .filter(Boolean)
                .join(", ");
              return (
                <li key={voice.voice_id} className="flex items-center gap-3 px-1 py-2.5">
                  <ToggleSwitch
                    className="min-w-0 flex-1"
                    label={voice.label}
                    hint={about || undefined}
                    checked={saving ? offer.variables.offered : voice.offered}
                    disabled={offer.isPending}
                    onChange={(offered) => offer.mutate({ voiceId: voice.voice_id, offered })}
                  />
                  {voices.samples && (
                    <VoicePreviewButton
                      compact
                      session={adminSession()}
                      path={`${setupPath(engine, "voices/sample")}?language=${language}`}
                      voiceId={voice.voice_id}
                      label={voice.label}
                    />
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}
