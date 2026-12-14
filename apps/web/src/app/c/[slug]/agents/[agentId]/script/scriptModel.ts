import type { CallScript, ConversationStage, ScriptContext } from "@/lib/api/script";
import { languageName } from "@/lib/languageNames";

import { exampleProblems } from "./stepExamples";

/**
 * THE ONE MODEL behind every editor of a script's steps: the parts editor, a Pip draft's
 * review and, through `campaigns/scenarioModel`, the campaign's call flow.
 *
 * They read and write `script.stages` and nothing else: the call order is the array order, a
 * branch is `{when, target}` on the stage it leaves, and `otherwise` empty means "the next
 * section in order". So there is no second structure to keep in step.
 *
 * Every function here is pure: a script in, a script out. The limits mirror
 * `calevate_shared.call_script` (the server refuses a draft that breaks them, so the
 * builder holds the autosave and says why instead of sending a save that would bounce).
 */

export const END = "end";
export const HAND_OVER = "hand_over";
export const CALL_BACK = "call_back";
export const SPECIAL_TARGETS = [END, HAND_OVER, CALL_BACK] as const;

/** Server limit on `outbound_purpose` (`call_script.py`). */
export const OUTBOUND_PURPOSE_MAX = 300;

export interface Limits {
  maxSections: number;
  nameMax: number;
  detailMax: number;
  soundsLikeMax: number;
  maxBranches: number;
  maxCollect: number;
  /** A step's small steps (D-908): how many, and each one's two texts. */
  maxProcedureSteps: number;
  procedureStepMax: number;
  procedureWaitMax: number;
}

/** The server's numbers when the read carries none (`call_script.py`). */
export const DEFAULT_LIMITS: Limits = {
  maxSections: 12,
  nameMax: 80,
  detailMax: 600,
  soundsLikeMax: 200,
  maxBranches: 6,
  maxCollect: 10,
  maxProcedureSteps: 15,
  procedureStepMax: 200,
  procedureWaitMax: 120,
};

export function limitsFrom(context: ScriptContext | null): Limits {
  const l = context?.limits;
  if (!l) return DEFAULT_LIMITS;
  return {
    maxSections: l.max_sections,
    nameMax: l.section_title_max,
    detailMax: l.section_detail_max,
    soundsLikeMax: l.sounds_like_max,
    maxBranches: l.max_branches,
    maxCollect: l.max_collect,
    maxProcedureSteps: l.max_procedure_steps,
    procedureStepMax: l.procedure_step_max,
    procedureWaitMax: l.procedure_wait_max,
  };
}

/** A stage with every optional field filled, so views never branch on `undefined`. */
export type Section = Required<Omit<ConversationStage, "position" | "otherwise_via" | "step" | "scripts" | "qa" | "coaching" | "examples">> &
  Pick<ConversationStage, "step" | "scripts" | "qa" | "coaching" | "examples"> & {
  position: { x: number; y: number } | null;
  /** The bend of the arrow to `otherwise` (or the next step), dragged on the canvas. */
  otherwise_via?: { x: number; y: number } | null;
};

export function asSection(stage: ConversationStage): Section {
  return {
    id: stage.id,
    name: stage.name,
    mode: stage.mode ?? "guide",
    instruction: stage.instruction,
    sounds_like: stage.sounds_like ?? "",
    branches: stage.branches ?? [],
    otherwise: stage.otherwise ?? "",
    collect: stage.collect ?? [],
    procedure: (stage.procedure ?? []).map((step) => ({
      action: step.action,
      wait_for: step.wait_for,
    })),
    position: stage.position ?? null,
    otherwise_via: stage.otherwise_via ?? null,
    step: stage.step ?? null,
    scripts: stage.scripts ?? {},
    qa: stage.qa ?? [],
    coaching: stage.coaching ?? [],
    ...(stage.examples ? { examples: stage.examples } : {}),
  };
}

export function sectionsOf(script: CallScript): Section[] {
  return (script.stages ?? []).map(asSection);
}

