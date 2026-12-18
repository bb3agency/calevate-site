"use client";

import { RowLink } from "@/components/console/checklist";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { useEffect, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { configHref } from "@/app/admin/ops/config/configSections";
import { lookup } from "@/lib/lookup";
import { StatusPill } from "@/components/admin/kit";
import { AskAssistant } from "@/components/copilot/AskAssistant";
import { PipMark } from "@/components/illustration/pip";
import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { EmptyState } from "@/components/console/emptyState";
import { FoldPanel } from "@/components/console/foldPanel";
import { InfoTip } from "@/components/console/infoTip";
import { Metric } from "@/components/console/metric";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import {
  FIELD,
  FIELD_LABEL,
  MonoValue,
  NOTICE_BAR,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatIST,
  type NoticeTone,
} from "@/components/ui";
import {
  HEALER_LIST_LIMIT,
  useHealerActions,
  useHealerIncidents,
  useHealerOverview,
  usePostStatus,
  useResolveIncident,
  useRetryIncident,
  type HealerAction,
  type HealerIncident,
  type HealerOverview,
  type StatusComponentKey,
} from "@/lib/api/opsHealer";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { resetIfSettled } from "@/app/admin/resetIfSettled";

const COMPONENTS: { value: StatusComponentKey; label: string }[] = [
  { value: "calls", label: "Phone calls" },
  { value: "numbers", label: "Phone numbers" },
  { value: "dashboard", label: "Dashboard" },
  { value: "assistant", label: "Pip" },
];

/**
 * The pill on an incident. The sentence beside it (`progress`) and the problem's own words
 * (`kind`) come from the API's catalogue (`apps/api/healer/wording.py`), so this screen
 * never turns a code into words itself.
 */
const STATE_PILL: Record<HealerIncident["state"], { text: string; tone: NoticeTone }> = {
  open: { text: "Just found", tone: "neutral" },
  mitigated: { text: "Being fixed", tone: "info" },
  escalated: { text: "Needs you", tone: "warn" },
  resolved: { text: "Closed", tone: "ok" },
};

/** The ledger's steps (`healer/ledger.Step`); a step not listed shows as itself. */
const STEP_WORDS: Record<string, string> = {
  schedule: "Ran its scheduled check",
  act: "Tried a repair",
  verify: "Checked the repair",
  undo: "Undid a change",
  escalate: "Handed it to you",
  protect: "Held the line",
  restore: "Gave the line back",
  notify: "Sent a notice",
  propose: "Suggested a fix to the client",
  decide: "Recorded a decision",
};

const OUTCOME_WORDS: Record<HealerAction["outcome"], string> = {
  ok: "done",
  failed: "failed",
  skipped: "skipped",
  refused: "refused",
  shadow: "dry run, not done",
};

/**
 * The auto-healer, for the operator, as Pip's own repair work (D-776): whether it is on,
 * where pages go, what it is working on, what each playbook may do, and everything it did.
 * Each open problem hands Pip its ref, so the operator can ask Pip to investigate and fix it
 * through Pip's confirmed actions. The kill switches are console
 * settings (`healer_enabled`, `healer_paused_playbooks`); this screen shows them and links
 * to where they are changed rather than being a second writer.
 */
export function HealerScreen() {
  const access = useAdminAccess("ops:manage", "read and steer the auto-healer");
  const overview = useHealerOverview();
  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && overview.isLoading}
        summary={
          <>
            <PipMark size={18} className="mr-1.5 inline-block align-[-3px]" />
            {overview.data ? (
              <>
                <b>
                  {overview.data.escalated_incidents}{" "}
                  {overview.data.escalated_incidents === 1 ? "problem is" : "problems are"}
                </b>{" "}
                waiting for you. {ASSISTANT_NAME} made <b>{overview.data.metrics.actions} repairs</b> in the last{" "}
                {overview.data.metrics.days} days.{" "}
              </>
            ) : null}
            {ASSISTANT_NAME} watches the platform: the problems it found, what it fixed on its own, and what
            needs you.
          </>
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : (
        <>
          {/* The problems are the work; the figures, set-up notices and the status page stand beside them. */}
          <PageColumns
            side={
              <>
                {overview.error != null && (
                  <Panel>
                    <ProblemNotice error={overview.error} onRetry={() => overview.refetch()} />
                  </Panel>
                )}
                {overview.isLoading ? (
                  <Panel>
                    <Skeleton rows={4} label="Loading the auto-healer" />
                  </Panel>
                ) : overview.data ? (
                  <Overview data={overview.data} />
                ) : null}
                <StatusPost />
              </>
            }
          >
            <Incidents />
          </PageColumns>
          <Ledger titles={playbookTitles(overview.data)} />
          {overview.data && <Playbooks data={overview.data} />}
        </>
      )}
    </PageStack>
  );
}

