import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PipecatCloudPanel } from "@/app/admin/ops/PipecatCloudPanel";
import {
  PIPECAT_CLOUD_PATH,
  type PipecatCloudAgent,
  type PipecatCloudOverview,
} from "@/lib/api/pipecatCloud";

import { renderAdminPage } from "./harness";

/** Our call loop as Pipecat Cloud reports it: shown only when the loop runs there. */

const ALLOWED = { allowed: true, reason: null };

const AGENT: PipecatCloudAgent = {
  name: "calevate-voice-worker",
  region: "ap-south",
  ready: true,
  available: true,
  min_agents: 1,
  max_agents: 10,
  active_sessions: 2,
  agent_profile: "agent-1x",
  phase: "Ready",
  ready_replicas: 3,
  image: "calevate-voice-worker:0.12.0",
  secret_sets: ["calevate-loop"],
  health: { ready: true, state: "Healthy", restart_count: 4, message: null },
  updated_at: "2026-12-12T05:00:00Z",
};

const HOSTED: PipecatCloudOverview = {
  runs_on: "pipecat_cloud",
  agent_name: "calevate-voice-worker",
  organization: "org",
  region: "ap-south",
  connected: true,
  agent: AGENT,
  active_total: 2,
  active: [],
  secret_set: { name: "calevate-loop", region: "ap-south", status: "ready", keys: [], error: null },
  warm_cost: {
    warm_instances: 1,
    reserved_minutes_per_day: 1440,
    usd_per_day: null,
    usd_per_active_min: null,
    usd_per_reserved_min: null,
  },
};

describe("PipecatCloudPanel", () => {
  it("asks nothing of Pipecat Cloud while the loop runs on our own server", async () => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: { runs_on: "own_server", active: [] },
    });
    expect(await screen.findByText(/runs on our own server/)).toBeTruthy();
  });

  it("shows the ready instances, their restarts and the image running", async () => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, { [PIPECAT_CLOUD_PATH]: HOSTED });
    expect(await screen.findByText("3 · restarted 4 times")).toBeTruthy();
    expect(screen.getByText("calevate-voice-worker:0.12.0")).toBeTruthy();
    expect(screen.getByText("2 of 10")).toBeTruthy();
    expect(screen.getByText(/warm-minute price not attested/)).toBeTruthy();
  });

  it("says nothing about restarts when there were none", async () => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: {
        ...HOSTED,
        agent: { ...AGENT, health: { ...AGENT.health!, restart_count: 0 } },
      },
    });
    expect(await screen.findByText("3")).toBeTruthy();
    expect(screen.queryByText(/restarted/)).toBeNull();
  });

  it("renders nothing for an operator without the permission", () => {
    const { container } = renderAdminPage(
      <PipecatCloudPanel access={{ allowed: false, reason: "Needs ops:manage." }} />,
      {},
    );
    expect(container.textContent).toBe("");
  });
});
