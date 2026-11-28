import type { EngineCatalogueVoice } from "@/lib/api/engineCatalogue";
import { languageName } from "@/lib/languageNames";

/**
 * THE VOICE SHELF'S FILTERS (W10.1, D-1053): by language, gender and tone, in the browser.
 *
 * The list is the operator's offer, tens of voices, already in memory for the picker, so
 * narrowing it here needs no second read. Tone and gender are the operator's tags
 * (`PATCH /v1/ops/voices/hosted/tags`); a voice nobody tagged has none and drops out of a
 * tone or gender filter rather than being guessed into one.
 */

export type ShelfTone = EngineCatalogueVoice["tones"][number];
export type ShelfGender = NonNullable<EngineCatalogueVoice["gender"]>;

export interface ShelfFilters {
  /** An agent language tag (`te-IN`), or "" for any. */
  language: string;
  gender: ShelfGender | "";
  tone: ShelfTone | "";
}

export const ANY: ShelfFilters = { language: "", gender: "", tone: "" };

/** The tones in the order the operator's vocabulary lists them. */
export const TONE_ORDER: readonly ShelfTone[] = ["calm", "warm", "energetic"];

export const TONE_LABELS: Record<ShelfTone, string> = {
  calm: "Calm",
  warm: "Warm",
  energetic: "Energetic",
};

/** The words the shelf uses for gender: how a person describes a voice they heard. */
export const GENDER_LABELS: Record<ShelfGender, string> = {
  female: "Woman",
  male: "Man",
};

/** What each filter can offer, from the voices on the shelf: nothing no voice has. */
export function shelfChoices(voices: readonly EngineCatalogueVoice[]) {
  const languages = new Set<string>();
  const genders = new Set<ShelfGender>();
  const tones = new Set<ShelfTone>();
  for (const voice of voices) {
    voice.languages.forEach((tag) => languages.add(tag));
    if (voice.gender) genders.add(voice.gender);
    voice.tones.forEach((tone) => tones.add(tone));
  }
  return {
    languages: [...languages].sort((a, b) => (languageName(a) ?? a).localeCompare(languageName(b) ?? b)),
    genders: (["female", "male"] as const).filter((g) => genders.has(g)),
    tones: TONE_ORDER.filter((t) => tones.has(t)),
  };
}

/** The language the shelf opens on: the agent's own, when some voice speaks it. */
export function openingLanguage(voices: readonly EngineCatalogueVoice[], agentLanguage: string | null): string {
  return agentLanguage && voices.some((voice) => (voice.languages as readonly string[]).includes(agentLanguage)) ? agentLanguage : "";
}

export function matchesShelf(voice: EngineCatalogueVoice, f: ShelfFilters): boolean {
  if (f.language && !(voice.languages as readonly string[]).includes(f.language)) return false;
  if (f.gender && voice.gender !== f.gender) return false;
  if (f.tone && !voice.tones.includes(f.tone)) return false;
  return true;
}

export interface ShelfGroup {
  key: "native" | "too" | "all";
  /** "Speaks Telugu natively"; null when no language is picked, so the list is one group. */
  title: string | null;
  voices: EngineCatalogueVoice[];
}

/**
 * The voices under one heading, split by whether they speak the picked language as their own
 * or as a second one. A platform voice speaks every language with one accent, so "too" is
 * where most of them sit for any language but their own.
 */
export function shelfGroups(voices: readonly EngineCatalogueVoice[], language: string): ShelfGroup[] {
  if (!language) return voices.length ? [{ key: "all", title: null, voices: [...voices] }] : [];
  const name = languageName(language) ?? language;
  const native = voices.filter((voice) => voice.native_language === language);
  const too = voices.filter((voice) => voice.native_language !== language);
  return [
    { key: "native" as const, title: `Speaks ${name} natively`, voices: native },
    { key: "too" as const, title: `Speaks ${name} too`, voices: too },
  ].filter((group) => group.voices.length > 0);
}

/** "Woman · Calm, warm": what the card says under the name; "" when nothing is tagged. */
export function shelfFacts(voice: EngineCatalogueVoice): string {
  const parts: string[] = [];
  if (voice.gender) parts.push(GENDER_LABELS[voice.gender]);
  if (voice.tones.length) {
    const words = voice.tones.map((tone) => TONE_LABELS[tone]).join(", ").toLowerCase();
    parts.push(words.charAt(0).toUpperCase() + words.slice(1));
  }
  return parts.join(" · ");
}
