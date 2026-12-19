import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CallEndingCard, type CallEnding } from "@/app/c/[slug]/calls/[callId]/CallEndingCard";
import { WordsSoFarCard } from "@/app/c/[slug]/calls/[callId]/WordsSoFarCard";
import type { Session } from "@/lib/api/client";

/** What only an operator sees of a call of our own loop: how it ended, and its words so far. */

function ending(over: Partial<CallEnding>): CallEnding {
  return {
    how: "caller_hung_up",
    reported: true,
    reached_our_loop: true,
    failed_part: null,
    failure_category: null,
    broke: null,
    agent_spoke: true,
    stood_in: null,
    before_our_loop_s: null,
    recording: "kept",
    not_charged: false,
    ...over,
  };
}

describe("CallEndingCard", () => {
  it("says what failed, why, the wait before us and that nobody paid", () => {
    render(
      <CallEndingCard
        ending={ending({
          how: "provider_failed",
          failed_part: "speaking",
          failure_category: "quota",
          agent_spoke: false,
          before_our_loop_s: 13,
          recording: "none",
          not_charged: true,
        })}
      />,
    );
    expect(screen.getByText("It failed.")).toBeTruthy();
    expect(screen.getByText("The agent's voice: its credit is used up")).toBeTruthy();
    expect(screen.getByText("Never spoke")).toBeTruthy();
    expect(screen.getByText("13 s")).toBeTruthy();
    expect(screen.getByText("None, because it failed")).toBeTruthy();
  });

  it("names our own fault and the backup voice in plain words", () => {
    render(<CallEndingCard ending={ending({ broke: "ValidationError", stood_in: "unknown" })} />);
    expect(screen.getByText("Our own call service (ValidationError)")).toBeTruthy();
    expect(screen.getByText(/^Spoke part of this call/).textContent).toContain("reason not known");
  });

  it("shows a code it has no words for, and leaves out what it was not told", () => {
    render(<CallEndingCard ending={ending({ how: "something_new" })} />);
    expect(screen.getByText("Code: something_new")).toBeTruthy();
    expect(screen.queryByText("What failed")).toBeNull();
    expect(screen.queryByText("Wait before our call service")).toBeNull();
  });
});

const SESSION = { orgSlug: "acme" } as unknown as Session;

function open(answer: unknown) {
  const asked = vi.fn(async () => new Response(JSON.stringify(answer), { status: 200, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", asked);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WordsSoFarCard session={SESSION} callId="c1" />
    </QueryClientProvider>,
  );
  expect(asked).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Show" }));
}

describe("WordsSoFarCard", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads nothing until opened, then shows who said what", async () => {
    open({ live: true, turns: [{ speaker: "caller", text_redacted: "Call me on [phone].", start_ms: 4200 }] });
    expect(await screen.findByText(/Call me on \[phone\]\./)).toBeTruthy();
    expect(screen.getByText(/^Caller/)).toBeTruthy();
  });

  it("says when the call is over", async () => {
    open({ live: false, turns: [] });
    expect(await screen.findByText("The call is over. Its transcript is on its way.")).toBeTruthy();
  });
});
