"use client";

/**
 * The client's one business profile (D-695): what every agent of the business knows.
 *
 * `GET | PATCH /v1/business-profile` and `POST /v1/business-profile/setup` in the client
 * realm (a view-as session uses the same routes), `GET /v1/admin/tenants/{id}/business-profile`
 * in the operator console. A PATCH names the sections it replaces; the server updates every
 * agent in the same request, so nothing here republishes anything.
 *
 * The draft is the form's own state: the wire model with `""` for every `null`, because a
 * controlled input cannot hold `null`. `toPatch` is the one place that difference is
 * resolved, per section, so a step that saves only its own topic sends only that topic.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import { STEPS_MODE } from "@/lib/businessProfileMode";
import { normalizePhone } from "@/lib/phoneNumber";

import { adminSession } from "./admin";
import { agentLanguageKeys } from "./agentLanguages";
import { agentKeys } from "./agents";
import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type BusinessProfile = Schemas["BusinessProfileOut"];
export type AdminBusinessProfile = Schemas["AdminBusinessProfileOut"];
export type ProfilePatch = Schemas["ProfilePatch"];
export type ProfileSetupIn = Schemas["ProfileSetupIn"];
export type StepId = Schemas["ProfileSetupStepOut"]["id"];
export type StepState = Schemas["ProfileSetupStepOut"]["state"];
export type DayHours = Schemas["DayHours"];
export type Weekday = DayHours["day"];
export type BusinessContact = Schemas["BusinessContactOut"];
export type ProfileWording = Schemas["ProfileWording"];

/** The week in the order the agent reads it out. `Weekday` is the generated union. */
export const DAYS: readonly Weekday[] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

export const DAY_LABELS: Record<Weekday, string> = {
  mon: "Monday",
  tue: "Tuesday",
  wed: "Wednesday",
  thu: "Thursday",
  fri: "Friday",
  sat: "Saturday",
  sun: "Sunday",
};

/* ------------------------------------------------------------------------ the steps */

export interface StepCopy {
  id: StepId;
  /** The step's question, as a heading. */
  title: string;
  /** One line under the title. */
  hint: string;
  /** The checklist row's label. */
  short: string;
}

/** One topic per step, in the order the wizard asks them. Business facts only: what each
 *  agent says, its voice and its language live on the agent's own screens.
 *
 *  Every business of every kind meets these, so none of them names a trade. The two that
 *  depend on what the business is (what it offers, how a caller goes ahead) are worded per
 *  business by `stepsFor`; the text here is what a screen without the profile shows. */
export const STEPS: readonly StepCopy[] = [
  { id: "hours", title: "When are you open?", hint: "Callers ask this first. Mark the days you are closed.", short: "Opening hours" },
  { id: "branches", title: "Where are you?", hint: "Add each place callers can visit, or where you work from.", short: "Address" },
  { id: "services", title: "What do you offer?", hint: "What callers can ask about.", short: "What you offer" },
  { id: "faqs", title: "What do callers often ask?", hint: "Short questions with the answer you want given.", short: "Common questions" },
  { id: "staff", title: "Who works with you?", hint: "Names your agents may mention, and how to say them.", short: "Staff names" },
  { id: "booking", title: "How do callers go ahead?", hint: "What a caller should know before they book, buy or sign up.", short: "How to go ahead" },
  { id: "contacts", title: "Who can take a call?", hint: "People callers can be put through to. Indian mobiles only; needed if an agent answers your calls or hands callers over.", short: "People who take calls" },
  { id: "languages", title: "Which languages do you serve?", hint: "New agents start out replying in these. Agents you already have keep theirs; open one to change it.", short: "Languages" },
];

export function stepCopy(id: StepId): StepCopy {
  return STEPS.find((step) => step.id === id) ?? STEPS[0];
}

/** The steps in this business's words (`GET /v1/business-profile`'s `wording`). The short
 *  labels stay fixed: they are how the checklist, the dashboard and Pip name each step. */
export function stepsFor(wording: ProfileWording): readonly StepCopy[] {
  return STEPS.map((step) => {
    if (step.id === "services") return { ...step, hint: wording.offers_hint };
    if (step.id === "booking") return { ...step, title: wording.booking_title, hint: wording.booking_hint };
    return step;
  });
}

