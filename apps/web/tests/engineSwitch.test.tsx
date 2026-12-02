import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import EngineSwitchPage from "@/app/admin/ops/engine/page";
import {
  PAUSE_CONFIRMATION,
  RESUME_CONFIRMATION,
  switchConfirmation,
} from "@/lib/api/engineSwitch";

import { ENGINE_SWITCH, SWITCH_PREVIEW } from "./engineSwitchFixture";
import { renderAdminPage } from "./harness";

/**
 * The engine switch screen (D-1097). `tests/engine_switch_test.py` owns what a switch does;
 * here: an operator is shown what a switch would leave behind before the button opens, each
 * missing thing has its own way to fix it, and each agent not moved its own Try again.
 */

const PATH = "/v1/ops/engine-switch";

describe("the engine switch screen", () => {
  it("builds the confirmations the API expects", () => {
    expect(switchConfirmation("bolna")).toBe("switch_engine:bolna");
    expect([PAUSE_CONFIRMATION, RESUME_CONFIRMATION]).toEqual([
      "pause_engine_switch",
      "resume_engine_switch",
    ]);
  });

  it("says the engine in use is down and offers the one that is ready", async () => {
    renderAdminPage(<EngineSwitchPage />, { [PATH]: ENGINE_SWITCH });
    expect(await screen.findByText(/Bolna is not answering since/)).toBeTruthy();
    const others = screen.getByRole("region", { name: "Other engines" });
    // Only the next thing to do, and the page where every step is done.
    expect(within(others).getByText(/Next: Phone carrier. Missing the Plivo token/)).toBeTruthy();
    expect(
      within(others).getByRole("link", { name: "Set up Our own call loop" }).getAttribute("href"),
    ).toBe("/admin/ops/engine/pipecat");
    expect(within(others).getAllByRole("button", { name: "Switch to this" })).toHaveLength(1);
  });

  it("tries one agent again by its id", async () => {
    const { calls } = renderAdminPage(<EngineSwitchPage />, {
      [PATH]: ENGINE_SWITCH,
      [`POST ${PATH}/retry`]: { queued: 1 },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Try again: Front desk" }));
    await waitFor(() => {
      const sent = calls.find((r) => r.method === "POST" && r.path.endsWith("/retry"));
      expect(JSON.parse(sent?.body ?? "null")).toEqual({ agent_id: ENGINE_SWITCH.run?.failures[0]?.agent_id });
    });
  });

  it("shows what stays behind before it will switch, and asks why", async () => {
    const { calls } = renderAdminPage(<EngineSwitchPage />, {
      [PATH]: ENGINE_SWITCH,
      [`${PATH}/preview?to=thinnest`]: SWITCH_PREVIEW,
      [`POST ${PATH}`]: { ...ENGINE_SWITCH, selected: "thinnest" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Go back to ThinnestAI" }));
    const dialog = await screen.findByRole("dialog", { name: "Switch to ThinnestAI" });
    expect(await within(dialog).findByText("1 number ThinnestAI cannot answer")).toBeTruthy();
    expect(within(dialog).getByText("Kavitha becomes Meera")).toBeTruthy();
    expect(within(dialog).getByText("Free-trial test calls will stop")).toBeTruthy();
    const go = within(dialog).getByRole("button", { name: "Switch to ThinnestAI" });
    expect(go).toHaveProperty("disabled", true);
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "Bolna is down" } });
    fireEvent.click(go);
    await waitFor(() => {
      const sent = calls.find((r) => r.method === "POST" && r.path === PATH);
      expect(JSON.parse(sent?.body ?? "null")).toEqual({ to: "thinnest", reason: "Bolna is down" });
      expect(sent?.headers["X-Confirm-Action"] ?? sent?.headers["x-confirm-action"]).toBe(
        "switch_engine:thinnest",
      );
    });
  });
});
