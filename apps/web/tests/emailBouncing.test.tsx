import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { EmailBouncing } from "@/app/c/[slug]/settings/alerts/EmailBouncing";

import { renderClientPage, type ApiCall } from "./harness";
import { OWNER_ME } from "./fixtures/sharedReads";

/**
 * AN ADDRESS OUR EMAIL SERVICE STOPPED DELIVERING TO (D-1130): one short line per address, one
 * button to try again, the reason behind "Why?", no provider named, and nothing at all while
 * every address is fine.
 */

const BOUNCING = {
  bouncing: [{ address: "owner@rytu.in", reason: "bounced", since: "2026-12-18T10:00:00Z" }],
};

describe("emails that bounce", () => {
  it("says nothing while no address bounces", async () => {
    const { calls } = await renderClientPage(<EmailBouncing canWrite reason={null} />, {
      "/v1/me": OWNER_ME,
      "/v1/notifications/email-health": { bouncing: [] },
    });
    await waitFor(() => expect(calls.some((c) => c.path.includes("email-health"))).toBe(true));
    expect(screen.queryByText(/are bouncing/)).toBeNull();
  });

  it("names the address, explains behind Why?, and tries again on one press", async () => {
    let cleared = false;
    const { calls } = await renderClientPage(<EmailBouncing canWrite reason={null} />, {
      "/v1/me": OWNER_ME,
      "/v1/notifications/email-health": BOUNCING,
      "POST /v1/notifications/email-health/retry": (call: ApiCall) => {
        cleared = true;
        expect(JSON.parse(call.body ?? "{}")).toEqual({ address: "owner@rytu.in" });
        return { bouncing: [] };
      },
    });
    expect(await screen.findByText("Emails to owner@rytu.in are bouncing")).toBeTruthy();
    expect(screen.getByText("Why?")).toBeTruthy();
    expect(screen.queryByText(/resend/i)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(cleared).toBe(true));
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByText(/are bouncing/)).toBeNull());
  });

  it("keeps the button for someone who may not change it, disabled with the reason", async () => {
    await renderClientPage(<EmailBouncing canWrite={false} reason="Only the owner can do this" />, {
      "/v1/me": OWNER_ME,
      "/v1/notifications/email-health": BOUNCING,
    });
    const button = await screen.findByRole("button", { name: "Try again" });
    expect(button.hasAttribute("disabled")).toBe(true);
    expect(button.getAttribute("title")).toBe("Only the owner can do this");
  });
});
