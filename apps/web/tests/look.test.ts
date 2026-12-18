import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { lookFor, lookIn, type LookRoute } from "@/lib/look";

/** Which routes wear the WHYB look, and that its stylesheet can reach no other (D-1129). */

const EVERYTHING: LookRoute[] = [{ path: "/c/*" }, { path: "/admin" }];
const ID = "0190a1b2-c3d4-7e5f-8a9b-100000000001";

describe("the WHYB look", () => {
  it.each([
    "/c/acme/campaigns",
    "/c/acme/campaigns/new",
    `/c/acme/campaigns/${ID}`,
    `/c/acme/campaigns/${ID}/edit`,
    "/c/campaigns/campaigns",
    `/admin/tenants/${ID}/campaigns`,
  ])("never reaches campaigns, whatever is converted: %s", (path) => {
    expect(lookIn(EVERYTHING, path)).toBeUndefined();
    expect(lookFor(path)).toBeUndefined();
  });

  it("reads segments, so a word that merely looks like campaigns is not left out", () => {
    expect(lookIn(EVERYTHING, "/c/campaigns")).toBe("whyb");
    expect(lookIn(EVERYTHING, "/c/campaigns/calls")).toBe("whyb");
    expect(lookIn([{ path: "/jobs" }], "/jobs/campaigns")).toBe("whyb");
    expect(lookIn([{ path: "/c/*/calls" }], "/c/acme/calls-old")).toBeUndefined();
  });

  it("covers the pages under a route, or the one page when it says exact", () => {
    expect(lookIn([{ path: "/c/*/calls" }], `/c/acme/calls/${ID}`)).toBe("whyb");
    expect(lookIn([{ path: "/c/*", exact: true }], "/c/acme")).toBe("whyb");
    expect(lookIn([{ path: "/c/*", exact: true }], "/c/acme/calls")).toBeUndefined();
    expect(lookIn(EVERYTHING, null)).toBeUndefined();
  });
});

const SRC = join(process.cwd(), "src");
const LOOK = readFileSync(join(SRC, "app", "look.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

describe("look.css", () => {
  it("scopes every rule to a marked page", () => {
    const loose: string[] = [];
    for (const [, prelude] of LOOK.matchAll(/(?:^|[{};])\s*([^{};]+)\{/g)) {
      if (/^@(utility chip|media )/.test(prelude.trim())) continue;
      // Split on the commas between selectors, not the ones inside :not(...).
      for (const selector of prelude.split(/,(?![^(]*\))/)) {
        if (!selector.trim().startsWith(':root:has([data-look="whyb"])')) loose.push(selector.trim());
      }
    }
    expect(LOOK).toContain(':root:has([data-look="whyb"])');
    expect(loose).toEqual([]);
  });

  it("has one writer of the marker", () => {
    const writers: string[] = [];
    const walk = (dir: string) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) walk(full);
        else if (/\.tsx$/.test(entry.name) && /data-look=\{/.test(readFileSync(full, "utf8"))) writers.push(entry.name);
      }
    };
    walk(SRC);
    expect(writers).toEqual(["lookMarker.tsx"]);
  });
});
