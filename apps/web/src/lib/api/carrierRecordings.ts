"use client";

/**
 * Recordings the phone company holds (WP5). We never ask it to record, so each one is a stray.
 *
 *   GET    /v1/ops/carrier-recordings        `ops:manage`
 *   GET    /v1/ops/carrier-recordings/{id}   `ops:manage`
 *   DELETE /v1/ops/carrier-recordings/{id}   step-up `delete_carrier_recording:<id>`, audited
 *
 * Deleting is permanent. Nothing returned carries a recording's link or phone numbers.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

export type CarrierRecordings = components["schemas"]["CarrierRecordingsOut"];
export type CarrierRecording = components["schemas"]["CarrierRecordingOut"];

export const CARRIER_RECORDINGS_PATH = "/v1/ops/carrier-recordings";
const KEY = ["admin", "ops", "carrier-recordings"] as const;

/** The step-up string, copied verbatim from the route that checks it. */
export function deleteCarrierRecordingConfirmation(recordingId: string): string {
  return `delete_carrier_recording:${recordingId}`;
}

export function useCarrierRecordings(enabled: boolean): UseQueryResult<CarrierRecordings> {
  return useQuery({
    queryKey: KEY,
    queryFn: () => apiRequest<CarrierRecordings>(adminSession(), CARRIER_RECORDINGS_PATH),
    enabled,
  });
}

/** One recording, read again from the phone company before it is deleted. */
export function useCarrierRecording(recordingId: string | null): UseQueryResult<CarrierRecording> {
  return useQuery({
    queryKey: [...KEY, recordingId],
    queryFn: () =>
      apiRequest<CarrierRecording>(adminSession(), `${CARRIER_RECORDINGS_PATH}/${recordingId}`),
    enabled: recordingId !== null,
  });
}

export function useDeleteCarrierRecording() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (recordingId: string) =>
      confirmedAdminRequest<CarrierRecording>(
        `${CARRIER_RECORDINGS_PATH}/${recordingId}`,
        { method: "DELETE", confirmAction: deleteCarrierRecordingConfirmation(recordingId) },
        "Deleting a call recording at the phone company. This cannot be undone.",
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}
