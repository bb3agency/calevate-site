"use client";

/**
 * Our call loop on Pipecat Cloud (admin only, `ops:manage`).
 *
 *   GET    /v1/ops/pipecat-cloud                         where it runs; agent, calls, secret set, cost
 *   GET    /v1/ops/pipecat-cloud/account                 one-time organisation checks
 *   PUT    /v1/ops/pipecat-cloud/account/default-region  step-up `pipecat_cloud_default_region`
 *   POST   /v1/ops/pipecat-cloud/agent                   step-up `pipecat_cloud_create_agent`
 *   PUT    /v1/ops/pipecat-cloud/scaling                 step-up `pipecat_cloud_scaling`
 *   GET    /v1/ops/pipecat-cloud/logs                    masked log lines
 *   GET    /v1/ops/pipecat-cloud/sessions/{id}           one session
 *   DELETE /v1/ops/pipecat-cloud/sessions/{id}           step-up `stop_pipecat_session:<id>`
 *   POST   /v1/ops/pipecat-cloud/secrets/sync            step-up `pipecat_cloud_secret_sync`
 *
 * Every write is audited by the server. While the loop runs on our own server only the first
 * answers, and it asks Pipecat Cloud nothing.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

export type PipecatCloudOverview = components["schemas"]["PipecatCloudOverviewOut"];
export type PipecatCloudAccount = components["schemas"]["PipecatCloudAccountOut"];
export type PipecatCloudAgent = components["schemas"]["PipecatCloudAgentOut"];
export type PipecatCloudSession = components["schemas"]["PipecatCloudSessionOut"];
export type PipecatCloudLogs = components["schemas"]["PipecatCloudLogsOut"];
export type PipecatCloudScaling = components["schemas"]["PipecatCloudScalingIn"];
export type PipecatCloudCreateAgent = components["schemas"]["PipecatCloudCreateAgentIn"];

export const PIPECAT_CLOUD_PATH = "/v1/ops/pipecat-cloud";
const KEY = ["admin", "ops", "pipecat-cloud"] as const;

/** The step-up strings, copied verbatim from the routes that check them. */
export const SCALING_CONFIRMATION = "pipecat_cloud_scaling";
export const DEFAULT_REGION_CONFIRMATION = "pipecat_cloud_default_region";
export const CREATE_AGENT_CONFIRMATION = "pipecat_cloud_create_agent";
export const SECRET_SYNC_CONFIRMATION = "pipecat_cloud_secret_sync";
export function stopSessionConfirmation(sessionId: string): string {
  return `stop_pipecat_session:${sessionId}`;
}

export function usePipecatCloud(enabled: boolean): UseQueryResult<PipecatCloudOverview> {
  return useQuery({
    queryKey: KEY,
    queryFn: () => apiRequest<PipecatCloudOverview>(adminSession(), PIPECAT_CLOUD_PATH),
    enabled,
  });
}

export function usePipecatCloudAccount(enabled: boolean): UseQueryResult<PipecatCloudAccount> {
  return useQuery({
    queryKey: [...KEY, "account"],
    queryFn: () =>
      apiRequest<PipecatCloudAccount>(adminSession(), `${PIPECAT_CLOUD_PATH}/account`),
    enabled,
  });
}

export function usePipecatCloudLogs(
  enabled: boolean,
  find: string,
): UseQueryResult<PipecatCloudLogs> {
  return useQuery({
    queryKey: [...KEY, "logs", find],
    queryFn: () =>
      apiRequest<PipecatCloudLogs>(adminSession(), `${PIPECAT_CLOUD_PATH}/logs?limit=50${find ? `&query=${encodeURIComponent(find)}` : ""}`),
    enabled,
  });
}

export function usePipecatCloudSession(
  sessionId: string | null,
): UseQueryResult<PipecatCloudSession> {
  return useQuery({
    queryKey: [...KEY, "session", sessionId],
    queryFn: () =>
      apiRequest<PipecatCloudSession>(
        adminSession(),
        `${PIPECAT_CLOUD_PATH}/sessions/${sessionId}`,
      ),
    enabled: sessionId !== null,
  });
}

export function useSetPipecatCloudScaling() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (scaling: PipecatCloudScaling) =>
      confirmedAdminRequest<PipecatCloudAgent>(
        `${PIPECAT_CLOUD_PATH}/scaling`,
        { method: "PUT", body: scaling, confirmAction: SCALING_CONFIRMATION },
        "Changing how many call-loop instances Pipecat Cloud keeps warm and runs at most.",
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}

export function useCreatePipecatCloudAgent() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (made: PipecatCloudCreateAgent) =>
      confirmedAdminRequest<PipecatCloudAgent>(
        `${PIPECAT_CLOUD_PATH}/agent`,
        { method: "POST", body: made, confirmAction: CREATE_AGENT_CONFIRMATION },
        "Creating the call loop's agent on Pipecat Cloud from a build.",
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}

export function useSetPipecatCloudDefaultRegion() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      confirmedAdminRequest<PipecatCloudAccount>(
        `${PIPECAT_CLOUD_PATH}/account/default-region`,
        { method: "PUT", confirmAction: DEFAULT_REGION_CONFIRMATION },
        "Making the call loop's region the Pipecat Cloud organisation's default.",
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, "account"] }),
  });
}

export function useStopPipecatCloudSession() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) =>
      confirmedAdminRequest<unknown>(
        `${PIPECAT_CLOUD_PATH}/sessions/${sessionId}`,
        { method: "DELETE", confirmAction: stopSessionConfirmation(sessionId) },
        "Stopping a Pipecat Cloud session. A call still on it ends with no goodbye.",
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}

export function useSyncPipecatCloudSecret() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      confirmedAdminRequest<unknown>(
        `${PIPECAT_CLOUD_PATH}/secrets/sync`,
        { method: "POST", confirmAction: SECRET_SYNC_CONFIRMATION },
        "Writing the call loop's secret into Pipecat Cloud and redeploying it.",
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}
