"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { PageHeader } from "@/components/console/pageHeader";
import { TEXT_ACTION } from "@/components/console/section";
import { ActionButton, useActionFeedback, useOnePress } from "@/components/arc/feedback";
import { ProblemNotice, RestrictionNote, Skeleton } from "@/components/ui";
import { isAssignable } from "@/lib/agentState";
import { useAgents } from "@/lib/api/agents";
import {
  useCampaignLimits,
  useCampaignNumbers,
  useCampaignProgress,
  useDltTemplates,
  useDuplicateCampaign,
  useUpdateCampaign,
  type Classification,
} from "@/lib/api/campaigns";
import { useMyCallLines } from "@/lib/api/callLines";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { briefProblem, briefValue } from "./BriefFields";
import { windowRefusal } from "./callingWindow";
import { BasicsStep, PaceFields, campaignNumbers } from "./NewCampaignSteps";
import { clampConcurrency, concurrencyCap, useCampaignForm } from "./campaignForm";

/**
 * `/c/{slug}/campaigns/{id}/edit`: change a DRAFT's settings (D-773, `PATCH`).
 *
 * The same fields as the create page, read back from the campaign. Who to call is changed
 * on the campaign's own page (add or remove people), and where the list came from has its
 * own audited declaration there. A campaign that is no longer a draft is not editable,
 * and this page says so rather than offering a form the server refuses.
 */
