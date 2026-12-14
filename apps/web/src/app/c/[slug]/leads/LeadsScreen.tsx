"use client";

import { useEffect, useId, useState } from "react";
import { useSearchParams } from "next/navigation";

import { useActionFeedback } from "@/components/arc/feedback";
import { useFollowUpActions } from "@/components/calls/followUpActions";
import { FIELD_INLINE, FilterChip, ProblemNotice, RestrictionNote, Skeleton, formatCount } from "@/components/ui";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { TEXT_ACTION } from "@/components/console/section";
import { AskAssistant } from "@/components/copilot/AskAssistant";
import { PlanCard } from "@/components/copilot/PlanCard";
import { SegmentedControl } from "@/components/interior/segmented-control";
import { canDialOut } from "@/lib/agentState";
import { useAgents } from "@/lib/api/agents";
import { useLeadNouns } from "@/lib/businessCapabilities";
import { useClientRealm } from "@/lib/api/session";
import { useActAccess, useMe, useWriteAccess } from "@/lib/api/hooks";
import {
  useBulkLeads,
  useExportLeads,
  useLeadFacets,
  useLeadRowEdit,
  useLeadsUnderLens,
  useMembers,
  usePrefetchLead,
  useSavedViews,
  type LeadBulkResult,
  type LeadColumn,
  type LeadStatus,
} from "@/lib/api/leads";
import { useLeadFields } from "@/lib/api/leadFields";
import { lookup } from "@/lib/lookup";
import { stageDot } from "@/lib/resultTone";
import { useReadAhead } from "@/lib/readAhead";
import { useVerticalExamples } from "@/lib/useVerticalExamples";
import { useStageLabel } from "@/lib/api/leadStages";

import { AddToCampaign } from "./AddToCampaign";
import { StartFollowUp } from "./StartFollowUp";
import { BulkActionBar, EMPTY_SELECTION, type BulkSelection } from "./BulkActionBar";
import { DialerPicker } from "./DialerPicker";
import { LeadDesk } from "./LeadDesk";
import { LeadTable } from "./LeadTable";
import { LeadsFooter } from "./LeadsFooter";
import { ExportLeads, LeadsToolbar } from "./LeadsToolbar";
import { MoreFilters, capturedFieldsOf } from "./MoreFilters";
import { STATUSES } from "./StatusSelect";
import { narrowedBeyondStatus } from "./leadFilters";
import { PAGE_SIZE, exportRefusal, scopeLabel } from "./leadsTable";
import { useLeadRowKit } from "./useLeadRowKit";
import { useLeadsCopilotSurface } from "./leadsCopilotSurface";
import { useLeadsLens } from "./useLeadsLens";

type LeadsView = "table" | "desk";

/** Which view this browser last chose, per account. Storage can be absent or refuse. */
function viewKey(org: string): string {
  return `calevate:leads-view:${org}`;
}

function readView(org: string): LeadsView {
  try {
    return window.localStorage.getItem(viewKey(org)) === "desk" ? "desk" : "table";
  } catch {
    return "table";
  }
}

function keepView(org: string, view: LeadsView): void {
  try {
    window.localStorage.setItem(viewKey(org), view);
  } catch {
    // A browser that keeps nothing still shows the chosen view until the page is left.
  }
}