function withSections(script: CallScript, sections: Section[]): CallScript {
  return { ...script, stages: sections };
}

// --- reading the graph ------------------------------------------------------------------

/** Python's `len`: code points, so a counter agrees with the server on any script. */
export function chars(text: string): number {
  return [...text].length;
}

const collapse = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");
const quote = (text: string) => `"${collapse(text).replace(/"/g, "'")}"`;

/** The section's text exactly as the server builds it (`_stage_detail`), for the 600 count.
 * A step with small steps ends with the server's pointer to them (`procedure_pointer`), which
 * counts against the 600 too. */
export function sectionDetail(
  section: Pick<Section, "mode" | "instruction" | "sounds_like"> & {
    name?: string;
    step?: number | null;
    procedure?: readonly unknown[];
    scripts?: Record<string, string>;
    qa?: readonly unknown[];
    coaching?: readonly unknown[];
  },
): string {
  const text = collapse(section.instruction);
  let detail = saysInstruction(section) ? `Say: ${quote(text)}` : text;
  if (saysScenarioLine(section)) detail += ` ${SAY_EXACT_STEP}`;
  // `call_script.SOUNDS_LIKE_TONE_LEAD` for a section with small steps, else `SOUNDS_LIKE_LEAD`.
  const lead = section.procedure?.length ? "Its tone only:" : "It sounds like:";
  if (section.sounds_like.trim()) detail += ` ${lead} ${quote(section.sounds_like)}`;
  if (section.procedure?.length) detail += ` ${procedurePointer(section.name ?? "")}`;
  if (scripted(section) || section.qa?.length) detail += ` ${scenarioPointer(section.name ?? "")}`;
  return detail;
}

/** `call_script.SAY_EXACT_STEP` (D-1035). */
export const SAY_EXACT_STEP = "Say its line exactly as written, word for word.";

const scripted = (section: { scripts?: Record<string, string> }) =>
  Object.values(section.scripts ?? {}).some((t) => t.trim());

/** `call_script.says_scenario_line`: a "say" scenario with a line to say word for word. */
export function saysScenarioLine(section: { mode?: string; scripts?: Record<string, string> }): boolean {
  return section.mode === "say" && scripted(section);
}

/** `call_script.says_instruction`: a "say" section from before scenarios, whose instruction
 * is the spoken line. */
export function saysInstruction(section: {
  mode?: string;
  step?: number | null;
  scripts?: Record<string, string>;
}): boolean {
  return section.mode === "say" && section.step == null && !scripted(section);
}

/** `call_script.SCENARIO_POINTER` as the server fills it. */
export function scenarioPointer(name: string): string {
  return `Its script and answers are under ${quote(name)} in [SCENARIO SCRIPTS].`;
}

/** `call_script.PROCEDURE_POINTER` as the server fills it. */
export function procedurePointer(name: string): string {
  return `Then go through its steps under ${quote(name)} in [STEP BY STEP], one at a time.`;
}

/**
 * A step as an owner reads it in a review: its text, its small steps numbered, then the line
 * it says in each language and what it answers. Those are written out here in place of the
 * compiled outline's pointer to them, which names a block of the prompt no owner sees.
 */
export function sectionReadable(section: Section): string {
  const said = Object.entries(section.scripts ?? {}).filter(([, line]) => line.trim());
  const lines = [
    sectionDetail({
      ...section,
      procedure: [],
      qa: [],
      scripts: {},
      // A step with a line of its own never says its instruction (`says_instruction`).
      mode: said.length > 0 ? "guide" : section.mode,
    }),
  ];
  section.procedure.forEach((p, i) =>
    lines.push(`${i + 1}. ${collapse(p.action)}${p.wait_for.trim() ? ` (wait for: ${collapse(p.wait_for)})` : ""}`),
  );
  const exactly = section.mode === "say" ? " word for word" : "";
  for (const [tag, line] of said) lines.push(`Says${exactly} in ${languageName(tag)}: ${quote(line)}`);
  for (const row of section.qa ?? []) {
    lines.push(`If they say ${quote(row.question)}: ${quote(row.answer)}`);
    for (const [tag, its] of Object.entries(row.translations ?? {})) {
      const pair = [its.question ?? "", its.answer ?? ""].filter((words) => words.trim());
      if (pair.length > 0) lines.push(`In ${languageName(tag)}: ${pair.map(quote).join(" → ")}`);
    }
  }
  return lines.join("\n");
}

