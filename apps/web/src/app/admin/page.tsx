"use client";

import { EmptySketch } from "@/components/console/emptySketch";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ChevronDown, Plus } from "lucide-react";

import { useAdminAccess, type AdminAccess } from "@/app/admin/access";
import { CreditLeft } from "@/components/admin/credit";
import {
  HAIRLINE_LIST,
  LIST_HEAD,
  OffsetPager,
  PagedRows,
  StatusPill,
  sentenceCase,
} from "@/components/admin/kit";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { TEXT_ACTION } from "@/components/console/section";
import { PinnedCards } from "@/components/copilot/PinnedCards";
import { adminSession } from "@/lib/api/admin";
import { RowMenu } from "@/components/arc/menu";
import { SearchField } from "@/components/arc/search-field";
import {
  FIELD_INLINE,
  FilterChip,
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  ScrollRegion,
  Skeleton,
  formatCount,
  formatIST,
  istDateStamp,
} from "@/components/ui";
import { formatDateShort } from "@/components/arc/ist-dates";
import {
  DIRECTORY_PAGE_SIZE,
  planLabel,
  useTenants,
  type DirectorySort,
  type TenantDirectoryQuery,
  type TenantSummary,
} from "@/lib/api/admin";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";
import { holdRule } from "@/lib/api/holds";
import { viewAsHref } from "@/lib/api/session";
import { useBusinessTypeLabel } from "@/lib/businessTypes";
import { lookup } from "@/lib/lookup";

import { NoOwnerAccounts } from "./NoOwnerAccounts";
import { PanelBoundary } from "./PanelBoundary";
import { TENANT_STATUS_TONE } from "./tenants/[tenantId]/statePill";

/**
 * The client directory — who our clients are, and which of them is in trouble.
 *
 * `/admin/health` answers "which account needs me this week" and this one answers "who
 * are they at all", which is why this screen lists everybody including the healthy and
 * the health board lists nobody who is fine.
 *
 * The honesty rule the design pass had to survive here is the same one the client
 * dashboard states: every number comes from the API or is not shown. The old header read
 * `{tenants.data?.length ?? 0} accounts`, which printed "0 accounts · health at a glance"
 * while the request was in flight AND after it failed — an operator glancing at a
 * console that says they have no clients has been told something false in the calmest
 * possible voice. The count now renders only from a list that arrived, and a failed read
 * renders the refusal instead of an empty table, because an empty table IS the sentence
 * "you have no clients".
 *
 * Hard rule 6: this is a CROSS-TENANT screen and it carries accounts only — a name, a
 * slug, counts, and the gates that hold them. No phone number, no person, no reviewer
 * prose; everything identifying stays behind the permission that opens the account.
 */

/**
 * May this session create a client? — the server's own answer, plus this screen's own
 * precondition.
 *
 * The permission half is `useAdminAccess` (`@/app/admin/access`) reading
 * `GET /v1/admin/me`: `POST /v1/admin/tenants` is `admin:tenants` (`admin/routes.py`), and
 * the identity document says whether this operator holds it. This screen used to derive
 * that from a 403 on its own directory read — sound, because the list and the create
 * carry the identical permission, but it could only answer AFTER a request had failed, it
 * answered for no other permission, and it was the second of three different mechanisms
 * for one question. The identity endpoint replaced all three.
 *
 * The second half is NOT about permissions and does not move: a directory that could not
 * be read is a directory whose slug collisions we cannot see, so the button stays dead
 * while the list is missing whatever the reason. "You may not" and "we could not find
 * out" are different sentences, and only one of them is about the operator.
 *
 * Not exported: a Next.js page module may only export the default and the framework's own
 * named exports, so this is asserted through the DOM.
 */
function createAccess(
  access: AdminAccess,
  query: { error: unknown; isLoading: boolean },
): { allowed: boolean; reason: string | null } {
  // Identity first: it is the only half that can say the refusal is about the OPERATOR,
  // and while it is unknown it already returns `allowed: false` with no sentence.
  if (!access.allowed) return { allowed: false, reason: access.reason };
  // One sentence for every read failure, 403 included. The old code split them so a 403
  // could name `admin:tenants`; the identity read answers that question above now, and a
  // 403 arriving HERE while the identity says the permission is held is not an
  // authorization fact this screen can explain — the `ProblemNotice` shows what the
  // server actually said.
  if (query.error) {
    return {
      allowed: false,
      reason:
        "Can't add clients until the list loads.",
    };
  }
  if (query.isLoading) return { allowed: false, reason: null };
  return { allowed: true, reason: null };
}

