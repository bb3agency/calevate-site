"use client";

/**
 * What each column of a contact file holds, saved per business
 * (`GET/PUT /v1/contact-import/columns`): the next file with the same headers opens with the
 * owner's own choices. Headers only, never a cell.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

export type ImportColumns = components["schemas"]["ImportColumnsOut"];
/** What one column of a contact file holds, as the owner says. */
export type ColumnRole = ImportColumns["columns"][number]["role"];
/** A header the business saved a choice for, folded (`headerWords`) to its role. */
export type SavedColumns = Readonly<Record<string, ColumnRole>>;

/** `crm.import_columns.MAX_COLUMNS_PER_SAVE`. */
export const MAX_COLUMNS_PER_SAVE = 60;

export const importColumnsKeys = {
  client: (org: string) => ["contact-import-columns", org] as const,
};

export function useImportColumns(session: Session): UseQueryResult<ImportColumns> {
  return useQuery({
    queryKey: importColumnsKeys.client(session.orgSlug),
    queryFn: () => apiRequest<ImportColumns>(session, "/v1/contact-import/columns"),
  });
}

export function useSaveImportColumns(
  session: Session,
): UseMutationResult<ImportColumns, Error, { header: string; role: ColumnRole }[]> {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (columns) =>
      apiRequest<ImportColumns>(session, "/v1/contact-import/columns", {
        method: "PUT",
        body: { columns: columns.slice(0, MAX_COLUMNS_PER_SAVE) },
      }),
    onSuccess: (data) => client.setQueryData(importColumnsKeys.client(session.orgSlug), data),
  });
}

/** The saved choices, folded header to role; empty until read or when none were saved. */
export function savedColumnsOf(data: ImportColumns | undefined): SavedColumns {
  return Object.fromEntries((data?.columns ?? []).map((c) => [c.header, c.role]));
}
