"use client";

/**
 * The adoption job (D-1019) for one client: an agent published before it still holds a
 * calling set-up of its own, and the job gives that to the one line or campaign using it, or
 * retires it when nothing does. A check changes nothing; a run needs the step-up.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

export type RetirementRun = components["schemas"]["RetirementRunOut"];
export type AgentRetirement = components["schemas"]["AgentRetirementOut"];

export function retirementPath(tenantId: string): string {
  return `/v1/admin/engine-agents/tenants/${tenantId}/agent-engine-retirement`;
}

/** `engine_retirement_routes.retirement_confirmation`, bound to the client. */
export function retirementConfirmation(tenantId: string): string {
  return `retire_agent_engine_agents:${tenantId}`;
}

/** What a run would do. A mutation, not a query: each one is an audited read of the client. */
export function useCheckRetirement(tenantId: string) {
  return useMutation({
    mutationFn: () =>
      apiRequest<RetirementRun>(adminSession(), retirementPath(tenantId), {
        method: "POST",
        body: { dry_run: true },
      }),
  });
}

export function useRunRetirement(tenantId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      confirmedAdminRequest<RetirementRun>(
        retirementPath(tenantId),
        {
          method: "POST",
          body: { dry_run: false },
          confirmAction: retirementConfirmation(tenantId),
        },
        "Moving this client's agents onto their lines and campaigns.",
      ),
    // Agents, their script tests and what each is told all read from what the run moved.
    onSuccess: () => void client.invalidateQueries({ queryKey: ["admin"] }),
  });
}
