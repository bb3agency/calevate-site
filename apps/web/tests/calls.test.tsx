import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { cloneElement } from "react";
import { describe, expect, it, vi } from "vitest";

import CallsPage from "@/app/c/[slug]/calls/page";
import type { CallSummary, Me } from "@/lib/api/client";
import { ClientRealmProvider } from "@/lib/api/session";
import { useCopilotSurfaceHolder, type SurfaceHolder } from "@/lib/copilot/registry";

import { dltRegistrationRoute } from "./campaignFixtures";
import { agentRow } from "./fixtures/sharedReads";
import { browserOffline, csv, problem, renderClientPage, stubDownloads } from "./harness";
import { PLAN_ID, planFixture } from "./planFixture";

/**
 * The call log — the screen a client opens when they want to know what actually
 * happened, and the one that holds the most personal data per pixel.
 *
 * Ranked by what a wrong render costs:
 *
 * 1. A caller's number in a LINK TARGET. Since D-436 the number is printed in full —
 *    ringing back is the only action this screen leads to — but every row carries one,
 *    so an `href` that picked it up would be a hundred log entries at once. URLs reach
 *    access logs, referrers and browser history; that half of hard rule 6 is unmoved.
 * 2. An empty list that is actually a failed request. "No calls" and "we could not
 *    read your calls" are opposite facts — the first sends an owner to check their
 *    phone line, the second to check with us.
 * 3. A filter that cannot express what the system records. `calls.status` holds eight
 *    values; the chips used to offer four, so a client asking "which went to
 *    voicemail" had no way to ask.
 * 4. A status this build has never heard of rendering as a blank row. It fails VISIBLE
 *    — neutral medallion, and the status still printed, because an unknown status is
 *    exactly the one worth reading.
 */

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["calls:read"],
  impersonating: false,
  withheld_acts: [],
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

function call(over: Partial<CallSummary> = {}): CallSummary {
  return {
    id: "c1",
    agent_id: "a1",
    campaign: null,
    inbound_line: null,
    agent_name: "Reception",
    direction: "inbound",
    status: "completed",
    caller_e164: "+919876543210",
    started_at: "2026-08-13T04:30:00Z",
    duration_s: 92,
    outcome_tag: "call_back_booked",
    summary_state: "ready",
    test_call: false,
    sentiment: "positive",
    summary: "Caller asked for a Tuesday slot.",
    lead_id: null,
    ...over,
  };
}

const page = <CallsPage params={Promise.resolve({ slug: "acme" })} />;

function routes(calls: unknown, over: Record<string, unknown> = {}) {
  return { "/v1/me": ME, "/v1/agents": [], "/v1/calls/views": { items: [] }, "/v1/campaigns": [], "/v1/inbound-lines": { lines: [] }, "/v1/calls?limit=100": calls, ...over };
}

