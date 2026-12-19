import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import OpsHealerPage from "@/app/admin/ops/healer/page";
import {
  HEALER_LIST_LIMIT,
  type HealerAction,
  type HealerIncident,
  type HealerOverview,
  type HealerResults,
} from "@/lib/api/opsHealer";
import openapi from "@/lib/api/openapi.json";
import { useAssistantRequests, type AssistantRequest } from "@/lib/copilot/launcher";

import { actionHref } from "@/app/admin/ops/healer/actionLink";
import { groupByClient } from "@/app/admin/ops/healer/Problems";

import { renderAdminRoute } from "./adminRoute";
import { problem, stillLoading } from "./harness";

/**
 * The auto-healer screen (founder, 19 Dec 2026: "14 problems are waiting for you", thirteen of
 * them the same sentence with no client, agent, mistake or button).
 *
 * Every word, the bucket and the one main button come from the API (`apps/api/healer/board.py`
 * and `wording.py`). These pin the screen's half: problems grouped by client and agent, only
 * what needs a person counted at the top, waits in their own fold, each button's address, the
 * raw code reachable for log searches, and the step-up confirmation on "Mark as handled".
 */

const ME: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-8888-7000-8000-0000000000a2",
  role: "operator",
  permissions: ["ops:manage"],
};

const MONEY = "019f1000-0000-7000-8000-0000000000m1";
const OUTBOX = "019f1000-0000-7000-8000-0000000000o1";

function incident(over: Partial<HealerIncident>): HealerIncident {
  return {
    id: MONEY,
    ref: "000000m1",
    playbook: "money_review",
    trigger_code: "bolna_wallet_low",
    scope: "platform",
    tenant_id: null,
    agent_id: null,
    state: "escalated",
    attempts: 0,
    next_attempt_at: null,
    component: null,
    public: false,
    public_title: null,
    last_outcome: "escalated",
    opened_at: "2026-10-10T12:47:00Z",
    mitigated_at: null,
    escalated_at: "2026-10-10T12:48:00Z",
    resolved_at: null,
    kind: {
      code: "bolna_wallet_low",
      title: "The voice platform wallet is low",
      meaning: "Bolna's wallet will run out soon, and calls stop when it does.",
      next_step: "Top up the Bolna wallet.",
    },
    group: "Money: needs your review",
    automatic: false,
    progress: "Not fixable automatically, handed to you",
    finding:
      "3 of 14 charged calls differ since 09 Oct 19:12 IST. premium: we hold ₹2.50/min, charges imply ₹2.75/min. One rate explains all. Alarm open.",
    bucket: "needs_person",
    problem: "The voice platform wallet is low",
    why: "Not fixable automatically, handed to you.",
    waiting_for: null,
    closed_reason: null,
    client: null,
    agent_name: null,
    place: null,
    calls: null,
    last_call_at: null,
    seen_count: 1,
    last_seen_at: null,
    action: { kind: "close", label: "Mark as handled", target: null },
    ...over,
  };
}

const CLIENT = { id: "019f1000-0000-7000-8000-0000000000c1", name: "Sri Clinic", slug: "sri-clinic" };
const AGENT = "019f1000-0000-7000-8000-0000000000a1";
const CAMPAIGN = "019f1000-0000-7000-8000-0000000000d1";

const MISTAKE = incident({
  id: "019f1000-0000-7000-8000-0000000000k1",
  ref: "000000k1",
  finding: null,
  playbook: "call_mistake_fix",
  trigger_code: "call_mistake_seen",
  tenant_id: CLIENT.id,
  agent_id: AGENT,
  automatic: true,
  problem: "Said the same line again",
  why: "Pip rewrote the line (2 tries) and the check still finds the mistake.",
  client: CLIENT,
  agent_name: "Anjali",
  place: {
    kind: "campaign",
    id: CAMPAIGN,
    name: "Diabetes camp",
    archived: false,
    script_lines: ["Step 2: Shall I book a visit for you?"],
    more_lines: 2,
  },
  calls: 4,
  last_call_at: "2026-11-29T06:30:00Z",
  action: { kind: "open_script", label: "Open the campaign", target: null },
});

