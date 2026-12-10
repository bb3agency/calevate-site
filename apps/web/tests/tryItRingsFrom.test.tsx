import { cleanup, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { TryIt } from "@/app/c/[slug]/agents/[agentId]/sections/tryIt";
import type { TrialPanel } from "@/lib/api/trialCalls";

import { agentRow } from "./fixtures/sharedReads";
import { renderClientPage } from "./harness";

/**
 * WHERE AN AGENT'S TEST CALL RINGS FROM (D-1020): a paying account with a number of its own
 * hears it from that number, one with none from our test number, and one that cannot ring
 * says why.
 */

afterEach(cleanup);

const AGENT = agentRow({
  id: "agent-out",
  name: "Varsha",
  direction: "outbound",
  published: true,
});

function paidPanel(): TrialPanel {
  return {
    on_trial: false,
    paid_test_calls: true,
    status: null,
    ends_at: null,
    days_remaining: null,
    free_minutes: null,
    minutes_used: 0,
    minutes_left: null,
    calls_today: 0,
    daily_cap: 10,
    max_call_seconds: 180,
    own_number_max_call_seconds: 900,
    pledge_accepted: true,
    shared_line: true,
    needs_number: false,
    can_call: true,
    blocked_reason: null,
  };
}

const RINGS_FROM = "/v1/trial/rings-from?agent_id=agent-out";

async function tryIt(
  ownNumber: string | null,
  extra: Record<string, unknown> = {},
) {
  return renderClientPage(
    <TryIt
      agent={AGENT}
      slug="acme"
      onTrial={false}
      number="98765 43210"
      onNumber={() => {}}
    />,
    {
      "/v1/trial": paidPanel(),
      [RINGS_FROM]: { own_number: ownNumber },
      ...extra,
    },
  );
}

describe("an agent's test call on a paying account", () => {
  it("names the account's own number when it has one", async () => {
    await tryIt("+919876543210");
    await waitFor(() =>
      expect(
        screen.getByText(
          "Varsha rings you from your number +91 98765 43210. Billed like any call.",
        ),
      ).toBeTruthy(),
    );
  });

  it("says our test number when the account has no number yet", async () => {
    await tryIt(null);
    await waitFor(() =>
      expect(
        screen.getByText(
          "Varsha rings you from our test number. Billed like any call.",
        ),
      ).toBeTruthy(),
    );
  });

  it("says why it cannot ring at all, never that its own number will ring", async () => {
    const why = "Test calls are paused for this account right now.";
    await tryIt(null, {
      [RINGS_FROM]: { own_number: null, unavailable: why },
    });
    await waitFor(() => expect(screen.getByText(why)).toBeTruthy());
    expect(screen.queryByText(/rings you from your number/)).toBeNull();
  });
});
