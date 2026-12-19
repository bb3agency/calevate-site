/**
 * Ops > How agents speak: one language's review, one item at a time (D-1137).
 *
 *   GET  /v1/ops/speaking/{language}/review   everything to judge, real calls' words first
 *   POST /v1/ops/speaking/{language}/review   keep, change, remove or undo one item
 *   POST /v1/ops/speaking/{language}/hear     one line spoken in a voice agents use
 *   POST /v1/ops/speaking/{language}/suggest  up to three other ways to say one item
 *
 * A decision waits in the working copy, so it carries no confirmation; publishing the language
 * (`spokenStyle.usePublishSpokenStyle`) does.
 */

import { useCallback } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { adminSession } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type Review = Schemas["ReviewOut"];
export type ReviewItem = Schemas["ReviewItemOut"];
export type ReviewProgress = Schemas["ReviewProgressOut"];
export type ReviewDecision = Schemas["DecisionIn"];
export type Decided = Schemas["DecisionOut"];

export const speakingPath = (language: string) => `/v1/ops/speaking/${encodeURIComponent(language)}`;

/** Not org-scoped: the words belong to the platform. */
export const speakingKeys = {
  all: ["admin", "ops", "speaking"] as const,
  review: (language: string) => ["admin", "ops", "speaking", language] as const,
};

/** What names an item in the queue: a kind and its key. */
export const itemId = (item: Pick<ReviewItem, "kind" | "key">) => `${item.kind}:${item.key}`;

export function useReview(language: string, enabled = true) {
  return useQuery({
    queryKey: speakingKeys.review(language),
    queryFn: () => apiRequest<Review>(adminSession(), `${speakingPath(language)}/review`),
    enabled,
  });
}

/** Sends one decision. A plain function: the queue sends several in order without waiting for
 *  each, and shows what could not be saved itself. */
export function sendDecision(language: string, decision: ReviewDecision): Promise<Decided> {
  return apiRequest<Decided>(adminSession(), `${speakingPath(language)}/review`, {
    method: "POST",
    body: decision,
  });
}

/** Puts a decision's answer into the review already read, so the next item shows at once. The
 *  answer does not count calls again, so the counts already read stay. */
export function useKeepDecided(language: string) {
  const client = useQueryClient();
  return useCallback(
    (decided: Decided) => {
      const id = itemId(decided.item);
      client.setQueryData<Review>(speakingKeys.review(language), (held) =>
        held
          ? {
              ...held,
              progress: decided.progress,
              items: held.items.map((item) =>
                itemId(item) === id ? { ...decided.item, heard: item.heard } : item,
              ),
            }
          : held,
      );
    },
    [client, language],
  );
}

/** One item as the cache holds it now, which is after every decision that came back. */
export function useItemNow(language: string) {
  const client = useQueryClient();
  return useCallback(
    (id: string) =>
      client.getQueryData<Review>(speakingKeys.review(language))?.items.find((item) => itemId(item) === id),
    [client, language],
  );
}

export function useSaveWords(language: string) {
  const keep = useKeepDecided(language);
  return useMutation({
    mutationFn: (decision: ReviewDecision) => sendDecision(language, decision),
    onSuccess: keep,
  });
}

export function hearLine(language: string, text: string): Promise<Blob> {
  return apiRequest<Blob>(adminSession(), `${speakingPath(language)}/hear`, {
    method: "POST",
    body: { text },
    responseType: "blob",
  });
}

export function useSuggest(language: string) {
  return useMutation({
    mutationFn: (item: Pick<ReviewItem, "kind" | "key">) =>
      apiRequest<Schemas["SuggestionsOut"]>(adminSession(), `${speakingPath(language)}/suggest`, {
        method: "POST",
        body: { kind: item.kind, key: item.key },
      }),
  });
}
