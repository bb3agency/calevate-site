"use client";

import type { ReactNode } from "react";

import { DashboardDataUsePanel } from "@/app/admin/ops/DashboardDataUsePanel";
import { EngineMinutePricePanel } from "@/app/admin/ops/EngineMinutePricePanel";
import { FxRatePanel } from "@/app/admin/ops/FxRatePanel";
import { InCallDataUsePanel } from "@/app/admin/ops/InCallDataUsePanel";
import { ModelPricingPanel } from "@/app/admin/ops/ModelPricingPanel";
import { NumberPricePanel } from "@/app/admin/ops/NumberPricePanel";
import { RateCardPanel } from "@/app/admin/ops/RateCardPanel";
import { TtsPlanFeePanel } from "@/app/admin/ops/TtsPlanFeePanel";
import { WithheldPanel } from "@/app/admin/withheld";
import { MonoValue } from "@/app/admin/ops/opsLanguage";
import { Panel } from "@/components/console/panel";
import { NoticeBox } from "@/components/ui";
import { lookup } from "@/lib/lookup";
import type { ConfigList } from "@/lib/api/opsConfig";

import { EnvOnlyKeys } from "./ConfigStatus";
import { panelAnchor } from "./configSections";

type Access = { allowed: boolean; reason: string | null };

/**
 * The panels a section mounts beside its settings, keyed by the id the server serves in
 * `panels_before` / `panels_after` (`apps/api/ops/config_catalog.py`). The server decides
 * WHERE a panel sits; this table only knows how to draw each one. Each panel owns its read
 * and its refusal, so it renders whether or not the settings list did.
 */
const PANELS: Record<string, (access: Access, config: ConfigList) => ReactNode> = {
  // Above the self-serve price it dates (D-547): recording a card rewrites that price.
  rate_card: (access) => <RateCardPanel access={access} />,
  // A voice platform that reports no call cost is sold only at an attested rate.
  engine_minute_price: (access) => <EngineMinutePricePanel access={access} />,
  // Read-only: the operator's control over the live rate is its fallback setting.
  fx_rate: () => <FxRatePanel />,
  // Client number purchases are refused until this price is attested.
  number_price: () => <NumberPricePanel />,
  tts_plan_fee: (access) => <TtsPlanFeePanel access={access} />,
  // A model becomes available on a confirmed price, so prices sit with the models.
  model_pricing: (access) => <ModelPricingPanel access={access} />,
  // Our own model is switched on only once caller speech is attested for its provider.
  in_call_data_use: (access) => <InCallDataUsePanel access={access} />,
  dashboard_data_use: (access) => <DashboardDataUsePanel access={access} />,
  server_only_keys: (_access, config) => <EnvOnlyKeys keys={config.bootstrap} />,
};

/** One served panel, or a statement that this console build cannot draw it. */
export function ConfigPanel({ id, access, config }: { id: string; access: Access; config: ConfigList }) {
  const render = lookup(PANELS, id);
  // The id is what the config search jumps to and highlights (`configSections.panelAnchor`).
  if (render) {
    return (
      <div id={panelAnchor(id)} className="scroll-mt-4 rounded-card">
        <Panel className="empty:hidden">{render(access, config)}</Panel>
      </div>
    );
  }
  return (
    <NoticeBox
      tone="warn"
      title="This console cannot show one of this section's panels"
    >
      <p className="mt-1">
        Unknown panel <MonoValue>{id}</MonoValue>. Reload after the console is updated.
      </p>
    </NoticeBox>
  );
}

/**
 * What a session without `platform:config` is told the settings section would hold — its
 * subjects, never a value. One list, because without the read there is no section layout.
 */
export function WithheldSettings({ reason }: { reason: string | null }) {
  const why = reason ?? "Your admin account cannot change platform configuration.";
  return (
    <>
      <WithheldPanel
        title="Platform configuration"
        reason={why}
        subject="Every setting you can change here, with its current value."
      />
      <WithheldPanel
        title="Model prices"
        reason={why}
        subject="Each model, its provider and its price per million tokens."
      />
      <WithheldPanel
        title="In-call data use"
        reason={why}
        subject="Whether call speech may use our own model key, and its data-use record."
      />
      <WithheldPanel
        title="Dashboard AI data-use"
        reason={why}
        subject="The models Pip may run on, and each one's data-use record."
      />
      <WithheldPanel
        title="Exchange rate"
        reason={why}
        subject="The dollar-to-rupee rate for vendor costs, and its age."
      />
    </>
  );
}
