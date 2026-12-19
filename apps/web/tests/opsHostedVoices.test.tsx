import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import VoicesPage from "@/app/admin/ops/voices/page";
import {
  NO_FILTERS,
  applyFilters,
  findByVoiceId,
  metaLine,
} from "@/app/admin/ops/voices/hosted/voiceFilters";
import { formatDateShort } from "@/components/arc/ist-dates";
import { istDateStamp } from "@/components/ui";
import { tierText } from "@/app/admin/ops/voices/hosted/HostedVoiceList";
import { studioSteps } from "@/app/admin/ops/voices/hosted/StudioVoicesCard";
import {
  OPS_CLONE_CONSENT_PATH,
  OPS_DISPLAY_NAME_PATH,
  OPS_VOICE_TAGS_PATH,
  OPS_HOSTED_AGENTS_PATH,
  OPS_GNANI_VOICES_PATH,
  OPS_HOSTED_PATH,
  OPS_PERSON_CLONE_PATH,
  OPS_PREVIEW_FETCH_PATH,
  OPS_STUDIO_VOICES_PATH,
  type GnaniVoices,
  type HostedVoice,
  type HostedVoices,
  type StudioVoices,
} from "@/lib/api/opsHostedVoices";
import type { ConfigField } from "@/lib/api/opsConfig";
import { OPS_VOICES_REFRESH_PATH } from "@/lib/api/opsVoices";
import { OPS_PREVIEW_PATH, previewUrl } from "@/lib/api/voicePreview";

import { expectNoA11yViolations } from "./a11y";
import { SELF_SERVE_PRICE_META, control, placed } from "./fixtures/opsConfig";
import { HOSTED_VOICES_PROBE_PATH, NOT_HOSTED } from "./fixtures/sharedReads";
import { problem, renderAdminPage, type Routes } from "./harness";

/**
 * THE VOICES PAGE: THE VOICES OF OUR OWN KEYS, AS CURATED HERE (D-687, D-721, D-1097).
 *
 * What this screen must get right, by what each failure costs:
 *
 * 1. **The server picks the screen.** `available: true` shows the hosted screen;
 *    `available: false` shows the server's sentence and never reads the Studio voices state.
 * 2. **One compact row per voice**, filterable, paged; the full platform list is read only
 *    when "Add voices" opens, and only voices in a band we sell can be ticked there.
 * 3. **The switch names the state the API holds**: an archived voice is never captioned
 *    "Offered to clients".
 * 4. **A cloned voice of a real person** cannot be switched on without its consent record,
 *    and the record carries its step-up confirmation.
 * 5. **Studio is a checklist** with the next step as the primary link.
 */

const SUPERADMIN: AdminMe = {
  user_id: "0192f0aa-7777-7000-8000-0000000000f1",
  realm: "admin",
  role: "superadmin",
  permissions: ["ops:manage", "admin:tenants"],
};

function voice(over: Partial<HostedVoice> = {}): HostedVoice {
  return {
    voice_id: "engine:anjali",
    vendor_id: "anjali",
    company: "Sarvam",
    label: "Anjali",
    vendor_label: "Anjali",
    display_label: null,
    gender_tag: null,
    tones: [],
    source: "engine",
    rung: "clear",
    band: "studio",
    sold: true,
    not_sold_reason: null,
    is_custom: false,
    accent: "te",
    accent_label: "Telugu",
    gender: null,
    languages: ["te-IN", "hi-IN", "en-IN"],
    description: "Warm and calm",
    language_note: "Its own language is Telugu. It speaks others with that accent.",
    state: "enabled",
    added: true,
    offered: true,
    synced_at: "2026-10-08T04:30:00Z",
    curated_at: "2026-10-08T05:00:00Z",
    withdrawn_at: null,
    preview_available: true,
    preview_source: "upload",
    used_by: { live: 0, ready: 0, not_published: 0, total: 0 },
    person_clone: false,
    clone_consent: null,
    clone_blocker: null,
    ...over,
  };
}

const CLONE = voice({
  voice_id: "engine:clone-ravi",
  vendor_id: "clone-ravi",
  label: "Ravi",
  vendor_label: "Ravi",
  is_custom: true,
  state: "disabled",
  offered: false,
  preview_available: false,
  preview_source: null,
  used_by: { live: 1, ready: 1, not_published: 0, total: 2 },
});

const STOCK_NO_PREVIEW = voice({
  voice_id: "engine:kavya",
  vendor_id: "kavya",
  label: "Kavya",
  vendor_label: "Kavya",
  preview_available: false,
  preview_source: null,
});

const STUDIO = voice({
  voice_id: "byok:meera",
  vendor_id: "meera",
  company: "Cartesia",
  label: "Meera",
  vendor_label: "Meera",
  source: "byok",
  rung: "studio",
  band: null,
  gender: "feminine",
  accent: "te",
  languages: ["te-IN"],
  preview_available: false,
  preview_source: null,
});

const ARCHIVED = voice({ voice_id: "engine:old", vendor_id: "old", label: "Old voice", state: "archived", offered: false });

