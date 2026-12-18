"use client";

/**
 * The leads data layer — ownership, history, and the list filter that needs both.
 *
 * **Why the leads hooks live here and not beside `useMe` in `hooks.ts`.** The list keeps
 * gaining filters, and a filter that a hook's type does not name is a filter that cannot
 * be sent — `hooks.ts::useLeads` declared `{status, search, limit, offset}` and nothing
 * more while the API had grown three more. Each time the answer has been to REPLACE the
 * hook and move its one caller (`app/c/[slug]/leads`) in the same change, never to add a
 * second one beside it.
 *
 * Everything is aliased from the GENERATED schema, never hand-written: the drift this
 * repo has already paid for once (a local `UsagePanel` interface that quietly lost
 * `overage_rate_inr`) is the reason. The ONE exception is the block at the foot of this
 * file, which is marked, dated and carries its own removal instructions.
 *
 * **`useLeads(filters)` is gone and `useLeadsUnderLens(lens)` replaced it**, in the same
 * change and with the same one caller moved — a saved view names a filter set AND a
 * column selection, and the export has to be able to send the identical thing, so the
 * thing has to be one object with one serializer (`lensBody`). Keeping the old hook
 * beside the new one would have been two ways to ask one question, which is where the
 * screen and the file start to disagree. `useExportLeads` moved here from `hooks.ts` for
 * the same reason: it takes the same lens or it is not an export of what you are looking
 * at. The query KEY still starts `["leads", orgSlug, ...]`, so the invalidations in
 * `hooks.ts` keep matching across the move.
 */

import { livePoll } from "@/lib/live/liveStatus";
import { useCallback, useState } from "react";
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
  type UseInfiniteQueryResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import { accountAction, withAccountCode } from "./accountCode";
import { ApiProblem, apiRequest, type Session } from "./client";
import type { components } from "./schema";
import { saveCsv } from "@/lib/csvDownload";

type Schemas = components["schemas"];

export type LeadList = Schemas["LeadListOut"];
export type Lead = Schemas["LeadOut"];
export type LeadStatus = Lead["status"];
/** One colleague. Ids and display names only — the API sends no email (tenancy/routes.py). */
export type Member = Schemas["MemberOut"];
export type LeadTimeline = Schemas["LeadTimelineOut"];
export type LeadTimelineEvent = Schemas["LeadTimelineEventOut"];

/** The leads list polls slowly — a lead lands with the post-call pipeline, not live. */
const SLOW_INTERVAL_MS = 60_000;

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

function fetchLead(session: Session, leadId: string): Promise<Lead> {
  return apiRequest<Lead>(session, `/v1/leads/${leadId}`);
}

export function useLead(session: Session, leadId: string): UseQueryResult<Lead> {
  return useQuery({
    queryKey: ["lead", session.orgSlug, leadId],
    queryFn: () => fetchLead(session, leadId),
    enabled: Boolean(leadId),
  });
}

/** A lead's page read ahead from its row, the way `usePrefetchCall` reads a call's. */
export function usePrefetchLead(session: Session): (leadId: string) => void {
  const client = useQueryClient();
  return (leadId: string) => {
    void client.prefetchQuery({
      queryKey: ["lead", session.orgSlug, leadId],
      queryFn: () => fetchLead(session, leadId),
    });
  };
}

/**
 * One lead's history (ROADMAP M3).
 *
 * NO `placeholderData` and no fallback anywhere: an empty timeline and a timeline whose
 * request failed are different sentences, and the screen has to be able to tell them
 * apart from the query alone (BUILD-LOG §52 — "loading is a skeleton, failure is a
 * refusal, and neither is a number, a state, or an empty state").
 */
