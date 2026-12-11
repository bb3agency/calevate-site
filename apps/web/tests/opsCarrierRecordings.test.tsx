import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CarrierRecordingsPanel } from "@/app/admin/ops/CarrierRecordingsPanel";
import {
  CARRIER_RECORDINGS_PATH,
  deleteCarrierRecordingConfirmation,
  type CarrierRecording,
} from "@/lib/api/carrierRecordings";

import { renderAdminPage } from "./harness";

/** Recordings the phone company holds: each is read again and shown before it can be deleted. */

const ONE: CarrierRecording = {
  recording_id: "rec-1",
  call_id: "call-1",
  added_at: "2026-12-10T10:45:15Z",
  duration_s: 345,
  file_format: "mp3",
  kind: "normal",
};
const ALLOWED = { allowed: true, reason: null };

describe("CarrierRecordingsPanel", () => {
  it("says when there are none, and when the keys are missing", async () => {
    renderAdminPage(<CarrierRecordingsPanel access={ALLOWED} />, {
      [CARRIER_RECORDINGS_PATH]: { connected: false, recordings: [], total: 0, as_of: "2026-12-11T00:00:00Z" },
    });
    expect(await screen.findByText(/account keys are not saved/)).toBeTruthy();
  });

  it("shows a recording before deleting it under the route's step-up", async () => {
    const { calls } = renderAdminPage(<CarrierRecordingsPanel access={ALLOWED} />, {
      [CARRIER_RECORDINGS_PATH]: { connected: true, recordings: [ONE], total: 3, as_of: "2026-12-11T00:00:00Z" },
      [`${CARRIER_RECORDINGS_PATH}/rec-1`]: ONE,
      [`DELETE ${CARRIER_RECORDINGS_PATH}/rec-1`]: ONE,
    });
    expect(await screen.findByText("Showing 1 of 3.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Delete this recording" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Look at it" }));
    expect(await screen.findByText("Deleting it at Plivo is permanent.")).toBeTruthy();
    expect(screen.getByText("normal, mp3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Delete this recording" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    const sent = calls.find((c) => c.method === "DELETE");
    expect(sent?.headers["X-Confirm-Action"]).toBe(deleteCarrierRecordingConfirmation("rec-1"));
  });

  it("renders nothing for an operator without the permission", () => {
    const { container } = renderAdminPage(
      <CarrierRecordingsPanel access={{ allowed: false, reason: "Needs ops:manage." }} />,
      {},
    );
    expect(container.textContent).toBe("");
  });
});
