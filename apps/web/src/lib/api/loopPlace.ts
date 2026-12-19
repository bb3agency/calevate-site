"use client";

/**
 * Where our call loop runs, and moving it (D-1140, `apps/api/ops/loop_place_routes.py`).
 *
 *   GET  /v1/ops/loop-place         both places, where the next call goes, what each costs
 *   POST /v1/ops/loop-place/check   would a call sent there be taken
 *   POST /v1/ops/loop-place         move new calls there; step-up `move_call_loop:<place>`
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import { rereadEngineSteps } from "./engineSwitch";
import { OPS_CONFIG_QUERY_KEY } from "./opsConfig";
import { untilRefused } from "./queryRetry";
import type { components } from "./schema";

type Schemas = components["schemas"];

export const LOOP_PLACE_PATH = "/v1/ops/loop-place";
const KEY = ["admin", "ops", "loop-place"] as const;

export type LoopPlaces = Schemas["LoopPlacesOut"];
export type LoopPlace = LoopPlaces["runs_on"];
export type LoopHosting = Schemas["LoopHostingOut"];
export type LoopCheck = Schemas["LoopCheckOut"];
export type LoopMove = Schemas["LoopMoveIn"];
export type VoiceServer = Schemas["VoiceServerOut"];

export function moveLoopConfirmation(to: LoopPlace): string {
  return `move_call_loop:${to}`;
}

export function useLoopPlaces(): UseQueryResult<LoopPlaces> {
  return useQuery({
    queryKey: KEY,
    queryFn: () => apiRequest<LoopPlaces>(adminSession(), LOOP_PLACE_PATH),
    // Where the next call goes follows our server's health, which nothing announces.
    refetchInterval: untilRefused(30_000),
  });
}

export function useCheckLoopPlace() {
  return useMutation({
    mutationFn: (place: LoopPlace) =>
      apiRequest<LoopCheck>(adminSession(), `${LOOP_PLACE_PATH}/check`, {
        method: "POST",
        body: { place },
      }),
  });
}

export function useMoveLoop() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (move: LoopMove) =>
      confirmedAdminRequest<LoopPlaces>(
        LOOP_PLACE_PATH,
        { method: "POST", body: move, confirmAction: moveLoopConfirmation(move.place) },
        "Sending new calls to the call loop's other place.",
      ),
    onSuccess: (places) => {
      client.setQueryData(KEY, places);
      void client.invalidateQueries({ queryKey: OPS_CONFIG_QUERY_KEY });
      rereadEngineSteps(client);
    },
  });
}
