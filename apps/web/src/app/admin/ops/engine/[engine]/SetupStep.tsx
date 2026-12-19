"use client";

import type { ReactNode } from "react";

import type { AdminAccess } from "@/app/admin/access";
import { EngineMinutePricePanel } from "@/app/admin/ops/EngineMinutePricePanel";
import { DashboardDataUsePanel } from "@/app/admin/ops/DashboardDataUsePanel";
import { EmbeddingPrices, ModelPriceForCalls } from "@/app/admin/ops/ModelPricingPanel";
import { InCallDataUsePanel } from "@/app/admin/ops/InCallDataUsePanel";
import { SecretRow } from "@/app/admin/ops/SecretsPanel";
import { ConfigRow } from "@/app/admin/ops/config/ConfigRow";
import { StatusPill } from "@/components/console/statusPill";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { CopyButton } from "@/components/interior/copy-button";
import { Disclosure, ProblemNotice, Skeleton, formatIST } from "@/components/ui";
import {
  useAnswerAddress,
  useCarrierBalance,
  type CarrierBalance as Balance,
} from "@/lib/api/engineSetup";
import type { EngineName, SwitchCheck } from "@/lib/api/engineSwitch";
import { formatINR } from "@/lib/numberDisplay";
import { useOpsConfig, type ConfigField } from "@/lib/api/opsConfig";
import { useSecrets } from "@/lib/api/opsSecrets";

import { SetupVoices } from "./SetupVoices";
import { RUNS_ON, WhereCallsRun } from "./WhereCallsRun";

/** Settings a step works without: when to warn and what difference to accept. They wait behind a fold. */
const ALARMS: readonly string[] = [
  "plivo_balance_warning",
  "plivo_balance_critical",
  "carrier_charge_tolerance_pct",
];

/**
 * What finishes one step, in place. The key and setting rows are the configuration screen's
 * own, so a value changed here is tested, confirmed and audited exactly as it is there.
 */
export function SetupStep({
  engine,
  check,
  settings,
  secrets,
}: {
  engine: EngineName;
  check: SwitchCheck;
  settings: AdminAccess;
  secrets: AdminAccess;
}) {
  if (check.panel === "price") return <EngineMinutePricePanel access={settings} engine={engine} />;
  if (check.panel === "data_use") return <InCallDataUsePanel access={settings} titled={false} />;
  if (check.panel === "meaning_search") {
    return (
      <div className="space-y-5">
        <p className="max-w-prose text-body text-ink-muted">
          Calls work without this. Agents then search by words alone.
        </p>
        <EmbeddingPrices access={settings} />
        <DashboardDataUsePanel access={settings} />
      </div>
    );
  }
  if (check.panel === "voices") return <SetupVoices engine={engine} />;
  if (check.panel === "model_price" && check.model !== null) {
    return (
      <div className="space-y-5">
        <SettingRows keys={check.settings} access={settings} />
        <ModelPriceForCalls model={check.model} access={settings} />
      </div>
    );
  }
  if (check.credentials.length === 0 && check.settings.length === 0) {
    return (
      <p className="max-w-prose text-body text-ink-muted">
        Its key is kept in the server&apos;s own settings file, not in this console.
      </p>
    );
  }
  if (check.settings.includes(RUNS_ON)) {
    return (
      <StepFields keys={check.settings}>
        {(fields) => (
          <WhereCallsRun
            fields={fields}
            credentials={check.credentials}
            settings={settings}
            keyRows={(keys) => <KeyRows keys={keys} access={secrets} />}
          />
        )}
      </StepFields>
    );
  }
  const needed = check.settings.filter((key) => !ALARMS.includes(key));
  const alarms = check.settings.filter((key) => ALARMS.includes(key));
  return (
    <div className="space-y-5">
      {(needed.length > 0 || check.credentials.length > 0) && (
        <div className="divide-y divide-line">
          {needed.length > 0 && <SettingRows keys={needed} access={settings} />}
          {check.credentials.length > 0 && <KeyRows keys={check.credentials} access={secrets} />}
        </div>
      )}
      {check.gives_address && <AnswerAddress engine={engine} />}
      {check.code === "carrier" && check.credentials.includes("plivo_auth_token") && (
        <CarrierBalance engine={engine} />
      )}
      {alarms.length > 0 && (
        <Disclosure
          variant="inline"
          headingLevel={3}
          title="When to warn us"
          subtitle="Balance and price alarms. They work with their defaults."
        >
          <SettingRows keys={alarms} access={settings} />
        </Disclosure>
      )}
    </div>
  );
}

/** A step's settings, read once for the whole page, in the order the step names them. */
function StepFields({
  keys,
  children,
}: {
  keys: readonly string[];
  children: (fields: readonly ConfigField[]) => ReactNode;
}) {
  const config = useOpsConfig();
  // Once read, a later failed read keeps the rows: one of them may be open and half typed.
  if (config.error !== null && !config.data) {
    return <ProblemNotice error={config.error} onRetry={() => void config.refetch()} />;
  }
  if (!config.data) return <Skeleton rows={keys.length} label="Reading the settings" />;
  const held = config.data.fields;
  return children(keys.flatMap((key) => held.filter((field) => field.key === key)));
}

function SettingRows({ keys, access }: { keys: readonly string[]; access: AdminAccess }) {
  return (
    <StepFields keys={keys}>
      {(fields) => (
        <div className="divide-y divide-line">
          {fields.map((field) => (
            // It is for this engine by being on its page, so "only for…" is not repeated per row.
            <ConfigRow
              key={field.key}
              field={{ ...field, used_by_current_engine: true }}
              access={access}
            />
          ))}
        </div>
      )}
    </StepFields>
  );
}

