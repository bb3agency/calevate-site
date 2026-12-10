import { describe, expect, it } from "vitest";

import {
  appliesCopy,
  compareDecimal,
  confirmPhrase,
  controlKind,
  displayValue,
  draftOf,
  optionText,
  serverFieldMessage,
  settingState,
  validateDraft,
  valueOf,
} from "@/app/admin/ops/config/configControl";
import type { ConfigField } from "@/lib/api/opsConfig";

import { SELF_SERVE_PRICE_META, control, option } from "./fixtures/opsConfig";

/**
 * How a setting is shown and edited, from the control the server serves (D-704): values in
 * human form, drafts that round-trip without a float touching money, checks while typing,
 * and a confirmation phrase that names what is about to apply.
 */

function field(over: Partial<ConfigField> = {}): ConfigField {
  return {
    key: "self_serve_inr_per_min",
    env_var: "SELF_SERVE_INR_PER_MIN",
    value: "4.00",
    source: "default",
    default: "4.00",
    has_default: true,
    kind: "decimal",
    options: [],
    editable: true,
    applies: "live",
    caveat: null,
    etag: '"0"',
    updated_by: null,
    updated_at: null,
    note: null,
    ...SELF_SERVE_PRICE_META,
    ...over,
  };
}

const seconds = field({
  key: "trial_call_max_seconds",
  kind: "integer",
  value: 180,
  default: 180,
  control: control("duration", { unit: "seconds", minimum: "60", maximum: "1200", step: "1" }),
});
const yesNo = field({ key: "healer_enabled", kind: "boolean", value: true, default: true, control: control("switch") });
const carrier = field({
  key: "bolna_telephony_provider",
  kind: "enum",
  value: "plivo",
  default: "plivo",
  options: [option("plivo", "Plivo"), option("exotel", "Exotel", { hint: "Calls through our Exotel account." })],
  control: control("select"),
});
const share = field({
  key: "otel_traces_sample_ratio",
  kind: "number",
  value: 0.3,
  default: 0.3,
  control: control("percent", { minimum: "0", maximum: "1" }),
});
const trialNumber = field({
  key: "trial_caller_number",
  kind: "string",
  nullable: true,
  value: "+918041234567",
  default: null,
  control: control("entity_picker", { source: "trial_numbers", max_length: 13 }),
});
const playbooks = field({
  key: "healer_paused_playbooks",
  kind: "string",
  value: "",
  default: "",
  options: [option("engine_drift", "Agent settings drift repair"), option("kb_drift", "Knowledge drift check")],
  control: control("multi_select", { multiple: true }),
});

const enforcedFrom = field({
  key: "a2p_declaration_enforced_from",
  kind: "string",
  value: "2026-11-17",
  default: "2026-11-17",
  control: control("date"),
});

describe("a date setting (D-941)", () => {
  it("is drawn as a date and read as a day", () => {
    expect(controlKind(enforcedFrom)).toBe("date");
    expect(displayValue(enforcedFrom, "2026-11-17")).toBe("17 Nov 2026");
  });

  it("refuses a day the month does not have, and sends the day as typed", () => {
    expect(validateDraft(enforcedFrom, "2026-11-31")).toBe("Use a date, like 2026-11-17.");
    expect(validateDraft(enforcedFrom, "17/11/2026")).toBe("Use a date, like 2026-11-17.");
    expect(validateDraft(enforcedFrom, "2026-11-17")).toBeNull();
    expect(valueOf(enforcedFrom, " 2026-11-17 ")).toBe("2026-11-17");
  });
});

