"use client";

import { useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { CheckCircle2, Pause, Play, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { CHOICE_OFF, CHOICE_ON } from "@/components/console/choiceCard";
import { InfoTip } from "@/components/console/infoTip";
import { ModelLogo } from "@/components/console/modelLogo";
import { SaveBar } from "@/components/console/saveBar";
import { SegmentedControl } from "@/components/interior/segmented-control";
import { TEXT_ACTION } from "@/components/console/section";
import { ProblemNotice, Skeleton } from "@/components/ui";
import { ApiProblem } from "@/lib/api/client";
import { partBlob, useAuditionVoice } from "@/lib/api/firstWords";
import { languageName } from "@/lib/languageNames";
import {
  ANY,
  GENDER_LABELS,
  TONE_LABELS,
  matchesShelf,
  openingLanguage,
  shelfChoices,
  shelfFacts,
  shelfGroups,
  type ShelfFilters,
} from "@/lib/voiceShelf";
import { formatINRExact } from "@/lib/numberDisplay";
import { VoicePreviewButton } from "@/components/voicePreviewButton";
import { viewAsSession } from "@/lib/api/admin";
import { useAgent, useUpdateAgent, type Agent } from "@/lib/api/agents";
import { agentInForceSurcharge, agentLlmView, useOrganizationLlmDefaults } from "@/lib/api/llmModels";
import { compareRates } from "@/lib/llmRates";
import { FREE_ON_TRIAL, priceWords, useVoiceMinutePrices, type VoiceMinutePrice } from "@/lib/voiceMinutePrice";
import type { Session } from "@/lib/api/client";
import {
  clientCatalogueAudience,
  useEngineCatalogue,
  useHeldVoice,
  useTenantEngineCatalogue,
  type EngineCatalogue,
  type EngineCatalogueModel,
  type EngineCatalogueVoice,
} from "@/lib/api/engineCatalogue";
import { CLIENT_PREVIEW_PATH } from "@/lib/api/voicePreview";
import { StatusPill } from "@/components/console/statusPill";

/**
 * THE VOICE PLATFORM'S OWN VOICES, AND (FOR AN OPERATOR) ITS MODELS (D-678, D-687).
 *
 * Two pickers, each with its own save, because a voice and a model are two decisions and the
 * founder split them (11 Oct 2026): a client chooses a voice here and a model TIER on the
 * agent's Model section; only an operator sees the platform's real models (D-679).
 *
 * The voices are the ones an operator added and enabled, grouped by rung, Clear then Studio,
 * as cards, with a quiet treatment for a voice that cannot be chosen and a save bar that
 * appears only once the choice differs from the saved one.
 *
 * THE SHELF (W10.1, D-1053). The voices filter by language, gender and tone (the operator's
 * tags, `lib/voiceShelf`), and with a language picked each rung splits into the voices that
 * speak it natively and those that speak it too. It opens on the agent's own language. The
 * agent's saved voice is never filtered away, so what is in use is always on screen. A Studio
 * voice can be heard saying this agent's own opening before it is chosen (`useAuditionVoice`,
 * the first-words render); a Clear voice cannot, because the platform renders no arbitrary
 * text in its own voices, so it plays its stored sample and the shelf says so once.
 *
 * "Platform default" sends `null`, which the server refuses by name once a choice has been
 * published, because the platform keeps the last voice it was given. Where the account runs
 * on its own keys the server says `choosable: false` and both pickers lock on `choice_note`.
 */

/** The two rungs, in the order a client reads them. Names only, never a vendor (D-679). */
const RUNGS = [
  { value: "clear", label: "Clear", blurb: "Natural voices for everyday calls." },
  { value: "studio", label: "Studio", blurb: "Our most lifelike voices." },
] as const;

/** The value a radio carries for "the platform's own default". Never a catalogue id: the
 *  server bounds ids to non-whitespace, and this has a space. */
const DEFAULT = "platform default";

/** Said once under the Clear heading where Studio voices can say the opening. */
export const CLEAR_SAMPLE_NOTE = "A Clear voice plays a short sample, not your own opening.";

/** One sentence, shared with the client voice picker, because it is one promise. */
const NEXT_CALL_NOTE = "Applies from the next call. A call in progress finishes as it started.";

/** Hearing a Studio voice say this agent's opening: the client's own agent screen only. */
interface AuditionControl {
  session: Session;
  agentId: string;
}

/** What a picker needs to save one field. Absent, the list is read-only. */
interface SaveControl {
  /** Why this reader may not change it, or null when they may. */
  disabledReason: string | null;
  /** The mount's `useActionFeedback` status, drawn on the save bar. */
  status: FeedbackStatus;
  error: Error | null;
  onSave: (value: string | null, done: () => void) => void;
}

/** The first clause of a server reason, for the plain line; the whole sentence goes in an ⓘ. */
function shortReason(reason: string): string {
  const cut = reason.search(/[.;:]\s/);
  return cut > 0 ? reason.slice(0, cut) : reason.replace(/[.;:]$/, "");
}

/** The catalogue read as a picker states it: a skeleton, a refusal, or the data. */
function loadedState(catalogue: UseQueryResult<EngineCatalogue>, what: string) {
  if (catalogue.isLoading) return { node: <Skeleton rows={2} /> };
  if (catalogue.error || !catalogue.data) {
    return {
      node: (
        <ProblemNotice
          error={catalogue.error ?? new Error(`The voice platform's own ${what} did not load.`)}
          onRetry={() => void catalogue.refetch()}
        />
      ),
    };
  }
  return { data: catalogue.data };
}

/* ═══════════════════════════════════════════════════════════════════════════════════
 * VOICES
 * ═══════════════════════════════════════════════════════════════════════════════════ */

export function EngineVoiceList({
  catalogue,
  voiceId,
  modelId,
  control,
  previewSession,
  audience,
  held = null,
  price,
  surcharge = null,
  agentLanguage = null,
  audition,
}: {
  catalogue: UseQueryResult<EngineCatalogue>;
  /** The agent's main language, which the shelf opens on when a voice speaks it. */
  agentLanguage?: string | null;
  /** Present, a Studio card can say this agent's opening. */
  audition?: AuditionControl;
  /** The agent's own voice when the list does not offer it (`useHeldVoice`), shown selected. */
  held?: EngineCatalogueVoice | null;
  /** Who reads it: a client is never shown a model's name (D-679). */
  audience: "client" | "operator";
  /** The saved voice, or null for the platform default. */
  voiceId: string | null;
  /** The saved model, for the Studio rule. A client's catalogue lists no models. */
  modelId: string | null;
  control?: SaveControl;
  /** The session the preview clips are read through: the reader's own, or view-as. */
  previewSession?: Session;
  /** What a minute on each rung costs this account (`voiceMinutePrice`); absent, no price. */
  price?: (rung: "clear" | "studio") => VoiceMinutePrice;
  /** The agent's AI model surcharge a minute, when it has one: said apart, never summed. */
  surcharge?: string | null;
}) {
  const [picked, setPicked] = useState<string | null>(null);
  // Null until the reader moves a filter: the shelf then opens on the agent's language.
  const [filterPick, setFilterPick] = useState<ShelfFilters | null>(null);
  const loaded = loadedState(catalogue, "voices");
  const saved = voiceId ?? DEFAULT;
  const selected = picked ?? saved;
  const changed = selected !== saved;
  if (!loaded.data) return loaded.node;
  const data = loaded.data;
  if (!data.available) return null;
  const listed = held && !data.voices.some((entry) => entry.voice_id === held.voice_id) ? [...data.voices, held] : data.voices;
  const onOffer = listed.filter((entry) => entry.standing === "offered");
  const filters = filterPick ?? { ...ANY, language: openingLanguage(onOffer, agentLanguage) };
  const setFilter = (patch: Partial<ShelfFilters>) => setFilterPick({ ...filters, ...patch });
  // The saved voice and the agent's own off-picker voice stay whatever the filters say.
  const onShelf = (entry: EngineCatalogueVoice) =>
    entry.standing !== "offered" || entry.voice_id === voiceId || matchesShelf(entry, filters);

  const lockReason = !data.choosable ? (data.choice_note ?? null) : (control?.disabledReason ?? null);
  const locked = !control || lockReason !== null || control.status === "pending";
  // A Studio voice runs only beside a model the platform allows with it; the server refuses
  // the pair by name (`engine_model_not_with_studio_voice`) and this says so before the save.
  const savedModel = data.models.find((entry) => entry.model_id === modelId);
  // A client never reads a model name (D-679); an operator needs it to know what to change.
  const studioBlocked =
    savedModel === undefined || savedModel.usable_with_studio_voice
      ? null
      : audience === "client"
        ? "Not available with the model this agent runs on."
        : `This agent's model, ${savedModel.label}, cannot run with a Studio voice. Choose another model to use this voice.`;

  const cards = (
    <div className="space-y-6">
      <p className="text-meta text-ink-muted">
        {data.note}
        {!data.complete && " The platform's list was cut short, so some may be missing."}
      </p>
      {control && lockReason && <p className="text-meta text-ink-muted">{lockReason}</p>}
      {control?.error && <ProblemNotice error={control.error} />}
      <ShelfFilterBar voices={onOffer} filters={filters} onChange={setFilter} />
      {control && (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <ChoiceCard
            name="engine-voice"
            value={DEFAULT}
            label="Platform default"
            detail="The voice the platform picks when none is chosen."
            checked={selected === DEFAULT}
            current={saved === DEFAULT}
            disabled={locked}
            onChange={setPicked}
          />
        </div>
      )}
      {listed.length === 0 ? (
        <p className="text-body text-ink-muted">No voice is offered yet.</p>
      ) : (
        RUNGS.map((rung) => {
          // A voice off the picker is listed only while it is the one this agent holds
          // (D-880): once switched away from, a cached copy must not offer it back.
          const voices = listed.filter(
            (entry) => entry.rung === rung.value && (entry.standing === "offered" || entry.voice_id === voiceId),
          );
          if (rung.value === "studio" && !data.studio_available && voices.length === 0) return null;
          const studioClosed = rung.value === "studio" && !data.studio_available;
          // With Studio closed to the account, only the agent's own Studio voice is shown.
          const rungVoices = studioClosed ? voices.filter((entry) => entry.standing !== "offered") : voices;
          const cardVoices = rungVoices.filter(onShelf);
          const filteredOut = rungVoices.length - cardVoices.length;
          const groups = shelfGroups(cardVoices, filters.language);
          const headingId = `engine-voice-${rung.value}`;
          return (
            <div key={rung.value} role="group" aria-labelledby={headingId}>
              <h3 id={headingId} className="text-heading text-ink">
                {rung.label} voices
              </h3>
              <p className="text-meta text-ink-muted">{rung.blurb}</p>
              {price && <RungPrice price={price(rung.value)} surcharge={surcharge} />}
              {studioClosed && (
                <p className="mt-2 text-body text-ink-muted">
                  {data.studio_note ?? "Studio voices are not available on this account yet."}
                </p>
              )}
              {rung.value === "clear" && audition && cardVoices.length > 0 && (
                <p className="mt-1 text-meta text-ink-muted">{CLEAR_SAMPLE_NOTE}</p>
              )}
              {!studioClosed && rungVoices.length === 0 ? (
                <p className="mt-2 text-body text-ink-muted">No {rung.label} voice is offered yet.</p>
              ) : cardVoices.length === 0 && filteredOut > 0 ? (
                <p className="mt-2 flex flex-wrap items-baseline gap-x-2 text-body text-ink-muted">
                  No {rung.label} voice matches.
                  <button type="button" className={TEXT_ACTION} onClick={() => setFilterPick(ANY)}>
                    Show every voice
                  </button>
                </p>
              ) : cardVoices.length === 0 ? null : (
                groups.map((group) => (
                  <div key={group.key} className="mt-2">
                    {group.title && (
                      <h4 className="mb-1.5 text-meta font-medium text-ink-muted">{group.title}</h4>
                    )}
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {group.voices.map((entry) => {
                        const blocked = entry.rung === "studio" ? studioBlocked : null;
                        // The agent's own voice off the picker: shown selected, with the server's
                        // whole sentence (kept, or choose another now).
                        const ownOffPicker = entry.standing !== "offered";
                        return (
                          <ChoiceCard
                            key={entry.voice_id}
                            name="engine-voice"
                            value={control ? entry.voice_id : null}
                            label={entry.label}
                            suffix={entry.is_custom ? "made for this platform" : undefined}
                            facts={shelfFacts(entry) || undefined}
                            detail={entry.language_note}
                            price={price ? (priceWords(price(rung.value)) ?? undefined) : undefined}
                            reason={ownOffPicker ? null : entry.offerable ? blocked : entry.reason}
                            note={
                              ownOffPicker && entry.reason
                                ? { text: entry.reason, stop: entry.standing === "unavailable" }
                                : null
                            }
                            checked={selected === entry.voice_id}
                            current={saved === entry.voice_id}
                            disabled={locked || !entry.offerable || blocked !== null}
                            onChange={setPicked}
                            extra={
                              audition && entry.rung === "studio" && entry.offerable && blocked === null ? (
                                <VoiceAudition control={audition} voice={entry} />
                              ) : entry.preview_available && previewSession ? (
                                <VoicePreviewButton
                                  session={previewSession}
                                  path={CLIENT_PREVIEW_PATH}
                                  voiceId={entry.voice_id}
                                  label={entry.label}
                                  compact
                                />
                              ) : undefined
                            }
                          />
                        );
                      })}
                    </div>
                  </div>
                ))
              )}
            </div>
          );
        })
      )}
    </div>
  );

  if (!control) return cards;
  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (changed) control.onSave(selected === DEFAULT ? null : selected, () => setPicked(null));
      }}
    >
      {cards}
      {(changed || control.status === "pending") && (
        <SaveBar
          label="Use this voice"
          status={control.status}
          disabled={locked && control.status !== "pending"}
          onCancel={() => setPicked(null)}
          note={NEXT_CALL_NOTE}
        />
      )}
    </form>
  );
}