/** The founder's own Instant clone, marked and renamed, with no consent on file yet. */
const PERSON_CLONE = voice({
  voice_id: "byok:sri-clone",
  vendor_id: "a0e99841-438c-4a64-b679-ae501e7d6003",
  label: "Aditya",
  vendor_label: "Sri (instant clone)",
  display_label: "Aditya",
  source: "byok",
  rung: "studio",
  band: null,
  state: "disabled",
  offered: false,
  person_clone: true,
  clone_blocker: "Record the speaker's consent before offering this voice",
});

function hosted(over: Partial<HostedVoices> = {}): HostedVoices {
  return {
    available: true,
    platform: "Bolna",
    scope: "added",
    voices: [voice(), CLONE, STOCK_NO_PREVIEW, STUDIO],
    cached: 37,
    offered: 2,
    studio_ready: true,
    note: "2 voices are offered to clients.",
    ...over,
  };
}

const EXPLANATION = "Studio voices are our Cartesia key. Every Studio call carries it.";

const STUDIO_ON: StudioVoices = {
  ready: true,
  cartesia_key_configured: true,
  minute_attested: true,
  synthesis_priced: true,
  voices_listed: true,
  missing: [],
  live_studio_agents: 2,
  explanation: EXPLANATION,
  note: "Ready: Studio voices can be sold.",
  key: {
    enabled: true,
    scope: "voice",
    complete: true,
    using: "own",
    voice_provider: "cartesia",
    speaks_on_own_voice: true,
  },
};

const STUDIO_OFF: StudioVoices = {
  ...STUDIO_ON,
  ready: false,
  minute_attested: false,
  voices_listed: false,
  missing: ["Attest the Studio minute rate."],
  live_studio_agents: 0,
  note: "Not ready: Attest the Studio minute rate.",
  key: {
    enabled: false,
    scope: null,
    complete: false,
    using: "none",
    voice_provider: null,
    speaks_on_own_voice: false,
  },
};

const GNANI_OFF: GnaniVoices = {
  enabled: false,
  ready: false,
  key_saved: true,
  price_inr_per_kchar: null,
  published_inr_per_kchar: "1.80",
  published_read_on: "2026-12-19",
  published_source: "https://docs.gnani.ai/resources/limits-and-billing",
  minutes_attested: true,
  voices_on: 0,
  disclosed: false,
  missing: ["Attest what Gnani's voice costs."],
  live_calls: 0,
  places: 18,
  can_test: false,
  test_accounts: [],
  agents_to_change: [],
};

const TEST_ACCOUNTS_FIELD: ConfigField = {
  key: "gnani_test_tenant_ids",
  env_var: "GNANI_TEST_TENANT_IDS",
  value: null,
  source: "default",
  default: null,
  has_default: true,
  kind: "string",
  options: [],
  editable: true,
  applies: "live",
  caveat: null,
  etag: '"0"',
  updated_by: null,
  updated_at: null,
  note: null,
  ...SELF_SERVE_PRICE_META,
  nullable: true,
  control: control("entity_picker", { source: "tenants", multiple: true, risk: "high" }),
  ...placed("voice-engine", "own-loop", "Test Gnani on chosen accounts"),
};

const ALL_PATH = `${OPS_HOSTED_PATH}?scope=all`;

/** Every voice in these fixtures has nobody on it unless a test says otherwise. */
function noAgents(): Routes {
  const ids = [voice(), CLONE, STOCK_NO_PREVIEW, STUDIO, ARCHIVED, PERSON_CLONE].map((v) => v.voice_id);
  return Object.fromEntries(
    ids.map((id) => [`${OPS_HOSTED_AGENTS_PATH}?voice_id=${encodeURIComponent(id)}`, { voice_id: id, agents: [] }]),
  );
}

function routes(over: Routes = {}): Routes {
  return {
    ...noAgents(),
    [ADMIN_ME_PATH]: SUPERADMIN,
    [HOSTED_VOICES_PROBE_PATH]: hosted(),
    [OPS_STUDIO_VOICES_PATH]: STUDIO_ON,
    [OPS_GNANI_VOICES_PATH]: GNANI_OFF,
    ...over,
  };
}

function row(label: string): HTMLElement {
  return screen.getByRole("listitem", { name: label });
}

/** Open one voice's detail drawer from its name in the list. */
async function openVoice(label: string): Promise<HTMLElement> {
  const item = await screen.findByRole("listitem", { name: label });
  fireEvent.click(within(item).getByRole("button", { name: label }));
  return screen.findByRole("dialog", { name: label });
}

async function openAdd(): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole("button", { name: "Add voices" }));
  return screen.findByRole("dialog", { name: "Add voices" });
}

/** The multipart seam: `apiUpload` is an XHR, stubbed as `knowledgeUploads.test.tsx` does. */
interface XhrCall {
  url: string;
  headers: Record<string, string>;
  form: FormData;
}
const xhrCalls: XhrCall[] = [];
let xhrAnswer: { status: number; body: unknown } = { status: 201, body: {} };

