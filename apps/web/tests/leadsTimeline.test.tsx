import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import LeadDetailPage from "@/app/c/[slug]/leads/[leadId]/page";
import type { Me } from "@/lib/api/client";
import type {
  Lead,
  LeadTimeline,
  LeadTimelineEvent,
  Member,
} from "@/lib/api/leads";

import { problem, renderClientPage } from "./harness";

/**
 * The lead's own screen, and the history nobody could read until M3.
 *
 * `lead_events` has been written since M1 by six producers across three deployables and
 * had exactly one reader: the aggregate behind the needs-attention badge. What this file
 * pins is the pair of distinctions the wave in BUILD-LOG §52 removed from nine screens
 * and that a NEW screen is the easiest place to reintroduce:
 *
 * - **An empty history and a failed one look different.** `?? []` on the timeline fetch
 *   would draw "Nothing has happened yet" over a 503, which tells an owner their AI
 *   never rang anybody. Both cases are tested, and the empty one asserts the failure
 *   copy is absent as well as the other way round.
 * - **The two requests do not answer for each other.** The lead and its timeline are
 *   separate reads and either can fail alone: a dead timeline must not blank the header,
 *   and a dead header must not imply the history is gone.
 *
 * The TIMELINE has its own case, and it is not a masking rule: the API projects each
 * event into prose server-side rather than serializing `lead_events.payload`, so the
 * lead's number is in the header payload and in no timeline payload at all. The header
 * prints it in full (D-436); a number appearing in a timeline ROW would mean the API
 * started serializing stored payloads.
 */

const PHONE = "+919876543210";

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["leads:read", "leads:write", "calls:read"],
  impersonating: false,
  withheld_acts: [],
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

const MEMBERS: Member[] = [
  { id: "u1", name: "Priya Nair", role: "owner" },
  { id: "u2", name: "Kiran Babu", role: "staff" },
];

const LEAD: Lead = {
  id: "lead-a",
  name: "Ramesh Kumar",
  phone_e164: PHONE,
  status: "hot",
  status_set_by: "system",
  source: "inbound_call",
  data: {},
  schema_version: 1,
  call_count: 2,
  is_repeat_caller: true,
  last_call_id: "call-1",
  created_at: "2026-08-10T06:00:00Z",
  updated_at: "2026-08-13T04:30:00Z",
  assigned_to: "u2",
  assigned_to_name: "Kiran Babu",
};

function event(over: Partial<LeadTimelineEvent> = {}): LeadTimelineEvent {
  return {
    id: "ev-1",
    type: "status_change",
    occurred_at: "2026-08-13T04:30:00Z",
    actor_kind: "member",
    actor_name: "Priya Nair",
    title: "Moved to hot",
    detail: null,
    call_id: null,
    moments: [],
    ...over,
  };
}

function timeline(
  items: LeadTimelineEvent[],
  over: Partial<LeadTimeline> = {},
): LeadTimeline {
  return { items, total: items.length, limit: 50, offset: 0, ...over };
}

function routes(over: Record<string, unknown> = {}) {
  return {
    "/v1/me": ME,
    "/v1/agents": [],
    "/v1/members": MEMBERS,
    "/v1/leads/lead-a": LEAD,
    "/v1/leads/lead-a/timeline?limit=50": timeline([event()]),
    "/v1/leads/lead-a/captured": { fields: [] },
    "/v1/compliance/call-consent/leads/lead-a": { status: "none", captured_at: null, expires_at: null, do_not_call: false, permission_needed: false },
    ...over,
  };
}

/** The route page reads `params` with React 19's `use()`, so it gets a promise. */
function page() {
  return (
    <LeadDetailPage
      params={Promise.resolve({ slug: "acme", leadId: "lead-a" })}
    />
  );
}

