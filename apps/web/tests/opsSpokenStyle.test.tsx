import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StyleEntries, textToTurns, turnsToText } from "@/app/admin/ops/how-agents-speak/StyleEntries";
import { SPOKEN_STYLE_PATH, reviewStamp } from "@/lib/api/spokenStyle";

import { TELUGU_STYLE } from "./fixtures/spokenStyle";
import { renderAdminPage } from "./harness";

/**
 * How agents speak, the words (D-744). What the screen must get right, worst failure first:
 *
 * 1. Keep, edit, remove and add send exactly the entry they name, with no confirmation.
 * 2. Every kind of entry is here, and one can be found in a long list.
 */

const EVERY = ["register", "swap", "filler", "number_rule", "punctuation", "example", "opening"] as const;
const LANGUAGE_PATH = `${SPOKEN_STYLE_PATH}/te-IN`;

function routes(extra: Record<string, unknown> = {}) {
  return {
    [LANGUAGE_PATH]: TELUGU_STYLE,
    [`POST ${LANGUAGE_PATH}/entries`]: TELUGU_STYLE,
    ...extra,
  };
}

describe("How agents speak, the words", () => {
  it("shows every kind of entry it is given, and only what is left when asked", () => {
    renderAdminPage(<StyleEntries view={TELUGU_STYLE} kinds={EVERY} />, routes());
    expect(screen.getByText("ధన్యవాదాలు → thanks అండి", { exact: false })).toBeTruthy();
    expect(screen.getByText("Formal word, and what people say")).toBeTruthy();
    expect(screen.getByText("Example exchanges")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /^Keep/ }).length).toBe(4);
    expect(screen.getByText("Removed")).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: /^Not checked/ }));
    expect(screen.queryByText("Removed")).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
  });

  it("adds a word, and finds one in a long list", async () => {
    const swaps = Array.from({ length: 30 }, (_, n) => ({
      ...TELUGU_STYLE.entries[1],
      key: `formal ${n}`,
      value: { formal: `formal ${n}`, spoken: `said ${n}`, in_prompt: false },
    }));
    const page = renderAdminPage(
      <StyleEntries view={{ ...TELUGU_STYLE, entries: swaps }} kinds={["swap"]} />,
      routes(),
    );
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "said 17" } });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "nothing" } });
    expect(screen.getByText("Nothing matches.")).toBeTruthy();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /^Add/ }));
    fireEvent.change(screen.getByLabelText("Formal word"), { target: { value: "purchase" } });
    fireEvent.change(screen.getByLabelText(/^What people say/), { target: { value: "buy" } });
    fireEvent.click(screen.getByLabelText(/^Swap it as the agent speaks/));
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(page.calls.some((c) => c.method === "POST")).toBe(true));
    expect(JSON.parse(page.calls.find((c) => c.method === "POST")?.body ?? "{}")).toEqual({
      kind: "swap",
      action: "add",
      key: null,
      value: { formal: "purchase", spoken: "buy", in_prompt: false, in_speech: true },
    });
  });

  it("approves and retires exactly the entry named", async () => {
    const page = renderAdminPage(<StyleEntries view={TELUGU_STYLE} kinds={EVERY} />, routes());
    fireEvent.click(await screen.findByRole("button", { name: /^Keep: సరే అండి/ }));
    await waitFor(() =>
      expect(page.calls.some((c) => c.method === "POST" && c.path.endsWith("/entries"))).toBe(true),
    );
    const approve = page.calls.find((c) => c.method === "POST" && c.path.endsWith("/entries"));
    expect(JSON.parse(approve?.body ?? "{}")).toEqual({
      kind: "filler",
      action: "approve",
      key: "sare-andi",
      value: null,
    });
    expect(Object.keys(approve?.headers ?? {}).map((h) => h.toLowerCase())).not.toContain("x-confirm-action");
  });

  it("edits a swap's spoken word and keeps its formal word as the key", async () => {
    const page = renderAdminPage(<StyleEntries view={TELUGU_STYLE} kinds={EVERY} />, routes());
    fireEvent.click(await screen.findByRole("button", { name: /^Edit: ధన్యవాదాలు/ }));
    fireEvent.change(screen.getByLabelText(/^What people say/), { target: { value: "thank you అండి" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(page.calls.some((c) => c.method === "POST" && c.path.endsWith("/entries"))).toBe(true),
    );
    const edit = page.calls.find((c) => c.method === "POST" && c.path.endsWith("/entries"));
    expect(JSON.parse(edit?.body ?? "{}")).toEqual({
      kind: "swap",
      action: "edit",
      key: "ధన్యవాదాలు",
      value: { formal: "ధన్యవాదాలు", spoken: "thank you అండి", in_prompt: true, in_speech: false },
    });
  });

  it("edits a filler with its slow-reply tick", async () => {
    const page = renderAdminPage(<StyleEntries view={TELUGU_STYLE} kinds={EVERY} />, routes());
    fireEvent.click(await screen.findByRole("button", { name: /^Edit: సరే అండి/ }));
    fireEvent.click(screen.getByLabelText("Say this while a reply is slow"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(page.calls.some((c) => c.method === "POST" && c.path.endsWith("/entries"))).toBe(true),
    );
    const edit = page.calls.find((c) => c.method === "POST" && c.path.endsWith("/entries"));
    expect(JSON.parse(edit?.body ?? "{}").value).toMatchObject({ text: "సరే అండి", thinking: true });
  });

  it("round-trips an example's lines", () => {
    const turns = [
      { speaker: "caller" as const, text: "హలో?" },
      { speaker: "agent" as const, text: "హా, చెప్పండి." },
    ];
    expect(textToTurns(turnsToText(turns))).toEqual(turns);
    expect(reviewStamp({ reviewed_by: null, reviewed_on: null })).toBeNull();
  });
});
