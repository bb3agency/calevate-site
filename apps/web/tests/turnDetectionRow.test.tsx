import { act, fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TurnDetectionRow } from "@/app/admin/tenants/[tenantId]/agents/[agentId]/prompt/sections/turnDetection";

import { agentTurnDetection } from "./fixtures/sharedReads";
import { renderAdminPage } from "./harness";

const PATH = "/v1/admin/tenants/t1/agents/agent-1/turn-detection";

async function opened(state: object) {
  renderAdminPage(
    <TurnDetectionRow
      tenantId="t1"
      agentId="agent-1"
      write={{ allowed: true, refused: false, reason: null }}
    />,
    { [PATH]: { ...agentTurnDetection("agent-1"), ...state } },
  );
  await act(async () => {
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
  });
  return screen.getAllByRole("radio").map((option) => option.textContent || option.getAttribute("aria-label"));
}

describe("turn detection for one agent", () => {
  it("offers only the ways the engine in use tells apart", async () => {
    const offered = await opened({ modes: ["timer", "ear", "timer_v2"] });
    expect(offered).toEqual(["Console", "Silence", "Ear", "Silence + check"]);
  });

  it("says the pause only where it counts", async () => {
    await opened({ turn_detection_effective: "timer_v2", uses_pause: true });
    expect(screen.getByText(/^Silence \+ check · pause 0\.25 s/)).toBeTruthy();
  });

  it("says it does not where the engine is sent none", async () => {
    await opened({ turn_detection_effective: "timer_v2", uses_pause: false });
    expect(screen.getByText("Silence + check · pause not used")).toBeTruthy();
  });
});