function playbookTitles(data: HealerOverview | undefined): Record<string, string> {
  return Object.fromEntries((data?.playbooks ?? []).map((p) => [p.key, p.title]));
}

function Overview({ data }: { data: HealerOverview }) {
  const paging = data.paging;
  const whatsappReady =
    paging.whatsapp_available &&
    paging.whatsapp_enabled &&
    paging.founder_number_set &&
    paging.founder_number_from_console;
  const pausedRepairs = data.playbooks.filter((p) => p.paused).length;
  return (
    <>
    <div className="flex flex-col gap-3 empty:hidden">
      {!data.enabled && (
        <NoticeBox
          tone="stop"
          title="The auto-healer is switched off"
          action={<RowLink href={configHref("healer", { setting: "healer_enabled" })}>Turn on in configuration</RowLink>}
          info="Only the agent settings check runs, because it also enforces the AI disclosure. Detection and notices carry on."
          infoLabel="a switched-off healer"
        >
          No repair, line hold or scheduled sweep runs on its own.
        </NoticeBox>
      )}
      {!whatsappReady && (
        <NoticeBox
          tone="warn"
          title="Pages go by email only"
        >
          <p>
            {!paging.whatsapp_available
              ? `WhatsApp is not set up on this deployment (${paging.whatsapp_reason ?? "no reason given"}).`
              : !paging.whatsapp_enabled
                ? "WhatsApp sending is switched off in configuration."
                : !paging.founder_number_set
                  ? "No founder WhatsApp number is set."
                  : "The WhatsApp number is set only in the server environment. Set it in configuration."}
            {!paging.email_set && " No alert email is set either: pages reach nobody."}
          </p>
        </NoticeBox>
      )}
      {data.line_forwarding === "best_effort" && (
        <NoticeBox tone="warn" title="A held line is passed on by the agent itself">
          <p>
            Only our own Plivo numbers on Bolna forward to the backup phone. Others rely on the
            agent handing callers over, which a broken agent may not do.
          </p>
        </NoticeBox>
      )}
      {data.unknown_paused.length > 0 && (
        <NoticeBox tone="warn" title="Some paused playbooks do not exist">
          <p>
            The paused list names {data.unknown_paused.join(", ")}, which no playbook is
            called. Check the spelling in configuration.
          </p>
        </NoticeBox>
      )}
      {data.shadow.length > 0 && (
        <NoticeBox tone="warn" title="Some repairs only record">
          <p>
            {data.shadow.join(", ")} write what they would do and change nothing.
          </p>
        </NoticeBox>
      )}
    </div>
    <Panel>
      <div className="grid grid-cols-2 gap-x-4 gap-y-5">
        <Metric
          label={`Repairs, last ${data.metrics.days} days`}
          value={data.metrics.actions}
          hint={`${data.metrics.failed} failed, ${data.metrics.undone} undone, ${data.metrics.shadow} dry run.`}
        />
        <Metric
          label="Problems that came back"
          value={data.metrics.recurrences}
          tone={data.metrics.recurrences > 0 ? "warn" : "default"}
          hint="Opened again soon after one like it closed."
        />
        <Metric
          label="Open problems"
          value={data.open_incidents}
          hint="Not closed yet, including any waiting for you."
        />
        <Metric
          label="Waiting for you"
          value={data.escalated_incidents}
          tone={data.escalated_incidents > 0 ? "warn" : "default"}
          hint={`${ASSISTANT_NAME} could not fix these on its own.`}
        />
        <Metric
          label="Repairs switched off"
          value={pausedRepairs}
          className="col-span-2"
          hint={
            data.enabled
              ? "Paused in configuration, so they do not run."
              : "The whole auto-healer is off."
          }
        />
      </div>
    </Panel>
    </>
  );
}

