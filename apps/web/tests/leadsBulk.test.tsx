import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import LeadsPage from "@/app/c/[slug]/leads/page";
import type { Agent } from "@/lib/api/agents";
import type { Me } from "@/lib/api/client";
import type { Lead, Member } from "@/lib/api/leads";

import { problem, renderClientPage, type ApiCall } from "./harness";
import { PLAN_ID, planFixture } from "./planFixture";
import { LEAD_FIELDS_CORE_ONLY } from "./fixtures/sharedReads";

/**
 * Bulk actions and inline edit — slice AE, the half of the leads floor slice Z deferred.
 *
 * The property under test is not "a checkbox toggles". It is the four things a bulk
 * action gets wrong, every one of which looks fine on a screen showing a tick:
 *
 * 1. **The screen does not say which set it acted on.** "Select all" meaning the visible
 *    PAGE and "select all" meaning the whole filtered QUERY are different actions over
 *    sets that differ by orders of magnitude once facets are in play, and the person
 *    cannot see the difference. Every assertion about copy below is about that sentence.
 * 2. **A partial failure renders as a success.** A batch where two of three rows could
 *    not move must NAME them; a tick over `changed: 1` is the defect.
 * 3. **Already-there reads as failure.** D-65: it is a success bucket of its own, and
 *    wording it as a fault teaches a client to report correct behaviour as a bug.
 * 4. **A failed inline edit reverts silently.** The select snaps back to the stored value
 *    and, without a sentence in the row, the only evidence is a value that did not stick.
 *
 * The refusal path (§52) is here too: a bulk request that 403s or 409s must show the
 * server's refusal, never a summary of a batch that did not run.
 */

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: [
    "leads:read",
    "leads:write",
    "leads:dispatch",
    "calls:read_raw",
  ],
  impersonating: false,
  withheld_acts: [],
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

const AGENT: Agent = {
  id: "agent-1",
  name: "Reception",
  published: true,
  status: "live",
  direction: "inbound",
  // Hard rule 5: an agent ALWAYS carries a non-null disclosure line. These fixtures had
  // none — `as unknown as Agent` is why nobody noticed.
  language_primary: "te-IN",
  reply_languages: ["te-IN"],
  disclosure_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic.",
  // D-163 split the bundled line into two notices with two switches. The fixture keeps
  // both ON, which is what a new agent is born with, and carries the server-composed
  // `opening_line` rather than joining the two sentences here — the screens read that
  // field, so a fixture that computed it would be testing its own arithmetic.
  ai_disclosure_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic.",
  ai_disclosure_enabled: true,
  recording_notice_line: "This call is being recorded.",
  caller_memory_notice_line: "I keep a short note of what you ask about.",
  caller_memory_enabled: false,
  caller_memory_available: true,
  caller_memory_paused: false,
  caller_has_screen: false,
  purpose: "sales",
  recording_notice_enabled: true,
  opening_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic. This call is being recorded.",
  script_opening_line: "",
  first_words: "Namaskaram, this is an AI assistant calling for Sri Clinic. This call is being recorded.",
  truthful_answer_rule:
    "Whatever these settings say, the agent always answers honestly when a caller asks.",
  engine: "bolna",
  // D-440 widened `AgentOut`: an agent knows when it was retired (NULL until it is) and
  // how many lines it answers in parallel, which is the one honest per-agent deployment
  // fact the API carries. Both are REQUIRED on the wire, so a fixture without them is not
  // an agent this server can send.
  archived_at: null,
  inbound_number_count: 1,
  extraction_fields: [],
  // D-454: the model this agent runs on. `null` + source "platform" is an agent
  // inheriting all the way up, which is what every pre-D-454 fixture described
  // implicitly by having no opinion at all.
  llm_tier: null,
  llm_tier_effective: "standard",
  llm_tier_label: "Standard",
  llm_tier_source: "platform",
  llm_surcharged: false,
};

const MEMBERS: Member[] = [{ id: "u1", name: "Priya Nair", role: "owner" }];

const COLUMNS = [
  { key: "name", label: "Name", kind: "fixed", type: "text" },
  { key: "phone", label: "Phone", kind: "fixed", type: "text" },
  { key: "status", label: "Stage", kind: "fixed", type: "enum" },
];

