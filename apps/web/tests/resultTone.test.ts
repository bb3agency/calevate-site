import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { OUTCOME_KIND_WORDS, type OutcomeKind } from "@/lib/callReview";
import { OUTCOME_FAMILY, RESULT_FILL, type ResultFamily, callResult, callbackFamily, insightFamily, owedFamily, stageResult } from "@/lib/resultTone";

/** The five result colours (founder, 14 Dec 2026), checked against what the server can send. */

const API = JSON.parse(readFileSync(join(process.cwd(), "src", "lib", "api", "openapi.json"), "utf8")).components.schemas;
const done = { status: "completed", summary_state: "ready" } as const;

describe("a call's result", () => {
  it("has a family for every kind of ending", () => {
    for (const kind of Object.keys(OUTCOME_KIND_WORDS) as OutcomeKind[]) {
      expect(RESULT_FILL[OUTCOME_FAMILY[kind]], kind).toMatch(/^var\(--result-/);
    }
  });

  it.each<[string, Parameters<typeof callResult>[0], ResultFamily]>([
    ["the business's own good outcome", { ...done, outcome_tag: "answered", business_outcome: "x", business_outcome_label: "Site visit booked", business_outcome_lead_status: "hot" }, "won"],
    ["interested", { ...done, outcome_tag: "answered", business_outcome: "x", business_outcome_label: "Considering", business_outcome_lead_status: "interested" }, "interested"],
    ["a booked call back", { ...done, outcome_tag: "call_back_booked" }, "callback"],
    ["a no", { ...done, outcome_tag: "answered", business_outcome: "not_interested", business_outcome_label: "Not interested" }, "lost"],
    ["a call nobody took", { status: "no_answer", outcome_tag: null }, "lost"],
    ["an early hang-up", { ...done, outcome_tag: "hung_up_early" }, "other"],
    ["a plain conversation", { ...done, outcome_tag: "answered" }, "other"],
    ["a status this build has never heard of", { status: "sideways", outcome_tag: null }, "other"],
  ])("%s", (_name, call, family) => {
    const result = callResult(call);
    expect(result.family).toBe(family);
    expect(result.words.length).toBeGreaterThan(0);
  });
});

describe("a lead's stage", () => {
  it("is coloured for every stage the API sends, and tells the shared ones apart", () => {
    const stages: string[] = API.LeadOut.properties.status.enum;
    expect(stages.length).toBeGreaterThan(4);
    const looks = stages.map((stage) => JSON.stringify(stageResult(stage)));
    expect(new Set(looks).size).toBe(stages.length);
  });

  it("leaves an unknown stage, or an Object.prototype name, grey", () => {
    expect(stageResult("somewhere_new").family).toBe("other");
    expect(stageResult("constructor").family).toBe("other");
  });
});

it("reads the smaller vocabularies, unknown words grey", () => {
  expect([callbackFamily("scheduled"), callbackFamily("missed"), callbackFamily("completed")]).toEqual(["callback", "lost", "other"]);
  expect([insightFamily("promise_to_pay"), insightFamily("do_not_call"), insightFamily("?")]).toEqual(["won", "lost", "other"]);
  expect([owedFamily("asked"), owedFamily("not_answered"), owedFamily("?")]).toEqual(["callback", "lost", "other"]);
});