// --- writing the graph ------------------------------------------------------------------

/** A short id the server accepts (`^[a-z0-9][a-z0-9_-]{0,39}$`), unique in the script. */
export function newSectionId(sections: Section[], name = ""): string {
  const slug =
    name
      .toLowerCase()
      .normalize("NFKD")
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 30) || "section";
  const taken = new Set(sections.map((s) => s.id));
  if (!taken.has(slug) && /^[a-z0-9]/.test(slug)) return slug;
  for (let n = 2; ; n += 1) {
    const id = `${/^[a-z0-9]/.test(slug) ? slug : "section"}-${n}`;
    if (!taken.has(id)) return id;
  }
}

export function addSection(
  script: CallScript,
  init: Partial<Section> = {},
  at?: number,
): { script: CallScript; id: string } {
  const sections = sectionsOf(script);
  const taken = new Set(sections.map((s) => s.name.trim().toLowerCase()));
  let n = sections.length + 1;
  while (taken.has(`step ${n}`)) n += 1;
  const name = init.name ?? `Step ${n}`;
  const id = newSectionId(sections, name);
  const section: Section = {
    id,
    name,
    mode: "guide",
    instruction: "",
    sounds_like: "",
    branches: [],
    otherwise: "",
    collect: [],
    procedure: [],
    position: null,
    ...init,
  };
  const next = [...sections];
  next.splice(at ?? next.length, 0, { ...section, id });
  return { script: withSections(script, next), id };
}

export function updateSection(script: CallScript, id: string, patch: Partial<Section>): CallScript {
  return withSections(
    script,
    sectionsOf(script).map((s) => (s.id === id ? { ...s, ...patch, id: s.id } : s)),
  );
}

/**
 * Remove a section, and every way out that pointed at it, so the script never names a
 * section that is not there (the server refuses that with a 422).
 */
export function removeSection(script: CallScript, id: string): CallScript {
  const kept = sectionsOf(script)
    .filter((s) => s.id !== id)
    .map((s) => ({
      ...s,
      otherwise: s.otherwise === id ? "" : s.otherwise,
      branches: s.branches.filter((b) => b.target !== id),
    }));
  return withSections(script, kept);
}

/**
 * The script with each emptied "done when" left out. A blank one is no outcome, and the
 * server refuses to store it (`StepOutcome.outcome`, at least one letter).
 */
export function withoutBlankOutcomes(script: CallScript): CallScript {
  const held = script.step_outcomes;
  if (!held?.some((o) => !o.outcome.trim())) return script;
  return { ...script, step_outcomes: held.filter((o) => o.outcome.trim()) };
}

// --- validation -------------------------------------------------------------------------

export interface Issue {
  /** The section it belongs to, or null for the whole script. */
  section: string | null;
  /** Which input it belongs to, for `aria-invalid` and the message under it. */
  field: string;
  message: string;
}

/**
 * Everything the server would refuse, in words an owner can act on. Any issue holds the
 * autosave, because a draft the server refuses is a draft that was not saved.
 */
