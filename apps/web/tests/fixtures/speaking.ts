import type { Review, ReviewItem } from "@/lib/api/speaking";

const item = (over: Partial<ReviewItem> & Pick<ReviewItem, "kind" | "key">): ReviewItem => ({
  status: "needs_review",
  value: null,
  before: over.value ?? null,
  said_when: null,
  source: null,
  draft: null,
  example: null,
  heard: { calls: 0, instead: 0 },
  revision: null,
  can_remove: true,
  ...over,
});

/** One language's review (D-1137): a swap calls used, a machine's draft, a line nobody wrote, an
 *  instruction, a rule and a sample call. */
export const TELUGU_REVIEW: Review = {
  language: "te-IN",
  name: "Telugu",
  calls_read: 87,
  calls_days: 30,
  hear: { voice: "Kavya", inr_per_character: "0.0062" },
  suggest: { about_inr: "0.047" },
  max_line_chars: 200,
  progress: { total: 8, left: 6, kept: 0, changed: 0, removed: 0 },
  items: [
    item({
      kind: "swap",
      key: "ధర",
      value: { formal: "ధర", spoken: "price", in_prompt: true },
      example: "ఒక్క సెకండ్ అండి, price చూసి చెప్తాను.",
      heard: { calls: 14, instead: 1 },
    }),
    item({
      kind: "line",
      key: "trouble",
      value: { text: "సారీ అండి, మా లైన్‌లో ప్రాబ్లమ్ ఉంది." },
      said_when: "Something behind the call failed.",
      source: "draft",
      can_remove: false,
    }),
    item({
      kind: "line",
      key: "handover",
      value: { text: "Please hold." },
      said_when: "The caller is being put through to a person.",
      source: "missing",
      can_remove: false,
    }),
    item({ kind: "swap", key: "దయచేసి", value: { formal: "దయచేసి", spoken: "(leave it out)", in_prompt: true } }),
    item({ kind: "number_rule", key: "prices", value: { text: "Prices in English words." }, heard: null }),
    item({
      kind: "example",
      key: "retail",
      value: { turns: [{ speaker: "caller", text: "హలో?" }, { speaker: "agent", text: "చెప్పండి." }] },
      heard: null,
    }),
  ],
};