/* ═══════════════════════════════════════════════════════════════════════════════════
 * MODELS, for an operator only. A client is sent none (D-679, D-750).
 * ═══════════════════════════════════════════════════════════════════════════════════ */

/** Whether a model costs extra, in the operator's words, with the platform's own tier and
 * price for a call minute when it states them (W8). A paid one is never listed (D-750). */
export function bandLine(entry: EngineCatalogueModel): string {
  const band = entry.price_band === "none" ? "No extra charge" : "Not checked yet";
  const parts = [band];
  if (entry.platform_call_tier) {
    const currency = entry.platform_currency;
    const unit = currency == null || currency === "INR" ? "₹" : `${currency} `;
    const price =
      entry.platform_price_per_minute != null
        ? `, ${unit}${entry.platform_price_per_minute} a minute`
        : "";
    parts.push(`platform lists it as ${entry.platform_call_tier}${price}`);
  }
  if (entry.latency_ms) parts.push(`replies in about ${entry.latency_ms} ms`);
  return parts.join(" · ");
}

/** The recorded band and the platform's own tier disagree: the record needs re-checking. */
export const BAND_DISAGREES_NOTE =
  "The recorded charge band disagrees with the tier the platform lists for this model. Check it in the platform console and record it again.";

export function EngineModelList({
  catalogue,
  voiceId,
  modelId,
  control,
  bandControl,
}: {
  catalogue: UseQueryResult<EngineCatalogue>;
  /** The agent's saved voice, which decides the models it may run (Studio or Clear). */
  voiceId: string | null;
  /** The saved model, or null for the platform default. */
  modelId: string | null;
  control?: SaveControl;
  /** The per-model band control, rendered at the end of each row. */
  bandControl?: (entry: EngineCatalogueModel) => ReactNode;
}) {
  const [picked, setPicked] = useState<string | null>(null);
  const loaded = loadedState(catalogue, "models");
  const saved = modelId ?? DEFAULT;
  const selected = picked ?? saved;
  const changed = selected !== saved;
  if (!loaded.data) return loaded.node;
  const data = loaded.data;
  if (!data.available) return null;

  const lockReason = !data.choosable ? (data.choice_note ?? null) : (control?.disabledReason ?? null);
  const locked = !control || lockReason !== null || control.status === "pending";
  // On a Studio voice the platform runs only the models it allows beside our own voice key;
  // the rest are not offered at all rather than listed as refusals (founder, 11 Oct 2026).
  const studio = data.voices.find((entry) => entry.voice_id === voiceId)?.rung === "studio";
  // Calevate offers only models included in the per-minute price (D-750). The server already
  // leaves a paid model out; this keeps a stale cache from showing one.
  const free = data.models.filter((entry) => entry.price_band !== "premium");
  const models = studio ? free.filter((entry) => entry.usable_with_studio_voice) : free;
  const hidden = free.length - models.length;

  const list = (
    <div className="space-y-4">
      {control && lockReason && <p className="text-meta text-ink-muted">{lockReason}</p>}
      {control?.error && <ProblemNotice error={control.error} />}
      {studio && hidden > 0 && (
        <p className="flex items-center gap-1 text-meta text-ink-muted">
          More models are available with a Clear voice.
          <InfoTip label="Models on a Studio voice">
            <p>
              This agent speaks a Studio voice, which runs on our own voice key. The platform
              allows only {models.length} of its {free.length} models beside that key, so
              only those are listed. Choose a Clear voice to use the others.
            </p>
          </InfoTip>
        </p>
      )}
      <div role="radiogroup" aria-label="Language model" className="space-y-2">
        {control && (
          <ChoiceCard
            name="engine-model"
            value={DEFAULT}
            label="Platform default"
            detail={
              data.default_model_label
                ? `${data.default_model_label} on Clear voices. Studio voices use the platform's standard model.`
                : "The model the platform picks when none is chosen."
            }
            checked={selected === DEFAULT}
            current={saved === DEFAULT}
            disabled={locked}
            onChange={setPicked}
          />
        )}
        {models.length === 0 ? (
          <p className="text-body text-ink-muted">The platform listed no models it can run here.</p>
        ) : (
          models.map((entry) => (
            <ChoiceCard
              key={entry.model_id}
              name="engine-model"
              value={control ? entry.model_id : null}
              label={entry.label}
              icon={<ModelLogo label={entry.label} />}
              detail={bandLine(entry)}
              reason={
                entry.offerable ? (entry.band_disagrees ? BAND_DISAGREES_NOTE : null) : entry.reason
              }
              checked={selected === entry.model_id}
              current={saved === entry.model_id}
              disabled={locked || !entry.offerable}
              onChange={setPicked}
              extra={bandControl?.(entry)}
            />
          ))
        )}
      </div>
    </div>
  );

  if (!control) return list;
  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (changed) control.onSave(selected === DEFAULT ? null : selected, () => setPicked(null));
      }}
    >
      {list}
      {(changed || control.status === "pending") && (
        <SaveBar
          label="Save model"
          status={control.status}
          disabled={locked && control.status !== "pending"}
          onCancel={() => setPicked(null)}
          note={NEXT_CALL_NOTE}
        />
      )}
    </form>
  );
}

