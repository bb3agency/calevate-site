/**
 * Who answers a client who asks for a person (`GET /v1/help/contact`, W12.3). The number
 * and hours are console settings; `available` stays false until both are set, and the Help
 * menu then offers no "Talk to us" rather than a dead one.
 */

import { useQuery, type UseQueryResult } from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

export type SupportContact = components["schemas"]["SupportContactOut"];

export function helpContactKey(slug: string): readonly unknown[] {
  return ["help-contact", slug];
}

export function useSupportContact(session: Session, enabled = true): UseQueryResult<SupportContact> {
  return useQuery({
    queryKey: helpContactKey(session.orgSlug),
    queryFn: () => apiRequest<SupportContact>(session, "/v1/help/contact"),
    enabled,
    // A console setting, changed rarely: read once a session.
    staleTime: Infinity,
  });
}

/** `wa.me` takes the number in international form without the plus. */
export function whatsAppHref(phone: string): string {
  return `https://wa.me/${phone.replace(/^\+/, "")}`;
}
