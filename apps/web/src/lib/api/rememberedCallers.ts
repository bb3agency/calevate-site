/**
 * "What your agents remember" on Data rights (W7.3): the callers agents with memory on may
 * remember, read from this account's own calls, and Forget, which files the ordinary DPDP
 * erasure for that person by a call id (never a number). Clearing the voice platform's own
 * memory is not available yet, and the server says so (`engine_memory_clearable`).
 */

import { useMutation, useQuery, useQueryClient, type UseMutationResult, type UseQueryResult } from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import { dataRightsKeys } from "./dataRights";
import type { components } from "./schema";

export type RememberedCallers = components["schemas"]["RememberedCallersOut"];
export type RememberedCaller = components["schemas"]["RememberedCallerOut"];
export type ForgetCaller = components["schemas"]["ForgetCallerOut"];

const PATH = "/v1/compliance/remembered-callers";

export function rememberedCallersKey(slug: string): readonly unknown[] {
  return ["remembered-callers", slug];
}

export function useRememberedCallers(session: Session, enabled = true): UseQueryResult<RememberedCallers> {
  return useQuery({
    queryKey: rememberedCallersKey(session.orgSlug),
    queryFn: () => apiRequest<RememberedCallers>(session, PATH),
    enabled,
  });
}

export function useForgetCaller(session: Session): UseMutationResult<ForgetCaller, Error, string> {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (callId) =>
      apiRequest<ForgetCaller>(session, `${PATH}/${encodeURIComponent(callId)}/forget`, { method: "POST" }),
    // The erasure list on the same screen shows the new request.
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: rememberedCallersKey(session.orgSlug) }),
        client.invalidateQueries({ queryKey: dataRightsKeys.deletionRequests(session.orgSlug) }),
      ]),
  });
}
