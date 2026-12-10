"use client";

import Link from "next/link";

import { StatusPill } from "@/components/admin/kit";
import { Checklist, type ChecklistItem } from "@/components/console/checklist";
import { InfoTip } from "@/components/console/infoTip";
import { TEXT_ACTION } from "@/components/console/section";
import { configHref } from "@/app/admin/ops/config/configSections";
import {
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  Skeleton,
  formatCount,
} from "@/components/ui";
import { useStudioVoices, type StudioVoices } from "@/lib/api/opsHostedVoices";

// Each step lands on the panel or key it names (`configHref`).
const KEYS_HREF = configHref("credentials", { credential: "cartesia_api_key" });
const MINUTE_HREF = configHref("voice-engine", { panel: "engine_minute_price" });
const VOICE_PRICE_HREF = configHref("language-models", { panel: "model_pricing" });

type Step = {
  id: string;
  label: string;
  done: boolean;
  detail: string;
  /** The page that does the step, or null when Refresh at the top of the Voices page does. */
  go: { href: string; label: string } | null;
};

/**
 * The four steps before Studio can be sold, in the order an operator does them, from the
 * server's booleans (`StudioVoicesOut`). Every call carries our key, so there is nothing to
 * switch on: saving it and pricing the minute is the whole set-up.
 */
export function studioSteps(data: StudioVoices): Step[] {
  return [
    {
      id: "key",
      label: "Save our Cartesia key",
      done: data.cartesia_key_configured,
      detail: "In the platform keys, then test it there.",
      go: { href: KEYS_HREF, label: "Open keys" },
    },
    {
      id: "minute",
      label: "Attest the Studio minute rate",
      done: data.minute_attested,
      detail: "What one minute of a Studio call costs us.",
      go: { href: MINUTE_HREF, label: "Open prices" },
    },
    {
      id: "voice-price",
      label: "Attest the Cartesia voice price",
      done: data.synthesis_priced,
      detail: "A Studio minute carries Cartesia's charge as a second cost.",
      go: { href: VOICE_PRICE_HREF, label: "Open prices" },
    },
    {
      id: "listed",
      label: "List the Studio voices",
      done: data.voices_listed,
      detail: "Press Refresh at the top of this page.",
      go: null,
    },
  ];
}

/** Studio: our Cartesia key. A checklist with the one next step as the primary link. */
export function StudioVoicesCard() {
  const studio = useStudioVoices(true);

  if (studio.error != null) {
    return (
      <section aria-labelledby="studio-setup" className="space-y-3">
        <h2 id="studio-setup" className="text-heading text-ink">
          Studio voices
        </h2>
        <ProblemNotice error={studio.error} onRetry={() => void studio.refetch()} />
      </section>
    );
  }
  if (!studio.data) return <Skeleton rows={2} label="Reading whether Studio voices are ready" />;

  const data = studio.data;
  const steps = studioSteps(data);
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

  return (
    <section aria-labelledby="studio-setup" className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 id="studio-setup" className="text-heading text-ink">
          Studio voices
        </h2>
        <StatusPill tone={data.ready ? "ok" : "warn"}>{data.ready ? "Ready" : "Not ready"}</StatusPill>
        <InfoTip label="Studio voices">{data.explanation}</InfoTip>
        <p className="w-full text-meta tabular-nums text-ink-muted sm:ml-auto sm:w-auto">
          {formatCount(data.live_studio_agents)} live Studio{" "}
          {data.live_studio_agents === 1 ? "agent" : "agents"}
        </p>
      </div>

      <Checklist
        label="Before clients can choose Studio voices"
        items={items}
        collapsible
        defaultOpen={!data.ready}
      />
    </section>
  );
}
