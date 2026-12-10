import type { EngineCatalogue, EngineCatalogueModel } from "@/lib/api/engineCatalogue";

/**
 * Model names an operator may read and a client must never see (D-679): the platform default
 * and the dashboard model. A client screen handed a catalogue carrying them must print none.
 */
export const OPERATOR_MODEL_NAMES: readonly { id: string; name: string }[] = [
  { id: "gemini-2.5-flash-lite", name: "Gemini 2.5 Flash Lite" },
  { id: "gpt-4o-mini", name: "GPT-4o mini" },
];

/** The catalogue as an OPERATOR reads it, model names included. */
export function operatorEngineCatalogue(over: Partial<EngineCatalogue> = {}): EngineCatalogue {
  const models: EngineCatalogueModel[] = OPERATOR_MODEL_NAMES.map((model) => ({
    model_id: `engine-model:${model.id}`,
    label: model.name,
    call_capable: true,
    plan_allows: true,
    usable_with_studio_voice: true,
    band_disagrees: false,
    price_band: "none",
    latency_ms: null,
    offerable: true,
    reason: null,
  }));
  return {
    available: true,
    complete: true,
    choosable: true,
    studio_available: true,
    note: "2 of 2 voices can be chosen today.",
    default_model_label: "Gemini 2.5 Flash Lite",
    voices: [
      {
        voice_id: "engine:anjali",
        label: "Anjali",
        rung: "clear",
        language_note: "Speaks Telugu, Hindi and English.",
        tones: [],
        gender: null,
        languages: [],
        native_language: null,
        preview_available: false,
        is_custom: false,
        offerable: true,
        reason: null,
        standing: "offered",
      },
      {
        voice_id: "byok:meera",
        label: "Meera",
        rung: "studio",
        language_note: "Speaks English.",
        tones: [],
        gender: null,
        languages: [],
        native_language: null,
        preview_available: false,
        is_custom: false,
        offerable: true,
        reason: null,
        standing: "offered",
      },
    ],
    models,
    ...over,
  };
}
