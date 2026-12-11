import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AddCallLine } from "@/app/c/[slug]/phone-number/AddCallLine";
import { LeaveOut, phonesIn } from "@/app/c/[slug]/campaigns/LeaveOut";
import { looksLikeIndianNumber } from "@/components/forwarding/ExistingNumberGuide";
import { estimateWords, holidaysWords, receiptLines } from "@/app/c/[slug]/campaigns/campaignSummary";
import type { MyCallLines, SelfServeLines } from "@/lib/api/callLines";
import type { CostEstimate } from "@/lib/api/campaigns";
import { useClientRealm } from "@/lib/api/session";

import { progressFixture } from "./campaignFixtures";
import { problem, renderClientPage } from "./harness";

/**
 * Wave C lane C2 (28 Nov 2026): the "Before it dials" receipt and its cost line, holidays on
 * campaigns, the numbers a "Leave people out" paste holds, and adding a line yourself.
 */

function estimate(over: Partial<CostEstimate> = {}): CostEstimate {
  return {
    people: 120,
    tries: 3,
    voice: "clear",
    dials_sampled: 40,
    answered_sampled: 20,
    lookback_days: 30,
    inr_per_min: "4.50",
    low_inr: "405.00",
    high_inr: "945.50",
    unknown: null,
    ...over,
  };
}

describe("the Before it dials receipt", () => {
  it("states each fact Start will act on, and the holidays it skips", () => {
    const lines = receiptLines(
      progressFixture({
        to_call: 120,
        left_out: 3,
        number_e164: null,
        holidays_ahead: ["2026-12-02", "2026-12-25"],
        effective_concurrency: 2,
      }),
      false,
    );
    const byKey = Object.fromEntries(lines.map((l) => [l.key, l.value]));
    expect(byKey.agent).toBe("Outbound follow-up, from its own number");
    expect(byKey.people).toBe("120 people to call · 3 left out");
    expect(byKey.when).toBe("Between 9am and 9pm IST · Skips your holidays: 2 Dec, 25 Dec");
    expect(byKey.at_once).toBe("Up to 2");
    expect(byKey.tries).toBe("Up to 3 tries");
    expect(byKey.starts).toBe("When you press Start");
    expect(lines.every((l) => !l.problem)).toBe(true);
  });

  it("marks People red only when nobody is left to call and Start is refused", () => {
    const people = (refused: boolean) =>
      receiptLines(progressFixture({ to_call: 0 }), refused).find((l) => l.key === "people");
    expect(people(true)?.problem).toBe(true);
    expect(people(false)?.problem).toBe(false);
  });

  it("gives the estimate to the paisa, or says why there is none", () => {
    expect(estimateWords(estimate())).toBe("About ₹405.00 to ₹945.50 for this list");
    expect(estimateWords(estimate({ low_inr: null, high_inr: null, unknown: "too_few_calls" }))).toMatch(/not known yet/);
    expect(estimateWords(estimate({ low_inr: null, high_inr: null, unknown: "no_credit" }))).toMatch(/Top up/);
    expect(estimateWords(estimate({ low_inr: null, high_inr: null, unknown: "no_billing_access" }))).toBeNull();
    expect(estimateWords(undefined)).toBeNull();
  });

  it("names no holidays when none are coming", () => {
    expect(holidaysWords([])).toBeNull();
  });
});

describe("leaving people out", () => {
  it("reads every number in a pasted list, in any format", () => {
    expect(phonesIn("98765 43210, +91 91234-56789\nhello 12")).toEqual(["98765 43210", "+91 91234-56789"]);
  });

  it("reads a column pasted from a spreadsheet as one number per line", () => {
    expect(phonesIn("9876543210\n9123456789\r\n+91 90000 00001")).toEqual([
      "9876543210",
      "9123456789",
      "+91 90000 00001",
    ]);
    expect(phonesIn("9876543210\t9123456789")).toEqual(["9876543210", "9123456789"]);
  });

  it("reads numbers typed in another script's digits", () => {
    const telugu = (digits: string) => digits.replace(/\d/g, (d) => String.fromCodePoint(0x0c66 + Number(d)));
    expect(phonesIn(`${telugu("98765 43210")}
${telugu("9123456789")}`)).toEqual([
      telugu("98765 43210"),
      telugu("9123456789"),
    ]);
    expect(looksLikeIndianNumber(telugu("98765 43210"))).toBe(true);
  });

  it("splits numbers a space alone separates", () => {
    expect(phonesIn("9876543210 9123456789")).toEqual(["9876543210", "9123456789"]);
    expect(phonesIn("+91 98765 43210 +91 91234 56789")).toEqual(["+91 98765 43210", "+91 91234 56789"]);
  });
});

describe("landlines on a campaign's list", () => {
  const CAMPAIGN = "0192f0aa-2222-7000-8000-000000000001";
  const routes = (landlines: unknown) => ({
    "/v1/me": OWNER,
    [`/v1/campaigns/${CAMPAIGN}/left-out`]: { people: [], total: 0 },
    [`/v1/campaigns/${CAMPAIGN}/landlines`]: landlines,
  });
  const leaveOut = <LeaveOut campaignId={CAMPAIGN} canWrite refusal={undefined} stopped={false} />;

  it("counts them and offers to leave them out", async () => {
    await renderClientPage(leaveOut, routes({ landlines: 3, checked: 40, total: 40, checking: false }));
    expect(await screen.findByText("3 landlines on this list")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Leave them out" })).toBeTruthy();
  });

  it("says the count could not be read instead of hiding the row as if there were none", async () => {
    await renderClientPage(leaveOut, routes(problem(500, { title: "Internal error" })));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Leave them out" })).toBeNull();
  });
});

const OWNER = { user_id: "u1", tenant_id: "t1", role: "owner", permissions: ["org:read", "org:manage"], impersonating: false };

function lines(over: Partial<MyCallLines> = {}): MyCallLines {
  return {
    call_lines: 2,
    in_progress: 0,
    on_trial: false,
    max_lines: 50,
    request: null,
    self_serve_up_to: 4,
    self_serve_blocked: null,
    extra_line_inr_per_month: null,
    ...over,
  };
}

function Tile() {
  const { session } = useClientRealm();
  return <AddCallLine session={session} />;
}

describe("adding a line yourself", () => {
  it("adds one more call at once and says the price past four is not set yet", async () => {
    const raised: SelfServeLines = { outcome: "raised", call_lines: 3, reason: null, request: null };
    const { calls } = await renderClientPage(<Tile />, {
      "/v1/me": OWNER,
      "/v1/call-lines": lines(),
      "POST /v1/call-lines/self-serve": raised,
    });
    expect(await screen.findByText(/price not available yet/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: /Add a line \(up to 4\)/ }));
    });
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "POST")?.body ?? "{}")).toEqual({ wanted: 3 });
  });

  it("shows the console's price, and no button at the self-serve most", async () => {
    await renderClientPage(<Tile />, {
      "/v1/me": OWNER,
      "/v1/call-lines": lines({ call_lines: 4, extra_line_inr_per_month: "649.00" }),
    });
    expect(await screen.findByText(/₹649\.00 a month for each extra line/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Add a line/ })).toBeNull();
  });

  it("shows nothing on a free trial", async () => {
    const { container } = await renderClientPage(<Tile />, {
      "/v1/me": OWNER,
      "/v1/call-lines": lines({ on_trial: true, call_lines: 1 }),
    });
    await waitFor(() => expect(container.textContent ?? "").not.toMatch(/Add a line/));
  });
});