export function useLeadTimeline(
  session: Session,
  leadId: string,
  limit = 50,
): UseInfiniteQueryResult<InfiniteData<LeadTimeline>> {
  // Infinite, paged by offset, because the history used to STOP at the newest 50 with an
  // honest sentence about an unreachable remainder (ux-audit LD4) — for a repeat caller
  // the origin of the relationship is exactly the part that was cut off. The server
  // validates limit at 1..100 and takes an offset; the page's LoadMore drives
  // `fetchNextPage`. Rows are deduped by id at the render (newest-first + offset means a
  // new event landing mid-read can shift a row across a page boundary).
  return useInfiniteQuery({
    queryKey: ["lead-timeline", session.orgSlug, leadId, limit],
    queryFn: ({ pageParam }) =>
      apiRequest<LeadTimeline>(
        session,
        `/v1/leads/${leadId}/timeline${query({ limit, offset: pageParam || undefined })}`,
      ),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((n, page) => n + page.items.length, 0);
      // The server's `total` is the whole history; an empty page means the offset ran
      // off the end (rows were deleted under us) and asking again would loop.
      return loaded < lastPage.total && lastPage.items.length > 0 ? loaded : undefined;
    },
    enabled: Boolean(leadId),
  });
}

/**
 * The account's team, for the assignee picker.
 *
 * `staleTime` is generous because a team changes when somebody accepts an invitation,
 * which is not a thing that happens while a table is open.
 */
export function useMembers(session: Session): UseQueryResult<Member[]> {
  return useQuery({
    queryKey: ["members", session.orgSlug],
    queryFn: () => apiRequest<Member[]>(session, "/v1/members"),
    staleTime: 5 * 60_000,
  });
}

/**
 * One inline edit of one lead — status, name, or owner.
 *
 * **This replaced `useUpdateLeadStatus` (hooks.ts) and `useAssignLead`, and moved both
 * callers in the same change.** They were two hooks issuing the same `PATCH
 * /v1/leads/{id}` with two invalidation sets and two error channels, which is the
 * "two ways of doing one thing" defect and it had a visible cost: a row could only ever
 * surface ONE of them, so a failed status edit and a failed assignment competed for the
 * same pixel. One mutation means one place a row's failure can be reported.
 *
 * `assigned_to: null` is sent as an explicit `null` and MUST stay one: the API tells
 * "unassign" from "leave the owner alone" by whether the key is present in the body
 * (`crm.routes.patch_lead`), so dropping the key when the value is null — which is what
 * a helper that strips undefined-ish values would do — would silently turn every
 * unassignment into a no-op that answered 200. That is why the edit is spread into the
 * body verbatim rather than rebuilt field by field.
 */
export interface LeadEdit {
  /** Present key = change the owner; an explicit `null` = unassign. */
  assigned_to?: string | null;
  status?: LeadStatus;
  name?: string;
}

export function useEditLead(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ leadId, edit }: { leadId: string; edit: LeadEdit }) =>
      apiRequest<Lead>(session, `/v1/leads/${leadId}`, { method: "PATCH", body: edit }),
    onSuccess: (_lead, { leadId, edit }) => {
      invalidateEditedLead(client, session.orgSlug, leadId);
      // Calls name the caller from their lead, so a rename shows on the call log too.
      if (edit.name !== undefined) {
        for (const family of ["call", "calls", "calls-log"]) {
          void client.invalidateQueries({ queryKey: [family, session.orgSlug] });
        }
      }
    },
  });
}

/**
 * Everything one lead's edit (owner, status, name) can move. Invalidate rather than patch:
 * an edit also writes a timeline row, the server may have moved the lead itself (a
 * hot-lead rule fires on the pipeline side), and the list's status counts AND the facet
 * counts are computed over the filtered set — so a screen filtered to "assigned to me"
 * has to re-ask rather than re-render. Shared by the leads table and the swipe deck, which
 * edit the same row through the same route.
 */
export function invalidateEditedLead(client: QueryClient, org: string, leadId: string): void {
  void client.invalidateQueries({ queryKey: ["leads", org] });
  void client.invalidateQueries({ queryKey: ["lead-facets", org] });
  void client.invalidateQueries({ queryKey: ["dashboard", org] });
  void client.invalidateQueries({ queryKey: ["lead", org, leadId] });
  void client.invalidateQueries({ queryKey: ["lead-timeline", org, leadId] });
}