function Incidents() {
  const incidents = useHealerIncidents();
  const retry = useRetryIncident();
  const retryFeedback = useActionFeedback(retry, {
    errorTitle: "Could not ask for a fresh check",
    successToast: "Checking again on the next minute's run",
  });
  const resolve = useResolveIncident();
  const resolveFeedback = useActionFeedback(resolve, {
    errorDisplay: "inline",
    successToast: "Marked as handled",
  });
  const [resolving, setResolving] = useState<HealerIncident | null>(null);
  // A success closes the dialog; the toast above says what happened.
  useEffect(() => {
    if (resolveFeedback.status === "success") setResolving(null);
  }, [resolveFeedback.status]);
  return (
    <Section panel title="Problems">
      {incidents.error != null && (
        <ProblemNotice error={incidents.error} onRetry={() => incidents.refetch()} />
      )}
      {incidents.isLoading ? (
        <Skeleton rows={3} label="Loading problems" />
      ) : !incidents.data ? null : incidents.data.items.length === 0 ? (
        <EmptyState message="Nothing in the last 7 days." />
      ) : (
        <ul className="divide-y divide-line">
          {incidents.data.items.map((incident) => (
            <IncidentRow
              key={incident.id}
              incident={incident}
              // One mutation serves every row, so only the row it was pressed on shows it.
              retryStatus={retry.variables === incident.id ? retryFeedback.status : "idle"}
              retryWaitingFor={
                retry.isPending && retry.variables !== incident.id ? "Waiting for the other check to start." : null
              }
              onRetry={() => retryFeedback.run(incident.id)}
              onResolve={() => setResolving(incident)}
            />
          ))}
        </ul>
      )}
      {incidents.data?.more && (
        <p className="mt-2 text-meta text-ink-muted">
          Showing the {HEALER_LIST_LIMIT} most recent problems of the last 7 days; there are more.
        </p>
      )}
      {resolving && (
        <ConfirmDialog
          title="Mark this as handled?"
          confirmLabel="Mark as handled"
          pendingLabel="Marking…"
          status={resolveFeedback.status}
          error={resolve.error}
          onCancel={() => {
            resetIfSettled(resolve);
            setResolving(null);
          }}
          onConfirm={() => resolveFeedback.run(resolving.id)}
        >
          Any line it is holding is given back and any campaign it paused is resumed. Do this
          only once the cause is fixed.
        </ConfirmDialog>
      )}
    </Section>
  );
}

