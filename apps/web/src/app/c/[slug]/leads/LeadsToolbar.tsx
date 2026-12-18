"use client";

import { Download, SlidersHorizontal } from "lucide-react";

import { ActionButton, type FeedbackStatus } from "@/components/arc/feedback";
import { SearchField } from "@/components/arc/search-field";

import { InfoTip } from "@/components/console/infoTip";
import { FIELD_INLINE, SECONDARY_BUTTON } from "@/components/ui";

import { type LeadList } from "@/lib/api/leads";

import { ColumnChooser } from "./ColumnChooser";

/**
 * TAKE AWAY the rows and columns on screen, as a file. It stands at the top of the page.
 *
 * Fetched, not linked: the endpoint authenticates from the session headers, which a browser
 * navigation does not send, so a plain `<a>` answers 401. It takes the same lens as the table, so
 * the file is what the screen is showing.
 *
 * Gated on the permission the route requires: this is the one endpoint where a client's contact
 * list leaves us with full phone numbers, so it needs `calls:read_raw` (owner, never `staff`) and
 * every download is audited. The button previews the server's answer and never replaces it. The
 * refusal is also printed on the screen (`RestrictionNote`), because a disabled button's `title`
 * is unreachable by keyboard and on touch.
 */
export function ExportLeads({
  status,
  onExport,
  mayExport,
  ranked,
  refusal,
  note,
}: {
  /** The export's state, from the screen's `useActionFeedback`. */
  status: FeedbackStatus;
  onExport: () => void;
  mayExport: boolean;
  /** A question is in force: a ranking is not the whole filtered set the file promises. */
  ranked: boolean;
  /** Why the export is refused (`leadsTable.exportRefusal`), or null. */
  refusal: string | null;
  /** What the file holds, in a sentence, behind the ⓘ beside the button. */
  note: string;
}) {
  return (
    <span className="inline-flex items-center gap-1">
      <ActionButton
        variant="secondary"
        status={status}
        pendingLabel="Preparing…"
        successLabel="Downloaded"
        disabled={!mayExport || ranked}
        onClick={onExport}
        className="max-sm:flex-1"
        title={refusal ?? (mayExport ? "Downloads these leads with full phone numbers." : "Checking you can export…")}
      >
        <Download aria-hidden className="h-3.5 w-3.5" />
        Export CSV
      </ActionButton>
      <InfoTip label="the CSV export" align="end">
        <p>{note}</p>
      </InfoTip>
    </span>
  );
}

/**
 * FIND AND SHAPE — the strip above the table: the controls that decide WHICH rows and WHICH
 * columns.
 *
 * ON A PHONE ONLY SEARCH STAYS OUT. The question box and Columns fold behind one "Filters"
 * button, together with the screen's
 * "More filters" (`filtersPanelIds` names both regions), so the first lead row sits under
 * the search and stage controls instead of under a screen of controls. The button counts
 * the filters in force, so a closed panel never hides that rows are narrowed. From `sm`
 * the panel is always open and the button is gone. It is CSS, not a width check, so the
 * table and every control render at every width.
 */
export function LeadsToolbar({
  search,
  onSearch,
  ask,
  onAsk,
  onAskSubmit,
  leads,
  chosenColumns,
  onColumns,
  askExample,
  filtersOpen,
  onFiltersOpen,
  filtersInUse,
  filtersPanelIds,
}: {
  search: string;
  onSearch: (value: string) => void;
  ask: string;
  onAsk: (value: string) => void;
  onAskSubmit: () => void;
  leads: { data: LeadList | undefined; error: unknown };
  chosenColumns: string[] | undefined;
  onColumns: (columns: string[] | undefined) => void;
  /** A request in this business's own words, for the search placeholder. */
  askExample: string;
  /** Whether the phone's folded panel is open. Ignored from `sm`, where it always is. */
  filtersOpen: boolean;
  onFiltersOpen: (open: boolean) => void;
  /** Filters narrowing the rows that live inside the panel (not stage, which stays out). */
  filtersInUse: number;
  /** Space-separated ids of every region the button shows, for `aria-controls`. */
  filtersPanelIds: string;
}) {
  const [panelId] = filtersPanelIds.split(" ");
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="min-w-0 flex-1 sm:w-56 sm:flex-none">
        {/* The lens debounces what reaches the API (`useLeadsLens`), so every keystroke
              goes to it. The API caps `search` at 60 characters and 422s beyond it. */}
        <SearchField
          label="Search leads"
          hideLabel
          value={search}
          onValueChange={onSearch}
          maxLength={60}
          placeholder="Name or last digits"
          slashToFocus
        />
      </div>

      <button
        type="button"
        aria-expanded={filtersOpen}
        aria-controls={filtersPanelIds}
        onClick={() => onFiltersOpen(!filtersOpen)}
        className={`${SECONDARY_BUTTON} shrink-0 aria-expanded:bg-ink/[0.06] sm:hidden`}
      >
        <SlidersHorizontal aria-hidden className="h-3.5 w-3.5" />
        Filters
        {filtersInUse > 0 ? <span className="tabular-nums text-ink-muted">· {filtersInUse}</span> : null}
      </button>

      <div
        id={panelId}
        className={`${filtersOpen ? "flex" : "hidden"} w-full flex-wrap items-center gap-2 sm:flex sm:w-auto sm:flex-1`}
      >

        {/* THE QUESTION BOX (D-504). A FORM, not a debounced input, and the difference is
            money: each submission buys one embedding against this account's AI ceiling,
            so it fires when the person says so. `type="search"` gives the browser's own
            clear affordance, and clearing it returns the table to the ordinary filtered
            list because `askTerm` is what the lens reads. */}
        <form
          className="relative w-full sm:w-auto sm:min-w-[18rem] sm:flex-1 lg:max-w-md"
          /* See `SavedViewBar`: the browser never refuses a form on a client screen,
             including the ones with no rule for it to refuse on. */
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            onAskSubmit();
          }}
        >
          <input
            type="search"
            value={ask}
            // Clearing the box clears the search. Anything else leaves a person
            // looking at ranked rows with an empty box and no way to explain them.
            onChange={(e) => onAsk(e.target.value)}
            maxLength={2000}
            enterKeyHint="search"
            aria-label="Find leads by what they asked for"
            placeholder={`What did they ask for? e.g. ${askExample}`}
            className={`${FIELD_INLINE} w-full`}
          />
        </form>

        <div className="flex flex-wrap items-center gap-2 sm:ml-auto">
          {/* It decides what the table shows AND what the CSV holds; its own heading says so. */}
          <ColumnChooser
            available={leads.data?.available_columns}
            chosen={chosenColumns}
            onChange={onColumns}
            unavailableReason={
              leads.error
                ? "Couldn't load columns. Reload to try again."
                : null
            }
          />
        </div>
      </div>
    </div>
  );
}