/** What a row needs to know about its own edit: is mine in flight, and did mine fail. */
export interface RowEditing {
  edit: (leadId: string, edit: LeadEdit) => void;
  /** The failure THIS row's last edit met, or null. */
  errorFor: (leadId: string) => unknown;
  pendingFor: (leadId: string) => boolean;
}

/**
 * The same mutation, with the failure kept ON THE ROW that caused it.
 *
 * The defect this exists to close: an inline edit that fails and reverts is a lie the
 * user cannot see. The `<select>` snaps back to the old value — because the row is
 * re-rendered from a cache the server never changed — and unless something says so, the
 * only evidence is a value that did not stick. A single page-level `ProblemNotice` is
 * not enough on a hundred-row table: it says an edit failed without saying WHICH, so a
 * client who changed four rows in a row cannot tell which three took.
 *
 * `pendingFor` is per-row for the same reason the dispatch button is: `mutation.isPending`
 * is one flag for the whole table, so using it directly disables every other row's
 * controls while one row is saving.
 *
 * The error map is keyed by lead id and cleared on that lead's next success, so a fixed
 * row stops complaining without the client reloading.
 *
 * Each edit settles through its own `mutateAsync` promise, and in-flight rows are counted
 * here, rather than through `mutate`'s per-call callbacks and `mutation.variables`: those
 * follow only the LATEST call, so a row edited while another was saving lost the first
 * row's refusal and its busy state, and its control snapped back with nothing said.
 */
export function useLeadRowEdit(session: Session): RowEditing {
  const { mutateAsync } = useEditLead(session);
  const [errors, setErrors] = useState<Record<string, unknown>>({});
  const [inFlight, setInFlight] = useState<Record<string, number>>({});

  const edit = useCallback(
    (leadId: string, patch: LeadEdit) => {
      setInFlight((prev) => ({ ...prev, [leadId]: (prev[leadId] ?? 0) + 1 }));
      mutateAsync({ leadId, edit: patch })
        .then(
          () =>
            setErrors((prev) => {
              // `Object.hasOwn`, not `in`: `in` walks the prototype chain, which is the
              // defect `lib/lookup.ts` exists for and the lint rule forbids.
              if (!Object.hasOwn(prev, leadId)) return prev;
              const next = { ...prev };
              delete next[leadId];
              return next;
            }),
          (error: unknown) => setErrors((prev) => ({ ...prev, [leadId]: error })),
        )
        .finally(() =>
          setInFlight((prev) => {
            const next = { ...prev };
            const left = (prev[leadId] ?? 1) - 1;
            if (left > 0) next[leadId] = left;
            else delete next[leadId];
            return next;
          }),
        );
    },
    [mutateAsync],
  );

  return {
    edit,
    // `Object.hasOwn`, not `errors[leadId]`: `errors` is a plain object literal and a
    // lead id is a uuid, so the prototype chain cannot actually be reached here — but
    // `lib/lookup.ts` exists because this app has already shipped that bug once, and a
    // guarded read costs nothing.
    errorFor: (leadId: string) => (Object.hasOwn(errors, leadId) ? errors[leadId] : null),
    pendingFor: (leadId: string) => Object.hasOwn(inFlight, leadId),
  };
}

/**
 * The lead-table lens types, aliased from the generated client like everything else in
 * this file. They were hand-written while the slice was in flight and the snapshot had
 * not been regenerated; that block is gone, and with it the one place in this app that
 * was a claim about the server TypeScript could not check.
 *
 * `LeadListWithColumns` in particular is now just `LeadListOut`: the intersection it used
 * to describe — the generated list type PLUS three hand-declared fields — exists in the
 * generator's own output now, so keeping the intersection would re-introduce exactly the
 * drift it was carefully written to contain.
 */
