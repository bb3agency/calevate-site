import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import CallMistakesPage from "@/app/admin/ops/call-mistakes/page";
import { boardSummary, workLine } from "@/app/admin/ops/call-mistakes/boardWords";
import { CallMistakes } from "@/components/improvement/CallMistakes";
import type { Me } from "@/lib/api/client";
import {
  FLEET_FIXES_LIMIT,
  FLEET_FIXES_PATH,
  FLEET_SPEECH_HEALS_PATH,
  PLATFORM_MISTAKES_PATH,
  callMistakeFix,
  agentMistakesPath,
  mistakeFixedPath,
  mistakeUndoPath,
  type AgentMistake,
  type FleetFix,
  type FleetSpeechHeal,
  type PlatformMistake,
  type PlatformMistakes,
} from "@/lib/api/callMistakes";

import { problem, renderAdminPage, renderClientPage, stillLoading, type Routes } from "./harness";

/** The fleet list asks for one more fix than it shows, to know when it is cut. */
const FIXES = `${FLEET_FIXES_PATH}?limit=${FLEET_FIXES_LIMIT + 1}`;
const HEALS = `${FLEET_SPEECH_HEALS_PATH}?limit=${FLEET_FIXES_LIMIT + 1}`;

/**
 * Mistakes on real calls (D-949). The client card must word each state as ours to fix and
 * never ask the owner to act; the admin board must post a note and show the API's refusal.
 */

