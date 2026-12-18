import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import CallComplaintsPage from "@/app/admin/call-complaints/page";
import { complaintProofConfirmation, type AdminComplaint } from "@/lib/api/callComplaints";

import { renderAdminPage } from "./harness";

const uploads = vi.hoisted(() => [] as { path: string; confirmAction?: string; file: unknown }[]);

vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return {
    ...actual,
    apiUpload: async (_session: unknown, path: string, form: FormData, options: { confirmAction?: string }) => {
      uploads.push({ path, confirmAction: options.confirmAction, file: form.get("file") });
      return { ...COMPLAINT, status: "proof_submitted" };
    },
  };
});

/**
 * The operator's Call complaints page: proof owed first with its deadline, the consent on file
 * for the complainant, the proof upload behind its own confirmation, and the callback address
 * shown only when asked for.
 */

const ID = "0192f0aa-6666-7000-8000-000000000001";
const COMPLAINT: AdminComplaint = {
  id: ID,
  tenant_id: "t1",
  tenant_name: "Sri Lakshmi Traders",
  tenant_slug: "sri",
  reference_id: "PUCC-2026-990000051",
  status: "open",
  from_number: "+914049001234",
  to_number: "+919876543210",
  call_id: null,
  call_date: "2026-12-01",
  category: "Received spam call",
  rejection_reason: null,
  registered_at: "2026-12-10T08:00:00Z",
  proof_due_at: "2026-12-16T18:30:00Z",
  proof_sent_at: null,
};

const ME = {
  user_id: "admin-1",
  realm: "admin",
  role: "superadmin",
  permissions: ["org:read", "admin:tenants", "platform:config"],
  impersonating: false,
};

describe("the call complaints page", () => {
  it("lists a complaint, shows the consent on file and sends the proof", async () => {
    renderAdminPage(<CallComplaintsPage />, {
      "/v1/admin/me": ME,
      "/v1/admin/call-complaints": [
        COMPLAINT,
        { ...COMPLAINT, id: "c2", status: "rejected", rejection_reason: "Logo missing" },
      ],
      [`/v1/admin/call-complaints/${ID}`]: {
        complaint: COMPLAINT,
        consent: [
          {
            purpose: "marketing",
            status: "granted",
            source: "web_form_optin",
            captured_at: "2026-11-01T10:00:00Z",
            expires_at: null,
            call_id: null,
            in_window: true,
          },
        ],
      },
    });
    expect((await screen.findAllByText("Sri Lakshmi Traders")).length).toBe(2);
    expect(screen.getByText("Proof owed")).toBeTruthy();
    expect(screen.getByText("Refused: Logo missing")).toBeTruthy();

    fireEvent.click(screen.getAllByRole("button", { name: "Open" })[0] as HTMLElement);
    expect(await screen.findByText("Inside 6 months")).toBeTruthy();
    const send = screen.getByRole("button", { name: "Send proof" });
    expect(send.matches(":disabled")).toBe(true);
    const proof = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46])], "proof.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText("Proof"), { target: { files: [proof] } });
    await waitFor(() => expect(send.matches(":disabled")).toBe(false));
    fireEvent.click(send);
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(uploads[0]?.path).toBe(`/v1/admin/call-complaints/${ID}/proof`);
    expect(uploads[0]?.confirmAction).toBe(complaintProofConfirmation(ID));
  });

  it("says when there is nothing, and shows the callback address only when asked", async () => {
    const { calls } = renderAdminPage(<CallComplaintsPage />, {
      "/v1/admin/me": ME,
      "/v1/admin/call-complaints": [],
      "POST /v1/admin/call-complaints/callback-address": {
        address: "https://hooks.whybvoice.com/hooks/v1/carrier/plivo/ucc?callback_key=k",
      },
    });
    expect(await screen.findByText("No complaints.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Set up" }));
    fireEvent.click(screen.getByRole("button", { name: "Show the callback address" }));
    expect(await screen.findByText(/carrier\/plivo\/ucc\?callback_key=k/)).toBeTruthy();
    const shown = calls.find((call) => call.method === "POST");
    expect(shown?.headers["X-Confirm-Action"]).toBe("show_complaint_address");
  });

  it("offers the callback address, which holds our key, to a superadmin only", async () => {
    renderAdminPage(<CallComplaintsPage />, {
      "/v1/admin/me": { ...ME, role: "operator", permissions: ["org:read", "admin:tenants"] },
      "/v1/admin/call-complaints": [],
    });
    expect(await screen.findByText("No complaints.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Set up" })).toBeNull();
    expect(screen.queryByText("Show the callback address")).toBeNull();
  });

  it("stays closed to an operator without admin:tenants", async () => {
    renderAdminPage(<CallComplaintsPage />, {
      "/v1/admin/me": { ...ME, permissions: ["org:read"] },
    });
    expect(await screen.findByText(/answer call complaints/)).toBeTruthy();
  });
});
