/**
 * The extraction editor's ARITHMETIC — key derivation, dirty comparison, validation.
 *
 * A plain `.ts` module beside the component that renders it, for the reason UX-DOCTRINE §6
 * gives about size: the editor was 320 lines of JSX with five pure functions and a
 * regex threaded through it, and the pure half is the half worth reading on its own and
 * the half a test can drive directly without a render.
 *
 * Nothing here touches React, the network or the DOM.
 */

import type { AgentExtractionField } from "@/lib/api/agents";
import type { CoreLabelsIn } from "@/lib/api/leadFields";

/**
 * The five field types the server's `ExtractionField.type` union admits, in the owner's
 * words. Ordered, because these become `<option>`s and insertion order is what a reader
 * scans. "One of a set list" is `enum` — the only type that also needs its allowed values.
 */
export const FIELD_TYPE_COPY: Record<AgentExtractionField["type"], string> = {
  text: "Text",
  number: "Number",
  bool: "Yes / no",
  enum: "One of a set list",
  date: "Date",
};

export type FieldType = AgentExtractionField["type"];

/**
 * A `key` the server accepts: a lowercase letter, then up to 39 more of `[a-z0-9_]`
 * (`crm/columns.py` and the schema validator). We derive one from the label for a NEW
 * variable and validate it before the button lights, but reserved-key refusals are the
 * SERVER's to make — it owns the fixed-column list — and arrive as a 422
 * the ProblemNotice renders field by field.
 */
const KEY_RE = /^[a-z][a-z0-9_]{0,39}$/;

export function slugifyKey(label: string): string {
  return label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+/, "") // a key must START with a letter — drop leading digits/underscores
    .replace(/_+/g, "_")
    .slice(0, 40)
    .replace(/_+$/, "");
}

/**
 * One choice per line, or a single line separated by commas, trimmed, blanks dropped. A comma
 * on a list of lines is part of the choice ("₹50,000 to 1 lakh"): splitting there too broke a
 * stored choice in two the next time its list was saved.
 */
export function parseEnumValues(text: string): string[] {
  return text
    .split(text.includes("\n") ? "\n" : ",")
    .map((value) => value.trim())
    .filter(Boolean);
}

/**
 * One row of the editor. `uid` is a stable local identity for React's key and for reorder
 * — the `key` field can be blank or change under the user, so it cannot double as one.
 *
 * `isNew` decides whether the key is editable: an EXISTING variable's key is its storage
 * id and history is filed under it, so changing it would orphan older leads' values (kept,
 * but no longer shown in that column) — the editor shows it read-only and says so. A NEW
 * variable has no history yet, so its key is the owner's to set, defaulting to a slug of
 * the label until they touch it.
 */
export interface DraftRow {
  uid: string;
  key: string;
  label: string;
  type: FieldType;
  required: boolean;
  reason: string;
  enumText: string;
  isNew: boolean;
  keyTouched: boolean;
}

let draftCounter = 0;
export function newUid(): string {
  draftCounter += 1;
  return `draft-${draftCounter}`;
}

/** Stored choices as the editor's lines; one choice alone still ends its line, so it reads
 *  back whole when it holds a comma. */
function choiceLines(values: string[]): string {
  return values.length === 1 && values[0].includes(",") ? `${values[0]}\n` : values.join("\n");
}

export function toDraft(field: AgentExtractionField): DraftRow {
  return {
    uid: newUid(),
    key: field.key,
    label: field.label,
    type: field.type,
    required: field.required,
    // `reason` defaults to "" on the wire but an older build may omit it entirely.
    reason: field.reason ?? "",
    enumText: choiceLines(field.enum_values ?? []),
    isNew: false,
    keyTouched: true,
  };
}

/** A brand-new, empty row — the one `Add variable` appends. */
export function blankRow(): DraftRow {
  return {
    uid: newUid(),
    key: "",
    label: "",
    type: "text",
    required: false,
    reason: "",
    enumText: "",
    isNew: true,
    keyTouched: false,
  };
}

