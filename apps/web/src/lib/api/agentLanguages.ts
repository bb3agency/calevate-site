/**
 * The languages this account's agents may speak, as the server decides them (D-855): the
 * three every account is offered plus any staged language the console switched on for it,
 * ordered with the platform's default language first. Every language picker, every
 * "starts in" default and every list of languages a screen offers reads this, never a
 * fixed list, so a Tamil-first account is offered Tamil the moment the server offers it.
 *
 * The defaults a screen pre-fills are the server's too, the same rule its create path uses
 * (`agents/languages.new_agent_language`, `default_extra_languages`): the main language a new
 * agent starts in (the business profile's first, else the one most of its agents speak, else
 * the platform's), and the languages each main language also replies in. A screen never
 * re-derives them.
 *
 * The server's `name` is the label, so a picker and the copilot's confirmation card name a
 * language with one string.
 */
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { LANGUAGE_NAMES } from "@/lib/languageNames";

import type { AgentLanguage } from "./agents";
import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type AgentLanguagesOut = components["schemas"]["AgentLanguagesOut"];

export interface LanguageChoice {
  value: AgentLanguage;
  label: string;
}

export interface AgentLanguages {
  /** What a picker offers, in the server's order. */
  choices: LanguageChoice[];
  /** The same, as tags. */
  tags: AgentLanguage[];
  /** The platform's starting language (the server's first), or null until it has answered. */
  defaultTag: AgentLanguage | null;
  /** The main language a new agent of this account starts in, or null until the server has
   *  answered. */
  newAgentLanguage: AgentLanguage | null;
  /** The languages a new agent with this main language also replies in by default, after
   *  it; empty until the server has answered or for a language it did not list. */
  extraFor: (primary: string) => AgentLanguage[];
  /** Whether `choices` is the server's answer. Until then it is the three every account is
   *  offered, which is never wider than the server accepts, and a form must not take its
   *  default from it. */
  loaded: boolean;
  /** Whether the read has finished, answered or failed: a screen that must not hold its
   *  default forever waits on this, and on a failure starts from `tags` as they stand. */
  settled: boolean;
}

/** Shown while the answer loads or if it fails: the three always offered. Never a default. */
const WHILE_LOADING: readonly AgentLanguage[] = ["te-IN", "hi-IN", "en-IN"];

const NO_EXTRA = (): AgentLanguage[] => [];

export const agentLanguageKeys = {
  all: (org: string) => ["agent-languages", org] as const,
};

/** The server's list for one response, as choices. Exported for screens that already hold
 *  the response. */
export function choicesFrom(data: AgentLanguagesOut): LanguageChoice[] {
  return data.languages.map(({ tag, name }) => ({ value: tag, label: name || LANGUAGE_NAMES[tag] }));
}

/** The server's default extra languages for each main language in one response. */
export function extrasFrom(data: AgentLanguagesOut): (primary: string) => AgentLanguage[] {
  const byTag = new Map(data.languages.map((row) => [row.tag as string, row.default_extra ?? []]));
  return (primary) => [...(byTag.get(primary) ?? [])];
}

export function useAgentLanguages(session: Session): AgentLanguages {
  const query = useQuery({
    queryKey: agentLanguageKeys.all(session.orgSlug),
    queryFn: () => apiRequest<AgentLanguagesOut>(session, "/v1/agents/languages"),
    staleTime: 5 * 60_000,
  });
  const data = query.data;
  const settled = !query.isPending;
  return useMemo(() => {
    if (!data) {
      return {
        choices: WHILE_LOADING.map((value) => ({ value, label: LANGUAGE_NAMES[value] })),
        tags: [...WHILE_LOADING],
        defaultTag: null,
        newAgentLanguage: null,
        extraFor: NO_EXTRA,
        loaded: false,
        settled,
      };
    }
    const choices = choicesFrom(data);
    const tags = choices.map((c) => c.value);
    const defaultTag = tags[0] ?? null;
    return {
      choices,
      tags,
      defaultTag,
      newAgentLanguage: data.new_agent_language ?? defaultTag,
      extraFor: extrasFrom(data),
      loaded: true,
      settled,
    };
  }, [data, settled]);
}

/** The choices a language picker offers this account, in the server's order. */
export function useAgentLanguageChoices(session: Session): LanguageChoice[] {
  return useAgentLanguages(session).choices;
}

/** The language a new agent or a first-run step starts in: the server's answer for this
 *  account, else (its read failed) the first language offered. Null until the read has
 *  settled, so a form seeded once does not seed from the placeholder list. */
export function startLanguageOf(
  languages: Pick<AgentLanguages, "settled" | "newAgentLanguage" | "tags">,
): AgentLanguage | null {
  if (!languages.settled) return null;
  return languages.newAgentLanguage ?? languages.tags[0] ?? null;
}
