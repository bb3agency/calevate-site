"use client";

import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { SearchField } from "@/components/arc/search-field";
import { StatusPill } from "@/components/console/statusPill";
import {
  FIELD,
  FIELD_LABEL,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatIST,
} from "@/components/ui";
import {
  useCreatePipecatCloudAgent,
  usePipecatCloud,
  usePipecatCloudAccount,
  usePipecatCloudLogs,
  usePipecatCloudSession,
  useSetPipecatCloudDefaultRegion,
  useSetPipecatCloudScaling,
  useStopPipecatCloudSession,
  useSyncPipecatCloudSecret,
  type PipecatCloudAgent,
  type PipecatCloudOverview,
} from "@/lib/api/pipecatCloud";

import { CallServiceTest } from "./CallServiceTest";
import type { OpsAccess } from "./opsAccess";
import { ToolFold } from "./ToolFold";

/**
 * OUR CALL LOOP ON PIPECAT CLOUD. Primary job: *is it up, how full is it, and fix the two things
 * that go wrong (too few instances, a stale secret).*
 *
 * Shown only to `ops:manage`. While the console says the loop runs on our own server the API
 * asks Pipecat Cloud nothing, and this says so in one line.
 */
export function PipecatCloudPanel({
  access,
  headingLevel = 2,
}: {
  access: OpsAccess;
  /** 3 inside a set-up step, whose own name is the `h2`. */
  headingLevel?: 2 | 3;
}) {
  const overview = usePipecatCloud(access.allowed);
  if (!access.allowed) return null;
  // Named once calls run there, or its address is kept for when they do or for standing in.
  const hostedHere = typeof overview.data?.agent_name === "string";
  return (
    <ToolFold
      id="pipecat-cloud"
      title="Call loop on Pipecat Cloud"
      headingLevel={headingLevel}
      description="Instances, live calls, secret and warm-instance cost."
      read={overview.error ? "failed" : overview.data ? "read" : "reading"}
      owed={hostedHere && overview.data?.connected === true && !overview.data.agent?.available}
      state={
        !overview.data ? null : !hostedHere ? (
          "Our own server"
        ) : !overview.data.connected ? (
          "Not connected"
        ) : (
          <StatusPill tone={overview.data.agent?.available ? "ok" : "stop"}>
            {overview.data.agent ? (overview.data.agent.available ? "Takes calls" : "Not taking calls") : "No agent yet"}
          </StatusPill>
        )
      }
    >
      {overview.error ? (
        <ProblemNotice error={overview.error} onRetry={() => void overview.refetch()} />
      ) : !overview.data ? (
        <Skeleton rows={3} />
      ) : !hostedHere ? (
        <p className="text-body text-ink-muted">
          The call loop runs on our own server. Nothing here asks Pipecat Cloud.
        </p>
      ) : !overview.data.connected ? (
        <p className="text-body text-ink-muted">
          Save Pipecat Cloud&apos;s private key in Credentials and keys to read the loop here.
        </p>
      ) : (
        <Hosted data={overview.data} />
      )}
    </ToolFold>
  );
}

function Hosted({ data }: { data: PipecatCloudOverview }) {
  return (
    <div className="space-y-6">
      {data.agent ? <Agent agent={data.agent} data={data} /> : <CreateAgent />}
      {data.agent && <CallServiceTest />}
      <SecretSet data={data} />
      {/* Two buttons side by side until one is opened; then it takes a line of its own. */}
      <div className="flex flex-wrap gap-3 [&>:not(button)]:basis-full">
        <Account />
        <Logs />
      </div>
    </div>
  );
}

function Agent({ agent, data }: { agent: PipecatCloudAgent; data: PipecatCloudOverview }) {
  const warm = data.warm_cost;
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-meta">
        <dt className="text-ink-muted">Agent</dt>
        <dd className="font-mono [overflow-wrap:anywhere]">
          {agent.name} · {agent.region ?? data.region}
        </dd>
        <dt className="text-ink-muted">Takes calls</dt>
        <dd>{agent.available ? "Yes" : "No"}</dd>
        <dt className="text-ink-muted">Deployment</dt>
        <dd>
          {[agent.phase, agent.health?.state, agent.health?.message].filter(Boolean).join(" · ") ||
            "—"}
        </dd>
        <dt className="text-ink-muted">Ready instances</dt>
        <dd>
          {agent.ready_replicas ?? "—"}
          {agent.health?.restart_count ? ` · restarted ${agent.health.restart_count} times` : ""}
        </dd>
        <dt className="text-ink-muted">Image</dt>
        <dd className="font-mono [overflow-wrap:anywhere]">{agent.image ?? "—"}</dd>
        <dt className="text-ink-muted">Calls now</dt>
        <dd>
          {data.active_total ?? 0} of {agent.max_agents ?? "?"}
        </dd>
        <dt className="text-ink-muted">Warm instances</dt>
        <dd>
          {agent.min_agents ?? 0}
          {warm
            ? warm.usd_per_day !== null
              ? ` · $${warm.usd_per_day} a day (${warm.reserved_minutes_per_day} reserved minutes)`
              : " · warm-minute price not attested"
            : ""}
        </dd>
      </dl>
      <Scaling agent={agent} />
      <ActiveSessions data={data} />
      <EndedSessions data={data} />
    </div>
  );
}