/* ═══════════════════════════════════════════════════════════════════════════════════
 * ONE OPTION
 * ═══════════════════════════════════════════════════════════════════════════════════ */

/**
 * One option as the kit's choice card: a radio when the list is a picker (`value` set), plain
 * text when it is not. `extra` (a preview button, a band control) sits OUTSIDE the label, so
 * pressing it never changes the selection. `current` marks what is saved now, which a moved
 * radio no longer shows. A reason is a plain muted line with the whole sentence behind an ⓘ.
 * A `note` is a whole sentence said in full and the card is not dimmed: it is about the
 * option the agent holds now, which the reader must read rather than skip.
 */
function ChoiceCard({
  name,
  value,
  label,
  icon,
  suffix,
  facts,
  detail,
  reason,
  note,
  checked,
  current = false,
  disabled,
  onChange,
  extra,
  price,
}: {
  name: string;
  value: string | null;
  label: string;
  icon?: ReactNode;
  suffix?: string;
  /** What the voice sounds like, as tagged: "Woman · Calm, warm". */
  facts?: string;
  detail?: string;
  /** What a minute on this option costs, in words (`priceWords`). */
  price?: string;
  reason?: string | null;
  note?: { text: string; stop: boolean } | null;
  checked: boolean;
  current?: boolean;
  disabled: boolean;
  onChange: (value: string) => void;
  extra?: ReactNode;
}) {
  const reasonText = reason ? shortReason(reason) : null;
  // The whole sentence goes behind an ⓘ only when the plain line had to leave some out.
  const reasonCut =
    reason != null && reasonText !== null && reasonText.length < reason.replace(/[.;:]\s*$/, "").length;
  const text = (
    <span className={`min-w-0 flex-1 ${reason ? "opacity-60" : ""}`}>
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        {icon}
        <span className="text-sm font-semibold text-ink">{label}</span>
        {suffix && <span className="text-xs text-ink-muted">{suffix}</span>}
        {current && (
          <StatusPill tone="ok">In use</StatusPill>
        )}
      </span>
      {facts && <span className="mt-0.5 block text-xs text-ink">{facts}</span>}
      {detail && <span className="mt-0.5 block text-xs text-ink-muted">{detail}</span>}
      {price && <span className="mt-0.5 block text-xs font-medium text-ink">{price}</span>}
      {reasonText && <span className="mt-0.5 block text-xs text-ink-muted">{reasonText}</span>}
      {note && (
        <span className={`mt-1 block text-xs ${note.stop ? "text-danger" : "text-ink-muted"}`}>{note.text}</span>
      )}
    </span>
  );
  return (
    <div
      className={`relative flex items-start gap-3 rounded-card border p-3 transition-colors ${
        checked ? CHOICE_ON : CHOICE_OFF
      }`}
    >
      {value === null ? (
        text
      ) : (
        <label
          className={`flex min-w-0 flex-1 items-start gap-3 rounded-md touch:min-h-11 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-brand-strong has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-app ${
            disabled ? "cursor-not-allowed" : "cursor-pointer"
          }`}
        >
          <input
            type="radio"
            name={name}
            value={value}
            className="sr-only"
            checked={checked}
            disabled={disabled}
            onChange={() => onChange(value)}
          />
          {checked ? (
            <CheckCircle2 aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand-strong" />
          ) : (
            <span aria-hidden className="mt-0.5 h-4 w-4 shrink-0 rounded-full border border-ink/25" />
          )}
          {text}
        </label>
      )}
      {reason && reasonCut && (
        <InfoTip label={`Why ${label} cannot be chosen`} align="end" className="-mr-1 -mt-1">
          <p>{reason}</p>
        </InfoTip>
      )}
      {extra}
    </div>
  );
}

