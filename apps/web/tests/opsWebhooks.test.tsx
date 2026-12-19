import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { WebhooksPanel } from "@/app/admin/ops/WebhooksPanel";
import {
  CONNECT_RESEND_CONFIRMATION,
  WEBHOOKS_PATH,
  type VendorWebhook,
} from "@/lib/api/vendorWebhooks";

import { renderAdminPage } from "./harness";

/** The addresses vendors call us on: state at a glance, the set-up behind one press. */

const RAZORPAY: VendorWebhook = {
  key: "razorpay",
  name: "Razorpay payments",
  purpose: "Credits a client's top-up the moment it is paid.",
  state: "receiving",
  base: "https://api.example.test",
  path: "/hooks/v1/razorpay",
  set_by: "vendor",
  where: "Razorpay, Accounts & Settings, Webhooks.",
  missing: [],
  events: ["payment.captured", "refund.processed"],
  secret_key: "razorpay_webhook_secret",
  heard_known: true,
  last_received_at: "2026-12-19T05:00:00Z",
  last_refused_at: null,
  last_refused_why: null,
  refused_in_a_row: 0,
  quiet_since: null,
  testable: true,
};
const RESEND: VendorWebhook = {
  ...RAZORPAY,
  key: "resend",
  name: "Resend email reports",
  purpose: "Tells us when an email bounced.",
  state: "not_set_up",
  path: "/hooks/v1/resend",
  set_by: "press",
  missing: ["resend_webhook_secret"],
  last_received_at: null,
  testable: false,
};
const ALLOWED = { allowed: true, reason: null };

/** The fold remembers how it was left, so a test before this one may have opened it. */
function openFold() {
  const fold = screen.getByRole("button", { name: /^Webhooks/ });
  if (fold.getAttribute("aria-expanded") !== "true") fireEvent.click(fold);
}

describe("WebhooksPanel", () => {
  it("shows each state closed, and the address, events and test once opened", async () => {
    const { calls } = renderAdminPage(<WebhooksPanel access={ALLOWED} />, {
      [WEBHOOKS_PATH]: { webhooks: [RAZORPAY, RESEND] },
      [`POST ${WEBHOOKS_PATH}/razorpay/test`]: {
        outcome: "blocked",
        status: 403,
        detail: "Something in front of the app answered 403.",
      },
    });
    expect(await screen.findByText("1 of 2 set up")).toBeTruthy();
    openFold();
    expect(screen.queryByText("https://api.example.test/hooks/v1/razorpay")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open Razorpay payments" }));
    expect(screen.getByText("https://api.example.test/hooks/v1/razorpay")).toBeTruthy();
    expect(screen.getByText("payment.captured")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Test the address" }));
    expect(await screen.findByText("Something in front of the app answered 403.")).toBeTruthy();
    expect(screen.queryByText(/This tests our side/)).toBeNull();
    expect(calls.some((c) => c.method === "POST")).toBe(true);
  });

  it("opens by itself when a vendor is being refused, and says why", async () => {
    renderAdminPage(<WebhooksPanel access={ALLOWED} />, {
      [WEBHOOKS_PATH]: {
        webhooks: [
          {
            ...RAZORPAY,
            state: "refusing",
            refused_in_a_row: 4,
            last_refused_at: "2026-12-19T06:00:00Z",
            last_refused_why: "The secret there and here are not the same.",
          },
        ],
      },
    });
    expect(await screen.findByText("1 to fix")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open Razorpay payments" }));
    expect(screen.getByText("The secret there and here are not the same.")).toBeTruthy();
  });

  it("connects Resend with a key that is sent once and cleared", async () => {
    const { calls } = renderAdminPage(<WebhooksPanel access={ALLOWED} />, {
      [WEBHOOKS_PATH]: { webhooks: [RESEND] },
      [`POST ${WEBHOOKS_PATH}/resend/connect`]: {
        result: "created",
        address: "https://api.example.test/hooks/v1/resend",
      },
    });
    await screen.findByText("0 of 1 set up");
    openFold();
    fireEvent.click(screen.getByRole("button", { name: "Open Resend email reports" }));
    expect(screen.getByText("resend_webhook_secret", { selector: "p span" })).toBeTruthy();
    const field = screen.getByLabelText(/Resend key with Full access/) as HTMLInputElement;
    expect(field.type).toBe("password");
    fireEvent.change(field, { target: { value: " re_once " } });
    fireEvent.click(screen.getByRole("button", { name: "Connect Resend" }));
    expect(await screen.findByText(/Made in Resend/)).toBeTruthy();
    expect(field.value).toBe("");
    const sent = calls.find((c) => c.method === "POST");
    expect(sent?.headers["X-Confirm-Action"]).toBe(CONNECT_RESEND_CONFIRMATION);
    await waitFor(() => expect(JSON.stringify(sent)).toContain("re_once"));
  });

  it("says when the record could not be read, not that nothing was heard", async () => {
    renderAdminPage(<WebhooksPanel access={ALLOWED} />, {
      [WEBHOOKS_PATH]: { webhooks: [{ ...RAZORPAY, heard_known: false, last_received_at: null }] },
    });
    expect(await screen.findByText("The record could not be read.")).toBeTruthy();
  });

  it("renders nothing for an operator without the permission", () => {
    const { container } = renderAdminPage(
      <WebhooksPanel access={{ allowed: false, reason: "Needs ops:manage." }} />,
      {},
    );
    expect(container.textContent).toBe("");
  });
});