function Scaling({ agent }: { agent: PipecatCloudAgent }) {
  const [least, setLeast] = useState(String(agent.min_agents ?? 0));
  const [most, setMost] = useState(String(agent.max_agents ?? 1));
  const save = useSetPipecatCloudScaling();
  const feedback = useActionFeedback(save, { errorDisplay: "inline", successToast: "Saved" });
  return (
    <form
      noValidate
      className="flex flex-wrap items-end gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        feedback.run({ min_agents: Number(least), max_agents: Number(most) });
      }}
    >
      <label className="space-y-1">
        <span className={FIELD_LABEL}>Kept warm</span>
        <input
          className={FIELD}
          inputMode="numeric"
          pattern="[0-9]*"
          value={least}
          onChange={(event) => setLeast(event.target.value)}
        />
      </label>
      <label className="space-y-1">
        <span className={FIELD_LABEL}>Most at once</span>
        <input
          className={FIELD}
          inputMode="numeric"
          pattern="[0-9]*"
          value={most}
          onChange={(event) => setMost(event.target.value)}
        />
      </label>
      <ActionButton
        type="submit"
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Saving"
        successLabel="Saved"
      >
        Save instances
      </ActionButton>
      {save.error != null && <ProblemNotice error={save.error} />}
    </form>
  );
}

function ActiveSessions({ data }: { data: PipecatCloudOverview }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const active = data.active ?? [];
  if (active.length === 0) return <p className="text-meta text-ink-muted">No call is on.</p>;
  return (
    <ul className="divide-y divide-line" aria-label="Pipecat Cloud sessions">
      {active.map((row) => (
        <li key={row.session_id} className="py-3 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <p className="min-w-0 flex-1 font-mono text-meta [overflow-wrap:anywhere]">
              {row.session_id}
              {row.created_at ? ` · since ${formatIST(row.created_at)}` : ""}
            </p>
            <button
              type="button"
              className={SECONDARY_BUTTON_SM}
              aria-expanded={openId === row.session_id}
              onClick={() => setOpenId(openId === row.session_id ? null : row.session_id)}
            >
              {openId === row.session_id ? "Close" : "Look at it"}
            </button>
          </div>
          {openId === row.session_id && <SessionDetail sessionId={row.session_id} />}
        </li>
      ))}
    </ul>
  );
}