/** The key a row will actually be saved under: derived from the label for an untouched new row. */
export function effectiveKey(row: DraftRow): string {
  if (!row.isNew) return row.key;
  if (row.keyTouched) return row.key;
  // A name with no Latin letters (a Telugu label) slugs to nothing, and the owner never sees
  // the key, so it is derived from the name instead of refusing a name they cannot change.
  return slugifyKey(row.label) || (row.label.trim() ? `detail_${nameHash(row.label.trim())}` : "");
}

/** A short, stable base-36 digest of a name (FNV-1a), so the same name keeps the same key. */
function nameHash(text: string): string {
  let hash = 0x811c9dc5;
  for (const ch of text) {
    hash ^= ch.codePointAt(0) ?? 0;
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(36);
}

/** The keys of the details every lead carries. The server drops a field sent under one. */
const CORE_KEYS: Readonly<Record<keyof CoreLabelsIn["labels"], true>> = {
  name: true,
  need: true,
  preferred_time: true,
  other_number: true,
  language: true,
  notes: true,
};

/**
 * Each row's key on the wire. A new row whose name gives a key already in use gets the next
 * free one ("budget_2"): the key is never shown, so a name that met the stored key of a
 * renamed detail, or of one every lead carries, was refused or dropped with no reason the
 * owner could see.
 */
function wireKeys(rows: DraftRow[]): string[] {
  const taken = new Set([...Object.keys(CORE_KEYS), ...rows.filter((row) => !row.isNew).map((row) => row.key)]);
  return rows.map((row) => {
    const base = effectiveKey(row);
    if (!row.isNew || base === "") return base;
    let key = base;
    for (let n = 2; taken.has(key); n += 1) {
      const suffix = `_${n}`;
      key = base.slice(0, 40 - suffix.length) + suffix;
    }
    taken.add(key);
    return key;
  });
}

/** Draft rows → the wire list a PUT carries. `enum_values` is null for every non-enum type. */
export function toWireFields(rows: DraftRow[]): AgentExtractionField[] {
  const keys = wireKeys(rows);
  return rows.map((row, index) => ({
    key: keys[index],
    label: row.label.trim(),
    type: row.type,
    required: row.required,
    reason: row.reason.trim(),
    enum_values: row.type === "enum" ? parseEnumValues(row.enumText) : null,
  }));
}

/** A canonical string for "is this different from what is stored", from either side. */
export function canonical(fields: AgentExtractionField[]): string {
  return JSON.stringify(
    fields.map((field) => ({
      key: field.key,
      label: field.label,
      type: field.type,
      required: field.required,
      reason: field.reason ?? "",
      enum_values: field.type === "enum" ? (field.enum_values ?? []) : null,
    })),
  );
}

/**
 * The first thing wrong the owner can fix without a round trip. Reserved keys are left to
 * the server (it owns the fixed-column list), but a new detail under a name already listed, a malformed id or an
 * enum with no options is a save that could only 422, so the button stays dead and says
 * why. Returns the client-side reason, or null when the list is send-able.
 *
 * A NAMELESS VARIABLE IS NO LONGER ONE OF THESE. "Give every variable a name before
 * saving" was a sentence about the whole list printed under it, so an owner with nine
 * variables was told one of them was empty and left to find which. It is answered at the
 * row now, by the shared form validation (`components/formValidation.tsx`) that every
 * other client form uses — one mechanism, and the message lands on the control.
 */
export function clientValidationError(rows: DraftRow[]): string | null {
  if (rows.some((row) => row.isNew && !KEY_RE.test(effectiveKey(row)))) {
    return "Give every detail a name.";
  }
  const names = rows.map((row) => row.label.trim().toLowerCase());
  const repeated = rows.find(
    (row, index) => row.isNew && names.some((name, other) => other !== index && name === names[index]),
  );
  if (repeated) return `“${repeated.label.trim()}” is on the list twice.`;
  if (rows.some((row) => row.type === "enum" && parseEnumValues(row.enumText).length === 0)) {
    return "A “one of a set list” variable needs at least one option.";
  }
  return null;
}