function IncidentRow({
  incident,
  retryStatus,
  retryWaitingFor,
  onRetry,
  onResolve,
}: {
  incident: HealerIncident;
  retryStatus: FeedbackStatus;
  /** Set while another row's check is out: the rows share one write. */
  retryWaitingFor: string | null;
  onRetry: () => void;
  onResolve: () => void;
}) {
  const pill = STATE_PILL[incident.state];
  const { kind } = incident;
  return (
    <li className="space-y-1.5 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
        <div className="min-w-0 flex-1 basis-56">
          <p className="text-meta text-ink-muted">
            {incident.group}
            {incident.engine_label && <> · {incident.engine_label}</>}
          </p>
          <div className="flex items-center gap-1">
            <p className="min-w-0 text-body font-semibold text-ink">{kind.title}</p>
            <InfoTip label={kind.title}>
              <p>{kind.meaning}</p>
              <p>
                <span className="font-medium text-ink">What to do: </span>
                {kind.next_step}
              </p>
              <p>
                Code for logs: <MonoValue>{incident.trigger_code}</MonoValue>
              </p>
            </InfoTip>
          </div>
        </div>
        <StatusPill tone={pill.tone}>{pill.text}</StatusPill>
      </div>
      <p className="text-meta text-ink-muted">
        {incident.progress} · Found {formatIST(incident.opened_at)}
        {incident.resolved_at && <> · Closed {formatIST(incident.resolved_at)}</>}
        {incident.public && <> · On the status page</>}
      </p>
      {incident.postmortem && (
        <details className="text-meta text-ink">
          <summary className="cursor-pointer text-ink-muted">What happened</summary>
          <p className="mt-1 whitespace-pre-line">{incident.postmortem}</p>
        </details>
      )}
      {incident.finding && incident.resolved_at === null && (
        <p
          data-notice="neutral"
          className={`border-l-2 py-1 pl-3 text-meta text-ink ${NOTICE_BAR.neutral}`}
        >
          <span className="font-medium">{ASSISTANT_NAME} found: </span>
          {incident.finding}
        </p>
      )}
      {incident.state === "escalated" && (
        <p className="text-meta text-ink">
          <span className="font-medium">What to do: </span>
          {kind.next_step}
        </p>
      )}
      {incident.resolved_at === null && <StatusNotice incident={incident} />}
      {incident.resolved_at === null && (
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <AskAssistant label={`Ask ${ASSISTANT_NAME} to fix this`} prompt={fixPrompt(incident)} />
          {incident.automatic && (
            <ActionButton
              variant="secondary-sm"
              status={retryStatus}
              waitingFor={retryWaitingFor}
              successLabel="Asked"
              onClick={onRetry}
            >
              Check again now
            </ActionButton>
          )}
          <button type="button" className={SECONDARY_BUTTON_SM} onClick={onResolve}>
            Mark as handled
          </button>
          <InfoTip label={`the buttons for ${kind.title}`}>
            {incident.automatic && (
              <p>
                <span className="font-medium text-ink">Check again now</span> runs this
                problem&apos;s next step on the healer&apos;s next minute&apos;s check instead
                of waiting. If the problem has cleared it closes; if a repair try is left, it
                repairs again.
              </p>
            )}
            <p>
              <span className="font-medium text-ink">Ask {ASSISTANT_NAME} to fix this</span>{" "}
              opens {ASSISTANT_NAME} with this problem. It reads the trail and the evidence,
              explains it, and suggests the fix; nothing changes until you confirm.
            </p>
            <p>
              <span className="font-medium text-ink">Mark as handled</span> closes it. Any
              line it is holding is given back and any campaign it paused is resumed, so do
              this only once the cause is fixed. You confirm first.
            </p>
          </InfoTip>
        </div>
      )}
    </li>
  );
}

/** What the "Ask Pip to fix this" button writes in Pip's ask box; the ref is what Pip's healer
 *  tools look the problem up by. */
export function fixPrompt(incident: HealerIncident): string {
  return `Look into the healer problem “${incident.kind.title}” (ref ${incident.ref}) and fix what you can.`;
}

/**
 * An open problem's notice on the public status page: post it, change what it says, or take
 * it off while the problem is still open. Closing the problem ("Mark as handled") is what
 * ends a notice for good; this is for a notice that is wrong now, such as the outage
 * playbook's automatic one once the scope is known (runbooks/auto-healer.md §3).
 */
