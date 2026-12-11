"use client";

/**
 * Campaign hooks (FLOWS §5, SURFACES §2b).
 *
 * The one that shapes the screen is `useLaunchCheck`: SURFACES §2b asks for a launch
 * button "disabled with reasons listed until green", so the check is a first-class
 * query the page renders from, not a validation that happens after a click. The
 * server re-runs the identical gate on `POST /launch` — this hook is a preview, never
 * the enforcement.
 */

import { livePoll } from "@/lib/live/liveStatus";
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";

import { attentionKey } from "./attention";
import { apiRequest, type Session } from "./client";
import { untilRefused } from "./queryRetry";
import { lensBody, type LeadLens } from "./leads";
import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type LaunchCheck = Schemas["LaunchCheckOut"];
export type LaunchResult = Schemas["LaunchOut"];
export type CampaignProgress = Schemas["ProgressOut"];
export type AddContactsResult = Schemas["AddContactsOut"];
export type AddLeadsResult = Schemas["AddLeadsOut"];

/**
 * The create-campaign body — the SERVER's model, not a hand-written copy of it.
 *
 * This was an interface restating all seven fields, which is the drift the "typed
 * client generated from OpenAPI" convention forbids: a field added, renamed or made
 * nullable on `CreateCampaignIn` would have compiled cleanly here and failed at 422.
 * The two properties worth knowing are still worth saying, so they are said here
 * rather than re-declared:
 *
 * - `calling_hours` omitted/null = "no extra restriction, the platform's 09:00-21:00
 *   IST window applies". A campaign window may only NARROW that legal bound — the
 *   server rejects anything wider (`campaign_window_outside_platform_hours`).
 * - `consent_provenance` is all-or-nothing by construction: source and collection
 *   date travel as ONE nested object, so "a source with no date" is not a shape this
 *   client can send. Null is a campaign that has not answered §3's provenance
 *   question yet — a legal state to create, never a legal state to dial from
 *   (`consent_provenance_missing`).
 */
export type NewCampaign = Schemas["CreateCampaignIn"];
export type Classification = NewCampaign["classification"];

/**
 * Where a contact list's consent came from (SEC-COMP §3).
 *
 * Aliased from the generated schema rather than re-typed, because the enum IS the
 * compliance artefact: the five members are the only answers the gate recognises, and
 * `purchased_list` is one of them ON PURPOSE — a refusal can only be issued in writing
 * if the client is able to state the thing being refused. A hand-written union here
 * would eventually drift from the server's Literal, and the first symptom would be a
 * client unable to give the true answer.
 */
export type ConsentProvenance = Schemas["ConsentProvenanceIn"];
export type ConsentSource = ConsentProvenance["source"];

/**
 * A `<input type="date">` value → the `date-time` the API expects.
 *
 * **MIDNIGHT IST, written in — not `Date.parse("2026-08-10")` and not the browser's own
 * midnight.** UTC midnight is 05:30 IST on the same day, so "collected today" would be
 * sent as a moment that has not happened yet in the timezone this product runs in, and
 * the server refuses a future collection date. That much was already right.
 *
 * What was wrong was the fix: `new Date("2026-08-10T00:00:00")` is midnight in the
 * VIEWER's zone, and this value is not the viewer's — it is the DATE A CLIENT ASSERTS
 * THEY COLLECTED CONSENT ON, which is a fact about a form somebody filled in in India
 * and which `/campaigns` reads back with `formatIST`. From a browser set east of IST the
 * two disagree by a whole day: local midnight in Auckland is 16:30 IST on the PREVIOUS
 * date, so the same digits typed by an operator viewing the account (D-22) record a
 * different consent date than the client would. `scheduleStartAt` and `recurrenceUntil`
 * below write the offset in for exactly this reason, and this is the third of the three.
 *
 * Midnight IST is also strictly safer against the server's future-date refusal than
 * local midnight was: it is the earliest instant of the day the client picked, in the
 * zone the server compares against.
 */
