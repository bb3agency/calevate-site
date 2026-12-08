"use client";

/**
 * PRACTICE TESTS — the agent callers hear now is asked the questions real callers asked, the
 * owner's saved tests and the four rules every agent keeps, each test tried several times
 * (D-724, rebuilt by D-823 and D-828, redesigned by D-844). It sits behind the "Practice
 * callers" disclosure at the foot of the Training tab and declares its copilot surface only
 * while open (`declare`).
 *
 * The screen's job: show the owner what is wrong and the one thing to do about it, in as few
 * words as possible (founder, 28 Oct 2026; docs/evidence/simple-ui-research-2026-10-28.md).
 * 1. The verdict card (`Verdict`): an icon, "2 of 5 OK", and ONE primary button.
 * 2. The problem cards (`Results`): one card per test to look at, with its own buttons; the
 *    judge's reason behind "Why?".
 *
 * What is ours to fix (a rule we keep for every agent, how replies sounded) is one muted line,
 * outside the score: the owner cannot change it, so it never sinks their result (D-828).
 */

import { useState } from "react";

import { useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { TEXT_ACTION } from "@/components/console/section";
import { PaperworkButton } from "@/components/paperwork/PaperworkButton";
import { NoticeBox, ProblemNotice, RestrictionNote, Skeleton } from "@/components/ui";
import type { Agent } from "@/lib/api/agents";
import { ApiProblem } from "@/lib/api/client";
import { useWriteAccess } from "@/lib/api/hooks";
import {
  useMarkTestWrong,
  useRunTestConversations,
  useTestConversations,
  type RunTestsBody,
} from "@/lib/api/script";
import { useClientRealm, useClientSession } from "@/lib/api/session";
import { PRICES_QUESTION, knowledgeQuestionsHref } from "@/lib/api/teachQuestions";
import { openAssistant } from "@/lib/copilot/launcher";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { ImprovementReview, holderName } from "../script/ImprovementReview";
import { HolderPicker } from "./HolderPicker";
import { scriptsHome } from "../sections/agentSections";
import { CALL_HANDLING_ANCHOR } from "../sections/settingsTab";
import { AgentLanguagesContext } from "./TestConversation";
import { Results } from "./TestResults";
import { FirstRun, Running, Stopped, Verdict } from "./TestSummary";
import { NOTHING_CHANGED_CODE, SETTING_LINK, countsOf, isFixable, oursNote } from "./testCopy";

/** What Pip is asked for the fixes, in the words the owner sees in its ask box (D-820). */
export const FIX_ALL_REQUEST = "Suggest fixes for the tests this agent failed.";
export const fixOneRequest = (title: string) => `Suggest a fix for this agent's failed test “${title}”.`;
/** The ask with where its script fixes go, when the owner picked one of several (D-1017). */
export const onHolder = (request: string, where: string | null) =>
  where ? `${request.replace(/\.$/, "")}, as a draft on ${where}.` : request;

export function TestSection({
  agent,
  slug,
  declare = true,
}: {
  agent: Pick<Agent, "id" | "direction"> & Partial<Pick<Agent, "reply_languages">>;
  slug: string;
  /** Whether this panel is on screen and so the one the assistant should see. */
  declare?: boolean;
}) {
  const session = useClientSession();
  const { href } = useClientRealm();
  const tests = useTestConversations(session, agent.id);
  const run = useRunTestConversations(session, agent.id);
  const markWrong = useMarkTestWrong(session, agent.id);
  // Every refusal here is drawn on the section (and "nothing changed" as calm guidance), so
  // none is toasted; the buttons carry pending and failure.
  const runFeedback = useActionFeedback(run, { errorDisplay: "inline" });
  const markWrongFeedback = useActionFeedback(markWrong, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "org:manage", "test and improve this agent");
  const [closed, setClosed] = useState<string | null>(null);
  const holders = tests.data?.fix_holders ?? [];
  const [picked, setPicked] = useState<string | null>(null);
  const holder = holders.length === 1 ? holders[0]! : (holders.find((h) => h.id === picked) ?? null);

  const data = tests.data;
  const latest = data?.latest ?? null;
  const testing = latest?.status === "queued" || latest?.status === "running" || run.isPending;
  const done = latest?.status === "done" ? latest : null;
  const fixable = done ? done.results.filter(isFixable) : [];
  const counts = done ? countsOf(done.results) : null;
  const ours = done ? oursNote(done) : null;
  const improving = done?.improving === true;
  const proposal = done?.improvement ?? null;
  const showReview = done !== null && proposal !== null && !improving && closed !== proposal.created_at;
  // "Test again" with nothing changed is guidance, not a failure: shown calmly in the
  // next-step block, in the server's words. Every other refusal stays a ProblemNotice.
  const refusal = run.error instanceof ApiProblem && run.error.code === NOTHING_CHANGED_CODE ? run.error : null;
  const unchanged = refusal ? { said: refusal.message, next: refusal.remediation ?? null } : null;
  // A refused "Test again" with nothing changed is not a failure of the button.
  const runStatus: FeedbackStatus = refusal ? "idle" : runFeedback.status;

  useCopilotSurface(
    declare
      ? {
          route: "/c/{slug}/agents/{id}",
          title: "Agent: practice tests",
          realm: "client",
          fields: [],
          facts: [
            { key: "agent_id", label: "Agent id", value: agent.id },
            {
              key: "state",
              label: "What is on screen",
              value: counts
                ? `the latest test: ${counts.passed} right every time, ${counts.failing} not yet (${counts.unreliable} of them right only sometimes), ${counts.unchecked} for the owner to read, ${counts.ours} on our side`
                : testing
                  ? "a test is running"
                  : "no finished test yet",
            },
            // The screen shows our side as one line; the details are here so Pip can explain
            // them when the owner asks.
            ...(ours
              ? [{ key: "ours", label: "Ours to fix, not the owner's (not scored)", value: ours.details.join("; ") }]
              : []),
            {
              key: "what_is_here",
              label: "What this section does",
              value:
                "each test is tried several times against the agent callers hear now; 'Test again' asks the same tests so before and after compare; failures the script or what you teach can fix become suggested fixes",
            },
            // Pip's `agent_tests_fix` names the failures to fix by these keys: only those the
            // script or the knowledge owns and that failed on most of their tries.
            // Pip's `agent_tests_fix` names where script fixes are drafted by this id (D-1017).
            ...(holder
              ? [{ key: "fix_holder", label: "Script fixes go to (kind, name, id)", value: `${holder.kind}, ${holder.name}, ${holder.id}` }]
              : holders.length > 1
                ? [
                    {
                      key: "fix_holders",
                      label: "Lines and campaigns script fixes can go to (kind, name, id); ask which",
                      value: holders.map((h) => `${h.kind}, ${h.name}, ${h.id}`).join("; "),
                    },
                  ]
                : []),
            ...(fixable.length > 0
              ? [
                  {
                    key: "failed_tests",
                    label: "Tests the script can fix (key: title)",
                    value: fixable.map((r) => `${r.key}: ${r.title}`).join("; "),
                  },
                ]
              : []),
          ],
          apply: noFill,
        }
      : null,
  );

  const start = (body: RunTestsBody) => run.mutate(body);
  const testAgain = () => done && start({ retest_of: done.id, auto_improve: done.auto_improve });
  const askForFixes = (key?: string) => {
    setClosed(null);
    const title = key ? fixable.find((r) => r.key === key)?.title : undefined;
    const where = holders.length > 1 && holder ? holderName(holder) : null;
    openAssistant({ prompt: onHolder(title ? fixOneRequest(title) : FIX_ALL_REQUEST, where) });
  };

  const links = {
    script: href(scriptsHome(slug, agent.direction)),
    handover: href(`/c/${slug}/agents/${agent.id}?section=${SETTING_LINK.handover.section}#${CALL_HANDLING_ANCHOR}`),
    knowledge: href(`/c/${slug}/knowledge`),
  };
  const canRun = data?.available === true && write.allowed && !testing;

  return (
    <div className="space-y-5">
      {data?.waiting_update && (
        // The server's words: `data-server-text` keeps them out of the line-length guard.
        <div data-server-text>
          <NoticeBox
            tone="warn"
            title={data.waiting_update}
            action={
              <PaperworkButton rule="agreements_not_accepted" className={TEXT_ACTION}>
                Open agreements
              </PaperworkButton>
            }
          />
        </div>
      )}
      {data && !data.available && (
        <p data-server-text className="text-body text-ink-muted">
          {data.unavailable_reason}
        </p>
      )}
      <RestrictionNote reason={write.reason} />

      {tests.isLoading && <Skeleton rows={4} />}
      {tests.error && <ProblemNotice error={tests.error} onRetry={() => void tests.refetch()} />}

      {data &&
        (testing ? (
          <Running run={latest} trials={data.trials ?? 3} />
        ) : latest?.status === "failed" ? (
          <Stopped
            run={latest}
            canRun={canRun}
            status={runStatus}
            onRetry={() => start(latest.retest_of ? { retest_of: latest.retest_of } : {})}
          />
        ) : done ? (
          <Verdict
            run={done}
            data={data}
            canRun={canRun}
            canWrite={write.allowed}
            fixable={fixable.length}
            improving={improving}
            hasProposal={proposal !== null}
            showingReview={showReview}
            runStatus={runStatus}
            links={links}
            holderPicker={
              holders.length > 1 ? <HolderPicker holders={holders} value={picked} onChange={setPicked} /> : undefined
            }
            unchanged={unchanged}
            onTestAgain={testAgain}
            onNewSet={(practice) => start({ practice_callers: practice })}
            onFix={() => askForFixes()}
            onReopen={() => setClosed(null)}
          />
        ) : (
          <FirstRun
            data={data}
            canRun={canRun}
            status={runStatus}
            onRun={() => start({})}
            pricesHref={href(knowledgeQuestionsHref(slug, PRICES_QUESTION))}
          />
        ))}
      {run.error && !refusal && <ProblemNotice error={run.error} />}

      {done && !testing && (
        <>
          {showReview && proposal && (
            <ImprovementReview
              agentId={agent.id}
              slug={slug}
              run={done}
              improvement={proposal}
              onClose={() => {
                setClosed(proposal.created_at);
                void tests.refetch();
              }}
            />
          )}
          {markWrong.error && <ProblemNotice error={markWrong.error} />}
          <AgentLanguagesContext.Provider value={agent.reply_languages ?? []}>
            <Results
              run={done}
              actions={{
                canFix: write.allowed && !improving,
                onFix: (key) => askForFixes(key),
                canMarkWrong: write.allowed,
                onMarkWrong: (key) => {
                  if (!markWrong.isPending) markWrong.mutate({ runId: done.id, key });
                },
                markWrongStatus: (key) =>
                  markWrong.variables?.key === key ? markWrongFeedback.status : "idle",
                links,
              }}
            />
          </AgentLanguagesContext.Provider>
        </>
      )}
    </div>
  );
}