const WEBHOOKS = incident({
  id: "019f1000-0000-7000-8000-0000000000w1",
  ref: "000000w1",
  finding: null,
  playbook: "engine_webhooks",
  trigger_code: "engine_webhook_sweep_incomplete",
  state: "mitigated",
  attempts: 1,
  last_outcome: "acted",
  bucket: "working",
  problem: "Some agents' call-update links could not be checked",
  why: "Automatic fix tried (1 try); checking that it worked.",
  automatic: true,
  action: null,
});

const WAITING = incident({
  id: "019f1000-0000-7000-8000-0000000000v1",
  ref: "000000v1",
  finding: null,
  state: "mitigated",
  bucket: "waiting",
  waiting_for: "carrier_keys",
  problem: "An agent's calls are failing",
  why: "The phone company's keys are not saved.",
  client: CLIENT,
  tenant_id: CLIENT.id,
  agent_id: AGENT,
  agent_name: "Anjali",
  action: { kind: "open_credential", label: "Open Credentials and keys", target: "plivo_auth_token" },
});

const INCIDENTS: HealerIncident[] = [incident({}), MISTAKE, WAITING, WEBHOOKS];

const RESULTS: HealerResults = {
  days: 7,
  counts: { repaired: 1, undone: 0, came_back: 0, closed: 1 },
  items: [
    {
      id: OUTBOX,
      kind: "repaired",
      at: "2026-10-10T14:00:00Z",
      problem: "Background jobs failed after every retry",
      outcome: "Ran the failed jobs again.",
      client: null,
      agent_id: null,
      agent_name: null,
      place: null,
      incident_id: OUTBOX,
      postmortem: "Background jobs failed after every retry.\nTimeline:\n- 10 Oct 19:30 IST act ok",
    },
    {
      id: "019f1000-0000-7000-8000-0000000000r2",
      kind: "closed",
      at: "2026-10-10T13:00:00Z",
      problem: "Said too much in one turn",
      outcome: "Not caused by the script; handled by the speech rules.",
      client: CLIENT,
      agent_id: AGENT,
      agent_name: "Anjali",
      place: { ...MISTAKE.place!, script_lines: [], more_lines: 0 },
      incident_id: "019f1000-0000-7000-8000-0000000000r2",
      postmortem: null,
    },
  ],
  checks: [
    {
      playbook: "number_reconcile",
      title: "Phone number check",
      state: "failed",
      runs: 7,
      failed: 7,
      line: "7 runs, 7 failed",
      last_at: "2026-12-19T03:37:00Z",
      reason: "Phone carrier: Missing the Plivo account id and the Plivo token.",
      action: { kind: "open_credential", label: "Open Credentials and keys", target: "plivo_auth_token" },
      what: "Put each number's agent back where the platform moved it.",
    },
    {
      playbook: "engine_drift",
      title: "Agent settings check",
      state: "ok",
      runs: 336,
      failed: 0,
      line: "336 runs, nothing to fix",
      last_at: "2026-12-19T03:37:00Z",
      reason: null,
      action: null,
      what: "Read every live agent back from the voice platform.",
    },
  ],
};

const OVERVIEW: HealerOverview = {
  enabled: true,
  line_forwarding: "forwarded",
  paused: ["outbox_replay", "not_a_playbook"],
  unknown_paused: ["not_a_playbook"],
  shadow: [],
  playbooks: [
    {
      key: "outbox_replay",
      title: "Failed background jobs",
      triggers: ["outbox_dead_letter"],
      woken_by: [INCIDENTS[0]!.kind],
      action: "Put each job's dead letters back on the queue.",
      verify: "That job's dead-letter count is back to zero.",
      undo: "None needed.",
      max_attempts: 2,
      cooldown_s: 1800,
      blast_radius: "platform",
      job: null,
      automatic: true,
      pausable: true,
      paused: true,
    },
    {
      key: "money_review",
      title: "Money: needs your review",
      triggers: ["bolna_wallet_low"],
      woken_by: [INCIDENTS[0]!.kind],
      action: "Open an incident and page. The healer never moves money.",
      verify: "A person resolves the incident.",
      undo: "Not applicable.",
      max_attempts: 0,
      cooldown_s: 86400,
      blast_radius: "platform",
      job: null,
      automatic: false,
      pausable: true,
      paused: false,
    },
  ],
  paging: {
    whatsapp_available: true,
    whatsapp_reason: null,
    whatsapp_enabled: true,
    founder_number_set: true,
    founder_number_from_console: true,
    email_set: true,
  },
  open_incidents: 4,
  escalated_incidents: 2,
  waiting_incidents: 1,
  metrics: { days: 7, actions: 4, failed: 1, undone: 0, shadow: 0, recurrences: 1 },
};