describe("showing a value", () => {
  it("says it the way a person reads it", () => {
    expect(displayValue(field(), "4.00")).toBe("₹4.00 per minute");
    expect(displayValue(seconds, 180)).toBe("3 minutes");
    expect(displayValue(yesNo, false)).toBe("Off");
    expect(displayValue(carrier, "plivo")).toBe("Plivo");
    expect(displayValue(share, 0.3)).toBe("30%");
    expect(displayValue(trialNumber, "+918041234567")).toBe("+91 80412 34567");
    expect(displayValue(trialNumber, null)).toBe("Not set");
    expect(displayValue(playbooks, "kb_drift,engine_drift")).toBe(
      "Knowledge drift check, Agent settings drift repair",
    );
    expect(displayValue(playbooks, "")).toBe("None");
  });

  it("shows a rupee setting to every place it is stored at, never cut to the paisa", () => {
    const fx = field({
      key: "usd_inr_rate",
      value: "88.7654",
      default: "95.00",
      control: control("money_inr", { unit: "per US dollar", minimum: "0", minimum_exclusive: true, maximum: "1000", step: "0.01" }),
    });
    expect(displayValue(fx, "88.7654")).toBe("₹88.7654 per US dollar");
    expect(displayValue(fx, "95.00")).toBe("₹95.00 per US dollar");
    expect(displayValue(fx, "95")).toBe("₹95.00 per US dollar");
    expect(displayValue(field(), "-1234567.125")).toBe("-₹12,34,567.125 per minute");
  });

  it("reads a duration counted in minutes as minutes, not as seconds", () => {
    const minutes = field({
      key: "campaign_retry_gap_max_minutes",
      kind: "integer",
      value: 120,
      default: 120,
      control: control("duration", { unit: "minutes", minimum: "15", maximum: "10080", step: "1" }),
    });
    expect(displayValue(minutes, 30)).toBe("30 minutes");
    expect(displayValue(minutes, 1)).toBe("1 minute");
    expect(displayValue(minutes, 120)).toBe("2 hours");
    expect(displayValue(minutes, 150)).toBe("2 hours 30 min");
    expect(displayValue(minutes, 10080)).toBe("7 days");
  });

  it("names a picked voice by its label, and shows the id only when the list does not hold it", () => {
    const voice = field({
      key: "default_agent_voice_id",
      kind: "string",
      nullable: true,
      value: "v_123",
      default: null,
      control: control("entity_picker", { source: "client_voices" }),
    });
    const labelOf = (id: string) => (id === "v_123" ? "Anjali (Studio)" : null);
    expect(displayValue(voice, "v_123", labelOf)).toBe("Anjali (Studio)");
    expect(displayValue(voice, "v_gone", labelOf)).toBe("v_gone");
    expect(displayValue(voice, "v_123")).toBe("v_123");
    expect(displayValue(voice, null, labelOf)).toBe("Not set");
  });

  it("labels an option with its provider and the default, never the raw id alone", () => {
    expect(optionText(carrier, carrier.options[0])).toBe("Plivo · default");
    const model = option("gemini-2.5-flash-lite", "Gemini 2.5 Flash Lite", {
      provider: "google",
      unavailable_reason: "no key",
    });
    expect(optionText(field({ options: [model], default: model.value }), model)).toBe(
      "Gemini 2.5 Flash Lite · Google Gemini · default · not available to clients yet",
    );
  });

  it("states the setting's state in plain words", () => {
    expect(settingState(field()).label).toBe("Default");
    expect(settingState(field({ source: "env", editable: false })).label).toBe("Locked by the server");
    expect(
      settingState(field({ source: "db", updated_by: "Sri", updated_at: "2026-10-09T05:30:00Z" })).label,
    ).toMatch(/^Changed by Sri on /);
    expect(appliesCopy(field({ applies: "live_agents" })).label).toBe("Applies to live agents now");
    expect(appliesCopy(field({ applies: "operator_step" })).label).toBe("Needs one more step");
    expect(appliesCopy(field({ applies: "teleport" })).label).toBe("Timing not known");
  });

  it("falls back to text for a control kind this build does not know", () => {
    expect(controlKind(field({ control: control("colour_wheel") }))).toBe("unknown");
  });
});

describe("drafts round-trip to the value sent", () => {
  it("keeps money a string and converts what is unambiguous", () => {
    expect(valueOf(field(), "7.25")).toBe("7.25");
    expect(valueOf(seconds, "240")).toBe(240);
    expect(valueOf(yesNo, "false")).toBe(false);
    expect(draftOf(share, 0.3)).toBe("30");
    expect(valueOf(share, "45")).toBe(0.45);
    expect(valueOf(trialNumber, "")).toBeNull();
    expect(valueOf(playbooks, "kb_drift,,kb_drift, engine_drift")).toBe("kb_drift,engine_drift");
    expect(valueOf(playbooks, "")).toBe("");
  });

  it("stores an Indian mobile with its country code", () => {
    const phone = field({ nullable: true, control: control("phone_in") });
    expect(draftOf(phone, "+919876543210")).toBe("9876543210");
    expect(valueOf(phone, "98765 43210")).toBe("+919876543210");
    expect(validateDraft(phone, "98765")).toMatch(/ten-digit/);
  });
});

describe("checking while typing", () => {
  it("applies the served bounds exactly, without a float", () => {
    expect(validateDraft(seconds, "30")).toBe("Must be at least 60 seconds.");
    expect(validateDraft(seconds, "1500")).toBe("Must be at most 1,200 seconds.");
    expect(validateDraft(seconds, "2.5")).toBe("Use a whole number.");
    expect(validateDraft(seconds, "600")).toBeNull();
    expect(validateDraft(field(), "0")).toBe("Must be more than ₹0.00.");
    expect(validateDraft(field(), "4.505")).toMatch(/rupees/);
    expect(validateDraft(share, "120")).toBe("Must be at most 100%.");
    expect(compareDecimal("10.10", "10.1")).toBe(0);
    expect(compareDecimal("9.99", "10")).toBe(-1);
  });

  it("checks the server's own pattern and the shape of an address", () => {
    const url = field({ kind: "string", control: control("url", { pattern: "^https://[^\\s]+$" }) });
    expect(validateDraft(url, "api.calevate.tech")).toMatch(/full address/);
    expect(validateDraft(url, "http://api.calevate.tech")).toBe("Not in the right format.");
    expect(validateDraft(url, "https://api.calevate.tech")).toBeNull();
  });

  it("says the server's refusal in words rather than a validator rule", () => {
    const refusal = { fields: [{ field: "trial_caller_number", rule: "string_pattern_mismatch", message: "String should match pattern" }] };
    expect(serverFieldMessage(trialNumber, refusal)).toBe("Not in the right format.");
    expect(serverFieldMessage(seconds, refusal)).toBeNull();
  });
});

describe("the confirmation phrase", () => {
  it("is the value about to apply, so it changes with every change", () => {
    expect(confirmPhrase(field(), "7.25")).toBe("7.25");
    expect(confirmPhrase(yesNo, false)).toBe("Off");
    expect(confirmPhrase(carrier, "exotel")).toBe("Exotel");
    expect(confirmPhrase(trialNumber, null)).toBe("Not set");
  });
});