/**
 * The CRM table — every lead an agent captured, and the one place a client works them.
 *
 * PRIMARY JOB (UX-DOCTRINE §10): *work the queue* — find a lead, move its stage, ring it.
 *
 * Above the rows there is ONE toolbar (search, the question box, columns, export), the
 * stage chips with their counts, and a closed "More filters" holding what is used now and
 * then (owner, captured-answer filters, saved views). On a phone only search and stage stay
 * out; the rest folds behind the toolbar's "Filters" button (`LeadsToolbar`), so the rows
 * start near the top of the screen. The table starts on five columns —
 * who, what they want, what is next, the last call and the stage — and the business's own
 * fields wait in the column chooser. On a phone the table scrolls sideways inside its own
 * region with the Name column pinned, and the page itself never does (founder, 10 Oct 2026).
 *
 * Two properties belong to the SCREEN rather than to the components below:
 *
 * - **A changed lens or page clears the selection.** The server deliberately does not
 *   re-apply the filter to an id-scoped bulk action (`crm.service.resolve_bulk_targets`),
 *   so a set of ticks must not outlive the filter it was made under.
 * - **Editing and selecting are gated on the same `leads:write` the API asks for**, so a
 *   control is disabled with its reason rather than clicking into a 403.
 *
 * Numbers render in full (D-436), never in a URL: search is a POST body (`LeadLensIn`).
 * The CSV export stays behind `calls:read_raw` with an audit row, because taking the whole
 * list is a different act from reading one row.
 */
