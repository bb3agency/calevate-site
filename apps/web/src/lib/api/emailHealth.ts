"use client";

/**
 * This account's addresses our email service has stopped delivering to (D-1130): a hard
 * bounce, a spam complaint, or a block after earlier failures.
 *
 *   GET  /v1/notifications/email-health        `org:read`
 *   POST /v1/notifications/email-health/retry  `org:manage`
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

export type EmailHealth = components["schemas"]["EmailHealthOut"];
export type BouncingAddress = components["schemas"]["BouncingAddressOut"];

const PATH = "/v1/notifications/email-health";

export const emailHealthKey = (org: string) => ["email-health", org] as const;

export function useEmailHealth(session: Session): UseQueryResult<EmailHealth> {
  return useQuery({
    queryKey: emailHealthKey(session.orgSlug),
    queryFn: () => apiRequest<EmailHealth>(session, PATH),
  });
}

export function useRetryEmail(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (address: string) =>
      apiRequest<EmailHealth>(session, `${PATH}/retry`, { method: "POST", body: { address } }),
    onSuccess: (health) => client.setQueryData(emailHealthKey(session.orgSlug), health),
  });
}
