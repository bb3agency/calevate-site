"use client";

/**
 * The addresses vendors call us on (D-1136).
 *
 *   GET  /v1/ops/webhooks                 `ops:manage`
 *   POST /v1/ops/webhooks/{key}/test      `ops:manage`, one signed, empty report to ourselves
 *   POST /v1/ops/webhooks/resend/connect  `platform:secrets`, step-up, audited
 *
 * No secret is ever in an answer. The Resend key typed here is used for that request and kept
 * nowhere: not in this cache, not on the server.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

export type VendorWebhooks = components["schemas"]["WebhooksOut"];
export type VendorWebhook = components["schemas"]["WebhookOut"];
export type WebhookTest = components["schemas"]["WebhookTestOut"];
export type ResendConnected = components["schemas"]["ConnectResendOut"];

export const WEBHOOKS_PATH = "/v1/ops/webhooks";
/** The step-up string, copied verbatim from the route that checks it. */
export const CONNECT_RESEND_CONFIRMATION = "connect_webhook:resend";
const KEY = ["admin", "ops", "webhooks"] as const;

export function useVendorWebhooks(enabled: boolean): UseQueryResult<VendorWebhooks> {
  return useQuery({
    queryKey: KEY,
    queryFn: () => apiRequest<VendorWebhooks>(adminSession(), WEBHOOKS_PATH),
    enabled,
  });
}

export function useTestWebhook() {
  return useMutation({
    mutationFn: (key: VendorWebhook["key"]) =>
      apiRequest<WebhookTest>(adminSession(), `${WEBHOOKS_PATH}/${key}/test`, { method: "POST" }),
  });
}

export function useConnectResend() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (fullAccessKey: string | null) =>
      confirmedAdminRequest<ResendConnected>(
        `${WEBHOOKS_PATH}/resend/connect`,
        {
          method: "POST",
          body: { full_access_key: fullAccessKey },
          confirmAction: CONNECT_RESEND_CONFIRMATION,
        },
        "Connecting Resend's reports and saving their signing secret.",
      ),
    // Every credential list holds the saved secret's last four characters.
    onSuccess: () => client.invalidateQueries({ queryKey: ["admin"] }),
  });
}