/* ═══════════════════════════════════════════════════════════════════════════════════
 * MOUNTS
 * ═══════════════════════════════════════════════════════════════════════════════════ */

/**
 * Each mount passes its write through `useActionFeedback` with `errorDisplay: "inline"`: the
 * list draws the save bar's faces and the refusal itself (`SaveControl`). The bar closes on
 * success, so the success is a toast.
 */
function saveControl(
  save: ReturnType<typeof useUpdateAgent>,
  status: FeedbackStatus,
  disabledReason: string | null,
  field: "engine_voice_id" | "engine_model_id",
  onSaved?: () => void,
): SaveControl {
  return {
    disabledReason,
    status,
    error: save.error,
    onSave: (value, done) =>
      save.mutate({ [field]: value }, {
        onSuccess: () => {
          done();
          onSaved?.();
        },
      }),
  };
}

/** The voices, through the console's view-as session for one tenant. */
export function TenantEngineVoices({
  slug,
  agent,
  disabledReason = null,
}: {
  slug: string;
  agent?: Agent;
  disabledReason?: string | null;
}) {
  const client = useQueryClient();
  const save = useUpdateAgent(viewAsSession(slug), agent?.id ?? "");
  const feedback = useActionFeedback(save, { errorDisplay: "inline", successToast: "Voice saved" });
  // The console reads this agent from its own roster query, which the client hook's refresh
  // does not know about.
  const refreshRoster = () => void client.invalidateQueries({ queryKey: ["admin", "agents", slug] });
  const catalogue = useTenantEngineCatalogue(slug);
  const voiceId = agent?.engine_voice_id ?? null;
  const held = useHeldVoice(viewAsSession(slug), `operator:${slug}`, agent?.id, voiceId, catalogue.data);
  return (
    <EngineVoiceList
      catalogue={catalogue}
      held={held}
      voiceId={voiceId}
      modelId={agent?.engine_model_id ?? null}
      control={agent ? saveControl(save, feedback.status, disabledReason, "engine_voice_id", refreshRoster) : undefined}
      previewSession={viewAsSession(slug)}
      audience="operator"
    />
  );
}