const ACTIONS: HealerAction[] = [
  {
    id: "019f1000-0000-7000-8000-0000000000l1",
    at: "2026-10-10T13:00:00Z",
    incident_id: MONEY,
    playbook: "money_review",
    step: "escalate",
    outcome: "ok",
    attempt: 0,
    tenant_id: null,
    agent_id: null,
    alarm_code: "bolna_wallet_low",
    detail: null,
    actor_type: "healer",
  },
];

function routes(extra: Record<string, unknown> = {}) {
  return {
    [ADMIN_ME_PATH]: ME,
    "/v1/ops/healer": OVERVIEW,
    "/v1/ops/healer/incidents?open_only=true&limit=51": { items: INCIDENTS },
    "/v1/ops/healer/results?limit=50": RESULTS,
    ...extra,
  };
}

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

function row(title: string): HTMLElement {
  const li = screen.getByText(title, { selector: "p" }).closest("li");
  if (!li) throw new Error(`no row for ${title}`);
  return li;
}

async function menu(title: string): Promise<HTMLElement> {
  const button = within(row(title)).getByRole("button", { name: `More actions for ${title}` });
  // With no pointer press before it, a click is what a screen reader sends; it toggles the menu.
  fireEvent.click(button);
  return screen.findByRole("menu");
}

const choose = async (title: string, item: string) =>
  fireEvent.click(within(await menu(title)).getByRole("menuitem", { name: item }));

