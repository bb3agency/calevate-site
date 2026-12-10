"use client";

/**
 * The go-live guide after the first payment (D-859): `/v1/go-live`.
 *
 * The server holds where the owner stands: the business check, the number and whether any
 * agent is taking calls. A step that waits on people or the phone network is polled, so the
 * checklist moves on by itself; nothing on the screen is timed for effect.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import { untilRefused } from "./queryRetry";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type GoLive = Schemas["GoLiveOut"];
export type GoLiveStep = GoLive["current"];

export const GO_LIVE_PATH = "/v1/go-live";

/** A business check or a number approval is done by people or the phone network: minutes. */
const REVIEW_POLL_MS = 20_000;

export function goLiveKey(slug: string) {
  return ["go-live", slug] as const;
}

/** How often to read the guide again: while a check or the number is with someone else. */
export function pollMs(guide: GoLive | undefined): number | false {
  // An account owed no guide (it has not paid) has nothing to wait on; nor does a finished one.
  if (guide === undefined || guide.owed_at === null || (guide.finished_at ?? null) !== null) return false;
  if (guide.verify === "in_review" || guide.number === "being_got") return REVIEW_POLL_MS;
  return false;
}

export function useGoLive(session: Session, enabled = true): UseQueryResult<GoLive> {
  return useQuery({
    queryKey: goLiveKey(session.orgSlug),
    queryFn: () => apiRequest<GoLive>(session, GO_LIVE_PATH),
    enabled,
    refetchInterval: untilRefused((query) => pollMs(query.state.data)),
  });
}

function useGoLiveMark(session: Session, marker: "finish" | "dismiss") {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => apiRequest<GoLive>(session, `${GO_LIVE_PATH}/${marker}`, { method: "POST" }),
    onSuccess: (next) => client.setQueryData(goLiveKey(session.orgSlug), next),
  });
}

export function useFinishGoLive(session: Session) {
  return useGoLiveMark(session, "finish");
}

export function useDismissGoLive(session: Session) {
  return useGoLiveMark(session, "dismiss");
}