function StatusNotice({ incident }: { incident: HealerIncident }) {
  const post = usePostStatus();
  const feedback = useActionFeedback(post, {
    errorDisplay: "inline",
    successToast: "Status page updated",
  });
  const [editing, setEditing] = useState<"post" | "remove" | null>(null);
  const [title, setTitle] = useState("");
  const [component, setComponent] = useState<StatusComponentKey>(incident.component ?? "calls");
  useEffect(() => {
    if (feedback.status === "success") setEditing(null);
  }, [feedback.status]);
  const open = (next: "post" | "remove") => {
    resetIfSettled(post);
    setTitle(incident.public_title ?? "");
    setComponent(incident.component ?? "calls");
    setEditing(next);
  };
  const close = () => {
    resetIfSettled(post);
    setEditing(null);
  };
  const trimmed = title.trim();
  return (
    <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-meta">
      {incident.public ? (
        <>
          <p className="text-ink">
            On the status page: <span className="font-medium">“{incident.public_title}”</span>
          </p>
          <button type="button" className={TEXT_ACTION} onClick={() => open("post")}>
            Change what the public reads
          </button>
          <button type="button" className={TEXT_ACTION} onClick={() => open("remove")}>
            Take it off the status page
          </button>
        </>
      ) : (
        <button type="button" className={TEXT_ACTION} onClick={() => open("post")}>
          Show on the status page
        </button>
      )}
      {editing === "post" && (
        <ConfirmDialog
          title={incident.public ? "Change the status page notice" : "Show this on the status page"}
          confirmLabel={incident.public ? "Change it" : "Post it"}
          pendingLabel="Posting…"
          status={feedback.status}
          confirmDisabled={trimmed.length < 3}
          error={post.error}
          onCancel={close}
          onConfirm={() =>
            feedback.run({ incidentId: incident.id, title: trimmed, component })
          }
        >
          <p>The public reads this at whybvoice.com/status. Name no client and no supplier.</p>
          <label className="mt-3 block">
            <span className={FIELD_LABEL}>What the public reads</span>
            <input
              className={FIELD}
              value={title}
              maxLength={120}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label className="mt-3 block">
            <span className={FIELD_LABEL}>Which part</span>
            <select
              className={FIELD}
              value={component}
              onChange={(event) => setComponent(event.target.value as StatusComponentKey)}
            >
              {COMPONENTS.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
        </ConfirmDialog>
      )}
      {editing === "remove" && (
        <ConfirmDialog
          title="Take this off the status page?"
          confirmLabel="Take it off"
          pendingLabel="Taking it off…"
          status={feedback.status}
          error={post.error}
          onCancel={close}
          onConfirm={() => feedback.run({ incidentId: incident.id, title: null, component })}
        >
          The public stops seeing this notice. The problem itself stays open here.
        </ConfirmDialog>
      )}
    </div>
  );
}

function StatusPost() {
  const post = usePostStatus();
  const postFeedback = useActionFeedback(post, { errorDisplay: "inline" });
  const [title, setTitle] = useState("");
  const [component, setComponent] = useState<StatusComponentKey>("calls");
  return (
    // Used a few times a year, so it is one line beside the problems until somebody needs it.
    <FoldPanel title="Post on the status page" defaultOpen={false}>
      <form
        noValidate
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (title.trim().length < 3) return;
          post.mutate(
            { incidentId: null, title: title.trim(), component },
            { onSuccess: () => setTitle("") },
          );
        }}
      >
        <p className="text-body text-ink-muted">
          The public reads this at whybvoice.com/status. Name no client and no supplier.
        </p>
        <label className="block">
          <span className={FIELD_LABEL}>What the public reads</span>
          <input
            className={FIELD}
            value={title}
            maxLength={120}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Some calls are not connecting"
          />
        </label>
        <label className="block">
          <span className={FIELD_LABEL}>Which part</span>
          <select
            className={FIELD}
            value={component}
            onChange={(event) => setComponent(event.target.value as StatusComponentKey)}
          >
            {COMPONENTS.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
        {post.error != null && <ProblemNotice error={post.error} />}
        <ActionButton
          type="submit"
          status={postFeedback.status}
          disabled={title.trim().length < 3}
          pendingLabel="Posting…"
          successLabel="Posted"
        >
          Post
        </ActionButton>
      </form>
    </FoldPanel>
  );
}

