"use client";

import { useEffect, useState } from "react";
import Link from "next/link";

import { ConfigForm } from "@/app/admin/ops/config/ConfigForm";
import { etagOf } from "@/app/admin/ops/config/configField";
import { configHref } from "@/app/admin/ops/config/configSections";
import { StatusPill } from "@/components/admin/kit";
import { Checklist, type ChecklistItem } from "@/components/console/checklist";
import { Drawer } from "@/components/console/drawer";
import { InfoTip } from "@/components/console/infoTip";
import { ActionButton } from "@/components/arc/feedback";
import { Panel } from "@/components/console/panel";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { NoticeBox, PRIMARY_BUTTON_SM, ProblemNotice, SECONDARY_BUTTON, Skeleton, formatCount, formatRupeeRateExact } from "@/components/ui";
import { useOpsConfig } from "@/lib/api/opsConfig";
import { useGnaniVoices, type GnaniVoices } from "@/lib/api/opsHostedVoices";

// Each step lands on the panel, key or setting it names (`configHref`).
const KEYS_HREF = configHref("credentials", { credential: "gnani_api_key" });
const PRICES_HREF = configHref("voice-engine", { panel: "engine_minute_price" });
const TOLD_HREF = configHref("voice-engine", { setting: "gnani_disclosed" });
const SWITCH_HREF = configHref("voice-engine", { setting: "gnani_voices_enabled" });

type Step = {
  id: string;
  label: string;
  done: boolean;
  detail: string;
  /** The page that does the step, or null when Add voices at the top of this one does. */
  go: { href: string; label: string } | null;
};

/** What stands before the switch, in the order an operator does it (`GnaniVoicesOut`). */
export function gnaniSteps(data: GnaniVoices): Step[] {
  return [
    {
      id: "key",
      label: "Save our Gnani key",
      done: data.key_saved,
      detail: "In the platform keys, then test it there.",
      go: { href: KEYS_HREF, label: "Open keys" },
    },
    {
      id: "price",
      label: "Record what Gnani's voice costs",
      done: data.price_inr_per_kchar !== null,
      detail: `Gnani publishes ${formatRupeeRateExact(data.published_inr_per_kchar)} per 1,000 characters. Add the GST on their bill: we cannot claim it back.`,
      go: { href: PRICES_HREF, label: "Open prices" },
    },
    {
      id: "minutes",
      label: "Record the Clear and Studio minutes of our own call loop",
      done: data.minutes_attested,
      detail: "A Gnani call costs the minute without a voice, plus its characters.",
      go: { href: PRICES_HREF, label: "Open prices" },
    },
    {
      id: "voices",
      label: "Add a Gnani voice and switch it on",
      done: data.voices_on > 0,
      detail: "Press Refresh, then Add voices, at the top of this page.",
      go: null,
    },
    {
      id: "told",
      label: "Tell clients about Gnani",
      done: data.disclosed,
      detail: "Our data agreement promises notice before a new company is used.",
      go: { href: TOLD_HREF, label: "Record it" },
    },
  ];
}

function state(data: GnaniVoices): { tone: "ok" | "warn" | "neutral"; label: string } {
  if (data.enabled) return data.ready ? { tone: "ok", label: "On" } : { tone: "warn", label: "On, not complete" };
  const testing = data.test_accounts.length;
  if (testing > 0) {
    return { tone: "neutral", label: `Testing on ${formatCount(testing)} ${testing === 1 ? "account" : "accounts"}` };
  }
  return data.ready ? { tone: "neutral", label: "Off, ready" } : { tone: "neutral", label: "Off" };
}

/** Longer than a saved setting takes to reach every process. */
const SETTLES_IN_MS = 20_000;
const TEST_KEY = "gnani_test_tenant_ids";

/** The account picker, as the setting's own form: its reason, confirmation and record with it. */
function TestAccountsForm({ onDone, onSaved }: { onDone: () => void; onSaved: () => void }) {
  const config = useOpsConfig();
  if (config.error != null) return <ProblemNotice error={config.error} onRetry={() => void config.refetch()} />;
  const field = config.data?.fields.find((each) => each.key === TEST_KEY);
  if (!config.data) return <Skeleton rows={3} label="Reading the chosen accounts" />;
  const basis = field ? etagOf(field) : null;
  if (!field || basis === null) {
    return <p className="text-body text-ink-muted">Reload this page to choose accounts.</p>;
  }
  return <ConfigForm field={field} basis={basis} onDone={onDone} onWritten={onSaved} />;
}

