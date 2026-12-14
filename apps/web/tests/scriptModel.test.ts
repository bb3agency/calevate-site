import { describe, expect, it } from "vitest";

import {
  addSection,
  removeSection,
  sectionDetail,
  sectionReadable,
  sectionsOf,
  updateSection,
  validate,
  chars,
} from "@/app/c/[slug]/agents/[agentId]/script/scriptModel";
import {
  applyChanges,
  diffScripts,
  keptAtFirstWithin,
} from "@/app/c/[slug]/agents/[agentId]/script/scriptDiff";
import { EMPTY_SCRIPT, type CallScript, type ConversationStage } from "@/lib/api/script";

/**
 * Every editor of a script's steps reads and writes `script.stages`: every edit is a new
 * array, and what the server would refuse is caught before a save sends it.
 */

function stage(id: string, name: string, extra: Partial<ConversationStage> = {}): ConversationStage {
  return { id, name, mode: "guide", instruction: `Do ${name}`, sounds_like: "", branches: [], otherwise: "", collect: [], position: null, ...extra };
}

function script(...stages: ConversationStage[]): CallScript {
  return { ...EMPTY_SCRIPT, stages };
}

const ids = (s: CallScript) => sectionsOf(s).map((x) => x.id);

describe("editing the steps", () => {
  const base = script(stage("greet", "Greet"), stage("need", "Find the need"), stage("close", "Close"));

  it("removes every way into a deleted section, so nothing points nowhere", () => {
    const wired = updateSection(updateSection(base, "greet", { otherwise: "close" }), "need", {
      branches: [{ when: "busy", target: "close" }, { when: "ready", target: "greet" }],
    });
    const after = removeSection(wired, "close");
    expect(ids(after)).toEqual(["greet", "need"]);
    expect(sectionsOf(after)[0].otherwise).toBe("");
    expect(sectionsOf(after)[1].branches).toEqual([{ when: "ready", target: "greet" }]);
    expect(validate(after)).toEqual([]);
  });

  it("gives a new section an id the server accepts and a name nobody else has", () => {
    const one = addSection(script(stage("section-1", "Section 1")));
    expect(one.id).toMatch(/^[a-z0-9][a-z0-9_-]{0,39}$/);
    const names = sectionsOf(one.script).map((s) => s.name);
    expect(new Set(names).size).toBe(names.length);
  });
});

describe("what the server would refuse, caught first", () => {
  it("names an unknown target, a duplicate name and an empty section", () => {
    const bad = script(
      stage("a", "Greet", { branches: [{ when: "x", target: "gone" }] }),
      stage("b", "greet"),
      stage("c", "", { instruction: "  " }),
    );
    const messages = validate(bad).map((i) => `${i.section}:${i.field}`);
    expect(messages).toContain("a:branch-0");
    expect(messages).toContain("b:name");
    expect(messages).toContain("c:name");
    expect(messages).toContain("c:instruction");
  });

  it("counts the instruction and the sounds-like line together, as the server does", () => {
    const s = stage("a", "A", { mode: "say", instruction: 'Hello  "friend"', sounds_like: "నమస్కారం" });
    expect(sectionDetail({ mode: s.mode!, instruction: s.instruction, sounds_like: s.sounds_like! })).toBe(
      "Say: \"Hello 'friend'\" It sounds like: \"నమస్కారం\"",
    );
    // With small steps the line is offered for its tone only (`call_script.SOUNDS_LIKE_TONE_LEAD`).
    expect(
      sectionDetail({ mode: "guide", instruction: "Help", sounds_like: "x", procedure: [{}] }).startsWith(
        'Help Its tone only: "x"',
      ),
    ).toBe(true);
    const long = script(stage("a", "A", { instruction: "x".repeat(590), sounds_like: "y".repeat(20) }));
    expect(validate(long).some((i) => i.field === "instruction" && i.message.includes("too long"))).toBe(true);
    expect(chars("👋")).toBe(1);
  });

  it("refuses more than twelve sections and more than six ways out", () => {
    const many = script(...Array.from({ length: 13 }, (_, i) => stage(`s${i}`, `S${i}`)));
    expect(validate(many).find((i) => i.field === "sections")?.message).toBe("At most 12 steps. Join two to make room.");
    const branches = Array.from({ length: 7 }, (_, i) => ({ when: `w${i}`, target: "end" }));
    expect(validate(script(stage("a", "A", { branches }))).some((i) => i.field === "branches")).toBe(true);
  });

  it("does not check the sections of a hand-written script", () => {
    expect(validate({ ...EMPTY_SCRIPT, raw_override: "anything" })).toEqual([]);
  });
});