class StubXhr {
  status = 0;
  responseText = "";
  withCredentials = false;
  readonly upload = new EventTarget();
  private readonly events = new EventTarget();
  private readonly headers: Record<string, string> = {};
  private url = "";
  open(_method: string, url: string): void {
    this.url = url;
  }
  setRequestHeader(name: string, value: string): void {
    this.headers[name] = value;
  }
  getResponseHeader(name: string): string | null {
    if (name.toLowerCase() !== "content-type") return null;
    return xhrAnswer.status >= 400 ? "application/problem+json" : "application/json";
  }
  addEventListener(type: string, listener: EventListener): void {
    this.events.addEventListener(type, listener);
  }
  abort(): void {
    this.events.dispatchEvent(new Event("abort"));
  }
  send(form: FormData): void {
    xhrCalls.push({ url: this.url, headers: { ...this.headers }, form });
    queueMicrotask(() => {
      this.status = xhrAnswer.status;
      this.responseText = JSON.stringify(xhrAnswer.body);
      this.events.dispatchEvent(new Event("load"));
    });
  }
}

beforeEach(() => {
  xhrCalls.length = 0;
  xhrAnswer = { status: 201, body: {} };
  vi.stubGlobal("XMLHttpRequest", StubXhr);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the voices page picks its screen from the server's answer", () => {
  it("shows the hosted screen when the voice platform hosts the voices", async () => {
    renderAdminPage(<VoicesPage />, routes());

    expect(await screen.findByRole("heading", { name: "Offered voices" })).toBeTruthy();
    expect(screen.getByRole("listitem", { name: "Anjali" })).toBeTruthy();
  });

  it("prints the server's sentence and never reads the Studio voices when voices are not hosted", async () => {
    const { calls } = renderAdminPage(<VoicesPage />, {
      [ADMIN_ME_PATH]: SUPERADMIN,
      [HOSTED_VOICES_PROBE_PATH]: NOT_HOSTED,
    });

    await screen.findByText("No voices to manage here");
    expect(screen.getByText(NOT_HOSTED.note)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Offered voices" })).toBeNull();
    expect(calls.some((c) => c.path === OPS_STUDIO_VOICES_PATH)).toBe(false);
  });

  it("tells an admin without ops:manage why, and never asks for the voices", async () => {
    const { calls } = renderAdminPage(<VoicesPage />, {
      [ADMIN_ME_PATH]: { ...SUPERADMIN, role: "support", permissions: ["admin:tenants"] },
      [HOSTED_VOICES_PROBE_PATH]: problem(403, { title: "Forbidden", kind: "forbidden" }),
    });

    await screen.findByText(/add and manage the voices this platform offers/);
    expect(screen.queryByText("Forbidden")).toBeNull();
    expect(calls.some((c) => c.path.startsWith("/v1/ops/voices/hosted"))).toBe(false);
  });

  it("renders a failed probe as a refusal, not as either screen", async () => {
    renderAdminPage(
      <VoicesPage />,
      routes({ [HOSTED_VOICES_PROBE_PATH]: problem(503, { title: "Upstream unavailable", kind: "unavailable" }) }),
    );
    expect(await screen.findByText(/Upstream unavailable/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Offered voices" })).toBeNull();
  });
});

describe("the offered voices list", () => {
  it("is one row per voice with no raw id, and the platform list is read only for Add voices", async () => {
    const { calls } = renderAdminPage(<VoicesPage />, routes());

    const anjali = within(await screen.findByRole("listitem", { name: "Anjali" }));
    expect(anjali.queryByText(/engine:anjali/)).toBeNull();
    expect(anjali.getByText("Telugu accent")).toBeTruthy();
    // A missing preview is a small badge, not a paragraph.
    expect(within(row("Kavya")).getByText("No preview")).toBeTruthy();
    expect(calls.some((c) => c.path === ALL_PATH)).toBe(false);
  });

  it("filters by tier, name and state, and hides archived voices until asked", async () => {
    renderAdminPage(
      <VoicesPage />,
      routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [voice(), STOCK_NO_PREVIEW, STUDIO, ARCHIVED] }) }),
    );

    await screen.findByRole("listitem", { name: "Anjali" });
    expect(screen.queryByRole("listitem", { name: "Old voice" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^Studio 1$/ }));
    expect(screen.getByRole("listitem", { name: "Meera" })).toBeTruthy();
    expect(screen.queryByRole("listitem", { name: "Anjali" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^All / }));
    fireEvent.change(screen.getByLabelText("Search offered voices by name"), { target: { value: "kav" } });
    expect(screen.getByRole("listitem", { name: "Kavya" })).toBeTruthy();
    expect(screen.queryByRole("listitem", { name: "Anjali" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Remove filter “kav”" }));
    fireEvent.change(screen.getByRole("combobox", { name: "State" }), { target: { value: "archived" } });
    expect(screen.getByRole("listitem", { name: "Old voice" })).toBeTruthy();
    expect(screen.queryByRole("listitem", { name: "Anjali" })).toBeNull();
  });

  it("pages a long list instead of rendering every row", async () => {
    const many = Array.from({ length: 30 }, (_, i) =>
      voice({ voice_id: `engine:v${i}`, vendor_id: `v${i}`, label: `Voice ${String(i).padStart(2, "0")}` }),
    );
    renderAdminPage(<VoicesPage />, routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: many }) }));

    await screen.findByRole("listitem", { name: "Voice 00" });
    expect(screen.queryByRole("listitem", { name: "Voice 29" })).toBeNull();
    expect(screen.getByText("Showing 25 of 30")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show 5 more" }));
    expect(screen.getByRole("listitem", { name: "Voice 29" })).toBeTruthy();
  });

  it("switches a voice on for clients with one PATCH naming the voice and the state", async () => {
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [`PATCH ${OPS_HOSTED_PATH}`]: { voice: { ...CLONE, state: "enabled" }, next_step: "Clients can choose Ravi now." },
      }),
    );

    await screen.findByRole("listitem", { name: "Ravi" });
    const toggle = within(row("Ravi")).getByRole("switch", { name: /Not offered: Ravi/ }) as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    fireEvent.click(toggle);

    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === OPS_HOSTED_PATH)).toBe(true));
    const write = calls.find((c) => c.method === "PATCH" && c.path === OPS_HOSTED_PATH)!;
    expect(JSON.parse(write.body!)).toEqual({ voice_id: "engine:clone-ravi", state: "enabled" });
  });

  it("names an archived voice's state as archived, never as offered", async () => {
    renderAdminPage(<VoicesPage />, routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [ARCHIVED] }) }));
    await screen.findByText("No voice matches these filters.");
    fireEvent.change(screen.getByRole("combobox", { name: "State" }), { target: { value: "archived" } });

    const drawer = await openVoice("Old voice");
    const toggle = within(drawer).getByRole("switch", { name: /^Archived/ }) as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    expect(within(drawer).getByText("Archived")).toBeTruthy();
    expect(within(drawer).queryByText("Offered to clients")).toBeNull();
    expect(within(drawer).getByRole("button", { name: "Restore, not offered" })).toBeTruthy();
  });

  it("plays a stored preview through the admin preview route", async () => {
    const play = vi.fn(() => Promise.resolve());
    Object.defineProperty(HTMLMediaElement.prototype, "play", { configurable: true, value: play });
    Object.defineProperty(HTMLMediaElement.prototype, "pause", { configurable: true, value: vi.fn() });
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:clip"), revokeObjectURL: vi.fn() });
    const clip = previewUrl(OPS_PREVIEW_PATH, "engine:anjali");
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [clip]: () => new Response(new Uint8Array([1]), { status: 200, headers: { "content-type": "audio/mpeg" } }),
      }),
    );

    await screen.findByRole("listitem", { name: "Anjali" });
    fireEvent.click(within(row("Anjali")).getByRole("button", { name: "Play the preview of Anjali" }));
    await waitFor(() => expect(play).toHaveBeenCalled());
    expect(calls.some((c) => c.path === clip)).toBe(true);
  });

  it("prints the server's refresh sentence as written", async () => {
    const sentence = "Bolna listed 2 voice(s).";
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [`POST ${OPS_VOICES_REFRESH_PATH}`]: {
          seen: 2,
          written: 2,
          pruned: 0,
          complete: true,
          in_force: 1,
          note: sentence,
        },
      }),
    );

    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));
    expect(await screen.findByText(sentence)).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.path === OPS_VOICES_REFRESH_PATH)).toBe(true);
  });

});