export function consentCollectedAt(date: string): string | null {
  if (!date) return null;
  const parsed = new Date(`${date}T00:00:00+05:30`);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString();
}

export type CampaignNumber = Schemas["NumberOut"];
export type DltTemplate = Schemas["TemplateOut"];
export type CampaignSummary = Schemas["CampaignSummaryOut"];

export function useCampaigns(session: Session, enabled = true): UseQueryResult<CampaignSummary[]> {
  return useQuery({
    queryKey: ["campaigns", session.orgSlug],
    queryFn: () => apiRequest<CampaignSummary[]>(session, "/v1/campaigns"),
    enabled,
  });
}

export function useCampaignNumbers(session: Session) {
  return useQuery({
    queryKey: ["campaign-numbers", session.orgSlug],
    queryFn: () => apiRequest<CampaignNumber[]>(session, "/v1/campaigns/numbers"),
    staleTime: 5 * 60_000,
  });
}

export function useDltTemplates(session: Session) {
  return useQuery({
    queryKey: ["dlt-templates", session.orgSlug],
    queryFn: () => apiRequest<DltTemplate[]>(session, "/v1/campaigns/templates"),
    staleTime: 5 * 60_000,
  });
}

/** The most calls at once, tries and gaps a campaign may choose, as the console sets them. */
export function useCampaignLimits(session: Session): CampaignLimits {
  const limits = useQuery({
    queryKey: ["campaign-limits", session.orgSlug],
    queryFn: () => apiRequest<CampaignLimits>(session, "/v1/campaigns/limits"),
    staleTime: 5 * 60_000,
  });
  return limits.data ?? DEFAULT_CAMPAIGN_LIMITS;
}

export function useCreateCampaign(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (payload: NewCampaign) =>
      apiRequest<Schemas["CreateCampaignOut"]>(session, "/v1/campaigns", {
        method: "POST",
        body: payload,
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] }),
  });
}

export function useAddContacts(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    // `custom` is the per-contact variables `ContactIn` stores and renders into the prompt.
    mutationFn: (contacts: { phone: string; name?: string | null; custom?: Record<string, string> }[]) =>
      apiRequest<AddContactsResult>(session, `/v1/campaigns/${campaignId}/contacts`, {
        method: "POST",
        body: { contacts },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      // THE LIST CARRIES THE CONTACT COUNT (`CampaignSummaryOut.contacts`) and it is on
      // the same screen as this form — without it a client who has just uploaded five
      // thousand numbers watches the row keep saying the old figure, which reads as an
      // upload that did not land. `useCampaigns` does not poll, so nothing else corrects
      // it until the page is remounted.
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
      // A RUNNING campaign with nothing left to dial is a `campaign_stalled` item in the
      // "needs attention" queue (`crm/attention.py::stalled_campaigns` — the HAVING is
      // `pending = 0`), so giving it contacts is exactly what takes it back out. The bell
      // otherwise keeps the count for up to its 60s poll after the fix.
      void client.invalidateQueries({ queryKey: attentionKey(session.orgSlug) });
    },
  });
}

/**
 * Answer §3's provenance question for a campaign that already exists.
 *
 * The reason this endpoint (and this hook) exist at all: the columns arrived after
 * clients had drafts, so every one of those drafts is now blocked on a question it was
 * never asked. Without an answer path the only "fix" is to delete a five-thousand-row
 * list and rebuild it to record a date — data loss dressed up as a compliance control.
 *
 * Draft-only, and that is the mechanism's integrity, not a limitation to work around:
 * if provenance could be edited on a running campaign, "dial first, pick a
 * lawful-sounding source afterwards" would be available and the declaration would
 * document nothing. The server refuses with `campaign_not_draft`; we do not pre-empt it.
 *
 * The launch check is invalidated on success because the answer is precisely what
 * changes it — including the answer that makes it WORSE (`purchased_list` swaps
 * `consent_provenance_missing` for `consent_source_refused`). The client must see that.
 *
 * **204, and the invalidation above is why that is enough.** The endpoint used to answer
 * `{"status": "recorded"}` — a constant, in a shape the generated client could only
 * describe as an index signature. Whether the answer unblocks dialling is `/launch-check`'s
 * to state, and this hook re-reads it; a copy of that verdict in the declaration's own
 * response would be a second thing to keep in step with the gate.
 */
