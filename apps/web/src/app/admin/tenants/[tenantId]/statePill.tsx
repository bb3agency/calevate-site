import type { NoticeTone } from "@/components/ui";

/** An agent's lifecycle status in the operator's palette: live is the healthy case. */
export const AGENT_STATUS_TONE: Record<string, NoticeTone> = {
  live: "ok",
  draft: "neutral",
  paused: "warn",
  archived: "neutral",
};

/**
 * A client account's state. `organizations.status` is a bare string on the wire: read it through
 * `lookup`, so an unknown one keeps a neutral label and still prints itself.
 */
export const TENANT_STATUS_TONE: Record<string, NoticeTone> = {
  active: "ok",
  suspended: "warn",
  churned: "stop",
};
