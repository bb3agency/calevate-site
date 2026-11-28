import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CLEAR_SAMPLE_NOTE, ClientEngineVoices } from "@/components/engineCatalogueList";
import { ENGINE_CATALOGUE_PATH, type EngineCatalogue, type EngineCatalogueVoice } from "@/lib/api/engineCatalogue";
import { useClientSession } from "@/lib/api/session";
import { ANY, matchesShelf, openingLanguage, shelfChoices, shelfFacts, shelfGroups } from "@/lib/voiceShelf";

import { agentRow } from "./fixtures/sharedReads";
import { renderClientPage } from "./harness";

/*
 * THE VOICE SHELF (W10.1, D-1053): the client filters the operator's voices by language,
 * gender and tone, sees which speak the agent's language natively and which speak it too,
 * hears a Studio voice say this agent's own opening before choosing it, and is told plainly
 * that a Clear voice plays a sample instead.
 */

const AGENT = "0192f0aa-8888-7000-8000-0000000000d4";
const AGENT_PATH = `/v1/agents/${AGENT}`;
const HEAR_PATH = `${AGENT_PATH}/first-words`;

function voice(over: Partial<EngineCatalogueVoice>): EngineCatalogueVoice {
  return {
    voice_id: "engine:x",
    label: "X",
    rung: "clear",
    is_custom: false,
    language_note: "Speaks the agent's language.",
    preview_available: false,
    tones: [],
    gender: null,
    languages: ["te-IN", "hi-IN", "en-IN"],
    native_language: null,
    offerable: true,
    reason: null,
    standing: "offered",
    ...over,
  };
}

const ANJALI = voice({ voice_id: "engine:anjali", label: "Anjali", native_language: "te-IN", gender: "female", tones: ["warm"] });
const KIRAN = voice({ voice_id: "engine:kiran", label: "Kiran", native_language: "hi-IN", gender: "male", tones: ["calm"] });
const RAVI = voice({ voice_id: "engine:ravi", label: "Ravi", native_language: "en-IN" });
const MEERA = voice({
  voice_id: "byok:meera",
  label: "Meera",
  rung: "studio",
  languages: ["te-IN"],
  native_language: "te-IN",
  gender: "female",
  tones: ["calm", "warm"],
});

const CATALOGUE: EngineCatalogue = {
  available: true,
  complete: true,
  choosable: true,
  studio_available: true,
  note: "4 of 4 voices can be chosen today.",
  voices: [ANJALI, KIRAN, RAVI, MEERA],
  models: [],
};

function Shelf() {
  return <ClientEngineVoices session={useClientSession()} agentId={AGENT} />;
}

describe("the shelf's rules", () => {
  it("offers only what some voice has", () => {
    const choices = shelfChoices([ANJALI, KIRAN, RAVI]);
    expect(choices.genders).toEqual(["female", "male"]);
    expect(choices.tones).toEqual(["calm", "warm"]);
    expect(choices.languages).toEqual(["en-IN", "hi-IN", "te-IN"]);
  });

  it("opens on the agent's language only when a voice speaks it", () => {
    expect(openingLanguage([MEERA], "te-IN")).toBe("te-IN");
    expect(openingLanguage([MEERA], "hi-IN")).toBe("");
    expect(openingLanguage([MEERA], null)).toBe("");
  });

  it("never guesses a tag onto a voice nobody tagged", () => {
    expect(matchesShelf(RAVI, { ...ANY, tone: "calm" })).toBe(false);
    expect(matchesShelf(RAVI, { ...ANY, gender: "male" })).toBe(false);
    expect(matchesShelf(RAVI, ANY)).toBe(true);
  });

  it("splits a language into native and second-language speakers, natives first", () => {
    const groups = shelfGroups([KIRAN, ANJALI, RAVI], "te-IN");
    expect(groups.map((g) => g.title)).toEqual(["Speaks Telugu natively", "Speaks Telugu too"]);
    expect(groups[0]!.voices.map((v) => v.label)).toEqual(["Anjali"]);
    expect(groups[1]!.voices.map((v) => v.label)).toEqual(["Kiran", "Ravi"]);
    expect(shelfGroups([KIRAN], "")).toEqual([{ key: "all", title: null, voices: [KIRAN] }]);
  });

  it("says a voice's tags as a person would", () => {
    expect(shelfFacts(MEERA)).toBe("Woman · Calm, warm");
    expect(shelfFacts(RAVI)).toBe("");
  });
});