export function useDeclareConsentProvenance(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (provenance: ConsentProvenance) =>
      apiRequest<void>(session, `/v1/campaigns/${campaignId}/consent-provenance`, {
        method: "POST",
        body: provenance,
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      // THE ROW'S BLOCKER CHIP IS THE SAME FACT THIS FORM JUST ANSWERED.
      // `CampaignSummaryOut.consent_provenance_blocker` is derived per row, and the list
      // sits on the same screen as this form — so without this the client answers the
      // provenance question and the row goes on telling them it is unanswered, which is
      // the one message that would send them to support. `useCampaigns` does not poll.
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
    },
  });
}

export function useLaunchCheck(
  session: Session,
  campaignId: string | null,
): UseQueryResult<LaunchCheck> {
  return useQuery({
    // Org slug first, then the id — see `useCallbackEligibility` for why the uuid_v7
    // being uncollidable is not the same thing as the cache being tenant-scoped.
    queryKey: ["campaign-check", session.orgSlug, campaignId],
    queryFn: () => apiRequest<LaunchCheck>(session, `/v1/campaigns/${campaignId}/launch-check`),
    enabled: Boolean(campaignId),
  });
}

export function useCampaignProgress(session: Session, campaignId: string | null) {
  return useQuery<CampaignProgress>({
    queryKey: ["campaign", session.orgSlug, campaignId],
    queryFn: () => apiRequest<CampaignProgress>(session, `/v1/campaigns/${campaignId}`),
    enabled: Boolean(campaignId),
    // Poll only while the campaign is actually dispatching, and no faster than the
    // dispatcher ticks (30s) — a completed campaign polled every 15s is pure noise on
    // a phone connection, which is what most of these clients are on.
    refetchInterval: untilRefused((query) => {
      const status = query.state.data?.status;
      // `scheduled` polls for the same reason `running` does: the thing the client is
      // watching for is a change they did not cause. A scheduled campaign flips to
      // running on a dispatch tick, and a screen that only learned that on a manual
      // reload would show "Starts 10:00" at 10:05.
      return status === "running" || status === "paused" || status === "scheduled"
        ? 15_000
        : false;
    }),
  });
}

export function useLaunchCampaign(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<LaunchResult>(session, `/v1/campaigns/${campaignId}/launch`, { method: "POST" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
      // `stalled_campaigns` only looks at `running` and `paused`, so a launch is a move
      // INTO the set it counts — a campaign that goes live with every contact already
      // attempted is stalled the moment it starts. See `useAddContacts` for the key.
      void client.invalidateQueries({ queryKey: attentionKey(session.orgSlug) });
    },
  });
}

/**
 * Stop or restart the dialling. **204 on both**, so there is nothing to read back — the
 * screen re-reads progress, which is where the campaign's state has always come from.
 * The constant `{"status": "paused"}` this used to return said only what the URL it was
 * posted to already said.
 */
export function usePauseCampaign(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (action: "pause" | "resume") =>
      apiRequest<void>(session, `/v1/campaigns/${campaignId}/${action}`, {
        method: "POST",
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      // The list carries the status too, and it is one click away ("Start another
      // campaign") — without this it keeps showing "running" for a paused campaign.
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
      // PAUSED IS ITSELF A `campaign_stalled` ITEM (`crm/attention.py` — the HAVING's
      // first arm is `status = 'paused'`), so this is the one control that moves the
      // bell's count in BOTH directions: pausing adds an item, resuming removes it. A
      // client who pauses a campaign and sees the badge stay put learns to disbelieve it.
      void client.invalidateQueries({ queryKey: attentionKey(session.orgSlug) });
    },
  });
}