describe("adding voices", () => {
  const fresh = voice({ voice_id: "engine:new", vendor_id: "new", label: "Newly synced", added: false, state: "disabled", offered: false });
  const studioFresh = voice({
    ...STUDIO,
    voice_id: "byok:tara",
    vendor_id: "tara-0001",
    label: "Tara",
    vendor_label: "Tara",
    added: false,
    state: "disabled",
    offered: false,
  });
  const goneFresh = voice({
    ...studioFresh,
    voice_id: "byok:gone",
    vendor_id: "gone-0001",
    label: "Old Tara",
    withdrawn_at: "2026-12-01T04:30:00Z",
  });
  const unsold = voice({
    voice_id: "engine:priya",
    vendor_id: "priya",
    label: "Priya",
    rung: null,
    band: null,
    sold: false,
    not_sold_reason: "Priya is not offered in a language we sell.",
    added: false,
    state: "disabled",
    offered: false,
  });

  it("ticks several voices from the platform's list and adds each with its own POST", async () => {
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [ALL_PATH]: hosted({ scope: "all", voices: [voice(), fresh, studioFresh, unsold] }),
        [`POST ${OPS_HOSTED_PATH}`]: { voice: { ...fresh, added: true }, next_step: "Give it a preview, then enable it." },
      }),
    );

    const drawer = await openAdd();
    await within(drawer).findByRole("checkbox", { name: /Newly synced/ });
    // Only voices we could sell, and not added yet, can be ticked.
    expect(within(drawer).queryByRole("checkbox", { name: /Anjali/ })).toBeNull();
    expect(within(drawer).queryByRole("checkbox", { name: /Priya/ })).toBeNull();
    expect(within(drawer).getByText(/1 more are in bands we do not sell/)).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("checkbox", { name: /Newly synced/ }));
    fireEvent.click(within(drawer).getByRole("checkbox", { name: /Tara/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add 2 voices" }));

    expect(await within(drawer).findByText(/Added Newly synced, Tara/)).toBeTruthy();
    const writes = calls.filter((c) => c.method === "POST" && c.path === OPS_HOSTED_PATH);
    expect(writes.map((c) => JSON.parse(c.body!))).toEqual([{ voice_id: "engine:new" }, { voice_id: "byok:tara" }]);
  });

  it("has the provider speak a preview for a Clear voice of our own key", async () => {
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [`POST ${OPS_PREVIEW_FETCH_PATH}`]: { voice: { ...STOCK_NO_PREVIEW, preview_available: true }, next_step: "Stored." },
      }),
    );
    const drawer = await openVoice("Kavya");
    expect(within(drawer).getByText("Generating speaks one short line on our Sarvam key, charged per character.")).toBeTruthy();
    fireEvent.click(within(drawer).getByRole("button", { name: "Generate preview" }));
    await waitFor(() =>
      expect(JSON.parse(calls.find((c) => c.path === OPS_PREVIEW_FETCH_PATH)!.body!)).toEqual({ voice_id: "engine:kavya" }),
    );
  });

  it("finds a voice by its pasted id, and says so honestly when the platform did not list it", async () => {
    renderAdminPage(<VoicesPage />, routes({ [ALL_PATH]: hosted({ scope: "all", voices: [fresh, studioFresh, goneFresh] }) }));

    const drawer = await openAdd();
    await within(drawer).findByRole("checkbox", { name: /Newly synced/ });
    fireEvent.click(within(drawer).getByText("Find a voice by its id"));
    const field = within(drawer).getByLabelText("Voice id");

    fireEvent.change(field, { target: { value: "tara-0001" } });
    expect(within(within(drawer).getByRole("list", { name: "Found voice" })).getByRole("checkbox", { name: /Tara/ })).toBeTruthy();

    fireEvent.change(field, { target: { value: "gone-0001" } });
    expect(within(drawer).getByText("Old Tara is no longer on the platform, so it cannot be added.")).toBeTruthy();
    expect(within(drawer).queryByRole("list", { name: "Found voice" })).toBeNull();

    fireEvent.change(field, { target: { value: "a0e99841-not-listed" } });
    const missing = within(drawer).getByText(/isn.t in the last list we read/);
    expect(missing.textContent).toMatch(/Refresh the voices, then look again/);
  });
});

