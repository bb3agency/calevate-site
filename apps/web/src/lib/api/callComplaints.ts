"use client";

/**
 * Complaints a phone company forwarded about a client's calls (TRAI's UCC process,
 * `apps/api/compliance/carrier_complaint_routes.py`).
 *
 * The operator's side lists every client's complaints, shows the consent we recorded for the
 * complainant's number, uploads the proof (step-up, `complaint_proof:<id>`) and shows the
 * callback address for the carrier's dashboard (step-up, `show_complaint_address`). The
 * business sees its own complaints on its do-not-call screen.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { needsReauthentication } from "@/lib/authn/problems";
import { withActionCode } from "@/lib/authn/stepUpPrompt";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest, apiUpload, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type AdminComplaint = Schemas["AdminComplaintOut"];
export type AdminComplaintDetail = Schemas["AdminComplaintDetailOut"];
export type ConsentEvidence = Schemas["ConsentEvidenceOut"];
export type Complaint = Schemas["ComplaintOut"];

const ADMIN_BASE = "/v1/admin/call-complaints";
const ADMIN_KEY = ["admin", "call-complaints"] as const;

/** `PROOF_TYPES` and `PROOF_MAX_BYTES` in `apps/api/engine/carrier_complaints.py`: checked here
 * too so a refusal comes before the upload. */
export const PROOF_ACCEPT = "application/pdf,image/png,image/jpeg";
export const PROOF_MAX_BYTES = 10 * 1024 * 1024;

/** The `X-Confirm-Action` strings, verbatim from the api. */
export const complaintProofConfirmation = (complaintId: string) => `complaint_proof:${complaintId}`;
export const COMPLAINT_ADDRESS_CONFIRMATION = "show_complaint_address";

/** Proof is still owed in these states. */
export const AWAITING_PROOF: ReadonlySet<string> = new Set(["open", "rejected"]);

export function useAdminComplaints(enabled = true): UseQueryResult<AdminComplaint[]> {
  return useQuery({
    queryKey: ADMIN_KEY,
    queryFn: () => apiRequest<AdminComplaint[]>(adminSession(), ADMIN_BASE),
    enabled,
    staleTime: 30_000,
  });
}

export function useAdminComplaint(complaintId: string | null): UseQueryResult<AdminComplaintDetail> {
  return useQuery({
    queryKey: [...ADMIN_KEY, complaintId],
    queryFn: () =>
      apiRequest<AdminComplaintDetail>(adminSession(), `${ADMIN_BASE}/${encodeURIComponent(complaintId ?? "")}`),
    enabled: Boolean(complaintId),
  });
}

export function useSendComplaintProof() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ complaintId, file }: { complaintId: string; file: File }) => {
      const form = new FormData();
      form.append("file", file);
      // Retried with the same body after a code: the gate refuses before the file is sent on.
      const confirmAction = complaintProofConfirmation(complaintId);
      return withActionCode(
        confirmAction,
        "Sending this complaint's proof to the phone company.",
        () =>
          apiUpload<AdminComplaint>(
            adminSession(),
            `${ADMIN_BASE}/${encodeURIComponent(complaintId)}/proof`,
            form,
            { confirmAction },
          ),
        needsReauthentication,
      );
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: ADMIN_KEY }),
  });
}

export function useShowComplaintAddress() {
  return useMutation({
    mutationFn: () =>
      confirmedAdminRequest<Schemas["ComplaintAddressOut"]>(
        `${ADMIN_BASE}/callback-address`,
        { method: "POST", confirmAction: COMPLAINT_ADDRESS_CONFIRMATION },
        "Showing the address that carries our callback key.",
      ),
  });
}

export function useOwnComplaints(session: Session): UseQueryResult<Complaint[]> {
  return useQuery({
    queryKey: ["call-complaints", session.orgSlug],
    queryFn: () => apiRequest<Complaint[]>(session, "/v1/call-complaints"),
    staleTime: 60_000,
  });
}
