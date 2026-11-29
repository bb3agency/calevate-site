import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join, relative, sep } from "node:path";

import ts from "typescript";
import { describe, expect, it } from "vitest";

import { WEB_ROOT, tsSources } from "./copyScan";

/**
 * EVERY CLIENT-CONSOLE PATH THE APP BUILDS NAMES A SCREEN THAT EXISTS.
 *
 * A link is a template literal such as `/c/${slug}/integrations#whatsapp`, and nothing
 * between that string and the browser checks it: a path with no `page.tsx` behind it
 * renders the 404 page, which no render test of the linking screen notices because the
 * test never follows the link. This reads every template that starts `/c/${…}/` and
 * resolves its segments against the route folders under `src/app/c/[slug]`, a `${…}`
 * segment matching a `[param]` folder. The query, the fragment and a `${…}` glued to the
 * end of a segment (`/make-a-call${query}`) are not part of the route.
 */

const SRC = join(WEB_ROOT, "src");
const CLIENT_ROOT = join(SRC, "app", "c", "[slug]");
/** Stands for a `${…}` substitution in a template's text. */
const SUB = "\u0000";

function templateText(node: ts.TemplateExpression): string {
  return node.head.text + node.templateSpans.map((span) => SUB + span.literal.text).join("");
}

/** The route segments a client path names: a static name, or `SUB` for a dynamic one. */
function routeSegments(text: string): string[] {
  const rest = text.slice(`/c/${SUB}`.length).split(/[?#]/, 1)[0] ?? "";
  return rest
    .split("/")
    .filter((segment) => segment !== "")
    .map((segment) => segment.split(SUB, 1)[0] || SUB);
}

function hasPage(dir: string, segments: readonly string[]): boolean {
  if (segments.length === 0) return existsSync(join(dir, "page.tsx"));
  const [head, ...tail] = segments;
  const folders = readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name);
  const next = head === SUB ? folders.filter((name) => name.startsWith("[")) : folders.filter((name) => name === head);
  return next.some((name) => hasPage(join(dir, name), tail));
}

/** True when the path names a screen, or names its screen only at run time (`/c/${slug}/${path}`). */
function resolves(text: string): boolean {
  const segments = routeSegments(text);
  return segments[0] === SUB || hasPage(CLIENT_ROOT, segments);
}

function clientPaths(file: string): { line: number; text: string }[] {
  const source = ts.createSourceFile(
    file,
    readFileSync(file, "utf8"),
    ts.ScriptTarget.Latest,
    true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const found: { line: number; text: string }[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isTemplateExpression(node)) {
      const text = templateText(node);
      if (text.startsWith(`/c/${SUB}/`)) {
        found.push({ line: source.getLineAndCharacterOfPosition(node.getStart()).line + 1, text });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

describe("client console links", () => {
  it("resolves a path's segments against the route folders", () => {
    expect(resolves(`/c/${SUB}/leads/${SUB}`)).toBe(true);
    expect(resolves(`/c/${SUB}/integrations#whatsapp`)).toBe(true);
    expect(resolves(`/c/${SUB}/make-a-call${SUB}`)).toBe(true);
    expect(resolves(`/c/${SUB}/inbound/${SUB}/callers?show=x`)).toBe(true);
    expect(resolves(`/c/${SUB}/integrations/whatsapp`)).toBe(false);
    expect(resolves(`/c/${SUB}/no-such-screen`)).toBe(false);
  });

  it("names only screens that exist", () => {
    const broken: string[] = [];
    for (const file of tsSources(SRC)) {
      if (/\.test\.tsx?$/.test(file)) continue;
      for (const { line, text } of clientPaths(file)) {
        if (!resolves(text)) {
          broken.push(`${relative(WEB_ROOT, file).split(sep).join("/")}:${line} ${text.split(SUB).join("${…}")}`);
        }
      }
    }
    expect(broken).toEqual([]);
  });
});