function KeyRows({ keys, access }: { keys: readonly string[]; access: AdminAccess }) {
  const held = useSecrets(!access.refused);
  if (access.refused) {
    return <p className="max-w-prose text-body text-ink-muted">{access.reason}</p>;
  }
  if (held.error !== null && !held.data) {
    return <ProblemNotice error={held.error} onRetry={() => void held.refetch()} />;
  }
  if (!held.data) return <Skeleton rows={keys.length} label="Reading which keys are saved" />;
  const saved = held.data.secrets;
  return (
    <ul className="divide-y divide-line">
      {keys
        .flatMap((key) => saved.filter((secret) => secret.key === key))
        .map((secret) => (
          <li key={secret.key}>
            <SecretRow secret={secret} access={access} />
          </li>
        ))}
    </ul>
  );
}

function PastedAddress({ step, value, label }: { step: string; value: string; label: string }) {
  return (
    <div className="space-y-1">
      <p className="text-meta text-ink-muted">{step}</p>
      <div className="flex flex-wrap items-center gap-3">
        <code className="min-w-0 max-w-full rounded-md bg-ink/[0.04] px-2.5 py-1.5 text-meta text-ink [overflow-wrap:anywhere]">
          {value}
        </code>
        <CopyButton variant="text" value={value} label={label} />
      </div>
    </div>
  );
}

/** What is pasted by hand. The addresses carry a secret, so they are asked for, not shown. */
function AnswerAddress({ engine }: { engine: EngineName }) {
  const ask = useAnswerAddress(engine);
  const feedback = useActionFeedback(ask, { errorDisplay: "inline" });
  return (
    <div className="space-y-3">
      <div>
        <h3 className="text-body font-semibold text-ink">Answering calls</h3>
        <p className="mt-0.5 max-w-prose text-body text-ink-muted">
          In the carrier&apos;s console, make a flow that starts with a Voicebot step and paste our
          address into it. Then save the flow&apos;s number above. To put callers through to a
          person, add the Connect step too, then turn on that setting above.
        </p>
      </div>
      {ask.data ? (
        <div className="space-y-3">
          <PastedAddress
            step="Voicebot step, and the second one after “If nobody answers”"
            value={ask.data.address}
            label="Copy our answer address"
          />
          <PastedAddress
            step="Connect step, as its URL"
            value={ask.data.hand_over_address}
            label="Copy our hand-over address"
          />
          <p className="text-meta text-ink-muted">
            They hold a secret. Paste them into the flow and nowhere else.
          </p>
        </div>
      ) : (
        <ActionButton
          variant="secondary"
          status={feedback.status}
          pendingLabel="Reading…"
          onClick={() => feedback.run()}
        >
          Show our addresses
        </ActionButton>
      )}
      {ask.error !== null && <ProblemNotice error={ask.error} />}
    </div>
  );
}

type Pill = { tone: "ok" | "warn" | "stop" | "neutral"; label: string };

const BALANCE_PILL: Record<Balance["standing"], Pill> = {
  ok: { tone: "ok", label: "Enough" },
  low: { tone: "warn", label: "Low" },
  critical: { tone: "stop", label: "Nearly gone" },
  unconfirmed: { tone: "warn", label: "Not watched" },
  unread: { tone: "neutral", label: "Not read" },
};

/**
 * The Plivo balance the workers last read, in rupees beside the API's own figure. Plivo's API
 * names no currency, so until an operator has said what it counts in the server sends the bare
 * figure and no alarm is raised on it.
 */
function CarrierBalance({ engine }: { engine: EngineName }) {
  const read = useCarrierBalance(engine);
  if (read.error !== null && !read.data) {
    return <ProblemNotice error={read.error} onRetry={() => void read.refetch()} />;
  }
  if (!read.data) return <Skeleton rows={1} label="Reading the balance" />;
  const held = read.data;
  const pill = BALANCE_PILL[held.standing];
  return (
    <div className="space-y-1.5" role="group" aria-labelledby="carrier-balance">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="carrier-balance" className="text-body font-semibold text-ink">
          Plivo balance
        </h3>
        <StatusPill tone={pill.tone}>{pill.label}</StatusPill>
      </div>
      {!held.configured ? (
        <p className="max-w-prose text-body text-ink-muted">
          Read every five minutes once the keys above are saved.
        </p>
      ) : held.balance === null ? (
        <p className="max-w-prose text-body text-ink-muted">
          Not read yet. It is read every five minutes.
        </p>
      ) : (
        <p className="text-body text-ink [overflow-wrap:anywhere]">
          <span className="font-medium tabular-nums">{held.shown}</span>{" "}
          <span className="text-ink-muted">read {formatIST(held.read_at)} IST</span>
        </p>
      )}
      {held.failures > 0 && (
        <p className="text-meta text-warn">
          The last {held.failures === 1 ? "reading" : `${held.failures} readings`} failed
          {held.tried_at ? ` (${formatIST(held.tried_at)} IST)` : ""}. Press Check now.
        </p>
      )}
      <p className="max-w-prose text-meta text-ink-muted">
        {held.standing === "unconfirmed"
          ? "Compare it with the balance in Plivo's console, then set what it is counted in. Until then it raises no alarm."
          : `Alarms below ${formatINR(String(held.warning))} and ${formatINR(String(held.critical))}.`}
      </p>
    </div>
  );
}