export type LeadColumn = Schemas["LeadColumnOut"];
export type LeadFacets = Schemas["LeadFacetsOut"];
export type SavedView = Schemas["SavedViewOut"];
export type LeadListWithColumns = Schemas["LeadListOut"];

/**
 * Everything that decides WHICH ROWS and WHICH COLUMNS — one object, because the screen,
 * the facet counts and the CSV export all have to be looking at the same thing.
 *
 * `fields` is the faceted half: key → selected values. It serializes to repeated `f=`
 * parameters, which is the shape the API takes (`crm.routes._parse_field_filters`).
 */
export interface LeadLens {
  status?: string;
  search?: string;
  /**
   * The SEMANTIC question — "leads who asked about a 3BHK in Gachibowli" (D-504).
   *
   * A second field beside `search`, not a mode on it: `search` matches a name or the last
   * digits of a number EXACTLY, and this ranks leads by what their captured answers mean.
   * A client must be able to combine them ("Priya, who wanted a 3BHK"), which one field
   * with a toggle would have made unaskable.
   *
   * It rides in the same body for the same reason and one of its own — a question typed
   * about a caller is a fact about that caller, and a URL is a log line.
   */
  ask?: string;
  assigned_to?: string;
  agent_id?: string;
  /** Extraction-schema key → selected values. OR within a key, AND across keys. */
  fields?: Record<string, string[]>;
  /** Column keys in display order. `undefined` = the client has chosen nothing. */
  columns?: string[];
  /** When the lead came in, as India days (`YYYY-MM-DD`), both ends included (D-893). */
  created_from?: string;
  created_to?: string;
  /** When the lead's latest call happened, as India days, both ends included. */
  last_call_from?: string;
  last_call_to?: string;
  /** How the lead's latest call ended. */
  last_outcome?: string;
  /** Which way the lead's latest call went. */
  direction?: "inbound" | "outbound";
  /** `false` leaves out leads whose latest call was a free-trial test call. */
  test_calls?: false;
  /** The latest call marked handled (`done`) or not (`not_done`). */
  follow_up?: "done" | "not_done";
  /** A call-back is waiting for the lead (`true`) or none is (`false`). */
  callback_open?: boolean;
  /** Captured details: each matches the field's text exactly or contains it. */
  captured?: CapturedFilter[];
  /** Leads one campaign reached: any of its calls spoke to them (D-905). */
  campaign_id?: string;
}

export type CapturedFilter = Schemas["CapturedFieldFilterIn"];

/**
 * `LeadLens` → the request BODY the API's lens routes take.
 *
 * **The search term is a phone number, and a phone number may not be in a URL.** The box
 * it comes from says "Name or last digits", and the server matches it against
 * `leads.phone_e164` with a suffix `LIKE` (`crm.service._lead_scope`) — so a client who
 * pastes a full E.164 number gets a hit, and on a GET that number is in the request line:
 * nginx's `combined` access log records `$request` whole, and so does every proxy and CDN
 * in front of it (hard rule 6, SEC-COMP §4). This console already made that judgement
 * twice — `POST /v1/dnc/check` and `POST /v1/compliance/messaging-consent/lookup` both
 * take the number in a body and both say why in their own files — and the leads screen
 * was the busiest surface left out of it.
 *
 * The API answers with `POST /v1/leads/search` and `POST /v1/leads/export.csv`
 * (`crm.schemas.LeadLensIn`), which write nothing: they are POSTs *because the request
 * carries personal data*, which is why they keep the `leads:read` gate and a D-22
 * read-only session can still search.
 *
 * The field names are the query parameters' own names, including the two encoded ones
 * (`columns` comma-separated, `f` as `key:value` entries), so one parser serves both
 * shapes on the server and the lens does not change form when it moves into a body.
 *
 * `paging` is separate because the export has none.
 */
