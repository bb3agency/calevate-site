import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { Suspense } from "react";
import { describe, expect, it } from "vitest";

import EngineSetupPage from "@/app/admin/ops/engine/[engine]/page";
import { answerAddressConfirmation, moveOneConfirmation } from "@/lib/api/engineSetup";
import type { EngineSwitch } from "@/lib/api/engineSwitch";

import { ENGINE_SWITCH, SETUP_AGENTS, SETUP_VOICES, SWITCH_PREVIEW } from "./engineSwitchFixture";
import { renderAdminPage } from "./harness";

/**
 * Getting one engine ready (D-1097). `tests/engine_setup_routes_test.py` owns what each write
 * does; here: the controls that finish a step are in the step, and an engine is tried with one
 * agent without switching anybody.
 */

const BASE = "/v1/ops/engine-setup/pipecat";
const NOT_READY: EngineSwitch = { ...ENGINE_SWITCH, run: null };
/** Read by the steps on the page that this file is not about. */
const AROUND = {
  "/v1/admin/me": {
    admin_id: "a1",
    role: "superadmin",
    permissions: ["platform:config", "platform:secrets"],
    mfa_verified: true,
  },
  "/v1/ops/config": { fields: [], sections: [], version: 1, stale: false },
  "/v1/ops/secrets": { secrets: [] },
};

function ready(): EngineSwitch {
  return {
    ...ENGINE_SWITCH,
    run: null,
    engines: ENGINE_SWITCH.engines.map((engine) =>
      engine.engine === "pipecat"
        ? { ...engine, ready: true, checks: engine.checks.map((c) => ({ ...c, ok: true, missing: null })) }
        : engine,
    ),
  };
}

async function open(routes: Parameters<typeof renderAdminPage>[1]) {
  let page: ReturnType<typeof renderAdminPage> | undefined;
  await act(async () => {
    page = renderAdminPage(
      <Suspense>
        <EngineSetupPage params={Promise.resolve({ engine: "pipecat" })} />
      </Suspense>,
      { ...AROUND, ...routes },
    );
  });
  if (!page) throw new Error("the page did not render");
  return page;
}

describe("the engine set-up page", () => {
  it("builds the confirmations the API expects", () => {
    expect(answerAddressConfirmation("pipecat")).toBe("show_answer_address:pipecat");
    expect(moveOneConfirmation("bolna")).toBe("move_agent_to_engine:bolna");
  });

  it("puts a voice on offer from the step that needs one", async () => {
    const { calls } = await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`PUT ${BASE}/voices`]: { ...SETUP_VOICES, offered: 1 },
    });
    expect(await screen.findByText(/1 of 3 done/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("switch", { name: /Kavitha/ }));
    await waitFor(() => {
      const sent = calls.find((r) => r.method === "PUT" && r.path.endsWith("/voices"));
      expect(JSON.parse(sent?.body ?? "null")).toEqual({
        voice_id: SETUP_VOICES.voices[0]?.voice_id,
        offered: true,
      });
    });
  });

  it("does not offer to move an agent before the engine is ready", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
    });
    expect(await screen.findByText("Finish the steps above first.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Move this agent" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Switch to/ })).toBeNull();
  });

  it("brings a tried agent back to the engine in use", async () => {
    const { calls } = await open({
      "/v1/ops/engine-switch": ready(),
      "/v1/ops/engine-switch/preview?to=pipecat": SWITCH_PREVIEW,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: SETUP_AGENTS,
      "POST /v1/ops/engine-setup/bolna/agents": { moved: true },
    });
    const here = await screen.findByRole("list", { name: "Agents on Our own call loop" });
    fireEvent.click(within(here).getByRole("button", { name: "Move Front desk back to Bolna" }));
    await waitFor(() => {
      const sent = calls.find((r) => r.method === "POST" && r.path.endsWith("/bolna/agents"));
      const agent = SETUP_AGENTS.agents[0];
      expect(JSON.parse(sent?.body ?? "null")).toEqual({
        tenant_id: agent?.tenant_id,
        agent_id: agent?.agent_id,
      });
    });
  });
});