/* ------------------------------------------------------------------ scheduling */

export type ScheduledStart = Schemas["ScheduleOut"];

/**
 * A `<input type="date">` + `<input type="time">` pair → the offset-carrying
 * `date-time` the API demands.
 *
 * **The +05:30 is written in, not taken from the browser.** `new Date("2026-08-17T10:00")`
 * is parsed in the VIEWER's zone, so the same two fields would mean 10:00 IST for a
 * client in Hyderabad and 10:00 GMT — 15:30 IST — for an operator viewing the account
 * from London (D-22 impersonation makes that a real session, not a hypothetical). The
 * campaign screen's every other time is rendered in IST (`formatIST`), the calling
 * window is IST law, and the client picking the time is in India: the input means IST,
 * so it is sent as IST.
 *
 * Returns null for an incomplete or unparseable pair rather than a guess — the server
 * refuses a start with no offset outright (`campaign_schedule_timezone_missing`), and
 * inventing one here is exactly what that refusal exists to prevent.
 */
export function scheduleStartAt(date: string, time: string): string | null {
  if (!date || !time) return null;
  const candidate = `${date}T${time.length === 5 ? `${time}:00` : time}+05:30`;
  const parsed = new Date(candidate);
  return Number.isNaN(parsed.getTime()) ? null : candidate;
}

/**
 * Set a one-time start. The launch check is invalidated because a scheduled campaign is
 * still answerable by it — the server runs the SAME gate when the schedule fires, so
 * "would this launch right now" stays the question worth showing.
 */
export function useScheduleCampaign(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (startAt: string) =>
      apiRequest<ScheduledStart>(session, `/v1/campaigns/${campaignId}/schedule`, {
        method: "POST",
        body: { start_at: startAt },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
    },
  });
}

/** What one stop button actually stopped, and what the campaign is now. */
export type CancelledSchedule = Schemas["ScheduleCancelledOut"];

/**
 * Cancel a pending start OR stop a repeat — one button, because it is one column.
 *
 * The response carries the status the campaign is ACTUALLY in afterwards: a campaign
 * that was waiting goes back to `draft`, and one that is mid-dial keeps running, because
 * stopping a repeat means "do not start this again" and never "abandon the calls going
 * out now". The screen re-reads progress rather than assuming either.
 */
export function useUnscheduleCampaign(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<CancelledSchedule>(session, `/v1/campaigns/${campaignId}/schedule`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
    },
  });
}

/* ------------------------------------------------------------------ recurrence */

/**
 * The recurrence wire types, aliased from the generated client.
 *
 * Two fields carry the design and are worth reading here rather than in the server:
 * `days` is ISO weekday numbers (1 = Monday … 7 = Sunday) and `at` is an IST wall clock
 * — a repeat is a TIME OF DAY, never an instant, which is what keeps it free of
 * month-end ambiguity. `last_skipped_at`/`last_skipped_reason` exist because a missed
 * occurrence is SKIPPED rather than caught up (D-79), and a skip the client cannot see
 * is a dial they will ask about.
 */
export type CampaignRecurrence = Schemas["RecurrenceOut"];
export type NewRecurrence = Schemas["RecurrenceIn"];
export type RecurrenceSet = Schemas["RecurrenceSetOut"];

/**
 * A `<input type="date">` value → the offset-carrying `date-time` the API demands for a
 * repeat's end date.
 *
 * The +05:30 is written in rather than taken from the browser, for `scheduleStartAt`'s
 * reason: an operator viewing the account from London (D-22) must not send a different
 * instant than the client would for the same two digits. End of day, not midnight, so
 * "until the 30th" includes the 30th — a repeat that stops the morning of the day the
 * client typed is the kind of off-by-one that silently drops a run.
 */
export function recurrenceUntil(date: string): string | null {
  if (!date) return null;
  const candidate = `${date}T23:59:00+05:30`;
  return Number.isNaN(new Date(candidate).getTime()) ? null : candidate;
}