export function lensBody(
  lens: LeadLens,
  paging: { limit?: number; offset?: number } = {},
): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  const scalars: Record<string, string | number | undefined> = {
    status: lens.status,
    search: lens.search,
    ask: lens.ask,
    assigned_to: lens.assigned_to,
    agent_id: lens.agent_id,
    created_from: lens.created_from,
    created_to: lens.created_to,
    last_call_from: lens.last_call_from,
    last_call_to: lens.last_call_to,
    last_outcome: lens.last_outcome,
    direction: lens.direction,
    follow_up: lens.follow_up,
    campaign_id: lens.campaign_id,
    ...paging,
  };
  for (const [key, value] of Object.entries(scalars)) {
    if (value !== undefined && value !== "") body[key] = value;
  }
  if (lens.callback_open !== undefined) body.callback_open = lens.callback_open;
  if (lens.test_calls === false) body.test_calls = false;
  if (lens.captured?.length) body.captured = lens.captured;
  if (lens.columns?.length) body.columns = lens.columns.join(",");
  const f: string[] = [];
  for (const [key, values] of Object.entries(lens.fields ?? {})) {
    for (const value of values) f.push(`${key}:${value}`);
  }
  if (f.length) body.f = f;
  return body;
}

/**
 * The lens as a CACHE KEY — never as a URL.
 *
 * TanStack keys live in memory and are never transmitted, so the search term belongs in
 * one: two different searches are two different results and must not share an entry.
 * `JSON.stringify` over a normalized body rather than the query string, because the query
 * string no longer carries `search` and would collide every search with every other.
 *
 * Exported because the leads screen clears its bulk selection on it: "the lens moved" on
 * the screen and "refetch" in the cache have to be the same event, which they are only if
 * both read the same string. That coupling is a contract with the server —
 * `resolve_bulk_targets` acts on ticked ids WITHOUT re-applying the filter, which is safe
 * only while a selection cannot outlive the filter it was made under.
 */
export function lensKey(lens: LeadLens, paging: { limit?: number; offset?: number } = {}): string {
  return JSON.stringify(lensBody(lens, paging));
}

/** The leads list, under a lens. Replaces `useLeads`'s filter object one caller at a time. */
export function useLeadsUnderLens(
  session: Session,
  lens: LeadLens,
  paging: { limit?: number; offset?: number } = {},
  enabled = true,
): UseQueryResult<LeadListWithColumns> {
  const body = lensBody(lens, paging);
  return useQuery({
    enabled,
    // A POST that WRITES NOTHING, and therefore still a `useQuery` — the shape of the
    // request changed for hard rule 6, the semantics did not. Keeping it a query is what
    // preserves the polling, the keep-previous-data and the cache this table depends on;
    // making it a mutation because the verb changed would be reading the verb rather than
    // the meaning (compare `useRawTranscript` on the call screen, which IS a mutation
    // because that GET has a side effect).
    queryKey: ["leads", session.orgSlug, lensKey(lens, paging)],
    queryFn: () =>
      apiRequest<LeadListWithColumns>(session, "/v1/leads/search", { method: "POST", body }),
    refetchInterval: livePoll(SLOW_INTERVAL_MS),
    placeholderData: keepPreviousData,
  });
}

/**
 * The facet rail and its counts.
 *
 * A SEPARATE query from the list, matching the server's split: the counts change when
 * the filters change and not when the page does, so folding them into the list would
 * recompute up to eight aggregates on every scroll. No `placeholderData`: a stale count
 * beside a fresh table is a number nobody sent.
 */
export function useLeadFacets(session: Session, lens: LeadLens): UseQueryResult<LeadFacets> {
  // Columns do not change the counts, so they are stripped — otherwise opening the column
  // chooser would refetch the whole rail.
  //
  // `search` IS NOW SENT, and the difference matters. This hook used to drop it, because
  // `GET /v1/leads/facets` was the one lens route with no POST shape and a term in the
  // query string is a phone number in nginx's access log (hard rule 6). Dropping it made
  // the rail count the WIDER set: the table showed 1 hot lead matching "9876" while the
  // rail said 12 — two numbers on one screen describing different populations, which is
  // the kind of thing a client reports as a bug in their data rather than in our UI.
  // `POST /v1/leads/facets` takes the same `LeadLensIn` the table and export take, so the
  // rail and the rows are now one lens and cannot disagree.
  const stripped = { ...lens, columns: undefined };
  const body = lensBody(stripped);
  return useQuery({
    // Keyed on the BODY, search term included, or every search would share one entry —
    // the same reasoning `lensKey` carries for the table.
    queryKey: ["lead-facets", session.orgSlug, lensKey(stripped)],
    // A POST that writes nothing, so still a `useQuery` — see `useLeadsUnderLens`.
    queryFn: () =>
      apiRequest<LeadFacets>(session, "/v1/leads/facets", { method: "POST", body }),
  });
}