/** What Pip is told about this business's form, so it names things as the screen does. */
export function wordingFacts(wording: ProfileWording): { key: string; label: string; value: string }[] {
  return [
    { key: "offer_label", label: "What this business calls one thing it offers", value: wording.offer_label },
    {
      key: "price_label",
      label: "What its price is called",
      value: wording.price_label ?? "it quotes no prices, so the form shows no price column",
    },
    { key: "booking_title", label: "The booking step's question", value: wording.booking_title },
  ];
}

/** Whether the price column shows: when a price applies to this business, and always
 *  when one is already on file, so a price stays visible and editable whatever the draft
 *  says. */
export function showsPrice(wording: ProfileWording, services: readonly { price_inr: string }[]): boolean {
  return wording.price_label !== null || services.some((row) => row.price_inr.trim() !== "");
}

export { STEPS_MODE };

/** Where a step is answered: the business profile, one question at a time. */
export function setupHref(href: (path: string) => string, step?: StepId): string {
  return href(`/settings/business?mode=${STEPS_MODE}${step ? `&step=${step}` : ""}`);
}

/* ------------------------------------------------------------------------ the draft */

export interface DayDraft {
  day: Weekday;
  /** `""` while unanswered. `<input type="time">` gives HH:MM or `""`. */
  opens: string;
  closes: string;
  closed: boolean;
}

export interface BranchDraft {
  label: string;
  address: string;
}

export interface ServiceDraft {
  name: string;
  /** A STRING all the way down: the agent reads out exactly the digits typed. */
  price_inr: string;
  notes: string;
}

export interface FaqDraft {
  question: string;
  answer: string;
}

export interface StaffDraft {
  name: string;
  pronunciation: string;
  role: string;
}

export interface ContactDraft {
  /** The stored contact this row edits, or `null` for a new person. Kept so every agent's
   *  handover list keeps pointing at the same person after a rename. */
  id: string | null;
  name: string;
  phone_e164: string;
  /** When they can be reached, in the client's words. */
  hours: string;
}

export interface ProfileDraft {
  /** Always all seven days, in `DAYS` order. */
  business_hours: DayDraft[];
  branches: BranchDraft[];
  services: ServiceDraft[];
  faqs: FaqDraft[];
  staff: StaffDraft[];
  booking_rules: string;
  escalation_contacts: ContactDraft[];
  languages: NonNullable<ProfilePatch["languages"]>;
}

export const blankBranch = (): BranchDraft => ({ label: "", address: "" });
export const blankService = (): ServiceDraft => ({ name: "", price_inr: "", notes: "" });
export const blankFaq = (): FaqDraft => ({ question: "", answer: "" });
export const blankStaff = (): StaffDraft => ({ name: "", pronunciation: "", role: "" });
export const blankContact = (): ContactDraft => ({ id: null, name: "", phone_e164: "", hours: "" });

const text = (value: string | null | undefined): string => value ?? "";

export function draftFromProfile(profile: BusinessProfile): ProfileDraft {
  const byDay = new Map(profile.hours.map((row) => [row.day, row]));
  return {
    business_hours: DAYS.map((day) => {
      const row = byDay.get(day);
      if (!row) return { day, opens: "", closes: "", closed: false };
      return { day, opens: text(row.opens), closes: text(row.closes), closed: Boolean(row.closed) };
    }),
    branches: profile.branches.map((row) => ({ label: row.label, address: row.address })),
    services: profile.services.map((row) => ({
      name: row.name,
      price_inr: text(row.price_inr),
      notes: text(row.notes),
    })),
    faqs: profile.faqs.map((row) => ({ question: row.question, answer: row.answer })),
    staff: profile.staff.map((row) => ({
      name: row.name,
      pronunciation: text(row.pronunciation),
      role: text(row.role),
    })),
    booking_rules: text(profile.booking_rules),
    escalation_contacts: profile.contacts.map((row) => ({
      id: row.id,
      name: row.label,
      phone_e164: row.phone_e164,
      hours: text(row.note),
    })),
    languages: [...profile.languages],
  };
}

const trimmed = (value: string): string | null => {
  const clean = value.trim();
  return clean === "" ? null : clean;
};

const filled = (...values: string[]): boolean => values.some((value) => value.trim() !== "");

/** Drop the rows nobody typed in, so what is on screen and what is sent share indices. */
export function pruneDraft(draft: ProfileDraft): ProfileDraft {
  return {
    ...draft,
    branches: draft.branches.filter((row) => filled(row.label, row.address)),
    services: draft.services.filter((row) => filled(row.name, row.price_inr, row.notes)),
    faqs: draft.faqs.filter((row) => filled(row.question, row.answer)),
    staff: draft.staff.filter((row) => filled(row.name, row.pronunciation, row.role)),
    escalation_contacts: draft.escalation_contacts.filter((row) =>
      filled(row.name, row.phone_e164, row.hours),
    ),
  };
}

