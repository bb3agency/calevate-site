import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  LeadCallPermission,
  permissionWords,
} from "@/app/c/[slug]/leads/[leadId]/LeadCallPermission";
import type { LeadCallPermission as Permission } from "@/lib/api/callConsent";
import type { Me, Session } from "@/lib/api/client";

import { problem, renderClientPage } from "./harness";

const SESSION: Session = { orgSlug: "acme" };
const PHONE = "+919876543210";
const PATH = "/v1/compliance/call-consent/leads/lead-a";
const RECORD = "POST /v1/compliance/call-consent";

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["leads:read", "leads:dispatch"],
  impersonating: false,
  withheld_acts: [],
  organization: { id: "o1", name: "Sri Motors", slug: "acme", status: "active" },
};

const NONE: Permission = {
  status: "none",
  captured_at: null,
  expires_at: null,
  do_not_call: false,
  permission_needed: true,
};

function mount(routes: Record<string, unknown>, calls = [{ id: "call-1", at: "2026-12-01T05:00:00Z" }]) {
  return renderClientPage(
    <LeadCallPermission
      session={SESSION}
      leadId="lead-a"
      phone={PHONE}
      calls={calls}
      doNotCallHref="/c/acme/do-not-call"
    />,
    { "/v1/me": ME, ...routes },
  );
}

describe("permission to call one person", () => {
  it("says what stands, and offers to record a yes only where one would count", () => {
    const now = Date.parse("2026-12-14T00:00:00Z");
    expect(permissionWords({ ...NONE, permission_needed: false }, now)).toBeNull();
    expect(permissionWords(NONE, now)?.mayRecord).toBe(true);
    expect(permissionWords({ ...NONE, status: "withdrawn" }, now)?.mayRecord).toBe(true);
    const agreed: Permission = { ...NONE, status: "granted", captured_at: "2026-12-01T05:00:00Z" };
    expect(permissionWords(agreed, now)?.mayRecord).toBe(false);
    const ended = permissionWords({ ...agreed, expires_at: "2026-12-10T00:00:00Z" }, now);
    expect(ended?.text).toMatch(/ended/);
    expect(ended?.mayRecord).toBe(true);
    // The do-not-call list wins over a yes.
    expect(permissionWords({ ...agreed, do_not_call: true }, now)?.mayRecord).toBe(false);
  });

  it("records the call they agreed on, with the number in the body and not the address", async () => {
    const { calls } = await mount({ [PATH]: NONE, [RECORD]: { ...NONE, status: "granted", source: "inbound_call_verbal" } });
    fireEvent.click(await screen.findByRole("button", { name: "They agreed" }));
    // Proof is asked for before anything is sent.
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/It is the proof/)).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.change(screen.getByLabelText("When in the call"), { target: { value: " 02:14 " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const sent = calls.find((c) => c.method === "POST");
    expect(JSON.parse(sent?.body ?? "null")).toEqual({
      phone: PHONE,
      status: "granted",
      source: "inbound_call_verbal",
      call_id: "call-1",
      evidence: { transcript_span: "02:14" },
    });
    expect(calls.every((c) => !c.path.includes("9876543210"))).toBe(true);
  });

  it("does not offer a call as proof where there is none, and shows a refusal in the dialog", async () => {
    await mount(
      {
        [PATH]: NONE,
        [RECORD]: problem(422, { title: "You can ask them again later", status: 422 }),
      },
      [],
    );
    fireEvent.click(await screen.findByRole("button", { name: "They agreed" }));
    expect(screen.queryByRole("option", { name: "On a call" })).toBeNull();
    fireEvent.change(screen.getByLabelText("How did they agree?"), { target: { value: "offline_form_optin" } });
    fireEvent.change(screen.getByLabelText("Form number"), { target: { value: "REG-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("You can ask them again later")).toBeTruthy();
    // What was typed is kept for the next try.
    expect((screen.getByLabelText("Form number") as HTMLInputElement).value).toBe("REG-1");
  });

  it("holds the button for someone who may not record it, and says why", async () => {
    await mount({ [PATH]: NONE, "/v1/me": { ...ME, permissions: ["leads:read"] } });
    const button = (await screen.findByRole("button", { name: "They agreed" })) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(true));
  });

  it("says the read failed instead of nothing", async () => {
    await mount({ [PATH]: problem(503, { title: "Service unavailable" }) });
    expect(await screen.findByText("Service unavailable")).toBeTruthy();
  });

  it("points a person on the do-not-call list to that list", async () => {
    await mount({ [PATH]: { ...NONE, do_not_call: true } });
    expect((await screen.findByRole("link", { name: "Do-not-call list" })).getAttribute("href")).toContain("/do-not-call");
    expect(screen.queryByRole("button", { name: "They agreed" })).toBeNull();
  });
});