/** The models with their makers' marks, through the console's view-as session. */
export function TenantEngineModels({
  slug,
  agent,
  disabledReason = null,
  bandControl,
}: {
  slug: string;
  agent?: Agent;
  disabledReason?: string | null;
  bandControl?: (entry: EngineCatalogueModel) => ReactNode;
}) {
  const client = useQueryClient();
  const save = useUpdateAgent(viewAsSession(slug), agent?.id ?? "");
  const feedback = useActionFeedback(save, { errorDisplay: "inline", successToast: "Model saved" });
  const refreshRoster = () => void client.invalidateQueries({ queryKey: ["admin", "agents", slug] });
  return (
    <EngineModelList
      catalogue={useTenantEngineCatalogue(slug)}
      voiceId={agent?.engine_voice_id ?? null}
      modelId={agent?.engine_model_id ?? null}
      control={agent ? saveControl(save, feedback.status, disabledReason, "engine_model_id", refreshRoster) : undefined}
      bandControl={bandControl}
    />
  );
}

/** The voices, through a client's own session. A client never sees the models (D-679). */
export function ClientEngineVoices({
  session,
  agentId,
  onSaved,
}: {
  session: Session;
  agentId: string;
  /** Runs after a voice is saved: the new-agent flow moves on to its next step. */
  onSaved?: () => void;
}) {
  const agent = useAgent(session, agentId);
  const save = useUpdateAgent(session, agentId);
  const feedback = useActionFeedback(save, { errorDisplay: "inline", successToast: "Voice saved" });
  const catalogue = useEngineCatalogue(session);
  const voiceId = agent.data?.engine_voice_id ?? null;
  const held = useHeldVoice(session, clientCatalogueAudience(session), agentId, voiceId, catalogue.data);
  const price = useVoiceMinutePrices(session);
  // The model's surcharge is asked for only when the server says this agent pays one
  // (`llm_surcharged`); the amount is the plan's, from the tier read.
  const surcharged = agent.data?.llm_surcharged === true;
  const llm = useOrganizationLlmDefaults(session, surcharged);
  const surcharge =
    agent.data && surcharged && llm.data ? agentInForceSurcharge(agentLlmView(agent.data), llm.data) : null;
  return (
    <EngineVoiceList
      catalogue={catalogue}
      held={held}
      voiceId={voiceId}
      modelId={agent.data?.engine_model_id ?? null}
      control={agent.data ? saveControl(save, feedback.status, null, "engine_voice_id", onSaved) : undefined}
      previewSession={session}
      audience="client"
      agentLanguage={agent.data?.language_primary ?? null}
      audition={{ session, agentId }}
      price={price}
      surcharge={surcharge !== null && compareRates(surcharge, "0") === "dearer" ? surcharge : null}
    />
  );
}

