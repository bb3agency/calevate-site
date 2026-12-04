"use client";

/**
 * The operator's engine switch (D-1097, `apps/api/ops/engine_switch_routes.py`).
 *
 * The server decides everything shown here: which engine is ready, what a switch would move,
 * how far it has got. The confirmation strings are built in one place so a change on either
 * side fails a test rather than leaving the screen sending a header the API refuses.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import { untilRefused } from "./queryRetry";

import type { components } from "./schema";

type Schemas = components["schemas"];

export const ENGINE_SWITCH_PATH = "/v1/ops/engine-switch";
export const ENGINE_SWITCH_QUERY_KEY = ["admin", "ops", "engine-switch"] as const;

export type EngineSwitch = Schemas["EngineSwitchOut"];
export type SwitchEngine = Schemas["SwitchEngineOut"];
export type SwitchCheck = Schemas["SwitchCheckOut"];
export type SwitchRun = Schemas["SwitchRunOut"];
export type SwitchPreview = Schemas["SwitchPreviewOut"];
export type ClientsToMove = Schemas["ClientsToMoveOut"];
export type EngineName = EngineSwitch["selected"];

/** A saved key or setting reaches every part of the platform within a few seconds, so the
 *  steps are read at once and again when it has. */
const APPLIED_AFTER_MS = 9_000;

function rereadWhenApplied(client: QueryClient): void {
  setTimeout(
    () => void client.invalidateQueries({ queryKey: ENGINE_SWITCH_QUERY_KEY }),
    APPLIED_AFTER_MS,
  );
}

export function rereadEngineSteps(client: QueryClient): void {
  void client.invalidateQueries({ queryKey: ENGINE_SWITCH_QUERY_KEY });
  rereadWhenApplied(client);
}

export function switchConfirmation(to: EngineName): string {
  return `switch_engine:${to}`;
}
export const PAUSE_CONFIRMATION = "pause_engine_switch";
export const RESUME_CONFIRMATION = "resume_engine_switch";

function moving(run: SwitchRun | null | undefined): boolean {
  return run?.status === "running" || (run?.failures.some((failure) => failure.trying) ?? false);
}

/** Polled every five seconds while agents are moving, so the count is watched, not guessed. */
export function useEngineSwitch({ enabled = true }: { enabled?: boolean } = {}): UseQueryResult<EngineSwitch> {
  return useQuery({
    enabled,
    queryKey: ENGINE_SWITCH_QUERY_KEY,
    queryFn: () => apiRequest<EngineSwitch>(adminSession(), ENGINE_SWITCH_PATH),
    refetchInterval: untilRefused((query) =>
      moving(query.state.data?.run) ? 5_000 : 60_000,
    ),
  });
}

/** Apart from the switch's own key on purpose: reading the preview also reads the engine's voice
 *  list into our catalogue, which the live stream announces. Under a key that announcement
 *  refreshes, each answer asked for the next, and the voice company was asked every two seconds. */
export const SWITCH_PREVIEW_QUERY_KEY = ["engine-switch-preview"] as const;

/** What switching to `to` would move. Read when asked for: it looks at every client. */
export function useSwitchPreview(to: EngineName): UseQueryResult<SwitchPreview> {
  return useQuery({
    queryKey: [...SWITCH_PREVIEW_QUERY_KEY, to],
    queryFn: () => apiRequest<SwitchPreview>(adminSession(), `${ENGINE_SWITCH_PATH}/preview?to=${to}`),
    staleTime: 0,
  });
}

function useSettled() {
  const client = useQueryClient();
  return (state: EngineSwitch) => {
    client.setQueryData(ENGINE_SWITCH_QUERY_KEY, state);
  };
}

export function useStartSwitch() {
  const client = useQueryClient();
  const settle = useSettled();
  return useMutation({
    mutationFn: ({ to, reason }: { to: EngineName; reason: string }) =>
      confirmedAdminRequest<EngineSwitch>(
        ENGINE_SWITCH_PATH,
        { method: "POST", body: { to, reason }, confirmAction: switchConfirmation(to) },
        "Switching the voice engine.",
      ),
    onSuccess: (state) => {
      settle(state);
      rereadWhenApplied(client);
    },
  });
}

/** How many clients still have a number the engine in use cannot use. Kept per engine, so a
 *  switch never shows the old engine's count under the new one's name. */
export function useClientsToMove(inUse: EngineName): UseQueryResult<ClientsToMove> {
  return useQuery({
    queryKey: [...ENGINE_SWITCH_QUERY_KEY, "numbers", inUse],
    queryFn: () => apiRequest<ClientsToMove>(adminSession(), `${ENGINE_SWITCH_PATH}/numbers`),
  });
}

export function usePauseSwitch() {
  const settle = useSettled();
  return useMutation({
    mutationFn: (paused: boolean) =>
      confirmedAdminRequest<EngineSwitch>(
        `${ENGINE_SWITCH_PATH}/${paused ? "pause" : "resume"}`,
        { method: "POST", confirmAction: paused ? PAUSE_CONFIRMATION : RESUME_CONFIRMATION },
        paused ? "Pausing the engine switch." : "Resuming the engine switch.",
      ),
    onSuccess: settle,
  });
}

/** Try one agent again, or every one that was not moved. */
export function useRetrySwitch() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (agentId: string | null) =>
      apiRequest<Schemas["SwitchRetryOut"]>(adminSession(), `${ENGINE_SWITCH_PATH}/retry`, {
        method: "POST",
        body: agentId === null ? {} : { agent_id: agentId },
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ENGINE_SWITCH_QUERY_KEY }),
  });
}