describe("one voice's detail", () => {
  it("shows the copyable vendor id and the agents speaking it, read only when opened", async () => {
    const agents = `${OPS_HOSTED_AGENTS_PATH}?voice_id=${encodeURIComponent("engine:anjali")}`;
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [agents]: {
          voice_id: "engine:anjali",
          agents: [
            { tenant_id: "t1", tenant_name: "Skyline Properties", agent_id: "a1", agent_name: "Reception", status: "live", use: "live" },
          ],
        },
      }),
    );

    await screen.findByRole("listitem", { name: "Anjali" });
    expect(calls.some((c) => c.path === agents)).toBe(false);
    const drawer = await openVoice("Anjali");
    expect(within(drawer).getByText("anjali")).toBeTruthy();
    expect(within(drawer).getByRole("button", { name: "Copy the voice id" })).toBeTruthy();
    expect(await within(drawer).findByRole("link", { name: "Reception" })).toBeTruthy();
    expect(within(drawer).getByText(/Skyline Properties/)).toBeTruthy();
  });

  it("counts every agent on a voice by use, and says why Archive is shut while any uses it (D-880)", async () => {
    const agents = `${OPS_HOSTED_AGENTS_PATH}?voice_id=${encodeURIComponent(CLONE.voice_id)}`;
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [agents]: {
          voice_id: CLONE.voice_id,
          agents: [
            { tenant_id: "t1", tenant_name: "Skyline", agent_id: "a1", agent_name: "Front desk", status: "live", use: "live" },
            { tenant_id: "t2", tenant_name: "Sri Clinic", agent_id: "a2", agent_name: "Anjali", status: "paused", use: "ready" },
          ],
        },
      }),
    );

    await screen.findByRole("listitem", { name: "Ravi" });
    expect(within(row("Ravi")).getAllByText("2 agents: 1 live, 1 ready").length).toBeGreaterThan(0);
    expect(within(row("Anjali")).getAllByText("Not in use").length).toBeGreaterThan(0);

    const drawer = await openVoice("Ravi");
    const archive = within(drawer).getByRole("button", { name: /Archive/ }) as HTMLButtonElement;
    expect(archive.disabled).toBe(true);
    expect(
      within(drawer).getByText("2 agents use this voice. Move them to another voice first, then archive it."),
    ).toBeTruthy();
    // Each agent is named with its client, a ready one said as such.
    expect(await within(drawer).findByRole("link", { name: "Anjali" })).toBeTruthy();
    expect(within(drawer).getByText("Ready, not taking calls")).toBeTruthy();
    expect(within(drawer).getByText(/Sri Clinic/)).toBeTruthy();
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  });

  it("generates a preview for a clone and uploads one for a stock voice", async () => {
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [`POST ${OPS_PREVIEW_FETCH_PATH}`]: { voice: { ...CLONE, preview_available: true }, next_step: "Stored." },
      }),
    );

    let drawer = await openVoice("Ravi");
    expect(within(drawer).getByLabelText("Upload a preview")).toBeTruthy();
    fireEvent.click(within(drawer).getByRole("button", { name: "Generate preview" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === OPS_PREVIEW_FETCH_PATH)).toBe(true));
    expect(JSON.parse(calls.find((c) => c.path === OPS_PREVIEW_FETCH_PATH)!.body!)).toEqual({ voice_id: "engine:clone-ravi" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));

    xhrAnswer = { status: 200, body: { voice: { ...STOCK_NO_PREVIEW, preview_available: true }, next_step: "Stored." } };
    drawer = await openVoice("Kavya");
    const clip = new File([new Uint8Array([1, 2])], "kavya.mp3", { type: "audio/mpeg" });
    await act(async () => {
      fireEvent.change(within(drawer).getByLabelText("Upload a preview"), { target: { files: [clip] } });
    });
    await waitFor(() => expect(xhrCalls).toHaveLength(1));
    expect(xhrCalls[0]!.url).toContain("/v1/ops/voices/hosted/preview");
    expect(xhrCalls[0]!.form.get("voice_id")).toBe("engine:kavya");
  });

  it("refuses a preview clip over 2 MB before sending it", async () => {
    renderAdminPage(<VoicesPage />, routes());
    const drawer = await openVoice("Kavya");
    const big = new File([new Uint8Array(2 * 1024 * 1024 + 1)], "big.wav", { type: "audio/wav" });
    fireEvent.change(within(drawer).getByLabelText("Upload a preview"), { target: { files: [big] } });
    expect(await within(drawer).findByText(/over the .* limit/)).toBeTruthy();
    expect(xhrCalls).toHaveLength(0);
  });

  it("sets the name clients see with one PATCH", async () => {
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [`PATCH ${OPS_DISPLAY_NAME_PATH}`]: {
          voice: { ...STUDIO, label: "Meenakshi", display_label: "Meenakshi" },
          next_step: "Clients see this voice as Meenakshi.",
        },
      }),
    );

    const drawer = await openVoice("Meera");
    fireEvent.click(within(drawer).getByRole("button", { name: "Change" }));
    fireEvent.change(within(drawer).getByLabelText("Name clients see"), { target: { value: "Meenakshi" } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === OPS_DISPLAY_NAME_PATH)).toBe(true));
    expect(JSON.parse(calls.find((c) => c.path === OPS_DISPLAY_NAME_PATH)!.body!)).toEqual({
      voice_id: "byok:meera",
      display_label: "Meenakshi",
    });
  });
});

