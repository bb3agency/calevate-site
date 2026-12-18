import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { fillSpokenLine } from "@/components/arc/spoken-text";

type NameCase = { text: string; values: Record<string, string | null>; spoken: string };

const CASES: NameCase[] = JSON.parse(
  readFileSync(resolve(__dirname, "../../../tests/fixtures/spoken_name_cases.json"), "utf8"),
).cases;

describe("a line said on a call with no name (U-4)", () => {
  it.each(CASES.map((c) => [c.text, c] as const))("fills %s as the dial does", (_text, c) => {
    expect(fillSpokenLine(c.text, c.values)).toBe(c.spoken);
  });
});