describe("the history a client can finally read", () => {
  it("renders each event as the server's own prose, newest first", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": timeline([
          event({ id: "ev-1", title: "Moved to hot" }),
          event({
            id: "ev-2",
            type: "notification",
            actor_kind: "system",
            actor_name: null,
            title: "Hot-lead alert not sent by WhatsApp",
            detail:
              "We could not deliver it after 3 attempt(s). (recipient_not_opted_in)",
          }),
          event({
            id: "ev-3",
            type: "note",
            actor_kind: "system",
            actor_name: null,
            title: "Call blocked",
            detail: "This person asked not to be called.",
          }),
        ]),
      }),
    );

    await screen.findByText("Moved to hot");
    expect(container.textContent).toContain(
      "Hot-lead alert not sent by WhatsApp",
    );
    expect(container.textContent).toContain("recipient_not_opted_in");
    expect(container.textContent).toContain("Call blocked");
    // A person's edit is attributed to them; the platform's is attributed to us. A
    // colleague's name on something nobody did is the failure this keeps out.
    expect(container.textContent).toContain("Priya Nair");
    expect(container.textContent).toContain("WHYB Voice");
  });

  it("says how many entries there are and whether it is showing all of them", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": timeline([event()], {
          total: 64,
        }),
      }),
    );
    await screen.findByText("Moved to hot");
    // `total` is the SET, `items` is the PAGE — the distinction §52 records four defects
    // for. A screen that printed `items.length` here would say "1 entry" of 64.
    expect(container.textContent).toContain("The 1 most recent of 64");
  });

  it("reaches past the first page — Show earlier history appends the next offset (LD4)", async () => {
    const firstPage = Array.from({ length: 50 }, (_, i) =>
      event({ id: `ev-${i}`, title: `Recent event ${i}` }),
    );
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": timeline(firstPage, {
          total: 51,
        }),
        "/v1/leads/lead-a/timeline?limit=50&offset=50": timeline(
          [event({ id: "ev-oldest", title: "The very first call" })],
          { total: 51, offset: 50 },
        ),
      }),
    );
    await screen.findByText("Recent event 0");
    // The remainder used to be an honest sentence about an unreachable 92% of the
    // record; now the sentence has a control under it.
    expect(container.textContent).toContain("The 50 most recent of 51");
    fireEvent.click(
      screen.getByRole("button", { name: "Show earlier history" }),
    );
    await screen.findByText("The very first call");
    // Appended, not replaced.
    expect(container.textContent).toContain("Recent event 0");
    expect(container.textContent).toContain("51 entries");
  });

  it("changes the stage from the lead's own page with the shared control (LD1)", async () => {
    const { calls } = await renderClientPage(
      page(),
      routes({ "PATCH /v1/leads/lead-a": LEAD }),
    );
    const select = await screen.findByLabelText("Stage for Ramesh Kumar");
    fireEvent.change(select, { target: { value: "won" } });
    await vi.waitFor(() =>
      expect(
        calls.some(
          (c) => c.method === "PATCH" && c.path === "/v1/leads/lead-a",
        ),
      ).toBe(true),
    );
    const patch = calls.find(
      (c) => c.method === "PATCH" && c.path === "/v1/leads/lead-a",
    );
    expect(JSON.parse(patch?.body ?? "{}")).toEqual({ status: "won" });
  });

  it("links an event that names a call, and never puts a number in the href", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": timeline([
          event({ type: "call", title: "Call completed", call_id: "call-9" }),
        ]),
      }),
    );

    const link = (await screen.findByRole("link", {
      name: "Open the call",
    })) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/c/acme/calls/call-9");
    for (const anchor of Array.from(container.querySelectorAll("a"))) {
      expect(anchor.getAttribute("href") ?? "").not.toContain("9876543210");
    }
  });

  it("lists a call's key moments, each opening the call at that time", async () => {
    await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": timeline([
          event({
            type: "call",
            title: "Call completed",
            call_id: "call-9",
            moments: [
              {
                at_ms: 21_400,
                turn_idx: 3,
                kind: "booking_agreed",
                category: "details",
                label: "Site visit booked",
                source: "model",
                precision: "approximate",
                importance: 3,
              },
              {
                at_ms: 64_000,
                turn_idx: 9,
                kind: "opt_out",
                category: "attention",
                label: "Asked not to be called again",
                source: "derived",
                precision: "exact",
                importance: 3,
              },
            ],
          }),
        ]),
      }),
    );

    const list = await screen.findByRole("list", { name: "Key moments in this call" });
    const links = Array.from(list.querySelectorAll("a"));
    // An approximate moment opens a couple of seconds early so it is not missed.
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "/c/acme/calls/call-9?t=19",
      "/c/acme/calls/call-9?t=64",
    ]);
    expect(links[0].textContent).toContain("~0:21");
    expect(links.some((a) => /suggested/i.test(a.textContent ?? ""))).toBe(false);
  });

  it("keeps an event whose type this build does not recognise", async () => {
    // A deploy sitting behind its own migration must not delete a client's history. The
    // style table is read through `lookup` with a visible fallback, exactly as the call
    // detail reads `speaker`.
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": timeline([
          event({
            type: "merge",
            title: "Activity",
            actor_kind: "system",
            actor_name: null,
          }),
        ]),
      }),
    );
    await screen.findByText("Activity");
    expect(container.textContent).toContain("Activity");
  });
});

