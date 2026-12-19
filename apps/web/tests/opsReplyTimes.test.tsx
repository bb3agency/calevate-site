import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import ReplyTimesPage from "@/app/admin/ops/reply-times/page";
import { REPLY_TIMES_PATH } from "@/lib/api/replyTimes";

import { SLOW_CALL_ID, figures, firstWord, replyTimeReport } from "./fixtures/replyTimes";
import { problem, renderAdminPage, type Routes } from "./harness";

const OPERATOR: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-7777-7000-8000-00000000ad09",
  role: "superadmin",
  permissions: ["org:read", "ops:manage"],
};

const WINDOW_PATH = (days: number) => `${REPLY_TIMES_PATH}?days=${days}`;

function routes(over: Routes = {}): Routes {
  return { [ADMIN_ME_PATH]: OPERATOR, [WINDOW_PATH(7)]: replyTimeReport(), ...over };
}

function rowOf(table: HTMLElement, text: string): string[] {
  const row = within(table)
    .getAllByRole("row")
    .filter((candidate) => within(candidate).queryAllByRole("cell").length > 0)
    .find((candidate) => (candidate.textContent ?? "").includes(text));
  expect(row).toBeDefined();
  return within(row as HTMLElement)
    .getAllByRole("cell")
    .map((cell) => cell.textContent ?? "");
}