/** How the last calls started and finished: a cold start is the caller's wait. */
function EndedSessions({ data }: { data: PipecatCloudOverview }) {
  const ended = data.ended ?? [];
  if (ended.length === 0) return null;
  return (
    <div>
      <p className={FIELD_LABEL}>Last finished</p>
      <ul className="mt-1 divide-y divide-line" aria-label="Finished sessions">
        {ended.map((row) => (
          <li key={row.session_id} className="py-2 text-meta">
            <p className="text-ink">
              {row.created_at ? formatIST(row.created_at) : "Time not known"} · {startWords(row)}
              {row.completion_status ? ` · ${row.completion_status}` : ""}
            </p>
            <p className="font-mono text-ink-muted [overflow-wrap:anywhere]">{row.session_id}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}

function startWords(row: { cold_start: boolean | null; bot_start_seconds: number | null }): string {
  const kind = row.cold_start === null ? "Start not known" : row.cold_start ? "Cold start" : "Warm start";
  return row.bot_start_seconds === null ? kind : `${kind}, ${row.bot_start_seconds} s`;
}

function SessionDetail({ sessionId }: { sessionId: string }) {
  const seen = usePipecatCloudSession(sessionId);
  const stop = useStopPipecatCloudSession();
  const feedback = useActionFeedback(stop, { errorDisplay: "inline", successToast: "Stopped" });
  if (seen.error) return <ProblemNotice error={seen.error} onRetry={() => void seen.refetch()} />;
  if (!seen.data) return <Skeleton rows={1} />;
  const row = seen.data;
  return (
    <div className="mt-3 space-y-3 border-l-2 border-line pl-3">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-meta">
        <dt className="text-ink-muted">Start</dt>
        <dd>
          {row.cold_start === null ? "—" : row.cold_start ? "Cold" : "Warm"}
          {row.bot_start_seconds === null ? "" : ` · ${row.bot_start_seconds} s`}
        </dd>
        <dt className="text-ink-muted">Ended</dt>
        <dd>
          {row.ended_at ? formatIST(row.ended_at) : "Still on"}
          {row.completion_status ? ` · ${row.completion_status}` : ""}
        </dd>
      </dl>
      <p className="text-meta text-ink-muted">Stopping it ends any call on it with no goodbye.</p>
      {stop.error != null && <ProblemNotice error={stop.error} />}
      <ActionButton
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Stopping"
        successLabel="Stopped"
        onClick={() => feedback.run(row.session_id)}
      >
        Stop this session
      </ActionButton>
    </div>
  );
}

function CreateAgent() {
  const [build, setBuild] = useState("");
  const create = useCreatePipecatCloudAgent();
  const feedback = useActionFeedback(create, { errorDisplay: "inline", successToast: "Created" });
  return (
    <form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        feedback.run({ build_id: build.trim(), min_agents: 1, max_agents: 10 });
      }}
    >
      <p className="text-body text-ink-muted">
        No agent yet. Enter a successful build id.
      </p>
      <label className="block space-y-1">
        <span className={FIELD_LABEL}>Build id</span>
        <input className={FIELD} value={build} onChange={(event) => setBuild(event.target.value)} />
      </label>
      {create.error != null && <ProblemNotice error={create.error} />}
      <ActionButton
        type="submit"
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Creating"
        successLabel="Created"
      >
        Create the agent
      </ActionButton>
    </form>
  );
}

function SecretSet({ data }: { data: PipecatCloudOverview }) {
  const sync = useSyncPipecatCloudSecret();
  const feedback = useActionFeedback(sync, { errorDisplay: "inline", successToast: "Queued" });
  const held = data.secret_set;
  return (
    <div className="space-y-2">
      <p className="text-body text-ink">
        Secret set:{" "}
        {held
          ? `${held.name} · ${held.status}${held.keys.length ? ` · ${held.keys.join(", ")}` : ""}`
          : "not made yet"}
      </p>
      {held?.error && <p className="text-meta text-ink-muted">{held.error}</p>}
      <p className="text-meta text-ink-muted">
        {data.agent
          ? "Syncing redeploys the loop. Sync between calls."
          : held?.status === "ready"
            ? "Saved. It takes effect when the loop is created."
            : "The loop reads this when it is created."}
      </p>
      {sync.error != null && <ProblemNotice error={sync.error} />}
      <ActionButton
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Queuing"
        successLabel="Queued"
        onClick={() => feedback.run()}
      >
        Sync secret
      </ActionButton>
    </div>
  );
}

function Account() {
  const [open, setOpen] = useState(false);
  const account = usePipecatCloudAccount(open);
  const setDefault = useSetPipecatCloudDefaultRegion();
  const feedback = useActionFeedback(setDefault, {
    errorDisplay: "inline",
    successToast: "Saved",
  });
  if (!open) {
    return (
      <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setOpen(true)}>
        Check the account
      </button>
    );
  }
  if (account.error) {
    return <ProblemNotice error={account.error} onRetry={() => void account.refetch()} />;
  }
  if (!account.data) return <Skeleton rows={2} />;
  const found = account.data;
  return (
    <div className="space-y-3">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-meta">
        <dt className="text-ink-muted">Our region</dt>
        <dd>
          {found.our_region} · {found.our_region_offered ? "offered, arm64" : "not offered"}
        </dd>
        <dt className="text-ink-muted">Default region</dt>
        <dd>{found.default_region ?? "—"}</dd>
        <dt className="text-ink-muted">Agents</dt>
        <dd className="[overflow-wrap:anywhere]">{found.agents.join(", ") || "None"}</dd>
        <dt className="text-ink-muted">Secret sets</dt>
        <dd className="[overflow-wrap:anywhere]">
          {found.secret_sets.map((s) => `${s.name} (${s.region ?? "?"}, ${s.status})`).join(", ") ||
            "None"}
        </dd>
      </dl>
      {found.default_region !== found.our_region && (
        <>
          {setDefault.error != null && <ProblemNotice error={setDefault.error} />}
          <ActionButton
            variant="secondary-sm"
            status={feedback.status}
            pendingLabel="Saving"
            successLabel="Saved"
            onClick={() => feedback.run()}
          >
            Make {found.our_region} the default
          </ActionButton>
        </>
      )}
    </div>
  );
}

function Logs() {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [find, setFind] = useState("");
  const logs = usePipecatCloudLogs(open, find);
  if (!open) {
    return (
      <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setOpen(true)}>
        Show recent log lines
      </button>
    );
  }
  return (
    <div className="space-y-3">
      <SearchField
        label="Find in the log"
        placeholder="Call id or event, e.g. call_ended"
        value={typed}
        onValueChange={setTyped}
        onSearch={(words) => setFind(searchable(words))}
        className="max-w-xl"
      />
      {logs.error ? (
        <ProblemNotice error={logs.error} onRetry={() => void logs.refetch()} />
      ) : !logs.data ? (
        <Skeleton rows={2} />
      ) : logs.data.lines.length === 0 ? (
        <p className="text-meta text-ink-muted">No lines found.</p>
      ) : (
        <ul className="divide-y divide-line" aria-label="Pipecat Cloud log lines">
          {logs.data.lines.map((line, index) => (
            <li key={index} className="py-1 font-mono text-meta [overflow-wrap:anywhere]">
              {line.at ? `${formatIST(line.at)} ` : ""}
              {line.text_redacted}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** One word of what the route takes: ids and event names, nothing a log line could not hold. */
function searchable(words: string): string {
  return words.replace(/[^A-Za-z0-9_.:-]/g, "").slice(0, 100);
}
