import type { SetupAgent, SetupVoices } from "@/lib/api/engineSetup";
import type { EngineSwitch, SwitchNumbers, SwitchPreview } from "@/lib/api/engineSwitch";

const TENANT = "11111111-1111-4111-8111-111111111111";
const AGENT = "22222222-2222-4222-8222-222222222222";

/** The engine in use down, a paused switch with one agent not moved, one engine ready. */
export const ENGINE_SWITCH: EngineSwitch = {
  selected: "bolna",
  locked_by_environment: false,
  engines: [
    {
      engine: "bolna",
      label: "Bolna",
      selected: true,
      ready: true,
      checks: [],
      agents: 3,
      left_behind: 0,
      held: true,
      held_since: "2026-12-02T10:00:00Z",
    },
    {
      engine: "thinnest",
      label: "ThinnestAI",
      selected: false,
      ready: true,
      checks: [],
      agents: 1,
      left_behind: 2,
      held: false,
      held_since: null,
    },
    {
      engine: "pipecat",
      label: "Our own call loop",
      selected: false,
      ready: false,
      checks: [
        {
          code: "carrier",
          label: "Phone carrier",
          ok: false,
          missing: "Missing the Plivo token.",
          credentials: ["plivo_auth_token"],
          settings: ["carrier", "plivo_auth_id"],
          panel: null,
          model: null,
          gives_address: false,
        },
        {
          code: "callback_address",
          label: "Our address for call results",
          ok: true,
          missing: null,
          credentials: [],
          settings: ["webhook_base_url", "engine_actions_base_url"],
          panel: null,
          model: null,
          gives_address: false,
        },
        {
          code: "voices",
          label: "Clear voices switched on",
          ok: false,
          missing: "No Clear voice is switched on for it.",
          credentials: [],
          settings: [],
          panel: "voices",
          model: null,
          gives_address: false,
        },
      ],
      agents: 0,
      left_behind: 0,
      held: false,
      held_since: null,
    },
  ],
  run: {
    id: "33333333-3333-4333-8333-333333333333",
    from_engine: "thinnest",
    from_label: "ThinnestAI",
    to_engine: "bolna",
    to_label: "Bolna",
    status: "paused",
    total: 4,
    moved: 3,
    failures: [
      {
        tenant_id: TENANT,
        agent_id: AGENT,
        agent: "Front desk",
        client: "Asha Stores",
        code: "engine_has_no_voice_for_agent",
        detail: "None of the voices on offer can speak this agent's language right now.",
        at: "2026-12-02T10:05:00Z",
        trying: false,
      },
    ],
    created_at: "2026-12-02T09:55:00Z",
    updated_at: "2026-12-02T10:05:00Z",
    finished_at: null,
  },
};

export const SWITCH_PREVIEW: SwitchPreview = {
  to: "thinnest",
  to_label: "ThinnestAI",
  agents: [
    {
      tenant_id: TENANT,
      client: "Asha Stores",
      agent_id: AGENT,
      agent: "Front desk",
      lines: 1,
      campaigns: 0,
      voice: "Kavitha",
      new_voice: "Meera",
      new_voice_language: null,
      language: null,
      blocked: null,
    },
  ],
  agents_total: 1,
  numbers: [
    {
      number_id: "44444444-4444-4444-8444-444444444444",
      tenant_id: TENANT,
      client: "Asha Stores",
      e164: "+918012345678",
      held_by: "Bolna",
      answered_by: "Front desk",
      calls_for: "Diwali reminders",
    },
  ],
  numbers_total: 1,
  calls_running: 2,
  trial_number_left: "+918012300000",
};

export const SETUP_VOICES: SetupVoices = {
  voices: [
    {
      voice_id: "engine:sarvam-v4-kavitha",
      label: "Kavitha",
      gender: "female",
      language: "te-IN",
      offered: false,
    },
    { voice_id: "engine:sarvam-v3-priya", label: "Priya", gender: "female", language: null, offered: false },
  ],
  languages: [
    { tag: "te-IN", name: "Telugu" },
    { tag: "hi-IN", name: "Hindi" },
  ],
  offered: 0,
  samples: true,
};

export const SETUP_AGENTS: { agents: SetupAgent[] } = {
  agents: [{ tenant_id: TENANT, client: "Asha Stores", agent_id: AGENT, agent: "Front desk" }],
};

/** What the switch left behind: the client's number another engine holds. */
export const SWITCH_NUMBERS: SwitchNumbers = { numbers: SWITCH_PREVIEW.numbers, total: 1 };
