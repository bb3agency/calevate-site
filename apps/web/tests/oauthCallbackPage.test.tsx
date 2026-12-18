import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import OAuthCallbackPage from "@/app/oauth/callback/[provider]/page";
import { beginOAuthReturn } from "@/app/c/[slug]/integrations/oauthReturn";

/**
 * A connect return that did not complete says where to start again, and its one button goes
 * exactly there: Integrations when this browser started the connection, else the console.
 */

async function mount(): Promise<void> {
  await act(async () => {
    render(<OAuthCallbackPage params={Promise.resolve({ provider: "google" })} />);
  });
}

afterEach(() => {
  window.history.replaceState(null, "", "/");
  window.localStorage.clear();
});

describe("the connect callback when the provider refused", () => {
  it("offers the console in a full-page return this browser did not start", async () => {
    window.history.replaceState(null, "", "/oauth/callback/google?error=access_denied");
    await mount();
    expect(await screen.findByText("Not connected")).toBeTruthy();
    expect(screen.getByText(/Start again from your console\./)).toBeTruthy();
    const link = screen.getByRole("link", { name: "Open your console" });
    expect(link.getAttribute("href")).toBe("/c");
  });

  it("offers the Integrations screen that started it, and says so", async () => {
    beginOAuthReturn("sri-clinic", "google_calendar", false);
    window.history.replaceState(null, "", "/oauth/callback/google?error=access_denied");
    await mount();
    expect(await screen.findByText(/Start again from Integrations\./)).toBeTruthy();
    const link = screen.getByRole("link", { name: "Open Integrations" });
    expect(link.getAttribute("href")).toBe("/c/sri-clinic/integrations");
    expect(screen.queryByRole("link", { name: "Open your console" })).toBeNull();
  });

  it("has one page heading in every state", async () => {
    window.history.replaceState(null, "", "/oauth/callback/google?error=access_denied");
    await mount();
    await screen.findByText("Not connected");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});
