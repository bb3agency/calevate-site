import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { RefundInFlight } from "@/lib/api/wallet";

import { hubUsageIdle, renderBillingHub } from "./billingHub";
import { prepaidWallet } from "./fixtures/sharedReads";

/** Refunds asked for and not yet processed, on the client's billing screen. */

const ME = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["wallet:read", "billing:read", "org:read", "org:manage"],
  impersonating: false,
  withheld_acts: [],
  organization: { id: "o1", name: "Sri Clinic", slug: "acme", status: "active" },
};

function routes(refunds: RefundInFlight[]) {
  return {
    ...hubUsageIdle(),
    "/v1/me": ME,
    "/v1/billing/wallet": prepaidWallet(),
    "/v1/billing/wallet/ledger?limit=50": { entries: [], payments: [] },
    "/v1/billing/wallet/topups": [],
    "/v1/billing/topups/packs": { packs: [] },
    "/v1/billing/wallet/refunds": refunds,
  };
}

describe("refunds on the way", () => {
  it("shows each refund in flight with the amount to the paisa and when it reaches the client", async () => {
    const { container } = await renderBillingHub(
      routes([
        {
          amount_inr: "1178.50",
          requested_at: "2026-12-10T06:30:00Z",
          reaches_you_within_working_days: 7,
          set_aside: true,
        },
      ]),
    );
    expect(await screen.findByText("Refunds on the way")).toBeTruthy();
    expect(container.textContent).toContain("₹1,178.50");
    expect(container.textContent).toContain("Set aside from your balance.");
    expect(container.textContent).toContain("Reaches you within 7 working days.");
  });

  it("does not claim a refund asked for before refunds were held is set aside", async () => {
    const { container } = await renderBillingHub(
      routes([
        {
          amount_inr: "500.00",
          requested_at: "2026-12-10T06:30:00Z",
          reaches_you_within_working_days: 7,
          set_aside: false,
        },
      ]),
    );
    expect(await screen.findByText("Refunds on the way")).toBeTruthy();
    expect(container.textContent).not.toContain("Set aside from your balance.");
  });

  it("draws nothing when no refund is in flight", async () => {
    const { container } = await renderBillingHub(routes([]));
    await screen.findByText("Calling credit");
    expect(container.textContent).not.toContain("Refunds on the way");
  });
});
