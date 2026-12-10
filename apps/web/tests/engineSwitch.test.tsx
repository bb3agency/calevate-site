import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import EngineSwitchPage from "@/app/admin/ops/engine/page";
import {
  ENGINE_SWITCH_QUERY_KEY,
  PAUSE_CONFIRMATION,
  RESUME_CONFIRMATION,
  SWITCH_PREVIEW_QUERY_KEY,
  switchConfirmation,
} from "@/lib/api/engineSwitch";
import { ALL_LIVE_FAMILIES, familyOf } from "@/lib/live/topics";

import { ENGINE_SWITCH, PIPECAT_READY, SWITCH_NUMBERS, SWITCH_PREVIEW } from "./engineSwitchFixture";
import { renderAdminPage } from "./harness";

/**
 * The engine switch screen (D-1097). `tests/engine_switch_test.py` owns what a switch does;
 * here: an operator is shown what a switch would leave behind before the button opens, each
 * missing thing has its own way to fix it, and each agent not moved its own Try again.
 */

const PATH = "/v1/ops/engine-switch";
const NUMBERS = { [`${PATH}/numbers`]: SWITCH_NUMBERS };

describe("the engine switch screen", () => {
  it("builds the confirmations the API expects", () => {
    expect(switchConfirmation("bolna")).toBe("switch_engine:bolna");
    expect([PAUSE_CONFIRMATION, RESUME_CONFIRMATION]).toEqual([
      "pause_engine_switch",
      "resume_engine_switch",
    ]);
  });

  it("does not ask for the preview again because reading it was announced", () => {
    // Reading it writes the engine's voice list, which the live stream announces as `platform`.
    expect(ALL_LIVE_FAMILIES.has(familyOf([...SWITCH_PREVIEW_QUERY_KEY, "pipecat"]) ?? "")).toBe(false);
    expect(ALL_LIVE_FAMILIES.has(familyOf([...ENGINE_SWITCH_QUERY_KEY]) ?? "")).toBe(true);
  });

  it("says the engine in use is down and what the other one still needs", async () => {
    renderAdminPage(<EngineSwitchPage />, { [PATH]: ENGINE_SWITCH, ...NUMBERS });
    expect(await screen.findByText(/Bolna is not answering since/)).toBeTruthy();
    const others = screen.getByRole("region", { name: "Other engines" });
    // Only the next thing to do, and the page where every step is done.
    expect(within(others).getByText(/Next: Phone carrier. Missing the Plivo token/)).toBeTruthy();
    expect(
      within(others).getByRole("link", { name: "Set up Our own call loop" }).getAttribute("href"),
    ).toBe("/admin/ops/engine/pipecat");
    expect(within(others).queryByRole("button", { name: /Switch to this/ })).toBeNull();
  });

  it("offers the other engine once it is ready", async () => {
    renderAdminPage(<EngineSwitchPage />, { [PATH]: PIPECAT_READY, ...NUMBERS });
    const others = await screen.findByRole("region", { name: "Other engines" });
    expect(
      within(others).getAllByRole("button", { name: "Switch to this: Our own call loop" }),
    ).toHaveLength(1);
  });

  it("counts the clients still to move, and opens the list that says who", async () => {
    renderAdminPage(<EngineSwitchPage />, { [PATH]: ENGINE_SWITCH, ...NUMBERS });
    const left = await screen.findByRole("region", { name: "2 clients not on a new number" });
    expect(
      within(left).getByRole("link", { name: "Open New numbers" }).getAttribute("href"),
    ).toBe("/admin/new-numbers");
  });

  it("tries one agent again by its id", async () => {
    const { calls } = renderAdminPage(<EngineSwitchPage />, {
      [PATH]: ENGINE_SWITCH,
      ...NUMBERS,
      [`POST ${PATH}/retry`]: { queued: 1 },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Try again: Front desk" }));
    await waitFor(() => {
      const sent = calls.find((r) => r.method === "POST" && r.path.endsWith("/retry"));
      expect(JSON.parse(sent?.body ?? "null")).toEqual({ agent_id: ENGINE_SWITCH.run?.failures[0]?.agent_id });
    });
  });

  it("shows an agent asked for again as being tried, and waits for its answer", async () => {
    const run = ENGINE_SWITCH.run;
    if (!run) throw new Error("the fixture has no switch");
    renderAdminPage(<EngineSwitchPage />, {
      ...NUMBERS,
      [PATH]: {
        ...ENGINE_SWITCH,
        run: { ...run, failures: run.failures.map((failure) => ({ ...failure, trying: true })) },
      },
    });
    const button = await screen.findByRole("button", { name: "Try again: Front desk" });
    expect(button.getAttribute("aria-busy") ?? button.getAttribute("aria-disabled") ?? button.hasAttribute("disabled")).toBeTruthy();
  });

  it("names an agent whose new voice has another language's accent, and where to fix it", async () => {
    renderAdminPage(<EngineSwitchPage />, {
      [PATH]: PIPECAT_READY,
      ...NUMBERS,
      "/v1/ops/engine-switch/preview?to=pipecat": {
        ...SWITCH_PREVIEW,
        agents: SWITCH_PREVIEW.agents.map((agent) => ({
          ...agent,
          new_voice_language: "Telugu",
          language: "Hindi",
        })),
      },
    });
    fireEvent.click((await screen.findAllByRole("button", { name: /Switch to/ }))[0]!);
    expect(await screen.findByText("No Hindi voice is switched on for our own call loop")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Choose voices" }).getAttribute("href")).toBe(
      "/admin/ops/engine/pipecat?step=voices",
    );
  });

  it("shows what stays behind before it will switch, and asks why", async () => {
    const { calls } = renderAdminPage(<EngineSwitchPage />, {
      [PATH]: PIPECAT_READY,
      ...NUMBERS,
      [`${PATH}/preview?to=pipecat`]: SWITCH_PREVIEW,
      [`POST ${PATH}`]: { ...PIPECAT_READY, selected: "pipecat" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Go back to our own call loop" }));
    const dialog = await screen.findByRole("dialog", { name: "Switch to our own call loop" });
    expect(await within(dialog).findByText("2 clients with a number our own call loop cannot use")).toBeTruthy();
    expect(within(dialog).getByText("Kavitha becomes Meera")).toBeTruthy();
    expect(within(dialog).getByText("Free-trial test calls will stop")).toBeTruthy();
    const go = within(dialog).getByRole("button", { name: "Switch to our own call loop" });
    expect(go).toHaveProperty("disabled", true);
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "Bolna is down" } });
    fireEvent.click(go);
    await waitFor(() => {
      const sent = calls.find((r) => r.method === "POST" && r.path === PATH);
      expect(JSON.parse(sent?.body ?? "null")).toEqual({ to: "pipecat", reason: "Bolna is down" });
      expect(sent?.headers["X-Confirm-Action"] ?? sent?.headers["x-confirm-action"]).toBe(
        "switch_engine:pipecat",
      );
    });
  });

  it("reads the numbers to replace again once a switch starts, since they follow the engine in use", async () => {
    const { calls } = renderAdminPage(<EngineSwitchPage />, {
      [PATH]: PIPECAT_READY,
      ...NUMBERS,
      [`${PATH}/preview?to=pipecat`]: SWITCH_PREVIEW,
      [`POST ${PATH}`]: {
        ...PIPECAT_READY,
        selected: "pipecat",
        engines: PIPECAT_READY.engines.map((e) => ({ ...e, selected: e.engine === "pipecat" })),
      },
    });
    await screen.findByRole("region", { name: "2 clients not on a new number" });
    const reads = () => calls.filter((r) => r.method === "GET" && r.path === `${PATH}/numbers`).length;
    const before = reads();
    fireEvent.click(await screen.findByRole("button", { name: "Go back to our own call loop" }));
    const dialog = await screen.findByRole("dialog", { name: "Switch to our own call loop" });
    await within(dialog).findByText("2 clients with a number our own call loop cannot use");
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "Bolna is down" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Switch to our own call loop" }));
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
  });
});