describe("AI proposals, kept part by part", () => {
  const current = script(stage("greet", "Greet"), stage("price", "Price"));

  it("lists each change and applies only the kept ones", () => {
    const proposal: CallScript = {
      ...current,
      opening_line: "Namaskaram",
      stages: [
        stage("greet", "Greet", { instruction: "Greet warmly" }),
        stage("new-1", "Delivery", { branches: [{ when: "far", target: "end" }] }),
      ],
    };
    const changes = diffScripts(current, proposal);
    expect(changes.map((c) => c.id).sort()).toEqual(["add:new-1", "change:greet", "part:opening_line", "remove:price"]);

    const kept = applyChanges(current, proposal, new Set(["change:greet", "add:new-1"]));
    expect(kept.opening_line).toBe("");
    expect(ids(kept)).toEqual(["greet", "new-1", "price"]);
    expect(sectionsOf(kept)[0].instruction).toBe("Greet warmly");
    expect(validate(kept)).toEqual([]);
  });

  it("offers quick facts from a new file as their own row (D-923)", () => {
    const facts = [{ question: "Site visits?", answer: "Daily, ten to six." }];
    const proposal: CallScript = { ...current, faqs: facts };
    const changes = diffScripts(current, proposal);
    expect(changes.map((c) => c.id)).toEqual(["part:faqs"]);
    expect(changes[0]).toMatchObject({ label: "Quick facts", after: "Site visits? → Daily, ten to six." });
    expect(applyChanges(current, proposal, new Set(["part:faqs"])).faqs).toEqual(facts);
    expect(applyChanges(current, proposal, new Set()).faqs).toEqual([]);
  });

  it("offers Pip's step outcomes as their own row and keeps them only when ticked (23 Nov 2026)", () => {
    const outcomes = [{ step: 1, outcome: "They say the app is open." }];
    const proposal: CallScript = { ...current, step_outcomes: outcomes };
    const changes = diffScripts(current, proposal);
    expect(changes.map((c) => c.id)).toEqual(["part:step_outcomes"]);
    expect(changes[0]).toMatchObject({ after: "Step 1: They say the app is open." });
    expect(applyChanges(current, proposal, new Set(["part:step_outcomes"])).step_outcomes).toEqual(outcomes);
    expect(applyChanges(current, proposal, new Set()).step_outcomes).toBeUndefined();
  });

  it("drops an outcome the owner emptied in the review rather than sending a blank one", () => {
    const proposal = { ...current, step_outcomes: [{ step: 1, outcome: "They said yes." }] };
    const emptied = { ...current, step_outcomes: [{ step: 1, outcome: "" }] };
    expect(applyChanges(current, proposal, new Set(["part:step_outcomes"]), emptied).step_outcomes).toEqual([]);
  });

  it("keeps an AI example flagged unread until the owner says they read it", () => {
    const example = [{ speaker: "agent" as const, text: "Hello." }];
    const proposal: CallScript = { ...current, example_exchange: example, example_needs_review: true };
    const kept = new Set(["part:example_exchange"]);
    expect(applyChanges(current, proposal, kept).example_needs_review).toBe(true);
    const read = { ...proposal, example_needs_review: false };
    expect(applyChanges(current, proposal, kept, read).example_needs_review).toBe(false);
  });

  it("starts a rewrite that replaces steps with its removals ticked when the new ones alone would not fit", () => {
    const old = script(...Array.from({ length: 12 }, (_, i) => stage(`o${i}`, `Old ${i}`)));
    const rewrite = script(...Array.from({ length: 12 }, (_, i) => stage(`n${i}`, `New ${i}`)));
    const changes = diffScripts(old, rewrite);
    const first = keptAtFirstWithin(old, rewrite, changes, 12);
    expect(changes.every((c) => first.has(c.id))).toBe(true);
    expect(sectionsOf(applyChanges(old, rewrite, first))).toHaveLength(12);
    // One that fits keeps the owner's steps until they tick the removal (A-04).
    const small = keptAtFirstWithin(current, script(stage("greet", "Greet")), diffScripts(current, script(stage("greet", "Greet"))), 12);
    expect(small.has("remove:price")).toBe(false);
  });

  it("drops a kept way out that points at a discarded addition", () => {
    const proposal = script(stage("greet", "Greet", { branches: [{ when: "ready", target: "pay" }] }), stage("price", "Price"), stage("pay", "Pay"));
    const kept = applyChanges(current, proposal, new Set(["change:greet"]));
    expect(sectionsOf(kept)[0].branches).toEqual([]);
  });

  it("matches a section by name when the AI gave it a new id", () => {
    const proposal = script(stage("x1", "Greet"), stage("x2", "Price", { instruction: "Say the price" }));
    expect(diffScripts(current, proposal).map((c) => c.id)).toEqual(["change:price"]);
  });

  it("applies the owner's rewording of a suggestion without changing which change it is", () => {
    // The AI re-minted the id, so the section is matched by name; renaming it in the review
    // must not turn the change into an addition and a removal.
    const proposal = script(stage("greet", "Greet"), stage("x2", "Price", { instruction: "Say the price" }));
    const edited = updateSection(proposal, "x2", { name: "Prices", instruction: "Say the price slowly" });
    const kept = applyChanges(current, proposal, new Set(["change:price"]), edited);
    expect(ids(kept)).toEqual(["greet", "price"]);
    expect(sectionsOf(kept)[1]).toMatchObject({ name: "Prices", instruction: "Say the price slowly" });
  });

  it("offers a step whose answers or own line alone changed, in words, and keeps them", () => {
    const was = stage("price", "Price", {
      mode: "say",
      step: 2,
      scripts: { "te-IN": "Old line." },
      qa: [{ question: "How much?", answer: "Ask the team." }],
    });
    const now = { ...was, qa: [{ question: "How much?", answer: "It starts at 500.", translations: { "te-IN": { question: "Entha?", answer: "500 nunchi." } } }] };
    expect(diffScripts(script(was), script(now)).map((c) => c.id)).toEqual(["change:price"]);
    expect(sectionsOf(applyChanges(script(was), script(now), new Set(["change:price"])))[0].qa).toEqual(now.qa);
    expect(diffScripts(script(was), script({ ...was, scripts: { "te-IN": "New line." } }))).toHaveLength(1);
    expect(diffScripts(script(was), script({ ...was, scripts: { "te-IN": " Old  line. " } }))).toEqual([]);

    const read = sectionReadable(sectionsOf(script(now))[0]);
    expect(read).toContain('Says word for word in Telugu: "Old line."');
    expect(read).toContain('If they say "How much?": "It starts at 500."');
    expect(read).toContain('In Telugu: "Entha?" → "500 nunchi."');
    // The compiled outline points at a block of the prompt; an owner is shown the words.
    expect(read).not.toContain("[SCENARIO SCRIPTS]");
    expect(read).not.toContain("Say:");
    const toned = sectionReadable(sectionsOf(script(stage("a", "A", { scripts: { "en-IN": "Hi." } })))[0]);
    expect(toned).toContain('Says in English: "Hi."');
  });

});

describe("an owner reads steps, never sections", () => {
  it("names a new step and every refusal in steps", () => {
    expect(sectionsOf(addSection(script(stage("greet", "Greet"))).script)[1].name).toBe("Step 2");
    const messages = validate(script(stage("a", ""), stage("b", "B", { otherwise: "gone" }))).map((i) => i.message);
    expect(messages.join(" ")).not.toMatch(/section/i);
    expect(messages).toContain("Give this step a name.");
    expect(messages).toContain("This goes to a step that is not there any more.");
  });
});