describe("an empty history and a failed one are different sentences", () => {
  it("says nothing has happened only when the SERVER said so", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({ "/v1/leads/lead-a/timeline?limit=50": timeline([]) }),
    );

    await screen.findByText("Nothing has happened yet");
    expect(container.textContent).toContain("0 entries");
    // The other half of the pair: the empty state must not carry the failure's words.
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("refuses rather than drawing an empty history over a 503", async () => {
    /**
     * `?? []` here is the exact two characters §52 removed from nine screens. It would
     * tell an owner whose alerts have stopped that nothing ever happened to this lead.
     */
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": problem(503, {
          title: "Service unavailable",
          detail: "We could not read this lead's history.",
        }),
      }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(container.textContent).toContain(
      "We could not read this lead's history.",
    );
    expect(container.textContent).not.toContain("Nothing has happened yet");
    // And no count either: "0 entries" from a request that never landed is the same lie
    // in a smaller font.
    expect(container.textContent).not.toContain("0 entries");
  });

  it("keeps the lead header when only the timeline failed", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/timeline?limit=50": problem(503, {
          title: "Service unavailable",
        }),
      }),
    );

    await screen.findByRole("alert");
    // The lead itself read fine, so the header is real data and stays.
    expect(container.textContent).toContain("Ramesh Kumar");
    // Printed grouped for reading (`formatPhone`).
    expect(container.textContent).toContain("+91 98765 43210");
  });

  it("keeps the history when only the lead failed", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a": problem(503, { title: "Service unavailable" }),
      }),
    );

    await screen.findByText("Moved to hot");
    // …and does not describe a lead it could not read.
    expect(container.textContent).not.toContain("Ramesh Kumar");
  });

  it("answers a lead that is not there with the server's refusal, not an empty page", async () => {
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a": problem(404, {
          title: "Lead not found",
          detail: "No lead matches this request.",
        }),
        "/v1/leads/lead-a/timeline?limit=50": problem(404, {
          title: "Lead not found",
          detail: "No lead matches this request.",
        }),
      }),
    );

    await screen.findAllByRole("alert");
    expect(container.textContent).toContain("No lead matches this request.");
    expect(container.textContent).not.toContain("Nothing has happened yet");
  });
});

describe("the owner control on the lead's own screen", () => {
  it("is the same control the table uses, with the team from /v1/members", async () => {
    await renderClientPage(page(), routes());
    const select = (await screen.findByLabelText(
      "Owner of Ramesh Kumar",
    )) as HTMLSelectElement;
    expect(select.value).toBe("u2");
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
      "Unassigned",
      "Priya Nair",
      "Kiran Babu",
    ]);
  });

  it("is disabled WITH the reason for a role that may not assign", async () => {
    const staff = { ...ME, role: "staff", permissions: ["leads:read"] };
    const { container } = await renderClientPage(
      page(),
      routes({ "/v1/me": staff }),
    );
    const select = (await screen.findByLabelText(
      "Owner of Ramesh Kumar",
    )) as HTMLSelectElement;
    expect(select.disabled).toBe(true);
    expect(container.textContent).toContain(
      "Only an account owner can change who owns a lead",
    );
  });
});

describe("what was captured about this person (L3-10, L3-11)", () => {
  it("lists only what was said, folds the rest into one line, and reads a choice key as words", async () => {
    const field = (key: string, label: string, value: unknown, over: Record<string, unknown> = {}) => ({
      key,
      label,
      type: "text",
      core: false,
      current: true,
      source: "call",
      value,
      ...over,
    });
    const { container } = await renderClientPage(
      page(),
      routes({
        "/v1/leads/lead-a/captured": {
          fields: [
            field("name", "Name", "Ramesh Kumar", { core: true, source: "lead" }),
            field("need", "What they want", null, { core: true }),
            field("visit", "Next step", "site_visit", { type: "enum" }),
            field("plot_size", "Plot size", null),
            field("budget", "Budget", null, { current: false }),
          ],
        },
      }),
    );
    await screen.findByText("Site visit");
    expect(container.textContent).not.toContain("Not said");
    expect(container.textContent).not.toContain("site_visit");
    const unsaid = screen.getByRole("list", { name: "Not mentioned" });
    expect(unsaid.textContent).toContain("Plot size");
    // A core detail is noted when the person says it; no script asks for it.
    expect(unsaid.textContent).not.toContain("What they want");
    // A detail no longer asked, with nothing said, is not listed at all.
    expect(container.textContent).not.toContain("Budget");
  });
});

describe("calling a lead when no agent makes calls", () => {
  it("says why Call is held and offers the way to set an agent up", async () => {
    await renderClientPage(
      page(),
      routes({ "/v1/me": { ...ME, permissions: [...ME.permissions, "leads:dispatch"] } }),
    );
    await screen.findByText("No agent makes calls yet. Set one up first.");
    const setUp = screen.getByRole("link", { name: "Set up an agent" });
    expect(setUp.getAttribute("href")).toContain("/c/acme/agents");
  });
});