/** Real calls on a Gnani voice for the accounts chosen here, before clients are told. */
function TestAccounts({ data, onSaved }: { data: GnaniVoices; onSaved: () => void }) {
  const [choosing, setChoosing] = useState(false);
  const chosen = data.test_accounts;
  return (
    <section aria-label="Test on chosen accounts" className="space-y-2 border-t border-line pt-4">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h3 className="text-body font-semibold text-ink">Test on chosen accounts</h3>
        <ActionButton
          variant={data.can_test && chosen.length === 0 ? "primary-sm" : "secondary-sm"}
          waitingFor={
            data.can_test || chosen.length > 0 ? null : "Do the steps above first, except telling clients."
          }
          onClick={() => setChoosing(true)}
        >
          {chosen.length === 0 ? "Choose accounts" : "Change accounts"}
        </ActionButton>
      </div>
      <p className="text-body text-ink">
        Only accounts you own or that agreed: their agents&apos; words go to Gnani.
      </p>
      {chosen.length > 0 ? (
        <ul aria-label="Accounts testing Gnani" className="flex flex-wrap gap-x-4 gap-y-1">
          {chosen.map((account) => (
            <li key={account.tenant_id}>
              <Link href={`/admin/tenants/${account.tenant_id}/agents`} className={TEXT_ACTION}>
                {account.name}
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-meta text-ink-muted">No account yet.</p>
      )}
      <Drawer
        open={choosing}
        onClose={() => setChoosing(false)}
        title="Test Gnani on chosen accounts"
        description="Their agents can be given a Gnani voice, and calls speak with it."
        width="md"
      >
        <TestAccountsForm
          onDone={() => setChoosing(false)}
          onSaved={() => {
            setChoosing(false);
            onSaved();
          }}
        />
      </Drawer>
    </section>
  );
}

/** Agents still set to a Gnani voice their account may not use: callers hear the stand-in. */
function AgentsToChange({ agents }: { agents: GnaniVoices["agents_to_change"] }) {
  if (agents.length === 0) return null;
  return (
    <NoticeBox
      tone="warn"
      title={`${formatCount(agents.length)} ${agents.length === 1 ? "agent needs" : "agents need"} another voice`}
    >
      <p className="mt-1">Set to a Gnani voice they may not use, so callers hear a Sarvam voice instead.</p>
      <ul className="mt-2 space-y-1">
        {agents.map((agent) => (
          <li key={agent.agent_id}>
            <Link href={`/admin/tenants/${agent.tenant_id}/agents`} className={TEXT_ACTION}>
              {agent.agent_name}
            </Link>
            <span className="text-meta text-ink-muted">{` · ${agent.tenant_name}`}</span>
          </li>
        ))}
      </ul>
    </NoticeBox>
  );
}

/** Gnani's voices on the Clear level: the switch, and what is still missing before it. */
export function GnaniVoicesCard() {
  const [settling, setSettling] = useState(false);
  const gnani = useGnaniVoices({ settling });
  useEffect(() => {
    if (!settling) return;
    const done = window.setTimeout(() => setSettling(false), SETTLES_IN_MS);
    return () => window.clearTimeout(done);
  }, [settling]);

  if (gnani.error != null) {
    return (
      <Section panel title="Gnani voices">
        <ProblemNotice error={gnani.error} onRetry={() => void gnani.refetch()} />
      </Section>
    );
  }
  if (!gnani.data) {
    return (
      <Panel>
        <Skeleton rows={2} label="Reading whether Gnani voices are ready" />
      </Panel>
    );
  }

  const data = gnani.data;
  const steps = gnaniSteps(data);
  const next = steps.find((step) => !step.done);
  const items: ChecklistItem[] = steps.map((step) => ({
    id: step.id,
    label: step.label,
    state: step.done ? "done" : "todo",
    detail: step.done ? undefined : step.detail,
    action:
      step.done || step.go === null ? undefined : (
        <Link href={step.go.href} className={step === next ? PRIMARY_BUTTON_SM : TEXT_ACTION}>
          {step.go.label}
        </Link>
      ),
  }));
  const pill = state(data);

  return (
    <Panel as="section" className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="text-heading text-ink">Gnani voices</h2>
        <StatusPill tone={pill.tone}>{pill.label}</StatusPill>
        <InfoTip label="Gnani voices">
          More voices for the Clear level, at the same price to clients. Sarvam still hears every
          caller, and speaks in a voice of the same gender when Gnani fails or is full.
        </InfoTip>
        {(data.enabled || data.test_accounts.length > 0) && data.live_calls !== null ? (
          <p className="text-meta tabular-nums text-ink-muted">
            {formatCount(data.live_calls)} of {formatCount(data.places)} calls at once in use
          </p>
        ) : null}
        {data.ready || data.enabled ? (
          <Link href={SWITCH_HREF} className={`${data.enabled ? SECONDARY_BUTTON : PRIMARY_BUTTON_SM} sm:ml-auto`}>
            {data.enabled ? "Open the switch" : "Switch on"}
          </Link>
        ) : null}
      </div>

      <Checklist
        label="Before Gnani voices can be switched on"
        items={items}
        collapsible
        defaultOpen={!data.ready}
      />
      {/* On for every client, there is nothing left to try on a few. */}
      {data.enabled ? null : <TestAccounts data={data} onSaved={() => setSettling(true)} />}
      <AgentsToChange agents={data.agents_to_change} />
    </Panel>
  );
}
