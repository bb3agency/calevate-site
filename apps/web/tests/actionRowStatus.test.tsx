import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TestPanel, ToolRow } from "@/app/c/[slug]/agents/actions/ToolRow";
import type { ActionTool } from "@/lib/api/actions";
import type { Me, Session } from "@/lib/api/client";

import { renderClientPage } from "./harness";

const SESSION: Session = { orgSlug: "acme" };

const OWNER_ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["org:read", "org:manage"],
  impersonating: false,
  withheld_acts: [],
  organization: { id: "o1", name: "Sri Clinic", slug: "acme", status: "active" },
};

const SHEET_ROW: ActionTool = {
  id: "tool-1",
  agent_id: "agent-1",
  name: "save_call",
  kind: "sheets",
  provider: "google",
  trigger: "during_call",
  description: "Saves the call to the sheet.",
  enabled: true,
  params: [],
  config: { operation: "record", spreadsheet_id: "a".repeat(44), worksheet: "Calls", columns: [] },
  credential_id: "cred-1",
  pre_call_message: null,
};

describe("an action whose account was disconnected", () => {
  it("says so on its row, with one button to fix it", async () => {
    await renderClientPage(
      <ToolRow tool={{ ...SHEET_ROW, credential_id: null }} agentId="agent-1" session={SESSION} />,
      { "/v1/me": OWNER_ME },
    );
    expect(await screen.findByText("No account")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Choose an account" })).toBeTruthy();
  });

  it("shows nothing extra while its account is connected", async () => {
    await renderClientPage(<ToolRow tool={SHEET_ROW} agentId="agent-1" session={SESSION} />, {
      "/v1/me": OWNER_ME,
    });
    await screen.findByRole("button", { name: "Manage save_call" });
    expect(screen.queryByText("No account")).toBeNull();
  });
});

describe("a failed test", () => {
  it("names the outcome and the one thing to do, with the raw answer behind Details", async () => {
    await renderClientPage(<TestPanel tool={SHEET_ROW} agentId="agent-1" session={SESSION} />, {
      "/v1/me": OWNER_ME,
      "POST /v1/agents/agent-1/actions/tool-1/test": {
        ok: false,
        status: "sheet_not_shared",
        payload: { error: "sheet_not_shared", status_code: 403 },
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Run test" }));
    expect(await screen.findByText("Sheet not chosen for WHYB Voice")).toBeTruthy();
    expect(screen.getByText("Choose the spreadsheet again in Google's file picker.")).toBeTruthy();
    expect(screen.getByText("Details")).toBeTruthy();
  });
});
