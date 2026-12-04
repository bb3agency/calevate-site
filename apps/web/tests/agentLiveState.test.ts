import { describe, expect, it } from "vitest";

import { liveState } from "@/app/c/[slug]/agents/AgentBadge";
import type { Agent } from "@/lib/api/agents";

const agent = (direction: Agent["direction"]): Parameters<typeof liveState>[0] => ({
  status: "live",
  published: true,
  direction,
});

describe("what a live agent is said to be doing", () => {
  it("follows which way its calls go", () => {
    expect(liveState(agent("inbound")).detail).toBe("Switched on to answer calls.");
    expect(liveState(agent("outbound")).detail).toBe("Switched on to make calls.");
    expect(liveState(agent("both")).detail).toBe("Switched on to answer and make calls.");
  });
});
