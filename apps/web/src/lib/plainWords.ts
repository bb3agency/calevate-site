/**
 * A SERVER KEY AS WORDS AN OWNER READS. Every copy table that turns a wire value into words
 * (`no_answer` → "No answer") needs an arm for a value this build has no words for yet: a
 * status the server added after the screen shipped. Printing the key as it came put
 * `hung_up_early` and `in_progress` on client screens; dropping the row would hide the one
 * value worth reading. So an unknown key reads as a sentence-case phrase, and every table
 * reads through `wordsFor` rather than writing its own `?? value` fallback.
 */

import { lookup } from "@/lib/lookup";

/** `hung_up_early` → "Hung up early". Blank stays blank. */
export function plainWords(key: string): string {
  const words = key.replace(/_+/g, " ").replace(/\s+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "";
}

/** The table's words for `key`, or the key as plain words when the table has none. */
export function wordsFor(table: Record<string, string>, key: string): string {
  return lookup(table, key) ?? plainWords(key);
}
