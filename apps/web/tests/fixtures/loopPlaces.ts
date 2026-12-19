import type { LoopCheck, LoopPlaces } from "@/lib/api/loopPlace";

/** Production on 19 Dec 2026 once its server stands ready: calls on Pipecat Cloud, hosting at the
 *  prices recorded that day (docs/evidence/cost-per-minute-2026-12-19.md, sections 4 and 5). */
export const LOOP_PLACES: LoopPlaces = {
  runs_on: "pipecat_cloud",
  next_call: "pipecat_cloud",
  stand_in_ready: false,
  places: [
    { place: "own_server", in_use: false, address: "wss://voice.example.test", set_up: true },
    { place: "pipecat_cloud", in_use: true, address: "wss://ap-south.api.pipecat.daily.co", set_up: true },
  ],
  hosting: {
    at: [
      { minutes: 36, server_inr_per_min: "78.63", cloud_inr_per_min: "57.95" },
      { minutes: 500, server_inr_per_min: "5.66", cloud_inr_per_min: "5.05" },
      { minutes: 1000, server_inr_per_min: "2.83", cloud_inr_per_min: "3.00" },
      { minutes: 3000, server_inr_per_min: "0.94", cloud_inr_per_min: "1.63" },
      { minutes: 10000, server_inr_per_min: "0.28", cloud_inr_per_min: "1.15" },
    ],
    server_inr_month: "2831.00",
    cloud_inr_per_min: "0.95",
    cloud_ready_inr_month: "2052.00",
    breakeven_minutes: 820,
    prices_with_hosting: ["Clear", "Studio"],
  },
  server: {
    disk_percent: 31,
    steal_percent: 2,
    memory_free_mb: 6120,
    cpus: 2,
    certificate_until: "2041-12-15T00:00:00Z",
    version: "747e7366a",
    told_at: "2026-12-19T06:40:00Z",
  },
};

export const PASSED: LoopCheck = {
  place: "own_server",
  ok: true,
  only_version: false,
  steps: [
    { step: "address", ok: true, said: "Saved." },
    { step: "answers", ok: true, said: "0 of 20 calls in use." },
    { step: "opens", ok: true, said: "A call's stream opens." },
    { step: "secret", ok: true, said: "It holds our secret." },
    { step: "signature", ok: true, said: "A signed call is let in." },
    { step: "version", ok: true, said: "The same version as this release." },
  ],
};