describe("the tags clients filter by (D-1053)", () => {
  it("tags a voice's tone and gender with one PATCH, tones in the server's order", async () => {
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [`PATCH ${OPS_VOICE_TAGS_PATH}`]: {
          voice: { ...STUDIO, tones: ["calm", "warm"], gender_tag: "female" },
          next_step: "Clients can now find this voice by these tags.",
        },
      }),
    );

    const drawer = await openVoice("Meera");
    expect(within(drawer).getByText("Not tagged")).toBeTruthy();
    fireEvent.click(within(drawer).getByRole("button", { name: "Change its tone and gender" }));
    fireEvent.click(within(drawer).getByRole("checkbox", { name: "Warm" }));
    fireEvent.click(within(drawer).getByRole("checkbox", { name: "Calm" }));
    fireEvent.click(within(within(drawer).getByRole("radiogroup", { name: "Gender" })).getByRole("radio", { name: "Female" }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Save tags" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === OPS_VOICE_TAGS_PATH)).toBe(true));
    expect(JSON.parse(calls.find((c) => c.path === OPS_VOICE_TAGS_PATH)!.body!)).toEqual({
      voice_id: "byok:meera",
      tones: ["calm", "warm"],
      gender_tag: "female",
    });
  });
});

describe("a cloned voice of a real person (D-721)", () => {
  it("cannot be switched on until its consent is recorded, and says why", async () => {
    renderAdminPage(<VoicesPage />, routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [PERSON_CLONE] }) }));

    await screen.findByRole("listitem", { name: "Aditya" });
    const toggle = within(row("Aditya")).getByRole("switch") as HTMLInputElement;
    expect(toggle.disabled).toBe(true);
    expect(within(row("Aditya")).getByText("Record the speaker's consent before offering this voice")).toBeTruthy();
    // The client-facing name is the operator's, and the speaker's name is not in the row.
    expect(within(row("Aditya")).queryByText(/Sri/)).toBeNull();
  });

  it("records the consent as a multipart write with the step-up confirmation for that voice", async () => {
    xhrAnswer = {
      status: 200,
      body: {
        voice: {
          ...PERSON_CLONE,
          clone_blocker: null,
          clone_consent: {
            speaker_name: "Test Speaker",
            statement: "I agree.",
            consented_on: "2026-10-10",
            scope: "Calls made by WHYB Voice clients' agents.",
            recorded_by: SUPERADMIN.user_id,
            recorded_by_name: "Ops",
            recorded_at: "2026-10-10T10:00:00Z",
            has_document: true,
          },
        },
        next_step: "The speaker's consent is recorded. The voice can now be offered.",
      },
    };
    renderAdminPage(<VoicesPage />, routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [PERSON_CLONE] }) }));

    const drawer = await openVoice("Aditya");
    const submit = within(drawer).getByRole("button", { name: "Record consent" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(within(drawer).getByLabelText(/Speaker.s full name/), { target: { value: "Test Speaker" } });
    // The date defaults to today in IST; the picker shows it on its trigger.
    const today = istDateStamp();
    expect(within(drawer).getByRole("button", { name: "Date they consented" }).textContent).toContain(
      formatDateShort(today),
    );
    const signed = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d])], "consent.pdf", { type: "application/pdf" });
    await act(async () => {
      fireEvent.change(within(drawer).getByLabelText("Signed consent (optional)"), { target: { files: [signed] } });
    });
    expect(submit.disabled).toBe(false);
    await act(async () => {
      fireEvent.click(submit);
    });

    await waitFor(() => expect(xhrCalls).toHaveLength(1));
    const sent = xhrCalls[0]!;
    expect(sent.url).toContain(OPS_CLONE_CONSENT_PATH);
    expect(sent.headers["X-Confirm-Action"]).toBe("record_voice_consent:byok:sri-clone");
    expect(sent.form.get("speaker_name")).toBe("Test Speaker");
    expect(sent.form.get("consented_on")).toBe(today);
    expect(String(sent.form.get("statement"))).toMatch(/cloned copy of my voice/);
    expect(sent.form.get("document")).toBeInstanceOf(File);
  });

  it("switching an offered voice to cloned opens the consent form instead of a refusal", async () => {
    const offered = voice({ ...PERSON_CLONE, person_clone: false, clone_blocker: null });
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [offered] }) }),
    );

    const drawer = await openVoice("Aditya");
    fireEvent.click(within(drawer).getByRole("switch", { name: /A cloned voice of a real person/ }));
    expect(await within(drawer).findByRole("button", { name: "Record consent" })).toBeTruthy();
    expect(within(drawer).queryByText("Record the speaker's consent before offering this voice")).toBeNull();
    expect(calls.some((c) => c.method === "PATCH" && c.path === OPS_PERSON_CLONE_PATH)).toBe(false);
  });

  it("unmarking asks first, keeps the record, and carries its own step-up confirmation", async () => {
    const consented = voice({
      ...PERSON_CLONE,
      clone_blocker: null,
      clone_consent: {
        speaker_name: "Test Speaker",
        statement: "I agree.",
        consented_on: "2026-10-10",
        scope: "Calls made by WHYB Voice clients' agents.",
        recorded_by: SUPERADMIN.user_id,
        recorded_by_name: "Ops",
        recorded_at: "2026-10-10T10:00:00Z",
        has_document: false,
      },
    });
    const { calls } = renderAdminPage(
      <VoicesPage />,
      routes({
        [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [consented] }),
        [`PATCH ${OPS_PERSON_CLONE_PATH}`]: {
          voice: { ...consented, person_clone: false },
          next_step: "No longer marked as a cloned voice of a real person.",
        },
      }),
    );

    const drawer = await openVoice("Aditya");
    expect(within(drawer).getByText("Test Speaker")).toBeTruthy();
    fireEvent.click(within(drawer).getByRole("switch", { name: /A cloned voice of a real person/ }));
    const dialog = await screen.findByRole("dialog", { name: "Aditya is not a cloned voice?" });
    expect(within(dialog).getByText(/consent record and its signed document are kept/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove the mark" }));

    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === OPS_PERSON_CLONE_PATH)).toBe(true));
    const write = calls.find((c) => c.path === OPS_PERSON_CLONE_PATH)!;
    expect(JSON.parse(write.body!)).toEqual({ voice_id: "byok:sri-clone", person_clone: false });
    expect(write.headers["X-Confirm-Action"]).toBe("set_voice_person_clone:byok:sri-clone");
  });
});