export function LeadsScreen() {
  const stageLabel = useStageLabel();
  // `href` carries the D-22 operator marker forward on the links to each lead.
  const { session, href } = useClientRealm();
  /** Which captured field is "what they want". A failed read falls back to the core key. */
  const leadFields = useLeadFields(session);
  const needKey = leadFields.data?.need_key ?? "need";
  // A campaign's results link here with `?campaign_id=` to show the leads it reached.
  const params = useSearchParams();
  const f = useLeadsLens(needKey, {
    campaignId: params.get("campaign_id") || undefined,
    status: params.get("status") || undefined,
    memoryKey: `${session.orgSlug}:leads`,
  });
  const { lens } = f;

  const leads = useLeadsUnderLens(session, lens, { limit: PAGE_SIZE, offset: f.offset || undefined });
  const facets = useLeadFacets(session, lens);
  const savedViews = useSavedViews(session);
  const exportLeads = useExportLeads(session);
  const nouns = useLeadNouns();
  // The file arriving is the success; the button's tick says the export ran.
  const exporting = useActionFeedback(exportLeads, { errorTitle: `Could not export these ${nouns.leads}` });
  const members = useMembers(session);
  /** One mutation for every inline edit, with each failure kept against its lead. */
  const rows = useLeadRowEdit(session);
  const bulk = useBulkLeads(session);
  // The batch's answer is the summary the bar keeps; a refused request shows in the dialog.
  const bulkRun = useActionFeedback(bulk, { errorDisplay: "inline" });
  const mayEditLead = useWriteAccess(session, "leads:write", "edit a lead");
  const mayDispatch = useWriteAccess(session, "leads:dispatch", "call a lead from this table");
  const me = useMe(session);
  const eg = useVerticalExamples();
  /**
   * Saving a view asks TWO questions since D-587: `leads:write` is writable in a view-as
   * session, but the server refuses the act `leads.saved_view` there — a saved view is
   * owned by a `users.id`, which a view-as session does not have.
   */
  const mayApplyView = useActAccess(session, "leads:write", "leads.saved_view", "save a view");
  const exportAccess = useWriteAccess(session, "calls:read_raw", "export leads");
  const mayExport = exportAccess.allowed;
  /** Derived once and shown twice (UX-DOCTRINE §4): on the button and on the screen. */
  const exportRefused = exportRefusal(f.askTerm, mayExport, exportAccess.reason);
  const agents = useAgents(session);
  const [agentId, setAgentId] = useState("");

  /** `ids` (rows ticked on this page) or `wholeQuery` (every lead the filters match). */
  const [selection, setSelection] = useState<BulkSelection>(EMPTY_SELECTION);
  /** The batch's answer, kept until dismissed so a partial failure cannot scroll away. */
  const [bulkResult, setBulkResult] = useState<LeadBulkResult | null>(null);
  useEffect(() => {
    setSelection(EMPTY_SELECTION);
    setBulkResult(null);
  }, [f.currentLens]);

  /*
   * A page that has lost its rows steps back to the last page that has some. Marking every
   * row on the last page of "New" as contacted takes them out of the filter, and the re-read
   * of that offset is empty while `total` still counts page one: without this the table
   * said "No people match" over a pager pointing past its own end. Only on the server's
   * answer for THIS offset, never on the previous page's placeholder.
   */
  const total = leads.isPlaceholderData ? undefined : leads.data?.total;
  const { offset, setOffset } = f;
  useEffect(() => {
    if (total === undefined || offset === 0 || offset < total) return;
    setOffset(Math.max(0, Math.floor((total - 1) / PAGE_SIZE) * PAGE_SIZE));
  }, [total, offset, setOffset]);

  /** The SERVER's resolved columns — what the CSV header is built from — not our request. */
  const columns: LeadColumn[] = leads.data?.columns ?? [];
  const items = leads.data?.items ?? [];

  /**
   * How many leads sit in each stage, from the server, over the search and the other
   * filters but NOT the stage itself — which is what a count beside a stage filter has
   * to mean. Read through `lookup`, so a stage the response omits shows "—" rather than
   * a confident zero.
   */
  const stageCounts: Record<string, number> = leads.data?.status_counts_matching_search ?? {};
  const stageCount = (s: LeadStatus): number | undefined => lookup(stageCounts, s);
  /** The export takes the same lens as the table, so the file holds `total` leads. */
  const exportTotal = leads.data?.total ?? null;
  /** False only for a member without `leads:write`; fails closed with a sentence. */
  const readOnly = !mayEditLead.allowed;
  /** "Assigned to me" needs the server's own id for this person; no id, no chip. */
  const myUserId = me.data?.user_id ?? undefined;

  /* `canDialOut` is the ONE definition of "this agent can place a call"
     (src/lib/agentState.ts), shared with the agents screen and the campaign picker. */
  const dialers = agents.data?.filter(canDialOut);
  const selectedAgentId = agentId || dialers?.[0]?.id || "";
  const canCall = mayDispatch.allowed && selectedAgentId !== "";

  /**
   * A read that did not answer is said out loud — otherwise the Call column, the agent
   * picker and "Assigned to me" vanish exactly as they would for an account without the
   * feature. A KNOWN refusal (staff without `leads:dispatch`) is not this, and gets no
   * sentence: "you cannot" and "we could not find out" are different answers.
   */
  const unavailable =
    agents.error != null
      ? "Couldn't load your agents. Reload to call."
      : me.error != null
        ? "Couldn't check your sign-in. Reload to call."
        : null;

  const selectedDialer = dialers?.find((agent) => agent.id === selectedAgentId);
  const followUp = useFollowUpActions(session, {
    // Make a call opens with the agent chosen under this table, for a call now or later.
    dialerFor: () => (selectedDialer ? { id: selectedDialer.id, name: selectedDialer.name } : null),
    noDialerReason: unavailable ?? undefined,
  });

  useLeadsCopilotSurface({
    status: f.status,
    setStatus: f.setStatus,
    search: f.search,
    leads,
    items,
    offset: f.offset,
    exportTotal,
    stageCount,
    columns,
    facetValues: f.facetValues,
    assignedTo: f.assignedTo,
    selection,
    readOnly,
    activeViewId: f.activeViewId,
  });

  const readAhead = useReadAhead(usePrefetchLead(session));
  const kit = useLeadRowKit({
    session,
    href,
    items,
    columns,
    rows,
    mayEditLead,
    members,
    readOnly,
    canCall,
    followUp,
    selection,
    setSelection,
    filtered: f.filtered,
    askTerm: f.askTerm,
    onClearFilters: f.clearFilters,
    stageCount,
    readAhead,
  });

  const nameFor = (leadId: string) => {
    const lead = items.find((row) => row.id === leadId);
    return lead ? (lead.name ?? lead.phone_e164) : null;
  };

  const exportNote =
    exportTotal === null
      ? "These people: name, full phone, then these columns."
      : `${exportTotal === 1 ? "1 person" : `${formatCount(exportTotal)} people`}: name, full phone, then these columns.`;

  const { moreInUse } = f;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const panelId = useId();

  // Table first on every render the server makes; the remembered view arrives after mount,
  // so the first paint never disagrees with the server's HTML.
  const [view, setView] = useState<LeadsView>("table");
  useEffect(() => setView(readView(session.orgSlug)), [session.orgSlug]);
  const chooseView = (next: LeadsView) => {
    setView(next);
    keepView(session.orgSlug, next);
  };
  const desk = view === "desk";
  const needLabel = leads.data?.available_columns.find((column) => column.key === needKey)?.label ?? null;

  const interested = stageCount("interested") ?? 0;
  const reached = stageCount("hot") ?? 0;

  return (
    <PageStack>
      <PageTop
        summaryPending={leads.isLoading}
        // No count until there IS one: "0 leads" while loading is a statement about the
        // business, and the wrong one.
        summary={
          leads.data ? (
            <>
              <b className="tabular-nums">{formatCount(leads.data.total)}</b>{" "}
              {scopeLabel(lens, leads.data.total, stageLabel)}.
              {/* What each stage holds, said only over a list no stage narrows. */}
              {!f.status && interested + reached > 0 ? (
                <>
                  {" "}
                  {[
                    interested > 0 ? `${formatCount(interested)} at ${stageLabel("interested")}` : null,
                    reached > 0 ? `${formatCount(reached)} at ${stageLabel("hot")}` : null,
                  ]
                    .filter(Boolean)
                    .join(", ")}
                  .
                </>
              ) : null}{" "}
              <span className="inline-flex align-middle">
                <InfoTip label="these counts" align="end">
                  <p>
                    {narrowedBeyondStatus(lens)
                      ? "Stage counts follow your other filters."
                      : `Stage counts cover every ${nouns.lead}.`}
                  </p>
                  <p>Columns follow what your agent captures.</p>
                </InfoTip>
              </span>
            </>
          ) : undefined
        }
        actions={
          <>
            <AskAssistant
              size="md"
              prompt={
                selection.wholeQuery || selection.ids.length > 0
                  ? `Summarise the ${nouns.leads} I've ticked and tell me who to call first.`
                  : `Summarise the ${nouns.leads} on this screen and tell me who to call first.`
              }
            />
            <ExportLeads
              status={exporting.status}
              // WITHOUT `ask`. The API refuses a lens carrying a question on the export
              // (`_ASK_CANNOT_BE_EXPORTED`): a ranking is not "the whole filtered set" the file
              // promises. The button is disabled with that sentence, so this is the belt.
              onExport={() => exporting.run({ ...lens, ask: undefined })}
              mayExport={mayExport}
              ranked={Boolean(f.askTerm)}
              refusal={exportRefused}
              note={exportNote}
            />
          </>
        }
      />
      <Panel className="space-y-2 empty:hidden">
        <RestrictionNote reason={exportRefused} />
        <RestrictionNote reason={mayEditLead.reason} />
      </Panel>

      <Panel className="space-y-3">
        <LeadsToolbar
          askExample={eg.leadSearch}
          search={f.search}
          onSearch={f.setSearch}
          ask={f.ask}
          onAsk={(value) => {
            f.setAsk(value);
            if (value === "") f.setAskTerm("");
          }}
          onAskSubmit={() => {
            f.setAskTerm(f.ask.trim());
            f.setOffset(0);
          }}
          leads={leads}
          // What the table is SHOWING: the server's resolved list once it has answered, so a
          // column the server dropped is not shown ticked.
          chosenColumns={leads.data?.columns.map((c) => c.key) ?? lens.columns}
          onColumns={f.setChosenColumns}
          filtersOpen={filtersOpen}
          onFiltersOpen={setFiltersOpen}
          filtersInUse={(f.askTerm ? 1 : 0) + moreInUse}
          filtersPanelIds={`${panelId}-find ${panelId}-more`}
        />

        {/* STAGE, with the server's count for each beside it — the one filter a client
          uses most, and the stage tally in the same place. */}
        <div className="flex flex-wrap items-start justify-between gap-3">
          <SegmentedControl
            label="Filter by status"
            value={f.status ?? ""}
            onValueChange={(next) => f.setStatus(next === "" ? undefined : next)}
            options={[
              { value: "", label: "All" },
              ...STATUSES.map((s) => ({
                value: s,
                label: stageLabel(s),
                dot: stageDot(s),
                count: leads.data ? formatCount(stageCount(s)) : undefined,
              })),
            ]}
            className={desk ? "hidden!" : "min-w-0 max-sm:hidden!"}
          />
          {/* L3-12: seven stages do not fit 375px, and a strip scrolled sideways hides the
            stages a client looks for most. A phone gets the native picker instead, with
            the same counts; `display: none` keeps only one of the two in the page. */}
          <label className={desk ? "hidden" : "flex min-w-0 flex-1 basis-36 items-center gap-2 text-meta text-ink-muted sm:hidden"}>
            Stage
            <select
              value={f.status ?? ""}
              onChange={(e) => f.setStatus(e.target.value === "" ? undefined : e.target.value)}
              className={`${FIELD_INLINE} w-full min-w-0`}
            >
              <option value="">All</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {stageLabel(s)}
                  {leads.data ? ` (${formatCount(stageCount(s))})` : ""}
                </option>
              ))}
            </select>
          </label>
          <SegmentedControl
            label="Show as"
            value={view}
            onValueChange={(next) => chooseView(next === "desk" ? "desk" : "table")}
            options={[
              { value: "table", label: "Table" },
              { value: "desk", label: "Desk" },
            ]}
          />
        </div>

        {f.campaignId && (
          <div role="group" aria-label="Campaign filter" className="flex flex-wrap items-center gap-2">
            <FilterChip label={`One campaign's ${nouns.leads}`} active onClick={() => f.setCampaignId(undefined)} />
            <button type="button" className={TEXT_ACTION} onClick={() => f.setCampaignId(undefined)}>
              Show all {nouns.leads}
            </button>
          </div>
        )}

        <div id={`${panelId}-more`} className={filtersOpen ? undefined : "hidden sm:block"}>
          <MoreFilters
            inUse={moreInUse}
            myUserId={myUserId}
            assignedToMe={f.assignedTo !== undefined}
            onAssignedToMe={(on) => f.setAssignedTo(on ? myUserId : undefined)}
            impersonating={me.data?.impersonating}
            facets={facets}
            facetValues={f.facetValues}
            onFacetValues={f.setFacetValues}
            calls={f.callFilters(capturedFieldsOf(leads.data))}
            views={savedViews}
            activeViewId={f.activeViewId}
            canSaveView={mayApplyView.allowed}
            saveViewReason={mayApplyView.reason}
            onApplyView={(view) => f.applyView(view, myUserId)}
            viewFilters={f.viewFilters}
            columns={f.chosenColumns ?? null}
          />
        </div>

        {/* WHAT THE ROWS ARE when a question is in force: a ranked table looks exactly like
          a filtered one. `semantic_truncated` is the server's own "is this all of them". */}
        {f.askTerm && leads.data && (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-ink-muted">
            <p className="min-w-0 [overflow-wrap:anywhere]">
              Best matches for <span className="font-medium text-ink">&ldquo;{f.askTerm}&rdquo;</span>
              {leads.data.semantic_truncated ? ". There may be more." : ""}
            </p>
            <InfoTip label="this ranking" align="start">
              <p>Ranked by how closely each lead&rsquo;s answers match.</p>
              <p>Names, numbers and dates aren&rsquo;t searched here.</p>
              <p>Use the search box and filters for those.</p>
            </InfoTip>
            <button
              type="button"
              className={TEXT_ACTION}
              onClick={() => {
                f.setAsk("");
                f.setAskTerm("");
              }}
            >
              Clear question
            </button>
          </div>
        )}

        {/* Which agent rings a person from this table, and the checks every such call passes:
          beside the rows it qualifies, and never folded away. */}
        <DialerPicker
          unavailable={unavailable}
          canCall={canCall}
          dialers={dialers}
          selectedAgentId={selectedAgentId}
          onSelect={setAgentId}
        />

        <BulkActionBar
          selection={selection}
          // `undefined` while unknown: the confirmation states how many rows it changes,
          // and a manufactured 0 there is the one number nobody would question (§52).
          filteredTotal={leads.data?.total}
          pageSize={items.length}
          members={members.data}
          canWrite={mayEditLead.allowed}
          writeReason={mayEditLead.reason}
          runStatus={bulkRun.status}
          error={bulk.error}
          result={bulkResult}
          nameFor={nameFor}
          onSelectWholeQuery={() => setSelection({ ids: [], wholeQuery: true })}
          onClear={() => setSelection(EMPTY_SELECTION)}
          onDismissResult={() => setBulkResult(null)}
          renderPlan={(planId) => (
            <PlanCard session={session} planId={planId} onDismiss={() => setBulkResult(null)} />
          )}
          onRun={(body) =>
            bulk.mutate(
              { lens, body },
              {
                onSuccess: (result) => {
                  setBulkResult(result);
                  // The selection is spent; leaving it ticked invites a second run.
                  setSelection(EMPTY_SELECTION);
                },
              },
            )
          }
        />

        <AddToCampaign
          session={session}
          slug={session.orgSlug}
          href={href}
          selection={selection}
          lens={lens}
          filteredTotal={leads.data?.total}
          canAdd={mayDispatch.allowed}
          addReason={mayDispatch.reason}
          renderPlan={(planId, onDismiss) => (
            <PlanCard session={session} planId={planId} onDismiss={onDismiss} />
          )}
          onAdded={() => setSelection(EMPTY_SELECTION)}
        />

        <StartFollowUp
          session={session}
          slug={session.orgSlug}
          href={href}
          selection={selection}
          lens={lens}
          filteredTotal={leads.data?.total}
          canStart={mayDispatch.allowed}
          startReason={mayDispatch.reason}
          renderPlan={(planId, onDismiss) => (
            <PlanCard session={session} planId={planId} onDismiss={onDismiss} />
          )}
          onStarted={() => setSelection(EMPTY_SELECTION)}
        />

        {leads.error && <ProblemNotice what={leads.data ? undefined : `Your ${nouns.leads} did not load.`} error={leads.error} onRetry={() => leads.refetch()} />}
        {/* The team list failing leaves the rows fine and only the owner picker dead. */}
        {members.error != null && <ProblemNotice error={members.error} onRetry={() => void members.refetch()} />}

        {/* Loading and failure are one answer for both views. `leads.data` can survive a
          failed REFETCH and those rows are real, so the guard is on data, not on error. */}
        {desk ? null : leads.isLoading ? (
          <Skeleton rows={6} label={`Loading your ${nouns.leads}`} />
        ) : !leads.data ? null : (
          <LeadTable
            kit={kit}
            partialNote={
              leads.data.total > items.length
                ? `Sorted within this page's ${formatCount(items.length)} leads.`
                : undefined
            }
          />
        )}
        {!desk && (
          <LeadsFooter
            leads={leads}
            items={items}
            offset={f.offset}
            lens={lens}
            onOffsetChange={f.setOffset}
          />
        )}
      </Panel>

      {/* On the canvas, not in the panel: each stage is a column of its own. */}
      {desk ? (
        <LeadDesk
          session={session}
          lens={{ ...lens, status: undefined, columns: undefined }}
          rows={rows}
          readOnly={readOnly}
          readOnlyReason={mayEditLead.reason}
          needKey={needKey}
          needLabel={needLabel}
          hrefFor={kit.hrefFor}
          onOpenStage={(stage) => {
            chooseView("table");
            f.setStatus(stage);
          }}
        />
      ) : null}

      {followUp.dialogs}
    </PageStack>
  );
}
