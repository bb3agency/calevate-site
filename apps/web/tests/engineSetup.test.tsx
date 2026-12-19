import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { Suspense } from "react";
import { describe, expect, it } from "vitest";

import EngineSetupPage from "@/app/admin/ops/engine/[engine]/page";
import {
  answerAddressConfirmation,
  engineGoneConfirmation,
  moveOneConfirmation,
} from "@/lib/api/engineSetup";
import type { EngineSwitch } from "@/lib/api/engineSwitch";

import {
  CARRIER_BALANCE,
  ENGINE_SWITCH,
  SETUP_AGENTS,
  SETUP_VOICES,
  SWITCH_PREVIEW,
} from "./engineSwitchFixture";
import { LOOP_PLACES } from "./fixtures/loopPlaces";
import { problem, renderAdminPage } from "./harness";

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
  [`${BASE}/left`]: { working: 0, routes: 0, numbers: 0 },
  [`${BASE}/carrier-balance`]: CARRIER_BALANCE,
  "/v1/ops/loop-place": LOOP_PLACES,
};

const SHARED_SECRET = {
  key: "voice_worker_api_token",
  env_var: "VOICE_WORKER_API_TOKEN",
  installed: false,
  version: 0,
  versions: 0,
  last_four: null,
  kek_id: null,
  created_at: null,
  created_by: null,
  shadowed_by_env: false,
  testable: false,
  ours_also_goes: null,
  applies: "live",
  caveat: null,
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

const MODEL_PRICE = {
  model: "gemini-3.1-flash-lite",
  provider: "google",
  offerable: false,
  off_call_only: true,
  credential_installed: true,
  price_attested: false,
  reference_verified: false,
  withheld_reason: null,
  used_by: [],
  input_usd_per_mtok: null,
  output_usd_per_mtok: null,
  cached_input_usd_per_mtok: null,
  reference_input_usd_per_mtok: "0.25",
  reference_output_usd_per_mtok: "1.50",
  attested_at: null,
  attested_by: null,
  source_note: null,
  effective_from: null,
};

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

const MODEL_STEP = {
  code: "language_model" as const,
  label: "Language model",
  ok: false,
  missing: "The price of Gemini 3.1 Flash-Lite is not recorded yet.",
  credentials: [],
  settings: ["in_call_model_default"],
  panel: "model_price" as const,
  model: "gemini-3.1-flash-lite",
  gives_address: false,
};

describe("the engine set-up page", () => {
  it("builds the confirmations the API expects", () => {
    expect(answerAddressConfirmation("pipecat")).toBe("show_answer_address:pipecat");
    expect(moveOneConfirmation("bolna")).toBe("move_agent_to_engine:bolna");
    expect(engineGoneConfirmation("bolna")).toBe("engine_is_gone:bolna");
  });

  it("shows the Plivo balance in rupees beside Plivo's own figure", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`${BASE}/carrier-balance`]: {
        ...CARRIER_BALANCE,
        balance: "5.15000",
        shown: "₹412 (5.15 credits)",
        standing: "critical",
        failures: 2,
        tried_at: "2026-12-11T05:00:00Z",
      },
    });
    const group = await screen.findByRole("group", { name: "Plivo balance" });
    expect(within(group).getByText("₹412 (5.15 credits)")).toBeTruthy();
    expect(within(group).getByText("Nearly gone")).toBeTruthy();
    expect(within(group).getByText(/last 2 readings failed/)).toBeTruthy();
    expect(within(group).getByText("Alarms below ₹2,000 and ₹500.")).toBeTruthy();
  });

  it("says a balance in an unconfirmed unit is not watched, and what to do", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`${BASE}/carrier-balance`]: {
        ...CARRIER_BALANCE,
        balance: "12.5",
        shown: "12.5 (unit not confirmed)",
        standing: "unconfirmed",
      },
    });
    const group = await screen.findByRole("group", { name: "Plivo balance" });
    expect(within(group).getByText("12.5 (unit not confirmed)")).toBeTruthy();
    expect(within(group).getByText("Not watched")).toBeTruthy();
    expect(within(group).getByText(/Compare it with the balance in Plivo's console/)).toBeTruthy();
    expect(within(group).queryByText(/₹/)).toBeNull();
  });

  it("says the balance is not read until the carrier keys are saved", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`${BASE}/carrier-balance`]: {
        ...CARRIER_BALANCE,
        configured: false,
        balance: null,
        shown: null,
        read_at: null,
        standing: "unread",
      },
    });
    const group = await screen.findByRole("group", { name: "Plivo balance" });
    expect(within(group).getByText(/once the keys above are saved/)).toBeTruthy();
    expect(within(group).getByText("Not read")).toBeTruthy();
  });

  it("asks where calls run as one question, and opens each value that choice needs filled in", async () => {
    const field = (key: string, label: string, value: string | null, more: object = {}) => ({
      key,
      label,
      value,
      env_var: key.toUpperCase(),
      source: "default",
      default: value,
      has_default: true,
      kind: "str",
      options: [],
      nullable: value === null,
      control: { kind: "text", minimum_exclusive: false, multiple: false, risk: "low", placeholder: null },
      description: `${label}.`,
      details: null,
      section: "voice-engine",
      subsection: "where-it-runs",
      engine_scope: null,
      used_by_current_engine: true,
      editable: true,
      applies: "live",
      caveat: null,
      etag: '"0"',
      updated_by: null,
      updated_at: null,
      note: null,
      ...more,
    });
    const gateway = "wss://region.gateway.test";
    const where = {
      ...NOT_READY,
      engines: NOT_READY.engines.map((engine) =>
        engine.engine === "pipecat"
          ? {
              ...engine,
              checks: [
                {
                  ...engine.checks[0]!,
                  code: "stream_address" as const,
                  label: "Where our call loop runs",
                  credentials: ["pipecat_cloud_private_key"],
                  settings: [
                    "voice_worker_runs_on",
                    "voice_worker_stream_url",
                    "voice_worker_service_host",
                    "voice_worker_standby_url",
                    "voice_worker_stand_in",
                    "pipecat_cloud_env_set",
                  ],
                },
              ],
            }
          : engine,
      ),
    };
    await open({
      "/v1/ops/engine-switch": where,
      [`${BASE}/agents`]: { agents: [] },
      "/v1/ops/secrets": { secrets: [{ ...SHARED_SECRET, key: "pipecat_cloud_private_key" }] },
      "/v1/ops/config": {
        sections: [],
        version: 1,
        stale: false,
        fields: [
          field("voice_worker_runs_on", "Where the call loop runs", "own_server", {
            control: { kind: "segmented", minimum_exclusive: false, multiple: false, risk: "low" },
            options: [
              { value: "own_server", label: "Our own server", hint: null },
              { value: "pipecat_cloud", label: "Pipecat Cloud", hint: null },
            ],
          }),
          field("voice_worker_stream_url", "Address of our call loop", "wss://ours.test"),
          field("voice_worker_stand_in", "Pipecat Cloud stands in for our own server", "true"),
          field("voice_worker_standby_url", "Address of the call loop's other place", null, {
            control: { kind: "text", minimum_exclusive: false, multiple: false, risk: "low", placeholder: gateway },
          }),
          field("voice_worker_service_host", "Pipecat Cloud name of our call loop", null),
          field("pipecat_cloud_env_set", "Pipecat Cloud secret set of the call loop", "our-secrets"),
        ],
      },
    });
    const question = await screen.findByRole("group", { name: "What each place needs" });
    expect(within(question).getByRole("radio", { name: /Our own server/ })).toHaveProperty("checked", true);
    expect(screen.queryByText(new RegExp(gateway))).toBeNull();

    expect(screen.getByText("Pipecat Cloud stands in for our own server")).toBeTruthy();

    fireEvent.click(within(question).getByRole("radio", { name: /Pipecat Cloud/ }));
    expect(screen.getByText(`This choice needs ${gateway}. Change has it filled in.`)).toBeTruthy();
    // The look-alike of the cloud name waits behind a fold, so a value cannot land in it.
    const name = screen.getByText("Pipecat Cloud name of our call loop");
    const secretSet = screen.getByText("Pipecat Cloud secret set of the call loop");
    expect(name.closest("details")?.getAttribute("data-slot")).toBe("disclosure-row");
    expect(secretSet.closest("details")?.querySelector("summary")?.textContent).toContain("Advanced");

    fireEvent.click(screen.getByRole("button", { name: "Change Address of the call loop's other place" }));
    const drawer = await screen.findByRole("dialog", { name: "Change Address of the call loop's other place" });
    expect(within(drawer).getByDisplayValue(gateway)).toBeTruthy();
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

  it("shows both addresses an answering flow needs, only when asked", async () => {
    const step = { gives_address: true, ok: false, missing: "Make the flow." };
    const exotel: EngineSwitch = {
      ...NOT_READY,
      engines: NOT_READY.engines.map((engine) =>
        engine.engine === "pipecat"
          ? { ...engine, checks: engine.checks.map((c, i) => (i === 0 ? { ...c, ...step } : c)) }
          : engine,
      ),
    };
    await open({
      "/v1/ops/engine-switch": exotel,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`POST ${BASE}/answer-address`]: {
        address: "https://hooks.test/answer",
        hand_over_address: "https://hooks.test/hand-over",
      },
    });
    const ask = await screen.findByRole("button", { name: "Show our addresses" });
    expect(screen.queryByText("https://hooks.test/answer")).toBeNull();
    fireEvent.click(ask);
    expect(await screen.findByText("https://hooks.test/answer")).toBeTruthy();
    expect(screen.getByText("https://hooks.test/hand-over")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Copy our hand-over address/ })).toBeTruthy();
  });

  it("does not offer to move an agent before the engine is ready", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
    });
    expect(await screen.findByText("Finish the set-up steps first.")).toBeTruthy();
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
    const here = await screen.findByRole("list", { name: "Agents on our own call loop" });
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

  it("keeps a half-typed key when a later read fails, and stops offering the switch", async () => {
    const answers: Parameters<typeof renderAdminPage>[1] = {
      ...AROUND,
      "/v1/ops/engine-switch": ready(),
      "/v1/ops/secrets": { secrets: [SHARED_SECRET] },
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      "/v1/ops/engine-switch/preview?to=pipecat": SWITCH_PREVIEW,
    };
    const step = ready().engines.find((one) => one.engine === "pipecat")!.checks[0]!;
    answers["/v1/ops/engine-switch"] = {
      ...ready(),
      engines: ready().engines.map((one) =>
        one.engine === "pipecat"
          ? { ...one, checks: [{ ...step, credentials: ["voice_worker_api_token"], settings: [] }] }
          : one,
      ),
    };
    await act(async () => {
      renderAdminPage(
        <Suspense>
          <EngineSetupPage params={Promise.resolve({ engine: "pipecat" })} />
        </Suspense>,
        answers,
      );
    });
    fireEvent.click(await screen.findByRole("button", { name: /Install Voice Worker API Token/ }));
    const reason = screen.getByRole("textbox", { name: "Reason" });
    fireEvent.change(reason, { target: { value: "typed by hand" } });
    expect(screen.getByRole("button", { name: /^Switch to/ })).toBeTruthy();
    answers["/v1/ops/engine-switch"] = problem(500, { title: "The server had a problem" });
    answers["/v1/ops/secrets"] = problem(500, { title: "The server had a problem" });
    act(() => {
      window.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Switch to/ })).toBeNull());
    expect(screen.getByRole("textbox", { name: "Reason" })).toHaveProperty("value", "typed by hand");
  });

  it("goes on to the next step that needs something", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
    });
    const done = (await screen.findByRole("heading", { name: "Our address for call results" })).closest(
      "details",
    );
    const next = (await screen.findByRole("heading", { name: "Phone carrier" })).closest("details");
    if (!done || !next) throw new Error("the steps did not render");
    next.open = false;
    fireEvent.click(within(done).getByText("Next: Phone carrier"));
    await waitFor(() => expect(document.activeElement).toBe(next.querySelector("summary")));
    expect(next.open).toBe(true);
  });

  it("takes the price of the model calls answer with", async () => {
    const { calls } = await open({
      "/v1/ops/engine-switch": {
        ...NOT_READY,
        engines: NOT_READY.engines.map((engine) =>
          engine.engine === "pipecat" ? { ...engine, checks: [MODEL_STEP] } : engine,
        ),
      },
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      "/v1/ops/model-prices": {
        as_of: "2026-12-02T10:00:00Z",
        prices: [MODEL_PRICE],
        tts_prices: [],
        embedding_prices: [],
      },
      "POST /v1/ops/model-prices/gemini-3.1-flash-lite": { ...MODEL_PRICE, price_attested: true },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Enter the price" }));
    fireEvent.change(screen.getByLabelText(/^Input price/), { target: { value: "0.25" } });
    fireEvent.change(screen.getByLabelText(/^Output price/), { target: { value: "1.50" } });
    fireEvent.change(screen.getByLabelText(/^Source/), { target: { value: "Google invoice, Nov 2026" } });
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: "CONFIRM" } });
    fireEvent.click(screen.getByRole("button", { name: /Confirm price/ }));
    await waitFor(() =>
      expect(calls.some((r) => r.method === "POST" && r.path.includes("/model-prices/gemini"))).toBe(true),
    );
  });

  it("keeps a half-typed price when a later read of the prices fails", async () => {
    let failing = false;
    await open({
      "/v1/ops/engine-switch": {
        ...NOT_READY,
        engines: NOT_READY.engines.map((engine) =>
          engine.engine === "pipecat" ? { ...engine, checks: [MODEL_STEP] } : engine,
        ),
      },
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      "/v1/ops/model-prices": () =>
        failing
          ? problem(500, { title: "The server had a problem" })
          : { as_of: "2026-12-02T10:00:00Z", prices: [MODEL_PRICE], tts_prices: [], embedding_prices: [] },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Enter the price" }));
    fireEvent.change(screen.getByLabelText(/^Input price/), { target: { value: "0.25" } });
    failing = true;
    act(() => {
      window.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 100));
    });
    expect(screen.getByLabelText(/^Input price/)).toHaveProperty("value", "0.25");
  });

  it("says a tried agent stays where it is tried", async () => {
    await open({
      "/v1/ops/engine-switch": ready(),
      "/v1/ops/engine-switch/preview?to=pipecat": SWITCH_PREVIEW,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: SETUP_AGENTS,
    });
    expect(await screen.findByText(/keeps it here/)).toBeTruthy();
  });

  it("closes the records of an engine that is gone, once confirmed", async () => {
    const { calls } = await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`${BASE}/left`]: { working: 0, routes: 2, numbers: 1 },
      [`POST ${BASE}/gone`]: problem(409, {
        type: "https://whybvoice.com/problems/number_is_the_last_that_answers",
        detail: "1 client has no other number.",
      }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "This engine is gone" }));
    expect(calls.some((r) => r.path.endsWith("/gone"))).toBe(false);
    const asked = await screen.findByRole("dialog", { name: /gone for good/ });
    expect(within(asked).getByText(/2 agents and 1 number/)).toBeTruthy();
    fireEvent.click(within(asked).getByRole("button", { name: "Close its records" }));
    // The server's rule of every release: said in the same dialog, and gone past only knowingly.
    expect(await within(asked).findByText("1 client has no other number.")).toBeTruthy();
    expect(within(asked).getByRole("link", { name: "Open New numbers" })).toBeTruthy();
    fireEvent.click(within(asked).getByRole("button", { name: "Close them anyway" }));
    await waitFor(() => {
      const confirmed = calls
        .filter((r) => r.method === "POST" && r.path.endsWith("/gone"))
        .map((r) => r.headers["X-Confirm-Action"] ?? r.headers["x-confirm-action"]);
      expect(confirmed).toEqual(["engine_is_gone:pipecat", "engine_is_gone_leaving_clients:pipecat"]);
    });
  });

  it("opens the close dialog again without the refusal of the try that was cancelled", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      [`${BASE}/left`]: { working: 0, routes: 2, numbers: 1, numbers_in_use: 0 },
      [`POST ${BASE}/gone`]: problem(409, { title: "Agents still answer there", status: 409 }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "This engine is gone" }));
    const first = await screen.findByRole("dialog", { name: /gone for good/ });
    fireEvent.click(within(first).getByRole("button", { name: "Close its records" }));
    expect(await within(first).findByText("Agents still answer there")).toBeTruthy();
    fireEvent.click(within(first).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "This engine is gone" }));
    const again = await screen.findByRole("dialog", { name: /gone for good/ });
    expect(within(again).queryByText("Agents still answer there")).toBeNull();
    expect(
      within(again).getByRole("button", { name: /Close its records/ }).getAttribute("data-status"),
    ).toBe("idle");
  });

  it("does not close an engine agents still work on", async () => {
    await open({
      "/v1/ops/engine-switch": NOT_READY,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: SETUP_AGENTS,
      [`${BASE}/left`]: { working: 1, routes: 1, numbers: 0 },
    });
    const button = await screen.findByRole<HTMLButtonElement>("button", {
      name: "This engine is gone",
    });
    expect(button.disabled).toBe(true);
  });
});