describe("the problems", () => {
  it("names the client, agent, mistake, place, line, calls and why, with one button", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    expect(screen.getAllByRole("link", { name: "Sri Clinic" })[0]!.getAttribute("href")).toBe(
      `/admin/tenants/${CLIENT.id}`,
    );
    expect(screen.getAllByText("Anjali").length).toBeGreaterThan(0);
    const mistake = row("Said the same line again");
    for (const said of [
      "Campaign “Diabetes camp”. 4 calls, last 29 Nov",
      "Step 2: Shall I book a visit for you?",
      "and 2 more lines",
      "Pip rewrote the line (2 tries)",
    ]) {
      expect(mistake.textContent).toContain(said);
    }
    const open = within(mistake).getByRole("link", { name: "Open the campaign" });
    expect(decodeURIComponent(open.getAttribute("href") ?? "")).toContain(`/campaigns/${CAMPAIGN}`);
  });

  it("says what keeps pages off WhatsApp in words, with one button, the code behind Why?", async () => {
    const paging = { ...OVERVIEW.paging, whatsapp_available: false, whatsapp_reason: "no_provider_configured" };
    await renderAdminRoute(<OpsHealerPage />, routes({ "/v1/ops/healer": { ...OVERVIEW, paging } }));
    await settle();
    expect(screen.getByText("WhatsApp is not set up yet.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Set up WhatsApp" }).getAttribute("href")).toContain("setting=whatsapp_provider");
    expect(screen.getByText("no_provider_configured").closest("details")?.open).toBe(false);
  });

  it("counts only what needs a person, and folds the waits and the healer's own work", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    const top = screen.getByText(/problems need/).closest("p")!;
    expect(top.textContent).toContain("2 problems need you now, 1 waits for something else.");
    expect(within(top).getAllByText(/./, { selector: "b" })[0]!.textContent).toBe("2");
    expect(top.textContent).toContain("Pip repaired 1 and closed 1 more.");
    for (const fold of ["Waiting for something else", "Pip is on these"]) {
      expect(screen.getByRole("button", { name: fold }).getAttribute("aria-expanded")).toBe("false");
    }
    fireEvent.click(screen.getByRole("button", { name: "Waiting for something else" }));
    const key = within(row("An agent's calls are failing")).getByRole("link", {
      name: "Open Credentials and keys",
    });
    expect(key.getAttribute("href")).toBe("/admin/ops/config?section=credentials&credential=plivo_auth_token");
  });

  it("says nothing needs you when nothing does", async () => {
    await renderAdminRoute(
      <OpsHealerPage />,
      routes({
        "/v1/ops/healer": { ...OVERVIEW, open_incidents: 0, escalated_incidents: 0, waiting_incidents: 0 },
        "/v1/ops/healer/incidents?open_only=true&limit=51": { items: [] },
      }),
    );
    await settle();
    expect(screen.getByText("Nothing needs you now")).toBeTruthy();
    expect(screen.getByText("Nothing needs you now.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Waiting for something else" })).toBeNull();
  });

  it("groups by client, then agent, and gives a platform problem no client's name", async () => {
    const other = incident({ ...MISTAKE, id: "x2", agent_id: "a2", agent_name: "Ravi" });
    const groups = groupByClient([MISTAKE, incident({}), other, WAITING]);
    expect(groups.map((g) => [g.client?.name ?? null, g.agents.map((a) => [a.name, a.items.length])])).toEqual([
      ["Sri Clinic", [["Anjali", 2], ["Ravi", 1]]],
      [null, [[null, 1]]],
    ]);
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    expect(screen.getAllByText("Every client").length).toBeGreaterThan(0);
  });

  it("sends each kind of button where it says", () => {
    const at = (kind: NonNullable<HealerIncident["action"]>["kind"], target: string | null = null) =>
      actionHref({ kind, label: "x", target }, MISTAKE);
    expect(at("open_mistakes", "said_again")?.href).toBe("/admin/ops/call-mistakes#said_again");
    expect(at("open_mistakes")?.href).toBe("/admin/ops/call-mistakes");
    expect(at("open_jobs")?.href).toBe("/admin/ops#stuck");
    expect(at("open_engine")?.href).toBe("/admin/ops/engine");
    expect(at("open_voices")?.href).toBe("/admin/ops/voices");
    expect(at("open_credential")?.href).toBe("/admin/ops/config?section=credentials");
    expect(at("open_setting", "healer_enabled")?.href).toBe(
      "/admin/ops/config?section=healer&setting=healer_enabled",
    );
    expect(at("close")).toBeNull();
    expect(decodeURIComponent(at("open_agent")!.href)).toContain(`/agents/${AGENT}`);
    expect(decodeURIComponent(at("open_client_ai")!.href)).toContain("/ai-assist");
    expect(at("open_agent")!.view).toBe(true);
    const line = { ...MISTAKE, place: { ...MISTAKE.place!, kind: "inbound_line" as const } };
    const open = { kind: "open_script" as const, label: "x", target: null };
    expect(decodeURIComponent(actionHref(open, line)!.href)).toContain(`/inbound/${CAMPAIGN}`);
    // Nothing to open: no client, agent or place is known.
    expect(actionHref(open, {})).toBeNull();
    expect(actionHref({ ...open, kind: "open_agent" }, { client: CLIENT })).toBeNull();
    expect(actionHref({ ...open, kind: "open_client_ai" }, {})).toBeNull();
  });

  it("says when there are more open problems than it shows", async () => {
    const problems = Array.from({ length: HEALER_LIST_LIMIT + 1 }, (_, n) =>
      incident({ id: `019f1000-0000-7000-8000-${String(n).padStart(12, "0")}`, ref: `r${n}` }),
    );
    await renderAdminRoute(
      <OpsHealerPage />,
      routes({ "/v1/ops/healer/incidents?open_only=true&limit=51": { items: problems } }),
    );
    await settle();
    expect(screen.getByText(/most recent open problems; there are more/)).toBeTruthy();
  });

  it("keeps the meaning, the code and every step behind Why?, read only when asked", async () => {
    const { calls } = await renderAdminRoute(
      <OpsHealerPage />,
      routes({ [`/v1/ops/healer/actions?limit=51&incident_id=${MONEY}`]: { items: ACTIONS } }),
    );
    await settle();
    const money = row("The voice platform wallet is low");
    const why = within(money).getByText("Why?").closest("details")!;
    expect(why.open).toBe(false);
    expect(why.textContent).toContain("bolna_wallet_low");
    expect(why.textContent).toContain("Top up the Bolna wallet.");
    expect(calls.some((c) => c.path.includes("/actions"))).toBe(false);
    fireEvent.click(within(money).getByRole("button", { name: "Show every step" }));
    expect(await within(money).findByText(/Handed it to you/)).toBeTruthy();
  });

  it("asks before marking handled and sends the step-up words", async () => {
    const { calls } = await renderAdminRoute(
      <OpsHealerPage />,
      routes({
        [`POST /v1/ops/healer/incidents/${MONEY}/resolve`]: { ...INCIDENTS[0], state: "resolved" },
      }),
    );
    await settle();
    const money = row("The voice platform wallet is low");
    fireEvent.click(within(money).getByRole("button", { name: "Mark as handled" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Any line it is holding is given back");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Mark as handled" }));
    await settle();
    const post = calls.find((c) => c.method === "POST" && c.path.endsWith("/resolve"));
    expect(post?.headers["X-Confirm-Action"]).toBe(`resolve_heal_incident:${MONEY}`);
  });

  it("keeps the other actions in the row's menu, a re-check only where the healer acts", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    const own = await menu("The voice platform wallet is low");
    expect(within(own).queryByRole("menuitem", { name: "Check again now" })).toBeNull();
    // Its main button already is "Mark as handled".
    expect(within(own).queryByRole("menuitem", { name: "Mark as handled" })).toBeNull();
    fireEvent.keyDown(own, { key: "Escape" });
    const mistake = await menu("Said the same line again");
    expect(within(mistake).getByRole("menuitem", { name: "Check again now" })).toBeTruthy();
    expect(within(mistake).getByRole("menuitem", { name: "Mark as handled" })).toBeTruthy();
  });

  it("holds every other re-check, with its reason, while one is out", async () => {
    const { calls } = await renderAdminRoute(
      <OpsHealerPage />,
      routes({ [`POST /v1/ops/healer/incidents/${MISTAKE.id}/retry`]: stillLoading() }),
    );
    await settle();
    await choose("Said the same line again", "Check again now");
    await settle();
    const item = within(await menu("Said the same line again")).getByRole("menuitem", { name: "Check again now" });
    expect(item.getAttribute("aria-disabled")).toBe("true");
    expect(item.textContent).toContain("One at a time");
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });

  it("hands Pip a problem by its ref, prefilled and not sent", async () => {
    const asked: AssistantRequest[] = [];
    function Listener() {
      useAssistantRequests((request) => asked.push(request));
      return null;
    }
    render(<Listener />);
    const { calls } = await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    await choose("Said the same line again", "Ask Pip to fix this");
    expect(asked).toHaveLength(1);
    expect(asked[0]?.prompt).toContain("(ref 000000k1)");
    expect(asked[0]?.prompt).toContain("Said the same line again");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows Pip's finding on an open problem", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    const money = row("The voice platform wallet is low");
    expect(money.textContent).toContain("Pip found:");
    expect(money.textContent).toContain("charges imply ₹2.75/min");
  });
});

