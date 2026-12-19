import { act, fireEvent, renderHook, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import InboundLinePage from "@/app/c/[slug]/inbound/[lineId]/page";
import InboundPage from "@/app/c/[slug]/inbound/page";
import { lineFacts } from "@/app/c/[slug]/inbound/lineFacts";
import { useTaskBox } from "@/app/c/[slug]/campaigns/taskBox";
import type { ActionsSettings, ActionTool } from "@/lib/api/actions";
import type { Agent } from "@/lib/api/agents";
import type { CampaignNumber } from "@/lib/api/campaigns";
import type { Me } from "@/lib/api/client";
import type { InboundLine } from "@/lib/api/inboundLines";
import { useCopilotSurfaceHolder, type SurfaceHolder } from "@/lib/copilot/registry";
import { EMPTY_SCRIPT, type CallScript } from "@/lib/api/script";

import { businessProfileFixture } from "./businessProfileFixture";
import { EMPTY_DIAGNOSIS, GIVE_TIME_ON } from "./fixtures/diagnosis";
import { scriptVersionsFixture } from "./campaignFixtures";
import { jobTeamAlert } from "./fixtures/sharedReads";
import { problem, renderClientPage, type ApiCall, type Routes } from "./harness";
import { SHORT_LINE, defaultCopyUnder, longLines } from "./shortCopy";

/**
 * Inbound (D-997): the list of lines and one line's page. A line says what the business's
 * numbers say when called, in one agent's voice; these tests drive its writes over the wire.
 */

const ME: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["agents:read", "org:read", "org:manage", "leads:read", "leads:dispatch"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

const AGENT_ID = "0192f0aa-3333-7000-8000-000000000002";
const OTHER_AGENT_ID = "0192f0aa-3333-7000-8000-000000000003";
const LINE_ID = "0192f0aa-4444-7000-8000-000000000001";
const OTHER_LINE_ID = "0192f0aa-4444-7000-8000-000000000002";

function agent(id: string, name: string): Agent {
  return {
    id,
    name,
    direction: "inbound",
    status: "live",
    language_primary: "te-IN",
    reply_languages: ["te-IN"],
    disclosure_line: "Namaskaram, this is an AI assistant for Sri Clinic.",
    ai_disclosure_line: "Namaskaram, this is an AI assistant for Sri Clinic.",
    ai_disclosure_enabled: true,
    recording_notice_line: "This call is being recorded.",
    caller_memory_notice_line: "I keep a short note of what you ask about.",
    caller_memory_enabled: false,
    caller_memory_available: true,
    caller_memory_paused: false,
    caller_has_screen: false,
    purpose: "sales",
    recording_notice_enabled: true,
    opening_line: "Namaskaram, this is an AI assistant for Sri Clinic. This call is being recorded.",
    script_opening_line: "",
    first_words: "Namaskaram, this is an AI assistant for Sri Clinic. This call is being recorded.",
    truthful_answer_rule: "Whatever these settings say, the agent always answers honestly when a caller asks.",
    engine: "bolna",
    published: true,
    archived_at: null,
    inbound_number_count: 1,
    extraction_fields: [],
    llm_tier: null,
    llm_tier_effective: "standard",
    llm_tier_label: "Standard",
    llm_tier_source: "platform",
    llm_surcharged: false,
  };
}

const AGENTS = [agent(AGENT_ID, "Reception"), agent(OTHER_AGENT_ID, "Evening desk")];

const SCRIPT: CallScript = { ...EMPTY_SCRIPT, opening_line: "Namaskaram, Sri Clinic." };

function line(over: Partial<InboundLine> = {}): InboundLine {
  return {
    id: LINE_ID,
    name: "Calls to your number",
    call_languages: ["te-IN"],
    example_limits: { turns_min: 3, turns_max: 5, line_max: 200 },
    agent_id: AGENT_ID,
    agent_name: "Reception",
    main_task: "",
    script: null,
    proposal: null,
    version: 0,
    published_at: null,
    live: false,
    awaits_put_live: false,
    actions_off: [],
    source_ids: [],
    numbers: [],
    created_at: "2026-11-16T04:00:00Z",
    ...over,
  };
}

function tool(name: string): ActionTool {
  return {
    id: `tool-${name}`,
    agent_id: AGENT_ID,
    config: {},
    credential_id: null,
    description: "",
    enabled: true,
    kind: "webhook",
    name,
    params: [],
    pre_call_message: null,
    provider: null,
    trigger: "",
  };
}

const ACTIONS: ActionsSettings = {
  api_actions_enabled: true,
  calendar_available: false,
  tools: [tool("book_visit"), tool("send_price_list")],
};

const NUMBER: CampaignNumber = {
  id: "num-1",
  e164: "+918041234567",
  series: "140",
  dlt_status: "approved",
  agent_id: OTHER_AGENT_ID,
  places_calls: false,
  activated: true,
  answerable: true,
  direction: "inbound",
  held: false,
  releasable: false,
  supplied_by_us: true,
};

const lineRoutes = (current: InboundLine, extra: Routes = {}): Routes => ({
  "/v1/me": ME,
  [`/v1/inbound-lines/${LINE_ID}`]: current,
  "/v1/inbound-lines": {
    lines: [current, line({ id: OTHER_LINE_ID, name: "Evening line", numbers: [{ id: "num-1", e164: NUMBER.e164 }] })],
  },
  [`/v1/inbound-lines/${LINE_ID}/calls`]: { calls: [] },
  [`/v1/inbound-lines/${LINE_ID}/test-calls`]: [],
  // The Improve section's readings, for a line with no calls yet.
  [`/v1/inbound-lines/${LINE_ID}/diagnosis`]: EMPTY_DIAGNOSIS,
  [`/v1/inbound-lines/${LINE_ID}/give-callers-time`]: GIVE_TIME_ON,
  [`/v1/inbound-lines/${LINE_ID}/test-numbers`]: { numbers: [] },
  [`/v1/inbound-lines/${LINE_ID}/script/versions`]: scriptVersionsFixture(),
  [`/v1/inbound-lines/${LINE_ID}/script/checks`]: { findings: [], blocks_live: false },
  [`/v1/inbound-lines/${LINE_ID}/notes`]: { agent_id: "agent-1", agent_name: "Front desk", fields: [], core_fields: [], digest: "empty", applied_now: false },
  [`/v1/inbound-lines/${LINE_ID}/team-alert`]: jobTeamAlert("line", LINE_ID),
  "/v1/agents": AGENTS,
  "/v1/kb/notes": { notes: [] },
  "/v1/kb/uploads": [],
  [`/v1/agents/${AGENT_ID}/actions`]: ACTIONS,
  "/v1/business-profile": businessProfileFixture(),
  "/v1/campaigns/numbers": [NUMBER],
  ...extra,
});

const linePage = () => <InboundLinePage params={Promise.resolve({ slug: "acme", lineId: LINE_ID })} />;
const listPage = () => <InboundPage params={Promise.resolve({ slug: "acme" })} />;

const writes = (calls: ApiCall[]) => calls.filter((c) => c.method !== "GET");
const bodyOf = (calls: ApiCall[], method: string, path: string) => {
  const call = calls.find((c) => c.method === method && c.path === path);
  expect(call, `${method} ${path}`).toBeTruthy();
  return JSON.parse(call?.body ?? "null") as unknown;
};

describe("the inbound list", () => {
  it("shows one row per line with its voice, numbers and state", async () => {
    await renderClientPage(listPage(), {
      "/v1/me": ME,
      "/v1/inbound-lines": {
        lines: [
          line({ live: true, script: SCRIPT, numbers: [{ id: "num-1", e164: NUMBER.e164 }] }),
          line({ id: OTHER_LINE_ID, name: "Evening line", agent_name: "Evening desk" }),
        ],
      },
    });
    const list = await screen.findByRole("list", { name: "Your inbound lines" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Live")).toBeTruthy();
    expect(within(rows[0]).getByText("Voice: Reception")).toBeTruthy();
    expect(within(rows[0]).getByText("+91 80412 34567", { exact: false })).toBeTruthy();
    expect(within(rows[1]).getByText("Draft")).toBeTruthy();
    expect(within(rows[1]).getByText("No number yet")).toBeTruthy();
    expect(within(rows[1]).getByRole("link", { name: "Evening line" }).getAttribute("href")).toBe(
      `/c/acme/inbound/${OTHER_LINE_ID}?from=list`,
    );
  });

  it("says there are none with one button when the account has no line", async () => {
    await renderClientPage(listPage(), { "/v1/me": ME, "/v1/inbound-lines": { lines: [] } });
    expect(await screen.findByText("No inbound lines yet.")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "New line" })).toHaveLength(1);
  });

  it("starts a line in the chosen agent's voice", async () => {
    const created = line({ agent_id: OTHER_AGENT_ID, agent_name: "Evening desk" });
    const rendered = await renderClientPage(listPage(), {
      "/v1/me": ME,
      "/v1/inbound-lines": { lines: [] },
      "/v1/agents": AGENTS,
      "POST /v1/inbound-lines": created,
    });
    await screen.findByText("No inbound lines yet.");
    fireEvent.click(screen.getByRole("button", { name: "New line" }));
    fireEvent.change(await screen.findByLabelText("Whose voice answers?"), { target: { value: OTHER_AGENT_ID } });
    fireEvent.click(screen.getByRole("button", { name: "Start the line" }));
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(1));
    expect(bodyOf(rendered.calls, "POST", "/v1/inbound-lines")).toEqual({ agent_id: OTHER_AGENT_ID });
  });

  it("starts one line when Start the line is pressed twice at once", async () => {
    const rendered = await renderClientPage(listPage(), {
      "/v1/me": ME,
      "/v1/inbound-lines": { lines: [] },
      "/v1/agents": AGENTS,
      "POST /v1/inbound-lines": line(),
    });
    await screen.findByText("No inbound lines yet.");
    fireEvent.click(screen.getByRole("button", { name: "New line" }));
    await screen.findByLabelText("Whose voice answers?");
    const start = screen.getByRole("button", { name: "Start the line" });
    fireEvent.click(start);
    fireEvent.click(start);
    await waitFor(() => expect(writes(rendered.calls).length).toBeGreaterThan(0));
    await new Promise((settle) => setTimeout(settle, 50));
    expect(writes(rendered.calls)).toHaveLength(1);
  });
});

describe("what Pip is told on a line's page", () => {
  /**
   * The page declared nothing, so Pip knew only that some Inbound page was open and answered
   * about another agent (19 Dec 2026). FAILS IF: the line stops saying which line it is.
   */
  it("names the line, its agent and that it has no main task", async () => {
    let holder: SurfaceHolder | null = null;
    function Probe() {
      holder = useCopilotSurfaceHolder();
      return null;
    }
    await renderClientPage(
      <>
        {linePage()}
        <Probe />
      </>,
      lineRoutes(line()),
    );
    await screen.findByRole("textbox", { name: "What this line is for" });
    const surface = (holder as SurfaceHolder | null)?.read();
    const facts = Object.fromEntries((surface?.facts ?? []).map((fact) => [fact.key, fact.value]));
    expect(surface?.route).toBe(`/c/acme/inbound/${LINE_ID}`);
    expect(facts).toMatchObject({
      inbound_line_id: LINE_ID,
      agent_id: AGENT_ID,
      agent_name: "Reception",
      main_task: "not written yet",
      script: "not written yet",
      script_draft: "none",
    });
  });

  it("keeps a long main task inside what the server accepts", () => {
    const task = lineFacts(line({ main_task: "x".repeat(4000) })).find((fact) => fact.key === "main_task");
    expect(task?.value.length).toBeLessThanOrEqual(2000);
  });

  it("shows the main task Pip saved in a box nobody typed in, and leaves typed words alone", () => {
    const { result, rerender } = renderHook(({ saved }) => useTaskBox(saved), { initialProps: { saved: "" } });
    expect(result.current.editing).toBe(true);
    rerender({ saved: "Help callers." });
    expect([result.current.editing, result.current.text]).toEqual([false, "Help callers."]);

    const typing = renderHook(({ saved }) => useTaskBox(saved), { initialProps: { saved: "" } });
    act(() => typing.result.current.setText("My own words"));
    typing.rerender({ saved: "Help callers." });
    expect([typing.result.current.editing, typing.result.current.text]).toEqual([true, "My own words"]);
  });
});

describe("one inbound line", () => {
  it("saves the main task", async () => {
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(line(), { [`PATCH /v1/inbound-lines/${LINE_ID}`]: line({ main_task: "Book visits." }) }),
    );
    const task = await screen.findByRole("textbox", { name: "What this line is for" });
    fireEvent.change(task, { target: { value: "Book visits." } });
    fireEvent.click(within(task.closest("section") ?? document.body).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(1));
    expect(bodyOf(rendered.calls, "PATCH", `/v1/inbound-lines/${LINE_ID}`)).toEqual({ main_task: "Book visits." });
    // Phone numbers names each number's line, so a change to the line reads that list again.
    const numberReads = () => rendered.calls.filter((c) => c.path === "/v1/campaigns/numbers").length;
    await waitFor(() => expect(numberReads()).toBeGreaterThan(1));
  });

  it("says the server's own reason when a new line name is refused", async () => {
    await renderClientPage(
      linePage(),
      lineRoutes(line(), {
        [`PATCH /v1/inbound-lines/${LINE_ID}`]: problem(422, { title: "Name this line", detail: "Give the line a short name." }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Edit Line name: Calls to your number" }));
    const box = screen.getByRole("textbox", { name: "Line name" });
    fireEvent.change(box, { target: { value: "​" } });
    fireEvent.click(within(box.closest("form") as HTMLElement).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Give the line a short name.")).toBeTruthy();
  });

  it.each([
    ["shows what the line says first on calls it makes, once that is written", "Hello, ringing you back.", true],
    ["offers no such part where none is written", "", false],
  ])("%s", async (_name, placed, shown) => {
    await renderClientPage(
      <InboundLinePage params={Promise.resolve({ slug: "acme", lineId: LINE_ID })} />,
      lineRoutes(line({ main_task: "Book visits.", script: { ...SCRIPT, outbound_opening_line: placed } })),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Edit script" }));
    await screen.findAllByText("First thing it says");
    expect(screen.queryAllByText("First thing it says when it calls").length > 0).toBe(shown);
  });

  it("puts the keyboard back on the script once Pip's draft is discarded", async () => {
    const proposal = {
      id: "prop-1",
      status: "ready" as const,
      script: { ...SCRIPT, opening_line: "Namaskaram, thanks for calling Sri Clinic." },
      base_script: EMPTY_SCRIPT,
      left_out: [],
      disclosure: null,
      note: null,
      reason: null,
      why: {},
      fixes: null,
      requested_at: "2026-11-16T04:05:00Z",
    };
    let gone = false;
    await renderClientPage(
      <InboundLinePage params={Promise.resolve({ slug: "acme", lineId: LINE_ID })} />,
      lineRoutes(line({ main_task: "Book visits." }), {
        [`/v1/inbound-lines/${LINE_ID}`]: () =>
          line({ main_task: "Book visits.", script: proposal.script, proposal: gone ? null : proposal }),
        [`DELETE /v1/inbound-lines/${LINE_ID}/proposal/prop-1`]: () => {
          gone = true;
          return null;
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Edit script" })));
  });

  it("keeps Pip's draft by its proposal id and the script and version it was shown over", async () => {
    const proposal = {
      id: "prop-1",
      status: "ready" as const,
      script: { ...SCRIPT, opening_line: "Namaskaram, thanks for calling Sri Clinic." },
      base_script: EMPTY_SCRIPT,
      left_out: [],
      disclosure: null,
      note: null,
      reason: null,
      why: {},
      fixes: null,
      requested_at: "2026-11-16T04:05:00Z",
    };
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(line({ main_task: "Book visits.", proposal, version: 7 }), {
        [`PUT /v1/inbound-lines/${LINE_ID}/script`]: line({ main_task: "Book visits.", script: proposal.script, live: true }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add it to my draft" }));
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(1));
    expect(bodyOf(rendered.calls, "PUT", `/v1/inbound-lines/${LINE_ID}/script`)).toEqual({
      script: proposal.script,
      expected_version: 7,
      edited_from: EMPTY_SCRIPT,
      proposal_id: "prop-1",
    });
  });

  it("says a stale save changed nothing and reloads the line from its Reload", async () => {
    const proposal = {
      id: "prop-1",
      status: "ready" as const,
      script: { ...SCRIPT, opening_line: "Namaskaram, thanks for calling Sri Clinic." },
      base_script: EMPTY_SCRIPT,
      left_out: [],
      disclosure: null,
      note: null,
      reason: null,
      why: {},
      fixes: null,
      requested_at: "2026-11-16T04:05:00Z",
    };
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(line({ main_task: "Book visits.", proposal, version: 3 }), {
        [`PUT /v1/inbound-lines/${LINE_ID}/script`]: problem(409, {
          type: "https://whybvoice.com/problems/script_changed_elsewhere",
          title: "We could not complete that",
          status: 409,
          detail: "Someone else changed this script after you opened it.",
          remediation: "Reload to see their version, then make your change again.",
        }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add it to my draft" }));
    expect(await screen.findByText("Someone else changed this script after you opened it.")).toBeTruthy();
    const reads = () => rendered.calls.filter((c) => c.method === "GET" && c.path === `/v1/inbound-lines/${LINE_ID}`).length;
    await waitFor(() => expect(reads()).toBeGreaterThan(1));
    const before = reads();
    fireEvent.click(screen.getByRole("button", { name: "Reload the script" }));
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByText("Someone else changed this script after you opened it.")).toBeNull());
  });

  it("switches an action off for this line only", async () => {
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(line(), {
        [`PUT /v1/inbound-lines/${LINE_ID}/actions`]: line({ actions_off: ["send_price_list"] }),
      }),
    );
    const toggle = await screen.findByRole("switch", { name: "send_price_list" });
    expect((toggle as HTMLInputElement).checked).toBe(true);
    fireEvent.click(toggle);
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(1));
    expect(bodyOf(rendered.calls, "PUT", `/v1/inbound-lines/${LINE_ID}/actions`)).toEqual({ off: ["send_price_list"] });
  });

  it("gives the way to verify when a number waits for the business check", async () => {
    await renderClientPage(
      linePage(),
      lineRoutes(line(), {
        [`POST /v1/inbound-lines/${LINE_ID}/numbers`]: problem(422, {
          type: "https://whybvoice.com/problems/number_not_activated",
          title: "We cannot do that",
          detail: "We have not yet verified this business's identity.",
        }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add a number" }));
    fireEvent.click(await screen.findByRole("button", { name: "Move it here" }));
    const verify = await screen.findByRole("link", { name: "Verify your business" });
    expect(verify.getAttribute("href")).toBe("/c/acme/verify-business");
  });

  it("adds a number and says which line it moves from", async () => {
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(line(), {
        [`POST /v1/inbound-lines/${LINE_ID}/numbers`]: line({ numbers: [{ id: "num-1", e164: NUMBER.e164 }] }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add a number" }));
    expect(await screen.findByText("It moves from Evening line.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Move it here" }));
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(1));
    expect(bodyOf(rendered.calls, "POST", `/v1/inbound-lines/${LINE_ID}/numbers`)).toEqual({ number_id: "num-1" });
  });

  it("rings the owner's phone with a draft line, a saved number one tap away, and lists the call", async () => {
    const CALL_ID = "0192f0aa-5555-7000-8000-000000000001";
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(line({ main_task: "Book visits.", script: SCRIPT }), {
        [`/v1/inbound-lines/${LINE_ID}/test-numbers`]: { numbers: ["+919876543210"] },
        [`/v1/inbound-lines/${LINE_ID}/test-calls`]: [
          { call_id: CALL_ID, placed_at: "2026-11-16T05:00:00Z", status: "completed", duration_s: 64, has_recording: false, can_end: false },
        ],
        [`POST /v1/inbound-lines/${LINE_ID}/test-call`]: { status: "queued", blocked_reason: null, blocked_rule: null, call_id: CALL_ID },
        // The Improve section reviews the latest test call.
        [`/v1/calls/${CALL_ID}`]: { steps: [], mistakes: [] },
      }),
    );
    const fold = (await screen.findByRole("heading", { name: "Test call" })).closest("section") as HTMLElement;
    // Before Calls taken, as on a campaign's page.
    const headings = screen.getAllByRole("heading").map((h) => h.textContent);
    expect(headings.indexOf("Test call")).toBeLessThan(headings.indexOf("Calls taken"));
    const box = (await within(fold).findByRole("textbox", { name: /Number to call/ })) as HTMLInputElement;
    await waitFor(() => expect(box.value).toBe("+919876543210"));
    // The saved numbers are the account's, kept by the campaigns; a line only uses them.
    expect(within(fold).queryByRole("button", { name: /Remove/ })).toBeNull();
    // Vouching for the number is the owner's own tick (D-855): never assumed, and required,
    // since a test call rings only the owner's own phone.
    const mine = within(fold).getByRole("checkbox", { name: /This number is my own/ }) as HTMLInputElement;
    expect(mine.checked).toBe(false);
    expect(within(fold).getByRole("button", { name: "Call me" }).getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(mine);
    fireEvent.click(within(fold).getByRole("button", { name: "Call me" }));
    const testCall = `/v1/inbound-lines/${LINE_ID}/test-call`;
    await waitFor(() => expect(writes(rendered.calls).filter((c) => c.path === testCall)).toHaveLength(1));
    expect(bodyOf(rendered.calls, "POST", testCall)).toEqual({
      number: "+919876543210",
      number_is_mine: true,
    });
    expect(await within(fold).findByText(/Calling you now/)).toBeTruthy();
    expect(within(fold).getByText("Your test calls")).toBeTruthy();
    for (const link of within(fold).getAllByRole("link", { name: "Open the call" })) {
      expect(link.getAttribute("href")).toBe(`/c/acme/calls/${CALL_ID}`);
    }
  });

  it("asks for the script before a line can be heard", async () => {
    await renderClientPage(linePage(), lineRoutes(line()));
    const fold = (await screen.findByRole("heading", { name: "Test call" })).closest("section") as HTMLElement;
    expect(within(fold).getByText("Write the script first, then hear it here.")).toBeTruthy();
    expect(within(fold).queryByRole("button", { name: "Call me" })).toBeNull();
  });

  it("offers Put it live for a saved script that is not live yet", async () => {
    await renderClientPage(linePage(), lineRoutes(line({ main_task: "Book visits.", script: SCRIPT })));
    expect(await screen.findByRole("button", { name: "Put it live" })).toBeTruthy();
    expect(screen.getByText("Not live yet")).toBeTruthy();
  });

  it("says a number on a line that is not live answers nobody, with the button that puts it live (D3)", async () => {
    const withNumber = line({ main_task: "Book visits.", script: SCRIPT, numbers: [{ id: "num-1", e164: NUMBER.e164 }] });
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(withNumber, {
        [`POST /v1/inbound-lines/${LINE_ID}/publish`]: { ...withNumber, live: true },
      }),
    );
    const fold = (await screen.findByRole("heading", { name: "Numbers" })).closest("section") as HTMLElement;
    expect(within(fold).getByText("Not answering")).toBeTruthy();
    fireEvent.click(within(fold).getByRole("button", { name: "Put this line live" }));
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(1));
    expect(writes(rendered.calls)[0]?.path).toBe(`/v1/inbound-lines/${LINE_ID}/publish`);
  });

  it("asks for the script first when a draft line has a number", async () => {
    await renderClientPage(linePage(), lineRoutes(line({ numbers: [{ id: "num-1", e164: NUMBER.e164 }] })));
    const fold = (await screen.findByRole("heading", { name: "Numbers" })).closest("section") as HTMLElement;
    expect(within(fold).getByText("Not answering")).toBeTruthy();
    expect(within(fold).queryByRole("button", { name: "Put this line live" })).toBeNull();
    expect(within(fold).getByRole("link", { name: "Write the script" }).getAttribute("href")).toBe("#line-script");
  });

  it("offers Put it live on a live line whose edit was kept but not put live", async () => {
    const live = line({ main_task: "Book visits.", script: SCRIPT, live: true, published_at: "2026-11-16T05:00:00Z" });
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(live, {
        [`PUT /v1/inbound-lines/${LINE_ID}/actions`]: problem(502, {
          title: "Saved, but not live yet",
          detail: "The voice platform did not answer.",
          remediation: "Press Put it live to finish; your change is kept.",
        }),
        [`POST /v1/inbound-lines/${LINE_ID}/publish`]: live,
      }),
    );
    expect(await screen.findByText("Live")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Put it live" })).toBeNull();
    fireEvent.click(await screen.findByRole("switch", { name: "send_price_list" }));
    fireEvent.click(await screen.findByRole("button", { name: "Put it live" }));
    await waitFor(() => expect(writes(rendered.calls).map((c) => c.path)).toContain(`/v1/inbound-lines/${LINE_ID}/publish`));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Put it live" })).toBeNull());
  });

  it("says a live line's last change is not on calls yet, with the button that puts it there", async () => {
    // As read after a reload: nothing on this page was refused, the line itself says so.
    const behind = line({ main_task: "Book visits.", script: SCRIPT, live: true, awaits_put_live: true });
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(behind, { [`POST /v1/inbound-lines/${LINE_ID}/publish`]: { ...behind, awaits_put_live: false } }),
    );
    expect(await screen.findByText("Last change not live")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Put it live" }));
    await waitFor(() => expect(screen.queryByText("Last change not live")).toBeNull());
    expect(writes(rendered.calls)[0]?.path).toBe(`/v1/inbound-lines/${LINE_ID}/publish`);
  });

  it("keeps the header's Put it live away from a live line whose edit went live", async () => {
    const live = line({ main_task: "Book visits.", script: SCRIPT, live: true, published_at: "2026-11-16T05:00:00Z" });
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(live, {
        [`PATCH /v1/inbound-lines/${LINE_ID}`]: problem(502, { title: "Saved, but not live yet", detail: "Not answered." }),
        [`PUT /v1/inbound-lines/${LINE_ID}/actions`]: { ...live, actions_off: ["send_price_list"] },
      }),
    );
    // A voice change refused after it was kept, then an edit that put the line live again.
    fireEvent.change(await screen.findByLabelText("Agent"), { target: { value: OTHER_AGENT_ID } });
    expect(await screen.findByRole("button", { name: "Put it live" })).toBeTruthy();
    expect(screen.getByText("Not answered.")).toBeTruthy();
    fireEvent.click(await screen.findByRole("switch", { name: "send_price_list" }));
    await waitFor(() => expect(writes(rendered.calls)).toHaveLength(2));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Put it live" })).toBeNull());
    expect(screen.queryByText("Not answered.")).toBeNull();
  });

  it("shows no warning on the numbers of a live line", async () => {
    await renderClientPage(
      linePage(),
      lineRoutes(line({ script: SCRIPT, live: true, numbers: [{ id: "num-1", e164: NUMBER.e164 }] })),
    );
    const fold = (await screen.findByRole("heading", { name: "Numbers" })).closest("section") as HTMLElement;
    expect(within(fold).queryByText("Not answering")).toBeNull();
    expect(within(fold).queryByRole("button", { name: "Put this line live" })).toBeNull();
  });

  it("says which number of a live line our calls do not reach, with the way to its page", async () => {
    const current = line({
      script: SCRIPT,
      live: true,
      numbers: [
        { id: "num-1", e164: NUMBER.e164 },
        { id: "num-2", e164: "+918041234568" },
      ],
    });
    await renderClientPage(
      linePage(),
      lineRoutes(current, {
        "/v1/campaigns/numbers": [NUMBER, { ...NUMBER, id: "num-2", e164: "+918041234568", answerable: false }],
      }),
    );
    const fold = (await screen.findByRole("heading", { name: "Numbers" })).closest("section") as HTMLElement;
    expect(await within(fold).findByText("Some calls do not reach this line yet.")).toBeTruthy();
    expect(within(fold).getAllByText("Not answering")).toHaveLength(1);
    expect(within(fold).getByText("Not answering").closest("li")?.textContent).toContain("+91 80412 34568");
    expect(within(fold).getByRole("link", { name: "Check your numbers" }).getAttribute("href")).toBe("/c/acme/phone-number");
  });

  it("reads the account's numbers again once a line goes live, so they stop reading as set up", async () => {
    const withNumber = line({ main_task: "Book visits.", script: SCRIPT, numbers: [{ id: "num-1", e164: NUMBER.e164 }] });
    const rendered = await renderClientPage(
      linePage(),
      lineRoutes(withNumber, { [`POST /v1/inbound-lines/${LINE_ID}/publish`]: { ...withNumber, live: true } }),
    );
    const reads = () => rendered.calls.filter((c) => c.method === "GET" && c.path === "/v1/campaigns/numbers").length;
    const button = await screen.findByRole("button", { name: "Put this line live" });
    await waitFor(() => expect(reads()).toBe(1));
    fireEvent.click(button);
    await waitFor(() => expect(reads()).toBe(2));
  });

  it("says a live line's numbers answer nobody while its voice is not taking calls", async () => {
    await renderClientPage(
      linePage(),
      lineRoutes(line({ script: SCRIPT, live: true, numbers: [{ id: "num-1", e164: NUMBER.e164 }] }), {
        "/v1/agents": [{ ...agent(AGENT_ID, "Reception"), status: "paused" }, agent(OTHER_AGENT_ID, "Evening desk")],
      }),
    );
    const fold = (await screen.findByRole("heading", { name: "Numbers" })).closest("section") as HTMLElement;
    expect(await within(fold).findByText("Reception is not taking calls, so callers hear nothing.")).toBeTruthy();
    expect(within(fold).getByText("Not answering")).toBeTruthy();
    expect(within(fold).getByRole("link", { name: "Open Reception" }).getAttribute("href")).toBe(`/c/acme/agents/${AGENT_ID}`);
    // Putting the line live again would not help; the voice is the fix.
    expect(within(fold).queryByRole("button", { name: "Put this line live" })).toBeNull();
  });

  it("counts only the sources still in the pick list as chosen", async () => {
    const KEPT = "0192f0aa-5555-7000-8000-0000000000a1";
    const GONE = "0192f0aa-5555-7000-8000-0000000000a2";
    await renderClientPage(
      linePage(),
      lineRoutes(line({ source_ids: [KEPT, GONE] }), {
        "/v1/kb/notes": {
          notes: [{ id: KEPT, name: "Opening hours", state: "in_use", version: 1, chunks: 1, changed_at: "2026-11-16T04:00:00Z", restorable: false }],
        },
      }),
    );
    await screen.findByRole("checkbox", { name: /Opening hours/ });
    expect(screen.getByText("1 chosen")).toBeTruthy();
    expect(screen.queryByText("2 chosen")).toBeNull();
  });

  it("keeps Archive off while the line answers a number, which the server refuses", async () => {
    await renderClientPage(linePage(), lineRoutes(line({ numbers: [{ id: "num-1", e164: NUMBER.e164 }] })));
    const fold = (await screen.findByRole("heading", { name: "Archive" })).closest("section") as HTMLElement;
    const toggle = within(fold).queryByRole("button", { name: "Archive", expanded: false });
    if (toggle) fireEvent.click(toggle);
    const archive = await within(fold).findByRole("button", { name: "Archive this line" });
    expect((archive as HTMLButtonElement).disabled).toBe(true);
    expect(within(fold).getByText("Move its numbers to another line first.")).toBeTruthy();
  });

  it("lets a line with no number be archived", async () => {
    await renderClientPage(linePage(), lineRoutes(line()));
    const fold = (await screen.findByRole("heading", { name: "Archive" })).closest("section") as HTMLElement;
    const toggle = within(fold).queryByRole("button", { name: "Archive", expanded: false });
    if (toggle) fireEvent.click(toggle);
    const archive = await within(fold).findByRole("button", { name: "Archive this line" });
    expect((archive as HTMLButtonElement).disabled).toBe(false);
  });

  it("links from the calls it took to all its calls in the call log (D-1006)", async () => {
    await renderClientPage(
      linePage(),
      lineRoutes(line(), {
        [`/v1/inbound-lines/${LINE_ID}/calls`]: {
          calls: [{ id: "call-1", started_at: "2026-11-16T05:00:00Z", duration_s: 64, status: "completed", outcome_tag: "answered" }],
        },
      }),
    );
    const fold = (await screen.findByRole("heading", { name: "Calls taken" })).closest("section") as HTMLElement;
    const all = await within(fold).findByRole("link", { name: "All its calls" });
    expect(all.getAttribute("href")).toBe(`/c/acme/calls?inbound_line_id=${LINE_ID}`);
  });
});

describe("the inbound screens speak in short lines", () => {
  const copy = defaultCopyUnder(["src/app/c/[slug]/inbound"], {
    attrs: /^(info|title|aria-label|placeholder)$/,
    constants: /_INFO$|_PLACEHOLDER$/,
  });

  it("reads the screens at all", () => {
    expect(copy.some((c) => c.text === "Add a number")).toBe(true);
  });

  it(`keeps every default line to about ${SHORT_LINE} characters`, () => {
    expect(longLines(copy)).toEqual([]);
  });
});
