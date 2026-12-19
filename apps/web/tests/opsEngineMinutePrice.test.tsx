import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  EngineMinutePricePanel,
  costValue,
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
 * The per-minute rate panel (D-678, D-681).
 *
 * What it must get right: each row says whether a client is sold that rate (the server's
 * `sold_as`, never a list kept here), and a recording goes out as an exact decimal string
 * under the step-up confirmation the route checks.
 */

function row(overrides: Partial<EngineMinutePrice>): EngineMinutePrice {
  return {
    engine: "bolna",
    rate_key: "studio",
    inr_per_min: null,
    effective_from: null,
    attested_at: null,
    source_note: null,
    billable: false,
    billed_in_seconds: 30,
    sold_as: null,
    published_parts: [],
    published_total_inr: null,
    hosting_apart: false,
    includes_hosting: false,
    ...overrides,
  };
}

const ROWS: EngineMinutePrice[] = [
  row({
    rate_key: "studio",
    inr_per_min: "2.500000",
    effective_from: "2026-10-07T00:00:00Z",
    attested_at: "2026-10-07T00:00:00Z",
    source_note: "Bolna and Plivo invoices, Oct 2026",
    billable: true,
    sold_as: "Clear",
  }),
  row({ rate_key: "byok_llm_voice" }),
  row({ rate_key: "carrier" }),
];

const COSTS: CostAttestation[] = [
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
    subject: "bolna_number_month",
    label: "Bolna number rent, per month",
    unit: "inr_per_month",
    value: null,
    effective_from: null,
    attested_at: null,
    source_note: null,
  },
];

const ALLOWED = { allowed: true, reason: null };

describe("EngineMinutePricePanel", () => {
  it("says which rates a client is sold, from the server's answer", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "bolna", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
    });
    expect(await screen.findByText("Sold to clients as Clear.")).toBeTruthy();
    expect(screen.getAllByText("Not sold to clients — recorded for cost only.")).toHaveLength(2);
  });

  it("records a rate as a decimal string under the route's step-up", async () => {
    const { calls } = renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "bolna", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
      [`POST ${ENGINE_MINUTE_PRICES_PATH}/bolna/byok_llm_voice`]: row({
        rate_key: "byok_llm_voice",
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
      target: { value: "Bolna invoice, Oct 2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Record the rate" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST")).toBe(true),
    );
    const post = calls.find((c) => c.method === "POST");
    expect(post?.path).toBe(`${ENGINE_MINUTE_PRICES_PATH}/bolna/byok_llm_voice`);
    expect(JSON.parse(post?.body ?? "null")).toEqual({
      inr_per_min: "1.00",
      source_note: "Bolna invoice, Oct 2026",
    });
    expect(post?.headers["X-Confirm-Action"]).toBe(
      attestEngineMinuteConfirmation("bolna", "byok_llm_voice"),
    );
  });

  it("disables recording for an operator without the permission, and says why", async () => {
    renderAdminPage(
      <EngineMinutePricePanel access={{ allowed: false, reason: "Needs platform:config." }} />,
      { [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "bolna", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" } },
    );
    const buttons = await screen.findAllByRole("button", { name: /Record a/ });
    for (const button of buttons) expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Needs platform:config.")).toBeTruthy();
  });
});

describe("the costs beside the minute", () => {
  it("lists each cost the server names, saying which are not recorded", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "bolna", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
    });
    expect(await screen.findByText("Fees and number rent")).toBeTruthy();
    expect(screen.getAllByText("Not recorded — left out of costs")).toHaveLength(2);
  });

  it("builds its sentences from the server's figures only", () => {
    expect(costValue({ ...COSTS[0], value: "2.36" })).toBe("2.36%");
    expect(costValue({ ...COSTS[1], value: "349" })).toBe("₹349 a month");
    expect(costValue({ ...COSTS[1], value: "200.00" })).toBe("₹200.00 a month");
    expect(costValue({ ...COSTS[1], value: "1000.00" })).toBe("₹1000.00 a month");
    expect(costValue(COSTS[0])).toBe("Not recorded");
    const standIn: CostAttestation = {
      ...COSTS[1],
      subject: "sarvam_voice_inr_kchar",
      label: "Sarvam voice (the stand-in), per 1,000 characters",
      unit: "inr_per_kchar",
      value: "3",
    };
    expect(costValue(standIn)).toBe("₹3 per 1,000 characters");
  });

  it("shows the vendor's published price beside the one you record", async () => {
    const gnani: CostAttestation = {
      ...COSTS[1],
      subject: "gnani_voice_inr_kchar",
      label: "Gnani voice, per 1,000 characters",
      unit: "inr_per_kchar",
      published: "1.80",
      published_read_on: "2026-12-19",
      published_source: "https://docs.gnani.ai/resources/limits-and-billing",
    };
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: [gnani], engine_in_use: "pipecat", parts_read_on: "2026-12-02", as_of: "2026-12-19T06:30:00Z" },
    });
    expect((await screen.findByText(/Published price/)).textContent).toContain("₹1.80 before GST, read 19 Dec 2026");
  });

  it("records the gateway fee in percent under its own step-up", async () => {
    const { calls } = renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: { prices: ROWS, costs: COSTS, engine_in_use: "bolna", parts_read_on: "2026-12-02", as_of: "2026-10-07T06:30:00Z" },
      [`POST ${COST_ATTESTATIONS_PATH}/razorpay_topup_fee`]: { ...COSTS[0], value: "2" },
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
    published_parts: [
      {
        label: "The phone line",
        published: "₹0.376 a minute on Plivo, in 30-second steps",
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
    // One Clear minute under each engine.
    expect(screen.getAllByText("Clear minute, Sarvam's voice included")).toHaveLength(2);
    expect(screen.getByText("The phone line")).toBeTruthy();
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
    expect(stepSentence([row({}), row({ rate_key: "byok_llm_voice", billed_in_seconds: 60 })])).toBeNull();
    expect(stepSentence([])).toBeNull();
  });
});