function lead(
  id: string,
  name: string,
  over: Record<string, unknown> = {},
): Lead {
  return {
    id,
    name,
    phone_e164: `+91987654${id.slice(-4).padStart(4, "0")}`,
    status: "new",
    status_set_by: "system",
    source: "inbound_call",
    data: {},
    schema_version: 1,
    call_count: 1,
    is_repeat_caller: false,
    last_call_id: null,
    created_at: "2026-08-10T06:00:00Z",
    updated_at: "2026-08-13T04:30:00Z",
    assigned_to: null,
    assigned_to_name: null,
    ...over,
  };
}

const LEAD_A = lead("lead-1001", "Ramesh Kumar");
const LEAD_B = lead("lead-1002", "Sita Devi");

function leadList(items: Lead[], total: number) {
  return {
    items,
    columns: COLUMNS,
    available_columns: COLUMNS,
    dropped_column_keys: [],
    total,
    limit: 100,
    offset: 0,
    status_counts_matching_search: {
      new: total,
      contacted: 0,
      interested: 0,
      hot: 0,
      won: 0,
      lost: 0,
    },
  };
}

const FACETS = { facets: [], omitted_field_count: 0 };

function routes(over: Record<string, unknown> = {}) {
  return {
    "/v1/me": ME,
    "/v1/agents": [AGENT],
    "/v1/members": MEMBERS,
    "POST /v1/leads/search": leadList([LEAD_A, LEAD_B], 2),
    "/v1/leads/facets": FACETS,
    "/v1/leads/views": { items: [] },
    "/v1/campaigns": [],
    "/v1/follow-ups": { items: [] },
    "/v1/lead-fields": LEAD_FIELDS_CORE_ONLY,
    ...over,
  };
}

async function lastCallTo(
  calls: ApiCall[],
  prefix: string,
  method = "GET",
): Promise<ApiCall> {
  return vi.waitFor(() => {
    const found = [...calls]
      .reverse()
      .find((c) => c.path.startsWith(prefix) && c.method === method);
    if (!found) throw new Error(`nothing was ${method}ed to ${prefix}`);
    return found;
  });
}

/** The batch's summary: one of several status lines on the screen, told apart by its words. */
async function bulkSummary(): Promise<HTMLElement> {
  return vi.waitFor(() => {
    const found = screen.getAllByRole("status").find((el) => / · of /.test(el.textContent ?? ""));
    if (!found) throw new Error("no batch summary yet");
    return found;
  });
}

/** Tick a row by the lead's own name — the label the screen actually gives the box. */
async function tick(name: string) {
  fireEvent.click(await screen.findByLabelText(`Select ${name}`));
}

/** Walk the bar's two-step control: review, then apply. */
async function review() {
  fireEvent.click(
    await screen.findByRole("button", { name: /^Review$/ }),
  );
}