/**
 * Set (or replace) the repeat. The launch check is invalidated for the same reason
 * `useScheduleCampaign` invalidates it: a repeating campaign is still answerable by
 * "would this launch right now", and the server runs that identical gate on every
 * occurrence.
 */
export function useSetRecurrence(session: Session, campaignId: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (payload: NewRecurrence) =>
      apiRequest<RecurrenceSet>(session, `/v1/campaigns/${campaignId}/recurrence`, {
        method: "POST",
        body: payload,
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaigns", session.orgSlug] });
    },
  });
}

/* ------------------------------------------------------------------ D-773 */

/*
 * Every key below nests under `["campaigns", org]` (the list and its pages) or
 * `["campaign", org, id]` (one campaign and everything read about it), so the existing
 * invalidations above refresh the new reads too: TanStack matches a key by prefix.
 */

export type CampaignPage = Schemas["CampaignPageOut"];
export type CampaignStatus = NonNullable<
  NonNullable<paths["/v1/campaigns/page"]["get"]["parameters"]["query"]>["status"]
>;
export type ContactResults = Schemas["ContactResultsOut"];
export type ContactResult = Schemas["ContactResultOut"];
export type ContactOutcome = ContactResult["outcome"];
export type CampaignResults = Schemas["CampaignResultsOut"];
export type OptOut = Schemas["OptOutOut"];
export type CampaignEdit = Schemas["UpdateCampaignIn"];
export type RetryPolicy = Schemas["RetryPolicyIn"];
export type PauseReason = NonNullable<CampaignProgress["pause_reason"]>;

export type CampaignLimits = Schemas["CampaignLimitsOut"];
/**
 * What a campaign may choose while the server's own limits load (`GET /v1/campaigns/limits`,
 * the console's `campaign_max_*` settings): their defaults, so a form never offers more
 * than a fresh deployment allows.
 */
export const DEFAULT_CAMPAIGN_LIMITS: CampaignLimits = {
  max_concurrency: 10,
  max_retry_attempts: 5,
  retry_gap_choices: [15, 30, 60, 120, 240, 1440],
};
export type CostEstimate = Schemas["CostEstimateOut"];

/** About what this list will cost (W9.4), from this account's own calls; read when shown. */
export function useCostEstimate(session: Session, campaignId: string, enabled = true): UseQueryResult<CostEstimate> {
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "cost-estimate"],
    queryFn: () => apiRequest<CostEstimate>(session, `/v1/campaigns/${campaignId}/cost-estimate`),
    enabled,
  });
}

export type LeftOut = Schemas["LeftOutPeopleOut"];
export type LeaveOutResult = Schemas["LeaveOutOut"];

/** The people left out of this campaign only (W6.2). */
export function useLeftOut(session: Session, campaignId: string): UseQueryResult<LeftOut> {
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "left-out"],
    queryFn: () => apiRequest<LeftOut>(session, `/v1/campaigns/${campaignId}/left-out`),
  });
}

/** Leave these numbers out of this campaign, now and in any later upload. */
export function useLeaveOut(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (phones: string[]) =>
      apiRequest<LeaveOutResult>(session, `/v1/campaigns/${campaignId}/left-out`, {
        method: "POST",
        body: { phones },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
    },
  });
}

export type Landlines = Schemas["LandlinesOut"];

/** How many numbers on this campaign the phone company said are landlines. */
export function useLandlines(session: Session, campaignId: string): UseQueryResult<Landlines> {
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "landlines"],
    queryFn: () => apiRequest<Landlines>(session, `/v1/campaigns/${campaignId}/landlines`),
  });
}

/** Leave this campaign's landline numbers out of it; put back from the left-out list. */
export function useLeaveOutLandlines(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<LeaveOutResult>(session, `/v1/campaigns/${campaignId}/landlines/leave-out`, {
        method: "POST",
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
    },
  });
}