describe("Studio setup", () => {
  it("derives the checklist from the server's booleans, in the order an operator works", () => {
    const steps = studioSteps(STUDIO_OFF);
    expect(steps.map((s) => [s.id, s.done])).toEqual([
      ["key", true],
      ["minute", false],
      ["voice-price", true],
      ["listed", false],
    ]);
  });

  it("makes the next step the primary link, and leaves listing the voices to Refresh", async () => {
    renderAdminPage(<VoicesPage />, routes({ [`GET ${OPS_STUDIO_VOICES_PATH}`]: STUDIO_OFF }));

    expect(await screen.findByText("Not ready")).toBeTruthy();
    expect(screen.getByText("2 of 4 done")).toBeTruthy();
    const studio = within(screen.getByRole("heading", { name: "Studio voices" }).closest("section")!);
    expect(studio.getByRole("link", { name: "Open prices" }).getAttribute("href")).toContain("engine_minute_price");
    expect(screen.queryByRole("button", { name: "List the voices" })).toBeNull();
  });
});

describe("Gnani voices", () => {
  const card = async () => (await screen.findByRole("heading", { name: "Gnani voices" })).closest("section")!;

  it("lists what is missing in order, and has no switch to press until nothing is", async () => {
    renderAdminPage(<VoicesPage />, routes());
    const gnani = within(await card());
    expect(gnani.getByText("Off")).toBeTruthy();
    expect(gnani.getByText("2 of 5 done")).toBeTruthy();
    expect(gnani.getByRole("link", { name: "Open prices" }).getAttribute("href")).toContain("engine_minute_price");
    expect(gnani.getByText(/₹1\.80 per 1,000 characters/)).toBeTruthy();
    expect(gnani.queryByRole("link", { name: "Switch on" })).toBeNull();
  });

  it("opens the switch once ready, and says how many calls are using it while on", async () => {
    const done = { ...GNANI_OFF, ready: true, price_inr_per_kchar: "2.124", voices_on: 2, disclosed: true, missing: [] };
    const off = renderAdminPage(<VoicesPage />, routes({ [OPS_GNANI_VOICES_PATH]: done }));
    const link = within(await card()).getByRole("link", { name: "Switch on" });
    expect(link.getAttribute("href")).toContain("gnani_voices_enabled");
    off.unmount();
    renderAdminPage(<VoicesPage />, routes({ [OPS_GNANI_VOICES_PATH]: { ...done, enabled: true, live_calls: 3 } }));
    const gnani = within(await card());
    expect(gnani.getByText("On")).toBeTruthy();
    expect(gnani.getByText("3 of 18 calls at once in use")).toBeTruthy();
  });

  it("lets named accounts test it before clients are told, picked by name", async () => {
    const ours = "0192f0aa-1111-7000-8000-000000000001";
    const ready = { ...GNANI_OFF, price_inr_per_kchar: "2.124", voices_on: 1, can_test: true };
    const page = renderAdminPage(
      <VoicesPage />,
      routes({
        [OPS_GNANI_VOICES_PATH]: ready,
        "/v1/ops/config": { fields: [TEST_ACCOUNTS_FIELD], sections: [], config_version: 1 },
        "/v1/admin/tenants?sort=name": { total: 1, rows: [{ id: ours, name: "Sri Stores", slug: "sri" }] },
        [`PUT /v1/ops/config/${TEST_ACCOUNTS_FIELD.key}`]: { field: TEST_ACCOUNTS_FIELD, previous: null, recorded: true },
      }),
    );
    const gnani = within(await card());
    expect(gnani.getByText(/Only accounts you own or that agreed/)).toBeTruthy();
    fireEvent.click(gnani.getByRole("button", { name: "Choose accounts" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /Sri Stores/ }));
    fireEvent.change(screen.getByLabelText("Why are you changing it?"), { target: { value: "Hear it" } });
    fireEvent.change(screen.getByLabelText(/Type/), { target: { value: "1 selected" } });
    fireEvent.click(screen.getByRole("button", { name: "Save change" }));
    await waitFor(() => {
      const sent = page.calls.find((call) => call.method === "PUT");
      expect(JSON.parse(sent?.body ?? "{}")).toEqual({ value: ours, reason: "Hear it" });
      expect(sent?.headers["X-Confirm-Action"]).toBe("set_config:gnani_test_tenant_ids");
    });
  });

  it("waits for the steps before testing, and names the agents left on the stand-in", async () => {
    const agent = {
      tenant_id: "t1", tenant_name: "Ravi Motors", agent_id: "a1", agent_name: "Meera", status: "live", use: "live" as const,
    };
    renderAdminPage(<VoicesPage />, routes({ [OPS_GNANI_VOICES_PATH]: { ...GNANI_OFF, agents_to_change: [agent] } }));
    const gnani = within(await card());
    expect(gnani.getByText("Do the steps above first, except telling clients.")).toBeTruthy();
    expect(gnani.getByText("1 agent needs another voice")).toBeTruthy();
    expect(gnani.getByRole("link", { name: "Meera" }).getAttribute("href")).toBe("/admin/tenants/t1/agents");
  });

  it("names the company behind each voice for an operator", () => {
    expect(tierText(voice({ company: "Gnani" })).detail).toBe("Our Gnani key");
    expect(tierText(STUDIO).detail).toBe("Our Cartesia key");
  });
});