describe("selection scope is never ambiguous", () => {
  it("says the ticked rows are ON THIS PAGE, with the count", async () => {
    await renderClientPage(<LeadsPage />, routes());
    await tick("Ramesh Kumar");
    expect(
      await screen.findByText(/1 person on this page selected/),
    ).toBeTruthy();
  });

  it("offers the whole filtered query only when rows are off-screen, and names both counts", async () => {
    // 2 rows on the page, 140 matching the filters — the Gmail escape hatch's premise.
    const { container } = await renderClientPage(
      <LeadsPage />,
      routes({ "POST /v1/leads/search": leadList([LEAD_A, LEAD_B], 140) }),
    );
    fireEvent.click(
      await screen.findByLabelText("Select all people on this page"),
    );

    expect(
      await screen.findByText(/All 2 on this page selected/),
    ).toBeTruthy();
    const extend = screen.getByRole("button", {
      name: /Select all 140 matching/,
    });

    fireEvent.click(extend);
    // The scope sentence CHANGES, and it names the rows the person cannot see. That gap
    // is the whole risk of this control and it is stated rather than implied.
    expect(
      await screen.findByText(
        /All 140 matching people selected/,
      ),
    ).toBeTruthy();
    expect(container.textContent).toContain("138 on other pages");
  });

  it("does not offer the whole query when the page already holds every matching lead", async () => {
    await renderClientPage(<LeadsPage />, routes());
    fireEvent.click(
      await screen.findByLabelText("Select all people on this page"),
    );
    // The bar still names the scope and the count; what is absent is the escape hatch,
    // because there is nothing off-screen for it to reach.
    await screen.findByText(/2 people on this page selected/);
    expect(
      screen.queryByRole("button", { name: /matching these filters/ }),
    ).toBeNull();
  });

  it("sends scope 'ids' with exactly the ticked ids", async () => {
    const { calls } = await renderClientPage(<LeadsPage />, {
      ...routes(),
      "POST /v1/leads/bulk": {
        action: "status",
        scope: "ids",
        requested: 1,
        changed: 1,
        unchanged: 0,
        failures: [],
      },
    });

    await tick("Ramesh Kumar");
    await review();
    fireEvent.click(await screen.findByRole("button", { name: /Apply to 1/ }));

    const posted = await lastCallTo(calls, "/v1/leads/bulk", "POST");
    expect(JSON.parse(posted.body ?? "{}")).toEqual({
      scope: "ids",
      ids: ["lead-1001"],
      action: "status",
      status: "contacted",
    });
  });

  it("sends scope 'filter' with the lens and the count the person confirmed", async () => {
    const { calls } = await renderClientPage(<LeadsPage />, {
      ...routes({
        "POST /v1/leads/search": leadList([LEAD_A, LEAD_B], 140),
        "/v1/leads/facets?status=hot": FACETS,
      }),
      "POST /v1/leads/bulk": {
        action: "status",
        scope: "filter",
        requested: 140,
        changed: 140,
        unchanged: 0,
        failures: [],
      },
    });

    fireEvent.click(await screen.findByRole("radio", { name: /^Goal reached/ }));
    fireEvent.click(
      await screen.findByLabelText("Select all people on this page"),
    );
    fireEvent.click(
      await screen.findByRole("button", {
        name: /Select all 140 matching/,
      }),
    );
    await review();

    // Above the threshold the confirmation is TYPED, and what must be typed is the COUNT
    // — a fixed word proves the button was meant, and the risk here is the number.
    const apply = screen.getByRole("button", {
      name: /Apply to 140/,
    }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type 140 to confirm"), {
      target: { value: "140" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Apply to 140/ }));

    const posted = await lastCallTo(calls, "/v1/leads/bulk", "POST");
    // THE LENS TRAVELS IN THE BODY as `lens`, the same `lensBody` the table sends, nested
    // so the filter's `status` ("hot") cannot collide with the action's ("contacted").
    expect(posted.path).toBe("/v1/leads/bulk");
    expect(JSON.parse(posted.body ?? "{}")).toEqual({
      scope: "filter",
      action: "status",
      status: "contacted",
      expected_count: 140,
      lens: { status: "hot" },
    });
  });

  it("shows the plan card when a large filter runs as a plan", async () => {
    await renderClientPage(<LeadsPage />, {
      ...routes({
        "POST /v1/leads/search": leadList([LEAD_A, LEAD_B], 140),
        "/v1/leads/facets?status=hot": FACETS,
      }),
      "POST /v1/leads/bulk": {
        action: "status",
        scope: "filter",
        requested: 140,
        changed: 0,
        unchanged: 0,
        failures: [],
        plan_id: PLAN_ID,
      },
      [`/v1/copilot/plans/${PLAN_ID}`]: planFixture({
        origin: "console",
        status: "running",
        approved_at: "2026-10-27T10:00:00Z",
        started_at: "2026-10-27T10:00:01Z",
        done_count: 40,
        pending_count: 100,
        can_approve: false,
      }),
    });

    fireEvent.click(await screen.findByRole("radio", { name: /^Goal reached/ }));
    fireEvent.click(await screen.findByLabelText("Select all people on this page"));
    fireEvent.click(
      await screen.findByRole("button", { name: /Select all 140 matching/ }),
    );
    await review();
    fireEvent.change(screen.getByLabelText("Type 140 to confirm"), { target: { value: "140" } });
    fireEvent.click(screen.getByRole("button", { name: /Apply to 140/ }));

    // Not "140 could not be changed": the counts are the plan's, read from the plan.
    expect(await screen.findByText("Set 140 leads to contacted")).toBeTruthy();
    expect(screen.queryByText(/\d+ failed/)).toBeNull();
  });

  it("clears the selection when the filter moves", async () => {
    // The screen's half of a contract whose other half is on the server: an id-scoped
    // action is NOT re-intersected with the filter, so a selection must not outlive the
    // filter it was made under.
    await renderClientPage(
      <LeadsPage />,
      routes({
        "POST /v1/leads/search": leadList([LEAD_A], 1),
        "/v1/leads/facets?status=won": FACETS,
      }),
    );
    await tick("Ramesh Kumar");
    await screen.findByText(/1 person on this page selected/);

    fireEvent.click(screen.getByRole("radio", { name: /^Won/ }));
    expect(
      await vi.waitFor(() => screen.queryByText(/ selected$/)),
    ).toBeNull();
  });

  it("offers the selection to a view-as operator, because `leads:write` is writable now", async () => {
    /**
     * IT USED TO ASSERT THE ABSENCE — "offers no selection at all to a read-only
     * impersonating operator" — because D-22 refused every mutating permission to a
     * view-as session, so a tick box could only ever lead to a 403. D-587 reversed it:
     * `leads:write` is `None` in `rbac.VIEW_AS_MUTATIONS` and no named act covers a bulk
     * stage change, so the server accepts the write and records it against the operator.
     * A lead stuck in the wrong state is one of the four support jobs the reversal names.
     *
     * (The act that IS withheld on this screen is `leads.saved_view` — a saved view
     * belongs to a `users.id` a view-as session does not have — and it gates the Save
     * control, not the ticking. `LeadsScreen` asks `useActAccess` for that one.)
     */
    await renderClientPage(
      <LeadsPage />,
      routes({
        "/v1/me": { ...ME, impersonating: true, withheld_acts: ["leads.saved_view"] },
      }),
    );
    await screen.findByText("Ramesh Kumar");
    expect(
      await screen.findByLabelText("Select all people on this page"),
    ).toBeTruthy();
    expect(screen.getByLabelText("Select Ramesh Kumar")).toBeTruthy();
  });
});