describe("the voice response time report", () => {
  it("leads with calls over the console target and the server's own figures", async () => {
    const { container } = renderAdminPage(<ReplyTimesPage />, routes());

    await screen.findByRole("table", { name: "Reply times by client" });
    expect(container.textContent).toContain("3 of 10 calls with an answer time");
    expect(container.textContent).toContain("typical 1,600 ms");
    expect(container.textContent).toContain("slow 2,200 ms");
    // Rounded to whole milliseconds, never recomputed.
    expect(container.textContent).toContain("1,312 ms");
    expect(container.textContent).toContain("2,460 ms");
  });

  it("shows the first word and the cold starts apart from the turns", async () => {
    const { container } = renderAdminPage(
      <ReplyTimesPage />,
      routes({ [WINDOW_PATH(7)]: replyTimeReport({ first_word: firstWord() }) }),
    );

    await screen.findByRole("heading", { name: "First word" });
    expect(container.textContent).toContain("1,180 ms");
    expect(container.textContent).toContain("12 calls · slow 2,040 ms");
    expect(container.textContent).toContain("Voice · our API 310 ms · getting ready 45 ms");
    expect(container.textContent).toContain("Nobody was ready · longest 14 s");
  });

  it("shows the first word of calls nobody answered a turn of", async () => {
    const { container } = renderAdminPage(
      <ReplyTimesPage />,
      routes({
        [WINDOW_PATH(7)]: replyTimeReport({
          empty_reason: "not_reported",
          first_word: firstWord({ cold_starts: 0, cold_start_worst_s: null }),
        }),
      }),
    );

    await screen.findByRole("heading", { name: "First word" });
    expect(container.textContent).toContain("A copy was ready for every call");
  });

  it("leaves the first word out when no call timed it", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    await screen.findByRole("table", { name: "Reply times by client" });
    expect(screen.queryByRole("heading", { name: "First word" })).toBeNull();
  });

  it("opens a folded part from its jump", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    const day = await screen.findByRole("button", { name: "By day" });
    expect(day.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("link", { name: "By day" }));
    expect(day.getAttribute("aria-expanded")).toBe("true");
  });

  it("splits the figures by the settings each call ran on", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    fireEvent.click(await screen.findByRole("button", { name: "By call setting" }));
    const table = await screen.findByRole("table", { name: "Reply times by call setting" });
    expect(table.textContent).toContain("Turn detection");
    expect(table.textContent).toContain("Ear");
    expect(table.textContent).toContain("Facts known by heart");
    expect(table.textContent).toContain("Not recorded");
  });

  it("leads with the wait for an answer and keeps the first sound beside it (D-902)", async () => {
    const { container } = renderAdminPage(<ReplyTimesPage />, routes());

    await screen.findByRole("table", { name: "Reply times by client" });
    expect(container.textContent).toContain("Typical wait for an answer");
    expect(container.textContent).toContain("Typical first sound");
    expect(container.textContent).toContain("812 ms");
    expect(container.textContent).not.toMatch(/no filler found/i);
  });

  it("splits each turn's wait by turn detection, overall and per agent", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    fireEvent.click(await screen.findByRole("button", { name: "Where the wait goes" }));
    const modes = await screen.findByRole("table", { name: "Where the wait goes, by turn detection" });
    const ear = rowOf(modes, "Ear");
    expect(ear).toContain("310 ms");
    expect(ear).toContain("-140 ms");
    expect(ear.join(" ")).toContain("slow 2,240 ms");
    // Off Ear there is no Ear check: a dash, never zero.
    const timer = rowOf(modes, "Silence");
    expect(timer).toContain("—");
    expect(timer).not.toContain("0 ms");

    const agents = screen.getByRole("table", { name: "Where the wait goes, by agent and turn detection" });
    expect(agents.textContent).toContain("Anjali");
  });

  it("says why no turn was timed rather than showing an empty split", async () => {
    const { container } = renderAdminPage(
      <ReplyTimesPage />,
      routes({ [WINDOW_PATH(7)]: replyTimeReport({ split_by_turn_detection: [], split_by_agent: [] }) }),
    );

    await screen.findByRole("table", { name: "Reply times by client" });
    expect(container.textContent).toContain("No turns timed step by step in this window");
  });

  it("times the model's first word from the turn reaching the platform", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    fireEvent.click(await screen.findByRole("button", { name: /What these figures are/ }));
    await screen.findByText(/from the turn reaching\s+the voice platform/);
  });

  it("shows the providers' own timings only when our own call loop timed them", async () => {
    const timed = replyTimeReport({
      overall: figures({
        calls_provider_timed: 9,
        thinking_first_byte_typical_ms: 412,
        thinking_first_byte_slow_ms: null,
        speaking_first_byte_typical_ms: 186,
        hearing_processing_typical_ms: 74,
      }),
    });
    renderAdminPage(<ReplyTimesPage />, routes({ [WINDOW_PATH(7)]: timed }));

    const across = await screen.findByRole("region", { name: "Across every client" });
    expect(across.textContent).toContain("Model's own first token");
    expect(across.textContent).toContain("412 ms");
    expect(across.textContent).toContain("Slow: — · 9 calls timed");
    expect(across.textContent).toContain("186 ms");
    expect(across.textContent).toContain("74 ms");
  });

  it("leaves the providers' own timings out on calls no provider timed", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    const across = await screen.findByRole("region", { name: "Across every client" });
    expect(across.textContent).not.toContain("Model's own first token");
  });

  it("shows a withheld slow figure as a dash, never as zero", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    const table = await screen.findByRole("table", { name: "Reply times by client" });
    const cells = rowOf(table, "Sri Dental");
    expect(cells).toContain("—");
    expect(cells).not.toContain("0 ms");
  });

  it("links a slow call to the client's own call screen through view-as", async () => {
    renderAdminPage(<ReplyTimesPage />, routes());

    const table = await screen.findByRole("table", { name: "Slowest calls" });
    const link = within(table).getAllByRole("link")[0];
    expect(decodeURIComponent(link.getAttribute("href") ?? "")).toContain(`/calls/${SLOW_CALL_ID}`);
    expect(table.textContent).toContain("A reply over 5 s");
    expect(table.textContent).toContain("2 model errors");
  });

  it("says why a window is empty, and which of the two reasons it is", async () => {
    const empty = replyTimeReport({
      empty_reason: "not_reported",
      overall: figures({ calls: 4, calls_measured: 0, answer_typical_ms: null }),
      by_client: [],
      by_agent: [],
      by_tier: [],
      by_day: [],
      by_setting: [],
      split_by_turn_detection: [],
      split_by_agent: [],
      worst_calls: [],
    });
    const { container } = renderAdminPage(<ReplyTimesPage />, routes({ [WINDOW_PATH(7)]: empty }));

    await screen.findByText(/sent no reply times/);
    expect(container.textContent).not.toContain("No calls connected");
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("names a partial window and a cut agent list", async () => {
    const { container } = renderAdminPage(
      <ReplyTimesPage />,
      routes({ [WINDOW_PATH(7)]: replyTimeReport({ complete: false, agents_total: 80 }) }),
    );

    fireEvent.click(await screen.findByRole("button", { name: "By agent" }));
    await screen.findByRole("table", { name: "Reply times by agent" });
    expect(container.textContent).toContain("These figures cover only the most recent calls");
    expect(container.textContent).toContain("of 80");
  });

  it("asks the API for the window the control picks", async () => {
    const { calls } = renderAdminPage(
      <ReplyTimesPage />,
      routes({ [WINDOW_PATH(30)]: replyTimeReport({ window_days: 30 }) }),
    );

    await screen.findByRole("table", { name: "Reply times by client" });
    fireEvent.click(screen.getByRole("radio", { name: "Last 30 days" }));
    await waitFor(() => {
      expect(calls.some((call) => call.path === WINDOW_PATH(30))).toBe(true);
    });
  });

  it("shows the refusal instead of an empty report when the read fails", async () => {
    const { container } = renderAdminPage(
      <ReplyTimesPage />,
      routes({
        [WINDOW_PATH(7)]: problem(503, {
          type: "urn:whyb:ops/unavailable",
          title: "Service unavailable",
          detail: "The report could not be assembled.",
        }),
      }),
    );

    await screen.findByText("The report could not be assembled.");
    expect(container.textContent).not.toContain("No calls connected");
  });
});
