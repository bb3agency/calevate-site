"use client";

/**
 * Whether one person agreed to be CALLED (`/v1/compliance/call-consent`), read and recorded
 * from their lead. The dial gate reads the same record on every call, after the do-not-call
 * list, which always wins. Messages are a separate permission (`messagingConsent.ts`).
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type LeadCallPermission = Schemas["LeadCallPermissionOut"];
export type RecordCallConsent = Schemas["RecordCallConsentIn"];

const PATH = "/v1/compliance/call-consent";
const key = (org: string, leadId: string) => ["lead-call-permission", org, leadId] as const;

export function useLeadCallPermission(
  session: Session,
  leadId: string,
): UseQueryResult<LeadCallPermission> {
  return useQuery({
    queryKey: key(session.orgSlug, leadId),
    queryFn: () => apiRequest<LeadCallPermission>(session, `${PATH}/leads/${encodeURIComponent(leadId)}`),
  });
}

/** Adds a record; nothing already recorded is changed. The number goes in the body, never the address. */
export function useRecordCallConsent(session: Session, leadId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: RecordCallConsent) =>
      apiRequest<Schemas["CallConsentOut"]>(session, PATH, { method: "POST", body }),
    onSuccess: () => client.invalidateQueries({ queryKey: key(session.orgSlug, leadId) }),
  });
}
