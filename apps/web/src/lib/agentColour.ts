/**
 * ONE COLOUR PER AGENT (D-1129), worked out from the agent's id. Nothing is stored and nothing
 * new is read.
 *
 * Each agent prefers the slot its id hashes to. Read in id order (ids are uuid v7, so that is
 * creation order), it takes that slot or the next free one, so no two of a small account's
 * agents share a mark and adding an agent never recolours an older one. A plain position in the
 * list was rejected: deleting the first agent would recolour all the others.
 *
 * Slots 0-7 are a solid square, 8-15 the same colours as an outline; past sixteen agents marks
 * repeat, which is why the NAME is always printed beside one.
 */
export const AGENT_COLOURS = 8;
const SLOTS = AGENT_COLOURS * 2;

/** The slot an id asks for on its own. A uuid v7's last digits are random; its first are time. */
export function preferredAgentSlot(id: string): number {
  const tail = Number.parseInt(id.replace(/[^0-9a-f]/gi, "").slice(-8), 16);
  return Number.isNaN(tail) ? 0 : tail % AGENT_COLOURS;
}

export function agentSlots(ids: Iterable<string>): Map<string, number> {
  const taken = new Set<number>();
  const slots = new Map<string, number>();
  for (const id of [...new Set(ids)].sort()) {
    const want = preferredAgentSlot(id);
    let slot = want;
    for (let step = 0; step < SLOTS; step += 1) {
      const solid = step < AGENT_COLOURS;
      const candidate = ((want + step) % AGENT_COLOURS) + (solid ? 0 : AGENT_COLOURS);
      if (!taken.has(candidate)) {
        slot = candidate;
        break;
      }
    }
    taken.add(slot);
    slots.set(id, slot);
  }
  return slots;
}

/** The first letter of a name as a reader sees it: a Telugu letter keeps its vowel sign. */
export function agentInitial(name: string | null | undefined): string {
  const text = (name ?? "").trim();
  if (!text) return "?";
  const first =
    typeof Intl.Segmenter === "function"
      ? [...new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text)][0]?.segment
      : Array.from(text)[0];
  return (first ?? "?").toLocaleUpperCase();
}