describe("saleNote", () => {
  it("says a rate the server sells as nothing is recorded for cost only", () => {
    expect(saleNote(row({ rate_key: "carrier" }))).toMatch(/recorded for cost only/);
    expect(saleNote(row({ sold_as: "Studio" }))).toBe("Sold to clients as Studio.");
  });
});

describe("an engine's own settings on the configuration screen", () => {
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
      label: "Answer callers who ring our test numbers back",
      description: "Every call answered is billed by Bolna per minute.",
      details: null,
      section: "voice-engine",
      subsection: "bolna",
      engine_scope: "Used only when the voice engine is Bolna.",
      used_by_current_engine: inUse,
      editable: true,
      applies: "live_agents",
      caveat: null,
      etag: '"0"',
      updated_by: null,
      updated_at: null,
      note: null,
    });

    const onBolna = groupFields(section, [field("bolna_trial_line_answers", true)]);
    expect(onBolna.unused).toEqual([]);
    expect(onBolna.groups.map((g) => g.label)).toEqual(["Bolna"]);

    const elsewhere = groupFields(section, [field("bolna_trial_line_answers", false)]);
    expect(elsewhere.groups).toEqual([]);
    expect(elsewhere.unused.map((f) => f.key)).toEqual(["bolna_trial_line_answers"]);
  });
});

describe("Plivo's list price beside the recorded figures", () => {
  const carrierRow = row({ engine: "pipecat", rate_key: "carrier" });
  const rent: CostAttestation = {
    subject: "carrier_number_month",
    label: "Phone carrier number rent, per month",
    unit: "inr_per_month",
    value: null,
    effective_from: null,
    attested_at: null,
    source_note: null,
  };
  const reading = {
    inbound_per_min: "0.0085",
    outbound_per_min: "0.0075",
    number_month: "1.00",
    currency: null,
    currency_from: null,
    read_at: "2026-12-11T01:17:00Z",
  };

  it("shows Plivo's figures as stated, saying when the currency is not known", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: {
        prices: [carrierRow],
        costs: [rent],
        carrier_list_price: reading,
        engine_in_use: "pipecat",
        parts_read_on: "2026-12-02",
        as_of: "2026-12-11T06:30:00Z",
      },
    });
    expect(await screen.findByText(/0\.0075 a minute out, 0\.0085 a minute in \(currency not known\)/)).toBeTruthy();
    expect(screen.getByText(/Plivo's list price: 1\.00 a month \(currency not known\)/)).toBeTruthy();
  });

  it("names the currency once it is known, and shows nothing before a reading", async () => {
    renderAdminPage(<EngineMinutePricePanel access={ALLOWED} />, {
      [ENGINE_MINUTE_PRICES_PATH]: {
        prices: [carrierRow],
        costs: [rent],
        carrier_list_price: { ...reading, currency: "INR", number_month: null },
        engine_in_use: "pipecat",
        parts_read_on: "2026-12-02",
        as_of: "2026-12-11T06:30:00Z",
      },
    });
    expect(await screen.findByText(/a minute in \(INR\)/)).toBeTruthy();
    expect(screen.queryByText(/a month \(INR\)/)).toBeNull();
  });
});
