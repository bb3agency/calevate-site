/**
 * Ops > How agents speak, Lines callers hear (D-1119): the fixed lines agents and our own call loop say.
 *
 *   GET /v1/ops/voice-lines                    every line in every language
 *   PUT /v1/ops/voice-lines/{line}/{language}  save one, or put the shipped line back (step-up)
 *
 * Callers hear a saved line word for word, so a save carries the `X-Confirm-Action` string the
 * server names in each line's `confirmation`.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";
import { speakingKeys } from "./speaking";
import { spokenStyleKeys } from "./spokenStyle";

type Schemas = components["schemas"];

export type VoiceLines = Schemas["VoiceLinesOut"];
export type VoiceLineGroup = Schemas["VoiceLineGroupOut"];
export type VoiceLine = Schemas["VoiceLineOut"];

export const VOICE_LINES_PATH = "/v1/ops/voice-lines";

/** Not org-scoped: the lists belong to the platform. */
export const voiceLinesKey = ["admin", "ops", "voice-lines"] as const;

export function useVoiceLines(enabled = true) {
  return useQuery({
    queryKey: voiceLinesKey,
    queryFn: () => apiRequest<VoiceLines>(adminSession(), VOICE_LINES_PATH),
    enabled,
  });
}

export interface VoiceLineChange {
  line: VoiceLineGroup["line"];
  language: string;
  /** The line as the caller hears it; null puts the shipped line back. */
  text: string | null;
  /** The server's own `confirmation`, echoed back. */
  confirmation: string;
}

export function useChangeVoiceLine() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ line, language, text, confirmation }: VoiceLineChange) =>
      confirmedAdminRequest<VoiceLines>(
        `${VOICE_LINES_PATH}/${line}/${language}`,
        { method: "PUT", body: { text }, confirmAction: confirmation },
        "Changing a line callers hear word for word.",
      ),
    onSuccess: (lines) => {
      client.setQueryData(voiceLinesKey, lines);
      // A saved line is one less to check in its language's review.
      void client.invalidateQueries({ queryKey: spokenStyleKeys.all });
      void client.invalidateQueries({ queryKey: speakingKeys.all });
    },
  });
}
