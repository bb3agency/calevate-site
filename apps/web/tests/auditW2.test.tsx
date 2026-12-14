import { createEvent, fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import KnowledgePage from "@/app/c/[slug]/knowledge/page";

import { businessProfileFixture } from "./businessProfileFixture";
import { renderClientPage } from "./harness";

/**
 * Frontend audit lane W2 (8 Nov 2026): the knowledge screens.
 */

const OWNER = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["agents:read", "agents:write", "calls:read", "kb:write", "org:read"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

const KNOWLEDGE_READS = {
  "/v1/me": OWNER,
  "/v1/agents": [],
  "/v1/kb/notes": { notes: [] },
  "/v1/kb/uploads": [],
  "/v1/kb/staff-curation": { staff_may_curate_knowledge: false },
  "/v1/kb/knows": { facts: [], facts_state: "none", items: [], pinned_not_yet_on: [] },
  "/v1/teach/questions": { items: [], open_count: 0 },
  "/v1/kb/teach/open": { teaching: null },
  "/v1/business-profile": businessProfileFixture({ services: [], faqs: [] }),
};

describe("the teach box review", () => {
  it("closes an edited item on Done, as a pointer press reaches it", async () => {
    await renderClientPage(<KnowledgePage />, {
      ...KNOWLEDGE_READS,
      "/v1/kb/teach/open": {
        teaching: {
          id: "teach-1",
          status: "ready",
          input_kind: "text",
          words: "We open at 9.",
          items: [{ kind: "fact", text: "We open at 9.", pinned: false }],
          agent_id: null,
          gap_id: null,
          note: null,
          error_code: null,
          created_at: "2026-11-08T10:00:00Z",
        },
      },
    });
    const list = await screen.findByRole("list", { name: "Check what we found" });
    fireEvent.click(within(list).getByRole("button", { name: "Edit" }));
    const box = within(list).getByRole("textbox", { name: "Edit" });
    box.focus();
    const done = within(list).getByRole("button", { name: "Done" });
    // A browser's mousedown moves focus off the box (its default action) before the click.
    const press = createEvent.mouseDown(done);
    fireEvent(done, press);
    if (!press.defaultPrevented) fireEvent.blur(box);
    fireEvent.click(within(list).getByRole("button", { name: /^(Done|Edit)$/ }));
    expect(within(list).queryByRole("textbox", { name: "Edit" })).toBeNull();
    expect(within(list).getByRole("button", { name: "Edit" })).toBeTruthy();
  });
});
