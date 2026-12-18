"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";

import { agentInitial, agentSlots, preferredAgentSlot, AGENT_COLOURS } from "@/lib/agentColour";

/** Full class names, so the build keeps them. White on every fill is 4.5:1 or better (`look.css`). */
const SOLID = [
  "bg-agent-1",
  "bg-agent-2",
  "bg-agent-3",
  "bg-agent-4",
  "bg-agent-5",
  "bg-agent-6",
  "bg-agent-7",
  "bg-agent-8",
] as const;
const OUTLINE = [
  "text-agent-1",
  "text-agent-2",
  "text-agent-3",
  "text-agent-4",
  "text-agent-5",
  "text-agent-6",
  "text-agent-7",
  "text-agent-8",
] as const;

const SIZE = {
  /** Inside a table row. */
  sm: "size-[22px] text-[11px]",
  /** In the menu. */
  md: "size-[26px] text-[13px]",
  /** A list row. */
  lg: "size-9 text-[15px]",
  /** The agent's own page. */
  xl: "size-12 text-[20px]",
} as const;

type Roster = { slots: Map<string, number> } | "loading" | null;
const RosterContext = createContext<Roster>(null);

/**
 * The account's agents, so marks under it never share a colour by chance. `ids` is undefined
 * while the roster is being read (marks are grey rather than wrong for a moment) and null when
 * it could not be. Mounted by the client shell; a screen of the admin console that already
 * reads one client's agents wraps itself in it too.
 */
export function AgentRoster({ ids, children }: { ids: readonly string[] | null | undefined; children: ReactNode }) {
  const key = ids?.join(" ");
  const value = useMemo<Roster>(() => {
    if (ids === undefined) return "loading";
    if (ids === null || key === undefined) return null;
    return { slots: agentSlots(key.split(" ").filter(Boolean)) };
    // `key` stands for the list, which is a new array on every poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, ids === undefined, ids === null]);
  return <RosterContext.Provider value={value}>{children}</RosterContext.Provider>;
}

/**
 * AN AGENT'S MARK: its colour and initial in a square with a speech corner. Round marks are
 * people and businesses (`Avatar`); this shape is an agent and nothing else.
 *
 * Hidden from assistive technology and never shown alone: the name stands beside it, because
 * several of the colours look alike with red-green colour blindness and marks repeat past
 * sixteen agents. Not inside a running sentence or a native select.
 */
export function AgentMark({
  id,
  name,
  size = "sm",
  className = "",
}: {
  /** Null when the server sent no id for this agent: the mark is grey. */
  id: string | null | undefined;
  name: string | null | undefined;
  size?: keyof typeof SIZE;
  className?: string;
}) {
  const roster = useContext(RosterContext);
  const slot = !id || roster === "loading" ? null : (roster?.slots.get(id) ?? preferredAgentSlot(id));
  const look =
    slot === null
      ? "bg-surface-muted text-ink-muted"
      : slot < AGENT_COLOURS
        ? `${SOLID[slot]} text-white`
        : `border-[1.5px] border-current bg-surface ${OUTLINE[slot - AGENT_COLOURS]}`;
  return (
    <span
      aria-hidden
      data-agent-slot={slot ?? "none"}
      className={`inline-flex shrink-0 select-none items-center justify-center rounded-[30%] rounded-bl-[10%] font-semibold leading-none ${SIZE[size]} ${look} ${className}`}
    >
      {agentInitial(name)}
    </span>
  );
}

/** An agent's own colour as a CSS value, for a mark that is drawn (a chart's row). Undefined while unknown. */
export function useAgentColour(): (id: string | null | undefined) => string | undefined {
  const roster = useContext(RosterContext);
  return (id) => {
    if (!id || roster === "loading") return undefined;
    const slot = roster?.slots.get(id) ?? preferredAgentSlot(id);
    return `var(--agent-${(slot % AGENT_COLOURS) + 1})`;
  };
}

/** The mark and the name, for a table cell or a list line. */
export function AgentName({
  id,
  name,
  size = "sm",
  className = "",
}: {
  id: string | null | undefined;
  name: string;
  size?: keyof typeof SIZE;
  className?: string;
}) {
  return (
    <span className={`inline-flex min-w-0 max-w-full items-center gap-2 align-middle ${className}`}>
      <AgentMark id={id} name={name} size={size} />
      {/* `break-words`, not `anywhere`: a table column must never shrink a name to a letter a line. */}
      <span className="min-w-0 break-words">{name}</span>
    </span>
  );
}
