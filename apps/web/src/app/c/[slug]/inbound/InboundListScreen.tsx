"use client";

/**
 * `/c/{slug}/inbound`: EVERY INBOUND LINE (D-997). A line says what one or more of the
 * business's numbers say when called, in one agent's voice; a draft may have no number yet.
 *
 * One row per line: its agent's mark, the name (a link stretched over the row) with the state
 * beside it, the numbers with today's calls under them (`LineToday`), and the actions at the
 * end: "Call back N" only while someone is waiting, then Open. New line asks only
 * for the agent; the server names the line and the owner renames it on its page.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Plus } from "lucide-react";

import { ActionButton, useActionFeedback, useOnePress } from "@/components/arc/feedback";
import { EmptyState } from "@/components/console/emptyState";
import { AgentMark } from "@/components/console/agentMark";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import {
  FIELD,
  FIELD_LABEL,
  PRIMARY_BUTTON,
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatCountOf,
} from "@/components/ui";
import { useAgents } from "@/lib/api/agents";
import { useWriteAccess } from "@/lib/api/hooks";
import { useCreateInboundLine, useInboundLines, type InboundLine } from "@/lib/api/inboundLines";
import { todayOf, useInboundToday, type InboundToday } from "@/lib/api/inboundToday";
import { useClientRealm } from "@/lib/api/session";

import { FROM_LIST } from "../campaigns/jobBack";
import { CallBackButton, TodayCounts } from "./LineToday";
import { LineStatusPill, numbersText } from "./lineStatus";

export function InboundListScreen({ slug }: { slug: string }) {
  const { session, href } = useClientRealm();
  const lines = useInboundLines(session);
  const today = useInboundToday(session, Boolean(lines.data?.length));
  const write = useWriteAccess(session, "org:manage", "set up inbound lines");
  const refusal = write.allowed ? undefined : (write.reason ?? undefined);
  const [adding, setAdding] = useState(false);

  const newButton = (
    <button
      type="button"
      className={PRIMARY_BUTTON}
      disabled={!write.allowed}
      title={refusal}
      onClick={() => setAdding(true)}
    >
      <Plus aria-hidden className="h-4 w-4" />
      New line
    </button>
  );
  const empty = lines.data !== undefined && lines.data.length === 0;

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            What your numbers say when someone calls.
            {today.data ? <DaySentence today={today.data} /> : null}
          </>
        }
        actions={empty || adding ? undefined : newButton}
      />
      <Panel className="empty:hidden">
        <RestrictionNote reason={write.reason} />
      </Panel>
      {adding && (
        <Panel>
          <NewLineForm slug={slug} onCancel={() => setAdding(false)} />
        </Panel>
      )}

      {lines.isLoading ? (
        <Panel>
          <Skeleton rows={3} label="Loading your inbound lines" />
        </Panel>
      ) : !lines.data ? (
        <Panel>
          <ProblemNotice
            what="Your inbound lines did not load."
            error={lines.error ?? new Error("Your inbound lines did not load.")}
            onRetry={() => void lines.refetch()}
          />
        </Panel>
      ) : empty ? (
        adding ? null : (
          <EmptyState message="No inbound lines yet." action={write.allowed ? newButton : undefined} />
        )
      ) : (
        <Panel>
          <ul aria-label="Your inbound lines" className="divide-y divide-line">
            {lines.data.map((line) => (
              <LineRow
                key={line.id}
                slug={slug}
                line={line}
                today={today.data}
                todayFailed={today.isError}
                href={href(`/c/${slug}/inbound/${line.id}?${FROM_LIST}`)}
              />
            ))}
          </ul>
        </Panel>
      )}
    </PageStack>
  );
}

/** Every line's day added up, from the same counts the rows print. Nothing on a day without a call. */
function DaySentence({ today }: { today: InboundToday }) {
  const sum = (key: "answered" | "call_back" | "missed") => today.lines.reduce((total, line) => total + line[key], 0);
  const answered = sum("answered");
  const asked = sum("call_back");
  const missed = sum("missed");
  if (answered + missed === 0) return null;
  return (
    <>
      {" "}
      Today: <b>{formatCountOf(answered, "call")}</b> answered
      {asked > 0 ? <>, {formatCount(asked)} want a call back</> : null}
      {missed > 0 ? <>, {formatCount(missed)} missed</> : null}.
    </>
  );
}