/** The PATCH body for ONE step: only that topic is sent, so it replaces only that topic. */
export function toPatch(draft: ProfileDraft, step: StepId): ProfilePatch {
  const pruned = pruneDraft(draft);
  switch (step) {
    case "hours":
      return {
        hours: pruned.business_hours
          .filter((day) => day.closed || day.opens !== "" || day.closes !== "")
          .map((day) => ({
            day: day.day,
            closed: day.closed,
            opens: day.closed ? null : trimmed(day.opens),
            closes: day.closed ? null : trimmed(day.closes),
          })),
      };
    case "branches":
      return { branches: pruned.branches.map((row) => ({ label: row.label.trim(), address: row.address.trim() })) };
    case "services":
      return {
        services: pruned.services.map((row) => ({
          name: row.name.trim(),
          price_inr: trimmed(row.price_inr),
          notes: trimmed(row.notes),
        })),
      };
    case "faqs":
      return { faqs: pruned.faqs.map((row) => ({ question: row.question.trim(), answer: row.answer.trim() })) };
    case "staff":
      return {
        staff: pruned.staff.map((row) => ({
          name: row.name.trim(),
          pronunciation: trimmed(row.pronunciation),
          role: trimmed(row.role),
        })),
      };
    case "booking":
      return { booking_rules: trimmed(draft.booking_rules) };
    case "contacts":
      return {
        contacts: pruned.escalation_contacts.map((row) => ({
          id: row.id,
          label: row.name.trim(),
          // The server takes E.164 only; "98765 43210" or a Telugu keyboard's digits are
          // the same number, so they are folded here rather than refused there.
          phone_e164: normalizePhone(row.phone_e164) ?? row.phone_e164.trim(),
          note: trimmed(row.hours),
        })),
      };
    case "languages":
      return { languages: draft.languages };
  }
}

/** The draft fields each step edits (`toPatch` reads exactly these). */
const STEP_FIELDS = {
  hours: ["business_hours"],
  branches: ["branches"],
  services: ["services"],
  faqs: ["faqs"],
  staff: ["staff"],
  booking: ["booking_rules"],
  contacts: ["escalation_contacts"],
  languages: ["languages"],
} as const satisfies Record<StepId, readonly (keyof ProfileDraft)[]>;

/**
 * The draft brought up to a newer profile: a step whose part still reads as it did when
 * loaded (`base`) takes the newer values, a step the owner has edited keeps the typing.
 * Without it a wizard left open kept the profile as first loaded, and "Save and continue"
 * on a step nobody touched wrote that old copy over what Pip or another tab saved since
 * (on Contacts, deleting contacts added meanwhile).
 */
export function rebaseDraft(
  draft: ProfileDraft,
  base: ProfileDraft,
  latest: ProfileDraft,
): ProfileDraft {
  const next: ProfileDraft = { ...draft };
  for (const step of Object.keys(STEP_FIELDS) as StepId[]) {
    if (JSON.stringify(toPatch(draft, step)) !== JSON.stringify(toPatch(base, step))) continue;
    for (const field of STEP_FIELDS[step]) {
      Object.assign(next, { [field]: latest[field] });
    }
  }
  return next;
}

/**
 * The draft with one step's part taken from the profile a save of it returned. The server
 * tidies what it stores (blank rows dropped, text trimmed, ids given to new rows), so the
 * typing that was sent never equals the stored answer again; kept as typed, the step read
 * as unsaved after it saved, and the leave-without-saving guard never let go.
 */
export function takeSavedStep(draft: ProfileDraft, saved: ProfileDraft, step: StepId): ProfileDraft {
  const next: ProfileDraft = { ...draft };
  for (const field of STEP_FIELDS[step]) Object.assign(next, { [field]: saved[field] });
  return next;
}

/** The DOM id a control carries, derived from the wire path it edits — so a field error
 *  and the control it is about cannot have two names. */
export function profileFieldId(path: string): string {
  return `profile-${path.replace(/\./g, "-")}`;
}

/** The server's message for a field of the section just sent, or nothing. */
export function fieldMessage(
  fields: { field: string; message: string }[] | undefined,
  path: string,
): string | undefined {
  return fields?.find((f) => f.field === path || f.field.startsWith(`${path}.`))?.message;
}

