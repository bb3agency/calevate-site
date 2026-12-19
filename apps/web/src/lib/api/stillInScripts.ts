/**
 * What removing something could not change (D-1142): the Inbound lines and campaigns whose own
 * script still says a price or number only the removed words held. Kept in the query cache, since
 * the row that was removed is gone by the time the answer lands, and only until the owner has
 * seen it: it is about what was just done, not a state the server holds.
 */

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import type { components } from "./schema";

export type Removed = components["schemas"]["RemovedOut"];
export type ScriptStillSays = components["schemas"]["ScriptStillSaysOut"];

const key = (slug: string) => ["still-in-scripts", slug] as const;

export function noteStillInScripts(
  client: QueryClient,
  slug: string,
  found: readonly ScriptStillSays[],
): void {
  if (found.length === 0) return;
  client.setQueryData<ScriptStillSays[]>(key(slug), (held = []) => [
    ...held.filter((one) => !found.some((other) => other.id === one.id)),
    ...found,
  ]);
}

export function useStillInScripts(slug: string): {
  scripts: ScriptStillSays[];
  dismiss: () => void;
} {
  const client = useQueryClient();
  const held = useQuery<ScriptStillSays[]>({
    queryKey: key(slug),
    queryFn: () => [],
    enabled: false,
    initialData: [],
    gcTime: Infinity,
  });
  return { scripts: held.data, dismiss: () => client.setQueryData(key(slug), []) };
}