function LineRow({
  slug,
  line,
  today,
  todayFailed,
  href,
}: {
  slug: string;
  line: InboundLine;
  today: InboundToday | undefined;
  todayFailed: boolean;
  href: string;
}) {
  const counts = todayOf(today, line.id);
  return (
    <li className="relative isolate grid grid-cols-1 gap-x-6 gap-y-2 py-4 first:pt-0 last:pb-0 before:pointer-events-none before:absolute before:-inset-x-3 before:inset-y-0 before:z-below before:rounded-md before:transition-colors before:duration-(--duration-fast) hover:before:bg-ink/[0.03] xl:grid-cols-[minmax(0,1fr)_minmax(0,21rem)_13rem] xl:items-center">
      <div className="flex min-w-0 items-center gap-3">
        <AgentMark id={line.agent_id} name={line.agent_name} size="lg" className="max-xl:self-start" />
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <Link
              href={href}
              className="min-w-0 rounded-sm text-body font-semibold text-ink [overflow-wrap:anywhere] after:absolute after:inset-0 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              {line.name}
            </Link>
            <LineStatusPill line={line} />
          </div>
          <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">Voice: {line.agent_name}</p>
        </div>
      </div>
      <div className="min-w-0 space-y-0.5 max-xl:pl-12">
        <p className={`text-body tabular-nums [overflow-wrap:anywhere] ${line.numbers.length ? "text-ink" : "text-ink-muted"}`}>
          {numbersText(line)}
        </p>
        <TodayCounts slug={slug} lineId={line.id} day={today?.day} today={counts} failed={todayFailed} />
      </div>
      <div className="relative z-raised flex flex-wrap gap-2 max-xl:pl-12 xl:justify-end">
        <CallBackButton slug={slug} lineId={line.id} waiting={counts?.waiting ?? 0} />
        <Link href={href} className={SECONDARY_BUTTON_SM} aria-label={`Open ${line.name}`}>
          Open
        </Link>
      </div>
    </li>
  );
}

/** Choose the agent whose voice the new line speaks in; the server names the line. */
function NewLineForm({ slug, onCancel }: { slug: string; onCancel: () => void }) {
  const { session, href } = useClientRealm();
  const router = useRouter();
  const agents = useAgents(session);
  const create = useCreateInboundLine(session);
  useActionFeedback(create, { errorDisplay: "inline" });
  const [agentId, setAgentId] = useState("");
  const onePress = useOnePress();

  if (agents.isLoading) return <Skeleton rows={1} label="Loading your agents" />;
  if (!agents.data) {
    return <ProblemNotice error={agents.error ?? new Error("Your agents did not load.")} onRetry={() => agents.refetch()} />;
  }
  const offered = agents.data.filter((agent) => agent.status !== "archived");
  if (offered.length === 0) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-body text-ink">Make an agent first. It gives the line its voice.</p>
        <Link href={href(`/c/${slug}/agents/new`)} className={PRIMARY_BUTTON_SM}>
          New agent
        </Link>
      </div>
    );
  }
  const chosen = agentId || offered[0].id;
  return (
    <form
      aria-label="New inbound line"
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        onePress((release) =>
          create.mutate(
            { agent_id: chosen },
            { onSuccess: (line) => router.push(href(`/c/${slug}/inbound/${line.id}`)), onError: release },
          ),
        );
      }}
    >
      <div>
        <label className={FIELD_LABEL} htmlFor="new-line-agent">
          Whose voice answers?
        </label>
        <select
          id="new-line-agent"
          className={`${FIELD} mt-1.5 w-full sm:w-80`}
          value={chosen}
          onChange={(event) => setAgentId(event.target.value)}
        >
          {offered.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap gap-2">
        <ActionButton
          type="submit"
          variant="primary-sm"
          status={create.isPending || create.isSuccess ? "pending" : "idle"}
          pendingLabel="Starting…"
        >
          Start the line
        </ActionButton>
        <ActionButton variant="secondary-sm" disabled={create.isPending || create.isSuccess} onClick={onCancel}>
          Cancel
        </ActionButton>
      </div>
      {create.error != null && <ProblemNotice error={create.error} />}
    </form>
  );
}