export function useSavedViews(session: Session): UseQueryResult<SavedView[]> {
  return useQuery({
    queryKey: ["lead-views", session.orgSlug],
    queryFn: async () =>
      (await apiRequest<Schemas["SavedViewListOut"]>(session, "/v1/leads/views")).items,
  });
}

/** What a Leads view stores: the whole lens (`crm.schemas.SavedViewFilters`). */
export type SavedViewFilters = Schemas["SavedViewFilters"];
/** A view's day range: fixed days, or `last_days` counted back from today. */
export type ViewDays = Schemas["ViewDaysIn"];

export interface SavedViewBody {
  name: string;
  filters: SavedViewFilters;
  columns?: string[] | null;
}

export function useSaveView(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ viewId, body }: { viewId?: string; body: SavedViewBody }) =>
      apiRequest<SavedView>(
        session,
        viewId ? `/v1/leads/views/${viewId}` : "/v1/leads/views",
        { method: viewId ? "PATCH" : "POST", body },
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["lead-views", session.orgSlug] });
    },
  });
}

export function useDeleteView(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (viewId: string) =>
      apiRequest<void>(session, `/v1/leads/views/${viewId}`, { method: "DELETE" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["lead-views", session.orgSlug] });
    },
  });
}

/**
 * The bulk-action wire types, aliased from the generated client.
 *
 * `scope` is the field worth reading twice: it is the SERVER's record of which set ran —
 * the ticked rows or every lead the filters match — and the summary sentence is built
 * from it rather than from what the screen believed it sent. `unchanged` is a SUCCESS
 * bucket (already in the target state, D-65) and must never be rendered as failure.
 */
export type LeadBulkFailure = Schemas["LeadBulkFailureOut"];
export type LeadBulkResult = Schemas["LeadBulkOut"];
export type LeadBulkBody = Schemas["LeadBulkIn"];
export type LeadBulkAction = LeadBulkBody["action"];

/**
 * One action over many leads (SURFACES §2).
 *
 * A filter-scoped action carries the WHOLE LENS in the body as `lens` (D-893): the same
 * `lensBody` the table and the export send, so the action means the set the table showed,
 * dates, last call, follow-up and call-back filters included. It is a nested object rather
 * than merged into the body because `status` in the lens is the FILTER ("act on the hot
 * leads") while `status` in the body is the ACTION ("make them contacted"); merging the two
 * would make one of them win. Nothing goes in the URL, so the search term (a phone suffix)
 * never reaches a request line.
 *
 * `columns` is left out: which columns you were looking at cannot narrow which rows an
 * action touches.
 *
 * A filter matching more than one request moves runs as an approved plan in the
 * background, and the answer carries its `plan_id` (the screen shows the plan card).
 *
 * No `Idempotency-Key`: the write is already idempotent (status and owner are
 * single-value fields, and a re-run reports `unchanged`), which is what `POST
 * /v1/leads/bulk`'s own docstring argues.
 */
