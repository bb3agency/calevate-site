"use client";

/**
 * Each agent's own call outcomes (D-836): how a call can end for this business, and how far
 * each moves the lead. Read with `/v1/call-outcomes`; one agent's list is replaced with
 * `PUT /v1/agents/{id}/call-outcomes`. The AI draft is queued by the server, once per agent.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import { untilRefused } from "./queryRetry";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type CallOutcomes = Schemas["CallOutcomesOut"];
export type CallOutcomesAgent = Schemas["CallOutcomesAgentOut"];
export type CallOutcome = Schemas["CallOutcomeOut"];
export type CallOutcomeIn = Schemas["CallOutcomeIn"];
export type LeadMove = CallOutcome["lead_status"];

export const callOutcomesKeys = {
  client: (org: string) => ["call-outcomes", org] as const,
};

/** While an agent's draft is being written the screen asks again on this interval. */
const DRAFT_POLL_MS = 4000;

function drafting(data: CallOutcomes | undefined): boolean {
  return Boolean(data?.agents.some((a) => a.draft === "queued" || a.draft === "running"));
}

export function useCallOutcomes(session: Session): UseQueryResult<CallOutcomes> {
  return useQuery({
    queryKey: callOutcomesKeys.client(session.orgSlug),
    queryFn: () => apiRequest<CallOutcomes>(session, "/v1/call-outcomes"),
    refetchInterval: untilRefused((query) => (drafting(query.state.data) ? DRAFT_POLL_MS : false)),
  });
}

/** One agent's whole list, with the `digest` of the list the editor was showing: a list changed
 *  since is refused (`CALL_OUTCOMES_CHANGED`) rather than written over. */
export type SaveCallOutcomes = UseMutationResult<
  CallOutcomesAgent,
  Error,
  { agentId: string; outcomes: CallOutcomeIn[]; expectedDigest: string }
>;

/** The 409 a save gets when somebody else changed the list meanwhile. */
export const CALL_OUTCOMES_CHANGED = "call_outcomes_changed_elsewhere";

export function useSaveCallOutcomes(
  session: Session,
): SaveCallOutcomes {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ agentId, outcomes, expectedDigest }) =>
      apiRequest<CallOutcomesAgent>(
        session,
        `/v1/agents/${encodeURIComponent(agentId)}/call-outcomes`,
        { method: "PUT", body: { outcomes, expected_digest: expectedDigest } },
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: callOutcomesKeys.client(session.orgSlug) }),
  });
}

/**
 * "Write them for me": `POST /v1/agents/{id}/call-outcomes/draft` queues the AI draft again for
 * an agent whose draft never ran, could not be written or was skipped. The list is then polled
 * like any draft being written.
 */
export function useDraftCallOutcomes(
  session: Session,
): UseMutationResult<CallOutcomesAgent, Error, { agentId: string }> {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ agentId }) =>
      apiRequest<CallOutcomesAgent>(
        session,
        `/v1/agents/${encodeURIComponent(agentId)}/call-outcomes/draft`,
        { method: "POST" },
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: callOutcomesKeys.client(session.orgSlug) }),
  });
}
