import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import DevelopersPage from "@/app/c/[slug]/integrations/developers/page";

import { problem, renderClientPage, stillLoading } from "./harness";

/**
 * "Recent requests" on the API keys screen keeps §52's three branches: a skeleton while the
 * read is in flight, a refusal when it fails, and "Nothing yet" only on an answer.
 */

const OWNER = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["org:read", "org:manage"],
  impersonating: false,
  withheld_acts: [],
  organization: null,
};

const KEYS = { keys: [], api_versions: [], grantable_scopes: [] };

describe("recent API requests", () => {
  it("shows a skeleton while the requests are loading, never a bare section", async () => {
    await renderClientPage(<DevelopersPage />, {
      "/v1/me": OWNER,
      "/v1/api-keys": KEYS,
      "/v1/api-keys/activity": stillLoading(),
    });
    await screen.findByText("No keys yet.");
    expect(screen.getByText("Loading recent requests…")).toBeTruthy();
    expect(screen.queryByText("Nothing yet.")).toBeNull();
  });

  it("says the read failed rather than showing an empty list", async () => {
    await renderClientPage(<DevelopersPage />, {
      "/v1/me": OWNER,
      "/v1/api-keys": KEYS,
      "/v1/api-keys/activity": problem(503, { title: "Requests unavailable" }),
    });
    expect(await screen.findByText("Requests unavailable")).toBeTruthy();
    expect(screen.queryByText("Nothing yet.")).toBeNull();
  });
});

const ONE_KEY = {
  id: "k1",
  name: "Website",
  state: "active",
  display_prefix: "cvk_live_ab",
  scopes: [],
  agent_ids: null,
  api_version: "2026-11-01",
  created_at: "2026-11-01T00:00:00Z",
  expires_at: "2027-11-01T00:00:00Z",
  ip_cidrs: null,
  last_used_at: null,
  rate_per_minute: null,
  revoked_at: null,
  health: { requests_24h: 1, failed_24h: 0, last_rate_limited_at: null },
};

describe("API key health and the make-a-key drawer", () => {
  it("says one request, not one requests", async () => {
    await renderClientPage(<DevelopersPage />, {
      "/v1/me": OWNER,
      "/v1/api-keys": { ...KEYS, keys: [ONE_KEY] },
      "/v1/api-keys/activity": { requests: [] },
    });
    expect(await screen.findByText(/Last 24 hours: 1 request, 0 refused/)).toBeTruthy();
  });

  it("opens the drawer again without the refusal of the try that was closed", async () => {
    await renderClientPage(<DevelopersPage />, {
      "/v1/me": OWNER,
      "/v1/api-keys": KEYS,
      "/v1/api-keys/activity": { requests: [] },
      "POST /v1/api-keys": problem(422, { title: "That name is taken" }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Make a key" }));
    fireEvent.change(await screen.findByLabelText(/name/i), { target: { value: "Website" } });
    fireEvent.click(screen.getByRole("button", { name: "Make the key" }));
    expect(await screen.findByText("That name is taken")).toBeTruthy();
    const drawer = screen.getByRole("dialog", { name: "Make an API key" });
    fireEvent.click(within(drawer).getAllByRole("button", { name: "Close" })[0]!);
    fireEvent.click(await screen.findByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(screen.queryByText("That name is taken")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Make a key" }));
    await screen.findByRole("button", { name: "Make the key" });
    expect(screen.queryByText("That name is taken")).toBeNull();
  });
});
