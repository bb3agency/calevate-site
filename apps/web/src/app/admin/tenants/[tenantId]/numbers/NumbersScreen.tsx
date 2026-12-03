"use client";

/**
 * THE CLIENT'S PHONE NUMBERS — record one, say which agent answers it, and release one.
 *
 * Primary job, in one sentence: *get this client's number answering an agent.*
 *
 * ## Why the recording form moved here (D-576, OURS-2)
 *
 * It used to live only in `CampaignSetup` — a panel headed "the prerequisites every client
 * campaign stalls on", with the series selector preselected to **160**, a DLT class. An
 * operator onboarding an INBOUND-ONLY client was therefore sent to a CAMPAIGN screen to
 * perform the one step that makes the phone ring, with an outbound-shaped default already
 * chosen for them. Recording a client's connection and attaching it to an agent are the
 * same job, and this is the screen named after it (UX §5: group by what the operator is
 * trying to do, never by API resource; §9 move 4: give it its own route).
 *
 * Nothing was deleted from the campaign screen that a campaign operator still needs: the
 * numbers list and the registrar's `Mark registered` action stay there, because a DLT
 * verdict is registrar paperwork and belongs beside the templates. What left is the second
 * copy of one form — two spellings of one fact is a defect even when both work (UX §5).
 *
 * ## Hierarchy (UX §1)
 *
 * The list is the screen: each row is where an operator says who answers a number, and a
 * number nobody answers says so on its own row. Adding a number is the header's action and
 * opens in a drawer (`AddNumber`). Renting one in the client's own workspace happens on the
 * voice platform's panel (`EngineNumbersPanel`).
 *
 * ## Two things this screen must not get wrong
 *
 * 1. **The going-live gate is a legal fact** and the screen prints the server's own
 *    refusal rather than composing a cheerier one.
 * 2. **`agent_id` and `engine_linked` are the two facts between a recorded number and a
 *    ringing phone.** Every row says where it stands on both.
 */

import { EmptySketch } from "@/components/console/emptySketch";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Plus } from "lucide-react";

import { useAdminAccess } from "@/app/admin/access";
import { HAIRLINE_LIST } from "@/components/admin/kit";
import { useActionFeedback } from "@/components/arc/feedback";
import { GiveUpDialog } from "@/components/admin/giveUpDialog";
import { EmptyState } from "@/components/console/emptyState";
import { PageHeader } from "@/components/console/pageHeader";
import {
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatPhone,
} from "@/components/ui";
import { useTenant, useTenantAgents } from "@/lib/api/admin";
import {
  useNumberAccounts,
  useReleaseNumber,
  useTenantEngineNumbers,
  useTenantNumberCosts,
  type TenantNumberCost,
} from "@/lib/api/numbers";

import { resetIfSettled } from "@/app/admin/resetIfSettled";

import { AddNumberDrawer } from "./AddNumber";
import { AgentAllowancePanel } from "./AgentAllowancePanel";
import { CallLinesPanel } from "./CallLinesPanel";
import { EngineNumbersPanel } from "./EngineNumbersPanel";
import { ForwardingCard } from "./ForwardingCard";
import { NumberRow } from "./NumberRow";
import { WorkspacePanel } from "./WorkspacePanel";