describe("the confirmation states the consequences before the click", () => {
  it("names the action, the count and the scope above the button", async () => {
    await renderClientPage(<LeadsPage />, routes());
    await tick("Ramesh Kumar");
    await review();

    const alert = await screen.findByRole("dialog", { name: /Set the stage to/ });
    expect(alert.textContent).toContain("1 lead");
    expect(alert.textContent).toContain("The people you ticked.");
    // The `unchanged` bucket is promised BEFORE the run, so "3 were already there" in the
    // result is not a surprise the client reads as a fault.
    expect(
      (await screen.findByText(/already at that stage/)).textContent,
    ).toContain("skipped");
  });

  it("takes no typed confirmation for a handful of rows", async () => {
    await renderClientPage(<LeadsPage />, routes());
    await tick("Ramesh Kumar");
    await review();
    expect(screen.queryByLabelText(/Type .* to confirm/)).toBeNull();
    expect(
      (screen.getByRole("button", { name: /Apply to 1/ }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
  });

  it("refuses to arm on a typed count that is not the real one", async () => {
    await renderClientPage(
      <LeadsPage />,
      routes({ "POST /v1/leads/search": leadList([LEAD_A, LEAD_B], 140) }),
    );
    fireEvent.click(
      await screen.findByLabelText("Select all people on this page"),
    );
    fireEvent.click(
      await screen.findByRole("button", {
        name: /Select all 140 matching/,
      }),
    );
    await review();
    fireEvent.change(screen.getByLabelText("Type 140 to confirm"), {
      target: { value: "14" },
    });
    expect(
      (
        screen.getByRole("button", {
          name: /Apply to 140/,
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
});

describe("the result is the server's answer, and a partial failure reads as one", () => {
  it("names every lead it could not move, and does not tick over them", async () => {
    const { container } = await renderClientPage(<LeadsPage />, {
      ...routes(),
      "POST /v1/leads/bulk": {
        action: "status",
        scope: "ids",
        requested: 3,
        changed: 1,
        unchanged: 0,
        failures: [
          {
            lead_id: "lead-1002",
            rule: "not_found",
            reason:
              "This lead is no longer on this account, so it was left alone.",
          },
          {
            lead_id: "lead-9999",
            rule: "not_found",
            reason:
              "This lead is no longer on this account, so it was left alone.",
          },
        ],
      },
    });

    await tick("Ramesh Kumar");
    await review();
    fireEvent.click(await screen.findByRole("button", { name: /Apply to 1/ }));

    const summary = await bulkSummary();
    // Every number is the SERVER's, including the ones the screen never asked for.
    expect(summary.textContent).toContain("1 lead changed");
    expect(summary.textContent).toContain("2 failed");
    expect(summary.textContent).toContain("of 3");
    // THE ROWS, BY NAME where we hold one — a filter-scoped batch can fail on a lead that
    // is not on this page, which is said in those words rather than by its id.
    const named = within(summary);
    expect(named.getByText("Sita Devi")).toBeTruthy();
    expect(named.getByText("A lead not on this page")).toBeTruthy();
    expect(summary.textContent).not.toContain("lead-999");
    expect(summary.textContent).toContain("no longer on this account");
    // The one thing this must never be: a success.
    expect(container.textContent).not.toContain("All 3 leads changed");
  });

  it("reports leads that were already there as a success, not a failure", async () => {
    await renderClientPage(<LeadsPage />, {
      ...routes(),
      "POST /v1/leads/bulk": {
        action: "status",
        scope: "ids",
        requested: 10,
        changed: 7,
        unchanged: 3,
        failures: [],
      },
    });

    await tick("Ramesh Kumar");
    await review();
    fireEvent.click(await screen.findByRole("button", { name: /Apply to 1/ }));

    const summary = await bulkSummary();
    expect(summary.textContent).toContain("7 leads changed");
    expect(summary.textContent).toContain("3 already there");
    expect(summary.textContent).not.toContain("failed");
  });

  it("says which SCOPE the server ran over, not which one we asked for", async () => {
    await renderClientPage(<LeadsPage />, {
      ...routes(),
      "POST /v1/leads/bulk": {
        action: "status",
        scope: "filter",
        requested: 140,
        changed: 140,
        unchanged: 0,
        failures: [],
      },
    });

    await tick("Ramesh Kumar");
    await review();
    fireEvent.click(await screen.findByRole("button", { name: /Apply to 1/ }));

    expect((await bulkSummary()).textContent).toContain(
      "of 140 matching",
    );
  });

  it("REFUSES rather than summarising a batch that never ran", async () => {
    // §52 at its sharpest: the screen must not describe an outcome it did not receive.
    await renderClientPage(<LeadsPage />, {
      ...routes(),
      "POST /v1/leads/bulk": problem(409, {
        type: "https://calevate.tech/problems/lead_bulk_set_moved",
        title: "Conflicting request",
        detail:
          "This now matches 141 leads rather than the 140 you confirmed, so nothing was changed.",
        kind: "conflict",
        remediation: "Check the table and run the action again.",
      }),
    });

    await tick("Ramesh Kumar");
    await review();
    fireEvent.click(await screen.findByRole("button", { name: /Apply to 1/ }));

    const alerts = await screen.findAllByRole("alert");
    expect(
      alerts.some((a) => a.textContent?.includes("nothing was changed")),
    ).toBe(true);
    expect(screen.queryByText(/ out of /)).toBeNull();
  });

  it("counts again after a moved set, so the next try can go through", async () => {
    let total = 140;
    const { calls } = await renderClientPage(<LeadsPage />, {
      ...routes({ "POST /v1/leads/search": () => leadList([LEAD_A, LEAD_B], total) }),
      "POST /v1/leads/bulk": problem(409, {
        type: "https://calevate.tech/problems/lead_bulk_set_moved",
        title: "Conflicting request",
        detail: "This now matches 141 leads rather than the 140 you confirmed, so nothing was changed.",
        kind: "conflict",
      }),
    });
    fireEvent.click(await screen.findByLabelText("Select all people on this page"));
    fireEvent.click(await screen.findByRole("button", { name: /Select all 140 matching/ }));
    await review();
    fireEvent.change(screen.getByLabelText("Type 140 to confirm"), { target: { value: "140" } });
    total = 141;
    fireEvent.click(await screen.findByRole("button", { name: /Apply to 140/ }));
    expect(await screen.findByLabelText("Type 141 to confirm")).toBeTruthy();
    expect(calls.filter((c) => c.path.startsWith("/v1/leads/facets")).length).toBeGreaterThan(1);
  });

  it("offers no owner change while the team list is missing, since only 'no owner' is left to pick", async () => {
    await renderClientPage(<LeadsPage />, routes({ "/v1/members": problem(503, { title: "Unavailable", detail: "Try later." }) }));
    await tick("Ramesh Kumar");
    const go = () => screen.getByRole("button", { name: /^Review$/ }) as HTMLButtonElement;
    expect(go().disabled).toBe(false);
    fireEvent.change(screen.getByLabelText("Bulk action"), { target: { value: "assign" } });
    expect(go().disabled).toBe(true);
  });
});

describe("inline edit says so on the row when it fails", () => {
  it("puts the server's sentence in the row rather than reverting in silence", async () => {
    await renderClientPage(<LeadsPage />, {
      ...routes(),
      "PATCH /v1/leads/lead-1001": problem(422, {
        type: "https://calevate.tech/problems/lead_assignee_not_a_member",
        title: "Request rejected by a business rule",
        detail:
          "That person is not on this account's team, so this lead cannot be assigned to them.",
        kind: "business_rule",
      }),
    });

    fireEvent.change(await screen.findByLabelText("Status for Ramesh Kumar"), {
      target: { value: "hot" },
    });

    const alerts = await screen.findAllByRole("alert");
    const inRow = alerts.find((a) => a.textContent?.startsWith("Not saved"));
    expect(inRow, "the failed edit did not say so anywhere").toBeTruthy();
    expect(inRow?.textContent).toContain("not on this account's team");
    // The OTHER row is untouched: a failure that painted the whole table would be the
    // page-level notice this replaces.
    expect(
      alerts.filter((a) => a.textContent?.startsWith("Not saved")),
    ).toHaveLength(1);
  });

  it("clears the row's failure once that row saves", async () => {
    let fail = true;
    const { calls } = await renderClientPage(<LeadsPage />, {
      ...routes(),
      // The harness matches one answer per route, so the retry is exercised by flipping
      // this flag through a getter the stub reads on each call.
      get "PATCH /v1/leads/lead-1001"() {
        if (fail)
          return problem(503, {
            title: "Service unavailable",
            detail: "Try again.",
          });
        return LEAD_A;
      },
    });

    fireEvent.change(await screen.findByLabelText("Status for Ramesh Kumar"), {
      target: { value: "hot" },
    });
    await vi.waitFor(() => {
      expect(
        screen
          .getAllByRole("alert")
          .some((a) => a.textContent?.startsWith("Not saved")),
      ).toBe(true);
    });

    fail = false;
    fireEvent.change(screen.getByLabelText("Status for Ramesh Kumar"), {
      target: { value: "won" },
    });
    await vi.waitFor(() => {
      expect(
        screen
          .queryAllByRole("alert")
          .some((a) => a.textContent?.startsWith("Not saved")),
      ).toBe(false);
    });
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(2);
  });

  it("edits the NAME inline, committing on Enter and cancelling on Escape", async () => {
    const { calls } = await renderClientPage(<LeadsPage />, {
      ...routes(),
      "PATCH /v1/leads/lead-1001": { ...LEAD_A, name: "Ramesh K" },
    });

    fireEvent.click(
      await screen.findByLabelText(
        "Edit the name for the lead on +919876541001",
      ),
    );
    const input = screen.getByLabelText("Name for the lead on +919876541001");

    // Escape restores the stored value and sends nothing.
    fireEvent.change(input, { target: { value: "Nonsense" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(0);

    fireEvent.click(
      screen.getByLabelText("Edit the name for the lead on +919876541001"),
    );
    const again = screen.getByLabelText("Name for the lead on +919876541001");
    fireEvent.change(again, { target: { value: "Ramesh K" } });
    fireEvent.keyDown(again, { key: "Enter" });

    const posted = await lastCallTo(calls, "/v1/leads/lead-1001", "PATCH");
    expect(JSON.parse(posted.body ?? "{}")).toEqual({ name: "Ramesh K" });
  });

  it("commits on click-out and sends nothing when the name did not change", async () => {
    const { calls } = await renderClientPage(<LeadsPage />, {
      ...routes(),
      "PATCH /v1/leads/lead-1001": { ...LEAD_A, name: "Ramesh Gupta" },
    });

    fireEvent.click(
      await screen.findByLabelText(
        "Edit the name for the lead on +919876541001",
      ),
    );
    fireEvent.blur(screen.getByLabelText("Name for the lead on +919876541001"));
    // A cell clicked into and out of must not PATCH: the write bumps `updated_at`, which
    // is this table's sort key, so a no-op edit would re-order the client's screen.
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(0);

    fireEvent.click(
      screen.getByLabelText("Edit the name for the lead on +919876541001"),
    );
    const input = screen.getByLabelText("Name for the lead on +919876541001");
    fireEvent.change(input, { target: { value: "Ramesh Gupta" } });
    fireEvent.blur(input);
    const posted = await lastCallTo(calls, "/v1/leads/lead-1001", "PATCH");
    expect(JSON.parse(posted.body ?? "{}")).toEqual({ name: "Ramesh Gupta" });
  });

  it("offers no name edit to a session that may not write", async () => {
    await renderClientPage(
      <LeadsPage />,
      routes({ "/v1/me": { ...ME, permissions: ["leads:read"] } }),
    );
    await screen.findByText("Ramesh Kumar");
    expect(screen.queryByLabelText(/^Edit the name/)).toBeNull();
  });
});