export function validate(script: CallScript, limits: Limits = DEFAULT_LIMITS): Issue[] {
  const issues: Issue[] = [];
  if (script.raw_override !== null) return issues;
  const sections = sectionsOf(script);
  const ids = new Set(sections.map((s) => s.id));
  const add = (section: string | null, field: string, message: string) =>
    issues.push({ section, field, message });

  if (sections.length > limits.maxSections) {
    add(null, "sections", `At most ${limits.maxSections} steps. Join two to make room.`);
  }
  const names = new Map<string, number>();
  for (const s of sections) {
    const key = s.name.trim().toLowerCase();
    if (key) names.set(key, (names.get(key) ?? 0) + 1);
  }
  const label = (s: Section, i: number) => s.name.trim() || `Step ${i + 1}`;
  const targetOk = (t: string) => ids.has(t) || (SPECIAL_TARGETS as readonly string[]).includes(t);

  sections.forEach((s, i) => {
    if (!s.name.trim()) add(s.id, "name", "Give this step a name.");
    else if ((names.get(s.name.trim().toLowerCase()) ?? 0) > 1) {
      add(s.id, "name", "Another step has this name. Give each one its own.");
    }
    if (chars(s.name) > limits.nameMax) add(s.id, "name", `Keep the name under ${limits.nameMax} letters.`);
    if (!s.instruction.trim()) add(s.id, "instruction", `Say what ${label(s, i)} is for.`);
    const used = chars(sectionDetail(s));
    if (used > limits.detailMax) {
      add(s.id, "instruction", `${used - limits.detailMax} letters too long. Cut it to fit ${limits.detailMax}.`);
    }
    if (chars(s.sounds_like) > limits.soundsLikeMax) {
      add(s.id, "sounds_like", `Keep this line under ${limits.soundsLikeMax} letters.`);
    }
    for (const p of exampleProblems(s.examples, limits.soundsLikeMax)) add(s.id, p.field, p.message);
    if (s.branches.length > limits.maxBranches) {
      add(s.id, "branches", `At most ${limits.maxBranches} places to go next from one step.`);
    }
    (s.qa ?? []).forEach((row, j) => {
      if (!row.question.trim() || !row.answer.trim()) add(s.id, `qa-${j}`, "Fill in or remove each question and answer.");
    });
    s.branches.forEach((b, j) => {
      if (!b.when.trim()) add(s.id, `branch-${j}`, "Say when the call goes this way.");
      if (!targetOk(b.target)) add(s.id, `branch-${j}`, "This goes to a step that is not there any more.");
    });
    if (s.otherwise && !targetOk(s.otherwise)) {
      add(s.id, "otherwise", "This goes to a step that is not there any more.");
    }
    if (s.collect.length > limits.maxCollect) {
      add(s.id, "collect", `At most ${limits.maxCollect} details in one step.`);
    }
    if (s.procedure.length > limits.maxProcedureSteps) {
      add(s.id, "procedure", `At most ${limits.maxProcedureSteps} small steps in one step.`);
    }
    s.procedure.forEach((p, j) => {
      if (!p.action.trim()) add(s.id, `procedure-${j}`, "Say what they do here, or remove this small step.");
      else if (chars(collapse(p.action)) > limits.procedureStepMax) {
        add(s.id, `procedure-${j}`, `Keep this under ${limits.procedureStepMax} letters.`);
      }
      if (chars(collapse(p.wait_for)) > limits.procedureWaitMax) {
        add(s.id, `procedure-${j}`, `Keep what to wait for under ${limits.procedureWaitMax} letters.`);
      }
    });
  });

  const rows = <T,>(list: T[] | undefined, field: string, empty: (row: T) => boolean, message: string) =>
    (list ?? []).forEach((row, i) => {
      if (empty(row)) add(null, `${field}-${i}`, message);
    });
  rows(script.objections, "objection", (o) => !o.objection.trim() || !o.response.trim(), "Fill in both halves of this reply, or remove it.");
  rows(script.example_exchange, "example", (l) => !l.text.trim(), "Write this line, or remove it.");
  rows(script.style?.pronunciations, "pronunciation", (p) => !p.word.trim() || !p.say_as.trim(), "Fill in the word and how to say it, or remove it.");
  rows(script.faqs, "fact", (f) => !f.question.trim() || !f.answer.trim(), "Fill in the question and the answer, or remove it.");
  if (chars(script.business_line ?? "") > 200) add(null, "business_line", "Keep this under 200 letters.");
  if (chars(script.outbound_purpose ?? "") > OUTBOUND_PURPOSE_MAX) {
    add(null, "outbound_purpose", `Keep this under ${OUTBOUND_PURPOSE_MAX} letters.`);
  }
  return issues;
}