describe("the call log", () => {
  it("renders the caller's number and keeps it out of every link target", async () => {
    const { container } = await renderClientPage(page, routes([call()]));

    // WAS `not.toContain("9876543210")`. D-436 reversed it: a call log nobody can ring
    // back from is a list of things that already happened and cannot be acted on.
    // Printed grouped for reading (`formatPhone`); the E.164 form stays the value.
    expect(await screen.findByText("+91 98765 43210")).toBeTruthy();
    // The half that did NOT change: an id is fine in a URL, a phone number is not,
    // because URLs reach logs, referrers and the browser's history.
    for (const link of Array.from(container.querySelectorAll("a"))) {
      expect(link.getAttribute("href") ?? "").not.toMatch(/\d{10}/);
    }
  });

  it("tells a failed request apart from an empty one", async () => {
    const { container } = await renderClientPage(
      page,
      routes(problem(503, { title: "Service unavailable" })),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    // The empty state must NOT also render: "no calls yet" under an error is the
    // sentence that sends a client to check their phone line instead of ringing us.
    expect(container.textContent).not.toContain("No calls yet");
    expect(container.textContent).not.toContain("No calls match this filter");
  });

  it("says how many rows the filter matched, and only once it knows", async () => {
    const { container } = await renderClientPage(
      page,
      routes([call(), call({ id: "c2" })]),
    );
    // The instruction line that used to head the log ("Open a call to see …") is gone:
    // the rows are links and say so themselves. Wait on a row instead.
    await screen.findAllByText("+91 98765 43210");
    expect(container.textContent).toContain("2");
    expect(container.textContent).toContain("calls");
  });

  it("stops claiming a total once the page is full — 100 rows is our query, not their business", async () => {
    // A full page means the account may have any number of calls past it; "100 calls"
    // read forever on a busy account is the statement-about-our-query defect the leads
    // screen's docstring names (ux-audit CL1).
    const fullPage = Array.from({ length: 100 }, (_, i) =>
      call({ id: `c-${i}` }),
    );
    const { container } = await renderClientPage(page, routes(fullPage));
    await screen.findByText(/Showing the/);
    expect(container.textContent).toContain("Showing the");
    expect(container.textContent).toContain("most recent");
    expect(container.textContent).not.toContain("100 calls");
  });

  it("reaches yesterday — Show older calls appends the next offset page (CL2)", async () => {
    const fullPage = Array.from({ length: 100 }, (_, i) =>
      call({ id: `c-${i}` }),
    );
    const { container } = await renderClientPage(
      page,
      routes(fullPage, {
        "/v1/calls?limit=100&offset=100": [
          call({ id: "c-oldest", summary: "The oldest call in the log" }),
        ],
      }),
    );
    await screen.findByText(/Showing the/);
    fireEvent.click(screen.getByRole("button", { name: "Show older calls" }));
    await screen.findByText("The oldest call in the log");
    // Appended, and the short second page ends the log: the count is now the total.
    expect(container.textContent).toContain("101");
    expect(
      screen.queryByRole("button", { name: "Show older calls" }),
    ).toBeNull();
  });

  it("filters on one row: outcome chips with Needs you first, the days, which way and the test-call switch", async () => {
    await renderClientPage(page, routes([call()]));
    await screen.findByText("+91 98765 43210");

    // The founder's outcome vocabulary (first-call review, decision 6), in the order an
    // owner works them. "Resolved" is gone.
    const chips = Array.from(
      screen.getByRole("group", { name: "Show calls by how they ended" }).querySelectorAll("button"),
    ).map((b) => b.textContent);
    expect(chips).toEqual(["Needs you", "Call-back booked", "Answered", "Transferred", "Hung up early", "Missed"]);
    // When is a span of India-time days (the kit date-range picker), not a dropdown.
    expect(screen.getByRole("button", { name: "Dates" })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Which way" })).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Include test calls" }) as HTMLInputElement).checked).toBe(true);
  });

  it("asks the server for the outcome the chip names", async () => {
    const { calls } = await renderClientPage(
      page,
      routes([call()], { "/v1/calls?outcome=missed&limit=100": [] }),
    );

    fireEvent.click(await screen.findByRole("button", { name: "Missed" }));
    await screen.findByText("No calls match this filter");

    // Server-side, not a client-side slice of a capped list — the difference decides
    // whether row 101 is findable at all.
    expect(calls.some((c) => c.path === "/v1/calls?outcome=missed&limit=100")).toBe(true);
  });

  it("leaves test calls out on the server when the switch is turned off", async () => {
    const { calls } = await renderClientPage(
      page,
      routes([call({ test_call: true })], { "/v1/calls?test_calls=false&limit=100": [] }),
    );
    expect(await screen.findByText("Test call")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Include test calls" }));
    await screen.findByText("No calls match this filter");
    expect(calls.some((c) => c.path === "/v1/calls?test_calls=false&limit=100")).toBe(true);
  });

  it("asks the server for calls not yet handled and with no call-back waiting (D-893)", async () => {
    const { calls } = await renderClientPage(
      page,
      routes([call()], {
        "/v1/calls?follow_up=not_done&limit=100": [call()],
        "/v1/calls?follow_up=not_done&callback_open=false&limit=100": [],
      }),
    );
    fireEvent.change(await screen.findByRole("combobox", { name: "Handled" }), {
      target: { value: "not_done" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "Call-back" }), {
      target: { value: "false" },
    });
    await screen.findByText("No calls match this filter");
    expect(
      calls.some((c) => c.path === "/v1/calls?follow_up=not_done&callback_open=false&limit=100"),
    ).toBe(true);
    // Each is a removable chip, in words.
    expect(screen.getByRole("button", { name: "Remove the filter: Not handled yet" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Remove the filter: No call-back waiting" })).toBeTruthy();
  });

  it("renders a status it has never seen rather than dropping the row", async () => {
    const { container } = await renderClientPage(
      page,
      // No assertion: `CallSummaryOut.status` is an open `string` on the wire, so
      // `as CallSummary["status"]` asserted `string` to `string` and bought nothing but a
      // place for the compiler to stop looking.
      routes([call({ status: "abandoned" })]),
    );

    await screen.findByText("+91 98765 43210");
    // Fails visible: the row is there and the unfamiliar word is printed, because a
    // status this build does not know is the one a reader most needs to see.
    // Sentence case since REDESIGN-2, like the outcome tag beside it.
    expect(container.textContent).toContain("Abandoned");
  });

  /**
   * THE PAUSED QUERY — the state that is neither loading nor failed.
   *
   * TanStack does not start a fetch it believes cannot succeed: with the default
   * `networkMode: "online"` it parks the query (`fetchStatus: "paused"`), so
   * `isLoading` — which is `isPending && isFetching` — is FALSE, `error` is null and
   * `data` is undefined. A two-armed ladder therefore walks past both arms into its data
   * branch with nothing in it. `browserOffline()` flips the library's own switch rather
   * than mocking anything, so this is the branch a dropped connection actually produces.
   */
  it("does not report an empty call log over a read the browser never made", async () => {
    browserOffline();
    const { container } = await renderClientPage(page, routes([call()]));

    expect(container.textContent).not.toContain("No calls yet");
    expect(container.textContent).toContain("If it keeps happening, contact us.");
  });
});

describe("exporting the call log (REDESIGN-2)", () => {
  it("downloads the same filtered log, for an owner who may read raw calls", async () => {
    stubDownloads();
    const owner: Me = { ...ME, permissions: ["calls:read", "calls:read_raw"] };
    const { calls } = await renderClientPage(page, {
      "/v1/me": owner,
      "/v1/agents": [],
      "/v1/calls/views": { items: [] }, "/v1/campaigns": [], "/v1/inbound-lines": { lines: [] },
      "/v1/calls?limit=100": [call()],
      "/v1/calls?direction=inbound&limit=100": [call()],
      "/v1/calls/export.csv?direction=inbound": csv("Started (India time),Direction\n"),
    });

    fireEvent.change(await screen.findByRole("combobox", { name: "Which way" }), {
      target: { value: "inbound" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Export CSV" }));
    await waitFor(() =>
      expect(calls.some((c) => c.path === "/v1/calls/export.csv?direction=inbound")).toBe(true),
    );
  });

  it("offers no export to someone the server would refuse", async () => {
    await renderClientPage(page, routes([call()]));
    await screen.findByText("+91 98765 43210");
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
  });
});

/**
 * WHAT ONE ROW SAYS (first-call review F-6): who (the lead's name, or the number), the
 * one-line headline written after the call and never the last thing said, how it ended
 * in words, how long and when. The warning tone is kept for the two things that ask the
 * owner to act: "Needs you" and a call back that is late.
 */
describe("a call row", () => {
  it("leads with the lead's name and the headline, never the last utterance", async () => {
    await renderClientPage(
      page,
      routes([
        call({
          lead_name: "Lakshmi",
          headline: "Asked for green chilli; wants a call back today",
          summary: "agent: ధన్యవాదాలు అండి, మళ్ళీ మాట్లాడతాము.",
        }),
      ]),
    );
    expect(await screen.findByRole("link", { name: "Lakshmi" })).toBeTruthy();
    expect(screen.getByText("Asked for green chilli; wants a call back today")).toBeTruthy();
    expect(document.body.textContent).not.toContain("agent: ధన్యవాదాలు");
  });

  it("says the summary is on its way for a fresh call rather than printing nothing", async () => {
    await renderClientPage(
      page,
      routes([call({ summary: null, headline: null, summary_state: "pending", outcome_tag: null })]),
    );
    expect(await screen.findByText("Summary on its way")).toBeTruthy();
  });

  it("uses the warning tone only for Needs you and an overdue call back", async () => {
    await renderClientPage(
      page,
      routes([
        call({ id: "c1", outcome_tag: "needs_you" }),
        call({ id: "c2", outcome_tag: "answered" }),
        call({
          id: "c3",
          outcome_tag: "call_back_booked",
          callback: { id: "cb", due_at: "2020-01-01T00:00:00Z", status: "scheduled", booked_by: "in_call", time_from: null, next_try_at: "2020-01-01T00:00:00Z" },
        }),
      ]),
    );
    await screen.findAllByText("+91 98765 43210");
    const needs = screen.getAllByText("Needs you").find((el) => el.tagName === "SPAN")!;
    expect(needs.className).toContain("text-warn");
    const answered = screen.getAllByText("Answered").find((el) => el.tagName === "SPAN")!;
    expect(answered.closest(".text-warn")).toBeNull();
    const late = screen.getAllByText("Call back overdue")[0];
    expect(late.className).toContain("text-warn");
    // The late call back is said beside its outcome, not instead of it.
    expect(screen.getAllByText("Call-back booked").some((el) => el.tagName === "SPAN")).toBe(true);
  });

  it("shows the outcome AND Needs you on one row, with the outcome's colour", async () => {
    const { container } = await renderClientPage(
      page,
      routes([
        call({
          id: "c1",
          outcome_tag: "needs_you",
          business_outcome: "site_visit",
          business_outcome_label: "Site visit agreed",
          business_outcome_lead_status: "interested",
        }),
      ]),
    );
    const outcome = (await screen.findAllByText("Site visit agreed"))[0];
    const row = outcome.closest("tr, li")!;
    expect(row.textContent).toContain("Needs you");
    expect(outcome.getAttribute("data-result")).toBe("interested");
    expect(container.querySelector('[data-result="other"]')).toBeNull();
  });

  it("does not repeat Needs you once a person has marked the call", async () => {
    await renderClientPage(
      page,
      routes([call({ id: "c1", outcome_tag: "needs_you", follow_up_state: "resolved" })]),
    );
    await screen.findAllByText("Marked done");
    expect(screen.queryAllByText("Needs you").filter((el) => el.tagName === "SPAN")).toHaveLength(0);
  });
});

/**
 * ONE AGENT'S CALLS, BY LINK. The agent page links its Calls entry to
 * `/c/{slug}/calls?agent_id=<id>`; the log asks the server for that agent only and says so
 * with a chip that clears it.
 */
describe("the agent filter from a link", () => {
  it("asks the server for that agent's calls and names the agent in a removable chip", async () => {
    window.history.replaceState(null, "", "/c/acme/calls?agent_id=a1");
    try {
      const { calls } = await renderClientPage(
        page,
        routes([call()], { "/v1/calls?agent_id=a1&limit=100": [call()] }),
      );
      const chip = await screen.findByRole("button", { name: "Remove the filter: Agent: Reception" });
      expect(calls.some((c) => c.path === "/v1/calls?agent_id=a1&limit=100")).toBe(true);
      fireEvent.click(chip);
      await waitFor(() => expect(screen.queryByRole("button", { name: /Agent:/ })).toBeNull());
      expect(calls.some((c) => c.path === "/v1/calls?limit=100")).toBe(true);
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});

describe("a filter link followed while the log is already open", () => {
  it("applies the new query rather than keeping the filters it opened with", async () => {
    // The header's live-calls link opens `?status=in_progress` from any page, this one too.
    window.history.replaceState(null, "", "/c/acme/calls");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    try {
      const { calls, rerender } = await renderClientPage(
        page,
        routes([call()], { "/v1/calls?agent_id=a1&limit=100": [call()] }),
        "acme",
        client,
      );
      await waitFor(() => expect(calls.some((c) => c.path === "/v1/calls?limit=100")).toBe(true));
      expect(screen.queryByRole("button", { name: /Remove the filter: Agent/ })).toBeNull();
      await act(async () => {
        window.history.replaceState(null, "", "/c/acme/calls?agent_id=a1");
        rerender(
          <QueryClientProvider client={client}>
            {/* A new element, so React renders the route again rather than reusing the old tree. */}
            <ClientRealmProvider slug="acme">{cloneElement(page)}</ClientRealmProvider>
          </QueryClientProvider>,
        );
      });
      expect(await screen.findByRole("button", { name: "Remove the filter: Agent: Reception" })).toBeTruthy();
      expect(calls.some((c) => c.path === "/v1/calls?agent_id=a1&limit=100")).toBe(true);
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});

describe("saved views of the call log (D-893)", () => {
  const writer: Me = { ...ME, permissions: ["calls:read", "leads:write"] };
  const VIEW = {
    id: "cv1",
    name: "Incoming, not handled",
    filters: {
      status: null,
      agent_id: null,
      campaign_id: null,
      outcome: "needs_you",
      direction: "inbound",
      when: null,
      test_calls: false,
      follow_up: "not_done",
      callback_open: null,
    },
    created_at: "2026-10-27T00:00:00Z",
    updated_at: "2026-10-27T00:00:00Z",
  };

  it("puts back every filter a view holds and says what it shows", async () => {
    const { calls } = await renderClientPage(
      page,
      routes([call()], {
        "/v1/calls/views": { items: [VIEW] }, "/v1/campaigns": [], "/v1/inbound-lines": { lines: [] },
        "/v1/calls?outcome=needs_you&direction=inbound&test_calls=false&follow_up=not_done&limit=100": [
          call(),
        ],
      }),
    );
    fireEvent.change(await screen.findByLabelText("Saved view"), { target: { value: "cv1" } });

    expect(await screen.findByText(/Shows needs you, incoming, not handled yet, no test calls\./)).toBeTruthy();
    await waitFor(() =>
      expect(calls.some((c) => c.path.startsWith("/v1/calls?") && c.path.includes("follow_up=not_done"))).toBe(
        true,
      ),
    );
  });

  it("saves the log's filters under a name", async () => {
    const { calls } = await renderClientPage(page, {
      ...routes([call()], { "/v1/me": writer }),
      "/v1/calls?direction=inbound&limit=100": [call()],
      // The saved view becomes the chosen one, so its own filters are read next.
      "/v1/calls?outcome=needs_you&direction=inbound&test_calls=false&follow_up=not_done&limit=100": [call()],
      "POST /v1/calls/views": VIEW,
    });
    fireEvent.change(await screen.findByRole("combobox", { name: "Which way" }), {
      target: { value: "inbound" },
    });
    fireEvent.click(await screen.findByRole("button", { name: /Save this view/ }));
    fireEvent.change(await screen.findByLabelText("Name this view"), { target: { value: "Incoming" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    const posted = await vi.waitFor(() => {
      const found = calls.find((c) => c.method === "POST" && c.path === "/v1/calls/views");
      if (!found) throw new Error("the view was never saved");
      return found;
    });
    expect(JSON.parse(posted.body ?? "{}")).toMatchObject({
      name: "Incoming",
      filters: { direction: "inbound", test_calls: true, when: null },
    });
  });
});

describe("a poll that fails after the log has arrived", () => {
  it("keeps the calls on screen under the notice rather than blanking the log", async () => {
    const table: Record<string, unknown> = routes([call()]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    await renderClientPage(page, table, "acme", client);
    expect(await screen.findByText("Caller asked for a Tuesday slot.")).toBeTruthy();

    table["/v1/calls?limit=100"] = problem(503, { title: "Service unavailable" });
    await act(async () => {
      await client.refetchQueries();
    });

    expect(await screen.findByRole("alert")).toBeTruthy();
    // The rows were true when read; a failed re-read says so above them, it does not hide them.
    expect(screen.getByText("Caller asked for a Tuesday slot.")).toBeTruthy();
  });
});

describe("where each call came from (D-1006)", () => {
  const CAMPAIGN = { id: "cmp-1", name: "Diwali offer" };
  const LINE = { id: "line-1", name: "Front desk" };

  it("names each call's campaign or Inbound line and links to its page", async () => {
    await renderClientPage(
      page,
      routes([call({ campaign: CAMPAIGN }), call({ id: "c2", inbound_line: LINE }), call({ id: "c3" })]),
    );
    await screen.findAllByText("+91 98765 43210");
    // Twice in the document, once on the screen: in a column of its own, and under the caller
    // where there is no room for one.
    const [campaign] = screen.getAllByRole("link", { name: "Campaign: Diwali offer" });
    expect(campaign.getAttribute("href")).toBe("/c/acme/campaigns/cmp-1");
    const [line] = screen.getAllByRole("link", { name: "Inbound line: Front desk" });
    expect(line.getAttribute("href")).toBe("/c/acme/inbound/line-1");
    // A call on neither carries no label.
    expect(screen.getAllByRole("link", { name: /^(Campaign|Inbound line):/ })).toHaveLength(4);
  });

  it("opens on one line's calls from its page and names the line in a removable chip", async () => {
    window.history.replaceState(null, "", "/c/acme/calls?inbound_line_id=line-1");
    try {
      const { calls } = await renderClientPage(
        page,
        routes([call()], {
          "/v1/inbound-lines": { lines: [LINE] },
          "/v1/calls?inbound_line_id=line-1&limit=100": [call({ inbound_line: LINE })],
        }),
      );
      const chip = await screen.findByRole("button", { name: "Remove the filter: Inbound line: Front desk" });
      expect(calls.some((c) => c.path === "/v1/calls?inbound_line_id=line-1&limit=100")).toBe(true);
      fireEvent.click(chip);
      await waitFor(() => expect(calls.some((c) => c.path === "/v1/calls?limit=100")).toBe(true));
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("filters by a campaign or a line from the From control", async () => {
    const { calls } = await renderClientPage(
      page,
      routes([call()], {
        "/v1/campaigns": [{ ...CAMPAIGN, archived_at: null }],
        "/v1/inbound-lines": { lines: [LINE] },
        "/v1/calls?campaign_id=cmp-1&limit=100": [call({ campaign: CAMPAIGN })],
        "/v1/calls?inbound_line_id=line-1&limit=100": [call({ inbound_line: LINE })],
      }),
    );
    const from = (await screen.findByLabelText("From a campaign or an Inbound line")) as HTMLSelectElement;
    await waitFor(() => expect(within(from).getByRole("option", { name: "Diwali offer" })).toBeTruthy());
    fireEvent.change(from, { target: { value: "campaign:cmp-1" } });
    await waitFor(() => expect(calls.some((c) => c.path === "/v1/calls?campaign_id=cmp-1&limit=100")).toBe(true));
    fireEvent.change(from, { target: { value: "line:line-1" } });
    await waitFor(() => expect(calls.some((c) => c.path === "/v1/calls?inbound_line_id=line-1&limit=100")).toBe(true));
    expect(screen.getByRole("button", { name: "Remove the filter: Inbound line: Front desk" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Remove the filter: Campaign/ })).toBeNull();
  });
});

describe("Pip filling the call log's filters", () => {
  const seen: { holder: SurfaceHolder | null } = { holder: null };
  function SurfaceProbe() {
    seen.holder = useCopilotSurfaceHolder();
    return null;
  }

  it("keeps the date and the From control apart, so each reaches its own filter", async () => {
    const LINE = { id: "line-1", name: "Front desk" };
    const { calls } = await renderClientPage(
      <>
        {page}
        <SurfaceProbe />
      </>,
      routes([call()], {
        "/v1/inbound-lines": { lines: [LINE] },
        "/v1/calls?inbound_line_id=line-1&since=2026-11-01T00%3A00%3A00%2B05%3A30&until=2026-11-02T00%3A00%3A00%2B05%3A30&limit=100":
          [call({ inbound_line: LINE })],
      }),
    );
    await screen.findAllByText("+91 98765 43210");
    await waitFor(() => expect(seen.holder?.read().fields.some((f) => f.label.startsWith("From (campaign"))).toBe(true));
    const ids = seen.holder!.read().fields.map((field) => field.id);
    expect(new Set(ids).size).toBe(ids.length);
    const source = seen.holder!.read().fields.find((f) => f.label.startsWith("From (campaign"))!;
    await act(async () => {
      seen.holder?.read().apply([
        { field_id: "calls-from", value: "2026-11-01" },
        { field_id: source.id, value: "line:line-1" },
      ]);
    });
    await waitFor(() =>
      expect(calls.some((c) => c.path.includes("inbound_line_id=line-1") && c.path.includes("since="))).toBe(true),
    );
  });
});

describe("calling the unanswered again from one campaign's calls", () => {
  it("plans over that campaign's people, not every unanswered person on the account", async () => {
    window.history.replaceState(null, "", "/?campaign_id=cmp-1");
    const { calls } = await renderClientPage(page, {
      "/v1/me": { ...ME, permissions: ["calls:read", "leads:read", "leads:dispatch"] },
      "/v1/agents": [agentRow({ id: "agent-out", direction: "outbound" })],
      "/v1/calls/views": { items: [] }, "/v1/campaigns": [], "/v1/inbound-lines": { lines: [] },
      "/v1/calls?campaign_id=cmp-1&limit=100": [call()],
      "/v1/calls?campaign_id=cmp-1&outcome=missed&limit=100": [call({ outcome_tag: "missed" })],
      ...dltRegistrationRoute(),
      "POST /v1/copilot/plans": planFixture({ tool: "calls_place_bulk" }),
      [`/v1/copilot/plans/${PLAN_ID}`]: planFixture({ tool: "calls_place_bulk" }),
    });

    fireEvent.click(await screen.findByRole("button", { name: "Missed" }));
    fireEvent.click(await screen.findByRole("button", { name: "Call them again" }));
    const dialog = await screen.findByRole("dialog", { name: "Call them again" });
    fireEvent.change(within(dialog).getByLabelText(/How did these people agree/), {
      target: { value: "inbound_enquiry" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Show me the plan" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/v1/copilot/plans")).toBe(true));
    const posted = calls.find((c) => c.method === "POST" && c.path === "/v1/copilot/plans");
    const body = JSON.parse(posted?.body ?? "{}") as { args: { lens: Record<string, unknown> } };
    expect(body.args.lens).toMatchObject({ last_outcome: "missed", campaign_id: "cmp-1" });
  });
});
