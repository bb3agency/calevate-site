import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PipecatCloudPanel } from "@/app/admin/ops/PipecatCloudPanel";
import {
  PIPECAT_CLOUD_PATH,
  SCALING_CONFIRMATION,
  SECRET_SYNC_CONFIRMATION,
  stopSessionConfirmation,
  type PipecatCloudOverview,
} from "@/lib/api/pipecatCloud";

import { renderAdminPage } from "./harness";

/** The call loop on Pipecat Cloud: silent on our own server; on Pipecat Cloud its calls,
 * instances and secret, each write under the route's own step-up. */

const ALLOWED = { allowed: true, reason: null };
const SESSION = "0d6a2f9e-6d6e-4c37-9c0a-6f5a0b0c1d2e";

const HOSTED: PipecatCloudOverview = {
  runs_on: "pipecat_cloud",
  agent_name: "whyb-voice-worker",
  organization: "org-1",
  region: "ap-south",
  connected: true,
  agent: {
    name: "whyb-voice-worker",
    region: "ap-south",
    ready: true,
    available: true,
    min_agents: 1,
    max_agents: 10,
    active_sessions: 1,
    agent_profile: "agent-1x",
    phase: "Active",
    ready_replicas: 2,
    image: null,
    secret_sets: ["whyb-voice-worker-secrets"],
    health: null,
    updated_at: null,
  },
  active_total: 1,
  active: [
    {
      session_id: SESSION,
      deployment_id: null,
      created_at: "2026-12-11T10:00:00Z",
      ended_at: null,
      bot_start_seconds: 1.5,
      cold_start: false,
      completion_status: null,
      cpu_millicores_p95: null,
      memory_bytes_p95: null,
    },
  ],
  secret_set: {
    name: "whyb-voice-worker-secrets",
    region: "ap-south",
    status: "ready",
    keys: ["WORKER_API_BASE_URL", "WORKER_API_TOKEN"],
    error: null,
  },
  warm_cost: {
    warm_instances: 1,
    reserved_minutes_per_day: 1440,
    usd_per_day: null,
    usd_per_active_min: null,
    usd_per_reserved_min: null,
  },
};

describe("PipecatCloudPanel", () => {
  // The fold remembers that it was opened, also into the next test.
  afterEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("says the loop runs on our own server and shows nothing of Pipecat Cloud", async () => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: { runs_on: "own_server" },
    });
    expect(await screen.findByText(/runs on our own server/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sync secret" })).toBeNull();
  });

  it("shows the calls against the most instances, and says an unattested warm price is one", async () => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, { [PIPECAT_CLOUD_PATH]: HOSTED });
    expect(await screen.findByText("1 of 10")).toBeTruthy();
    expect(screen.getByText(/warm-minute price not attested/)).toBeTruthy();
    // No restarts reported: the ready count stands alone.
    expect(screen.getByText("2")).toBeTruthy();
    expect(screen.queryByText(/restarted/)).toBeNull();
  });

  it("shows the instances' restarts and the image running", async () => {
    const agent = HOSTED.agent!;
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: {
        ...HOSTED,
        agent: {
          ...agent,
          image: "whyb-voice-worker:0.12.0",
          health: { ready: true, state: "Healthy", restart_count: 4, message: null },
        },
      },
    });
    expect(await screen.findByText("2 · restarted 4 times")).toBeTruthy();
    expect(screen.getByText("whyb-voice-worker:0.12.0")).toBeTruthy();
  });

  it.each([
    [HOSTED.agent!, "ready", "Syncing redeploys the loop. Sync between calls."],
    [null, "ready", "Saved. It takes effect when the loop is created."],
    [null, "pending", "The loop reads this when it is created."],
  ])("says what a synced secret does, with a loop and before one (%#)", async (agent, status, words) => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: { ...HOSTED, agent, secret_set: { ...HOSTED.secret_set!, status } },
    });
    expect(await screen.findByText(words)).toBeTruthy();
  });

  it.each([
    [
      { verdict: "ready", awake_in_s: 14.2, was_resting: true, our_api: "ok", said: "Ring within four minutes." },
      ["Ready for a call", "14.2 s · it was resting", "Let it in"],
    ],
    [
      { verdict: "problem", awake_in_s: 0.4, was_resting: false, our_api: "refused", said: "Press Sync secret." },
      ["Would not take a call", "0.4 s · it was ready", "Refused it", "Press Sync secret."],
    ],
    [
      { verdict: "starting", awake_in_s: null, was_resting: true, our_api: null, said: "Press again in a minute." },
      ["Still starting", "Press again in a minute."],
    ],
  ])("tests the call service and says what it found (%#)", async (found, shown) => {
    const { calls } = renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: HOSTED,
      "POST /v1/ops/call-service/test": found,
    });
    expect(await screen.findByText("Takes calls", { selector: "span" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Call loop on Pipecat Cloud" }));
    fireEvent.click(await screen.findByRole("button", { name: "Test the call service" }));
    for (const words of shown) expect(await screen.findByText(words)).toBeTruthy();
    expect(screen.queryByText("Awake in") === null).toBe(found.awake_in_s === null);
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });

  it("has nothing to test before the loop is made", async () => {
    renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: { ...HOSTED, agent: null },
    });
    expect(await screen.findByText("No agent yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Test the call service" })).toBeNull();
  });

  it("saves the instances, stops a session and syncs the secret, each under its step-up", async () => {
    const { calls } = renderAdminPage(<PipecatCloudPanel access={ALLOWED} />, {
      [PIPECAT_CLOUD_PATH]: HOSTED,
      [`PUT ${PIPECAT_CLOUD_PATH}/scaling`]: HOSTED.agent,
      [`${PIPECAT_CLOUD_PATH}/sessions/${SESSION}`]: HOSTED.active?.[0],
      [`DELETE ${PIPECAT_CLOUD_PATH}/sessions/${SESSION}`]: {
        session_id: SESSION,
        status: "terminated",
      },
      [`POST ${PIPECAT_CLOUD_PATH}/secrets/sync`]: { queued: true },
    });
    // Taking calls, so it stands folded with that on its row.
    expect(await screen.findByText("Takes calls", { selector: "span" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Call loop on Pipecat Cloud" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save instances" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.headers["X-Confirm-Action"]).toBe(
      SCALING_CONFIRMATION,
    );

    fireEvent.click(screen.getByRole("button", { name: "Look at it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Stop this session" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(calls.find((c) => c.method === "DELETE")?.headers["X-Confirm-Action"]).toBe(
      stopSessionConfirmation(SESSION),
    );

    fireEvent.click(screen.getByRole("button", { name: "Sync secret" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.headers["X-Confirm-Action"]).toBe(
      SECRET_SYNC_CONFIRMATION,
    );
  });

  it("renders nothing for an operator without the permission", () => {
    const { container } = renderAdminPage(
      <PipecatCloudPanel access={{ allowed: false, reason: "Needs ops:manage." }} />,
      {},
    );
    expect(container.textContent).toBe("");
  });
});
