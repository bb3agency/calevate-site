import { describe, expect, it } from "vitest";

import { liveState } from "@/app/c/[slug]/agents/AgentBadge";
import type { Agent } from "@/lib/api/agents";

const agent = (direction: Agent["direction"]) =>
  ({ id: "a1", name: "Reception", status: "live", published: true, direction }) as Agent;

describe("what a live agent is said to be doing", () => {
  it("follows which way its calls go", () => {
    expect(liveState(agent("inbound")).detail).toBe("Answering calls now.");
    expect(liveState(agent("outbound")).detail).toBe("Making calls now.");
    expect(liveState(agent("both")).detail).toBe("Answering and making calls now.");
  });
});
