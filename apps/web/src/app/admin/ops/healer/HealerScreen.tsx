"use client";

import Link from "next/link";
import { useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { configHref } from "@/app/admin/ops/config/configSections";
import { StatusPill } from "@/components/admin/kit";
import { PipMark } from "@/components/illustration/pip";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { FoldPanel } from "@/components/console/foldPanel";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import {
  FIELD,
  FIELD_LABEL,
  MonoValue,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  formatCount,
} from "@/components/ui";
import { Why } from "@/components/why";
import {
  useHealerOverview,
  useHealerResults,
  usePostStatus,
  type HealerOverview,
  type StatusComponentKey,
} from "@/lib/api/opsHealer";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";

import { Checks, Results } from "./Results";
import { Problems } from "./Problems";
import { STATUS_COMPONENTS } from "./StatusNotice";

/**
 * The auto-healer, for the operator, as Pip's own repair work (D-776): the problems that need
 * a person now and the one button each takes, what came of its work over the last week, its
 * scheduled checks in a line each, and what each playbook may do. The kill switches are
 * console settings (`healer_enabled`, `healer_paused_playbooks`); this screen shows them and
 * links to where they are changed rather than being a second writer.
 */
export function HealerScreen() {
  const access = useAdminAccess("ops:manage", "read and steer the auto-healer");
  const overview = useHealerOverview();
  const results = useHealerResults();
  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && (overview.isLoading || results.isLoading)}
        summary={
          <>
            <PipMark size={18} className="mr-1.5 inline-block align-[-3px]" />
            {overview.data && <Needs data={overview.data} />}
            {results.data && (
              <>
                In the last {results.data.days} days {ASSISTANT_NAME} repaired{" "}
                <b>{formatCount(results.data.counts.repaired)}</b> and closed{" "}
                <b>{formatCount(results.data.counts.closed)}</b> more.
              </>
            )}
            {!overview.data && !results.data && `What ${ASSISTANT_NAME} repairs on its own, and what it needs you for.`}
          </>
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : (
        <>
          {/* The problems are the work; what limits the healer and its week stand beside them. */}
          <PageColumns
            side={
              <>
                {overview.error != null && (
                  <Panel>
                    <ProblemNotice error={overview.error} onRetry={() => overview.refetch()} />
                  </Panel>
                )}
                {overview.data && <SetUpNotices data={overview.data} />}
                <Checks query={results} />
                <StatusPost />
              </>
            }
          >
            <Problems />
            <Results query={results} />
          </PageColumns>
          {overview.data && <Playbooks data={overview.data} />}
        </>
      )}
    </PageStack>
  );
}

/** How many problems are the reader's to act on now, and how many only wait. */
function Needs({ data }: { data: HealerOverview }) {
  const yours = data.escalated_incidents;
  const waiting = data.waiting_incidents;
  return (
    <>
      {yours === 0 ? (
        <b>Nothing needs you now</b>
      ) : (
        <>
          <b>{formatCount(yours)}</b> {yours === 1 ? "problem needs" : "problems need"} you now
        </>
      )}
      {waiting > 0 && <>, {formatCount(waiting)} {waiting === 1 ? "waits" : "wait"} for something else</>}.{" "}
    </>
  );
}

type Paging = HealerOverview["paging"];

/** What keeps alarm pages off WhatsApp, in words, with the one setting that is missing. */
function whatsappMissing(paging: Paging): { says: string; label: string; href: string } {
  if (!paging.whatsapp_available) {
    switch (paging.whatsapp_reason) {
      case "cloud_api_access_token_missing":
        return {
          says: "WhatsApp's access token is not saved.",
          label: "Save the token",
          href: configHref("credentials", { credential: "whatsapp_cloud_access_token" }),
        };
      case "cloud_api_phone_number_id_missing":
        return {
          says: "The WhatsApp number we send from is not set.",
          label: "Set the number",
          href: configHref("notifications", { setting: "whatsapp_cloud_phone_number_id" }),
        };
      default:
        return {
          says: "WhatsApp is not set up yet.",
          label: "Set up WhatsApp",
          href: configHref("notifications", { setting: "whatsapp_provider" }),
        };
    }
  }
  if (!paging.whatsapp_enabled) {
    return {
      says: "WhatsApp sending is switched off.",
      label: "Turn it on",
      href: configHref("notifications", { setting: "whatsapp_enabled" }),
    };
  }
  return {
    says: paging.founder_number_set
      ? "Your WhatsApp number is set only on the server. Save it here too."
      : "Your WhatsApp number is not set.",
    label: "Set your number",
    href: configHref("healer", { setting: "healer_founder_whatsapp" }),
  };
}

/** What stops or limits the healer right now; draws nothing when nothing does. */
function SetUpNotices({ data }: { data: HealerOverview }) {
  const paging = data.paging;
  const whatsappReady =
    paging.whatsapp_available &&
    paging.whatsapp_enabled &&
    paging.founder_number_set &&
    paging.founder_number_from_console;
  const missing = whatsappMissing(paging);
  const titleOf = (key: string) => data.playbooks.find((p) => p.key === key)?.title ?? key;
  return (
    <div className="flex flex-col gap-3 empty:hidden">
      {!data.enabled && (
        <NoticeBox
          tone="stop"
          title="The auto-healer is switched off"
          action={<Link href={configHref("healer", { setting: "healer_enabled" })} className={SECONDARY_BUTTON_SM}>Turn it on</Link>}
          info="Only the agent settings check runs, because it also enforces the AI disclosure. Detection and notices carry on."
          infoLabel="a switched-off healer"
        >
          No repair, line hold or scheduled sweep runs on its own.
        </NoticeBox>
      )}
      {!whatsappReady && (
        <NoticeBox
          tone="warn"
          title={paging.email_set ? "Alarm pages reach you by email only" : "Alarm pages reach nobody"}
          action={<Link href={missing.href} className={SECONDARY_BUTTON_SM}>{missing.label}</Link>}
        >
          <p>
            {missing.says}
            {!paging.email_set && " No alert email is set either."}
          </p>
          {paging.whatsapp_reason && (
            <Why className="mt-1">
              <p>
                The server says <MonoValue>{paging.whatsapp_reason}</MonoValue>.
              </p>
            </Why>
          )}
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
            {data.shadow.map(titleOf).join(", ")}: they write what they would do and change nothing.
          </p>
        </NoticeBox>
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
            {STATUS_COMPONENTS.map((c) => (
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
