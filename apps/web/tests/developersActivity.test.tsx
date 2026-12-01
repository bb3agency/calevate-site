import { screen } from "@testing-library/react";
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
