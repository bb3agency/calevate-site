"use client";

import { PanelBoundary } from "@/app/admin/PanelBoundary";
import { PanelSections } from "@/components/console/panel";
import { formatINRExact } from "@/components/ui";
import { useMargin } from "@/lib/api/admin";

import { FoldedPanel } from "./FoldedPanel";
import { MarginPanel } from "./MarginPanel";
import { UsagePanel } from "./UsagePanel";

/**
 * What this client costs us and what we keep, folded: Spend is the page for it, and the overview
 * answers "are they all right". A month below cost, or one that could not be read, opens itself.
 */
export function MonthMoney({ tenantId }: { tenantId: string }) {
  const margin = useMargin(tenantId);
  // Read gently: a malformed answer must reach the panel inside its boundary, not stop this one.
  const kept = typeof margin.data?.paid_margin_inr === "string" ? margin.data.paid_margin_inr : null;
  return (
    <FoldedPanel
      title="Cost and margin this month"
      subtitle={kept === null ? undefined : `Margin ${formatINRExact(kept)}`}
      defaultOpen={margin.isError || kept?.trim().startsWith("-") === true}
    >
      <PanelSections>
        <PanelBoundary title="Usage">
          <UsagePanel tenantId={tenantId} />
        </PanelBoundary>
        <PanelBoundary title="Margin">
          <MarginPanel tenantId={tenantId} />
        </PanelBoundary>
      </PanelSections>
    </FoldedPanel>
  );
}
