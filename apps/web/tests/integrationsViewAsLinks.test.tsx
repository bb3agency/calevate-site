import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import DevelopersPage from "@/app/c/[slug]/integrations/developers/page";
import IntegrationsPage from "@/app/c/[slug]/integrations/page";

import { renderClientPage } from "./harness";
import { WHATSAPP_OFF_ROUTES } from "./fixtures/whatsapp";

/**
 * An operator viewing an account (D-22) moves between Integrations and its API keys screen
 * without losing the view: a link that drops `view=admin` lands on a page that builds a
 * CLIENT session the operator does not hold, and the client sign-in follows.
 */

const OPERATOR = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["org:read", "org:manage"],
  impersonating: true,
  withheld_acts: [],
  organization: { id: "o1", name: "Sri Clinic", slug: "acme", status: "active" },
};

function viewAs(link: HTMLElement): string | null {
  return new URL(link.getAttribute("href") ?? "", "https://app.calevate.tech").searchParams.get("view");
}

beforeEach(() => {
  window.history.replaceState(null, "", "/c/acme/integrations?view=admin");
});

describe("integrations links in an operator's view-as session", () => {
  it("keeps the view on the way to the API keys", async () => {
    await renderClientPage(<IntegrationsPage />, {
      "/v1/me": OPERATOR,
      "/v1/integrations/credentials": [],
      ...WHATSAPP_OFF_ROUTES,
      "/v1/integrations/connections/status": {
        google_calendar: false,
        google_sheets: false,
        zoho_crm: false,
        hubspot: false,
      },
      "/v1/integrations/endpoints": [],
      "/v1/integrations/deliveries": [],
      "/v1/integrations/events": { events: ["call.completed"], sheets_delivery_available: false },
    });
    const link = await screen.findByRole("link", { name: "API keys" });
    expect(viewAs(link)).toBe("admin");
  });

  it("keeps the view on the way back from the API keys", async () => {
    await renderClientPage(<DevelopersPage />, {
      "/v1/me": OPERATOR,
      "/v1/api-keys": { keys: [], api_versions: [], grantable_scopes: [] },
      "/v1/api-keys/activity": { requests: [] },
    });
    for (const name of ["Integrations", "Webhooks"]) {
      const link = await screen.findByRole("link", { name });
      expect(viewAs(link), name).toBe("admin");
    }
  });
});

describe("the API keys screen for someone who is not the owner", () => {
  it("says who can open it once, and asks for nothing the server refuses", async () => {
    window.history.replaceState(null, "", "/c/acme/integrations/developers");
    const { calls } = await renderClientPage(<DevelopersPage />, {
      "/v1/me": { ...OPERATOR, role: "staff", permissions: ["org:read"], impersonating: false },
    });
    expect(await screen.findByText("Only an account owner can make or stop API keys.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls.filter((call) => call.path.startsWith("/v1/api-keys"))).toEqual([]);
  });
});
