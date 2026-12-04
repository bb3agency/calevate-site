import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  EngineMinutePricePanel,
  allInNote,
  costValue,
  feeSentence,
  saleNote,
  stepSentence,
} from "@/app/admin/ops/EngineMinutePricePanel";
import { groupFields } from "@/app/admin/ops/config/configSections";
import type { ConfigField } from "@/lib/api/opsConfig";
import {
  COST_ATTESTATIONS_PATH,
  ENGINE_MINUTE_PRICES_PATH,
  attestCostConfirmation,
  attestEngineMinuteConfirmation,
  type CostAttestation,
  type EngineMinutePrice,
} from "@/lib/api/engineMinutePricing";

import { OPS_CONFIG_SECTIONS, control } from "./fixtures/opsConfig";
import { renderAdminPage } from "./harness";

/**
 * The per-minute rate panel for an engine that reports no call cost (D-678, D-681).
 *
 * What it must get right: an unrecorded platform minute is a warning that nothing on the
 * platform is sold, each row says whether a client is sold that rate (the server's
 * `sold_as`, never a list kept here), and a recording goes out as an exact decimal string
 * under the step-up confirmation the route checks.
 */

function row(overrides: Partial<EngineMinutePrice>): EngineMinutePrice {
  return {
    engine: "thinnest",
    rate_key: "platform",
    inr_per_min: null,
    effective_from: null,
    attested_at: null,
    source_note: null,
    billable: false,
    billed_in_seconds: 30,
    sold_as: null,
    topup_fee_percent: "2.36",
    inr_per_min_with_fee: null,
    published_parts: [],
    published_total_inr: null,
    ...overrides,
  };
}

const ROWS: EngineMinutePrice[] = [
  row({ rate_key: "platform" }),
  row({ rate_key: "standard" }),
  row({
    rate_key: "premium",
    inr_per_min: "2.500000",
    inr_per_min_with_fee: "2.5590",
    effective_from: "2026-10-07T00:00:00Z",
    attested_at: "2026-10-07T00:00:00Z",
    source_note: "plan page, 7 Oct 2026",
    billable: true,
    sold_as: "Clear",
  }),
  row({ rate_key: "studio" }),
];

const COSTS: CostAttestation[] = [
  {
    subject: "thinnest_topup_fee",
    label: "ThinnestAI wallet top-up fee",
    unit: "percent",
    value: "2.36",
    effective_from: "1970-01-01T00:00:00Z",
    attested_at: "2026-10-20T00:00:00Z",
    source_note: "ThinnestAI email, 12 Oct 2026",
  },
  {
    subject: "razorpay_topup_fee",
    label: "Razorpay fee on a client's top-up",
    unit: "percent",
    value: null,
    effective_from: null,
    attested_at: null,
    source_note: null,
  },
  {
    subject: "thinnest_number_month",
    label: "ThinnestAI number rent, per month",
    unit: "inr_per_month",
    value: null,
    effective_from: null,
    attested_at: null,
    source_note: null,
  },
];

const ALLOWED = { allowed: true, reason: null };

describe("EngineMinutePricePanel", () => {
  it("warns that nothing is sold while the platform minute is unrecorded", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "thinnest", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
    });
    expect(
      await screen.findByText("No platform rate recorded. No minute on it can be sold"),
    ).toBeTruthy();
    expect(screen.getByText("Sold to clients as Clear.")).toBeTruthy();
    expect(screen.getAllByText("Not sold to clients — recorded for cost only.")).toHaveLength(2);
  });

  it("records a rate as a decimal string under the route's step-up", async () => {
    const { calls } = renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "thinnest", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
      [`POST ${ENGINE_MINUTE_PRICES_PATH}/thinnest/platform`]: row({
        inr_per_min: "1.000000",
        billable: true,
      }),
    });
    const buttons = await screen.findAllByRole("button", { name: "Record a rate" });
    fireEvent.click(buttons[0]);
    const amount = screen.getByLabelText(/Rupees per billed minute/);
    expect(buttons[0].closest("li")?.contains(amount)).toBe(true);
    expect(document.activeElement).toBe(amount);
    fireEvent.change(amount, {
      target: { value: "1.00" },
    });
    fireEvent.change(screen.getByLabelText(/Read from/), {
      target: { value: "plan page, 7 Oct 2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Record the rate" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST")).toBe(true),
    );
    const post = calls.find((c) => c.method === "POST");
    expect(post?.path).toBe(`${ENGINE_MINUTE_PRICES_PATH}/thinnest/platform`);
    expect(JSON.parse(post?.body ?? "null")).toEqual({
      inr_per_min: "1.00",
      source_note: "plan page, 7 Oct 2026",
    });
    expect(post?.headers["X-Confirm-Action"]).toBe(
      attestEngineMinuteConfirmation("thinnest", "platform"),
    );
  });

  it("disables recording for an operator without the permission, and says why", async () => {
    renderAdminPage(
      <EngineMinutePricePanel access={{ allowed: false, reason: "Needs platform:config." }} />,
      { [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "thinnest", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" } },
    );
    const buttons = await screen.findAllByRole("button", { name: /Record a/ });
    for (const button of buttons) expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Needs platform:config.")).toBeTruthy();
  });
});

