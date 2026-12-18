"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { STATE_DOT, StatusPill } from "@/components/console/statusPill";
import { AskAssistant } from "@/components/copilot/AskAssistant";
import { Tabs } from "@/components/interior/tabs";
import {
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  Skeleton,
  formatCount,
  formatIST,
} from "@/components/ui";
import { useFollowUp, useMoveFollowUp, type FollowUpOut } from "@/lib/api/followUps";
import { useMe, useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { lookup } from "@/lib/lookup";

import { STATUS_TONES, STATUS_WORDS, triggerWords } from "../followUpCopy";
import { isFollowUpConflict, useConflictToast } from "./conflict";
import { PublishPanel } from "./PublishPanel";
import { ResultsTab } from "./ResultsTab";
import { RunsTab } from "./RunsTab";
import { StepsTab, focusStep } from "./StepsTab";
import { wordsFor } from "@/lib/plainWords";

const TABS = [
  { value: "steps", label: "Steps" },
  { value: "runs", label: "Leads" },
  { value: "results", label: "Results" },
];

/**
 * ONE FOLLOW-UP (D-940).
 *
 * PRIMARY JOB: see what happens to a lead, step by step, and make a small change to it.
 *
 * - Small edits go to the draft (founder decision 4); "Publish" is the one large button
 *   and appears only when the draft differs from what runs. Its problems are buttons that
 *   open the step they are about.
 * - Anything bigger is "Ask Pip to change it", which prefills and never sends.
 * - Steps / Leads / Results are peer views of one Follow-up (D-655): each is complete
 *   on its own and a reader picks one.
 */
export function FollowUpScreen({ followUpId }: { followUpId: string }) {
  const { session, href } = useClientRealm();
  const slug = session.orgSlug;
  const me = useMe(session);
  const query = useFollowUp(session, followUpId);
  const write = useWriteAccess(session, "leads:dispatch", "change this Follow-up");
  const [tab, setTab] = useState("steps");
  const data = query.data;

  useCopilotSurface(
    data
      ? {
          route: `/c/${slug}/follow-ups/${followUpId}`,
          title: data.name,
          realm: "client",
          fields: [],
          facts: [
            { key: "status", label: "Status", value: lookup(STATUS_WORDS, data.status) ?? data.status },
            { key: "starts", label: "What starts it", value: triggerWords(data.trigger) },
            { key: "steps", label: "Steps", value: data.steps.map((step) => step.summary).join(" → ") },
            {
              key: "unpublished",
              label: "Changes not published",
              value: data.has_unpublished_changes ? "yes" : "no",
            },
          ],
          apply: () => {},
        }
      : null,
  );

  const refused = me.data !== undefined && !me.data.permissions.includes("leads:read");
  if (refused) {
    return (
      <Panel>
        <RestrictionNote reason="Only people who can see leads can see Follow-ups." />
      </Panel>
    );
  }

  const back = { href: href(`/c/${slug}/follow-ups`), label: "All Follow-ups" };
  if (query.isLoading) {
    return (
      <PageStack>
        <PageTop back={back} summaryPending />
        <Panel>
          <Skeleton rows={6} label="Loading this Follow-up" />
        </Panel>
      </PageStack>
    );
  }
  if (!data) {
    return (
      <PageStack>
        <PageTop back={back} />
        <Panel>
          <ProblemNotice what="This Follow-up did not load." error={query.error} onRetry={() => void query.refetch()} />
        </Panel>
      </PageStack>
    );
  }

  const openStep = (stepId: string) => {
    setTab("steps");
    // After the Steps panel has rendered.
    window.requestAnimationFrame(() => focusStep(stepId));
  };

  const toPublish = write.allowed && (data.has_unpublished_changes || data.status === "draft");
  const running = data.counts.running + data.counts.waiting;

  return (
    <PageStack>
      <PageTop
        back={back}
        title={data.name}
        status={
          <StatusPill tone={lookup(STATUS_TONES, data.status) ?? "neutral"} dot={data.status === "draft" ? STATE_DOT.draft : undefined}>
            {wordsFor(STATUS_WORDS, data.status)}
          </StatusPill>
        }
        summary={
          <>
            <span>{`Starts when: ${triggerWords(data.trigger)}`}</span>.{" "}
            {data.live_version ? (
              <>
                <span>Published {formatIST(data.live_version.published_at)}</span>.{" "}
              </>
            ) : null}
            <b>{formatCount(running)}</b> running now, <b>{formatCount(data.counts.goal_30d)}</b> reached the goal in 30 days.
          </>
        }
        actions={
          write.allowed ? (
            <>
              <AskAssistant
                size="md"
                label={`Ask ${ASSISTANT_NAME} to change it`}
                prompt={`Change my Follow-up “${data.name}”: `}
              />
              <StatusActions followUp={data} />
              {data.trigger.kind === "manual" && data.status === "live" && (
                <Link
                  href={href(`/c/${slug}/leads?follow_up=${data.id}`)}
                  // Publish is the page's filled button while there is something to publish.
                  className={toPublish ? SECONDARY_BUTTON : PRIMARY_BUTTON}
                >
                  Start for leads
                </Link>
              )}
            </>
          ) : undefined
        }
      />

      <Panel className="empty:hidden">
        <RestrictionNote reason={write.reason} />
      </Panel>

      {toPublish && <PublishPanel followUp={data} onOpenStep={openStep} />}

      <Panel>
        <Tabs
          label="This Follow-up"
          items={TABS}
          value={tab}
          onValueChange={setTab}
          className="-mt-2"
          panelClassName="pt-4"
          renderPanel={(value) =>
            value === "runs" ? (
              <RunsTab followUp={data} canStop={write.allowed} />
            ) : value === "results" ? (
              <ResultsTab followUp={data} />
            ) : (
              <StepsTab followUp={data} canEdit={write.allowed} />
            )
          }
        />
      </Panel>
    </PageStack>
  );
}

/** Pause, resume and turn off. Turning off stops every lead in it, so it is confirmed. */
function StatusActions({ followUp }: { followUp: FollowUpOut }) {
  const { session } = useClientRealm();
  const move = useMoveFollowUp(session, followUp.id);
  const conflict = useConflictToast();
  const feedback = useActionFeedback(move, {
    errorDisplay: "inline",
    successToast: (_data, vars) =>
      vars.move === "pause" ? "Paused" : vars.move === "resume" ? "Turned on" : vars.move === "turn-off" ? "Turned off" : null,
  });
  const [confirmOff, setConfirmOff] = useState(false);
  const pending = feedback.status === "pending";
  // The pressed move spins; the others hold until it lands.
  const moving = (which: "pause" | "resume" | "turn-off") => pending && move.variables?.move === which;
  const run = (which: "pause" | "resume") =>
    move.mutate({ move: which }, { onError: (error) => conflict(error) });

  return (
    <div className="flex flex-wrap gap-2 empty:hidden max-sm:[&>button]:flex-1">
      {followUp.status === "live" && (
        <ActionButton
          variant="secondary"
          status={moving("pause") ? "pending" : "idle"}
          disabled={pending && !moving("pause")}
          onClick={() => run("pause")}
        >
          Pause
        </ActionButton>
      )}
      {(followUp.status === "paused" || followUp.status === "off") && followUp.live_version && (
        <ActionButton
          variant="secondary"
          status={moving("resume") ? "pending" : "idle"}
          disabled={pending && !moving("resume")}
          onClick={() => run("resume")}
        >
          {followUp.status === "paused" ? "Resume" : "Turn back on"}
        </ActionButton>
      )}
      {(followUp.status === "live" || followUp.status === "paused") && (
        <ActionButton
          variant="secondary"
          status={moving("turn-off") ? "pending" : "idle"}
          disabled={pending && !moving("turn-off")}
          onClick={() => {
            move.reset();
            setConfirmOff(true);
          }}
        >
          Turn off
        </ActionButton>
      )}
      {move.error && !confirmOff && !isFollowUpConflict(move.error) ? (
        <div className="basis-full">
          <ProblemNotice error={move.error} />
        </div>
      ) : null}

      {confirmOff && (
        <ConfirmDialog
          title={`Turn off “${followUp.name}”?`}
          confirmLabel="Turn it off"
          pendingLabel="Turning off…"
          cancelLabel="Keep it on"
          status={feedback.status}
          error={move.error}
          onCancel={() => {
            move.reset();
            setConfirmOff(false);
          }}
          onConfirm={() =>
            move.mutate(
              { move: "turn-off" },
              {
                onSuccess: () => setConfirmOff(false),
                onError: (error) => {
                  if (conflict(error)) setConfirmOff(false);
                },
              },
            )
          }
        >
          <p>
            <strong className="font-semibold text-ink">Every lead in it now stops.</strong>
          </p>
          <p>
            {followUp.starter === "call_new_leads"
              ? "New leads are still saved, but nobody calls them."
              : "No new lead starts it."}
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
