"use client";

/**
 * PHONE ALERTS (D-1054): this person's devices for Web Push (`/v1/notifications/push`). The
 * browser half (permission, the service worker, the subscription) is `lib/desktopAlerts.ts`;
 * this file carries the server's half and joins the two in the turn-on and turn-off actions.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import {
  forgetThisDevice,
  otherBusinessUsesThisDevice,
  rememberThisDevice,
  subscribeThisDevice,
  thisDeviceId,
  unsubscribeThisDevice,
} from "@/lib/desktopAlerts";

import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type PushStatus = Schemas["PushStatusOut"];
export type PushDevice = Schemas["PushDeviceOut"];
export type PauseFor = Schemas["PushPauseIn"]["pause"];

export const PUSH_PATH = "/v1/notifications/push";

export const pushKeys = {
  mine: (org: string) => ["push-devices", org] as const,
};

export function usePushStatus(session: Session): UseQueryResult<PushStatus> {
  return useQuery({
    queryKey: pushKeys.mine(session.orgSlug),
    queryFn: () => apiRequest<PushStatus>(session, PUSH_PATH),
    staleTime: 60_000,
  });
}

export type TurnOnResult = { state: "on"; device: PushDevice } | { state: "denied" | "dismissed" };

/**
 * `permission` is the browser's answer, ASKED IN THE CLICK ITSELF: Safari on a Home Screen app
 * grants the prompt only from a direct user action, and a mutation function runs a tick later.
 */
export function useTurnOnPhoneAlerts(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (vars: {
      permission: Promise<NotificationPermission>;
      publicKey: string;
    }): Promise<TurnOnResult> => {
      const permission = await vars.permission;
      if (permission !== "granted") return { state: permission === "denied" ? "denied" : "dismissed" };
      const body = await subscribeThisDevice(vars.publicKey);
      const device = await apiRequest<PushDevice>(session, `${PUSH_PATH}/devices`, { method: "PUT", body });
      rememberThisDevice(session.orgSlug, device.id);
      return { state: "on", device };
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: pushKeys.mine(session.orgSlug) }),
  });
}

/**
 * Stop one device. On this device the browser's subscription is dropped too, unless another
 * business on this browser still sends alerts to it.
 */
export function useRemovePhoneDevice(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (deviceId: string) => {
      if (thisDeviceId(session.orgSlug) === deviceId) {
        if (!otherBusinessUsesThisDevice(session.orgSlug)) await unsubscribeThisDevice();
        forgetThisDevice(session.orgSlug);
      }
      await apiRequest<void>(session, `${PUSH_PATH}/devices/${deviceId}`, { method: "DELETE" });
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: pushKeys.mine(session.orgSlug) }),
  });
}

export function usePausePhoneDevice(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (vars: { deviceId: string; pause: PauseFor }) =>
      apiRequest<PushDevice>(session, `${PUSH_PATH}/devices/${vars.deviceId}`, {
        method: "PATCH",
        body: { pause: vars.pause },
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: pushKeys.mine(session.orgSlug) }),
  });
}

export function useTestPhoneDevice(session: Session) {
  return useMutation({
    mutationFn: (deviceId: string) =>
      apiRequest<Schemas["PushTestOut"]>(session, `${PUSH_PATH}/devices/${deviceId}/test`, { method: "POST" }),
  });
}
