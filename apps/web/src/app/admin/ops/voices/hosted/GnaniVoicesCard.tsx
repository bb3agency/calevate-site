"use client";

import Link from "next/link";

import { configHref } from "@/app/admin/ops/config/configSections";
import { StatusPill } from "@/components/admin/kit";
import { Checklist, type ChecklistItem } from "@/components/console/checklist";
import { InfoTip } from "@/components/console/infoTip";
import { Panel } from "@/components/console/panel";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { PRIMARY_BUTTON_SM, ProblemNotice, SECONDARY_BUTTON, Skeleton, formatCount, formatRupeeRateExact } from "@/components/ui";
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
  return data.ready ? { tone: "neutral", label: "Off, ready" } : { tone: "neutral", label: "Off" };
}

/** Gnani's voices on the Clear level: the switch, and what is still missing before it. */
export function GnaniVoicesCard() {
  const gnani = useGnaniVoices(true);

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
        {data.enabled && data.live_calls !== null ? (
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
    </Panel>
  );
}