describe("the shelf on the agent's Voice section", () => {
  const play = vi.fn(() => Promise.resolve());

  beforeEach(() => {
    Object.defineProperty(HTMLMediaElement.prototype, "play", { configurable: true, value: play });
    Object.defineProperty(HTMLMediaElement.prototype, "pause", { configurable: true, value: vi.fn() });
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:part"), revokeObjectURL: vi.fn() });
    play.mockClear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("opens on the agent's language, natives first, and filters by tone and gender", async () => {
    await renderClientPage(<Shelf />, {
      [ENGINE_CATALOGUE_PATH]: CATALOGUE,
      [`GET ${AGENT_PATH}`]: agentRow({ id: AGENT, language_primary: "te-IN", engine_voice_id: "engine:ravi" }),
    });
    const clear = await screen.findByRole("group", { name: "Clear voices" });
    expect(within(clear).getByText("Speaks Telugu natively")).toBeTruthy();
    expect(within(clear).getByText("Speaks Telugu too")).toBeTruthy();
    expect(within(clear).getByText(CLEAR_SAMPLE_NOTE)).toBeTruthy();

    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Tone" })).getByRole("radio", { name: "Calm" }));
    await waitFor(() => expect(within(clear).queryByRole("radio", { name: /Anjali/ })).toBeNull());
    expect(within(clear).getByRole("radio", { name: /Kiran/ })).toBeTruthy();
    // The voice in use is never filtered away.
    expect(within(clear).getByRole("radio", { name: /Ravi/ })).toBeTruthy();

    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Man or woman" })).getByRole("radio", { name: "Woman" }));
    await waitFor(() => expect(within(clear).queryByRole("radio", { name: /Kiran/ })).toBeNull());
    expect(within(screen.getByRole("group", { name: "Studio voices" })).getByRole("radio", { name: /Meera/ })).toBeTruthy();
  });

  it("says when nothing on a rung matches, and puts every voice back on one tap", async () => {
    await renderClientPage(<Shelf />, {
      [ENGINE_CATALOGUE_PATH]: { ...CATALOGUE, voices: [ANJALI, MEERA] },
      [`GET ${AGENT_PATH}`]: agentRow({ id: AGENT, language_primary: "te-IN", engine_voice_id: null }),
    });
    await screen.findByRole("group", { name: "Clear voices" });
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Tone" })).getByRole("radio", { name: "Calm" }));
    await screen.findByText("No Clear voice matches.");
    fireEvent.click(screen.getByRole("button", { name: "Show every voice" }));
    await screen.findByRole("radio", { name: /Anjali/ });
  });

  it("speaks the agent's opening in a Studio voice it has not chosen, and saves nothing", async () => {
    const { calls } = await renderClientPage(<Shelf />, {
      [ENGINE_CATALOGUE_PATH]: CATALOGUE,
      [`GET ${AGENT_PATH}`]: agentRow({ id: AGENT, language_primary: "te-IN", engine_voice_id: "engine:anjali" }),
      [`POST ${HEAR_PATH}`]: {
        text: "Namaskaram.",
        language: "te-IN",
        playable: true,
        unavailable_rule: null,
        unavailable_reason: null,
        parts: [{ text: "Namaskaram.", content_type: "audio/mpeg", audio: btoa("a") }],
      },
    });
    const button = await screen.findByRole("button", { name: "Hear Meera saying your opening" });
    // Clear voices have no opening to hear.
    expect(screen.queryByRole("button", { name: /Anjali saying your opening/ })).toBeNull();
    await act(async () => {
      fireEvent.click(button);
    });
    await waitFor(() => expect(play).toHaveBeenCalled());
    const heard = calls.find((c) => c.path === HEAR_PATH && c.method === "POST")!;
    expect(JSON.parse(heard.body!)).toEqual({ voice_id: "byok:meera" });
    expect(calls.some((c) => c.path === AGENT_PATH && c.method === "PATCH")).toBe(false);
  });

  it("says the server's reason when the opening cannot be heard", async () => {
    await renderClientPage(<Shelf />, {
      [ENGINE_CATALOGUE_PATH]: CATALOGUE,
      [`GET ${AGENT_PATH}`]: agentRow({ id: AGENT, language_primary: "te-IN" }),
      [`POST ${HEAR_PATH}`]: {
        text: null,
        language: "te-IN",
        playable: false,
        unavailable_rule: "first_words_not_written",
        unavailable_reason: "It has nothing to say yet. Its script is still being written.",
        parts: [],
      },
    });
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Hear Meera saying your opening" }));
    });
    await screen.findByText("It has nothing to say yet. Its script is still being written.");
    expect(play).not.toHaveBeenCalled();
  });
});
