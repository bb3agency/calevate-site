import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { VendorDeletionsPanel } from "@/app/admin/ops/VendorDeletionsPanel";
import { VENDOR_DELETIONS_PATH, type VendorDeletion, type VendorDeletions } from "@/lib/api/vendorDeletions";

import { renderAdminPage } from "./harness";

/**
 * Copies only a vendor can delete (D-1097): the operator is given the words and the ids, and an
 * answer is recorded with its proof, only after the request was sent.
 */

function deletion(over: Partial<VendorDeletion> = {}): VendorDeletion {
  return {
    task_id: "task-1",
    tenant_id: "t1",
    client: "Acme Motors",
    processor: "voice_engine_manual",
    holder: "Bolna",
    scope: "one_person",
    ask: "Please delete these calls.",
    vendor_refs: ["exec_one", "exec_two"],
    status: "open",
    opened_at: "2026-12-01T06:00:00Z",
    due_at: "2026-12-31T06:00:00Z",
    requested_at: null,
    emailed_to: null,
    emailed_at: null,
    email_unconfirmed: false,
    vendor_reference: null,
    answered_at: null,
    note: null,
    ...over,
  };
}

const board = (waiting: VendorDeletion[], answered: VendorDeletion[] = []): VendorDeletions => ({
  waiting,
  answered,
  answered_shown_days: 90,
});

const ALLOWED = { allowed: true, reason: null };

describe("deletions to ask a vendor for", () => {
  it("gives the words and the ids to quote, and records that it was sent", async () => {
    let sent: unknown = null;
    await renderAdminPage(<VendorDeletionsPanel access={ALLOWED} />, {
      [VENDOR_DELETIONS_PATH]: board([deletion()]),
      [`POST ${VENDOR_DELETIONS_PATH}/t1/task-1/sent`]: (call: { body: string | null }) => {
        sent = JSON.parse(call.body ?? "null");
        return {};
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Ask Bolna about one caller of Acme Motors" }));
    const drawer = await screen.findByRole("dialog", { name: "Ask Bolna" });
    expect(within(drawer).getByText("Please delete these calls.")).toBeTruthy();
    expect(within(drawer).getByRole("list", { name: "Ids to quote" }).textContent).toBe("exec_oneexec_two");
    // Nothing to answer before it is sent.
    expect(within(drawer).queryByRole("radio", { name: /Deleted/ })).toBeNull();
    fireEvent.change(within(drawer).getByLabelText("Their ticket number (optional)"), {
      target: { value: " T-9 " },
    });
    fireEvent.click(within(drawer).getByRole("button", { name: "I have sent it" }));
    await waitFor(() => expect(sent).toEqual({ reference: "T-9" }));
  });

  it("takes an answer only with its proof", async () => {
    let answered: unknown = null;
    await renderAdminPage(<VendorDeletionsPanel access={ALLOWED} />, {
      [VENDOR_DELETIONS_PATH]: board([
        deletion({ status: "requested", requested_at: "2026-12-02T06:00:00Z", vendor_reference: "T-9" }),
      ]),
      [`POST ${VENDOR_DELETIONS_PATH}/t1/task-1/answered`]: (call: { body: string | null }) => {
        answered = JSON.parse(call.body ?? "null");
        return {};
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Record the answer of Bolna/ }));
    const drawer = await screen.findByRole("dialog", { name: "The answer from Bolna" });
    fireEvent.click(within(drawer).getByRole("radio", { name: /Deleted/ }));
    const save = within(drawer).getByRole("button", { name: "Save the answer" });
    expect((save as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(within(drawer).getByRole("textbox", { name: /^Proof/ }), {
      target: { value: "Email of 3 Dec" },
    });
    fireEvent.click(save);
    await waitFor(() => expect(answered).toEqual({ outcome: "confirmed", note: "Email of 3 Dec" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("asks for nothing and shows nothing to an operator who may not see it", async () => {
    const { calls } = await renderAdminPage(
      <VendorDeletionsPanel access={{ allowed: false, reason: "Not yours." }} />,
      {},
    );
    expect(screen.queryByText("Deletions to ask for")).toBeNull();
    expect(calls).toEqual([]);
  });

  it("says where the request was emailed, and warns when an email may not have gone", async () => {
    const emailed = deletion({
      status: "requested",
      requested_at: "2026-12-02T06:00:00Z",
      emailed_to: "support@bolna.ai",
      emailed_at: "2026-12-02T06:00:00Z",
    });
    const unsure = deletion({ task_id: "task-2", client: "Bharat Tiles", email_unconfirmed: true });
    await renderAdminPage(<VendorDeletionsPanel access={ALLOWED} />, {
      [VENDOR_DELETIONS_PATH]: board([emailed, unsure]),
    });
    expect(await screen.findByText("Email may not have gone")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Record the answer of Bolna/ }));
    const answer = await screen.findByRole("dialog", { name: "The answer from Bolna" });
    expect(within(answer).getByText(/by email to support@bolna\.ai/)).toBeTruthy();
    fireEvent.click(within(answer).getByRole("button", { name: /Close/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Ask Bolna about one caller of Bharat Tiles" }));
    const ask = await screen.findByRole("dialog", { name: "Ask Bolna" });
    expect(within(ask).getByText(/It is not emailed again by itself/)).toBeTruthy();
  });
});