describe("what came of the healer's work", () => {
  it("lists what changed and for whom, and the draft summary", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    expect(
      screen.getByText(/1 repaired, 0 undone, 0 came back, 1 closed without a repair/, { selector: "p.sm\\:block" }),
    ).toBeTruthy();
    const repaired = row("Background jobs failed after every retry");
    expect(repaired.textContent).toContain("Repaired");
    expect(repaired.textContent).toContain("Ran the failed jobs again.");
    expect(within(repaired).getByText("What happened")).toBeTruthy();
    const closed = row("Said too much in one turn");
    expect(closed.textContent).toContain("Closed");
    expect(closed.textContent).toContain("handled by the speech rules");
    expect(closed.textContent).toContain("Sri Clinic, Anjali, campaign “Diabetes camp”.");
  });

  it("shows six results first and the rest when asked", async () => {
    const many = Array.from({ length: 8 }, (_, n) => ({ ...RESULTS.items[1]!, id: `r${n}`, problem: `Problem ${n}` }));
    await renderAdminRoute(
      <OpsHealerPage />,
      routes({ "/v1/ops/healer/results?limit=50": { ...RESULTS, items: many } }),
    );
    await settle();
    expect(screen.queryByText("Problem 6")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show all 8" }));
    expect(screen.getByText("Problem 7")).toBeTruthy();
  });

  it("says each scheduled check in one line, a failed one with why and the button", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    expect(row("Agent settings check").textContent).toContain("336 runs, nothing to fix. Last 19 Dec");
    const failed = row("Phone number check");
    expect(failed.textContent).toContain("Last run failed");
    expect(failed.textContent).toContain("Missing the Plivo account id and the Plivo token.");
    expect(within(failed).getByRole("link", { name: "Open Credentials and keys" })).toBeTruthy();
  });

  it("says so once when the results cannot be read", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes({ "/v1/ops/healer/results?limit=50": problem(500) }));
    await settle();
    expect(screen.queryByText("Scheduled checks")).toBeNull();
    expect(screen.getByText(/problems need/)).toBeTruthy();
  });
});