/** Put people left out of this campaign back on it. */
export function usePutBack(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (contactIds: string[]) =>
      apiRequest<Schemas["IncludeContactsOut"]>(session, `/v1/campaigns/${campaignId}/left-out/put-back`, {
        method: "POST",
        body: { contact_ids: contactIds },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["campaign", session.orgSlug, campaignId] });
      void client.invalidateQueries({ queryKey: ["campaign-check", session.orgSlug, campaignId] });
    },
  });
}

export const DEFAULT_RETRY: RetryPolicy = { max_attempts: 3, gaps_minutes: [30, 120] };

function searchOf(params: Record<string, string | number | string[] | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (Array.isArray(value)) value.forEach((item) => search.append(key, item));
    else if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** Drop every read of this account's campaigns, and the attention bell they feed. */
function refreshCampaigns(client: ReturnType<typeof useQueryClient>, org: string): void {
  void client.invalidateQueries({ queryKey: ["campaigns", org] });
  void client.invalidateQueries({ queryKey: ["campaign", org] });
  void client.invalidateQueries({ queryKey: ["campaign-check", org] });
  void client.invalidateQueries({ queryKey: attentionKey(org) });
}

export interface CampaignPageQuery {
  page: number;
  pageSize: number;
  status?: CampaignStatus;
  search?: string;
  /** The archived campaigns instead of the live ones (F-10). */
  archived?: boolean;
}

export function useCampaignPage(session: Session, query: CampaignPageQuery) {
  const params = {
    limit: query.pageSize,
    offset: (query.page - 1) * query.pageSize,
    status: query.status,
    q: query.search?.trim() || undefined,
    archived: query.archived ? "true" : undefined,
  };
  return useQuery({
    queryKey: ["campaigns", session.orgSlug, "page", params],
    queryFn: () => apiRequest<CampaignPage>(session, `/v1/campaigns/page${searchOf(params)}`),
    placeholderData: (previous) => previous,
    // The list shows live progress; a running campaign moves at the dispatcher's pace.
    refetchInterval: livePoll(30_000),
  });
}

export interface ContactResultsQuery {
  page: number;
  pageSize: number;
  outcome?: ContactOutcome;
  search?: string;
}

export function useContactResults(
  session: Session,
  campaignId: string,
  query: ContactResultsQuery,
  live: boolean,
) {
  const params = {
    limit: query.pageSize,
    offset: (query.page - 1) * query.pageSize,
    outcome: query.outcome,
    q: query.search?.trim() || undefined,
  };
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "contacts", params],
    queryFn: () =>
      apiRequest<ContactResults>(
        session,
        `/v1/campaigns/${campaignId}/contacts${searchOf(params)}`,
      ),
    placeholderData: (previous) => previous,
    refetchInterval: livePoll(live ? 30_000 : false),
  });
}

/** How many people on a call the live panel names; the rest are counted, not listed. */
const CALLING_NOW_SHOWN = 10;

/**
 * The people on a call this moment (`outcome=calling`), for the live panel. Its own poll,
 * faster than the people table's, because a call lasts a minute or two and a list that
 * lags it by thirty seconds names someone who has already hung up. Only while the
 * progress read says somebody is on a call: an idle campaign asks for nothing.
 */
export function useCallingNow(session: Session, campaignId: string, enabled: boolean) {
  const params = { limit: CALLING_NOW_SHOWN, offset: 0, outcome: "calling" };
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "contacts", params],
    queryFn: () =>
      apiRequest<ContactResults>(session, `/v1/campaigns/${campaignId}/contacts${searchOf(params)}`),
    enabled,
    placeholderData: (previous) => previous,
    refetchInterval: livePoll(enabled ? 10_000 : false),
  });
}

export function useCampaignResults(
  session: Session,
  campaignId: string,
  live: boolean,
  enabled: boolean,
) {
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "results"],
    queryFn: () => apiRequest<CampaignResults>(session, `/v1/campaigns/${campaignId}/results`),
    enabled,
    refetchInterval: livePoll(live ? 30_000 : false),
  });
}

