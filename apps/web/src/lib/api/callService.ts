"use client";

/**
 * Our call service, started and checked without a call.
 *
 *   POST /v1/ops/call-service/test   admin (`ops:manage`): wake it and ask what our service says
 *   POST /v1/trial/get-ready         a client about to place a test call: start it if it rests
 */

import { useMutation } from "@tanstack/react-query";

import { adminSession } from "./admin";
import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

export type CallServiceTest = components["schemas"]["CallServiceTestOut"];

export function useCallServiceTest() {
  return useMutation({
    mutationFn: () =>
      apiRequest<CallServiceTest>(adminSession(), "/v1/ops/call-service/test", { method: "POST" }),
  });
}

/** Asked while the number is being typed, so nobody waits for it: a failure is not said, since the
 * call itself starts the service. */
export function useGetReadyForTestCall(session: Session) {
  return useMutation({
    mutationFn: () =>
      apiRequest<components["schemas"]["GetReadyOut"]>(session, "/v1/trial/get-ready", {
        method: "POST",
      }),
  });
}
