/**
 * Each client's own ThinnestAI customer workspace, run by an operator (D-693).
 *
 * The operator's half of `ownNumbers.ts`: the same purchase gates and the same charge to the
 * client, plus the levers only an operator has — retry provisioning, offboard a closed
 * account, send or re-read the business details, and "Take it back" for a number the
 * platform no longer holds or a platform-held test number being taken back.
 *
 * In its own module rather than `numbers.ts` for that file's reason: these spend money at a
 * vendor on a recurring commitment, and a caller should import them from a file named for it.
 */

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  adminSession,
  agentAllowanceConfirmation,
  agentEngineRetirementConfirmation,
  buyNumberConfirmation,
  confirmedAdminRequest,
  forgetNumberConfirmation,
  moveNumberConfirmation,
  lastNumberConfirmation,
  releaseNumberConfirmation,
  workspaceOffboardConfirmation,
  workspaceProvisionConfirmation,
} from "./admin";
import { apiRequest } from "./client";
import { untilRefused } from "./queryRetry";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type TenantWorkspace = Schemas["TenantWorkspaceOut"];
export type WorkspacesSummary = Schemas["WorkspacesSummaryOut"];
export type WorkspaceBusinessDetails = Schemas["BusinessDetailsStateOut"];
export type AdminCity = Schemas["AdminCityOut"];
export type AdminAvailableNumber = Schemas["AdminAvailableNumberOut"];
export type AdminAvailableNumbers = Schemas["AdminAvailableNumbersOut"];
export type AdminPurchaseIn = Schemas["AdminPurchaseIn"];
export type AdminPurchased = Schemas["AdminPurchasedOut"];
export type AdminReleased = Schemas["AdminReleasedOut"];
export type AdminMoved = Schemas["AdminMovedOut"];
export type AgentEngineRetirementRun = Schemas["RetirementRunOut"];
export type AgentEngineRetirement = Schemas["AgentRetirementOut"];
export type AgentAllowance = Schemas["AgentAllowanceOut"];
export type AgentAllowanceIn = Schemas["AgentAllowanceIn"];

/**
 * The voice platform's business-details application, for an operator. The statuses are the
 * vendor's (`api-reference/phone-numbers/get-business-details.md`, `BusinessDetails.status`,
 * docs.thinnest.ai read 10 Oct 2026); a status this build does not know reads as `unknown`.
 */
export const BUSINESS_DETAILS_STATUS_COPY: Record<string, string> = {
  none: "Nothing sent yet",
  draft: "Started, never sent",
  submitted: "Being checked",
  accepted: "Approved",
  rejected: "Rejected — correct it and send again",
  suspended: "Approval withdrawn — ThinnestAI documents no resend for this; raise it with them",
  expired: "Lapsed — send again",
  unknown: "A status we do not recognise",
};

const BASE = "/v1/admin/engine-workspaces";

export const WORKSPACE_PATHS = {
  summary: `${BASE}/summary`,
  tenant: (tenantId: string) => `${BASE}/tenants/${tenantId}`,
  provision: (tenantId: string) => `${BASE}/tenants/${tenantId}/provision`,
  offboard: (tenantId: string) => `${BASE}/tenants/${tenantId}/offboard`,
  businessDetails: (tenantId: string) => `${BASE}/tenants/${tenantId}/business-details`,
  refreshDetails: (tenantId: string) => `${BASE}/tenants/${tenantId}/business-details/refresh`,
  cities: (tenantId: string) => `${BASE}/tenants/${tenantId}/numbers/cities`,
  available: (tenantId: string, city: string, pattern: string, cursor: string | null) => {
    const query = new URLSearchParams({ city });
    if (pattern) query.set("pattern", pattern);
    if (cursor) query.set("cursor", cursor);
    return `${BASE}/tenants/${tenantId}/numbers/available?${query.toString()}`;
  },
  purchase: (tenantId: string) => `${BASE}/tenants/${tenantId}/numbers/purchase`,
  release: (tenantId: string, numberId: string) =>
    `${BASE}/tenants/${tenantId}/numbers/${numberId}/release`,
  forget: (tenantId: string, numberId: string) =>
    `${BASE}/tenants/${tenantId}/numbers/${numberId}/forget`,
  move: (tenantId: string, numberId: string) =>
    `${BASE}/tenants/${tenantId}/numbers/${numberId}/move`,
  agentEngineRetirement: (tenantId: string) =>
    `${BASE}/tenants/${tenantId}/agent-engine-retirement`,
  agentAllowance: (tenantId: string) => `${BASE}/tenants/${tenantId}/agent-allowance`,
} as const;