export function useBulkLeads(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ lens, body }: { lens: LeadLens; body: LeadBulkBody }) =>
      apiRequest<LeadBulkResult>(session, "/v1/leads/bulk", {
        method: "POST",
        body:
          body.scope === "filter"
            ? { ...body, lens: lensBody({ ...lens, columns: undefined }) }
            : body,
      }),
    onSuccess: () => {
      // Every count on this screen — the total, the stage badges, the facet counts — is
      // computed server-side over the filtered set, so a batch that moved rows between
      // stages invalidates all three rather than being patched into the cache.
      void client.invalidateQueries({ queryKey: ["leads", session.orgSlug] });
      void client.invalidateQueries({ queryKey: ["lead-facets", session.orgSlug] });
      void client.invalidateQueries({ queryKey: ["dashboard", session.orgSlug] });
    },
    onError: (error) => rereadMovedLeads(client, session.orgSlug, error),
  });
}

/**
 * A set that changed after it was counted is refused with 409, and the count confirmed is
 * the table's own: until the table is read again, every further try sends the same number
 * and is refused the same way.
 */
export function rereadMovedLeads(client: QueryClient, org: string, error: unknown): void {
  if (!(error instanceof ApiProblem) || error.status !== 409) return;
  void client.invalidateQueries({ queryKey: ["leads", org] });
  void client.invalidateQueries({ queryKey: ["lead-facets", org] });
}

/**
 * CSV export — `calls:read_raw` (owners only; the file carries FULL phone numbers),
 * fetched WITH the session headers, and narrowed by THE SAME LENS as the screen.
 *
 * It cannot be a plain `<a href>`: the API authenticates every request from the
 * Authorization and X-Org-Slug headers, which a browser navigation does not carry, so a
 * link answers with a 401 problem+json instead of a file. Fetching it here and handing
 * the browser a blob keeps the download while letting a refusal render through
 * ProblemNotice like every other error.
 *
 * **It takes a `LeadLens`, and that is the whole point of this slice.** The version this
 * replaces accepted `agent_id` alone while the endpoint had grown four more filters, so
 * a client who narrowed the table to "hot" and pressed Export downloaded every contact
 * in the account with full numbers, and the screen had to carry a warning saying so.
 * Same object, same `lensBody`, so the file is the table.
 *
 * **The byte-order mark is added HERE and not on the server, and that is the same split
 * `core/spreadsheet_safety.py` makes**: one hazard, two renderings, each written for the
 * consumer that will actually open the bytes. Excel does not sniff UTF-8 — a `.csv` with
 * no mark is decoded in the machine's legacy code page, so on a Telugu-first product
 * every name in the file arrives as mojibake and the client's own data looks like we
 * corrupted it. The API RESPONSE stays clean UTF-8 with no mark, because a script reading
 * `/v1/leads/export.csv` would otherwise find a stray U+FEFF welded to its first header
 * cell — the bug the mark causes when it is applied to the wrong consumer. This branch is
 * definitionally the human-opens-it-in-a-spreadsheet path: it exists only to hand the
 * browser a file to save. `tests/leadsExportEncoding.test.tsx` asserts the BYTES, because
 * `Blob.text()` runs the spec's UTF-8 decode and strips the mark it is checking for.
 *
 * Written as an ESCAPE and never as a pasted glyph: U+FEFF is zero-width, so in source it
 * is indistinguishable from nothing at all and the next reader cannot tell a deliberate
 * mark from an accident of somebody's editor. Same reasoning as the full-width formula
 * leaders in `core/spreadsheet_safety.py`.
 */

export function useExportLeads(session: Session) {
  return useMutation({
    // POST to the SAME path as the GET — one route with two request shapes, not a second
    // export — because the lens carries the search term and a search term is a phone
    // number (see `lensBody`). The gate is unchanged: `calls:read_raw`, and audited.
    mutationFn: (lens: LeadLens) => {
      const confirmAction = accountAction(session, "export_leads");
      return withAccountCode(confirmAction, "Exporting your leads.", () =>
        apiRequest<string>(session, "/v1/leads/export.csv", {
          method: "POST",
          body: lensBody(lens),
          confirmAction,
        }),
      );
    },
    // The byte-order mark, the IST file name and the save itself: `lib/csvDownload`.
    onSuccess: (csv) => saveCsv(csv, "leads"),
  });
}