describe("the top-up fee and the costs beside the minute", () => {
  it("says the rate is posted before the fee, names the attested fee, shows the all-in figure", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "thinnest", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
    });
    expect(
      await screen.findByText(/posted rate per billed minute, before its wallet top-up fee — we add the fee \(2\.36%\)/),
    ).toBeTruthy();
    expect(screen.getByText(/₹2.559 with the 2\.36% top-up fee/)).toBeTruthy();
    expect(screen.getAllByText("Not recorded — left out of costs")).toHaveLength(2);
  });

  it("builds its sentences from the server's figures only", () => {
    expect(feeSentence(COSTS)).toBe("2.36%");
    expect(feeSentence(COSTS.slice(1))).toMatch(/no fee recorded/);
    expect(
      allInNote(row({ inr_per_min: "2.50", inr_per_min_with_fee: "2.5590" })),
    ).toBe("₹2.559 with the 2.36% top-up fee");
    expect(allInNote(row({}))).toBeNull();
    expect(allInNote(row({ inr_per_min_with_fee: "2.50", topup_fee_percent: null }))).toBeNull();
    expect(costValue(COSTS[0])).toBe("2.36%");
    expect(costValue({ ...COSTS[2], value: "349" })).toBe("₹349 a month");
    expect(costValue(COSTS[1])).toBe("Not recorded");
  });

  it("records the gateway fee in percent under its own step-up", async () => {
    const { calls } = renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "thinnest", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
      [`POST ${COST_ATTESTATIONS_PATH}/razorpay_topup_fee`]: { ...COSTS[1], value: "2" },
    });
    const buttons = await screen.findAllByRole("button", { name: "Record a figure" });
    fireEvent.click(buttons[0]);
    fireEvent.change(screen.getByLabelText(/^Percent/), { target: { value: "2" } });
    fireEvent.change(screen.getAllByLabelText(/Read from/)[0], {
      target: { value: "Razorpay settlement, Oct 2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Record the figure" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST");
    expect(post?.path).toBe(`${COST_ATTESTATIONS_PATH}/razorpay_topup_fee`);
    expect(JSON.parse(post?.body ?? "null")).toEqual({
      value: "2",
      source_note: "Razorpay settlement, Oct 2026",
    });
    expect(post?.headers["X-Confirm-Action"]).toBe(attestCostConfirmation("razorpay_topup_fee"));
  });
});

describe("the engines that run on our own keys", () => {
  const clear = row({
    engine: "pipecat",
    rate_key: "studio",
    sold_as: "Clear",
    topup_fee_percent: "0",
    published_parts: [
      {
        label: "The phone line",
        published: "₹0.38 a minute on Plivo, in 30-second steps",
        inr_per_min: "0.3800",
        source: "https://www.plivo.com/voice/pricing/in/",
        note: null,
      },
    ],
    published_total_inr: "0.3800",
  });

  it("lists the engine in use first, and the parts to add up under its rate", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: {
        prices: [...ROWS, clear],
        costs: COSTS,
        engine_in_use: "pipecat",
        parts_read_on: "2026-12-02",
        as_of: "2026-12-02T06:30:00Z",
      },
    });
    expect(await screen.findByText("Our own call loop · in use")).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 3 })[0].textContent).toContain("Our own call loop");
    expect(screen.getByText("Clear minute, Sarvam's voice included")).toBeTruthy();
    expect(screen.getByText("The phone line")).toBeTruthy();
    // ThinnestAI's unrecorded platform minute is no warning once calls run elsewhere.
    expect(screen.queryByText(/No platform rate recorded/)).toBeNull();
  });
});

describe("the billing step", () => {
  it("is the step the server bills the call rates in, not a typed number", async () => {
    const sixty = ROWS.map((r) => ({ ...r, billed_in_seconds: 60 }));
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: {
        prices: [...sixty, row({ rate_key: "carrier", billed_in_seconds: 15 })],
        costs: COSTS,
        as_of: "2026-10-07T06:30:00Z",
      },
    });
    expect(await screen.findByText(/Calls are billed in 60-second steps\./)).toBeTruthy();
    expect(screen.queryByText(/30-second/)).toBeNull();
  });

  it("claims no one step when the call rates disagree", () => {
    expect(stepSentence(ROWS)).toBe("Calls are billed in 30-second steps.");
    expect(stepSentence([row({}), row({ rate_key: "studio", billed_in_seconds: 60 })])).toBeNull();
    expect(stepSentence([])).toBeNull();
  });
});

describe("saleNote", () => {
  it("names the platform minute as the gate rather than a product", () => {
    expect(saleNote(row({ rate_key: "platform" }))).toMatch(/needed before any voice/);
  });
});

describe("ThinnestAI settings on the configuration screen", () => {
  it("sit in the section the server files them under, set aside when another engine runs", () => {
    const section = OPS_CONFIG_SECTIONS.find((s) => s.id === "voice-engine");
    if (!section) throw new Error("fixture lost the voice-engine section");
    const field = (key: string, inUse: boolean): ConfigField => ({
      key,
      env_var: key.toUpperCase(),
      value: false,
      source: "default",
      default: false,
      has_default: true,
      kind: "boolean",
      options: [],
      control: control("switch", { risk: "high", risk_reason: "Changes which keys run." }),
      nullable: false,
      label: "ThinnestAI runs on our own keys (BYOK)",
      description: "Turn on only after all three legs are set up in ThinnestAI.",
      details: null,
      section: "voice-engine",
      subsection: "thinnest",
      engine_scope: "Used only when the voice engine is ThinnestAI.",
      used_by_current_engine: inUse,
      editable: true,
      applies: "live_agents",
      caveat: null,
      etag: '"0"',
      updated_by: null,
      updated_at: null,
      note: null,
    });

    const onThinnest = groupFields(section, [field("thinnest_byok_enabled", true)]);
    expect(onThinnest.unused).toEqual([]);
    expect(onThinnest.groups.map((g) => g.label)).toEqual(["ThinnestAI"]);

    const elsewhere = groupFields(section, [field("thinnest_byok_enabled", false)]);
    expect(elsewhere.groups).toEqual([]);
    expect(elsewhere.unused.map((f) => f.key)).toEqual(["thinnest_byok_enabled"]);
  });
});
