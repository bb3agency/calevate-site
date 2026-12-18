import { describe, expect, it } from "vitest";

import { latestFailure } from "@/lib/api/latestOutcome";

describe("the failure several actions share one line for", () => {
  const refused = new Error("refused");
  const newer = new Error("newer");

  it("is the newest action's, whichever order they are named in", () => {
    const a = { error: refused, submittedAt: 1 };
    const b = { error: newer, submittedAt: 2 };
    expect(latestFailure(a, b)).toBe(newer);
    expect(latestFailure(b, a)).toBe(newer);
  });

  it("is none once a newer action went through or is under way", () => {
    expect(latestFailure({ error: refused, submittedAt: 1 }, { error: null, submittedAt: 2 })).toBeNull();
  });

  it("ignores an action never started", () => {
    expect(latestFailure({ error: refused, submittedAt: 1 }, { error: null, submittedAt: 0 })).toBe(refused);
    expect(latestFailure({ error: null, submittedAt: 0 })).toBeNull();
  });
});
