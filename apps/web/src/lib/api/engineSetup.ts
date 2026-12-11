"use client";

/**
 * Getting an engine ready before a switch, and trying it with one agent (D-1097,
 * `apps/api/ops/engine_setup_routes.py`).
 *
 * Every call names the engine it is about, because the one being set up is usually not the one
 * in use.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import { ENGINE_SWITCH_QUERY_KEY, SWITCH_PREVIEW_QUERY_KEY, type EngineName } from "./engineSwitch";
import { untilRefused } from "./queryRetry";
import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export const ENGINE_SETUP_PATH = "/v1/ops/engine-setup";

export type SetupVoices = Schemas["SetupVoicesOut"];
export type SetupVoice = Schemas["SetupVoiceOut"];
export type SetupAgent = Schemas["SetupAgentOut"];
export type SetupCheck = Schemas["SetupCheckOut"];
export type EngineLeft = Schemas["EngineLeftOut"];
export type CarrierBalance = Schemas["CarrierBalanceOut"];

type Suffix<P> = P extends `${typeof ENGINE_SETUP_PATH}/{engine}/${infer Rest}` ? Rest : never;

/** Held to the generated route table, so a renamed route breaks the build. */
export function setupPath(engine: EngineName, rest: Suffix<keyof paths>): string {
  return `${ENGINE_SETUP_PATH}/${engine}/${rest}`;
}

export function answerAddressConfirmation(engine: EngineName): string {
  return `show_answer_address:${engine}`;
}
export function moveOneConfirmation(engine: EngineName): string {
  return `move_agent_to_engine:${engine}`;
}
export function engineGoneConfirmation(engine: EngineName): string {
  return `engine_is_gone:${engine}`;
}

/** The same, after being told that clients are left without a number. */
export function engineGoneKnowinglyConfirmation(engine: EngineName): string {
  return `engine_is_gone_leaving_clients:${engine}`;
}

const voicesKey = (engine: EngineName) => ["admin", "ops", "engine-switch", "setup", engine, "voices"] as const;
const agentsKey = (engine: EngineName) => ["admin", "ops", "engine-switch", "setup", engine, "agents"] as const;

export function useSetupVoices(engine: EngineName): UseQueryResult<SetupVoices> {
  return useQuery({
    queryKey: voicesKey(engine),
    queryFn: () => apiRequest<SetupVoices>(adminSession(), setupPath(engine, "voices")),
  });
}

/** Both voice writes answer with the whole list, and either can finish the step. */
function useVoicesSettled(engine: EngineName) {
  const client = useQueryClient();
  return (voices: SetupVoices) => {
    client.setQueryData(voicesKey(engine), voices);
    void client.invalidateQueries({ queryKey: ENGINE_SWITCH_QUERY_KEY });
    void client.invalidateQueries({ queryKey: SWITCH_PREVIEW_QUERY_KEY });
  };
}

export function useRefreshSetupVoices(engine: EngineName) {
  const settle = useVoicesSettled(engine);
  return useMutation({
    mutationFn: () =>
      apiRequest<SetupVoices>(adminSession(), setupPath(engine, "voices/refresh"), {
        method: "POST",
      }),
    onSuccess: settle,
  });
}

export function useOfferSetupVoice(engine: EngineName) {
  const settle = useVoicesSettled(engine);
  return useMutation({
    mutationFn: ({ voiceId, offered }: { voiceId: string; offered: boolean }) =>
      apiRequest<SetupVoices>(adminSession(), setupPath(engine, "voices"), {
        method: "PUT",
        body: { voice_id: voiceId, offered },
      }),
    onSuccess: settle,
  });
}

/** Dropped from memory as soon as the button leaves the page: the address carries a secret. */
export function useAnswerAddress(engine: EngineName) {
  return useMutation({
    mutationFn: () =>
      confirmedAdminRequest<Schemas["AnswerAddressOut"]>(
        setupPath(engine, "answer-address"),
        { method: "POST", confirmAction: answerAddressConfirmation(engine) },
        "Showing our answer address.",
      ),
    gcTime: 0,
  });
}

export function useCheckSetup(engine: EngineName) {
  return useMutation({
    mutationFn: () =>
      apiRequest<SetupCheck>(adminSession(), setupPath(engine, "check"), { method: "POST" }),
  });
}

/** Our carrier balance as the workers last read it. Kept fresh while the page is open. */
export function useCarrierBalance(engine: EngineName): UseQueryResult<CarrierBalance> {
  return useQuery({
    queryKey: ["admin", "ops", "engine-switch", "setup", engine, "carrier-balance"],
    queryFn: () => apiRequest<CarrierBalance>(adminSession(), setupPath(engine, "carrier-balance")),
    refetchInterval: untilRefused(60_000),
  });
}

export function useAgentsOnEngine(engine: EngineName): UseQueryResult<Schemas["SetupAgentsOut"]> {
  return useQuery({
    queryKey: agentsKey(engine),
    queryFn: () =>
      apiRequest<Schemas["SetupAgentsOut"]>(adminSession(), setupPath(engine, "agents")),
  });
}

/** Moves one agent to `to`. `shownOn` is the engine whose list is on screen. */
export function useMoveOneAgent(shownOn: EngineName) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      to,
      agent,
    }: {
      to: EngineName;
      agent: { tenant_id: string; agent_id: string };
    }) =>
      confirmedAdminRequest<Schemas["MoveOneOut"]>(
        setupPath(to, "agents"),
        {
          method: "POST",
          body: { tenant_id: agent.tenant_id, agent_id: agent.agent_id },
          confirmAction: moveOneConfirmation(to),
        },
        "Moving one agent to another engine.",
      ),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: agentsKey(shownOn) });
      void client.invalidateQueries({ queryKey: ENGINE_SWITCH_QUERY_KEY });
      void client.invalidateQueries({ queryKey: SWITCH_PREVIEW_QUERY_KEY });
    },
  });
}

/** What our records still say is on an engine. Reads every account, so only when asked for. */
export function useLeftOnEngine(engine: EngineName): UseQueryResult<EngineLeft> {
  return useQuery({
    queryKey: ["admin", "ops", "engine-switch", "setup", engine, "left"],
    queryFn: () => apiRequest<EngineLeft>(adminSession(), setupPath(engine, "left")),
    staleTime: 60_000,
  });
}

export function useEngineGone(engine: EngineName) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (knowingly: boolean) =>
      confirmedAdminRequest<EngineLeft>(
        setupPath(engine, "gone"),
        {
          method: "POST",
          confirmAction: (knowingly ? engineGoneKnowinglyConfirmation : engineGoneConfirmation)(engine),
        },
        "Closing an engine's records.",
      ),
    onSettled: () => void client.invalidateQueries({ queryKey: ENGINE_SWITCH_QUERY_KEY }),
  });
}