function Playbooks({ data }: { data: HealerOverview }) {
  const off = data.playbooks.filter((p) => p.automatic && p.paused).length;
  return (
    <FoldPanel
      title={`What ${ASSISTANT_NAME} can fix on its own`}
      aside={
        off > 0 ? <StatusPill tone="warn">{off} switched off</StatusPill> : data.playbooks.length
      }
      defaultOpen={false}
    >
      <ul className="divide-y divide-line">
        {data.playbooks.map((p) => (
          <li key={p.key} className="space-y-1 py-3 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-body font-semibold text-ink">
                {p.title} <MonoValue className="text-meta font-normal text-ink-muted">{p.key}</MonoValue>
              </p>
              <StatusPill tone={p.paused ? "warn" : "neutral"}>
                {!p.automatic ? "Tells you only" : p.paused ? "Switched off" : p.pausable ? "On" : "Always on"}
              </StatusPill>
            </div>
            <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-meta text-ink-muted sm:grid-cols-[8rem_minmax(0,1fr)]">
              <dt className="font-medium text-ink">Does</dt>
              <dd>{p.action}</dd>
              <dt className="font-medium text-ink">How it checks</dt>
              <dd>{p.verify}</dd>
              <dt className="font-medium text-ink">Undo</dt>
              <dd>{p.undo}</dd>
              {p.automatic && (
                <>
                  <dt className="font-medium text-ink">Limits</dt>
                  <dd>
                    {p.max_attempts} tr{p.max_attempts === 1 ? "y" : "ies"},{" "}
                    {Math.round(p.cooldown_s / 60)} min apart · a mistake could reach{" "}
                    {p.blast_radius === "tenant"
                      ? "one client"
                      : p.blast_radius === "platform"
                        ? "every client"
                        : "one agent"}
                    {p.job && <> · runs on a schedule</>}
                  </dd>
                </>
              )}
              {p.woken_by.length > 0 && (
                <>
                  <dt className="font-medium text-ink">Starts when</dt>
                  <dd className="break-words">{p.woken_by.map((k) => k.title).join("; ")}</dd>
                </>
              )}
            </dl>
          </li>
        ))}
      </ul>
    </FoldPanel>
  );
}

function Ledger({ titles }: { titles: Record<string, string> }) {
  const actions = useHealerActions(null);
  return (
    <FoldPanel
      // Keyed on the outcome, so a read that fails opens the fold: an error is never hidden.
      key={actions.error == null ? "log" : "failed"}
      title={`What ${ASSISTANT_NAME} did`}
      aside={
        actions.error != null ? (
          <StatusPill tone="stop">Could not be read</StatusPill>
        ) : actions.data && actions.data.items.length > 0 ? (
          `${actions.data.items.length}${actions.data.more ? "+" : ""}`
        ) : undefined
      }
      defaultOpen={actions.error != null}
    >
      {actions.error != null && (
        <ProblemNotice error={actions.error} onRetry={() => actions.refetch()} />
      )}
      {actions.isLoading ? (
        <Skeleton rows={3} label="Loading what it did" />
      ) : !actions.data ? null : actions.data.items.length === 0 ? (
        <EmptyState message="Nothing recorded yet." />
      ) : (
        <ul className="divide-y divide-line text-body">
          {actions.data.items.map((a) => (
            <li key={a.id} className="py-2 first:pt-0 last:pb-0">
              <p className="text-ink">
                {lookup(titles, a.playbook) ?? a.playbook}: {lookup(STEP_WORDS, a.step) ?? a.step},{" "}
                <span className={a.outcome === "failed" ? "font-semibold text-danger" : ""}>
                  {lookup(OUTCOME_WORDS, a.outcome) ?? a.outcome}
                </span>
                {a.actor_type !== "healer" && <> (by a person)</>}
              </p>
              <p className="break-words text-meta text-ink-muted">
                {formatIST(a.at)}
                {a.detail && (
                  <>
                    {" "}
                    · <MonoValue className="text-meta">{a.detail}</MonoValue>
                  </>
                )}
              </p>
            </li>
          ))}
        </ul>
      )}
      {actions.data?.more && (
        <p className="mt-2 text-meta text-ink-muted">
          Showing the {HEALER_LIST_LIMIT} most recent; older ones are not listed.
        </p>
      )}
    </FoldPanel>
  );
}
