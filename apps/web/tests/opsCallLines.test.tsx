import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import CallLinesPage from "@/app/admin/ops/call-lines/page";
import { waitingByLanguage } from "@/app/admin/ops/call-lines/CallLinesScreen";
import { VOICE_LINES_PATH } from "@/lib/api/voiceLines";

import { VOICE_LINES } from "./fixtures/voiceLines";
import { renderAdminPage } from "./harness";

/**
 * Ops > Call lines (D-1119). What the screen must get right, worst failure first:
 *
 * 1. A save sends the founder's words for that line and language, with the server's confirmation.
 * 2. A line that waits says so, in which language, and what callers hear meanwhile.
 * 3. "Use the shipped line" sends null, and only a line he wrote offers it.
 */

const SUPERADMIN: AdminMe = {
  user_id: "0192f0aa-7777-7000-8000-0000000000e1",
  realm: "admin",
  role: "superadmin",
  permissions: ["ops:manage", "admin:tenants"],
};

const HINDI = `${VOICE_LINES_PATH}/say_again/hi-IN`;
const QUIET_HINDI = `${VOICE_LINES_PATH}/on_the_line/hi-IN`;
const TELUGU_TROUBLE = `${VOICE_LINES_PATH}/trouble/te-IN`;

function routes(extra: Record<string, unknown> = {}) {
  return {
    [ADMIN_ME_PATH]: SUPERADMIN,
    [VOICE_LINES_PATH]: VOICE_LINES,
    [`PUT ${HINDI}`]: VOICE_LINES,
    [`PUT ${TELUGU_TROUBLE}`]: VOICE_LINES,
    [`PUT ${QUIET_HINDI}`]: VOICE_LINES,
    ...extra,
  };
}

function confirmHeader(call: { headers?: Record<string, string> } | undefined): string | undefined {
  return Object.entries(call?.headers ?? {}).find(([name]) => name.toLowerCase() === "x-confirm-action")?.[1];
}

describe("Ops > Call lines", () => {
  it("says which lines wait in which language and what callers hear meanwhile", async () => {
    renderAdminPage(<CallLinesPage />, routes());
    expect(await screen.findByText("2 lines need your words")).toBeTruthy();
    expect(screen.getByText("Telugu 1, Hindi 1.")).toBeTruthy();
    expect(waitingByLanguage(VOICE_LINES)).toBe("Telugu 1, Hindi 1");
    expect(screen.getAllByText("Needs your words")).toHaveLength(2);
    expect(screen.getByText(/callers hear this draft, written by a machine/)).toBeTruthy();
    expect(screen.getByText("No Hindi line yet. Callers hear the English one.")).toBeTruthy();
    // Opens on what waits; the rest are one press away.
    expect(screen.queryByText("Your words")).toBeNull();
    fireEvent.click(await screen.findByRole("radio", { name: /^All lines/ }));
    expect(screen.getByText("Your words")).toBeTruthy();
    // A language no client can choose is shown and never asked for.
    expect(screen.getByText("Languages clients cannot choose yet (1)")).toBeTruthy();
    expect(screen.getByText("English is said")).toBeTruthy();
  });

  it("saves the founder's words for that line and language", async () => {
    const { calls } = renderAdminPage(<CallLinesPage />, routes());
    fireEvent.click(await screen.findByRole("button", { name: "Write: The answer did not come, Hindi" }));
    const box = screen.getByRole("textbox", { name: /Hindi line/ });
    // The English line is no start for a Hindi one.
    expect((box as HTMLTextAreaElement).value).toBe("");
    expect(screen.getByRole("button", { name: "Save" }).hasAttribute("disabled")).toBe(true);
    expect(screen.queryByRole("button", { name: "Use the shipped line" })).toBeNull();
    fireEvent.change(box, { target: { value: " His own words. " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT");
    expect(put?.path).toBe(HINDI);
    expect(JSON.parse(put?.body ?? "{}")).toEqual({ text: "His own words." });
    expect(confirmHeader(put)).toBe("change_voice_line:say_again:hi-IN");
  });

  it("starts an agents' line from its draft, says so, and shows who asks meanwhile", async () => {
    const { calls } = renderAdminPage(<CallLinesPage />, routes());
    fireEvent.click(await screen.findByRole("radio", { name: /^All lines/ }));
    expect(await screen.findByText("What agents say")).toBeTruthy();
    expect(screen.getByText(/The voice platform asks in its own words/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit: Are you still on the line?, Hindi" }));
    const box = screen.getByRole("textbox", { name: /Hindi line/ });
    expect((box as HTMLTextAreaElement).value).toBe("A machine's words.");
    expect(screen.getByText(/starts from a draft written by a machine/)).toBeTruthy();
    fireEvent.change(box, { target: { value: "His words." } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.path).toBe(QUIET_HINDI);
  });

  it("keeps a half-written line when the next one is opened", async () => {
    renderAdminPage(<CallLinesPage />, routes());
    fireEvent.click(await screen.findByRole("button", { name: "Write: The answer did not come, Hindi" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Hindi line/ }), { target: { value: "Half a li" } });
    fireEvent.click(await screen.findByRole("radio", { name: /^All lines/ }));
    fireEvent.click(screen.getByRole("button", { name: "Edit: The call cannot go on, Telugu" }));
    expect(screen.getByRole("textbox", { name: /Telugu line/ })).toBeTruthy();
    expect(screen.getByRole("textbox", { name: /Hindi line/ })).toHaveProperty("value", "Half a li");
  });

  it("puts the shipped line back only where he wrote one", async () => {
    const { calls } = renderAdminPage(<CallLinesPage />, routes());
    fireEvent.click(await screen.findByRole("radio", { name: /^All lines/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Edit: The call cannot go on, Telugu" }));
    fireEvent.click(screen.getByRole("button", { name: "Use the shipped line" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PUT")?.body ?? "{}")).toEqual({ text: null });
  });
});