/**
 * The line under a rung's heading: its price a minute, said once for the rung, then the AI
 * model's own charge on a line of its own when the agent pays one. Nothing while loading.
 */
function RungPrice({ price, surcharge }: { price: VoiceMinutePrice; surcharge: string | null }) {
  const words = priceWords(price);
  if (words === null) return null;
  return (
    <div className="mt-1 text-meta">
      <p className="font-medium text-ink">
        {words.charAt(0).toUpperCase() + words.slice(1)}
        {price.kind === "from" && price.trial ? `. ${FREE_ON_TRIAL}.` : ""}
      </p>
      {surcharge !== null && price.kind !== "unknown" && (
        <p className="text-ink-muted">+ {formatINRExact(surcharge)} a minute for the AI model</p>
      )}
    </div>
  );
}

/* ═══════════════════════════════════════════════════════════════════════════════════
 * THE SHELF'S FILTERS AND THE OPENING AUDITION (W10.1)
 * ═══════════════════════════════════════════════════════════════════════════════════ */

/**
 * Language, gender and tone, each a segmented control offering only what some voice on the
 * shelf has. Nothing renders for a shelf with one voice, or a filter with one choice.
 */
function ShelfFilterBar({
  voices,
  filters,
  onChange,
}: {
  voices: readonly EngineCatalogueVoice[];
  filters: ShelfFilters;
  onChange: (patch: Partial<ShelfFilters>) => void;
}) {
  if (voices.length < 2) return null;
  const choices = shelfChoices(voices);
  const rows: ReactNode[] = [];
  if (choices.languages.length > 1) {
    rows.push(
      <SegmentedControl
        key="language"
        label="Language"
        value={filters.language}
        onValueChange={(language) => onChange({ language })}
        options={[
          { value: "", label: "Any language" },
          ...choices.languages.map((tag) => ({ value: tag, label: languageName(tag) ?? tag })),
        ]}
      />,
    );
  }
  if (choices.genders.length > 0) {
    rows.push(
      <SegmentedControl
        key="gender"
        label="Man or woman"
        value={filters.gender}
        onValueChange={(gender) => onChange({ gender: gender as ShelfFilters["gender"] })}
        options={[
          { value: "", label: "Either" },
          ...choices.genders.map((g) => ({ value: g, label: GENDER_LABELS[g] })),
        ]}
      />,
    );
  }
  if (choices.tones.length > 0) {
    rows.push(
      <SegmentedControl
        key="tone"
        label="Tone"
        value={filters.tone}
        onValueChange={(tone) => onChange({ tone: tone as ShelfFilters["tone"] })}
        options={[
          { value: "", label: "Any tone" },
          ...choices.tones.map((t) => ({ value: t, label: TONE_LABELS[t] })),
        ]}
      />,
    );
  }
  if (rows.length === 0) return null;
  return <div className="flex min-w-0 flex-wrap gap-2">{rows}</div>;
}

