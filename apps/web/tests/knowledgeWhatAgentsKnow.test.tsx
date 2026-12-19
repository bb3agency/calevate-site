import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import KnowledgePage from "@/app/c/[slug]/knowledge/page";
import { knowledgeTally } from "@/app/c/[slug]/knowledge/WhatItKnows";
import type { Me } from "@/lib/api/client";
import type { KbChunk, KbUpload } from "@/lib/api/kb";

import { businessProfileFixture } from "./businessProfileFixture";
import { problem, renderClientPage, type Routes } from "./harness";

/**
 * THE PAGE SHOWS WHAT THE AGENTS KNOW, NOT ONLY WHAT WAS SENT (founder, 6 Nov 2026). A guide
 * that taught the agents a dozen things used to read as one row with a size; the hours,
 * addresses and team every agent is told were not on the page at all; and each agent's own
 * script had no pointer from it.
 */

const ME: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["agents:read", "kb:write", "org:manage"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

const GUIDE: KbUpload = {
  id: "u1",
  source_id: "s1",
  facts_count: 2,
  name: "Voice agent guide.md",
  source_kind: "txt",
  ingest_status: "processed",
  ingest_detail: null,
  review_state: "approved",
  is_live: true,
  version: 1,
  filename: "guide.md",
  byte_size: 21_000,
  source_url: null,
  text_provenance: "parsed",
  change_detected_at: null,
  read_state: null,
  read_detail: null,
  page_count: null,
  reaches_agents: true,
  call_instructions: [
    { section: "How the agent should speak", text: "Say who you are." },
    { section: null, text: "Ask whether now is a good time." },
  ],
};

const CHUNKS: KbChunk[] = [
  {
    idx: 0,
    content: "Installing on Android:\nOpen the Play Store and search for the app.",
    chars: 60,
    section: "Installing on Android",
    body: "Open the Play Store and search for the app.",
    gloss: null,
    gloss_model: null,
  },
  {
    idx: 1,
    content: "Opening hours:\nWe help farmers from 9 to 6.",
    chars: 40,
    section: "Opening hours",
    body: "We help farmers from 9 to 6.",
    gloss: null,
    gloss_model: null,
  },
];

async function renderKnowledge(over: Routes = {}) {
  return await renderClientPage(<KnowledgePage />, {
    "/v1/me": ME,
    "/v1/kb/notes": { notes: [] },
    "/v1/kb/uploads": [GUIDE],
    "/v1/kb/uploads/u1": GUIDE,
    "/v1/kb/sources/s1/preview": CHUNKS,
    "/v1/teach/questions": { items: [], open_count: 0 },
    "/v1/kb/staff-curation": { staff_may_curate_knowledge: false },
    "/v1/kb/knows": { facts: [], facts_state: "none", items: [], pinned_not_yet_on: [] },
    "/v1/kb/teach/open": { teaching: null },
    "/v1/business-profile": businessProfileFixture({
      services: [],
      faqs: [],
      staff: [{ name: "Ravi", role: "Support", pronunciation: null }],
    }),
    "/v1/agents": [],
    ...over,
  });
}

describe("what a file taught the agents", () => {
  it("counts what was read out of it, and opens it under its own headings", async () => {
    await renderKnowledge();
    expect(await screen.findByText("2 things learned · 2 call instructions")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Show what it learned" }));
    const learned = await screen.findByRole("list", { name: "What it learned" });
    expect(within(learned).getByText("Installing on Android")).toBeTruthy();
    expect(within(learned).getByText("Open the Play Store and search for the app.")).toBeTruthy();
    // The heading is printed once, as a heading, not again at the top of the text.
    expect(within(learned).getAllByText(/Installing on Android/)).toHaveLength(1);
  });

  it("shows the call instructions in place, and points to where the file is picked", async () => {
    await renderKnowledge();
    fireEvent.click(await screen.findByRole("button", { name: "Show call instructions" }));
    const list = screen.getByRole("list", { name: "Call instructions in Voice agent guide.md" });
    expect(within(list).getByText("Say who you are.")).toBeTruthy();
    const where = screen.getByText("Pick this file on an Inbound line or campaign to use them.").parentElement!;
    expect(within(where).getByRole("link", { name: "Open Inbound" })).toBeTruthy();
    expect(within(where).getByRole("link", { name: "Open Campaigns" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Use in call scripts" })).toBeNull();
  });
});

describe("the count at the top", () => {
  it("adds up every source the agents use, and jumps to each", async () => {
    await renderKnowledge();
    // Hours (one line), one address, one team member, and two things from the file.
    expect(await screen.findByText("5 things your agents know")).toBeTruthy();
    const where = screen.getByRole("list", { name: "Where it came from" });
    expect(within(where).getByRole("link", { name: "3 from business details" }).getAttribute("href")).toBe(
      "#knows-business",
    );
    expect(within(where).getByRole("link", { name: "2 from 1 file" })).toBeTruthy();
  });

  it("counts nothing from a file the agents do not use yet", () => {
    const waiting = { ...GUIDE, is_live: false, review_state: "pending_approval" };
    const tally = knowledgeTally({ pinned: 0, facts: 0, profile: undefined, files: [waiting], links: [], notes: 0 });
    expect(tally.total).toBe(0);
    expect(tally.files).toBe(0);
  });
});

describe("what the business details tell every agent", () => {
  it("lists hours, addresses and the team, not only offers and questions", async () => {
    await renderKnowledge();
    expect(await screen.findByText("About your business")).toBeTruthy();
    expect(screen.getByText("Monday 09:00–18:00")).toBeTruthy();
    expect(screen.getByText("1 Test Road, Hyderabad")).toBeTruthy();
    expect(screen.getByText("Ravi")).toBeTruthy();
  });
});

describe("what one job knows alone", () => {
  it("opens the two places scripts are written: Inbound and Campaigns", async () => {
    await renderKnowledge();
    const places = await screen.findByRole("list", { name: "Where scripts are written" });
    expect(within(places).getByRole("link", { name: "Open Inbound" }).getAttribute("href")).toBe("/c/acme/inbound");
    expect(within(places).getByRole("link", { name: "Open Campaigns" }).getAttribute("href")).toBe("/c/acme/campaigns");
  });
});

describe("the owner's rules among the pinned facts", () => {
  it("labels a pinned Never line a rule and leaves a fact as it is (W3.17)", async () => {
    const fact = { question: null, pinned: true, origin: "quick_fact", created_at: "2026-11-28T10:00:00Z" };
    await renderKnowledge({
      "/v1/kb/knows": {
        facts: [
          { ...fact, id: "f1", text: "Never promise a time for a call back.", is_rule: true },
          { ...fact, id: "f2", text: "We open at 9am.", is_rule: false },
        ],
        facts_state: "live",
        items: [],
        pinned_not_yet_on: [],
      },
    });
    const pinned = await screen.findByRole("list", { name: "Pinned facts" });
    const rows = within(pinned).getAllByRole("listitem");
    expect(within(rows[0]).getByText("Rule")).toBeTruthy();
    expect(within(rows[1]).queryByText("Rule")).toBeNull();
  });
});

const PIP_OFF = {
  status: "required",
  version: "1",
  text: "When Pip is on...",
  text_sha256: "x",
  can_accept: true,
  can_withdraw: false,
  accepted_at: null,
  withdrawn_at: null,
};

describe("what Pip being off leaves an agent unable to find", () => {
  it("says so in one line, with the button that changes it", async () => {
    await renderKnowledge({ "/v1/copilot/consent": PIP_OFF });
    expect(await screen.findByText(/agents also find answers by meaning/)).toBeTruthy();
    const turnOn = screen.getByRole("link", { name: "Turn on Pip" });
    expect(turnOn.getAttribute("href")).toMatch(/\/assistant$/);
  });

  it("names who can, for someone who cannot", async () => {
    await renderKnowledge({ "/v1/copilot/consent": { ...PIP_OFF, can_accept: false } });
    expect(await screen.findByText(/The account owner can turn it on/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Turn on Pip" })).toBeNull();
  });

  it("says so when whether Pip is on could not be read", async () => {
    await renderKnowledge({ "/v1/copilot/consent": problem(500) });
    expect(await screen.findByText(/We could not check whether Pip is on/)).toBeTruthy();
    expect(screen.queryByText(/agents also find answers by meaning/)).toBeNull();
  });

  it("says nothing once Pip is on", async () => {
    await renderKnowledge({ "/v1/copilot/consent": { ...PIP_OFF, status: "accepted" } });
    await screen.findByText("5 things your agents know");
    expect(screen.queryByText(/agents also find answers by meaning/)).toBeNull();
  });
});

describe("a removed price an owner's own script still says", () => {
  it("names each script with a button to open it, until it is dismissed", async () => {
    await renderKnowledge({
      "DELETE /v1/kb/uploads/u1": {
        still_in_scripts: [{ kind: "inbound_line", id: "line-1", name: "Front desk" }],
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "More actions for Voice agent guide.md" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Remove" }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove it" }));
    expect(await screen.findByText(/One script still says/)).toBeTruthy();
    expect(screen.getByText("Front desk")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open script" }).getAttribute("href")).toMatch(
      /\/inbound\/line-1$/,
    );
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByText("Front desk")).toBeNull());
  });
});
