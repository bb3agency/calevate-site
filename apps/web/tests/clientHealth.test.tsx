import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import ClientHealthPage from "@/app/admin/health/page";
import { CLIENT_HEALTH_PATH, type ClientHealth } from "@/lib/api/clientHealth";

import { browserOffline, problem, renderAdminPage } from "./harness";

/**
 * The client health board — the screen that decides which client gets looked at.
 *
 * Its whole value is that an operator can trust it enough to stop opening N dashboards,
 * so the failures worth pinning are the ones that make it UNTRUSTWORTHY rather than
 * merely ugly. Four of them, and three are failures of the screen SAYING SOMETHING IT
 * CANNOT KNOW:
 *
 * 1. **A trend must never be rendered on a basis that did not earn it.** `too_new` and
 *    `no_baseline` are "we are not entitled to say", not "0% change". A console that
 *    rendered them like a measured comparison would send an operator to accuse a
 *    four-day-old account of churning — the exact lie `after_hours_basis` exists to
 *    prevent, applied here to an accusation rather than a tile.
 * 2. **A failed read must not read as a healthy estate.** "Every client looks healthy" is
 *    a claim about the world; an expired token is not evidence for it.
 * 3. **Empty is the GOOD state and must say so.** A board rendering "no data" at its own
 *    success reads as a broken load.
 * 4. **A signal this build cannot name must keep its account on the board.** The set grows
 *    server-side whenever a gate does, and a row silently dropped for an unfamiliar rule
 *    is an account nobody looks at — worst, again, for the client who never complains.
 *
 * Hard rule 6 is asserted too: the payload carries accounts and machine rule names, and
 * this screen must not fetch anything identifying back to fill the gaps.
 */

function signal(over: Partial<ClientHealth["signals"][number]> = {}) {
  return {
    rule: "deliveries_failing",
    severity: "stop" as const,
    causes: [],
    count: 3,
    waiting_on: "whyb" as const,
    ...over,
  };
}

function row(over: Partial<ClientHealth> = {}): ClientHealth {
  return {
    tenant_id: "0192f0aa-7777-7000-8000-000000000001",
    name: "Sri Traders",
    slug: "sri-traders",
    plan_tier: "managed",
    status: "active",
    severity: "stop",
    signals: [signal()],
    calls_7d: 2,
    calls_prev_7d: 40,
    calls_basis: "measured",
    last_call_at: "2026-08-10T06:30:00Z",
    spend_used_inr: "900.5000",
    spend_cap_inr: "1000.0000",
    on_trial: false,
    ...over,
  };
}