export function EditCampaignScreen({ slug, campaignId }: { slug: string; campaignId: string }) {
  const { session, href } = useClientRealm();
  const router = useRouter();
  const progress = useCampaignProgress(session, campaignId);
  const agents = useAgents(session);
  const numbers = useCampaignNumbers(session);
  const templates = useDltTemplates(session);
  const callLines = useMyCallLines(session);
  const limits = useCampaignLimits(session);
  const cap = concurrencyCap(callLines.data?.call_lines, limits.max_concurrency);
  const update = useUpdateCampaign(session, campaignId);
  // Success moves back to the campaign, so the save is said in a toast that survives it.
  const updateFeedback = useActionFeedback(update, { errorDisplay: "inline", successToast: "Changes saved" });
  const write = useWriteAccess(session, "leads:dispatch", "change campaigns");
  // A started campaign is not editable; its way forward is a copy as a new draft.
  const duplicate = useDuplicateCampaign(session, campaignId);
  const onePress = useOnePress();
  const duplicateFeedback = useActionFeedback(duplicate, { errorDisplay: "inline", successToast: "Copy made as a new draft" });
  const form = useCampaignForm();
  const [loaded, setLoaded] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const detail = href(`/c/${slug}/campaigns/${campaignId}`);
  const data = progress.data;

  useEffect(() => {
    if (!data || loaded) return;
    form.setName(data.name);
    form.setPurpose(data.purpose ?? "");
    form.setGoal(data.goal ?? "");
    form.setAgentId(data.agent_id);
    if (data.classification === "promotional" || data.classification === "service") {
      form.setClassification(data.classification as Classification);
    }
    form.setNumberId(data.number_id ?? "");
    form.setConcurrency(data.concurrency);
    form.setRestrictHours(Boolean(data.calling_hours));
    // "Set hours" starts from the campaign's own, else the business's.
    const hours = data.calling_hours ?? data.business_hours;
    if (hours) {
      form.setWindowStart(hours.start);
      form.setWindowEnd(hours.end);
    }
    form.setRetry({ max_attempts: data.retry_policy.max_attempts, gaps_minutes: data.retry_policy.gaps_minutes });
    setLoaded(true);
  }, [data, loaded, form]);

  // Which campaign this is. The form is not filled by Pip, so leaving always asks first.
  useCopilotSurface(
    data
      ? {
          route: `/c/${slug}/campaigns/${campaignId}/edit`,
          title: `Edit ${data.name}`,
          realm: "client",
          fields: [],
          facts: [
            { key: "campaign_id", label: "This campaign's id", value: campaignId },
            { key: "agent_id", label: "The id of the agent that makes its calls", value: data.agent_id },
            { key: "agent_name", label: "The agent that makes its calls", value: data.agent_name },
            { key: "status", label: "Status", value: data.status },
          ],
          apply: noFill,
          unsaved: true,
        }
      : null,
  );

  const agentOptions = (agents.data ?? []).filter(isAssignable);
  const selectedAgentId = form.agentId || agentOptions[0]?.id || "";
  const back = { href: detail, label: data?.name ?? "Campaign" };

  if (progress.isLoading || (data && !loaded)) {
    return (
      <div className="max-w-4xl space-y-5 pb-12">
        <PageHeader back={back} title="Edit campaign" />
        <Skeleton rows={4} />
      </div>
    );
  }
  if (!data) {
    return (
      <div className="max-w-4xl space-y-5 pb-12">
        <PageHeader back={back} title="Edit campaign" />
        <ProblemNotice error={progress.error ?? new Error("This campaign did not load.")} onRetry={() => progress.refetch()} />
      </div>
    );
  }
  if (data.status !== "draft") {
    return (
      <div className="max-w-4xl space-y-5 pb-12">
        <PageHeader back={back} title="Edit campaign" />
        <p className="text-body text-ink">Only a draft can be changed.</p>
        {duplicate.error != null && <ProblemNotice error={duplicate.error} />}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <ActionButton
            title={write.allowed ? undefined : (write.reason ?? undefined)}
            // The copy exists once this succeeds and the page is moving to it.
            disabled={!write.allowed || (duplicate.isSuccess && duplicate.data.id !== campaignId)}
            status={duplicateFeedback.status}
            pendingLabel="Copying"
            successLabel="Copied"
            onClick={() =>
              onePress((release) =>
                duplicate.mutate(
                  { with_unreached: false },
                  { onSuccess: (made) => router.push(href(`/c/${slug}/campaigns/${made.id}/edit`)), onError: release },
                ),
              )
            }
          >
            Copy as a new draft
          </ActionButton>
          <button type="button" className={TEXT_ACTION} onClick={() => router.push(detail)}>
            Back to the campaign
          </button>
        </div>
      </div>
    );
  }

  const save = () => {
    const window = form.restrictHours ? windowRefusal(form.windowStart, form.windowEnd) : null;
    const next =
      form.name.trim().length < 2
        ? "Give this campaign a name."
        : !selectedAgentId
          ? "Choose the agent that makes these calls."
          : (briefProblem(form) ?? window);
    setProblem(next);
    if (next) return;
    // A list that has not loaded says nothing about the number, so the draft keeps its own.
    const usable =
      form.numberId !== "" &&
      (numbers.data === undefined || campaignNumbers(numbers.data).some((n) => n.id === form.numberId));
    update.mutate(
      {
        name: form.name.trim(),
        purpose: briefValue(form.purpose),
        goal: briefValue(form.goal),
        agent_id: selectedAgentId,
        classification: form.classification,
        number_id: usable ? form.numberId : null,
        // A draft saved before the account's lines were checked may ask for more than can
        // dial; saving holds it to them, as the field shows.
        concurrency: clampConcurrency(form.concurrency, cap, limits.max_concurrency),
        calling_hours: form.restrictHours ? { start: form.windowStart, end: form.windowEnd } : null,
        retry_policy: form.retry,
      },
      { onSuccess: () => router.push(detail) },
    );
  };

  return (
    <div className="max-w-4xl space-y-5 pb-12">
      <PageHeader back={back} title="Edit campaign" description="Changes apply to this draft. Who to call is changed on its page." />
      <RestrictionNote reason={write.reason} />
      <form
        noValidate
        aria-label="Edit campaign"
        className="max-w-3xl space-y-6"
        onSubmit={(event) => {
          event.preventDefault();
          if (write.allowed) save();
        }}
      >
        <EditPanel title="What it's for">
          <BasicsStep
            form={form}
            agents={agents}
            agentOptions={agentOptions}
            selectedAgentId={selectedAgentId}
            selectedAgent={agentOptions.find((a) => a.id === selectedAgentId)}
            hasNoAgents={Boolean(agents.data) && agentOptions.length === 0}
            numbers={numbers}
            templates={templates}
            showTemplate={false}
            placementOpen
          />
        </EditPanel>
        <EditPanel title="Calling rules">
          <PaceFields form={form} cap={cap} capUnknown={Boolean(callLines.error)} />
        </EditPanel>
        {/* Save stays in reach on a long form: the bar sticks to the bottom of the view. */}
        <div className="sticky -bottom-4 z-sticky -mx-4 space-y-3 border-t border-line bg-surface px-4 pt-4 pb-[calc(1rem+env(safe-area-inset-bottom,0px))] sm:mx-0 sm:px-0 lg:-bottom-8">
          {problem && (
            <p role="alert" className="text-meta text-danger">
              {problem}
            </p>
          )}
          {update.error ? <ProblemNotice error={update.error} /> : null}
          <div className="flex flex-wrap items-center justify-end gap-x-5 gap-y-3">
            <button type="button" className={TEXT_ACTION} onClick={() => router.push(detail)}>
              Cancel
            </button>
            <ActionButton
              type="submit"
              title={write.allowed ? undefined : (write.reason ?? undefined)}
              disabled={!write.allowed}
              status={updateFeedback.status}
              pendingLabel="Saving…"
              successLabel="Saved"
            >
              Save changes
            </ActionButton>
          </div>
        </div>
      </form>
    </div>
  );
}

/** One part of the draft in its own panel, matching the create flow's step panels. */
function EditPanel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-6 border-t border-line pt-6">
      <h3 className="text-heading text-ink">{title}</h3>
      {children}
    </section>
  );
}
