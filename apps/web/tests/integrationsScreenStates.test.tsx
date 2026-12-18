import { render as renderPlain, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import IntegrationsPage from "@/app/c/[slug]/integrations/page";
import { AuthHeading } from "@/components/authPage";

import { problem, renderClientPage, type Routes } from "./harness";
import { WHATSAPP_OFF_ROUTES } from "./fixtures/whatsapp";

/**
 * What the Integrations screen shows around its lists: one question per service row, a
 * named failure in every panel whose read failed, one refusal per failed card, and no
 * filters over a log that has nothing to filter.
 */

const OWNER = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["org:read", "org:manage", "calls:read_raw"],
  impersonating: false,
  withheld_acts: [],
  organization: { id: "o1", name: "Sri Clinic", slug: "acme", status: "active" },
};

const ENDPOINT = {
  id: "0192f0aa-5555-7000-8000-000000000001",
  kind: "webhook",
  url: "https://crm.example.com/hook",
  events: ["lead.created"],
  active: true,
  paused_at: null,
  include_raw_phone: false,
  secret_fingerprint: "ab12",
  previous_secret_expires_at: null,
  created_at: "2026-12-01T09:00:00Z",
};

function render(over: Partial<Routes> = {}) {
  return renderClientPage(<IntegrationsPage />, {
    "/v1/me": OWNER,
    "/v1/integrations/credentials": [],
    ...WHATSAPP_OFF_ROUTES,
    "/v1/integrations/connections/status": {
      google_calendar: false,
      google_sheets: true,
      zoho_crm: true,
      hubspot: false,
    },
    "/v1/integrations/endpoints": [ENDPOINT],
    "/v1/integrations/deliveries": [],
    "/v1/integrations/events": { events: ["lead.created"], sheets_delivery_available: true },
    ...over,
  });
}

const FAILED = problem(503, { title: "Unavailable", detail: "Try again." });

describe("the accounts list", () => {
  it("asks one question per service: why not yet while it is off, why once it is on", async () => {
    await render();
    const list = (await screen.findByText("Google Calendar")).closest("ul");
    expect(list).not.toBeNull();
    const rows = within(list as HTMLElement).getAllByRole("listitem");
    const questions = rows.map((row) =>
      within(row)
        .getAllByRole("button")
        .map((b) => b.textContent?.trim())
        .filter((t) => t === "Why?" || t === "Why not yet?"),
    );
    expect(questions).toEqual([["Why not yet?"], ["Why?"], ["Why?"], ["Why not yet?"]]);
  });
});

describe("the keys panel", () => {
  it("names a failed read instead of standing empty", async () => {
    await render({ "/v1/integrations/credentials": FAILED });
    expect(await screen.findByText("Your keys did not load.")).toBeTruthy();
    expect(screen.queryByText("No keys yet.")).toBeNull();
  });
});

describe("send results to", () => {
  it("says a failure once when the destinations and the event list both fail", async () => {
    await render({ "/v1/integrations/endpoints": FAILED, "/v1/integrations/events": FAILED });
    const card = (await screen.findByRole("heading", { name: "Send results to" })).closest("section");
    expect(card).not.toBeNull();
    await within(card as HTMLElement).findByText("Try again.");
    expect(within(card as HTMLElement).getAllByText("Try again.")).toHaveLength(1);
  });
});

describe("recent deliveries", () => {
  it("shows no filters while there is no destination to filter by", async () => {
    await render({ "/v1/integrations/endpoints": [] });
    expect(await screen.findByText("Nothing sent yet.")).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Result" })).toBeNull();
  });

  it("keeps the filters once a destination exists", async () => {
    await render();
    expect(await screen.findByRole("combobox", { name: "Result" })).toBeTruthy();
  });
});

describe("an auth heading", () => {
  it("keeps a hyphenated word on one line without changing the words", () => {
    renderPlain(<AuthHeading title="Google sign-in was cancelled" />);
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading.textContent).toBe("Google sign-in was cancelled");
    expect(within(heading).getByText("sign-in").className).toContain("whitespace-nowrap");
  });
});
