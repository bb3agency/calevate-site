"use client";

/**
 * Copies a vendor must be asked in writing to delete, and what it answered (D-1097).
 * `ops:manage`; both writes are audited. What our code asks a platform to delete and confirms
 * itself is never listed here.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type VendorDeletions = Schemas["VendorDeletionsOut"];
export type VendorDeletion = Schemas["VendorDeletionOut"];
export type VendorAnswer = Schemas["AnsweredIn"];

export const VENDOR_DELETIONS_PATH = "/v1/ops/vendor-deletions";
const KEY = ["admin", "ops", "vendor-deletions"] as const;

export function useVendorDeletions(enabled: boolean): UseQueryResult<VendorDeletions> {
  return useQuery({
    queryKey: KEY,
    queryFn: () => apiRequest<VendorDeletions>(adminSession(), VENDOR_DELETIONS_PATH),
    enabled,
  });
}

const pathOf = (row: VendorDeletion) => `${VENDOR_DELETIONS_PATH}/${row.tenant_id}/${row.task_id}`;

export function useMarkDeletionSent(row: VendorDeletion) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (reference: string) =>
      apiRequest<void>(adminSession(), `${pathOf(row)}/sent`, {
        method: "POST",
        body: { reference: reference.trim() || null },
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}

export function useRecordDeletionAnswer(row: VendorDeletion) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: VendorAnswer) =>
      apiRequest<void>(adminSession(), `${pathOf(row)}/answered`, { method: "POST", body }),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}