export function useOptOuts(session: Session, campaignId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["campaign", session.orgSlug, campaignId, "opt-outs"],
    queryFn: () => apiRequest<OptOut[]>(session, `/v1/campaigns/${campaignId}/opt-outs`),
    enabled,
  });
}

export function useUpdateCampaign(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (changes: CampaignEdit) =>
      apiRequest<void>(session, `/v1/campaigns/${campaignId}`, { method: "PATCH", body: changes }),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

export function useDeleteCampaign(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<Schemas["DeleteCampaignOut"]>(session, `/v1/campaigns/${campaignId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      const org = session.orgSlug;
      void client.invalidateQueries({ queryKey: ["campaigns", org] });
      void client.invalidateQueries({ queryKey: attentionKey(org) });
      // The deleted campaign's own reads are marked stale but NOT re-read: its page is still
      // mounted until the caller navigates away, and a re-read answers 404, which that page
      // would draw as a not-found error for a moment.
      for (const family of ["campaign", "campaign-check"]) {
        void client.invalidateQueries({ queryKey: [family, org, campaignId], refetchType: "none" });
      }
    },
  });
}

/**
 * Put a campaign away, or bring it back (F-10). The server pauses a running one first and
 * never restores to running; the answer says the status it now holds.
 */
export function useArchiveCampaign(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (action: "archive" | "restore") =>
      apiRequest<Schemas["ArchiveCampaignOut"]>(session, `/v1/campaigns/${campaignId}/${action}`, {
        method: "POST",
      }),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

export function useStopCampaign(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<void>(session, `/v1/campaigns/${campaignId}/stop`, { method: "POST" }),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

export function useDuplicateCampaign(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["DuplicateCampaignIn"]) =>
      apiRequest<Schemas["DuplicateCampaignOut"]>(
        session,
        `/v1/campaigns/${campaignId}/duplicate`,
        { method: "POST", body },
      ),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

/** Leads to add to a campaign: the rows ticked, or every lead under a lens. */
export type LeadsToCampaign =
  | { campaignId: string; leadIds: string[] }
  | { campaignId: string; lens: LeadLens; expectedCount: number };

/**
 * Leads onto a campaign (D-893 F2), from the Leads screen's "Call these leads in a campaign" and the
 * campaign's own picker alike: ticked ids, or a lens. The count the person confirmed
 * travels with it, so a set that moved is refused rather than added; a set larger than one
 * request adds comes back as a `plan_id` the screen shows as a plan card.
 */
export function useAddLeadsToCampaign(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (chosen: LeadsToCampaign) => addLeadsToCampaign(session, chosen),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

/** The request itself, for a caller that sequences it after creating the draft. */
export function addLeadsToCampaign(session: Session, chosen: LeadsToCampaign): Promise<AddLeadsResult> {
  return apiRequest<AddLeadsResult>(session, `/v1/campaigns/${chosen.campaignId}/contacts/from-leads`, {
    method: "POST",
    body:
      "lens" in chosen
        ? { lens: lensBody({ ...chosen.lens, columns: undefined }), expected_count: chosen.expectedCount }
        : { lead_ids: chosen.leadIds },
  });
}

export function useRemoveContacts(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (contactIds: string[]) =>
      apiRequest<Schemas["RemoveContactsOut"]>(
        session,
        `/v1/campaigns/${campaignId}/contacts/remove`,
        { method: "POST", body: { contact_ids: contactIds } },
      ),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

/** Switch people on or off for dialling: some by id, or everyone with `all`. */
export function useIncludeContacts(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["IncludeContactsIn"]) =>
      apiRequest<Schemas["IncludeContactsOut"]>(
        session,
        `/v1/campaigns/${campaignId}/contacts/include`,
        { method: "POST", body },
      ),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}

export function useComplaintReview(session: Session, campaignId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<void>(session, `/v1/campaigns/${campaignId}/complaint-review`, {
        method: "POST",
        body: { reviewed: true },
      }),
    onSuccess: () => refreshCampaigns(client, session.orgSlug),
  });
}