const tenantKey = (tenantId: string) => ["admin", "engine-workspace", tenantId] as const;
const allowanceKey = (tenantId: string) => [...tenantKey(tenantId), "agent-allowance"] as const;

/** How many calling setups this client's workspace may hold, and how many it holds. */
export function useAgentAllowance(tenantId: string) {
  return useQuery<AgentAllowance>({
    queryKey: allowanceKey(tenantId),
    queryFn: () => apiRequest<AgentAllowance>(adminSession(), WORKSPACE_PATHS.agentAllowance(tenantId)),
    enabled: Boolean(tenantId),
  });
}

/** Record the cap ThinnestAI raised for this workspace; `null` goes back to the console default. */
export function useSetAgentAllowance(tenantId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (payload: AgentAllowanceIn) =>
      confirmedAdminRequest<AgentAllowance>(
        WORKSPACE_PATHS.agentAllowance(tenantId),
        { method: "PUT", body: payload, confirmAction: agentAllowanceConfirmation(tenantId) },
        "Changing how many calling setups this client's workspace may hold.",
      ),
    onSuccess: (data) => client.setQueryData(allowanceKey(tenantId), data),
  });
}

export function useWorkspacesSummary(enabled = true) {
  return useQuery({
    queryKey: ["admin", "engine-workspaces", "summary"],
    queryFn: () => apiRequest<WorkspacesSummary>(adminSession(), WORKSPACE_PATHS.summary),
    enabled,
  });
}

export function useTenantWorkspace(tenantId: string) {
  return useQuery<TenantWorkspace>({
    queryKey: tenantKey(tenantId),
    queryFn: () => apiRequest<TenantWorkspace>(adminSession(), WORKSPACE_PATHS.tenant(tenantId)),
    enabled: Boolean(tenantId),
    // Set-up and offboarding run in the background; read again until they settle, so the
    // status and the buttons that wait on it move without a reload.
    refetchInterval: untilRefused((query) =>
      query.state.data?.status === "pending" || query.state.data?.status === "offboarding"
        ? WORKSPACE_BUSY_POLL_MS
        : false),
  });
}

const WORKSPACE_BUSY_POLL_MS = 5_000;

/** Every number-shaped read on the tenant's screen moves when a workspace action lands. */
function useInvalidateTenant(tenantId: string) {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: tenantKey(tenantId) });
    void client.invalidateQueries({ queryKey: ["admin", "engine-numbers", tenantId] });
    void client.invalidateQueries({ queryKey: ["admin", "number-costs"] });
    void client.invalidateQueries({ queryKey: ["admin", "engine-workspaces", "summary"] });
  };
}

/** A body-less POST that answers the workspace's new state. */
function useWorkspaceAction(tenantId: string, path: (tenantId: string) => string) {
  const invalidate = useInvalidateTenant(tenantId);
  return useMutation({
    mutationFn: () => apiRequest<unknown>(adminSession(), path(tenantId), { method: "POST" }),
    onSuccess: invalidate,
  });
}

/** Provisioning and offboarding take step-up (D-731), so they send their confirmation. */
function useConfirmedWorkspaceAction(
  tenantId: string,
  path: (tenantId: string) => string,
  confirmAction: string,
  reason: string,
) {
  const invalidate = useInvalidateTenant(tenantId);
  return useMutation({
    mutationFn: () =>
      confirmedAdminRequest<unknown>(path(tenantId), { method: "POST", confirmAction }, reason),
    onSuccess: invalidate,
  });
}

export function useProvisionWorkspace(tenantId: string) {
  return useConfirmedWorkspaceAction(
    tenantId,
    WORKSPACE_PATHS.provision,
    workspaceProvisionConfirmation(tenantId),
    "Creating this client's voice workspace.",
  );
}

export function useOffboardWorkspace(tenantId: string) {
  return useConfirmedWorkspaceAction(
    tenantId,
    WORKSPACE_PATHS.offboard,
    workspaceOffboardConfirmation(tenantId),
    "Dismantling this client's voice workspace.",
  );
}

export function useSendWorkspaceBusinessDetails(tenantId: string) {
  return useWorkspaceAction(tenantId, WORKSPACE_PATHS.businessDetails);
}

export function useRefreshWorkspaceBusinessDetails(tenantId: string) {
  return useWorkspaceAction(tenantId, WORKSPACE_PATHS.refreshDetails);
}

