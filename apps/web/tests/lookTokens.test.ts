import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * Both palettes a console page can wear, held to one table of pairs: the khata values in
 * `globals.css` `:root` (campaigns and every unconverted screen) and the WHYB values in
 * `look.css` (D-1129).
 */

/** WCAG 2.x contrast of two `#rrggbb` colours. */
function contrastRatio(a: string, b: string): number {
  const luminance = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((at) => {
      const c = Number.parseInt(hex.slice(at, at + 2), 16) / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [x, y] = [luminance(a), luminance(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

const APP = join(process.cwd(), "src", "app");
const block = (css: string, selector: string) => {
  const from = css.indexOf(`${selector} {`);
  if (from < 0) throw new Error(`${selector} not found`);
  return css.slice(from, css.indexOf("\n}", from));
};
const hexes = (text: string) =>
  Object.fromEntries([...text.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6});/g)].map((m) => [m[1], m[2].toLowerCase()]));

const khataBlock = block(readFileSync(join(APP, "globals.css"), "utf8"), ":root");
const whybBlock = block(readFileSync(join(APP, "look.css"), "utf8"), ':root:has([data-look="whyb"]):not(.dark)');
const khata = hexes(khataBlock);
const whyb = hexes(whybBlock);

const INK = ["text", "text-muted", "text-faint"];
const GROUNDS = ["surface", "app", "surface-muted"];
const TONES = ["warn", "danger", "success", "info", "accent-stamp"];

const TEXT_PAIRS: [string, string][] = [
  ...INK.flatMap((ink) => GROUNDS.map((ground): [string, string] => [ink, ground])),
  ["text", "brand-soft"],
  ["text-muted", "brand-soft"],
  ["brand-strong", "brand-soft"],
  ["brand-strong", "surface"],
  ["brand-strong", "app"],
  ["on-action", "action"],
  ["on-action", "action-hover"],
  ...TONES.flatMap((tone): [string, string][] => [
    [tone, "surface"],
    [tone, "app"],
    [tone, `${tone}-soft`],
  ]),
];

describe.each([
  ["khata", khata],
  ["whyb", whyb],
])("the %s palette", (_name, palette) => {
  it.each(TEXT_PAIRS)("carries --%s on --%s at 4.5:1", (ink, ground) => {
    expect(contrastRatio(palette[ink], palette[ground])).toBeGreaterThanOrEqual(4.5);
  });

  it.each(["brand", "series-1", "series-2", "series-3", "series-4", "series-5", "series-6"])(
    "draws --%s at 3:1 on the sheet",
    (fill) => {
      expect(contrastRatio(palette[fill], palette.surface)).toBeGreaterThanOrEqual(3);
    },
  );

  it("keeps the three inks apart", () => {
    expect(contrastRatio(palette.text, palette["text-muted"])).toBeGreaterThan(1.2);
    expect(contrastRatio(palette["text-muted"], palette["text-faint"])).toBeGreaterThan(1.2);
  });
});

describe("the whyb palette alone", () => {
  it("sets every colour the khata one sets, so no converted page is half cream", () => {
    const named = (text: string) => [...text.matchAll(/--([a-z0-9-]+):/g)].map((m) => m[1]);
    const set = new Set(named(whybBlock));
    // Motion is the same in both looks; everything else in `:root` is a colour or a size.
    const missing = named(khataBlock).filter((name) => !/^(ease|duration)-/.test(name) && !set.has(name));
    expect(missing).toEqual([]);
  });

  it("carries a white letter on every agent colour", () => {
    const agents = Object.entries(whyb).filter(([name]) => name.startsWith("agent-"));
    expect(agents).toHaveLength(8);
    for (const [name, hex] of agents) expect(contrastRatio("#ffffff", hex), name).toBeGreaterThanOrEqual(4.5);
  });

  it("carries the quiet chip's word", () => {
    expect(contrastRatio(whyb["text-muted"], whyb["chip-neutral"])).toBeGreaterThanOrEqual(4.5);
  });
});