export function NumbersScreen({ tenantId }: { tenantId: string }) {
  const tenant = useTenant(tenantId);
  const held = useTenantNumberCosts(tenantId);
  // The agents are read through impersonation, the same D-22 split every admin tenant
  // screen uses. The slug arrives with the tenant, so the query is disabled until it does.
  const agents = useTenantAgents(tenant.data ? tenant.data.slug : "");
  const write = useAdminAccess("admin:tenants", "record, attach or release a number");

  // Numbers rented in the client's own workspace, where the voice platform in use works that
  // way; and our own accounts, which hold every client's numbers on the platforms that do not.
  const engineNumbers = useTenantEngineNumbers(tenantId);
  const engineHeld = engineNumbers.data?.managed_in_engine_console === true;
  const accounts = useNumberAccounts();

  const release = useReleaseNumber(tenantId);
  const releaseFeedback = useActionFeedback(release, { errorDisplay: "inline" });
  const [releasing, setReleasing] = useState<{ number: TenantNumberCost; keep: boolean } | null>(null);
  // `?add=<account>` opens the drawer on that account: how another screen says "give this
  // client a number there".
  const addOn = useSearchParams()?.get("add") ?? null;
  const [adding, setAdding] = useState(addOn !== null);

  const addAction = (
    <button
      type="button"
      className={PRIMARY_BUTTON}
      // The drawer's whole content is what these two reads say.
      disabled={!write.allowed || !accounts.data || !engineNumbers.data}
      onClick={() => setAdding(true)}
    >
      <Plus aria-hidden className="h-4 w-4" />
      Add a number
    </button>
  );

  return (
    <div className="max-w-4xl space-y-10">
      <PageHeader
        title="Numbers"
        description="Give this client a number, then choose which agent answers it."
        actions={addAction}
      />

      <RestrictionNote reason={write.reason} />
      {accounts.error != null && (
        <ProblemNotice error={accounts.error} onRetry={() => void accounts.refetch()} />
      )}

      {/* Only on a voice platform that rents and attaches numbers in its own console;
          renders nothing otherwise. */}
      <EngineNumbersPanel tenantId={tenantId} canWrite={write.allowed} />

      {/* The client's existing published number and its forwarding findings (D-746). */}
      <ForwardingCard tenantId={tenantId} />

      {/* The client's own ThinnestAI workspace (D-693). Only an engine that rents numbers in
          its own console has per-client workspaces, so nothing is asked elsewhere. */}
      {engineHeld && (
        <WorkspacePanel
          tenantId={tenantId}
          canWrite={write.allowed}
          agents={engineNumbers.data?.agents}
        />
      )}

      {/* How many calling setups that workspace may hold: the console default unless
          ThinnestAI raised it for this client. */}
      {engineHeld && <AgentAllowancePanel tenantId={tenantId} canWrite={write.allowed} />}

      {/* How many calls this client may have at once (F7): its own workspace is capped at it,
          and a free trial's calls are counted by the dial gate. */}
      <CallLinesPanel tenantId={tenantId} canWrite={write.allowed} />

      {held.error ? (
        <ProblemNotice error={held.error} onRetry={() => held.refetch()} />
      ) : held.isLoading || !held.data ? (
        <Skeleton rows={3} />
      ) : held.data.length === 0 ? (
        <EmptyState
          // No button here: the header already carries the one filled action.
          message="No numbers on this account. Nothing can make their phone ring until one is on file."
          illustration={<EmptySketch kind="numbers" />}
        />
      ) : (
        <ul aria-label="Numbers" className={HAIRLINE_LIST}>
          {held.data.map((number) => (
            <NumberRow
              key={number.id}
              number={number}
              tenantId={tenantId}
              agents={agents.data}
              agentsFailed={Boolean(agents.error)}
              canWrite={write.allowed}
              onRelease={(keep) => {
                resetIfSettled(release);
                setReleasing({ number, keep });
              }}
            />
          ))}
        </ul>
      )}

      {adding && accounts.data && engineNumbers.data && (
        <AddNumberDrawer
          tenantId={tenantId}
          clientName={tenant.data?.name ?? "this client"}
          accounts={accounts.data}
          workspacePlatform={engineHeld ? (engineNumbers.data.platform ?? "The voice platform") : null}
          startOn={addOn}
          canWrite={write.allowed}
          onClose={() => setAdding(false)}
        />
      )}

      {releasing && (
        <GiveUpDialog
          title={
            releasing.keep
              ? `Take ${formatPhone(releasing.number.e164)} back`
              : `Give up ${formatPhone(releasing.number.e164)} for good?`
          }
          confirmLabel={releasing.keep ? "Take it back" : "Give it up"}
          pendingLabel={releasing.keep ? "Taking it back…" : "Giving it up…"}
          status={releaseFeedback.status}
          error={release.error}
          onCancel={() => setReleasing(null)}
          onConfirm={(knowingly) =>
            release.mutate(
              { numberId: releasing.number.id, keep: releasing.keep, knowingly },
              { onSuccess: () => setReleasing(null) },
            )
          }
        >
          <p>
            {releasing.keep
              ? "This client stops using and paying for it. Calls to it reach nobody. It stays ours, free to give again."
              : "Calls to it reach nobody and the monthly charge stops. Anybody may take it next, so you may not get it back."}
          </p>
        </GiveUpDialog>
      )}
    </div>
  );
}