const OWNER: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["agents:read", "calls:read", "org:read"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

function mistake(over: Partial<AgentMistake> = {}): AgentMistake {
  return {
    kind: "said_again",
    label: "Said the same line again",
    instead: "With no clear reply, ask once in other words, then offer the next step.",
    calls: 3,
    calls_since_fix: 0,
    last_seen_at: "2026-10-25T10:00:00Z",
    last_call_id: "call-9",
    fixed_at: null,
    state: "fixing",
    clean_calls: 0,
    fix_holder: null,
    fix_waiting: false,
    can_undo: false,
    found_in_script: false,
    ...over,
  };
}

async function renderCard(items: AgentMistake[], extra: Routes = {}, shown = 10) {
  return await renderClientPage(<CallMistakes agentId="agent-1" />, {
    "/v1/me": OWNER,
    [agentMistakesPath("agent-1")]: { items, window_days: 30, shown },
    ...extra,
  });
}

describe("the Training tab's mistakes on real calls", () => {
  it("says so in one line when there were none", async () => {
    await renderCard([]);
    expect(await screen.findByText("No mistakes found on real calls in the last 30 days.")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Mistakes on real calls" })).toBeNull();
  });

  it("says how the agent speaks once, with every row behind Show all (D-1091)", async () => {
    await renderCard([
      mistake({ kind: "said_again", state: "back", calls_since_fix: 2, fixed_at: "2026-10-20T10:00:00Z" }),
      mistake({ kind: "asked_again", label: "Asked the same question again, word for word", calls: 1 }),
      mistake({
        kind: "opened_again",
        label: "Greeted the caller again in the middle of the call",
        state: "fixed",
        clean_calls: 24,
        last_call_id: "call-3",
      }),
    ]);
    // None is the owner's to fix: one line, no rows, no "our team has been told" per row.
    expect(await screen.findByText("Our team is fixing how the agent speaks.")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Mistakes on real calls" })).toBeNull();
    const all = screen.getByRole("button", { name: "Show all 3" });
    expect(all.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(all);
    const list = await screen.findByRole("list", { name: "Mistakes on real calls" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0]!.textContent).toContain("3 calls in 30 days");
    expect(rows[1]!.textContent).toContain("1 call in 30 days");
    expect(rows[2]!.textContent).toContain("Not seen in the last 24 calls");
    expect(list.textContent).not.toMatch(/our team has been told/i);
    expect(within(rows[2]!).getByRole("link", { name: "Hear the last one" }).getAttribute("href")).toBe(
      "/c/acme/calls/call-3",
    );
    expect(list.textContent).not.toMatch(/contact|you can fix|fix it yourself/i);
    expect(screen.getByRole("button", { name: "Show fewer" }).getAttribute("aria-expanded")).toBe("true");
  });

  it("shows only the owner's own rows, at most the console's number (D-1091)", async () => {
    await renderCard(
      [
        mistake({ kind: "a", label: "A", state: "script_live", fixed_at: "2026-11-12T10:00:00Z" }),
        mistake({ kind: "b", label: "B", state: "fixing" }),
        mistake({ kind: "c", label: "C", state: "script_fixing" }),
        mistake({ kind: "d", label: "D", state: "script_undone" }),
      ],
      {},
      2,
    );
    const rows = within(await screen.findByRole("list", { name: "Mistakes on real calls" })).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector("h3")?.textContent)).toEqual(["A", "C"]);
    expect(screen.getByText("Our team is fixing how the agent speaks.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show all 4" }));
    const every = within(screen.getByRole("list", { name: "Mistakes on real calls" })).getAllByRole("listitem");
    expect(every.map((r) => r.querySelector("h3")?.textContent)).toEqual(["A", "B", "C", "D"]);
  });

  it("words each script fix as what is true of the agent (D-985)", async () => {
    await renderCard([
      mistake({ kind: "a", label: "A", state: "script_rolled_back" }),
      mistake({ kind: "b", label: "B", state: "with_team" }),
      mistake({ kind: "c", label: "C", state: "script_fixing" }),
      mistake({ kind: "d", label: "D", state: "script_live", fixed_at: "2026-11-12T10:00:00Z", can_undo: true }),
      mistake({ kind: "e", label: "E", state: "script_undone" }),
      mistake({ kind: "f", label: "F", state: "script_fixed", clean_calls: 6, fixed_at: "2026-11-12T10:00:00Z" }),
    ]);
    const rows = within(await screen.findByRole("list", { name: "Mistakes on real calls" })).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("Came back · we put your script back"),
      expect.stringContaining("Fixing it in your script"),
      expect.stringContaining("Fixed in your script on 12 Nov 2026 · watching the next calls"),
      expect.stringContaining("You put your old script back"),
      expect.stringContaining("Fixed in your script · not seen in 6 calls"),
    ]);
    // Undo is offered only where the server says the fix can be undone.
    expect(within(rows[2]!).getByRole("button", { name: "Undo our fix: D" })).toBeTruthy();
    for (const row of [rows[0]!, rows[1]!, rows[3]!, rows[4]!]) {
      expect(within(row).queryByRole("button", { name: /Undo/ })).toBeNull();
    }
  });

  it("words a speech habit fixed in the agent's own call rules (D-1089)", async () => {
    await renderCard([
      mistake({ kind: "a", label: "A", state: "agent_rolled_back" }),
      mistake({ kind: "b", label: "B", state: "agent_fixing" }),
      mistake({ kind: "c", label: "C", state: "agent_pending" }),
      mistake({ kind: "d", label: "D", state: "agent_watching", fixed_at: "2026-12-02T10:00:00Z" }),
      mistake({ kind: "e", label: "E", state: "agent_fixed", clean_calls: 8, fixed_at: "2026-12-01T10:00:00Z" }),
    ]);
    fireEvent.click(await screen.findByRole("button", { name: "Show all 5" }));
    const rows = within(await screen.findByRole("list", { name: "Mistakes on real calls" })).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("Came back · we undid our change"),
      expect.stringContaining("Fixing it in your agent"),
      expect.stringContaining("Fixed in your agent if it happens again"),
      expect.stringContaining("Fixed on 2 Dec 2026 · watching calls"),
      expect.stringContaining("Fixed in your agent · not seen in 8 calls"),
    ]);
    for (const r of rows) {
      expect(r.textContent).not.toContain("Our team is fixing this");
      expect(within(r).queryByRole("button", { name: /Undo/ })).toBeNull();
    }
  });

  it("says the agent's speech was fixed once every habit has a fix in", async () => {
    await renderCard([
      mistake({ kind: "a", label: "A", state: "agent_watching", fixed_at: "2026-12-02T10:00:00Z" }),
      mistake({ kind: "b", label: "B", state: "agent_fixed", clean_calls: 8, fixed_at: "2026-12-01T10:00:00Z" }),
    ]);
    expect(await screen.findByText("We fixed how the agent speaks.")).toBeTruthy();
    expect(screen.queryByText("Our team is fixing how the agent speaks.")).toBeNull();
  });

  it("says nobody is at work on what only calls before the change showed", async () => {
    await renderCard([
      mistake({ kind: "a", label: "A", state: "earlier" }),
      mistake({ kind: "b", label: "B", state: "earlier" }),
    ]);
    expect(await screen.findByText("Seen before we changed how calls run, and not since.")).toBeTruthy();
    expect(screen.queryByText("Our team is fixing how the agent speaks.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show all 2" }));
    const list = await screen.findByRole("list", { name: "Mistakes on real calls" });
    expect(list.textContent).toContain("Seen before we changed how calls run · not seen since");
  });

  it("still says our team is on it when one habit is heard today", async () => {
    await renderCard([
      mistake({ kind: "a", label: "A", state: "earlier" }),
      mistake({ kind: "b", label: "B", state: "fixing" }),
    ]);
    expect(await screen.findByText("Our team is fixing how the agent speaks.")).toBeTruthy();
  });

  it("says a call's habit was fixed in the agent since (D-1089)", () => {
    expect(callMistakeFix("agent_repaired")).toEqual({ words: "Fixed in your agent", tone: "ok" });
  });

  it("opens a fix drafted on a line or campaign there, and says when a call had no script (D-1005)", async () => {
    await renderCard([
      mistake({
        kind: "a",
        label: "A",
        state: "script_proposed",
        fix_waiting: true,
        fix_holder: { kind: "inbound_line", id: "line-1", name: "Front desk" },
      }),
      mistake({
        kind: "b",
        label: "B",
        state: "script_proposed",
        fix_waiting: true,
        fix_holder: { kind: "campaign", id: "camp-1", name: "Site visits" },
      }),
      mistake({ kind: "c", label: "C", state: "script_proposed", fix_waiting: false }),
      mistake({ kind: "d", label: "D", state: "no_job" }),
    ]);
    const rows = within(await screen.findByRole("list", { name: "Mistakes on real calls" })).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("A fix is ready for you to review"),
      expect.stringContaining("A fix is ready for you to review"),
      expect.stringContaining("You looked at our fix"),
    ]);
    expect(within(rows[0]!).getByRole("link", { name: "Review our fix on Front desk: A" }).getAttribute("href")).toBe(
      "/c/acme/inbound/line-1",
    );
    expect(within(rows[1]!).getByRole("link", { name: "Review our fix on Site visits: B" }).getAttribute("href")).toBe(
      "/c/acme/campaigns/camp-1",
    );
    expect(within(rows[2]!).queryByRole("link", { name: /Review our fix/ })).toBeNull();
  });

  it("says where a fix came from when no call showed the mistake (D-989)", async () => {
    await renderCard([
      mistake({
        state: "script_live",
        calls: 0,
        last_seen_at: null,
        last_call_id: null,
        found_in_script: true,
        fixed_at: "2026-11-13T10:00:00Z",
        can_undo: true,
      }),
    ]);
    const row = within(await screen.findByRole("list", { name: "Mistakes on real calls" })).getByRole("listitem");
    expect(row.textContent).toContain("Found in your script before any call");
    expect(row.textContent).not.toContain("0 calls");
    expect(within(row).queryByRole("link", { name: "Hear the last one" })).toBeNull();
    expect(within(row).getByRole("button", { name: "Undo our fix: Said the same line again" })).toBeTruthy();
  });

  it("undoes our fix and reads the list again", async () => {
    const { calls } = await renderCard(
      [mistake({ state: "script_live", fixed_at: "2026-11-12T10:00:00Z", can_undo: true })],
      { [`POST ${mistakeUndoPath("agent-1", "said_again")}`]: { kind: "said_again", version: 7 } },
    );
    const reads = () => calls.filter((c) => c.path === agentMistakesPath("agent-1")).length;
    const before = reads();
    fireEvent.click(await screen.findByRole("button", { name: "Undo our fix: Said the same line again" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.path).toBe(mistakeUndoPath("agent-1", "said_again"));
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
  });

  it("shows why an undo was refused", async () => {
    await renderCard([mistake({ state: "script_fixed", can_undo: true })], {
      [`POST ${mistakeUndoPath("agent-1", "said_again")}`]: problem(409, {
        code: "mistake_fix_script_changed",
        title: "Your script changed after this fix, so it cannot be undone on its own.",
      }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Undo our fix: Said the same line again" }));
    expect((await screen.findByRole("alert")).textContent).toContain("cannot be undone on its own");
  });

  it("keeps what it should do behind a tap", async () => {
    await renderCard([mistake({ state: "script_fixing" })]);
    const toggle = await screen.findByRole("button", { name: "What it should do" });
    const advice = screen.getByText(/ask once in other words/);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(advice.hidden).toBe(true);
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(advice.hidden).toBe(false);
  });

  it("says the list did not load rather than showing an empty one", async () => {
    await renderClientPage(<CallMistakes agentId="agent-1" />, {
      "/v1/me": OWNER,
      [agentMistakesPath("agent-1")]: problem(500, { title: "Something went wrong" }),
    });
    expect((await screen.findByRole("alert")).textContent).toContain("Something went wrong");
    expect(screen.queryByText(/No mistakes found/)).toBeNull();
  });
});

const OPERATOR: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-7777-7000-8000-00000000ad09",
  role: "superadmin",
  permissions: ["org:read", "ops:manage"],
};

function row(over: Partial<PlatformMistake> = {}): PlatformMistake {
  return {
    kind: "said_again",
    label: "Said the same line again",
    instead: "With no clear reply, ask once in other words, then offer the next step.",
    state: "reaching",
    calls: 6,
    per_100_calls: 15,
    accounts: 2,
    stopped: 0,
    clean_calls: 1,
    last_seen_at: "2026-12-18T10:00:00Z",
    example: { call_id: "call-9", client_slug: "rytu", started_at: "2026-12-18T10:00:00Z", turn_idx: 8 },
    earlier_calls: 0,
    earlier_example: null,
    fixed_in: "agent",
    drafts: 0,
    drafts_waiting: 0,
    agent_rules: 0,
    agent_rules_out: 0,
    item_opened_at: null,
    rule: 'HOW TO SPEAK: "Never re-ask what they said or repeat a sentence"',
    note: null,
    noted_at: null,
    noted_by: null,
    ...over,
  };
}

/** A kind only the calls of the engine before this one showed. */
function earlierRow(over: Partial<PlatformMistake> = {}): PlatformMistake {
  return row({
    kind: "wrong_language",
    label: "Answered in a different language from the caller",
    state: "no_calls",
    calls: 0,
    per_100_calls: null,
    accounts: 0,
    clean_calls: 0,
    last_seen_at: null,
    example: null,
    earlier_calls: 22,
    earlier_example: { call_id: "call-2", client_slug: "rytu", started_at: "2026-12-04T08:00:00Z", turn_idx: null },
    fixed_in: "script",
    rule: "",
    ...over,
  });
}

function board(items: PlatformMistake[], over: Partial<PlatformMistakes> = {}): PlatformMistakes {
  return {
    window_days: 30,
    engine: "pipecat",
    engine_label: "Our own call loop",
    checked_calls: 40,
    first_call_at: "2026-12-12T10:00:00Z",
    last_call_at: "2026-12-18T10:00:00Z",
    enough_calls: 20,
    items,
    ...over,
  };
}

function adminRoutes(over: Routes = {}): Routes {
  return {
    [ADMIN_ME_PATH]: OPERATOR,
    [PLATFORM_MISTAKES_PATH]: board([row(), earlierRow()]),
    [FIXES]: { window_days: 30, items: [] },
    [HEALS]: { window_days: 30, items: [] },
    ...over,
  };
}

function fleetFix(over: Partial<FleetFix> = {}): FleetFix {
  return {
    id: "fix-1",
    client_slug: "rytu",
    agent_id: "agent-1",
    agent_name: "Varsha",
    kind: "opened_again",
    label: "Greeted the caller again in the middle of the call",
    state: "live",
    ended_because: null,
    attempts: 1,
    version_before: 4,
    version_after: 5,
    live_at: "2026-11-12T10:00:00Z",
    settled_at: null,
    created_at: "2026-11-12T09:50:00Z",
    found_by: "call",
    times: 1,
    first_opened_at: "2026-11-12T09:50:00Z",
    still_heard: true,
    with_team: false,
    ...over,
  };
}

function speechHeal(over: Partial<FleetSpeechHeal> = {}): FleetSpeechHeal {
  return {
    id: "heal-1",
    client_slug: "rytu",
    agent_id: "agent-1",
    agent_name: "Varsha",
    kinds: ["same_opening"],
    labels: ["Began reply after reply with the same words"],
    state: "watching",
    ended_because: null,
    block_chars: 212,
    calls_watched: 0,
    calls_needed: 8,
    applied_at: "2026-12-02T10:00:00Z",
    settled_at: null,
    ...over,
  };
}

async function openNote(label: string, fold?: string) {
  if (fold) fireEvent.click(await screen.findByRole("button", { name: fold }));
  fireEvent.click(await screen.findByRole("button", { name: `Why? ${label}` }));
  fireEvent.click(screen.getByRole("button", { name: `Note a change: ${label}` }));
}

describe("Ops > Call mistakes", () => {
  // A fold remembers how it was left, so each test starts from a browser that has none saved.
  beforeEach(() => {
    window.localStorage.clear();
    window.location.hash = "";
  });

  it("says on the closed row what our team has to act on, and opens a log it could not read", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [FIXES]: { window_days: 30, items: [
            fleetFix({ state: "needs_person", ended_because: "no_script_cause", with_team: true }),
            fleetFix({ id: "fix-3", agent_id: "agent-3", state: "needs_person", ended_because: "no_script_cause" }),
            fleetFix({ id: "fix-2", agent_id: "agent-2", state: "needs_person", still_heard: false }),
          ] },
        [HEALS]: problem(500, { title: "Something went wrong" }),
      }),
    );
    expect(await screen.findByText("1 with our team")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Script fixes" }).getAttribute("aria-expanded")).toBe("false");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Speech-habit fixes" }).getAttribute("aria-expanded")).toBe("true"),
    );
  });

  it("lists every agent's speech-habit fixes with where each stands (D-1089)", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [HEALS]: {
          window_days: 30,
          items: [
            speechHeal(),
            speechHeal({
              id: "heal-2",
              agent_name: "Asha",
              state: "rolled_back",
              ended_because: "came_back",
              calls_watched: 8,
              settled_at: "2026-12-02T12:00:00Z",
            }),
          ],
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Speech-habit fixes" }));
    const table = await screen.findByRole("table", { name: "Speech-habit fixes by agent" });
    const rows = within(table).getAllByRole("row");
    const watching = rows.find((r) => (r.textContent ?? "").includes("Varsha"));
    expect(watching?.textContent).toContain("Waiting for calls");
    expect(watching?.textContent).toContain("No calls since it was added, so there is nothing to judge yet.");
    expect(watching?.textContent).toContain("Began reply after reply with the same words");
    const back = rows.find((r) => (r.textContent ?? "").includes("Asha"));
    expect(back?.textContent).toContain("Taken out");
    expect(back?.textContent).toContain("The habit did not stop, so it was taken out after 8 calls.");
  });

  it("lists every agent's script fixes with where each stands (D-985)", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [FIXES]: {
          window_days: 30,
          items: [
            fleetFix(),
            fleetFix({
              id: "fix-2",
              agent_name: "Asha",
              state: "rolled_back",
              ended_because: "worse",
              attempts: 2,
              found_by: "script_check",
            }),
          ],
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Script fixes" }));
    const table = await screen.findByRole("table", { name: "Script fixes by agent and mistake" });
    const rows = within(table).getAllByRole("row");
    const live = rows.find((r) => (r.textContent ?? "").includes("Varsha"));
    expect(live?.textContent).toContain("Live, watching calls");
    expect(live?.textContent).toContain("Script v4 → v5");
    const back = rows.find((r) => (r.textContent ?? "").includes("Asha"));
    expect(back?.textContent).toContain("Put back");
    expect(back?.textContent).toContain("Other mistakes rose");
    // What opened each fix (D-989).
    expect(live?.textContent).toContain("Seen on a call");
    expect(back?.textContent).toContain("Found in the script before any call");
  });

  it("says when the script fixes are more than it shows", async () => {
    const many = Array.from({ length: FLEET_FIXES_LIMIT + 1 }, (_, n) => fleetFix({ id: `fix-${n}` }));
    renderAdminPage(<CallMistakesPage />, adminRoutes({ [FIXES]: { window_days: 30, items: many } }));
    fireEvent.click(await screen.findByRole("button", { name: "Script fixes" }));
    const table = await screen.findByRole("table", { name: "Script fixes by agent and mistake" });
    // The header row plus the shown fixes, never the extra one fetched to detect the cut.
    expect(within(table).getAllByRole("row").length).toBeLessThanOrEqual(FLEET_FIXES_LIMIT + 1);
    expect(await screen.findByText(/there are more/)).toBeTruthy();
  });

  it("says nothing about more when every fix is shown", async () => {
    renderAdminPage(<CallMistakesPage />, adminRoutes({ [FIXES]: { window_days: 30, items: [fleetFix()] } }));
    fireEvent.click(await screen.findByRole("button", { name: "Script fixes" }));
    await screen.findByRole("table", { name: "Script fixes by agent and mistake" });
    expect(screen.queryByText(/there are more/)).toBeNull();
  });

  it("says one row per agent and mistake, with a fix no new call needs waiting for calls", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [FIXES]: {
          window_days: 30,
          items: [
            fleetFix({
              state: "needs_person",
              ended_because: "no_script_cause",
              times: 6,
              still_heard: false,
              version_before: null,
              version_after: null,
            }),
          ],
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Script fixes" }));
    const table = await screen.findByRole("table", { name: "Script fixes by agent and mistake" });
    const fix = within(table).getAllByRole("row")[1]!;
    expect(fix.textContent).toContain("Waiting for calls");
    expect(fix.textContent).toContain("No new call shows it. Last time, no line of the script causes it.");
    expect(within(fix).getByText("6")).toBeTruthy();
    expect(screen.queryByText(/with our team/)).toBeNull();
  });

  it("does not say our team has a fix whose script causes nothing", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [FIXES]: {
          window_days: 30,
          items: [fleetFix({ state: "needs_person", ended_because: "no_script_cause", version_before: null })],
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Script fixes" }));
    const table = await screen.findByRole("table", { name: "Script fixes by agent and mistake" });
    const fix = within(table).getAllByRole("row")[1]!;
    expect(fix.textContent).toContain("No script fix");
    expect(fix.textContent).toContain("No line of the script causes it");
    expect(screen.queryByText(/with our team$/)).toBeNull();
  });

  it("says there is nothing to judge before the first call on the engine in use", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [PLATFORM_MISTAKES_PATH]: board(
          [earlierRow(), row({ kind: "stalled", label: "Stopped after a few words", state: "never_seen", example: null })],
          { checked_calls: 0, first_call_at: null, last_call_at: "2026-12-04T08:00:00Z" },
        ),
      }),
    );
    expect(await screen.findByText("No calls on our own call loop yet")).toBeTruthy();
    expect(screen.getByText(/so there is nothing to judge\. The last checked call was on 4 Dec 2026\./)).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Mistakes callers still hear" })).toBeNull();
    for (const name of ["Too few calls to judge", "Never heard"]) {
      expect(screen.getByRole("button", { name }).getAttribute("aria-expanded")).toBe("false");
    }
    expect(document.body.textContent).not.toContain("Not fixed yet");
  });

  it("lists first what callers still hear, with how often, who fixes it and a call to open", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [PLATFORM_MISTAKES_PATH]: board([
          row({ stopped: 3, item_opened_at: "2026-12-18T10:47:00Z", agent_rules: 1, agent_rules_out: 1 }),
          row({ kind: "restated", label: "Said its last point again in other words", state: "back", fixed_in: "platform", calls: 1, accounts: 1 }),
          row({ kind: "brackets", label: "Read out something in brackets", state: "stopped", stopped: 12, example: null }),
          row({ kind: "opened_again", label: "Greeted the caller again", state: "quiet", clean_calls: 31 }),
        ]),
      }),
    );
    expect(await screen.findByText("2 kinds of mistake still reach callers")).toBeTruthy();
    const rows = within(screen.getByRole("list", { name: "Mistakes callers still hear" })).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.textContent).toContain("Heard on 6 of 40 calls · 2 clients · last on 18 Dec 2026");
    expect(rows[0]!.textContent).toContain(
      "Stopped 3 more times before callers heard it. With our team since 18 Dec 2026. The healer's rule did not help",
    );
    expect(rows[1]!.textContent).toContain("Came back");
    expect(rows[1]!.textContent).toContain("We fix it in our call rules.");
    const link = within(rows[0]!).getByRole("link", { name: "Open the call, line 9: Said the same line again" });
    expect(link.textContent).toBe("Open the call, line 9");
    expect(link.getAttribute("href")).toBe("/admin/view-as?slug=rytu&path=%2Fcalls%2Fcall-9");

    fireEvent.click(screen.getByRole("button", { name: "Stopped before callers heard them" }));
    expect(screen.getByText("Stopped 12 times before the caller heard it")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not heard any more" }));
    expect(screen.getByText("Not heard since 18 Dec 2026, over 31 calls")).toBeTruthy();
  });

  it("gives a rate only once there are a hundred calls to take it from", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({ [PLATFORM_MISTAKES_PATH]: board([row({ calls: 30, per_100_calls: 7.5 })], { checked_calls: 400 }) }),
    );
    expect(await screen.findByText(/Heard on 30 of 400 calls · 7\.5 in 100/)).toBeTruthy();
  });

  it.each([
    [{ drafts: 2, drafts_waiting: 1 }, "1 script fix waits for the owner to keep or discard."],
    [{ drafts: 2 }, "Pip fixed it in 2 scripts, and callers still hear it."],
    [{}, "The healer looks for the script line that causes it, and Pip rewrites it."],
    [{ fixed_in: "agent" as const }, "The healer adds a rule to the agent if it shows on more of its calls."],
    [{ fixed_in: "agent" as const, agent_rules: 2 }, "The healer added 2 rules to agents' call rules, and callers still hear it."],
  ])("says what is being done: %o", (over, words) => {
    expect(workLine(row({ fixed_in: "script", ...over }))).toBe(words);
  });

  it.each([
    [{ checked_calls: 12 }, "No mistake reaches callers so far, from 12 calls on our own call loop in 30 days. It takes 20 calls to say one is gone."],
    [{ checked_calls: 60 }, "No mistake reaches callers, from 60 calls on our own call loop in 30 days."],
    [{ checked_calls: 0, last_call_at: null }, "No calls on our own call loop yet, so there is nothing to judge."],
  ])("says the truth on top: %o", (over, words) => {
    const { strong, rest } = boardSummary(board([earlierRow()], over));
    expect(strong + rest).toBe(words);
  });

  it("keeps our rule's name, the last note and the note button behind Why?", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [PLATFORM_MISTAKES_PATH]: board([
          row({ note: "Rephrase rule added.", noted_at: "2026-12-10T10:00:00Z", noted_by: "Umesh" }),
        ]),
      }),
    );
    const why = await screen.findByRole("button", { name: "Why? Said the same line again" });
    const panel = document.getElementById(why.getAttribute("aria-controls")!)!;
    expect(panel.hidden).toBe(true);
    fireEvent.click(why);
    expect(panel.hidden).toBe(false);
    expect(panel.textContent).toContain('HOW TO SPEAK: "Never re-ask what they said or repeat a sentence"');
    expect(panel.textContent).toContain("Rephrase rule added. (10 Dec 2026, Umesh)");
  });

  it("opens the fold a healer item links to, at its kind", async () => {
    window.location.hash = "#wrong_language";
    renderAdminPage(<CallMistakesPage />, adminRoutes());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Too few calls to judge" }).getAttribute("aria-expanded")).toBe("true"),
    );
    await waitFor(() => expect(document.activeElement?.id).toBe("wrong_language"));
    expect(document.activeElement?.textContent).toContain("Heard on 22 earlier calls, last on 4 Dec 2026");
  });

  it("refuses a blank note in words, then posts the note and reads the board again", async () => {
    const { calls } = renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({ [`POST ${mistakeFixedPath("wrong_language")}`]: { kind: "wrong_language", fixed_at: "2026-11-01T10:00:00Z" } }),
    );
    await openNote("Answered in a different language from the caller", "Too few calls to judge");
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save note" }));
    expect(await within(dialog).findByText("Write what changed.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    const reads = calls.filter((c) => c.path === PLATFORM_MISTAKES_PATH).length;
    fireEvent.change(within(dialog).getByLabelText("What changed"), { target: { value: "  Reply-language rule tightened.  " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save note" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const sent = calls.find((c) => c.method === "POST");
    expect(sent?.path).toBe(mistakeFixedPath("wrong_language"));
    expect(JSON.parse(sent!.body!)).toEqual({ note: "Reply-language rule tightened." });
    await waitFor(() => expect(calls.filter((c) => c.path === PLATFORM_MISTAKES_PATH).length).toBeGreaterThan(reads));
  });

  it("sends one note however often Enter is pressed while it is out", async () => {
    const { calls } = renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({ [`POST ${mistakeFixedPath("said_again")}`]: stillLoading() }),
    );
    await openNote("Said the same line again");
    const dialog = screen.getByRole("dialog");
    const note = within(dialog).getByLabelText("What changed");
    fireEvent.change(note, { target: { value: "Rephrase rule added." } });
    // The form has no submit button inside it, so Enter submits it directly.
    fireEvent.submit(note.closest("form")!);
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Save note" }).getAttribute("aria-busy")).toBe("true"),
    );
    fireEvent.submit(note.closest("form")!);
    fireEvent.click(within(dialog).getByRole("button", { name: "Save note" }));
    await new Promise((settle) => setTimeout(settle, 50));
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });

  it("shows the API's refusal and keeps the dialog open", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({
        [`POST ${mistakeFixedPath("said_again")}`]: problem(400, {
          code: "mistake_fix_note_missing",
          title: "Say what was fixed",
          detail: "A fix needs a note saying what changed.",
        }),
      }),
    );
    await openNote("Said the same line again");
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("What changed"), { target: { value: "x" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save note" }));
    expect(await within(dialog).findByText(/A fix needs a note saying what changed/)).toBeTruthy();
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("refuses an admin without ops:manage in words", async () => {
    renderAdminPage(
      <CallMistakesPage />,
      adminRoutes({ [ADMIN_ME_PATH]: { ...OPERATOR, permissions: ["org:read"] } }),
    );
    expect(await screen.findByText(/does not have permission to read and note the call mistakes/)).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
});
