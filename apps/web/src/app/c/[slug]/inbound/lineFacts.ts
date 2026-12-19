import type { InboundLine } from "@/lib/api/inboundLines";
import type { CopilotFact } from "@/lib/copilot/types";

import { jobFacts } from "../campaigns/jobFacts";
import { lineState } from "./lineStatus";

const STATE_WORDS = { live: "live", not_live: "not live yet", draft: "draft, no script saved yet" } as const;

/**
 * Which line the person is looking at, for Pip. The server reads `inbound_line_id` to hold a
 * request about "this" to this line (`copilot/service.on_screen_of`).
 */
export function lineFacts(line: InboundLine): CopilotFact[] {
  return [
    { key: "inbound_line_id", label: "This Inbound line's id", value: line.id },
    { key: "agent_id", label: "The id of the agent that answers on it", value: line.agent_id },
    { key: "agent_name", label: "The agent that answers on it", value: line.agent_name },
    { key: "status", label: "Status", value: STATE_WORDS[lineState(line)] },
    ...jobFacts(line),
  ];
}