describe("a step worth doing that holds nothing back", () => {
  it("is marked optional, is never what comes next, and opens both of its forms", async () => {
    const engines = ready().engines.map((engine) =>
      engine.engine === "pipecat"
        ? {
            ...engine,
            checks: [
              ...engine.checks,
              {
                code: "meaning_search" as const,
                label: "Agents find answers by meaning",
                ok: false,
                missing: "The price of Gemini embeddings is not recorded yet, so agents search by words alone.",
                credentials: [],
                settings: [],
                panel: "meaning_search" as const,
                model: null,
                gives_address: false,
                optional: true,
              },
            ],
          }
        : engine,
    );
    await open({
      "/v1/ops/engine-switch": { ...ready(), engines },
      "/v1/ops/engine-switch/preview?to=pipecat": SWITCH_PREVIEW,
      [`${BASE}/voices`]: SETUP_VOICES,
      [`${BASE}/agents`]: { agents: [] },
      "/v1/ops/model-prices": {
        as_of: "2026-12-02T10:00:00Z",
        prices: [],
        tts_prices: [],
        embedding_prices: [],
      },
      "/v1/ops/dashboard-data-use": { providers: [] },
    });
    const step = (await screen.findByText("Agents find answers by meaning")).closest("details")!;
    expect(within(step).getByText("Optional")).toBeTruthy();
    expect(screen.queryByText("Next:", { exact: false })).toBeNull();
    fireEvent.click(step.querySelector("summary")!);
    expect(await within(step).findByText(/Calls work without this/)).toBeTruthy();
    expect(await within(step).findByText("Knowledge indexing prices")).toBeTruthy();
    expect(await within(step).findByText("Dashboard AI data-use")).toBeTruthy();
  });
});
