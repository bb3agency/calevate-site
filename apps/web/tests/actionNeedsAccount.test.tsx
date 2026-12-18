import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Actions } from "@/app/c/[slug]/agents/actions/Actions";
import type { ActionTool, ActionsSettings, IntegrationCredential } from "@/lib/api/actions";
import { useClientSession } from "@/lib/api/session";

import { OWNER_ME } from "./fixtures/sharedReads";
import { noReply, renderClientPage } from "./harness";

/**
 * AN ACTION WITH NO ACCOUNT. The server refuses to save one (`action_credential_required`),
 * so the form does not offer "Turn it on" until an account is chosen, and a stored action
 * that lost its account offers the one press that fixes it beside the sentence saying so.
 */

const ZOHO: IntegrationCredential = {
  id: "cred-zoho",
  kind: "zoho_crm",
  label: "sri@example.in",
  last_four: "e.in",
  non_secret: null,
  version: 1,
  created_at: "2026-09-01T04:00:00Z",
  updated_at: "2026-09-01T04:00:00Z",
};

const CRM: ActionTool = {
  id: "tool-crm",
  agent_id: "agent-1",
  name: "save_to_crm",
  kind: "crm",
  provider: "zoho",
  trigger: "during_call",
  description: "Saves the caller as a lead in the CRM.",
  enabled: true,
  params: [],
  config: { module: "Leads", fields: [] },
  credential_id: null,
  pre_call_message: null,
};

const EMPTY: ActionsSettings = { api_actions_enabled: true, calendar_available: true, tools: [] };

function Panel() {
  const session = useClientSession();
  return <Actions agentId="agent-1" session={session} />;
}

function routes(credentials: IntegrationCredential[], settings: ActionsSettings) {
  return {
    "/v1/me": OWNER_ME,
    "/v1/agents/agent-1/actions": settings,
    "/v1/agents/agent-1/actions/tool-crm/log": [],
    "/v1/integrations/credentials": credentials,
    "/v1/integrations/connections/status": {
      google_calendar: false,
      google_sheets: false,
      zoho_crm: true,
      hubspot: false,
      sheets_share_with: null,
    },
    "POST /v1/agents/agent-1/actions": {},
    // The captured details the form offers; not what these tests are about.
    "/v1/agents/agent-1": noReply(),
  };
}

describe("setting up an action that needs an account", () => {
  it("holds Turn it on, says why, and sends nothing while no account is chosen", async () => {
    const { calls } = await renderClientPage(<Panel />, routes([], EMPTY));
    fireEvent.click(await screen.findByRole("button", { name: /Save callers to Zoho/ }));

    const turnOn = await screen.findByRole("button", { name: "Turn it on" });
    expect(turnOn.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText(/Choose an account first\./)).toBeTruthy();

    fireEvent.click(turnOn);
    await new Promise((settle) => setTimeout(settle, 0));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("offers Turn it on once an account is there", async () => {
    await renderClientPage(<Panel />, routes([ZOHO], EMPTY));
    fireEvent.click(await screen.findByRole("button", { name: /Save callers to Zoho/ }));
    await screen.findByText("Zoho · sri@example.in");
    const turnOn = screen.getByRole("button", { name: "Turn it on" });
    await waitFor(() => expect(turnOn.getAttribute("aria-disabled")).toBeNull());
    expect(screen.queryByText(/Choose an account first\./)).toBeNull();
  });
});

describe("a stored action that is not connected", () => {
  it("puts the one fix beside the problem, and it opens the action's form", async () => {
    await renderClientPage(<Panel />, routes([], { ...EMPTY, tools: [CRM] }));
    fireEvent.click(await screen.findByRole("button", { name: /Manage Save callers/ }));

    expect(await screen.findByText(/Not connected\. It won.t work until fixed\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Choose an account" }));
    expect(await screen.findByRole("heading", { name: "Change the settings" })).toBeTruthy();
  });
});