/**
 * The statuses and billing motions the directory may be narrowed by.
 *
 * Spelled here and sent as-is. The API declares the same two sets as `Literal`s, refuses
 * anything else by name, and `tests/admin_account_management_test.py` holds THOSE against
 * the database's own CHECK constraints — so the wire is guarded at both ends and a chip
 * for a status the column cannot hold would be refused rather than silently matching
 * nothing.
 *
 * THIS PAIR IS THE UNGUARDED LINK, and it is unguarded only until the OpenAPI snapshot
 * is regenerated: the generated `schema.d.ts` carries those `Literal`s as unions, and
 * typing these as `TenantDirectoryQuery["status"]` is what closes it. Until then a value
 * added to the API and not to this list is a filter an operator cannot reach.
 */
const STATUS_FILTERS = ["prospect", "onboarding", "active", "suspended", "churned"] as const;
// One pricing model since D-707: every account buys prepaid credits. The tiers that remain
// say how the account was opened (by us, by an online signup, or as a free trial).
const PLAN_FILTERS = ["prepaid", "self_serve", "trial"] as const;

const SORT_LABELS: Record<DirectorySort, string> = {
  recent: "Newest first",
  oldest: "Oldest first",
  name: "Name A–Z",
  name_desc: "Name Z–A",
};