describe("the healer's set-up", () => {
  it("says when a held line is passed on by the agent itself, and only then", async () => {
    await renderAdminRoute(
      <OpsHealerPage />,
      routes({ "/v1/ops/healer": { ...OVERVIEW, line_forwarding: "best_effort" } }),
    );
    await settle();
    expect(screen.getByText("A held line is passed on by the agent itself")).toBeTruthy();
  });

  it("keeps the playbooks folded, with how many are switched off", async () => {
    await renderAdminRoute(<OpsHealerPage />, routes());
    await settle();
    expect(screen.queryByText("A held line is passed on by the agent itself")).toBeNull();
    expect(
      screen.getByRole("button", { name: "What Pip can fix on its own" }).getAttribute("aria-expanded"),
    ).toBe("false");
    expect(screen.getByText("1 switched off")).toBeTruthy();
  });

  it("the API contract carries the board on every incident", () => {
    const schemas = (openapi as { components: { schemas: Record<string, { required?: string[] }> } })
      .components.schemas;
    for (const field of ["ref", "kind", "bucket", "problem", "why", "client", "place", "calls", "action"]) {
      expect(schemas.IncidentOut?.required).toContain(field);
    }
  });
});

/**
 * Journey audit E5-03: `PUT /v1/ops/healer/incidents/{id}/status` and its hook existed, but no
 * control called it, so an open problem's public notice (the outage playbook's automatic
 * one, or one posted by hand) could not be corrected or taken down until the problem closed.
 */
describe("an open problem's status page notice", () => {
  const OUTAGE = "019f1000-0000-7000-8000-0000000000p1";
  const outage = incident({
    id: OUTAGE,
    ref: "000000p1",
    finding: null,
    playbook: "engine_outage",
    trigger_code: "engine_platform_outage",
    state: "mitigated",
    component: "calls",
    public: true,
    public_title: "Calls are not connecting for some customers",
    kind: {
      code: "engine_platform_outage",
      title: "Calls are failing for many clients",
      meaning: "The voice platform is failing.",
      next_step: "Confirm with the platform's status page.",
    },
    group: "Voice platform outage",
    automatic: true,
    problem: "Calls are failing for many clients",
    action: { kind: "open_engine", label: "Open the voice engine", target: null },
  });
  const withOutage = (extra: Record<string, unknown> = {}) =>
    routes({
      "/v1/ops/healer/incidents?open_only=true&limit=51": { items: [outage, ...INCIDENTS] },
      ...extra,
    });

  it("shows what the public reads and takes it off with the step-up words", async () => {
    const { calls } = await renderAdminRoute(
      <OpsHealerPage />,
      withOutage({
        [`PUT /v1/ops/healer/incidents/${OUTAGE}/status`]: { ...outage, public: false, public_title: null },
      }),
    );
    await settle();
    const live = row("Calls are failing for many clients");
    expect(live.textContent).toContain("Calls are not connecting for some customers");
    await choose("Calls are failing for many clients", "Take it off the status page");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Take it off" }));
    await settle();
    const put = calls.find((c) => c.method === "PUT" && c.path.endsWith(`/${OUTAGE}/status`));
    expect(put?.headers["X-Confirm-Action"]).toBe(`post_status:${OUTAGE}`);
    expect(JSON.parse(put?.body ?? "{}")).toEqual({ title: null, component: "calls" });
  });

  it("changes the words the public reads", async () => {
    const { calls } = await renderAdminRoute(
      <OpsHealerPage />,
      withOutage({ [`PUT /v1/ops/healer/incidents/${OUTAGE}/status`]: outage }),
    );
    await settle();
    await choose("Calls are failing for many clients", "Change what the public reads");
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("What the public reads"), {
      target: { value: "Calls in one region are not connecting" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Change it" }));
    await settle();
    const put = calls.find((c) => c.method === "PUT");
    expect(JSON.parse(put?.body ?? "{}")).toEqual({
      title: "Calls in one region are not connecting",
      component: "calls",
    });
  });

  it("offers an open problem that is not public a way onto the page", async () => {
    await renderAdminRoute(<OpsHealerPage />, withOutage());
    await settle();
    await choose("The voice platform wallet is low", "Show on the status page");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Post it" })).toBeTruthy();
  });
});