/**
 * "Hear your opening": this agent's first words in a Studio voice it has not chosen yet, from
 * the first-words render (`POST /v1/agents/{id}/first-words` with `voice_id`). The audio comes
 * in parts, played one after another. Only the owner may spend the day's samples; anyone else
 * is refused by the server, in its words, under the button.
 */
function VoiceAudition({ control, voice }: { control: AuditionControl; voice: EngineCatalogueVoice }) {
  const audition = useAuditionVoice(control.session, control.agentId);
  // Its refusal (the day's samples used, say) is said under the button, not in a toast.
  useActionFeedback(audition, { errorDisplay: "inline" });
  const audio = useRef<HTMLAudioElement>(null);
  const [urls, setUrls] = useState<readonly string[]>([]);
  const [at, setAt] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [finished, setFinished] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const wantsPlay = useRef(false);

  useEffect(() => () => urls.forEach((url) => URL.revokeObjectURL(url)), [urls]);
  useEffect(() => {
    const element = audio.current;
    return () => element?.pause();
  }, []);

  const playFrom = (list: readonly string[], index: number) => {
    const element = audio.current;
    const url = list[index];
    if (!element || url === undefined) return;
    setAt(index);
    setFinished(false);
    element.src = url;
    void Promise.resolve(element.play()).catch(() => {
      // The first press fetched the audio, so play() ran after the tap; a browser that lets
      // sound start only from a tap refuses it, and the next tap plays.
      setPlaying(false);
      setNotice("Ready. Tap again to listen.");
    });
  };

  useEffect(() => {
    if (wantsPlay.current && urls.length > 0) {
      wantsPlay.current = false;
      playFrom(urls, 0);
    }
  }, [urls]);

  const press = () => {
    setNotice(null);
    if (playing) {
      audio.current?.pause();
      return;
    }
    if (urls.length > 0) {
      playFrom(urls, finished ? 0 : at);
      return;
    }
    wantsPlay.current = true;
    audition.mutate(
      { voiceId: voice.voice_id },
      {
        onSuccess: (heard) => {
          if (!heard.playable) {
            wantsPlay.current = false;
            setNotice(heard.unavailable_reason ?? "It cannot be heard here.");
            return;
          }
          setUrls((heard.parts ?? []).map((part) => URL.createObjectURL(partBlob(part))));
        },
      },
    );
  };
  const problem = audition.error instanceof ApiProblem ? audition.error : null;
  const failure = audition.error
    ? problem
      ? [problem.message, problem.remediation].filter(Boolean).join(" ")
      : "It could not be played. Try again."
    : notice;
  const name = `${voice.label} saying your opening`;

  return (
    <div className="flex shrink-0 flex-col items-end gap-1">
      <ActionButton
        variant="secondary-sm"
        status={audition.isPending ? "pending" : "idle"}
        pendingLabel="Getting it ready…"
        onClick={press}
        aria-label={playing ? `Pause ${name}` : `Hear ${name}`}
      >
        {playing ? (
          <Pause aria-hidden className="h-4 w-4" />
        ) : finished ? (
          <RotateCcw aria-hidden className="h-4 w-4" />
        ) : (
          <Play aria-hidden className="h-4 w-4" />
        )}
        <span aria-hidden>{playing ? "Pause" : "Your opening"}</span>
      </ActionButton>
      {failure && (
        <p role="status" className="max-w-48 text-right text-xs text-warn">
          {failure}
        </p>
      )}
      {/* eslint-disable-next-line jsx-a11y/media-has-caption -- A sample of a voice saying
          words the owner wrote; the words are on the agent's script page. */}
      <audio
        ref={audio}
        preload="none"
        className="hidden"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          if (at < urls.length - 1) playFrom(urls, at + 1);
          else {
            setPlaying(false);
            setFinished(true);
          }
        }}
      />
    </div>
  );
}