describe("the client health board", () => {
  it("refuses to render a trend for an account too new to have a previous week", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({ calls_basis: "too_new", calls_7d: 0, calls_prev_7d: 0 }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("Too new to compare: no previous week yet.");
    expect(container.textContent).not.toContain("—");
    // The three ways a guess could get onto the screen, each excluded by name.
    expect(container.textContent).not.toContain("down ");
    expect(container.textContent).not.toContain("up ");
    expect(container.textContent).not.toContain("0 vs 0");
  });

  it("tells a thin baseline apart from a new account, because the next step differs", async () => {
    // A client doing four calls a week HAS traded. Telling an operator to wait for
    // history that has already arrived is a different mistake from calling it a collapse,
    // and the copy has to distinguish them.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({ calls_basis: "no_baseline", calls_7d: 1, calls_prev_7d: 3 }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("Too few calls last week");
    expect(container.textContent).not.toContain("Too new to compare");
    expect(container.textContent).not.toContain("down ");
  });

  it("renders the measured drop when, and only when, the server says it is measured", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          calls_basis: "measured",
          calls_7d: 2,
          calls_prev_7d: 40,
          signals: [
            signal({
              rule: "calls_stopped",
              severity: "warn",
              count: 2,
              causes: [],
            }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("down 95%");
    expect(container.textContent).toContain("Calls stopped");
    expect(container.textContent).not.toContain("Too new to compare");
  });

  it("keeps an account flagged on a signal this build cannot name, and offers a real destination", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          signals: [
            signal({ rule: "a_signal_added_after_this_build", count: null }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("a_signal_added_after_this_build");
    expect(container.textContent).toContain(
      "Unknown check. Open the account.",
    );
    expect(
      screen.getByRole("link", { name: "Open the account" }),
    ).toBeDefined();
    expect(container.textContent).not.toContain("Every client looks healthy");
  });

  it("sends each cause of a blocked account to the desk that clears it", async () => {
    // The two R-11 gates are the hold queue's subject and `HOLD_RULES` owns both their
    // wording and their screens; the D-692 pledge is cleared on verification, the money on
    // the account. A board that sent every cause to one place would bury the work, and one
    // that re-worded the gates would be a second vocabulary for one refusal.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          signals: [
            signal({
              rule: "outbound_waiting_on_client",
              severity: "warn",
              count: null,
              causes: ["kyc_missing", "outbound_pledge_missing", "no_credits"],
              waiting_on: "client",
            }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("Identity not filed");
    expect(container.textContent).toContain("No-cold-calls pledge not accepted");
    expect(container.textContent).toContain("Prepaid wallet empty");
    // D-692 retired the DLT entity chain; the board must not ask for it.
    expect(container.textContent).not.toContain("DLT");
    expect(screen.getByRole("link", { name: "Identity (KYC)" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Open the account" })).toBeDefined();
  });

  it("names an account whose numbers we have not filed, as ours, with the filing screen", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          signals: [
            signal({ rule: "calling_numbers_unfiled", severity: "warn", count: 2, causes: [] }),
          ],
        }),
      ] },
    });
    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("Calling numbers not filed by us");
    expect(container.textContent).not.toContain("calling_numbers_unfiled");
  });

  it("names an account whose calling numbers are not confirmed, and why (D-941)", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          signals: [
            signal({
              rule: "calling_numbers_undeclared",
              severity: "warn",
              count: null,
              causes: ["a2p_declaration_missing"],
              waiting_on: "client",
            }),
          ],
        }),
      ] },
    });
    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("Calling numbers not confirmed");
    expect(container.textContent).not.toContain("calling_numbers_undeclared");
    expect(container.textContent).not.toContain("a2p_declaration_missing");
  });

  it("refuses to call a failed read a healthy estate", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      // A real refusal, the way the API issues one. A malformed 200 would exercise a
      // crash rather than the error branch.
      [CLIENT_HEALTH_PATH]: problem(401, {
        title: "Not authenticated",
        detail: "The admin token has expired.",
        status: 401,
      }),
    });

    await screen.findByText(/Health board did not load/);
    expect(container.textContent).toContain(
      "Client status is unknown until it loads",
    );
    // The one sentence that must never appear on a failed load.
    expect(container.textContent).not.toContain("Every client looks healthy");
    // Nor the empty state's reassurance, which is the same claim in gentler words.
    expect(container.textContent).not.toContain(
      "This list fills up on its own",
    );
  });

  it("prints no headline count over a failed read", async () => {
    // The count sits ABOVE the table, so it is the part of this screen that could survive
    // the error branch and go on asserting a number. "0 accounts need attention" over a
    // dead token is the healthy-estate claim in its most trusted form — a figure — and a
    // figure is what an operator scans for before they read anything.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: problem(503, {
        title: "Unavailable",
        status: 503,
        retryable: true,
      }),
    });

    await screen.findByText(/Health board did not load/);
    expect(container.textContent).not.toContain("need attention");
    expect(container.textContent).not.toContain("broken now");
  });

  it("says every client is healthy, in words, when the board is empty", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [] },
    });

    await screen.findByText("Every client looks healthy");
    expect(container.textContent).not.toContain("could not be read");
    // No headline count on an empty board — "0 accounts need attention" beside "every
    // client looks healthy" is the same fact twice.
    expect(container.textContent).not.toContain("need attention");
  });

  it("keeps the server's order and counts what is broken now", async () => {
    // The server ranks most-broken-first (`_triage_order`); the screen must not re-sort,
    // and the headline must be derived from the rows rather than assumed from the order.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({ tenant_id: "t-a", name: "Broken Co", severity: "stop" }),
        row({
          tenant_id: "t-b",
          name: "Wobbling Co",
          severity: "warn",
          signals: [
            signal({ rule: "knowledge_waiting", severity: "warn", count: 2 }),
          ],
        }),
      ] },
    });

    await screen.findByText("Broken Co");
    expect(container.textContent).toContain("2 accounts need attention");
    expect(container.textContent).toContain("1 broken now");
    const text = container.textContent ?? "";
    expect(text.indexOf("Broken Co")).toBeLessThan(text.indexOf("Wobbling Co"));
  });

  it("says one account needs attention in the singular", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [row()] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("1 account needs attention");
    expect(container.textContent).not.toContain("1 account need attention");
  });

  it("shows a trial account waiting on its agreements as waiting on the client, not broken", async () => {
    // The false alarm of 11 Oct 2026: a trial account placing test calls read "Broken now:
    // Cannot dial out". A trial is a state, and agreements are the client's step.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          severity: "warn",
          on_trial: true,
          signals: [
            signal({
              rule: "outbound_waiting_on_client",
              severity: "warn",
              count: null,
              causes: ["agreements_not_accepted"],
              waiting_on: "client",
            }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    const text = container.textContent ?? "";
    expect(text).toContain("Waiting on client");
    expect(text).toContain("On free trial: test calls only");
    expect(text).toContain("Needs to accept the updated agreements");
    expect(text).toContain("No account needs attention");
    expect(text).toContain("1 waiting on client");
    expect(text).not.toContain("Broken now");
    expect(text).not.toContain("broken now");
    expect(text).not.toContain("Cannot dial out");
    expect(text).not.toContain("refusing");
  });

  it("counts an account that will break even when another is broken and waiting on its client", async () => {
    // An undeclared-numbers refusal past the enforcement date is a `stop` the client must
    // clear: broken, but not ours. It must not cancel out an account that is ours to fix.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          tenant_id: "t-a",
          name: "Undeclared Co",
          severity: "stop",
          signals: [
            signal({
              rule: "calling_numbers_undeclared",
              severity: "stop",
              count: null,
              causes: ["calling_numbers_undeclared"],
              waiting_on: "client",
            }),
          ],
        }),
        row({
          tenant_id: "t-b",
          name: "Wobbling Co",
          severity: "warn",
          signals: [signal({ rule: "knowledge_waiting", severity: "warn", count: 2 })],
        }),
      ] },
    });

    await screen.findByText("Undeclared Co");
    const text = container.textContent ?? "";
    expect(text).toContain("1 account needs attention");
    expect(text).toContain("1 broken now");
    expect(text).toContain("1 will break");
    expect(text).toContain("1 waiting on client");
  });

  it("keeps a refusal only we can clear broken now", async () => {
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          signals: [
            signal({ rule: "outbound_blocked", severity: "stop", count: null, causes: ["spend_cap"] }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    const text = container.textContent ?? "";
    expect(text).toContain("Broken now");
    expect(text).toContain("Cannot dial out");
    expect(text).toContain("Monthly spend cap reached");
    expect(text).toContain("1 broken now");
    expect(text).not.toContain("Waiting on client");
  });

  it("reads only the board, and renders no phone number", async () => {
    // Hard rule 6 is a property of the payload — `admin/health.py` sends accounts and rule
    // names and drops the blockers' `reason` prose, which can interpolate free
    // text. This screen must not fetch any of it back to fill the gap.
    const { container, calls } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          signals: [
            signal({
              rule: "outbound_blocked",
              causes: ["kyc_not_verified"],
              count: null,
            }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    // One request, to the board. A second one to a tenant's own screens would be this page
    // quietly widening what an ops list exposes.
    expect(calls.map((c) => c.path)).toEqual([CLIENT_HEALTH_PATH]);
    expect(container.textContent).toContain("Identity not verified");
    expect(container.textContent).not.toMatch(/\+?\d{10}/);
  });

  it("prints money as the string the server sent, never through Number()", async () => {
    // `UsagePanelOut` states the rule: a JSON float cannot hold a rupee exactly, and
    // `Number()` on INR is how ₹10,159.00 becomes ₹10,158.999999999998. The board carries
    // spend, so the board is bound by it — the percentage it shows is the SERVER's
    // integer, computed from Decimals, never divided in the browser.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          spend_used_inr: "10159.0000",
          spend_cap_inr: "10160.0000",
          signals: [
            signal({ rule: "spend_cap_near", severity: "warn", count: 99 }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("99% of the ceiling used");
    expect(container.textContent).not.toContain("10158.99");
  });

  it("shows the two amounts the percentage came from, formatted from the digits sent", async () => {
    // The percentage answers "how close", and the next question an operator has is "raise
    // it by how much" — which the row already carries. `formatINR` groups the DIGITS of
    // the string and never parses them, so the figure an operator quotes to a client is
    // the one billing holds (hard rule 7).
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          spend_used_inr: "900.5000",
          spend_cap_inr: "1000.0000",
          signals: [
            signal({ rule: "spend_cap_near", severity: "warn", count: 90 }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("₹900.50 of ₹1,000.00");
    // Indian grouping, and no float anywhere near it: `Number("1000.0000")` formatted by
    // the browser's default locale would read "1,000" or "1000" and, on other amounts,
    // would lose a paisa.
    expect(container.textContent).not.toContain("₹1000.00");
  });

  it("prints no spend line for an account with no ceiling to be near", async () => {
    // `spend_cap_inr` is nullable. "₹900.50 of —" reads as a figure we failed to load
    // rather than a limit that does not exist, and an operator chasing a missing cap on
    // an uncapped account is work invented by a render.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [
        row({
          spend_used_inr: "900.5000",
          spend_cap_inr: null,
          signals: [
            signal({ rule: "spend_cap_near", severity: "warn", count: 90 }),
          ],
        }),
      ] },
    });

    await screen.findByText("Sri Traders");
    expect(container.textContent).toContain("90% of the ceiling used");
    expect(container.textContent).not.toContain("₹");
    expect(container.textContent).not.toContain(" of —");
  });

  it("leaves the page title to the shell rather than printing a second one", async () => {
    // `app/admin/layout.tsx` derives the header from the SAME nav list the sidebar renders,
    // so a heading here would print "Client health" twice and give the name a second place
    // to be renamed out of step with the link that leads here.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [row()] },
    });

    await screen.findByText("Sri Traders");
    expect(container.querySelector("h1")).toBeNull();
    expect(container.textContent).not.toContain("Client health");
  });

  it("is painted in design tokens, not in the shell palette it was written against", async () => {
    // This board was `bg-slate-900` panels with their own `rounded-xl`, written against an
    // admin shell that no longer exists. A hardcoded colour is a screen the next brand
    // change and the dark-mode toggle leave behind — the argument `globals.css` makes for
    // role-named tokens. Asserted by the literals this migration removed rather than by
    // `slate-` outright, because the neutral tone's dot is slate (`--chart-neutral`) and is
    // shared with the client realm.
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [row()] },
    });

    await screen.findByText("Sri Traders");
    const markup = container.innerHTML;
    expect(markup).not.toContain("rounded-xl");
    expect(markup).not.toContain("bg-slate-800");
    expect(markup).not.toContain("text-slate-400");
    expect(markup).not.toContain("text-slate-500");
    expect(markup).toContain("border-line");
    expect(markup).toContain("text-ink-muted");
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
  it("does not call the estate healthy over a read the browser never made", () => {
    browserOffline();
    const { container } = renderAdminPage(<ClientHealthPage />, {
      [CLIENT_HEALTH_PATH]: { computed_at: "2026-11-05T04:00:00Z", accounts: [row()] },
    });

    // The server WOULD have answered with a broken client. Nobody asked it.
    expect(container.textContent).not.toContain("Every client looks healthy");
    expect(container.textContent).toContain("Health board did not load");
    expect(container.textContent).toContain("Client status is unknown until it loads");
  });
});