describe("the filters, as functions", () => {
  it("narrows by tier and hides archived voices by default", () => {
    const list = [voice(), STUDIO, ARCHIVED];
    expect(applyFilters(list, NO_FILTERS).map((v) => v.label)).toEqual(["Anjali", "Meera"]);
    expect(applyFilters(list, { ...NO_FILTERS, tier: "studio" }).map((v) => v.label)).toEqual(["Meera"]);
    expect(applyFilters(list, { ...NO_FILTERS, state: "any" })).toHaveLength(3);
  });

  it("finds a voice by the provider's id or ours, and nothing for an id the platform did not list", () => {
    const list = [voice(), STUDIO];
    expect(findByVoiceId(list, " meera ")?.label).toBe("Meera");
    expect(findByVoiceId(list, "engine:anjali")?.label).toBe("Anjali");
    expect(findByVoiceId(list, "not-there")).toBeNull();
  });

  it("says an engine voice's tag is an accent and an own-key voice's is its language", () => {
    expect(metaLine(voice())).toBe("Telugu accent");
    expect(metaLine(STUDIO)).toBe("Telugu · Feminine");
  });
});

describe("accessibility", () => {
  it("has no axe violations on the hosted screen", async () => {
    const { container } = renderAdminPage(<VoicesPage />, routes());
    await screen.findByRole("listitem", { name: "Anjali" });
    await screen.findByText("Ready");
    await expectNoA11yViolations(container, "admin/ops/voices/page.tsx (hosted)");
  });

  it("has no axe violations in a voice's detail", async () => {
    renderAdminPage(<VoicesPage />, routes({ [HOSTED_VOICES_PROBE_PATH]: hosted({ voices: [PERSON_CLONE] }) }));
    const drawer = await openVoice("Aditya");
    await expectNoA11yViolations(drawer, "admin/ops/voices/hosted/VoiceDrawer.tsx");
  });
});