export default function AdminClientsPage() {
  const [q, setQ] = useState("");
  /**
   * What the SERVER is asked for, which lags what is typed by a short pause.
   *
   * The search box drives the query key, so an undebounced value is one request — and one
   * server-side scan that opens a tenant session per matching account — per keystroke.
   * `SearchField`'s `onSearch` settles it (300ms, at once on Enter and on clear): the input
   * itself stays instant, and only the request waits.
   */
  const [term, setTerm] = useState("");
  const [status, setStatus] = useState("");
  const [planTier, setPlanTier] = useState("");
  const [sort, setSort] = useState<DirectorySort>("recent");
  const [offset, setOffset] = useState(0);
  const [more, setMore] = useState(false);

  const query: TenantDirectoryQuery = { q: term, status, planTier, sort, offset };
  const tenants = useTenants(query);
  const page = tenants.data;
  const rows = page?.rows;
  // From the TERM, not the box: while a search is still settling the screen is showing
  // the previous answer, and calling it "narrowed" would swap the empty state under the
  // reader's cursor a beat before the rows arrive.
  const narrowed = Boolean(term || status || planTier);
  /**
   * A page past the end. The one-minute poll re-reads the page this screen is on, so a
   * colleague closing accounts can shrink the set under an operator on page two: the
   * answer is then no rows over a total that still has some, which rendered "No clients
   * yet" above "Showing 26–25 of 25". Step back to the last page that exists.
   */
  const pastTheEnd = Boolean(page && page.rows.length === 0 && page.total > 0 && page.offset > 0);
  useEffect(() => {
    if (pastTheEnd && page) {
      setOffset(Math.floor((page.total - 1) / DIRECTORY_PAGE_SIZE) * DIRECTORY_PAGE_SIZE);
    }
  }, [pastTheEnd, page]);

  /**
   * Every change to what is being ASKED sends the reader back to the first page.
   *
   * Without this, narrowing a nine-page list while on page four asks the server for rows
   * 75-100 of a set that now has three, and the operator is shown an empty table over a
   * count that says four matched. The one place the offset survives is the sort, which
   * is why that is not routed through here — reordering a list you are paging is a
   * request to see the same set differently, not a different set.
   */
  function narrow(apply: () => void) {
    apply();
    setOffset(0);
  }

  const mayCreate = useAdminAccess("admin:tenants", "create clients");
  const create = createAccess(mayCreate, tenants);

  /*
   * THE DIRECTORY, DECLARED TO THE SCREEN ASSISTANT.
   *
   * COUNTS ONLY, AND NOT ONE ROW. This is the console's widest cross-tenant screen — every
   * client the platform has, on one table — so the shape of the declaration is decided by
   * hard rule 1 rather than by what would be convenient: a roster in the prompt would put
   * every client's name, slug and call volume into a conversation the operator is having
   * about one of them, and the model would then answer questions about the others. The
   * counts describe the SHAPE of what is on screen ("nine accounts, two of them held"),
   * which is what an operator asks about here, and they identify nobody.
   *
   * The header sentence already refuses to print a count from a list that did not arrive,
   * for the reason the module docstring gives, and this declaration inherits that refusal
   * rather than restating it as a zero.
   */
  useCopilotSurface({
    route: "/admin",
    title: "Clients",
    realm: "admin",
    fields: [],
    facts: rows && page
      ? [
          {
            key: "accounts",
            // THE MATCHING TOTAL, and the label says which number this is. The screen
            // shows one page now, so "accounts listed" would be the page size — and an
            // assistant told there are 25 clients on a platform with 312 would answer
            // questions about the platform from the size of a window onto it.
            label: narrowed
              ? "Client accounts matching the current search and filters"
              : "Client accounts on the platform",
            value: String(page.total),
          },
          {
            key: "page",
            label: "Accounts on the page being read",
            value: String(rows.length),
          },
          {
            key: "active",
            label: "Accounts with status active, on this page",
            value: String(rows.filter((tenant) => tenant.status === "active").length),
          },
          {
            key: "capped",
            label: "Accounts at their spend ceiling on this page (outbound refused pre-dispatch)",
            value: String(rows.filter((tenant) => tenant.capped).length),
          },
          {
            key: "held",
            label: "Accounts held for a human decision, on this page",
            value: String(rows.filter((tenant) => tenant.holds.length > 0).length),
          },
          {
            key: "may_create",
            label: "May this operator create a client",
            value: create.allowed ? "yes" : "no",
          },
        ]
      : [
          {
            key: "directory",
            label: "The client directory",
            value: tenants.error ? "could not be read" : "still loading",
          },
        ],
    apply: noFill,
  });

  return (
    <PageStack>
      <PageTop
        // Only from a page that ARRIVED, and the MATCHING total rather than the rows on
        // screen: a count is the most trusted thing on a directory and the cheapest to get
        // wrong. Nothing while loading or after a failed read — "0 accounts" is a claim.
        summary={
          page ? (
            <>
              <b>{formatCount(page.total)}</b> {page.total === 1 ? "account" : "accounts"}
              {narrowed ? " match" : ""}.
            </>
          ) : undefined
        }
        summaryPending={tenants.isLoading}
        actions={
          // Gated on `admin:tenants` from the identity read (see `createAccess`): a dead
          // control rather than a link to a form that will refuse the submission.
          create.allowed ? (
            <Link href="/admin/new" className={PRIMARY_BUTTON}>
              <Plus aria-hidden className="h-4 w-4" />
              New client
            </Link>
          ) : (
            <span aria-disabled className={`${PRIMARY_BUTTON} cursor-not-allowed opacity-50`}>
              <Plus aria-hidden className="h-4 w-4" />
              New client
            </span>
          )
        }
      />

      <RestrictionNote reason={create.reason} />

      {/* Each in a boundary of its own: one chart that cannot be drawn must not take the list of
          clients down with it. */}
      <PanelBoundary title="Accounts with no owner">
        <NoOwnerAccounts />
      </PanelBoundary>

      <Panel className="space-y-4">
      {/* THE SEARCH AND THE FILTERS ARE THE SERVER'S: the roster is paged, so a filter over
          the loaded page would narrow 25 accounts and claim to have searched the platform. */}
      <div className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <SearchField
            label="Search clients by name or slug"
            hideLabel
            slashToFocus
            value={q}
            onValueChange={setQ}
            onSearch={(settled) => narrow(() => setTerm(settled.trim()))}
            placeholder="Search by name or slug"
            className="min-w-0 flex-1 basis-60"
          />
          <label className="min-w-0 max-sm:w-full">
            <span className="sr-only">Sort</span>
            <select
              value={sort}
              onChange={(event) => setSort(event.target.value as DirectorySort)}
              className={`${FIELD_INLINE} max-sm:w-full`}
            >
              {(Object.keys(SORT_LABELS) as DirectorySort[]).map((value) => (
                <option key={value} value={value}>
                  {SORT_LABELS[value]}
                </option>
              ))}
            </select>
          </label>
        </div>
        {/* State is what a list of clients is narrowed by; the account type waits behind a press,
            and the button says when it is on. Each row scrolls behind an edge shadow on a phone,
            the only cue a hidden scrollbar leaves. */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <ScrollRegion label="Filter clients" className="-mx-1 min-w-0 px-1 [scrollbar-width:none] max-sm:scroll-shadow-x">
            <div className="flex w-max items-center gap-1.5 sm:w-auto sm:flex-wrap">
              <FilterChip label="Any state" active={!status} onClick={() => narrow(() => setStatus(""))} />
              {STATUS_FILTERS.map((value) => (
                <FilterChip
                  key={value}
                  label={sentenceCase(value)}
                  active={status === value}
                  onClick={() => narrow(() => setStatus(status === value ? "" : value))}
                />
              ))}
            </div>
          </ScrollRegion>
          <button
            type="button"
            className={`${TEXT_ACTION} sm:mx-0`}
            aria-expanded={more}
            aria-controls="clients-more-filters"
            onClick={() => setMore((was) => !was)}
          >
            {planTier ? "More filters (1 on)" : "More filters"}
            <ChevronDown aria-hidden className={`h-4 w-4 motion-safe:transition-transform ${more ? "rotate-180" : ""}`} />
          </button>
        </div>
        <div id="clients-more-filters" hidden={!more}>
          <ScrollRegion label="Filter by account type" className="-mx-1 px-1 [scrollbar-width:none] max-sm:scroll-shadow-x">
            <div className="flex w-max items-center gap-1.5 sm:w-auto sm:flex-wrap">
              <FilterChip label="Any account type" active={!planTier} onClick={() => narrow(() => setPlanTier(""))} />
              {PLAN_FILTERS.map((value) => (
                <FilterChip
                  key={value}
                  label={planLabel(value)}
                  active={planTier === value}
                  onClick={() => narrow(() => setPlanTier(planTier === value ? "" : value))}
                />
              ))}
            </div>
          </ScrollRegion>
        </div>
      </div>

      {tenants.error && (
        <ProblemNotice
          error={tenants.error}
          what="Client list did not load."
          onRetry={() => void tenants.refetch()}
        />
      )}

      <div>
        {tenants.isLoading || pastTheEnd ? (
          <Skeleton rows={5} />
        ) : tenants.error ? null : !rows ? (
          /* Deliberately NOT the empty state: "there are no clients" is a claim about the
             world that a parked read is not evidence for. */
          <p className="text-body text-ink-muted">
            Client list did not load.
          </p>
        ) : rows.length === 0 ? (
          /* Two empty states, two facts: "nothing matched" is about the search; "no
             clients yet" is about the platform. */
          narrowed ? (
            <EmptyState
              variant="filtered"
              message="No account matches this search."
              clearLabel="Clear the search and filters"
              onClear={() =>
                narrow(() => {
                  setQ("");
                  setTerm("");
                  setStatus("");
                  setPlanTier("");
                })
              }
            />
          ) : (
            <EmptyState
              message="No clients yet."
              hint="New clients show up here."
              illustration={
                <EmptySketch kind="leads" />
              }
            />
          )
        ) : (
          // A TABLE ON EVERY WIDTH (founder, 10 Oct 2026): on a phone it scrolls sideways
          // with a shadow at the clipped edge rather than stacking each client into a card,
          // so an operator compares the same columns on any screen.
          <PagedRows busy={tenants.isPlaceholderData}>
          <ScrollRegion label="Clients" className="scroll-shadow-x relative -mx-2 px-2">
            <div className="min-w-[646px]">
            {/* Column labels for a sighted reader. Each cell below names itself to a screen
                reader, so this row is decoration and is hidden from assistive technology. */}
            <div aria-hidden className={`grid gap-x-2.5 pb-2 ${ROW_GRID} ${LIST_HEAD}`}>
              <span>Client</span>
              <span>Plan</span>
              <span>Status</span>
              <span>Credit left</span>
              <span>Last call</span>
              <span />
            </div>
            <ul aria-label="Clients" className={`${HAIRLINE_LIST} -mb-3`}>
              {rows.map((tenant) => (
                <ClientRow key={tenant.id} tenant={tenant} />
              ))}
            </ul>
            </div>
          </ScrollRegion>
          </PagedRows>
        )}
      </div>

      {/* Says WHICH rows are on screen: "26-50 of 312" is what an operator reads back on a
          support call, and it cannot be off by one the way a derived page index can. */}
      {page && page.rows.length > 0 && page.total > page.rows.length && (
        <OffsetPager
          offset={page.offset}
          shown={page.rows.length}
          total={page.total}
          pageSize={DIRECTORY_PAGE_SIZE}
          busy={tenants.isPlaceholderData}
          onOffset={setOffset}
        />
      )}
      </Panel>

      {/* The charts operators kept from the assistant (D-934); nothing until one is pinned. After
          the list: above it, two charts pushed every client under the fold. */}
      <PanelBoundary title="Pinned charts">
        <PinnedCards session={adminSession()} realm="admin" canEdit />
      </PanelBoundary>
    </PageStack>
  );
}

/** The IST calendar day an account was created, "3 Nov 2026"; null when unknown. */
function addedOn(createdAt: string | null | undefined): string | null {
  if (!createdAt) return null;
  const at = new Date(createdAt);
  if (Number.isNaN(at.getTime())) return null;
  return formatDateShort(istDateStamp(at));
}

/**
 * Client · plan · status and flags · credit left · last call · menu.
 *
 * The flexible tracks have content floors rather than `minmax(0,…)`: credit left is
 * "Studio 1,200 min" on one unbreakable line, and a zero floor let it paint over the next
 * column. Floors and gaps sum to 646px, the list's `min-w`, which is under the 650px a
 * panel has in a 1024px window beside the open sidebar and a classic scrollbar — so a
 * desktop never scrolls this list sideways, and a phone does, behind the edge shadow.
 */
const ROW_GRID =
  "grid-cols-[minmax(7.5rem,1.3fr)_6rem_minmax(6.5rem,1fr)_minmax(8.5rem,1fr)_minmax(6.5rem,0.7fr)_2.25rem]";

/**
 * One client, one row (founder, 10 Oct 2026): name, plan, status with its flags, credit left
 * (minutes first, rupees second), last call. Hard rule 6: a cross-tenant screen carries
 * accounts only — a name, a slug, figures and the gates holding them; nothing that
 * identifies a person.
 */
function ClientRow({ tenant }: { tenant: TenantSummary }) {
  const labelOf = useBusinessTypeLabel();
  const typeLabel = tenant.vertical_template ? labelOf(tenant.vertical_template) : "";
  return (
    <li
      className={`relative isolate grid items-center gap-x-2.5 py-3 before:pointer-events-none before:absolute before:-inset-x-2 before:inset-y-0 before:z-below before:rounded-md before:transition-colors before:duration-(--duration-fast) hover:before:bg-ink/[0.03] ${ROW_GRID}`}
    >
      <div className="min-w-0">
        <Link
          href={`/admin/tenants/${tenant.id}`}
          className="block rounded-sm text-body font-semibold text-ink [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:flex touch:min-h-11 touch:items-center"
        >
          {tenant.name}
        </Link>
        <div className="text-meta text-ink-muted [overflow-wrap:anywhere]">
          /c/{tenant.slug}
          {typeLabel ? ` · ${typeLabel}` : ""}
          {/* What the default and "oldest" sorts order by. Without it a newest-first list
              reads as unsorted against the columns on the row. */}
          {addedOn(tenant.created_at) ? ` · added ${addedOn(tenant.created_at)}` : ""}
        </div>
      </div>
      <div className="col-start-6 row-start-1 justify-self-end">
        <RowMenu
          label={tenant.name}
          items={[
            { id: "open", label: "Open", href: `/admin/tenants/${tenant.id}` },
            {
              // The marker selects the impersonating credential and grants nothing
              // (lib/api/session.tsx); everything viewed and changed is logged.
              id: "view-as",
              label: "View as client",
              href: viewAsHref(tenant.slug),
            },
          ]}
        />
      </div>
      {/* A trial is the one plan an operator acts on (convert it), so it alone takes the
          info tone; the label still says it in words. */}
      <div
        className={`col-start-2 row-start-1 text-body ${tenant.plan_tier === "trial" ? "font-semibold text-info" : "text-ink"}`}
      >
        <span className="sr-only">Plan: </span>
        {planLabel(tenant.plan_tier)}
      </div>
      <div className="col-start-3 row-start-1 flex flex-wrap items-center gap-1">
        <StatusPill tone={lookup(TENANT_STATUS_TONE, tenant.status) ?? "neutral"}>
          {sentenceCase(tenant.status)}
        </StatusPill>
        {/* Outbound is refused pre-dispatch at the ceiling (TRD §9). */}
        {tenant.capped && <StatusPill tone="stop">Capped</StatusPill>}
        {/* The R-11 gates from `read_tenant_holds` — the same list the hold queue is built
            from — linking to that queue, where the remedy lives. */}
        {tenant.holds.map((rule) => (
          <Link
            key={rule}
            href="/admin/holds"
            title="On hold. Open the holds list"
            className="rounded-[7px] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:inline-flex touch:min-h-11 touch:items-center"
          >
            <StatusPill tone="warn">{holdRule(rule)?.label ?? rule}</StatusPill>
          </Link>
        ))}
      </div>
      <div className="col-start-4 row-start-1 text-body">
        <span className="sr-only">Credit left: </span>
        <CreditLeft credit={tenant} />
      </div>
      <div className="col-start-5 row-start-1 text-meta text-ink-muted">
        <span className="sr-only">Last call </span>
        {formatIST(tenant.last_call_at)}
      </div>
    </li>
  );
}
