"use client";

import Link from "next/link";

import { ButtonGroup } from "@/components/arc/button-group";
import { useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { NO_DIALER_REASON, NO_DIALER_SETUP, useFollowUpActions } from "@/components/calls/followUpActions";

import {
  FIELD,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatIST,
  formatISTStamp,
  formatPhone,
  MonoValue,
} from "@/components/ui";
import { CopyButton } from "@/components/interior/copy-button";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { ResultChip } from "@/components/console/resultChip";
import { Section } from "@/components/console/section";
import { canDialOut } from "@/lib/agentState";
import { useAgents } from "@/lib/api/agents";
import { useLeadNouns } from "@/lib/businessCapabilities";
import { useMe, useWriteAccess } from "@/lib/api/hooks";
import { useEditLead, useLead, useLeadTimeline, useMembers } from "@/lib/api/leads";
import { useStageLabel, useStageLabels } from "@/lib/api/leadStages";
import { useClientRealm } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";
import { calledTimes, leadNextStep, leadTitle, sourceLabel, stageSetBy } from "@/lib/leadLabels";
import { stageResult } from "@/lib/resultTone";

import { AssigneeSelect } from "../AssigneeSelect";
import { STATUSES, StatusSelect } from "../StatusSelect";
import { LeadCallPermission, type LeadCall } from "./LeadCallPermission";
import { LeadCaptured } from "./LeadCaptured";
import { LeadTimeline } from "./LeadTimeline";

/** A select's label with its save state beside it: the select itself cannot carry a face. */
function FieldHead({ label, status }: { label: string; status: FeedbackStatus }) {
  return (
    <span className="flex items-center gap-2 text-meta font-medium text-ink-muted">
      {label}
      <span role="status" className="font-normal text-ink-faint">
        {status === "pending" ? "Saving…" : status === "success" ? "Saved" : ""}
      </span>
    </span>
  );
}

/** How many events one page of the history holds. The API caps this at 100. */
const TIMELINE_LIMIT = 50;

/**
 * One lead, and the thing this product could not previously show anybody: its HISTORY.
 *
 * `lead_events` has been written since M1 by six producers across three deployables —
 * the status change, the blocked dial, every call, every hot-lead alert, every WhatsApp
 * attempt, every spent campaign ladder — and the only reader was an aggregate query
 * behind the needs-attention badge. "We called them twice, WhatsApp was refused, the
 * campaign gave up" was on record and invisible to the person it is about. This screen
 * is that record.
 *
 * What it must never do, in the order the damage runs:
 *
 * 1. **Put the number in a URL.** It is PRINTED in full (D-436) — this is the screen a
 *    receptionist rings back from — but a path or a query string reaches browser
 *    history, referrers and access logs, and that is hard rule 6 and unchanged. The
 *    timeline carries no number at all: the API projects each event into prose rather
 *    than serializing the payload.
 * 2. **Render an empty history over a failed read.** "Nothing has happened to this lead"
 *    and "we could not read what happened to this lead" send an owner in opposite
 *    directions, and only one of them is ever true. Loading is a `Skeleton`, failure is
 *    a `ProblemNotice`, and the empty state renders ONLY where the server said the list
 *    was empty (BUILD-LOG §52).
 * 3. **Let the two requests answer for each other.** The lead and its timeline are
 *    separate reads and either can fail alone: a dead timeline must not blank the
 *    header, and a dead header must not imply the history is gone.
 */

export function LeadDetailScreen({ slug, leadId }: { slug: string; leadId: string }) {
  // `href` keeps the D-22 operator session across in-realm links (session.tsx).
  const { session, href } = useClientRealm();
  const stageLabel = useStageLabel();
  const stageLabels = useStageLabels();
  const lead = useLead(session, leadId);
  const timeline = useLeadTimeline(session, leadId, TIMELINE_LIMIT);
  const members = useMembers(session);
  // ONE mutation for every edit of a lead — the same `useEditLead` the table uses,
  // moved here in the change that replaced `useAssignLead` and `useUpdateLeadStatus`.
  const editLead = useEditLead(session);
  // Each select shows its own "Saving…/Saved" beside its label; a failure is a toast.
  const editing = useActionFeedback(editLead, { errorTitle: "Could not save the change" });
  const editingField = editLead.variables?.edit.status !== undefined ? "status" : "owner";
  const me = useMe(session);
  const agents = useAgents(session);
  const nouns = useLeadNouns();
  const dialer = agents.data?.find(canDialOut);
  const followUp = useFollowUpActions(session, {
    dialerFor: () => (dialer ? { id: dialer.id, name: dialer.name } : null),
    noDialerReason:
      agents.error != null
        ? "Couldn't load your agents. Reload to call."
        : !agents.data
          ? "Checking your agents…"
          : undefined,
  });
  const mayAssign = useWriteAccess(session, "leads:write", "change who owns a lead");

  // The history, flattened across the loaded pages. Deduped by id: newest-first plus
  // offset paging means an event landing mid-read shifts rows across a page boundary,
  // and a duplicate key would crash the list over a customer doing business.
  const seen = new Set<string>();
  const events = (timeline.data?.pages ?? [])
    .flatMap((page) => page.items)
    .filter((event) => (seen.has(event.id) ? false : (seen.add(event.id), true)));
  const spokenCalls: LeadCall[] = [
    ...new Map(
      events.flatMap((event) => (event.call_id ? [[event.call_id, { id: event.call_id, at: event.occurred_at }]] : [])),
    ).values(),
  ];
  // The server restates the whole history's size on every page; the newest answer wins.
  const timelineTotal = timeline.data?.pages.at(-1)?.total;

  /*
   * THIS LEAD, DECLARED TO THE ASSISTANT (`lib/copilot/registry.ts`).
   *
   * A LEAD IS A PERSON, so the only thing about them that leaves this browser is their
   * ID. Not `name`, not `phone_e164`, not `assigned_to_name`, and not one line of the
   * timeline — a timeline entry quotes what was said on a call. What IS declared is the
   * case around them: which stage, which source, how many calls, whether it is a repeat
   * caller, how much history there is. That is the vocabulary of "should I chase this
   * one", which is the question this screen is opened with.
   *
   * The STAGE is the one writable control: it is a fixed enum (`STATUSES`), it is what the
   * screen's own select writes, and moving a lead to "won" is exactly the small act a
   * person wants done while they read. `apply` goes through the SAME `editLead` mutation
   * the select does — never a DOM write — so the optimistic update, the failure toast and
   * the permission refusal all behave identically whoever pressed it.
   */
  useCopilotSurface({
    route: "/c/{slug}/leads/{leadId}",
    title: nouns.Lead,
    realm: "client",
    saves: "immediate",
    fields: [
      {
        id: "lead-status",
        label: "Stage",
        type: "select",
        value: lead.data?.status ?? "",
        options: STATUSES.map((stage) => ({ value: stage, label: stage })),
        writable: lead.data !== undefined && mayAssign.allowed,
        help: "Saves immediately — this control has no separate Save button.",
      },
    ],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: lead.data
          ? "the lead below has loaded"
          : lead.error
            ? "the lead failed to load"
            : "still loading",
      },
      { key: "lead_id", label: "Lead id", value: leadId },
      ...(lead.data
        ? [
          { key: "status", label: "Stage", value: lead.data.status },
          { key: "source", label: "Where the lead came from", value: lead.data.source },
          { key: "call_count", label: "Calls with this lead", value: String(lead.data.call_count) },
          {
            key: "is_repeat_caller",
            label: "Has this person called before?",
            value: lead.data.is_repeat_caller ? "yes" : "no",
          },
          { key: "created_at", label: "First seen (IST)", value: formatISTStamp(lead.data.created_at) },
          { key: "updated_at", label: "Last changed (IST)", value: formatISTStamp(lead.data.updated_at) },
          {
            key: "captured_fields",
            label: "Captured detail names on file (the field names, never their values)",
            value: Object.keys(lead.data.data ?? {}).join(", ") || "none",
          },
          {
            key: "assigned",
            label: "Does this lead have an owner?",
            value: lead.data.assigned_to == null ? "no" : "yes, one team member",
          },
          {
            key: "last_call_id",
            label: "Most recent call id",
            value: lead.data.last_call_id ?? "none",
          },
        ]
        : []),
      { key: "timeline_shown", label: "History entries loaded", value: String(events.length) },
      {
        key: "timeline_total",
        label: "History entries in total",
        value: timelineTotal === undefined ? "not known yet" : String(timelineTotal),
      },
      {
        key: "may_edit",
        label: "May this session change the stage or the owner?",
        value: mayAssign.allowed ? "yes" : "no",
      },
    ],
    apply: (fills) => {
      for (const item of fills) {
        if (item.field_id !== "lead-status" || !mayAssign.allowed) continue;
        // `find`, not `some`: it NARROWS the model's opaque string to the enum the
        // mutation takes, so an unrecognised stage is dropped by the type system rather
        // than cast past it.
        const next = STATUSES.find((stage) => stage === asText(item.value));
        if (next !== undefined && next !== lead.data?.status) {
          editing.run({ leadId, edit: { status: next } });
        }
      }
    },
  });

  const headerActions = lead.data
    ? followUp.groupActions({
      key: lead.data.id,
      name: leadTitle(lead.data),
      phone: lead.data.phone_e164,
      leadId: lead.data.id,
      leadStatus: lead.data.status,
    })
    : [];
  const callHeld = headerActions.find((action) => action.id === "call" && action.disabled);

  const person = lead.data;
  const stageChip = person ? stageResult(person.status) : null;
  const next = person ? leadNextStep(person) : null;
  const history = (
    <LeadTimeline
      session={session}
      leadId={leadId}
      timeline={timeline}
      events={events}
      timelineTotal={timelineTotal}
      impersonating={me.data?.impersonating}
      slug={slug}
      href={href}
    />
  );

  return (
    <PageStack>
      <PageTop
        back={{ href: href(`/c/${slug}/leads`), label: "All people" }}
        title={person ? leadTitle(person) : undefined}
        status={
          person && stageChip ? (
            <>
              <ResultChip family={stageChip.family} mark={stageChip.mark}>
                {stageLabel(person.status)}
              </ResultChip>
              <span className="text-meta text-ink-muted">{stageSetBy(person.status_set_by)}</span>
            </>
          ) : undefined
        }
        summaryPending={lead.isLoading}
        summary={
          person ? (
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {/* IN FULL (D-436) and as text, never an `href` (hard rule 6); the copy button
                  copies the E.164 form. */}
              <span className="inline-flex items-center gap-1 tabular-nums text-ink">
                <MonoValue>{formatPhone(person.phone_e164)}</MonoValue>
                <CopyButton value={person.phone_e164} label="Copy phone number" />
              </span>
              <span role="list" aria-label="About this lead" className="flex flex-wrap gap-1.5">
                {[
                  sourceLabel(person.source),
                  calledTimes(person.call_count) ??
                  `${formatCount(person.call_count)} ${person.call_count === 1 ? "call" : "calls"}`,
                  `Updated ${formatIST(person.updated_at)}`,
                ].map((fact) => (
                  <span
                    key={fact}
                    role="listitem"
                    className="rounded-md border border-line bg-surface px-2 py-0.5 text-meta tabular-nums text-ink-muted"
                  >
                    {fact}
                  </span>
                ))}
              </span>
            </span>
          ) : undefined
        }
        actions={
          person ? (
            <ButtonGroup
              label={`Actions for ${leadTitle(person)}`}
              moreLabel={`More actions for ${leadTitle(person)}`}
              actions={[
                ...headerActions,
                ...(person.last_call_id
                  ? [{ id: "last-call", label: "Open the last call", href: href(`/c/${slug}/calls/${person.last_call_id}`) }]
                  : []),
              ]}
            />
          ) : undefined
        }
      />

      <Panel className="space-y-3 empty:hidden">
        {lead.error ? (
          <ProblemNotice
            what={person ? undefined : `This ${nouns.lead} did not load.`}
            error={lead.error}
            onRetry={() => void lead.refetch()}
          />
        ) : null}
        {/* A held call says why on the page: a disabled button's title is out of reach on
            a phone and to a keyboard. */}
        {callHeld?.hint ? (
          <NoticeBox
            tone="warn"
            action={
              callHeld.hint === NO_DIALER_REASON ? (
                <Link href={href(NO_DIALER_SETUP.path(slug))} className={SECONDARY_BUTTON_SM}>
                  {NO_DIALER_SETUP.label}
                </Link>
              ) : undefined
            }
          >
            {callHeld.hint}
          </NoticeBox>
        ) : null}
        {members.error != null && (
          <ProblemNotice
            what="Your team did not load."
            error={members.error}
            onRetry={() => void members.refetch()}
          />
        )}
        {!lead.isLoading && !person && !lead.error ? (
          // react-query resolved with nothing, which is a broken premise rather than a
          // lead with no content. Say we have nothing rather than describing the lead as
          // having none.
          <NoticeBox
            tone="neutral"
            title="Couldn't load this lead"
            action={
              <span className="flex flex-wrap gap-2">
                <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => void lead.refetch()}>
                  Try again
                </button>
                <Link href={href(`/c/${slug}/leads`)} className={SECONDARY_BUTTON_SM}>
                  Back to leads
                </Link>
              </span>
            }
          />
        ) : null}
      </Panel>

      {lead.isLoading ? (
        <Panel>
          <Skeleton rows={3} />
        </Panel>
      ) : person ? (
        <section aria-label={nouns.Lead}>
          <PageColumns
            sideFirst
            side={
              <>
                {/* The stage and owner are CHANGEABLE here (ux-audit LD1): this page is where the
                    decision is made, with the same shared selects and mutation as the table. */}
                <Section panel title="Where this stands">
                  <div className="space-y-4">
                    {next || person.last_call_headline ? (
                      <dl className="space-y-2">
                        {next && (
                          <div>
                            <dt className="text-meta text-ink-muted">Next step</dt>
                            <dd className="text-body font-semibold text-ink [overflow-wrap:anywhere]">{next}</dd>
                          </div>
                        )}
                        {person.last_call_headline && (
                          <div>
                            <dt className="text-meta text-ink-muted">Last call</dt>
                            <dd className="text-body text-ink [overflow-wrap:anywhere]">{person.last_call_headline}</dd>
                          </div>
                        )}
                      </dl>
                    ) : null}
                    <div className="grid grid-cols-1 gap-3">
                      <div className="flex flex-col gap-1">
                        <FieldHead label="Stage" status={editingField === "status" ? editing.status : "idle"} />
                        <StatusSelect
                          value={person.status}
                          labels={stageLabels}
                          label={`Stage for ${person.name ?? person.phone_e164}`}
                          disabled={!mayAssign.allowed || editLead.isPending}
                          onChange={(next) => editing.run({ leadId, edit: { status: next } })}
                          className={`${FIELD} mt-0`}
                        />
                      </div>
                      <div className="flex flex-col gap-1">
                        <FieldHead label="Owner" status={editingField === "owner" ? editing.status : "idle"} />
                        <AssigneeSelect
                          lead={person}
                          members={members.data}
                          unavailableReason={
                            members.error
                              ? "Couldn't load your team. Reload to change owner."
                              : mayAssign.reason
                          }
                          disabled={!mayAssign.allowed || editLead.isPending}
                          onChange={(userId) => editing.run({ leadId, edit: { assigned_to: userId } })}
                          className={`${FIELD} mt-0`}
                        />
                      </div>
                    </div>
                    <RestrictionNote reason={mayAssign.reason} />
                  </div>
                </Section>
                <LeadCallPermission
                  session={session}
                  leadId={leadId}
                  phone={person.phone_e164}
                  calls={spokenCalls}
                  doNotCallHref={href(`/c/${slug}/do-not-call`)}
                />

              </>
            }
          >
            {/* What the agents captured about this person, under the business's own labels. */}
            <LeadCaptured session={session} leadId={leadId} />
            {history}
          </PageColumns>
        </section>
      ) : (
        history
      )}

      {followUp.dialogs}
    </PageStack>
  );
}