export function useWorkspaceCities(tenantId: string, enabled: boolean) {
  return useQuery({
    queryKey: [...tenantKey(tenantId), "cities"],
    queryFn: () => apiRequest<AdminCity[]>(adminSession(), WORKSPACE_PATHS.cities(tenantId)),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function useWorkspaceAvailableNumbers(
  tenantId: string,
  search: { city: string; pattern: string } | null,
) {
  return useInfiniteQuery({
    queryKey: [...tenantKey(tenantId), "available", search?.city ?? "", search?.pattern ?? ""],
    queryFn: ({ pageParam }) =>
      apiRequest<AdminAvailableNumbers>(
        adminSession(),
        WORKSPACE_PATHS.available(tenantId, search?.city ?? "", search?.pattern ?? "", pageParam),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last: AdminAvailableNumbers) => last.next_cursor,
    enabled: search !== null,
    staleTime: 60_000,
    retry: false,
  });
}

/** **Spends the client's money.** The caller holds `request_key` across retries. */
export function useWorkspacePurchase(tenantId: string) {
  const invalidate = useInvalidateTenant(tenantId);
  return useMutation({
    retry: false,
    mutationFn: (body: AdminPurchaseIn) =>
      confirmedAdminRequest<AdminPurchased>(
        WORKSPACE_PATHS.purchase(tenantId),
        { method: "POST", body, confirmAction: buyNumberConfirmation(tenantId) },
        "Buying a number for this client.",
      ),
    onSuccess: invalidate,
  });
}

export function useWorkspaceRelease(tenantId: string) {
  const invalidate = useInvalidateTenant(tenantId);
  return useMutation({
    mutationFn: ({ numberId, knowingly }: { numberId: string; knowingly: boolean }) =>
      confirmedAdminRequest<AdminReleased>(
        WORKSPACE_PATHS.release(tenantId, numberId),
        {
          method: "POST",
          body: { confirm: true },
          confirmAction: (knowingly ? lastNumberConfirmation : releaseNumberConfirmation)(tenantId, numberId),
        },
        "Releasing this number.",
      ),
    onSuccess: invalidate,
  });
}

export function useWorkspaceForget(tenantId: string) {
  const invalidate = useInvalidateTenant(tenantId);
  return useMutation({
    mutationFn: ({ numberId, knowingly }: { numberId: string; knowingly: boolean }) =>
      confirmedAdminRequest<AdminReleased>(
        WORKSPACE_PATHS.forget(tenantId, numberId),
        {
          method: "POST",
          body: { confirm: true },
          confirmAction: (knowingly ? lastNumberConfirmation : forgetNumberConfirmation)(tenantId, numberId),
        },
        "Releasing our record of this number.",
      ),
    onSuccess: invalidate,
  });
}

export function useWorkspaceMove(tenantId: string) {
  const invalidate = useInvalidateTenant(tenantId);
  return useMutation({
    mutationFn: (numberId: string) =>
      confirmedAdminRequest<AdminMoved>(
        WORKSPACE_PATHS.move(tenantId, numberId),
        { method: "POST", confirmAction: moveNumberConfirmation(tenantId, numberId) },
        "Moving this number into the client's workspace.",
      ),
    onSuccess: invalidate,
  });
}

/**
 * What handing this client's agents' own engine agents to their lines and campaigns would
 * do (D-1019). Changes nothing; the server records it as a tenant read.
 */
export function useAgentEngineRetirementPlan(tenantId: string) {
  return useMutation({
    retry: false,
    mutationFn: () =>
      apiRequest<AgentEngineRetirementRun>(
        adminSession(),
        WORKSPACE_PATHS.agentEngineRetirement(tenantId),
        { method: "POST", body: { dry_run: true } },
      ),
  });
}

/**
 * The real run, behind step-up. It changes what answers the client's numbers and what its
 * campaigns dial through, so the agents, lines and campaigns are read again after it.
 */
export function useAgentEngineRetirementRun(tenantId: string) {
  const invalidate = useInvalidateTenant(tenantId);
  const client = useQueryClient();
  return useMutation({
    retry: false,
    mutationFn: () =>
      confirmedAdminRequest<AgentEngineRetirementRun>(
        WORKSPACE_PATHS.agentEngineRetirement(tenantId),
        {
          method: "POST",
          body: { dry_run: false },
          confirmAction: agentEngineRetirementConfirmation(tenantId),
        },
        "Handing this client's agents' setups to their lines and campaigns.",
      ),
    onSuccess: () => {
      invalidate();
      void client.invalidateQueries({ queryKey: ["admin", "agents"] });
      void client.invalidateQueries({ queryKey: ["admin", "campaigns"] });
      void client.invalidateQueries({ queryKey: ["inbound-lines"] });
    },
  });
}