/* ------------------------------------------------------------------------ the hooks */

export const BUSINESS_PROFILE_PATH = "/v1/business-profile";

export const businessProfileKeys = {
  mine: (org: string) => ["business-profile", org] as const,
  tenant: (tenantId: string) => ["admin", "business-profile", tenantId] as const,
};

export function useBusinessProfile(
  session: Session,
  { enabled = true }: { enabled?: boolean } = {},
): UseQueryResult<BusinessProfile> {
  return useQuery({
    queryKey: businessProfileKeys.mine(session.orgSlug),
    queryFn: () => apiRequest<BusinessProfile>(session, BUSINESS_PROFILE_PATH),
    enabled,
  });
}

/**
 * Save one or more sections. The response IS the new profile, so it is written straight
 * into the cache; the agents' caches go stale because their facts just changed.
 */
export function useSaveBusinessProfile(
  session: Session,
): UseMutationResult<BusinessProfile, Error, ProfilePatch> {
  const onSaved = useProfileSaved(session);
  return useMutation({
    mutationFn: (patch: ProfilePatch) =>
      apiRequest<BusinessProfile>(session, BUSINESS_PROFILE_PATH, { method: "PATCH", body: patch }),
    onSuccess: onSaved,
  });
}

function useProfileSaved(session: Session): (profile: BusinessProfile) => void {
  const client = useQueryClient();
  return (profile) => {
    client.setQueryData(businessProfileKeys.mine(session.orgSlug), profile);
    const org = session.orgSlug;
    for (const queryKey of [
      agentKeys.all(org),
      ["agent", org],
      ["agent-handoff", org],
      ["agent-pending", org],
      // What the business offers and answers counts toward each agent's readiness.
      ["readiness", org],
      // Its languages are where a new agent starts and what it also replies in.
      agentLanguageKeys.all(org),
    ]) {
      void client.invalidateQueries({ queryKey });
    }
  };
}

/** The two profile lists the knowledge screen edits one entry at a time (D-968). */
export type ServiceItem = Schemas["ServiceItem"];
export type FaqItem = Schemas["Faq"];
export interface ProfileLists {
  services: ServiceItem[];
  faqs: FaqItem[];
}
export type ProfileListChange = {
  [S in keyof ProfileLists]: { section: S; change: (current: ProfileLists[S]) => ProfileLists[S] };
}[keyof ProfileLists];

/**
 * Change ONE list of the profile from where it stands NOW. A PATCH replaces the section
 * whole, so the change is applied to a fresh read rather than to whatever this screen
 * loaded earlier: an entry added meanwhile on Business profile, by Pip or in another tab
 * is kept instead of being written over.
 */
export function useChangeProfileList(
  session: Session,
): UseMutationResult<BusinessProfile, Error, ProfileListChange> {
  const onSaved = useProfileSaved(session);
  return useMutation({
    mutationFn: async (edit: ProfileListChange) => {
      const fresh = await apiRequest<BusinessProfile>(session, BUSINESS_PROFILE_PATH);
      const body: ProfilePatch =
        edit.section === "services"
          ? { services: edit.change(fresh.services) }
          : { faqs: edit.change(fresh.faqs) };
      return apiRequest<BusinessProfile>(session, BUSINESS_PROFILE_PATH, { method: "PATCH", body });
    },
    onSuccess: onSaved,
  });
}

export function useSetupAction(
  session: Session,
): UseMutationResult<BusinessProfile, Error, ProfileSetupIn> {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (action: ProfileSetupIn) =>
      apiRequest<BusinessProfile>(session, `${BUSINESS_PROFILE_PATH}/setup`, {
        method: "POST",
        body: action,
      }),
    onSuccess: (profile) => client.setQueryData(businessProfileKeys.mine(session.orgSlug), profile),
  });
}

export function useAdminBusinessProfile(tenantId: string): UseQueryResult<AdminBusinessProfile> {
  return useQuery({
    queryKey: businessProfileKeys.tenant(tenantId),
    queryFn: () =>
      apiRequest<AdminBusinessProfile>(
        adminSession(),
        `/v1/admin/tenants/${encodeURIComponent(tenantId)}/business-profile`,
      ),
    enabled: Boolean(tenantId),
  });
}

/* ------------------------------------------------------------------- small readers */

export function stepStates(profile: BusinessProfile): Record<StepId, StepState> {
  const out = {} as Record<StepId, StepState>;
  for (const step of profile.setup.steps) out[step.id] = step.state;
  return out;
}
